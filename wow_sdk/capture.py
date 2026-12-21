"""Win32 game window discovery and Windows Graphics Capture (WGC) frame source."""

from __future__ import annotations

import ctypes
import ctypes.wintypes as wt
import logging
import sys
import threading
from collections.abc import Callable
from dataclasses import dataclass
from pathlib import Path
from typing import Any

import numpy as np

from .clock import Clock
from .slot import Latest

logger = logging.getLogger(__name__)

DEFAULT_WOW_DIR = Path(r"C:\Program Files (x86)\World of Warcraft\_forever_")
GAME_TITLE = "World of Warcraft"
_PROCESS_QUERY_LIMITED_INFORMATION = 0x1000

FindWindow = Callable[[], int | None]


@dataclass(frozen=True, slots=True)
class GameWindow:
    """Metadata for a visible top-level World of Warcraft window (Win32 only)."""

    hwnd: int
    """Windows handle (`HWND`) identifying the window."""
    pid: int
    """Operating system process ID (`PID`)."""
    exe: str
    """Full path to the running executable (empty string if unreadable)."""
    client_w: int
    """Client area width in pixels."""
    client_h: int
    """Client area height in pixels."""


def _exe_path(pid: int) -> str:
    if sys.platform != "win32":
        return ""
    kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)
    kernel32.OpenProcess.argtypes = (wt.DWORD, wt.BOOL, wt.DWORD)
    kernel32.OpenProcess.restype = wt.HANDLE
    kernel32.QueryFullProcessImageNameW.argtypes = (wt.HANDLE, wt.DWORD, wt.LPWSTR, ctypes.POINTER(wt.DWORD))
    kernel32.CloseHandle.argtypes = (wt.HANDLE,)
    h = kernel32.OpenProcess(_PROCESS_QUERY_LIMITED_INFORMATION, False, pid)
    if not h:
        return ""
    try:
        buf = ctypes.create_unicode_buffer(1024)
        size = wt.DWORD(len(buf))
        if kernel32.QueryFullProcessImageNameW(h, 0, buf, ctypes.byref(size)):
            return buf.value
        return ""
    finally:
        kernel32.CloseHandle(h)


def find_game_windows() -> list[GameWindow]:
    """Enumerate visible top-level World of Warcraft windows (Win32 only)."""
    if sys.platform != "win32":
        return []
    user32 = ctypes.WinDLL("user32", use_last_error=True)
    found: list[GameWindow] = []

    @ctypes.WINFUNCTYPE(wt.BOOL, wt.HWND, wt.LPARAM)
    def cb(hwnd: int, _lparam: int) -> bool:
        if not user32.IsWindowVisible(hwnd):
            return True
        n = user32.GetWindowTextLengthW(hwnd)
        title = ctypes.create_unicode_buffer(n + 1)
        user32.GetWindowTextW(hwnd, title, n + 1)
        if title.value != GAME_TITLE:
            return True
        pid = wt.DWORD()
        user32.GetWindowThreadProcessId(hwnd, ctypes.byref(pid))
        rect = wt.RECT()
        user32.GetClientRect(hwnd, ctypes.byref(rect))
        found.append(GameWindow(
            int(hwnd), pid.value, _exe_path(pid.value), rect.right - rect.left, rect.bottom - rect.top))
        return True

    user32.IsWindowVisible.argtypes = (wt.HWND,)
    user32.GetWindowTextLengthW.argtypes = (wt.HWND,)
    user32.GetWindowTextW.argtypes = (wt.HWND, wt.LPWSTR, ctypes.c_int)
    user32.GetWindowThreadProcessId.argtypes = (wt.HWND, ctypes.POINTER(wt.DWORD))
    user32.GetClientRect.argtypes = (wt.HWND, ctypes.POINTER(wt.RECT))
    user32.EnumWindows(cb, 0)
    return found


def verify_game_window(hwnd: int) -> tuple[int, int, str] | None:
    """Verify `hwnd` is the sole visible, unminimised WoW: Forever (`_forever_\\wow.exe`) window.

    Returns `(hwnd, pid, casefolded_exe)` on success, or `None` if unverified or ambiguous.
    """
    windows = find_game_windows()
    if len(windows) != 1:
        return None
    window = windows[0]
    exe = Path(window.exe)
    if (window.hwnd != hwnd or not window.pid or not window.exe or "_forever_" not in exe.as_posix().lower().split("/")
            or exe.name.lower() != "wow.exe" or min(window.client_w, window.client_h) <= 0 or is_minimised(hwnd)):
        return None
    return window.hwnd, window.pid, window.exe.casefold()


def find_forever_window() -> GameWindow | None:
    """Find the visible World of Warcraft window running from a `_forever_` folder.

    Returns:
        A `GameWindow` with `hwnd`, `pid`, `exe`, and client size, or `None` if
        no matching WoW: Forever window is currently open (or on non-Windows).
    """
    wins = find_game_windows()
    forever = [w for w in wins if "_forever_" in w.exe.lower()]
    if forever:
        return forever[0]
    unknown = [w for w in wins if not w.exe]
    return unknown[0] if len(wins) == 1 and unknown else None


