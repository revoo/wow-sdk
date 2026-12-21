"""Lock-safe one-slot buffer: newest value wins, old ones are dropped, never queued."""

from __future__ import annotations

import logging
import threading
from collections.abc import Callable


class Latest[T]:
    """Thread-safe one-slot mailbox where the newest value replaces older unread values.

    Used internally for frames and decoded `GameState` snapshots so a slow loop
    always reads the *latest* observation instead of working through a stale
    backlog of old frames.

    Note:
        Unlike a queue (`deque`), putting a new value discards any previous
        unread value immediately.
    """

    def __init__(self) -> None:
        """Create an empty slot starting at version `0`."""
        self._cond = threading.Condition()
        self._version = 0
        self._value: T | None = None
        self._listeners: list[Callable[[], object]] = []

    def put(self, value: T) -> int:
        """Replace the stored value and return its new monotonically increasing version.

        Wakes any threads waiting in `wait_newer()` and calls registered listeners
        outside the lock.
        """
        with self._cond:
            self._version += 1
            self._value = value
            version = self._version
            listeners = list(self._listeners)
            self._cond.notify_all()
        for fn in listeners:  # outside the lock: listeners may take their own locks
            try:
                fn()
            except Exception:
                logging.getLogger(__name__).warning("Latest listener failed")
        return version

    def clear(self) -> None:
        """Set the stored value to `None` without resetting the version counter."""
        with self._cond:
            self._value = None

    def get(self) -> tuple[int, T | None]:
        """Return `(version, value)` immediately; `value` is `None` when empty or cleared."""
        with self._cond:
            return self._version, self._value

    def wait_newer(self, version: int, timeout: float | None = None) -> tuple[int, T] | None:
        """Block until a non-`None` value newer than `version` arrives, or time out.

        Args:
            version: Last version number you already processed (start with `0`).
            timeout: Maximum seconds to wait (`None` waits forever).

        Returns:
            `(new_version, value)` when a newer value arrives, or `None` if
            `timeout` elapsed first.
        """
        with self._cond:
            if not self._cond.wait_for(lambda: self._version > version and self._value is not None, timeout):
                return None
            assert self._value is not None
            return self._version, self._value

    def listen(self, fn: Callable[[], object]) -> None:
        """Register a small, non-blocking callback invoked on the writer thread after each `put()`."""
        with self._cond:
            self._listeners.append(fn)

    def unlisten(self, fn: Callable[[], object]) -> None:
        """Remove a previously registered listener callback if present."""
        with self._cond:
            if fn in self._listeners:
                self._listeners.remove(fn)
