"""Injected monotonic and wall-clock time."""

from __future__ import annotations

import time
from typing import Protocol


class Clock(Protocol):
    def mono_ns(self) -> int: ...
    def wall_ns(self) -> int: ...


class SystemClock:
    def mono_ns(self) -> int:
        return time.perf_counter_ns()

    def wall_ns(self) -> int:
        return time.time_ns()


class ManualClock:
    """A clock that only advances when told to. For deterministic tests."""

    def __init__(self, mono_ns: int = 0, wall_ns: int = 1_793_000_000_000_000_000) -> None:
        self._mono = mono_ns
        self._wall = wall_ns

    def mono_ns(self) -> int:
        return self._mono

    def wall_ns(self) -> int:
        return self._wall

    def advance(self, ns: int) -> None:
        self._mono += ns
        self._wall += ns