def find_window_by_title(substring: str) -> int | None:
    """Find the first visible top-level Windows window whose title contains `substring`.

    Used when you pass `WowSDK(window_title=...)` for read-only capture of a
    test window or video player.

    Args:
        substring: Case-sensitive text to look for inside the window title.

    Returns:
        Windows handle (`HWND` as `int`) of the first matching window, or `None`
        if none matched (or on non-Windows).
    """
    if sys.platform != "win32":
        return None
    user32 = ctypes.WinDLL("user32", use_last_error=True)
    hits: list[int] = []

    @ctypes.WINFUNCTYPE(wt.BOOL, wt.HWND, wt.LPARAM)
    def cb(hwnd: int, _lparam: int) -> bool:
        if user32.IsWindowVisible(hwnd):
            n = user32.GetWindowTextLengthW(hwnd)
            title = ctypes.create_unicode_buffer(n + 1)
            user32.GetWindowTextW(hwnd, title, n + 1)
            if substring in title.value:
                hits.append(int(hwnd))
                return False
        return True

    user32.EnumWindows(cb, 0)
    return hits[0] if hits else None


def is_foreground(hwnd: int | None) -> bool:
    """Return `True` if `hwnd` is currently the foreground Windows window."""
    if hwnd is None or sys.platform != "win32":
        return False
    user32 = ctypes.windll.user32
    user32.GetForegroundWindow.restype = wt.HWND
    return user32.GetForegroundWindow() == hwnd


def is_minimised(hwnd: int) -> bool:
    """Return `True` if `hwnd` is currently minimised (iconic)."""
    if sys.platform != "win32":
        return False
    user32 = ctypes.windll.user32
    user32.IsIconic.argtypes = (wt.HWND,)
    return bool(user32.IsIconic(hwnd))


@dataclass(frozen=True, slots=True)
class Frame:
    """One raw screenshot captured from WoW, along with its ID and timestamps.

    Returned by `bot.latest_frame_packet()`. Most scripts only need `bot.state()`
    (already decoded), or `bot.latest_frame()` if you just want the BGR image.
    """

    frame_id: int
    """Increasing frame number (`1, 2, 3, ...`) assigned by the capture source."""
    t_glass_ns: int
    """Monotonic stopwatch timestamp (in nanoseconds) when this frame was captured."""
    wall_ms: float
    """Approximate Unix epoch calendar timestamp in milliseconds (like `Date.now()`)."""
    image: np.ndarray
    """Raw pixel array with shape `(height, width, 4)` in BGRA `uint8` format."""
    source: str = "capture"
    """Which capture backend produced this frame (for example `"capture.window"`)."""
    capture_identity: object = None
    """Internal identity token tying this frame to a verified capture session."""

    @property
    def width(self) -> int:
        """Frame width in pixels."""
        return int(self.image.shape[1])

    @property
    def height(self) -> int:
        """Frame height in pixels."""
        return int(self.image.shape[0])


class FrameSourceBase:
    """Shared bookkeeping for frame sources: monotonic ids, Latest slot, and stall detection."""

    SOURCE = "capture"

    def __init__(self, clock: Clock, slot: Latest[Frame], *, stall_s: float | None = 5.0) -> None:
        self.clock, self.slot, self.frame_id = clock, slot, 0
        self.last_ready_ns: int | None = None
        self.size: tuple[int, int] | None = None
        self.error: str | None = "not started"
        self.stall_ns: int | None = None if stall_s is None else int(stall_s * 1e9)
        self._started_ns = 0

    def emit(self, image: np.ndarray, t_glass_ns: int, t_ready_ns: int, *, identity: object = None) -> Frame:
        """Wrap `image` in a `Frame`, store it in `slot`, clear `error`, and return the `Frame`."""
        self.frame_id += 1
        wall_ms = (self.clock.wall_ns() - (self.clock.mono_ns() - t_glass_ns)) / 1e6
        frame = Frame(self.frame_id, t_glass_ns, wall_ms, image, self.SOURCE, identity)
        self.slot.put(frame)
        self.last_ready_ns = t_ready_ns
        self.size = (frame.width, frame.height)
        self.error = None
        return frame

    def age_ms(self) -> float | None:
        """Milliseconds since the last emitted frame, or `None` before the first frame."""
        return None if self.last_ready_ns is None else (self.clock.mono_ns() - self.last_ready_ns) / 1e6

    def stalled(self, minimised: bool) -> bool:
        """True if no frame arrived for `stall_ns` since start/last frame while window is visible."""
        if self.stall_ns is None or minimised:
            return False
        since = max(self._started_ns, self.last_ready_ns or 0)
        return self.clock.mono_ns() - since > self.stall_ns


