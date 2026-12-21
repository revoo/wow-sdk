"""Key actuation (Win32 SendInput scan codes + FakeActuator) and global kill-hotkey thread."""

from __future__ import annotations

import ctypes
import sys
import threading
from collections.abc import Callable
from ctypes import wintypes
from typing import Any, Literal

from .keys import VK, Hotkey

TAP_HOLD_S, INPUT_KEYBOARD, KEYEVENTF_KEYUP, KEYEVENTF_SCANCODE, MAPVK_VK_TO_VSC = 0.03, 1, 0x2, 0x8, 0
MODIFIER_VKS = (0x10, 0x11, 0x12, 0x5B, 0x5C)
WM_HOTKEY, WM_QUIT, MOD_NOREPEAT = 0x0312, 0x0012, 0x4000


class KEYBDINPUT(ctypes.Structure):
    _fields_ = [("wVk", wintypes.WORD), ("wScan", wintypes.WORD), ("dwFlags", wintypes.DWORD),
                ("time", wintypes.DWORD), ("dwExtraInfo", ctypes.c_size_t)]


class MOUSEINPUT(ctypes.Structure):
    _fields_ = [("dx", wintypes.LONG), ("dy", wintypes.LONG), ("mouseData", wintypes.DWORD),
                ("dwFlags", wintypes.DWORD), ("time", wintypes.DWORD), ("dwExtraInfo", ctypes.c_size_t)]


class _U(ctypes.Union):
    _fields_ = [("ki", KEYBDINPUT), ("mi", MOUSEINPUT)]


class INPUT(ctypes.Structure):
    _fields_ = [("type", wintypes.DWORD), ("u", _U)]


class KeyActuator:
    """Base actuator tracking currently held keys for deterministic release_all()."""

    kind: Literal["fake", "live"]
    """Actuator backend kind: `"fake"` (in-memory test double) or `"live"` (Win32 SendInput)."""

    def __init__(self) -> None:
        self.lock = threading.RLock()
        self.held: set[str] = set()
        self.release_uncertain: set[str] = set()

    def _down(self, key: str) -> None:
        raise NotImplementedError

    def _up(self, key: str) -> None:
        raise NotImplementedError

    def focused(self) -> bool:
        """Return `True` if the target game window currently holds keyboard focus."""
        raise NotImplementedError

    def hands_off(self) -> bool:
        """Return `True` when no user modifier keys (Ctrl/Alt/Shift/Win) are held down."""
        return True

    def hold(self, key: str) -> None:
        """Press and track `key` as held if not already in `held`."""
        with self.lock:
            if key not in self.held:
                self._down(key)
                self.held.add(key)

    def let_go(self, key: str) -> None:
        """Release `key` if held. Adds `key` to `release_uncertain` if release raises."""
        with self.lock:
            if key in self.held:
                try:
                    self._up(key)
                except Exception:
                    self.release_uncertain.add(key)
                    raise
                self.held.discard(key)

    def tap(self, key: str) -> None:
        """Press and immediately release `key`. Raises `ValueError` if already held."""
        with self.lock:
            if key in self.held:
                raise ValueError("key already held")
            self.hold(key)
            self.let_go(key)

    def _paste(self) -> None:
        self.hold("ctrl")
        try:
            self.tap("v")
        finally:
            self.let_go("ctrl")

    def release_all(self) -> list[str]:
        """Attempt to release every key in `held`. Returns released keys or raises `ExceptionGroup` on failure."""
        with self.lock:
            released: list[str] = []
            errors: list[Exception] = []
            for key in sorted(self.held):
                try:
                    self.let_go(key)
                    released.append(key)
                except Exception as error:
                    errors.append(error)
            if errors:
                raise ExceptionGroup("key releases failed", errors)
            return released


