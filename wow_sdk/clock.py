"""Injected monotonic and wall-clock time sources.

Most callers use `bot.clock` (a `SystemClock` by default) to measure snapshot
age or elapsed time without worrying about system date changes.
"""

from __future__ import annotations

import time
from typing import Protocol


class Clock(Protocol):
    """Interface for stopwatch (`mono_ns`) and calendar (`wall_ns`) time sources.

    This is similar to a TypeScript `interface` — `bot.clock` uses this type so
    real runs (`SystemClock`) and tests (`ManualClock`) are interchangeable.
    """

    def mono_ns(self) -> int:
        """Read a stopwatch in nanoseconds (similar to `performance.now()`).

        Measures elapsed time independently of system clock or timezone changes.
        Subtract two readings and divide by `1_000_000` for milliseconds, or
        `1_000_000_000` for seconds.

        ```python
        t0 = bot.clock.mono_ns()
        elapsed_ms = (bot.clock.mono_ns() - t0) / 1_000_000
        ```
        """
        ...

    def wall_ns(self) -> int:
        """Read Unix epoch wall-clock time in nanoseconds (similar to `Date.now() * 1e6`).

        Use for timestamps in logs or displays. Do **not** use for timeouts or
        snapshot freshness because NTP adjustments can jump it backward or forward.
        """
        ...


class SystemClock:
    """Default clock backed by Python's high-resolution monotonic and wall timers."""

    def mono_ns(self) -> int:
        """Return `time.perf_counter_ns()` — elapsed stopwatch time in nanoseconds.

        Similar to `performance.now()`, scaled to integer nanoseconds.
        """
        return time.perf_counter_ns()

    def wall_ns(self) -> int:
        """Return `time.time_ns()` — Unix epoch time in nanoseconds."""
        return time.time_ns()


class ManualClock:
    """Controllable clock that only advances when `advance()` is called.

    Use in deterministic offline tests with `FakeActuator` so timeouts and
    freshness checks never depend on real wall time.
    """

    def __init__(self, mono_ns: int = 0, wall_ns: int = 1_793_000_000_000_000_000) -> None:
        """Create a manual clock starting at `mono_ns` and `wall_ns` (both in nanoseconds)."""
        self._mono = mono_ns
        self._wall = wall_ns

    def mono_ns(self) -> int:
        """Return the current manual monotonic timestamp in nanoseconds."""
        return self._mono

    def wall_ns(self) -> int:
        """Return the current manual wall-clock timestamp in nanoseconds."""
        return self._wall

    def advance(self, ns: int) -> None:
        """Move both `mono_ns()` and `wall_ns()` forward by `ns` nanoseconds.

        Pass `1_500_000_000` to advance by 1.5 seconds.
        """
        self._mono += ns
        self._wall += ns
