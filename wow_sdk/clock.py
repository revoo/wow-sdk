"""Injected stopwatch (`mono_ns`) and calendar (`wall_ns`) time sources.

Most code uses `bot.clock` (a `SystemClock` by default) to measure cooldowns,
timeouts, and snapshot freshness without being affected by system clock changes.
"""

from __future__ import annotations

import time
from typing import Protocol


class Clock(Protocol):
    """Interface for stopwatch (`mono_ns`) and calendar (`wall_ns`) time sources.

    Every `WowSDK` session exposes `bot.clock` using this interface so live runs
    (`SystemClock`) and deterministic offline tests (`ManualClock`) work the
    exact same way.

    **JavaScript equivalent:** A TypeScript `interface` describing an object with
    two methods (`mono_ns` and `wall_ns`).
    """

    def mono_ns(self) -> int:
        """Get the current reading of a continuously advancing clock, in nanoseconds.

        Think of it as a stopwatch that is always running.

        Useful for measuring elapsed time, cooldowns, timeouts, and snapshot age
        (such as checking whether a saved `GameState` is still fresh). Changing
        your computer's date, time, or timezone will never affect this clock.

        **JavaScript equivalent:** `performance.now()`, but returning integer
        nanoseconds instead of floating-point milliseconds.

        **Units:**
        - `1 second` = `1_000_000_000` nanoseconds (`1e9`)
        - `1 millisecond` = `1_000_000` nanoseconds (`1e6`)

        Returns:
            Current monotonic stopwatch reading in nanoseconds (`int`). Only
            differences between two readings are meaningful — the starting value
            is arbitrary.

        Example:
            ```python
            start = bot.clock.mono_ns()

            # Do some work...

            elapsed_ms = (bot.clock.mono_ns() - start) / 1_000_000
            print(f"Took {elapsed_ms:.1f} ms")
            ```
        """
        ...

    def wall_ns(self) -> int:
        """Get the current real-world calendar time as Unix epoch nanoseconds.

        Think of it as the clock on your wall. Use this when you want a human-
        readable timestamp for logs or saving records.

        **JavaScript equivalent:** `Date.now()`, multiplied by `1_000_000` to get
        nanoseconds instead of milliseconds.

        Returns:
            Nanoseconds since January 1, 1970 UTC (`int`).

        Example:
            ```python
            import datetime

            now_s = bot.clock.wall_ns() / 1_000_000_000
            print(datetime.datetime.fromtimestamp(now_s))
            ```

        Note:
            Do **not** use `wall_ns()` for cooldowns, timeouts, or snapshot age.
            Windows time sync (NTP) or daylight saving adjustments can jump wall
            time forward or backward. Use `mono_ns()` for elapsed time instead.
        """
        ...


class SystemClock:
    """Default real-time clock backed by the operating system.

    Created automatically by `WowSDK()` when you do not pass a custom `clock`.
    Uses Python's high-resolution stopwatch (`time.perf_counter_ns`) for
    `mono_ns()` and system calendar time (`time.time_ns`) for `wall_ns()`.
    """

    def mono_ns(self) -> int:
        """Get the current OS stopwatch reading in nanoseconds.

        Think of it as a continuously running stopwatch unaffected by system
        clock or timezone changes.

        **JavaScript equivalent:** `performance.now()`, measured in integer
        nanoseconds instead of milliseconds.

        **Units:**
        - `1 second` = `1_000_000_000` nanoseconds
        - `1 millisecond` = `1_000_000` nanoseconds

        Returns:
            Monotonic timestamp in nanoseconds (`int`). Subtract two readings to
            measure elapsed time.
        """
        return time.perf_counter_ns()

    def wall_ns(self) -> int:
        """Get the current OS calendar time in Unix epoch nanoseconds.

        **JavaScript equivalent:** `Date.now() * 1_000_000`.

        Returns:
            Nanoseconds since January 1, 1970 UTC (`int`). Use for logs, not
            timeouts or cooldown timers.
        """
        return time.time_ns()


class ManualClock:
    """Controllable fake clock that stays frozen until you call `advance()`.

    Pass this into `WowSDK(actuator=FakeActuator(), clock=ManualClock())` when
    writing offline tests. Time never drifts while a test runs, so freshness
    checks, rate limits, and timeouts behave identically on every machine.

    **JavaScript equivalent:** Jest/Vitest fake timers (`vi.useFakeTimers()` +
    `vi.advanceTimersByTime()`).

    Example:
        ```python
        clock = ManualClock()
        clock.advance(500_000_000)  # Jump forward by 500 ms (0.5 seconds)
        print(clock.mono_ns())      # 500000000
        ```
    """

    def __init__(self, mono_ns: int = 0, wall_ns: int = 1_793_000_000_000_000_000) -> None:
        """Create a frozen manual clock at the given starting timestamps.

        Args:
            mono_ns: Starting stopwatch value in nanoseconds (default `0`).
            wall_ns: Starting Unix epoch calendar time in nanoseconds (default
                `1_793_000_000_000_000_000`).
        """
        self._mono = mono_ns
        self._wall = wall_ns

    def mono_ns(self) -> int:
        """Return the current frozen stopwatch value in nanoseconds.

        Only changes when `advance()` is called.
        """
        return self._mono

    def wall_ns(self) -> int:
        """Return the current frozen calendar time in Unix epoch nanoseconds.

        Only changes when `advance()` is called.
        """
        return self._wall

    def advance(self, ns: int) -> None:
        """Move both `mono_ns()` and `wall_ns()` forward by `ns` nanoseconds.

        Useful in offline tests to simulate time passing without actually
        sleeping (for example, testing that a snapshot turns stale after 1.5 s).

        Args:
            ns: Nanoseconds to add to both clocks. Pass `1_000_000` for 1 ms,
                `500_000_000` for 0.5 s, or `1_500_000_000` for 1.5 s.

        Example:
            ```python
            clock = ManualClock()
            clock.advance(1_600_000_000)  # 1.6 seconds later -> snapshot is now stale
            ```
        """
        self._mono += ns
        self._wall += ns