class WindowCaptureSource(FrameSourceBase):
    """Live Windows Graphics Capture source with stall detection and auto-restart."""

    SOURCE = "capture.window"

    def __init__(
        self, clock: Clock, slot: Latest[Frame], find: FindWindow, max_hz: float = 30.0,
        *, what: str = "game window", stall_s: float | None = 5.0,
    ) -> None:
        super().__init__(clock, slot, stall_s=stall_s)
        self.find, self.what, self.interval_ms = find, what, max(1, round(1000 / max_hz))
        self._control: Any = None
        self._capturing, self._stop = threading.Event(), threading.Event()
        self._thread = threading.Thread(target=self._supervise, name="capture-supervisor", daemon=True)
        self.error = f"{what} not found"
        self._hwnd: int | None = None
        self._stalled_since: int | None = None
        self.identity: tuple[object, tuple[int, int, str] | None] | None = None

    @property
    def healthy(self) -> bool:
        """`True` when the supervisor thread is alive, actively capturing, and `error` is `None`."""
        return self._thread.is_alive() and self._capturing.is_set() and self.error is None

    def verified_hwnd(self) -> int | None:
        """Return the `HWND` if capture is healthy and matches the unique WoW: Forever window, else `None`."""
        if self.identity is None or self.identity[1] is None or not self.healthy:
            return None
        window = self.identity[1]
        return window[0] if verify_game_window(window[0]) == window else None

    def start(self) -> None:
        """Start the background capture supervisor thread (safe to call if already running)."""
        if not self._thread.is_alive():
            self._stop.clear()
            self._thread = threading.Thread(target=self._supervise, name="capture-supervisor", daemon=True)
            self._thread.start()

    def stop(self) -> None:
        """Stop capturing and join the supervisor thread (waits up to 3.0 s)."""
        self._stop.set()
        if self._thread.is_alive():
            self._thread.join(timeout=3.0)
            if self._thread.is_alive():
                raise RuntimeError("capture supervisor did not stop")
        self._stop_capture()
        self.error = "stopped"

    def _supervise(self) -> None:
        while not self._stop.is_set():
            if self._capturing.is_set():
                self._watchdog()
            if not self._capturing.is_set():
                hwnd = self.find()
                if hwnd is None:
                    self.error = f"{self.what} not found"
                    self._stalled_since = None
                else:
                    try:
                        self._start_capture(hwnd)
                    except Exception:
                        self._stop_capture()
                        self.error = "capture failed to start"
                        logger.warning("capture failed to start")
            self._stop.wait(1.0)

    def _watchdog(self) -> None:
        now = self.clock.mono_ns()
        if self._stalled_since is not None and self.last_ready_ns is not None and self.last_ready_ns > self._started_ns:
            secs = (now - self._stalled_since) / 1e9
            logger.info("capture recovered after %.0f s", secs)
            self._stalled_since = None
            self.error = None
        if self._hwnd is not None and self.find() != self._hwnd:
            self._stop_capture()
            self.error = "capture window changed"
            return
        if self._hwnd is None or not self.stalled(is_minimised(self._hwnd)):
            return
        if self._stalled_since is None:
            self._stalled_since = now
            logger.warning("capture stalled: no frames for %.0f s with %s open; restarting capture",
                           (self.stall_ns or 0) / 1e9, self.what)
        self._stop_capture()
        self.error = "capture stalled; restarting"

    def _start_capture(self, hwnd: int) -> None:
        if sys.platform != "win32":
            self.error = "window capture requires Windows"
            return
        from windows_capture import WindowsCapture

        self._stop_capture()
        identity = (object(), verify_game_window(hwnd))
        self.identity = identity
        cap = WindowsCapture(cursor_capture=False, draw_border=False, window_hwnd=hwnd,
                             minimum_update_interval=self.interval_ms)

        def on_frame_arrived(frame: Any, _control: Any) -> None:
            if self._stop.is_set() or self.identity is not identity:
                return
            t_captured = self.clock.mono_ns()
            image = np.array(frame.frame_buffer)
            t_ready = self.clock.mono_ns()
            self.emit(image, t_glass_ns=t_captured, t_ready_ns=t_ready, identity=identity)

        def on_closed() -> None:
            if self.identity is not identity:
                return
            self.identity = None
            self._capturing.clear()
            if not self._stop.is_set() and self._stalled_since is None:
                self.error = f"{self.what} closed"
                logger.warning("capture ended: %s closed", self.what)

        cap.event(on_frame_arrived)
        cap.event(on_closed)
        try:
            self._control = cap.start_free_threaded()
        except Exception as exc:
            self.error = f"capture failed to start: {exc}"
            return
        self._hwnd = hwnd
        self._started_ns = self.clock.mono_ns()
        if self.identity is not identity:
            self._stop_capture()
            return
        self._capturing.set()
        if self._stalled_since is None:
            self.error = None
        logger.info("capturing %s (hwnd=%s, max_hz=%.1f)", self.what, hwnd, round(1000 / self.interval_ms, 1))

    def _stop_capture(self) -> None:
        self.identity = None
        if self._control is not None:
            try:
                self._control.stop()
            except Exception:
                pass
            self._control = None
        self._capturing.clear()
