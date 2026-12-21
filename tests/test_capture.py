"""Unit tests for wow_sdk.capture (stall watchdog and frame emission)."""

from __future__ import annotations

import numpy as np
import pytest

from wow_sdk.capture import (
    Frame,
    FrameSourceBase,
    WindowCaptureSource,
    find_forever_window,
    find_window_by_title,
)
from wow_sdk.clock import ManualClock
from wow_sdk.slot import Latest


def test_frame_dimensions() -> None:
    img = np.zeros((100, 200, 4), dtype=np.uint8)
    f = Frame(frame_id=1, t_glass_ns=10, wall_ms=1000.0, image=img)
    assert (f.width, f.height) == (200, 100)


def test_frame_source_stalled_watchdog() -> None:
    clock = ManualClock(mono_ns=1_000_000_000)
    slot: Latest[Frame] = Latest()
    src = FrameSourceBase(clock, slot, stall_s=5.0)
    src._started_ns = clock.mono_ns()

    assert src.age_ms() is None
    assert src.stalled(minimised=False) is False

    # 4.9s without frames: not stalled yet
    clock.advance(4_900_000_000)
    assert src.stalled(minimised=False) is False

    # Past 5.0s: stalled when visible, NOT stalled when minimised
    clock.advance(200_000_000)
    assert src.stalled(minimised=False) is True
    assert src.stalled(minimised=True) is False

    # Emitting a fresh frame clears stall and updates slot/age_ms
    img = np.zeros((60, 80, 4), dtype=np.uint8)
    t_now = clock.mono_ns()
    emitted = src.emit(img, t_glass_ns=t_now - 2_000_000, t_ready_ns=t_now)
    assert emitted.frame_id == 1
    assert src.age_ms() == pytest.approx(0.0)
    assert src.stalled(minimised=False) is False
    ver, got = slot.get()
    assert ver == 1 and got is emitted

    clock.advance(6_000_000_000)
    assert src.age_ms() == pytest.approx(6000.0)
    assert src.stalled(minimised=False) is True

    # Disabled stall watchdog (stall_s=None) never trips
    no_stall = FrameSourceBase(clock, slot, stall_s=None)
    no_stall._started_ns = 0
    assert no_stall.stalled(minimised=False) is False


def test_capture_source_and_linux_guards() -> None:
    clock = ManualClock()
    slot: Latest[Frame] = Latest()
    wcap = WindowCaptureSource(clock, slot, lambda: None, max_hz=30.0)
    assert wcap.interval_ms == 33
    import sys

    if sys.platform != "win32":
        assert find_forever_window() is None
        assert find_window_by_title("World of Warcraft") is None


def test_restarted_capture_clears_stall_only_after_new_frame() -> None:
    clock = ManualClock(mono_ns=100)
    source = WindowCaptureSource(clock, Latest(), lambda: None, max_hz=30.0)
    source._stalled_since = 20
    source._started_ns = 90
    source.error = "capture stalled; restarting"
    source._watchdog()
    assert source.error
    source.emit(np.zeros((8, 8, 4), dtype=np.uint8), 100, 100)
    source._watchdog()
    assert source.error is None


def test_window_capture_timestamps_from_sdk_clock_not_wgc_timespan(monkeypatch: pytest.MonkeyPatch) -> None:
    """WGC `frame.timespan` can skew ahead of `clock.mono_ns()`; live frames must use the SDK clock."""
    import sys
    import types

    callbacks: dict[str, object] = {}

    class FakeControl:
        def stop(self) -> None:
            pass

    class FakeWindowsCapture:
        def __init__(self, **_kwargs: object) -> None:
            pass

        def event(self, fn: object) -> object:
            callbacks[getattr(fn, "__name__", "")] = fn
            return fn

        def start_free_threaded(self) -> FakeControl:
            return FakeControl()

    fake_mod = types.ModuleType("windows_capture")
    fake_mod.WindowsCapture = FakeWindowsCapture  # type: ignore[attr-defined]
    monkeypatch.setitem(sys.modules, "windows_capture", fake_mod)
    monkeypatch.setattr("wow_sdk.capture.sys.platform", "win32")
    monkeypatch.setattr("wow_sdk.capture.verify_game_window", lambda hwnd: (hwnd, 42, "wow.exe"))

    clock = ManualClock(mono_ns=5_000_000_000)
    slot: Latest[Frame] = Latest()
    source = WindowCaptureSource(clock, slot, lambda: 123, max_hz=30.0)
    source._start_capture(123)

    on_frame = callbacks["on_frame_arrived"]
    assert callable(on_frame)
    # Simulate WGC reporting a DWM timestamp 50 ms in the future relative to `clock.mono_ns()`.
    fake_frame = types.SimpleNamespace(
        frame_buffer=np.zeros((16, 16, 4), dtype=np.uint8),
        timespan=(5_050_000_000) // 100,
    )
    on_frame(fake_frame, None)

    _, emitted = slot.get()
    assert emitted is not None
    assert emitted.t_glass_ns == 5_000_000_000
    assert 0 <= clock.mono_ns() - emitted.t_glass_ns <= 1_500_000_000