class FakeActuator(KeyActuator):
    """In-memory fake keyboard that records key presses for offline tests without touching Windows.

    Pass into `WowSDK(actuator=FakeActuator(), clock=ManualClock())` to test
    your code safely without running WoW or sending real OS input. After running
    your logic, inspect `.tapped`, `.pressed`, `.released`, `.events`, or `.held`.

    Example:
        ```python
        fake = FakeActuator()
        clock = ManualClock()
        with WowSDK(actuator=fake, clock=clock) as bot:
            ...
        print("Keys tapped:", fake.tapped)
        ```
    """

    kind = "fake"

    def __init__(self, *, focused: bool = True, hands_off: bool = True) -> None:
        """Create a fake keyboard recorder for offline tests.

        Args:
            focused: Initial simulated window focus state (default `True`). Set
                `fake.is_focused = False` in a test to simulate alt-tabbing away.
            hands_off: Initial simulated human modifier state (default `True`).
                Set `fake.is_hands_off = False` to simulate holding Ctrl/Shift/Alt.
        """
        super().__init__()
        self.is_focused, self.is_hands_off = focused, hands_off
        self.pressed: list[str] = []
        """Every key-down recorded, in chronological order (for example `["1", "w"]`)."""
        self.released: list[str] = []
        """Every key-up recorded, in chronological order."""
        self.tapped: list[str] = []
        """Every completed `tap()` call, in chronological order."""
        self.events: list[tuple[str, str]] = []
        """Full chronological log of `("down", key)` and `("up", key)` transitions."""

    def _down(self, key: str) -> None:
        self.pressed.append(key)
        self.events.append(("down", key))

    def _up(self, key: str) -> None:
        self.released.append(key)
        self.events.append(("up", key))

    def tap(self, key: str) -> None:
        """Record a down/up transition for `key` and append it to `self.tapped`."""
        with self.lock:
            super().tap(key)
            self.tapped.append(key)

    def focused(self) -> bool:
        """Return the simulated focus flag (`self.is_focused`)."""
        return self.is_focused

    def hands_off(self) -> bool:
        """Return the simulated hands-off flag (`self.is_hands_off`)."""
        return self.is_hands_off


class _LiveActuator(KeyActuator):
    """Sends hardware scan-code key events to the game window via Win32 SendInput."""

    kind = "live"

    def __init__(self, find_window: Callable[[], int | None]) -> None:
        super().__init__()
        if sys.platform != "win32":
            raise RuntimeError("Live input requires Windows")
        self.user32: Any = ctypes.WinDLL("user32", use_last_error=True)
        self.user32.SendInput.argtypes = [wintypes.UINT, ctypes.POINTER(INPUT), ctypes.c_int]
        self.user32.GetForegroundWindow.restype = wintypes.HWND
        self.find_window, self.sent = find_window, 0

    def focused(self) -> bool:
        hwnd = self.find_window()
        fg = self.user32.GetForegroundWindow()
        return hwnd is not None and fg is not None and int(fg) == hwnd

    def hands_off(self) -> bool:
        if sys.platform != "win32":
            return True
        return not any(self.user32.GetAsyncKeyState(vk) & 0x8000 for vk in MODIFIER_VKS)

    def _paste(self) -> None:
        # Send the chord in one batch so the SDK's own Ctrl does not trip hands_off().
        keys = (0x11, VK["v"], VK["v"], 0x11)
        inputs = (INPUT * 4)()
        for i, vk in enumerate(keys):
            scan = self.user32.MapVirtualKeyW(vk, MAPVK_VK_TO_VSC)
            flags = KEYEVENTF_SCANCODE | (KEYEVENTF_KEYUP if i >= 2 else 0)
            inputs[i] = INPUT(type=INPUT_KEYBOARD, u=_U(ki=KEYBDINPUT(0, scan, flags, 0, 0)))
        if not self.focused() or not self.hands_off():
            raise RuntimeError("paste focus or modifiers changed")
        sent = self.user32.SendInput(4, inputs, ctypes.sizeof(INPUT))
        self.sent += sent
        if sent != 4:
            if sent == 2:
                self.held.add("v")
            if sent:
                self.held.add("ctrl")
            raise OSError("partial paste")

    def _send(self, key: str, up: bool) -> None:
        if sys.platform != "win32":
            raise RuntimeError("Live input requires Windows")
        vk = 0x11 if up and key == "ctrl" else VK.get(key.lower())
        if vk is None:
            raise ValueError(f"unknown key: {key!r}")
        if not up and (not self.focused() or not self.hands_off()):
            raise RuntimeError("window identity, focus or modifiers changed before input")
        scan = self.user32.MapVirtualKeyW(vk, MAPVK_VK_TO_VSC)
        flags = KEYEVENTF_SCANCODE | (KEYEVENTF_KEYUP if up else 0)
        inp = INPUT(type=INPUT_KEYBOARD, u=_U(ki=KEYBDINPUT(0, scan, flags, 0, 0)))
        if self.user32.SendInput(1, ctypes.byref(inp), ctypes.sizeof(INPUT)) != 1:
            raise OSError(f"SendInput failed: {ctypes.get_last_error()}")
        self.sent += 1

    def _down(self, key: str) -> None:
        self._send(key, up=False)

    def _up(self, key: str) -> None:
        self._send(key, up=True)


