"""Dispatch interlocks and sliding down-event budget."""

from __future__ import annotations

import threading
from collections import deque
from collections.abc import Callable

from .clock import Clock
from .types import GameState

MAX_KEYS_PER_S = 20
DEFAULT_MAX_AGE_MS = 1500.0


class Interlocks:
    """Track arm generations, fault reasons, optional runtime cap, and the sliding down-event budget.

    Live `WowSDK` sessions manage interlocks internally; use `bot.status()` to inspect them.
    Offline `FakeActuator` sessions expose `bot.interlocks` for testing.
    """

    def __init__(
        self,
        clock: Clock,
        *,
        cap_s: float | None = None,
        max_keys_per_s: int = MAX_KEYS_PER_S,
        max_age_ms: float = DEFAULT_MAX_AGE_MS,
        health: dict[str, Callable[[], bool]] | None = None,
    ) -> None:
        """Create an initially disarmed interlocks tracker.

        Parameters:
            clock: Monotonic clock used for runtime cap, freshness, and rate limiting.
            cap_s: Optional max armed duration in seconds (`None` = unlimited).
            max_keys_per_s: Sliding 1-second cap on new down-events (default `20`).
            max_age_ms: Max snapshot age in milliseconds (default `1500.0`).
            health: Optional mapping of extra check names to zero-arg boolean callbacks.
        """
        self.clock = clock
        self.cap_ns = int(cap_s * 1e9) if cap_s else None
        self.max_keys = max_keys_per_s
        self.max_age_ms = max_age_ms
        self.health = health if health is not None else {}
        self.lock = threading.Lock()
        self.armed = False
        self.reason: str | None = "disarmed"
        self.generation = 0
        self.until_ns = 0
        self.keys: deque[int] = deque()
        self.on_disarm: list[Callable[[str], object]] = []

    def arm(self) -> None:
        """Mark armed, clear `reason`, start any `cap_s` deadline, and increment `generation`."""
        with self.lock:
            self.armed = True
            self.reason = None
            self.until_ns = self.clock.mono_ns() + (self.cap_ns or 0)
            self.generation += 1

    def disarm(self, reason: str) -> None:
        """Mark disarmed with `reason`, increment `generation`, and invoke `on_disarm` callbacks if previously armed."""
        with self.lock:
            was = self.armed
            self.armed = False
            self.generation += 1
            self.reason = reason
            callbacks = list(self.on_disarm) if was else []
        for fn in callbacks:
            fn(reason)

    def reserve(self, count: int) -> bool:
        """Reserve `count` key-down events inside the sliding 1-second window.

        Returns `True` and records the timestamps if within `max_keys_per_s`, else `False`.
        """
        now = self.clock.mono_ns()
        with self.lock:
            while self.keys and now - self.keys[0] >= 1_000_000_000:
                self.keys.popleft()
            if count + len(self.keys) > self.max_keys:
                return False
            self.keys.extend([now] * count)
            return True

    def note_key(self) -> None:
        """Convenience wrapper calling `reserve(1)` and ignoring the return value."""
        self.reserve(1)

    def run_left_s(self) -> float | None:
        """Seconds remaining before `cap_s` expires while armed, or `None` if disarmed or uncapped."""
        if not self.armed or self.cap_ns is None:
            return None
        return max(0.0, (self.until_ns - self.clock.mono_ns()) / 1e9)

    def evaluate(self, state: GameState | None, focused: bool, hands_off: bool = True) -> dict[str, bool]:
        """Evaluate safety gates and automatically disarm on the first failing check.

        Returns a dict mapping each check name (`"armed"`, `"focus_lost"`, `"modifiers_down"`,
        `"stale_perception"`, `"time_cap"`, plus any `health` callbacks) to `True` (ok) or `False`.
        """
        checks = {
            "armed": self.armed,
            "focus_lost": focused,
            "modifiers_down": hands_off,
            "stale_perception": state is not None and state.is_fresh(self.clock.mono_ns(), self.max_age_ms),
            "time_cap": self.run_left_s() != 0.0,
            **{name: ok() for name, ok in self.health.items()},
        }
        reason = next((name for name, ok in checks.items() if not ok), None)
        if self.armed and reason is not None:
            self.disarm(reason)
        return checks

    @staticmethod
    def all_hold(checks: dict[str, bool]) -> bool:
        """Return `True` if every check returned by `evaluate()` passed."""
        return all(checks.values())
