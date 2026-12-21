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
    """Safety state machine tracking arm status, generations, runtime cap, and key rate limits.

    In live `WowSDK` sessions, interlocks are managed automatically behind the
    scenes — use `bot.status()` to inspect them. In offline `FakeActuator` tests,
    `bot.interlocks` is exposed so tests can check or advance safety state.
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
        """Create a new, initially disarmed `Interlocks` tracker.

        Args:
            clock: Monotonic clock used for freshness, runtime cap, and rate limits.
            cap_s: Optional maximum armed duration in **seconds** before auto-disarm
                (`None` = unlimited).
            max_keys_per_s: Maximum key-down events allowed in any sliding
                1-second window (default `20`).
            max_age_ms: Maximum snapshot age in **milliseconds** considered fresh
                (default `1500.0`).
            health: Optional dict of extra health checks (`name -> fn() -> bool`).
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
        """Try to spend `count` key-down events from the sliding 1-second rate budget.

        Args:
            count: Number of key-down events to reserve (for example `1` for
                `tap()`, `4` for `send_party()`).

        Returns:
            `True` if within `max_keys_per_s` (and records the timestamps);
            `False` if the budget would be exceeded.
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
        """Record one key-down event in the rate budget (shortcut for `reserve(1)`)."""
        self.reserve(1)

    def run_left_s(self) -> float | None:
        """Return seconds remaining before `cap_s` auto-disarms, or `None` if disarmed or uncapped."""
        if not self.armed or self.cap_ns is None:
            return None
        return max(0.0, (self.until_ns - self.clock.mono_ns()) / 1e9)

    def evaluate(self, state: GameState | None, focused: bool, hands_off: bool = True) -> dict[str, bool]:
        """Run all safety checks and automatically disarm on the first failing one.

        Args:
            state: Latest `GameState` snapshot, or `None` if unavailable.
            focused: `True` if the verified WoW window is currently focused.
            hands_off: `True` if no modifier keys are held by the human (default `True`).

        Returns:
            Dict mapping each gate name (`"armed"`, `"focus_lost"`,
            `"modifiers_down"`, `"stale_perception"`, `"time_cap"`, plus any
            custom `health` checks) to `True` (passed) or `False` (failed).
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
