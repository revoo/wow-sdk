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
    """Track arm generations, fault state and the down-event budget."""

    def __init__(
        self,
        clock: Clock,
        *,
        cap_s: float | None = None,
        max_keys_per_s: int = MAX_KEYS_PER_S,
        max_age_ms: float = DEFAULT_MAX_AGE_MS,
        health: dict[str, Callable[[], bool]] | None = None,
    ) -> None:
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
        with self.lock:
            self.armed = True
            self.reason = None
            self.until_ns = self.clock.mono_ns() + (self.cap_ns or 0)
            self.generation += 1

    def disarm(self, reason: str) -> None:
        with self.lock:
            was = self.armed
            self.armed = False
            self.generation += 1
            self.reason = reason
            callbacks = list(self.on_disarm) if was else []
        for fn in callbacks:
            fn(reason)

    def reserve(self, count: int) -> bool:
        now = self.clock.mono_ns()
        with self.lock:
            while self.keys and now - self.keys[0] >= 1_000_000_000:
                self.keys.popleft()
            if count + len(self.keys) > self.max_keys:
                return False
            self.keys.extend([now] * count)
            return True

    def note_key(self) -> None:
        self.reserve(1)

    def run_left_s(self) -> float | None:
        if not self.armed or self.cap_ns is None:
            return None
        return max(0.0, (self.until_ns - self.clock.mono_ns()) / 1e9)

    def evaluate(self, state: GameState | None, focused: bool, hands_off: bool = True) -> dict[str, bool]:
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
        return all(checks.values())
