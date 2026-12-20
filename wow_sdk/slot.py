"""Lock-safe one-slot buffer: newest value wins, old ones are dropped, never queued."""

from __future__ import annotations

import logging
import threading
from collections.abc import Callable


class Latest[T]:
    def __init__(self) -> None:
        self._cond = threading.Condition()
        self._version = 0
        self._value: T | None = None
        self._listeners: list[Callable[[], object]] = []

    def put(self, value: T) -> int:
        """Replace the value. Returns its monotonically increasing version."""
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
        with self._cond:
            self._value = None

    def get(self) -> tuple[int, T | None]:
        with self._cond:
            return self._version, self._value

    def wait_newer(self, version: int, timeout: float | None = None) -> tuple[int, T] | None:
        """Block until a value newer than `version` exists, or None on timeout."""
        with self._cond:
            if not self._cond.wait_for(lambda: self._version > version and self._value is not None, timeout):
                return None
            assert self._value is not None
            return self._version, self._value

    def listen(self, fn: Callable[[], object]) -> None:
        """Register a tiny non-blocking callback invoked on the writer thread after every put."""
        with self._cond:
            self._listeners.append(fn)

    def unlisten(self, fn: Callable[[], object]) -> None:
        with self._cond:
            if fn in self._listeners:
                self._listeners.remove(fn)