class Hotkeys:
    """Global Win32 `RegisterHotKey` listener running on its own daemon thread.

    Used internally by `WowSDK(live=True)` to watch the kill hotkey (`ctrl+0` by default)
    even if your main loop or network call is blocked.
    """

    def __init__(
        self, bindings: dict[str, Hotkey], handlers: dict[str, Callable[[], object]],
        on_error: Callable[[str], object] = print,
    ) -> None:
        """Register hotkey `bindings` paired with zero-arg `handlers` (names present in both dicts)."""
        self.bindings = {k: v for k, v in bindings.items() if k in handlers}
        self.handlers, self.on_error = handlers, on_error
        self.thread_id: int | None = None
        self.failed: set[str] = set()
        self._ready = threading.Event()
        self.registered: set[str] = set()
        self._timed_out = False
        self._stop = threading.Event()
        self._thread = threading.Thread(target=self._run, name="hotkeys", daemon=True)

    def start(self) -> None:
        """Start the listener thread and wait up to 2.0 s for hotkey registration."""
        if self._thread.ident is None:
            self._thread.start()
            self._timed_out = not self._ready.wait(2.0)

    def healthy(self, name: str) -> bool:
        """Return `True` if the thread is alive, startup did not time out, and `name` registered."""
        return self.alive and self._ready.is_set() and not self._timed_out and name in self.registered

    @property
    def alive(self) -> bool:
        """`True` while the listener background thread is running."""
        return self._thread.is_alive()

    def stop(self) -> None:
        """Signal the listener thread to unregister hotkeys and exit (waits up to 2.0 s)."""
        self._stop.set()
        if sys.platform == "win32" and self.thread_id is not None:
            ctypes.windll.user32.PostThreadMessageW(self.thread_id, WM_QUIT, 0, 0)
        if self._thread.is_alive():
            self._thread.join(2.0)
            if self._thread.is_alive():
                raise RuntimeError("kill listener did not stop")

    def _run(self) -> None:
        if sys.platform != "win32":
            self._ready.set()
            return
        user32 = ctypes.windll.user32
        self.thread_id = int(ctypes.windll.kernel32.GetCurrentThreadId())
        msg = wintypes.MSG()
        user32.PeekMessageW(ctypes.byref(msg), None, 0, 0, 0)
        names = list(self.bindings)
        for i, name in enumerate(names, start=1):
            hk = self.bindings[name]
            if not user32.RegisterHotKey(None, i, hk.mods | MOD_NOREPEAT, hk.vk):
                self.failed.add(name)
                self.on_error(f"hotkey {hk.text} ({name}) was refused by Windows")
            else:
                self.registered.add(name)
        self._ready.set()
        while not self._stop.is_set() and user32.GetMessageW(ctypes.byref(msg), None, 0, 0) > 0:
            if msg.message == WM_HOTKEY and 1 <= msg.wParam <= len(names):
                try:
                    self.handlers[names[msg.wParam - 1]]()
                except Exception as exc:
                    self.on_error(f"hotkey {names[msg.wParam - 1]}: {exc}")
        for i in range(1, len(names) + 1):
            user32.UnregisterHotKey(None, i)
