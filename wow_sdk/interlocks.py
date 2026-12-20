"""Hard and soft safety interlocks evaluated directly over GameState."""

from __future__ import annotations

import threading
from collections import deque
from collections.abc import Callable

from .clock import Clock
from .types import GameState

MAX_KEYS_PER_S = 20
PERCEPTION_GRACE_S = 30.0
DEFAULT_MAX_AGE_MS = 1500.0


class Interlocks:
    """Enforces arm/disarm, perception freshness grace, window focus, modifier-up, and key rate limits."""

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
        self.reason: str | None = "not armed"
        self.until_ns = 0
        self.keys: deque[int] = deque()
        self.on_disarm: list[Callable[[str], object]] = []
        self.unseen_since: int | None = None

    def arm(self) -> None:
        with self.lock:
            self.armed = True
            self.reason = None
            self.until_ns = self.clock.mono_ns() + (self.cap_ns or 0)
            self.keys.clear()
            self.unseen_since = None

    def disarm(self, reason: str) -> None:
        with self.lock:
            was = self.armed
            self.armed = False
            self.reason = reason
            callbacks = list(self.on_disarm) if was else []
        for fn in callbacks:
            fn(reason)

    def note_key(self) -> None:
        now = self.clock.mono_ns()
        with self.lock:
            self.keys.append(now)
            while self.keys and now - self.keys[0] > 1_000_000_000:
                self.keys.popleft()

    def run_left_s(self) -> float | None:
        if not self.armed or self.cap_ns is None:
            return None
        return max(0.0, (self.until_ns - self.clock.mono_ns()) / 1e9)

    def evaluate(self, state: GameState | None, focused: bool, hands_off: bool = True) -> dict[str, bool]:
        """Return every interlock's status; disarm immediately if a hard interlock trips."""
        now = self.clock.mono_ns()
        seen = state is not None and state.is_fresh(now, self.max_age_ms)
        with self.lock:
            while self.keys and now - self.keys[0] > 1_000_000_000:
                self.keys.popleft()
            self.unseen_since = None if seen else (self.unseen_since if self.unseen_since is not None else now)
            lasting = self.unseen_since is not None and (now - self.unseen_since) >= PERCEPTION_GRACE_S * 1e9
            hard = {
                "perception": seen,
                "time cap": not self.armed or self.cap_ns is None or now < self.until_ns,
                "rate limit": len(self.keys) <= self.max_keys,
                **{name: ok() for name, ok in self.health.items()},
            }
            tripped = next((k for k, ok in hard.items() if not ok and (k != "perception" or lasting)), None)
        if self.armed and tripped is not None:
            self.disarm(f"interlock: {tripped}")
        return {"armed": self.armed, "game focused": focused, "Ctrl/Alt/Shift up": hands_off, **hard}

    @staticmethod
    def all_hold(checks: dict[str, bool]) -> bool:
        return all(checks.values())
