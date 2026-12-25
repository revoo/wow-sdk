"""Main entry point (`WowSDK`) for reading WoW: Forever game state and sending guarded input.

Start every script with `with WowSDK() as bot:`. By default, `WowSDK()` runs in
**read-only mode** — it observes WoW without ever pressing a key.

Live input requires three deliberate steps:
1. Pass `live=True` when creating `WowSDK(live=True)` (Windows only).
2. Focus the verified WoW: Forever window with chat closed and hands off modifiers.
3. Call `bot.arm()` and verify `bot.armed` is `True`.
"""

from __future__ import annotations

import re
import sys
import threading
import time
from collections import deque
from collections.abc import Callable
from contextlib import AbstractContextManager, nullcontext
from dataclasses import dataclass
from pathlib import Path
from typing import Literal

import numpy as np

from .actuator import TAP_HOLD_S, FakeActuator, Hotkeys, KeyActuator, _LiveActuator
from .capture import Frame, WindowCaptureSource, find_forever_window, find_window_by_title, is_foreground
from .chatlink import PartyMessage
from .clipboard import clipboard_matches, party_clipboard
from .clock import Clock, ManualClock, SystemClock
from .interlocks import Interlocks
from .keys import VK, MoveKeys, parse_hotkey
from .navmesh import NavMesh, NavMeshStore, Route
from .slot import Latest
from .statebridge import StateBridgeWorker
from .types import GameState, Point
from .walker import MeshSteering, Release, Rounder, Steering, steer_to

CastUnit = Literal["player", "party1", "party1target"]
# Letters first, so no slot numbers. No brackets, semicolons or slashes, so nothing but a name gets through.
SPELL_NAME = re.compile(r"[A-Za-z][A-Za-z':-]*(?: [A-Za-z':-]+)*(?: ?\([A-Za-z0-9 ]{1,20}\))?")
EMOTES = frozenset(
    "applaud beckon blush bored bow bye charge cheer chicken clap congratulate cower cry cuddle curtsey dance drool "
    "flex flirt gasp giggle grin happy hello hug hungry joke kiss kneel laugh lost love moo no nod panic pat point "
    "poke purr rofl roar sad salute scared shrug shy sigh silly sit sleep smile snicker sniff soothe stand stare "
    "surprised taunt tease thank thirsty tickle tired train victory violin wave welcome whistle wink yawn".split())
"""Emotes `bot.emote()` accepts. None of them doubles as a chat command."""

WalkResult = Literal["arrived", "stuck", "interrupted", "timeout", "disarmed", "no_position"]


@dataclass(frozen=True, slots=True)
class SDKStatus:
    """Diagnostic health report returned by `bot.status()`.

    Think of this as the SDK's dashboard printout. Whenever `bot.state()`
    returns `None` or `bot.tap()` / `bot.arm()` returns `False`, inspect these
    fields to see *why* without guessing.

    Example:
        ```python
        st = bot.status()
        print("Capturing:", st.capturing, "Fault:", st.observation_fault)
        print("Armed:", st.armed, "Last refusal:", st.last_refusal)
        ```
    """

    capturing: bool
    """Whether the capture pipeline is running cleanly right now.

    `True` when Windows Graphics Capture is healthy (or in an offline
    `FakeActuator` session after `start()`). `False` if WoW isn't found,
    closed, or capture stalled.
    """
    capture_error: str | None
    """Plain-English reason capture isn't healthy (for example `"game window not found"`), or `None` if healthy."""
    protocol: int | None
    """Wire protocol version currently decoding (`2`), or `None` if no fresh state is available."""
    state_age_ms: float | None
    """Age in **milliseconds** of the last valid decoded snapshot, or `None` if none has arrived yet.

    Useful for checking whether frames are arriving smoothly (~33 ms at 30 Hz)
    or approaching the 1,500 ms stale cutoff.
    """
    observation_fault: str | None
    """Why `bot.state()` is currently returning `None`, or `None` when observations are healthy.

    Common values:
    - `"no_observation"` — waiting for the first valid frame after startup or reload.
    - `"decode_loss"` — pixel strip couldn't be found or failed validation (is `StateBridgeSDK` enabled?).
    - `"stale_perception"` — addon counter stopped advancing or last good frame is older than 1,500 ms.
    """
    progressing: bool
    """Whether the addon's in-game render counter is actively advancing across frames.

    `False` means WoW may be frozen, minimized, or stuck on one frame — live
    input refuses to arm until frames are advancing again.
    """
    focused: bool
    """Whether the verified WoW: Forever window currently has Windows keyboard focus."""
    armed: bool
    """Whether input is currently armed and allowed to send keystrokes."""
    generation: int
    """Counter that increments on every `arm()` and `disarm()`.

    Used internally so a delayed action or walk from an earlier armed session
    cannot fire after you disarmed or pressed the kill switch.
    """
    dry_run: bool
    """`True` when observing only (created without `live=True` and without `FakeActuator`)."""
    kill_healthy: bool
    """Whether the global emergency kill hotkey (default `ctrl+0`) is registered and listening.

    Live input refuses to arm if this is `False` (for example, if another app
    already claimed `ctrl+0`).
    """
    held_keys: tuple[str, ...]
    """Sorted tuple of key names the SDK currently believes are held down (empty `()` when idle)."""
    last_refusal: str | None
    """Reason code from the most recent refused `arm()`, `tap()`, `set_held_keys()`, or `send_party()`.

    Common values: `"dry_run"`, `"disarmed"`, `"focus_lost"`, `"chat_open"`,
    `"chat_unknown"`, `"modifiers_down"`, `"rate_limit"`, `"stale_perception"`,
    `"no_progress"`, `"kill_unavailable"`. `None` if no refusal recorded yet.
    """
    last_error: str | None
    """Most recent latched system/cleanup error (for example `"release_uncertain"` or `"input_error"`), or `None`."""
    disarm_reason: str | None
    """Why the session was last disarmed (for example `"manual"`, `"kill"`, `"focus_lost"`, or `"stopped"`)."""
    observation_losses: int
    """How many times healthy observations dropped into a fault state during this session."""
    chat_dropped: int
    """How many incoming party messages were dropped because the 128-message inbox filled up.

    If this grows, call `bot.party_messages()` more frequently in your loop.
    """
    chat_gaps: int
    """Count of skipped wire 2 chat frame numbers (usually caused by brief frame drops)."""
    chat_incomplete: int
    """Count of partial multi-chunk party messages discarded due to timeout, corruption, or reload."""


@dataclass(frozen=True, slots=True)
class InputResult:
    """Audit record of one attempted input call (`tap`, `set_held_keys`, or `send_party`).

    Returned by `bot.recent_input_results()`. Useful for logging and debugging
    what your code tried to press vs. what the SDK allowed or refused.

    Note:
        `sent=True` only proves the keystroke reached Windows (or was recorded
        by `FakeActuator`). It does **not** prove WoW cast a spell or sent a
        chat message — check later `GameState` snapshots for in-game proof.
    """

    id: int
    """Increasing sequence number (`1, 2, 3, ...`) for this `WowSDK` session."""
    t_mono_ns: int
    """Stopwatch timestamp in nanoseconds (`bot.clock.mono_ns()`) when this attempt finished."""
    frame_id: int | None
    """Latest capture `frame_id` when this attempt was recorded, or `None` if no fresh state existed."""
    operation: str
    """Which input method ran: `"tap"`, `"hold"` (from `set_held_keys`), `"send_party"`, `"cast_by_name"`,
    `"use_hearthstone"` or `"emote"`."""
    keys: tuple[str, ...]
    """Sorted tuple of key names involved (empty tuple `()` for `"send_party"`)."""
    sent: bool
    """Whether the input was accepted and delivered (`True`) or refused/failed (`False`)."""
    reason: str | None
    """Refusal or error code when `sent` is `False` (for example `"focus_lost"`), or `None` on success."""
    recorded: bool
    """`True` during offline `FakeActuator` tests; `False` in live or dry-run sessions."""


class _ChatAbort(Exception):
    pass


class WowSDK:
    """Your main handle for observing WoW: Forever and sending guarded keyboard input.

    Think of `WowSDK` as a safe bridge between your Python script and the WoW
    client: in the background it captures the game window, decodes the
    `StateBridgeSDK` pixel strip into typed `GameState` snapshots, and watches
    safety interlocks so your script stays simple and synchronous.

    Always open it with Python's `with` statement so background capture threads
    stop cleanly and any held keys are released automatically if your script
    finishes or crashes.

    **JavaScript equivalent:** `with WowSDK() as bot:` works like a guaranteed
    `try { bot.start(); ... } finally { bot.stop(); }` block.

    Example:
        ```python
        from wow_sdk import WowSDK

        # Read-only by default — safe to run without sending any keystrokes.
        with WowSDK() as bot:
            if bot.wait_until(lambda s: s.target.exists, timeout_s=5.0):
                state = bot.state()
                if state is not None:
                    print("Target:", state.target.name, "HP:", state.target.health_pct)
        ```

    Note:
        Input starts **disarmed** and in **dry-run mode** by default. Even if
        you pass `live=True`, no keys are sent until you explicitly call
        `bot.arm()` while WoW is focused.
    """

    def __init__(
        self,
        navmesh_dir: Path | str | None = None,
        move_keys: MoveKeys | None = None,
        kill_hotkey: str = "ctrl+0",
        max_hz: float = 30.0,
        actuator: FakeActuator | None = None,
        clock: Clock | None = None,
        window_title: str | None = None,
        *,
        live: bool = False,
        cap_s: float | None = None,
    ) -> None:
        """Create and configure a `WowSDK` session.

        Does **not** start capturing until you enter `with WowSDK() as bot:` or
        call `bot.start()`. Defaults to **read-only dry-run mode** so you can
        safely inspect live WoW observations without any risk of sending keys.

        Args:
            navmesh_dir: Folder holding per-zone `<map_id>/` navmesh files
                (default `"runs/navmesh"`). Only used if you call `navmesh()`,
                `find_path()`, `walker_to()`, or `walk_to()`.
            move_keys: Movement keys used by steering helpers (default
                `MoveKeys(forward="w", turn_left="a", turn_right="d")`).
            kill_hotkey: Global Windows emergency-stop shortcut that immediately
                disarms and releases keys, even if your script is waiting on a
                network call (default `"ctrl+0"`).
            max_hz: Maximum capture rate in frames per second (default `30.0`).
            actuator: Pass a `FakeActuator()` for offline tests (never touches
                Windows input; cannot be combined with `live=True`).
            clock: Custom `Clock` for offline tests (default `SystemClock()`).
            window_title: Capture a window whose title contains this text instead
                of searching for WoW: Forever. Forces read-only mode even if
                `live=True` is passed.
            live: Keyword-only flag (`live=True`) required to enable real Windows
                keyboard input. Defaults to `False` (read-only).
            cap_s: Optional maximum time in **seconds** the bot may stay armed
                before auto-disarming (`None` = no time limit).

        Raises:
            ValueError: If `actuator` is not a `FakeActuator`, `actuator` is
                combined with `live=True`, or `kill_hotkey` is invalid.
            RuntimeError: If `live=True` is passed on a non-Windows OS.

        Example:
            ```python
            # Read-only observation:
            with WowSDK() as bot:
                print(bot.state())

            # Live input opt-in (still starts disarmed until bot.arm()):
            with WowSDK(live=True, kill_hotkey="ctrl+0", cap_s=300) as bot:
                ...
            ```
        """
        if actuator is not None and (not isinstance(actuator, FakeActuator) or live):
            raise ValueError("actuator injection is for offline recording only")
        if live and sys.platform != "win32":
            raise RuntimeError("live input requires Windows")
        self.clock: Clock = clock if clock is not None else SystemClock()
        """Stopwatch (`mono_ns()`) and calendar (`wall_ns()`) clock used by this session."""
        self.move_keys: MoveKeys = move_keys if move_keys is not None else MoveKeys()
        """Movement keys (`forward`, `turn_left`, `turn_right`) used by `walker_to()` and `walk_to()`."""
        self._frame_slot: Latest[Frame] = Latest()
        self._state_slot: Latest[GameState] = Latest()
        self._worker = StateBridgeWorker(self._frame_slot, self._state_slot, self.clock)
        self.navmeshes = NavMeshStore(Path(navmesh_dir) if navmesh_dir is not None else Path("runs/navmesh"))
        """Per-zone navmesh cache and non-blocking background loader."""
        self._release = Release()
        self._last_tick_ns: int | None = None

        def _find_window() -> int | None:
            if window_title:
                return find_window_by_title(window_title)
            win = find_forever_window()
            return None if win is None else win.hwnd

        self._fake = actuator
        self._live = live and window_title is None
        self._actuator: KeyActuator | None = actuator
        self._capture = None
        if actuator is None and sys.platform == "win32":
            self._capture = WindowCaptureSource(
                self.clock, self._frame_slot, _find_window, max_hz=max_hz,
                what=window_title or "game window", stall_s=None if window_title else 5.0,
            )
        if self._live:
            assert self._capture is not None
            self._actuator = _LiveActuator(self._capture.verified_hwnd)
        self._kill_binding = {"kill": parse_hotkey(kill_hotkey)}
        self._hotkeys: Hotkeys | None = None
        self._interlocks = Interlocks(self.clock, cap_s=cap_s)
        self._dispatch = self._worker.publish_lock
        self._sending = False
        self._lifecycle = threading.Lock()
        self._stopped = threading.Event()
        self._kill_pending = threading.Event()
        self._monitor: threading.Thread | None = None
        self._started = False
        self._last_refusal: str | None = None
        self._last_error: str | None = None
        self._taps: dict[str, object] = {}
        self._result_id = 0
        self._input_results: deque[InputResult] = deque(maxlen=256)
        self._worker.on_invalidated = self._observation_lost

    @property
    def interlocks(self) -> Interlocks:
        """Access the internal `Interlocks` tracker during offline `FakeActuator` tests.

        Useful in unit tests when you want to inspect rate-limit state or
        simulate interlock behavior directly.

        Raises:
            AttributeError: If called on a live or dry-run session. Use
                `bot.status()` to inspect safety state in real sessions.
        """
        if self._fake is None:
            raise AttributeError("live interlocks are internal; use status()")
        return self._interlocks

    @property
    def frame_slot(self) -> Latest[Frame]:
        """Inject synthetic `Frame` images during offline `FakeActuator` tests.

        Putting a rendered `Frame` here feeds the real `StateBridgeWorker`
        decoder without needing a live WoW window.

        Raises:
            AttributeError: If called on a live or dry-run session.
        """
        if self._fake is None:
            raise AttributeError("frame injection requires FakeActuator")
        return self._frame_slot

    @property
    def state_slot(self) -> Latest[GameState]:
        """Inject synthetic `GameState` snapshots directly during offline `FakeActuator` tests.

        Bypasses image capture and pixel decoding so you can test gameplay logic
        against exact handcrafted `GameState` objects.

        Raises:
            AttributeError: If called on a live or dry-run session.
        """
        if self._fake is None:
            raise AttributeError("state injection requires FakeActuator")
        return self._state_slot

    def start(self) -> None:
        """Start background capture, pixel decoding, safety watchdog, and (if `live=True`) the kill hotkey.

        Prefer `with WowSDK() as bot:` instead of calling `start()` manually,
        because `with` guarantees `stop()` always runs even if an error happens.

        Note:
            - Calling `start()` when already started safely does nothing.
            - Input always starts **disarmed**; `start()` never sends keys.
            - If any startup step fails, partially started threads are cleaned up
              automatically before the exception is re-raised.
        """
        with self._lifecycle:
            if self._started:
                return
            try:
                self._worker.start()
                if self._capture is not None:
                    self._capture.start()
                if self._live:
                    if self._hotkeys is not None and self._hotkeys.alive:
                        raise RuntimeError("previous kill listener is still running")
                    self._hotkeys = Hotkeys(self._kill_binding, {"kill": self._kill})
                    self._hotkeys.start()
                self._stopped.clear()
                self._monitor = threading.Thread(target=self._safety_watch, name="wow-sdk-safety", daemon=True)
                self._started = True
                self._monitor.start()
            except BaseException:
                self._stop()
                raise

    def stop(self) -> None:
        """Disarm input, release any held keys, and shut down all background threads.

        Called automatically when leaving a `with WowSDK() as bot:` block (even
        if your code raises an exception or you press `Ctrl+C`).
        """
        with self._lifecycle:
            self._stop()

    def _stop(self) -> None:
        self._stopped.set()
        self.disarm("stopped")
        try:
            if self._monitor is not None and self._monitor.is_alive():
                self._monitor.join()
            if self._hotkeys is not None:
                self._hotkeys.stop()
        finally:
            try:
                if self._capture is not None:
                    self._capture.stop()
            finally:
                self._worker.stop()
                self._frame_slot.clear()
                self._started = False

    def __enter__(self) -> WowSDK:
        """Start the session when entering `with WowSDK() as bot:` and return `bot`.

        Runs automatically — you don't call `__enter__()` directly.
        """
        self.start()
        return self

    def __exit__(self, *_exc: object) -> None:
        """Clean up when leaving `with WowSDK() as bot:` (even if an error occurred).

        Runs automatically — disarms input, releases held keys, and stops all
        background threads.
        """
        self.stop()

    def _kill(self) -> None:
        self._kill_pending.set()
        try:
            self.disarm("kill")
        finally:
            self._kill_pending.clear()

    def _kill_healthy(self) -> bool:
        return self._fake is not None or (self._hotkeys is not None and self._hotkeys.healthy("kill"))

    def _blocker(self, *, require_focus: bool = True, chat: bool = False) -> str | None:
        if not self._live and self._fake is None:
            return "dry_run"
        actuator = self._actuator
        assert actuator is not None
        if actuator.release_uncertain:
            return "release_uncertain"
        if self._kill_pending.is_set():
            return "kill"
        if not self._kill_healthy():
            return "kill_unavailable"
        if self._fake is None:
            capture = self._capture
            if not self._started or self._stopped.is_set() or capture is None or not capture.healthy:
                return "capture_unavailable"
            if capture.verified_hwnd() is None:
                return "window_unverified"
            if not self._worker.matches_capture(capture.identity):
                return "no_progress"
        state = self.state()
        if state is None:
            return (self._worker.fault or "stale_perception") if self._fake is None else "stale_perception"
        if self._fake is None and not self._worker.advanced:
            return "no_progress"
        if state.chat_edit_open is None or (state.chat_edit_open and not chat):
            return "chat_open" if state.chat_edit_open else "chat_unknown"
        if not actuator.hands_off():
            return "modifiers_down"
        if require_focus and not actuator.focused():
            return "focus_lost"
        if self._interlocks.run_left_s() == 0.0:
            return "time_cap"
        return None

    def arm_blocker(self, *, require_focus: bool = True) -> str | None:
        """Check whether `bot.arm()` would succeed right now, without actually arming.

        Useful before prompting yourself to focus WoW or when diagnosing why
        arming isn't available yet.

        Args:
            require_focus: When `True` (default), also requires the verified
                WoW: Forever window to be the active foreground window. Pass
                `require_focus=False` to check every other safety gate while
                your terminal or editor is still focused.

        Returns:
            `None` if every safety gate passes and `arm()` would succeed.
            Otherwise a short reason code such as `"dry_run"`, `"focus_lost"`,
            `"chat_open"`, `"chat_unknown"`, `"modifiers_down"`,
            `"stale_perception"`, `"no_progress"`, `"decode_loss"`,
            `"capture_unavailable"`, `"window_unverified"`,
            `"kill_unavailable"`, `"release_uncertain"`, or `"time_cap"`.

        Example:
            ```python
            blocker = bot.arm_blocker(require_focus=False)
            if blocker is not None:
                print("Not ready to arm yet:", blocker)
            ```
        """
        with self._dispatch:
            return self._blocker(require_focus=require_focus)

    def arm(self, *, expected_generation: int | None = None) -> None:
        """Unlock keyboard input if every safety check passes right now.

        Input always starts disarmed. Call `arm()` once you are ready to allow
        `tap()`, `set_held_keys()`, `send_party()`, or `walk_to()` to send keys.

        **Safety requirements (checked automatically):**
        - Session was created with `live=True` (or `FakeActuator`).
        - Kill hotkey (`ctrl+0` by default) is registered and healthy.
        - Capture is healthy on the single verified WoW: Forever window.
        - Fresh, advancing wire 2 observations are arriving.
        - WoW chat edit box is confirmed closed (`chat_edit_open is False`).
        - You are not holding Ctrl/Alt/Shift/Win, and WoW is focused.

        Args:
            expected_generation: Optional safety guard. If provided and
                `bot.status().generation` has changed since you read it (for
                example, you hit `ctrl+0` during a focus handoff), this call
                quietly does nothing instead of re-arming late.

        Example:
            ```python
            bot.arm()
            if not bot.armed:
                print("Could not arm:", bot.status().last_refusal)
            ```

        Note:
            `arm()` does **not** raise an exception if a safety gate fails — it
            leaves `bot.armed` as `False` and records the reason in
            `bot.status().last_refusal`. Always check `bot.armed` afterwards.
        """
        with self._dispatch:
            if expected_generation is not None and expected_generation != self._interlocks.generation:
                return
            reason = self._blocker()
            if reason is not None:
                self._last_refusal = reason
                if self.armed:
                    self.disarm(reason)
                return
            if not self.armed:
                self._interlocks.arm()
                self._last_refusal = None

    def disarm(self, reason: str = "manual") -> None:
        """Immediately stop allowing keyboard input and release all keys the SDK is holding.

        Think of this as putting the safety back on. Safe to call even if you
        are already disarmed.

        Args:
            reason: Short label saved to `bot.status().disarm_reason` so you
                can see why the session disarmed (default `"manual"`).

        Example:
            ```python
            if state.player.dead:
                bot.disarm("player_died")
            ```

        Note:
            Releasing keyboard keys cannot cancel in-game toggle states that
            WoW maintains on its own (such as `/follow` or auto-run).
        """
        with self._dispatch:
            self._interlocks.disarm(reason)
            self.release_all()

    def _observation_lost(self) -> None:
        if self.armed or self._fake is None:
            self.disarm(self._worker.fault or "decode_loss")

    def _safety_watch(self) -> None:
        while not self._stopped.wait(0.05):
            with self._dispatch:
                if not self.armed:
                    continue
                try:
                    reason = self._blocker(chat=self._sending)
                except Exception:
                    self._last_error = "safety_check_failed"
                    reason = "safety_check_failed"
                if reason is not None:
                    self._last_refusal = reason
                    self.disarm(reason)

    @property
    def armed(self) -> bool:
        """Whether keyboard input is currently unlocked and allowed to send keys.

        Starts `False`. Becomes `True` only after a successful `bot.arm()`, and
        automatically flips back to `False` if you press the kill hotkey
        (`ctrl+0`), alt-tab away from WoW, open chat, or lose fresh capture.
        """
        return self._interlocks.armed

    @property
    def running(self) -> bool:
        """Alias for `bot.armed` kept for older examples.

        Note:
            Despite the name, `running` does **not** tell you whether screen
            capture is active — check `bot.status().capturing` for that, and
            prefer `bot.armed` in new code.
        """
        return self.armed

    def now_s(self) -> float:
        """Get the current stopwatch reading in **seconds** (`bot.clock.mono_ns() / 1e9`).

        Handy for simple cooldowns and timers when you'd rather work in seconds
        than nanoseconds.

        **JavaScript equivalent:** `performance.now() / 1000`.

        Returns:
            Elapsed monotonic time in seconds (`float`). Subtract two readings
            to measure how many seconds passed.

        Example:
            ```python
            started = bot.now_s()
            # Later:
            if bot.now_s() - started >= 3.0:
                print("3 seconds elapsed!")
            ```
        """
        return self.clock.mono_ns() / 1e9

    def state(self) -> GameState | None:
        """Get the latest reliable snapshot of your WoW character and surroundings.

        The SDK continuously captures and decodes WoW in the background. Calling
        `bot.state()` hands you the newest verified snapshot immediately, without
        blocking or waiting for the next frame.

        Returns:
            A frozen `GameState` object containing player, target, action bar,
            party leader, nameplates, and combat events.

            `None` if the SDK cannot provide a trustworthy reading right now
            (for example, WoW isn't found, the pixel strip failed to decode, or
            the last frame is older than 1.5 seconds). Check
            `bot.status().observation_fault` to see why.

        Example:
            ```python
            state = bot.state()

            if state is not None:
                print(state.player.health_pct)
                print(state.target.name)
            ```

        Note:
            - **Freshness is already checked automatically** using the default
              1,500 ms limit — you don't need to call `state.is_fresh(...)`
              right after `bot.state()`.
            - **The snapshot never updates itself.** Call `bot.state()` again
              whenever you want newer information.
        """
        if self._fake is None:
            capture = self._capture
            if capture is None or not capture.healthy or not self._worker.matches_capture(capture.identity):
                return None
            state = self._worker.last_good if self._worker.fault is None else None
        else:
            state = self._state_slot.get()[1]
        return state if state is not None and state.is_fresh(self.clock.mono_ns()) else None

    def latest_frame_packet(self) -> Frame | None:
        """Get the newest raw captured `Frame` object (image plus frame ID and timestamps).

        Most scripts only need `bot.state()`. Use this when you need frame
        metadata (`frame_id`, `t_glass_ns`, `wall_ms`, `width`, `height`) alongside
        the BGRA pixel array — for example, in dashboards or frame-level debugging.

        Returns:
            The latest `Frame`, or `None` if no frame has been captured yet.
        """
        return self._frame_slot.get()[1]

    def latest_frame(self) -> np.ndarray | None:
        """Get the newest WoW screenshot as a 3-channel BGR NumPy image array.

        Useful if you want to inspect or save screenshots or run optional OpenCV
        experiments. `wow-sdk` itself does not require OpenCV (`cv2`) at runtime.

        Returns:
            NumPy `uint8` array with shape `(height, width, 3)` in BGR channel
            order, or `None` if no frame has been captured yet.

        Example:
            ```python
            img = bot.latest_frame()
            if img is not None:
                height, width, _ = img.shape
                print(f"Captured {width}x{height} frame")
            ```
        """
        frame = self.latest_frame_packet()
        return None if frame is None else frame.image[..., :3]

    def party_messages(self) -> tuple[PartyMessage, ...]:
        """Read and clear all new incoming WoW party chat messages, in arrival order.

        Think of this as your bot's unread inbox. Each completed party message
        is returned **exactly once**, even if your loop was busy for a few
        seconds (such as waiting on a model call).

        Returns:
            Tuple of `PartyMessage` objects (empty tuple `()` when no new
            messages have arrived). Each message includes `.text`, `.own`,
            `.matches_leader`, `.truncated`, and `.receipt_ns`.

        Example:
            ```python
            for msg in bot.party_messages():
                if msg.own is True:
                    continue  # Skip your own messages
                print("Party said:", msg.text)
            ```

        Note:
            - **Side effect:** Calling `party_messages()` empties the unread
              inbox. Do not call it from two places that both expect every
              message — dashboards and viewers should use
              `recent_party_messages()` instead.
            - The inbox holds up to **128** unread messages; if it overflows,
              the oldest messages drop and `bot.status().chat_dropped` increases.
            - Party membership is only an observation — your code decides who
              is allowed to give orders.
        """
        return self._worker.messages.drain()

    def recent_party_messages(self, after: int = 0) -> tuple[tuple[int, PartyMessage], ...]:
        """Peek at recent incoming party messages without removing them from `party_messages()`.

        Built for read-only observers like Mission Control or debug loggers so
        multiple viewers can watch party chat without stealing messages from
        your main loop.

        Args:
            after: Only return messages with a sequence number greater than
                this value (default `0` returns all retained messages). Pass the
                last sequence number you saw to read only new arrivals.

        Returns:
            Tuple of `(sequence_number, PartyMessage)` pairs (up to the latest
            128 messages).

        Example:
            ```python
            last_seq = 0
            for seq, msg in bot.recent_party_messages(after=last_seq):
                print(seq, msg.text)
                last_seq = seq
            ```
        """
        return self._worker.messages.recent(after)

    def recent_input_results(self, after: int = 0) -> tuple[InputResult, ...]:
        """Inspect recent input attempts (`tap`, `set_held_keys`, `send_party`) and whether they succeeded.

        Useful for logging, debugging why a keypress was refused, or correlating
        an input attempt with a later change in `GameState`.

        Args:
            after: Only return results with `result.id > after` (default `0`
                returns all retained records, up to the latest 256 attempts).

        Returns:
            Tuple of `InputResult` records in chronological order.

        Example:
            ```python
            for res in bot.recent_input_results():
                print(res.id, res.operation, res.keys, "sent=", res.sent, "reason=", res.reason)
            ```
        """
        with self._dispatch:
            return tuple(result for result in self._input_results if result.id > after)

    def status(self) -> SDKStatus:
        """Get a full diagnostic health report for capture, decoding, arming, refusals, and chat.

        Call this whenever `bot.state()` returns `None` or an input call returns
        `False` — it tells you the exact fault or refusal reason in plain terms.

        Returns:
            A frozen `SDKStatus` snapshot.

        Example:
            ```python
            st = bot.status()
            if not st.capturing:
                print("Capture problem:", st.capture_error)
            elif st.observation_fault is not None:
                print("State missing because:", st.observation_fault)
            elif not st.armed:
                print("Disarmed:", st.disarm_reason, "Last refusal:", st.last_refusal)
            ```
        """
        capture, actuator = self._capture, self._actuator
        focused = actuator.focused() if actuator else is_foreground(capture.verified_hwnd() if capture else None)
        with self._dispatch:
            state = self.state()
            last_good = self._worker.last_good
            return SDKStatus(
                capture.healthy if capture else self._started and self._fake is not None,
                capture.error if capture else None,
                2 if state is not None else None,
                last_good.age_ms(self.clock.mono_ns()) if last_good else None,
                self._worker.fault if state is None else None,
                state is not None and self._worker.advanced,
                focused, self.armed, self._interlocks.generation,
                not self._live and self._fake is None, self._kill_healthy(),
                tuple(sorted(actuator.held)) if actuator else (),
                self._last_refusal, self._last_error, self._interlocks.reason, self._worker.losses,
                self._worker.messages.dropped, self._worker.messages.gaps, self._worker.messages.incomplete,
            )

    def navmesh(self, map_id: int | None = None) -> NavMesh | None:
        """Get the loaded navigation mesh for a zone, or start loading it in the background.

        Useful if you want to check pathing, cliff clearance, or road data without
        freezing your main loop while a mesh file loads from disk.

        Args:
            map_id: WoW numeric `uiMapID` to load. When `None` (default), uses
                the player's current `state.player.map_id`.

        Returns:
            The loaded `NavMesh`, or `None` if it is still loading in the
            background or no mesh folder exists under `navmesh_dir`.

        Note:
            Never blocks on disk I/O. Call again on a later tick once loading
            finishes (or use `find_path()` if you are fine waiting once).
        """
        if map_id is None:
            s = self.state()
            map_id = s.player.map_id if s is not None else None
        return self.navmeshes.walking(map_id)

    def find_path(self, to: Point, *, extra_cost: Callable[[Point], float] | None = None) -> Route | str:
        """Compute a walkable navmesh path from your character's current spot to `to`.

        Useful for checking whether a destination is reachable and how far it is
        before deciding to move there. Does **not** press any movement keys.

        Args:
            to: Destination `(north_yards, west_yards)` world coordinates (same
                format as `state.player.pos`).
            extra_cost: Optional callback taking a `(north, west)` point and
                returning an extra penalty (`>= 0.0`) so pathfinding avoids areas
                you care about (for example, around hostile packs).

        Returns:
            A `Route` object (with `.corners`, `.points`, `.length_yd`) on
            success, or a human-readable error `str` if player position is
            unknown, no navmesh is built for this zone, or no path connects them.

        Example:
            ```python
            route = bot.find_path((120.0, -45.0))
            if isinstance(route, str):
                print("Cannot path there:", route)
            else:
                print(f"Route is {route.length_yd:.1f} yards ({len(route.corners)} corners)")
            ```

        Note:
            May pause briefly on the first call in a zone to load the navmesh
            from disk. Subsequent calls reuse the cached mesh.
        """
        s = self.state()
        if s is None or s.player.pos is None:
            return "player position unknown"
        got = self.navmeshes.shared(s.player.map_id)
        return got if isinstance(got, str) else got.route(s.player.pos, to, extra=extra_cost)

    def _record(self, operation: str, keys: set[str], reason: str | None) -> bool:
        self._result_id += 1
        state = self.state()
        self._input_results.append(InputResult(
            self._result_id, self.clock.mono_ns(), state.frame_id if state else None,
            operation, tuple(sorted(keys)), reason is None, reason, self._fake is not None,
        ))
        self._last_refusal = reason or self._last_refusal
        return reason is None

    def _down_blocker(self, generation: int, count: int = 0, *, chat: bool = False) -> str | None:
        if not self._live and self._fake is None:
            return "dry_run"
        if not self.armed or generation != self._interlocks.generation:
            return "disarmed"
        try:
            if self._sending and not chat:
                return 'chat_busy'
            fault = self._blocker(chat=chat)
        except Exception:
            self._last_error = "safety_check_failed"
            fault = self._last_error
        if fault is not None:
            self.disarm(fault)
            return fault
        return None if self._interlocks.reserve(count) else "rate_limit"

    def _dispatch_error(self) -> None:
        self._last_error = "release_uncertain" if self._actuator and self._actuator.release_uncertain else "input_error"
        self.disarm(self._last_error)

    def set_held_keys(self, keys: set[str], *, _generation: int | None = None) -> bool:
        """Set the exact set of keyboard keys held down right now (mainly for movement).

        Think of this as declaring "my fingers should currently be on *these*
        keys": any previously held key not in `keys` is released first, and any
        new key in `keys` is pressed down. Pass `set()` to let go of everything.

        **Safety requirements:** Pressing new keys requires `live=True` (or
        `FakeActuator`), `bot.arm()`, focused WoW, closed chat, released
        modifiers, and available capacity in the 20 key-downs/second budget.

        Args:
            keys: Set of case-insensitive key names from `VK` (for example
                `{"w"}`, `{"w", "a"}`, or `set()` to release all held keys).
            _generation: Internal safety token used by `walk_to()`. Normal
                callers should leave this omitted.

        Returns:
            `True` if the change was delivered to Windows (or recorded by
            `FakeActuator`).
            `False` if refused by a safety gate — check
            `bot.status().last_refusal` to see why.

        Raises:
            ValueError: If any key name is not recognized in `VK`.

        Example:
            ```python
            # Hold W to run forward, then release everything:
            if bot.set_held_keys({"w"}):
                bot.sleep_tick(20.0)
            bot.set_held_keys(set())
            ```

        Note:
            - `set_held_keys(set())` always succeeds even while disarmed or in
              dry-run mode so cleanup code can release keys unconditionally.
            - Refusing a key-down because of a safety fault (like losing focus)
              automatically disarms the session.
        """
        want = {key.lower() for key in keys}
        if unknown := want - VK.keys():
            raise ValueError(f"unknown key: {min(unknown)!r}")
        generation = self._interlocks.generation if _generation is None else _generation
        with self._dispatch:
            actuator = self._actuator
            if actuator is None:
                return self._record("hold", want, "dry_run" if want else None)
            if generation != self._interlocks.generation and want:
                return self._record("hold", want, "disarmed")
            previous = actuator.held - self._taps.keys()
            try:
                for key in sorted(previous - want):
                    actuator.let_go(key)
                additions = want - previous
                if additions & self._taps.keys():
                    return self._record("hold", want, "key_held")
                if not additions:
                    if want and (reason := self._down_blocker(generation)):
                        return self._record("hold", want, reason)
                    return self._record("hold", want, None)
                if reason := self._down_blocker(generation, len(additions)):
                    return self._record("hold", want, reason)
                for key in sorted(additions):
                    if reason := self._down_blocker(generation):
                        return self._record("hold", want, reason)
                    actuator.hold(key)
            except Exception:
                self._dispatch_error()
                self._record("hold", want, self._last_error)
                raise
            return self._record("hold", want, None)

    def tap(self, key: str) -> bool:
        """Press and release a single key once (for spells, targeting, macros, or jump).

        In live mode, holds the key for ~30 ms (`TAP_HOLD_S`) using Windows
        hardware scan codes so WoW registers the tap reliably. Counts as 1 event
        toward the sliding 20 key-downs/second safety budget.

        **Safety requirements:** Requires `live=True` (or `FakeActuator`),
        `bot.arm()`, focused WoW, closed chat, fresh advancing observations, and
        no modifier keys held down.

        Args:
            key: Case-insensitive key name from `VK` (for example `"1"`, `"f"`,
                `"tab"`, `"space"`, `"f1"`, `"escape"`).

        Returns:
            `True` if key-down and key-up were delivered to Windows (or recorded
            by `FakeActuator`).
            `False` if refused by a safety gate (for example `"dry_run"`,
            `"disarmed"`, `"focus_lost"`, `"chat_open"`, `"rate_limit"`, or
            `"key_held"`). Check `bot.status().last_refusal` to see why.

        Raises:
            ValueError: If `key` is not a recognized key name in `VK`.

        Example:
            ```python
            if bot.tap("1"):
                print("Key 1 delivered to WoW")
            else:
                print("Tap refused:", bot.status().last_refusal)
            ```

        Note:
            **Important distinction:** `tap()` returning `True` only proves
            Windows received the keypress — it does **not** prove WoW cast a
            spell (you might be out of range, on cooldown, or facing away).
            Check later `GameState` snapshots (`casts_ok_seq`, `player.casting`,
            or `slot(n).cd_state`) to verify the in-game outcome.
        """
        k = key.lower()
        if k not in VK:
            raise ValueError(f"unknown key: {k!r}")
        generation = self._interlocks.generation
        with self._dispatch:
            actuator = self._actuator
            if actuator is not None and k in actuator.held:
                return self._record("tap", {k}, "key_held")
            if reason := self._down_blocker(generation, 1):
                return self._record("tap", {k}, reason)
            assert actuator is not None
            try:
                if self._fake is not None:
                    actuator.tap(k)
                    return self._record("tap", {k}, None)
                token = object()
                self._taps[k] = token
                actuator.hold(k)
            except Exception:
                self._dispatch_error()
                self._record("tap", {k}, self._last_error)
                raise
        try:
            self._stopped.wait(TAP_HOLD_S)
        finally:
            with self._dispatch:
                if self._taps.get(k) is token:
                    try:
                        actuator.let_go(k)
                    except Exception:
                        self._dispatch_error()
                        self._record("tap", {k}, self._last_error)
                        raise
                    finally:
                        self._taps.pop(k, None)
                sent = self._record("tap", {k}, "release_uncertain" if k in actuator.release_uncertain else None)
        return sent

    def _party_clipboard(self, text: str) -> AbstractContextManager[str | None]:
        return nullcontext(None) if self._fake is not None else party_clipboard(text)

    def send_party(self, text: str) -> bool:
        """Type and submit one `/p <text>` chat line in WoW party chat.

        Because typing character-by-character is fragile, the SDK temporarily
        places `"/p " + text` on the Windows clipboard, presses **Enter** to open
        chat, **Ctrl+V** to paste, and **Enter** to submit — verifying that
        `state.chat_edit_open` transitions cleanly at each step (waiting up to
        1.5 seconds per step).

        **Safety requirements:**
        - Requires `live=True` (or `FakeActuator`), `bot.arm()`, focused WoW,
          closed chat, no keys currently held, and 4 events available in the
          20/second rate budget.
        - Keep your hands off the keyboard until `send_party()` returns.
        - Live paste overwrites any clipboard contents, even if sending later fails.
          The exact /p line is checked once just before Ctrl+V. Offline sessions with a
          FakeActuator leave the real clipboard untouched.

        Args:
            text: One printable plain-text line to send after `/p `. Must be
                non-empty, contain no leading `/` (prevents accidental slash
                commands), contain no newlines/control characters, and fit in
                **180 UTF-8 bytes**.

        Returns:
            `True` when the final submit **Enter** key was sent.
            `False` if refused or interrupted before submit — check
            `bot.status().last_refusal` for the reason.

        Raises:
            ValueError: If `text` is empty, starts with `/`, contains
                non-printable characters (like newlines), or exceeds 180 UTF-8 bytes.

        Example:
            ```python
            if bot.send_party("oom, drinking"):
                print("Party message submitted")
            else:
                print("Chat refused:", bot.status().last_refusal)
            ```

        Note:
            - `True` only proves the submit key was sent — **not** that WoW
              transmitted the message or that your party saw it.
            - No automatic retries. If interrupted mid-sequence (for example by
              focus loss, `ctrl+0`, or pre-paste text mismatch), the SDK disarms and
              an unsent draft may remain open in WoW's chat box.
            - If submit succeeded but chat didn't close in time afterwards,
              `send_party()` still returns `True` while disarming and recording
              `"submitted_*"` in `bot.status().last_error`.
        """
        if (not isinstance(text, str) or not text.strip() or text.lstrip().startswith("/")
                or not text.isprintable() or len(text.encode("utf-8")) > 180):
            raise ValueError("expected one printable party message, no leading slash, up to 180 UTF-8 bytes")
        return self._type_line("/p " + text, "send_party")

    def cast_by_name(self, spell: str, unit: CastUnit | None = None) -> bool:
        """Type and submit `/cast <spell>`, for spells without a key binding.

        Works like typing it yourself, with the same steps and safety
        requirements as `send_party()`. It takes a few tenths of a second, so
        bind keys for anything you need in a fight.

        Args:
            spell: The spell's English name, such as `"Shadowmeld"` or
                `"Healing Touch (Rank 1)"`. Only letters, spaces, `'`, `-` and
                `:` plus one group in parentheses, up to 60 characters. Macro
                conditions, numbers and other commands are not possible.
            unit: Cast on `"player"`, `"party1"` or `"party1target"` without
                changing your target. `None` uses WoW's normal targeting.

        Returns:
            `True` when the submit key was sent. This does **not** prove that
            you know the spell or that it was cast. Watch
            `state.companion.last_ok` or `state.events` afterwards.

        Raises:
            ValueError: If `spell` is not a plain name or `unit` is unknown.

        Note:
            WoW falls back to an **item** with that exact name in your bags when
            no such spell exists.

        Example:
            ```python
            if bot.cast_by_name("Shadowmeld"):
                print("Asked WoW to cast it")
            ```
        """
        if not isinstance(spell, str) or len(spell) > 60 or not SPELL_NAME.fullmatch(spell):
            raise ValueError("expected a plain spell name")
        if unit not in (None, "player", "party1", "party1target"):
            raise ValueError("expected player, party1, party1target or None")
        return self._type_line(f"/cast [@{unit}] {spell}" if unit else f"/cast {spell}", "cast_by_name")

    def use_hearthstone(self) -> bool:
        """Type and submit `/use Hearthstone`.

        Same steps and safety requirements as `send_party()`. The cast takes
        about ten seconds and moving cancels it. The loading screen afterwards
        makes the picture stale, which disarms input as usual.

        Returns:
            `True` when the submit key was sent, not that you will arrive.
        """
        return self._type_line("/use Hearthstone", "use_hearthstone")

    def emote(self, name: str) -> bool:
        """Type and submit one of `EMOTES`, such as `/dance`.

        Same steps and safety requirements as `send_party()`. Players nearby
        see it. Emotes aim at your current target, if you have one.

        Raises:
            ValueError: If `name` is not in `EMOTES`. Other slash words could
                be real commands.
        """
        if name not in EMOTES:
            raise ValueError("unknown emote")
        return self._type_line("/" + name, "emote")

    def _type_line(self, line: str, operation: str) -> bool:
        """Open chat, paste one finished line and submit it once. Callers build the line and own its safety."""
        with self._dispatch:
            generation = self._interlocks.generation
            if self._sending:
                return self._record(operation, set(), "chat_busy")
            if self._actuator and self._actuator.held:
                return self._record(operation, set(), "key_held")
            if reason := self._down_blocker(generation, 4):
                return self._record(operation, set(), reason)
            self._sending = True
        submitted = False
        reason = None
        try:
            with self._party_clipboard(line) as expected:
                self._chat_step(generation, "open")
                counter = self._chat_step(generation, "paste", expected=expected)
                self._chat_step(generation, "submit", previous=counter)
                submitted = True
                self._chat_step(generation, "closed")
        except OSError as exc:
            reason = str(exc) if str(exc).startswith("clipboard_") else "clipboard_error"
        except _ChatAbort as exc:
            reason = str(exc)
        finally:
            with self._dispatch:
                self._sending = False
                if reason or not submitted:
                    self.disarm(reason or "chat_interrupted")
                    if submitted:
                        self._last_error = "submitted_" + str(reason)
                self._record(operation, set(), None if submitted else reason or "chat_interrupted")
        return submitted

    def _chat_step(
        self, generation: int, step: str, *, expected: str | None = None, previous: int | None = None
    ) -> int:
        # Never block capture or the kill switch while waiting for an edit-box transition.
        deadline = time.monotonic() + 1.5
        earliest = time.monotonic() + (0.15 if step == "submit" else 0)
        while True:
            with self._dispatch:
                if reason := self._down_blocker(generation, chat=True):
                    raise _ChatAbort(reason)
                state = self.state()
                if state is None or state.chat_edit_open is None:
                    raise _ChatAbort("chat_unknown")
                if step == "open" and state.chat_edit_open:
                    raise _ChatAbort("chat_open")
                if step == "submit" and not state.chat_edit_open:
                    raise _ChatAbort("chat_closed")
                if time.monotonic() >= deadline:
                    raise _ChatAbort("chat_" + step + "_timeout")
                if step == "closed" and not state.chat_edit_open:
                    return state.counter
                if step == "open" or (step in ("paste", "submit") and state.chat_edit_open
                                      and state.counter != previous and time.monotonic() >= earliest):
                    assert self._actuator is not None
                    if step == "paste" and expected is not None and not clipboard_matches(expected):
                        raise _ChatAbort("clipboard_changed")
                    try:
                        if step == "paste":
                            self._actuator._paste()
                        else:
                            self._actuator.tap("enter")
                    except Exception as exc:
                        self._dispatch_error()
                        raise _ChatAbort(self._last_error or "input_error") from exc
                    return state.counter
            self._stopped.wait(0.01)

    def release_all(self) -> None:
        """Let go of every key the SDK is currently holding down.

        Useful if you want to stop moving immediately without disarming the
        whole session. Called automatically by `disarm()`, `stop()`, and at the
        end of `walk_to()`.

        Note:
            - If Windows fails to release a key, the SDK latches
              `bot.status().last_error = "release_uncertain"` and disarms so
              further input is blocked until investigated.
            - Releasing keyboard keys cannot cancel in-game `/follow` or
              auto-run toggles.
        """
        with self._dispatch:
            self._taps.clear()
            if self._actuator is not None:
                try:
                    self._actuator.release_all()
                except Exception:
                    self._last_error = "release_uncertain"
                    if self.armed:
                        self._interlocks.disarm(self._last_error)

    def walker_to(self, to: Point, *, arrive_yd: float = 3.0, use_mesh: bool = True) -> MeshSteering | Steering:
        """Create a non-blocking tick-by-tick steering helper toward `to`.

        Use this instead of `walk_to()` when you want full control over your own
        loop (for example, checking health, healing, or reading party messages
        on every tick while walking). Does **not** press keys on its own.

        Args:
            to: Destination `(north_yards, west_yards)` world coordinates.
            arrive_yd: Stop once within this many yards of `to` (default `3.0`).
            use_mesh: Follow the loaded zone navmesh around obstacles when
                available (default `True`); `False` steers in a straight line.

        Returns:
            `MeshSteering` if a loaded navmesh has a multi-corner route to `to`,
            otherwise straight-line `Steering`.

        Example:
            ```python
            walker = bot.walker_to((120.0, -45.0), arrive_yd=4.0)
            while bot.armed:
                state = bot.state()
                if state is None or walker.arrived(state) or walker.stuck(state):
                    break
                bot.set_held_keys(walker.keys(state, bot.now_s()))
                bot.sleep_tick(20.0)
            bot.release_all()
            ```
        """
        s = self.state()
        mesh = self.navmesh(s.player.map_id if s is not None else None) if use_mesh else None
        steer, _, _ = steer_to(
            s, to, arrive_yd, mesh=mesh, use_mesh=use_mesh, move_keys=self.move_keys, release=self._release
        )
        return steer

    def sleep_tick(self, hz: float = 20.0) -> float:
        """Pause your loop just long enough to maintain a steady tick rate, then return `now_s()`.

        Think of this like a steady frame-rate limiter for a `while` loop
        (similar to pacing a game loop instead of spinning CPU at 100%). Unlike
        `time.sleep(0.05)`, it accounts for how long your loop body already took.

        Args:
            hz: Target loop frequency in ticks per second (default `20.0`, which
                is 50 ms per tick). Pass `10.0` for 100 ms ticks.

        Returns:
            Current monotonic stopwatch time in seconds (`bot.now_s()`).

        Example:
            ```python
            while True:
                state = bot.state()
                if state is not None:
                    print(state.target.name)
                bot.sleep_tick(10.0)  # Check 10 times per second
            ```

        Note:
            When using `ManualClock` in offline tests, `sleep_tick()` advances
            the fake clock by one tick immediately without actually sleeping.
        """
        period_ns = max(1, int(1_000_000_000 / hz))
        if isinstance(self.clock, ManualClock):
            self.clock.advance(period_ns)
            self._last_tick_ns = self.clock.mono_ns()
            return self.now_s()
        now = self.clock.mono_ns()
        if self._last_tick_ns is None:
            self._last_tick_ns = now
        target = self._last_tick_ns + period_ns
        if target > now:
            time.sleep((target - now) / 1e9)
        self._last_tick_ns = max(target, self.clock.mono_ns())
        return self.now_s()

    def walk_to(
        self, to: Point, *, arrive_yd: float = 3.0, use_mesh: bool = True, sidesteps: int = 3,
        stop_if: Callable[[GameState], bool] | None = None, timeout_s: float | None = None,
    ) -> WalkResult:
        """Walk your character to world coordinates `to`, blocking until finished or stopped.

        Handles turning, running forward, navmesh corners (if loaded), and brief
        sidesteps when stuck at 20 Hz. Always releases all held movement keys
        automatically when it returns.

        **Safety requirements:** Requires `bot.arm()` before calling — returns
        `"disarmed"` immediately otherwise. Stops and releases keys right away
        if you press `ctrl+0`, alt-tab, open chat, or lose fresh capture.

        Args:
            to: Destination `(north_yards, west_yards)` world coordinates.
            arrive_yd: Stopping radius in yards (default `3.0`).
            use_mesh: Route over the zone navmesh if loaded (default `True`).
            sidesteps: Maximum alternating blind sidesteps to try when stuck
                before giving up (default `3`; pass `0` to disable sidesteps).
            stop_if: Optional callback `fn(state) -> bool` checked every tick.
                Return `True` to stop walking early (for example, when combat
                starts or a target appears).
            timeout_s: Optional maximum walk time in seconds (`None` = no limit).

        Returns:
            One of six status strings:
            - `"arrived"` — reached within `arrive_yd` yards of `to`.
            - `"stuck"` — stopped making progress even after sidesteps.
            - `"interrupted"` — `stop_if(state)` returned `True` (or a key was held/rate-limited).
            - `"timeout"` — `timeout_s` elapsed before arriving.
            - `"disarmed"` — not armed, or disarmed mid-walk (focus lost, kill switch, stale state).
            - `"no_position"` — player world coordinates or facing became unavailable.

        Example:
            ```python
            result = bot.walk_to(
                (120.0, -45.0),
                arrive_yd=4.0,
                stop_if=lambda s: s.player.in_combat,
                timeout_s=30.0,
            )
            print("Walk ended with:", result)
            ```
        """
        generation = self._interlocks.generation
        start_s, rounder, sub = self.now_s(), Rounder(), None
        s0 = self.state()
        mesh0 = self.navmesh(s0.player.map_id) if (use_mesh and s0 is not None) else None
        walker, _, _ = steer_to(
            s0, to, arrive_yd, mesh=mesh0, use_mesh=use_mesh, move_keys=self.move_keys, release=self._release
        )
        mesh_built_for: int | None = s0.player.map_id if (mesh0 is not None and s0 is not None) else None
        try:
            while True:
                if not self.armed or generation != self._interlocks.generation:
                    return "disarmed"
                if timeout_s is not None and (self.now_s() - start_s) >= timeout_s:
                    return "timeout"
                s = self.state()
                with self._dispatch:
                    if self._down_blocker(generation) is not None or s is None:
                        return "disarmed"
                if stop_if is not None and stop_if(s):
                    return "interrupted"
                if s.player.pos is None or s.player.facing is None:
                    self.release_all()
                    return "no_position"
                if walker.arrived(s):
                    return "arrived"
                if use_mesh and sub is None and s.player.map_id is not None and mesh_built_for != s.player.map_id:
                    mesh_now = self.navmesh(s.player.map_id)
                    if mesh_now is not None:
                        walker, _, _ = steer_to(
                            s, to, arrive_yd, mesh=mesh_now, use_mesh=True,
                            move_keys=self.move_keys, release=self._release,
                        )
                        mesh_built_for = s.player.map_id
                active = sub if sub is not None else walker
                if sub is not None and sub.arrived(s):
                    sub = None
                    rounder.stepped()
                    mesh_now = self.navmesh(s.player.map_id) if use_mesh else None
                    walker, _, _ = steer_to(
                        s, to, arrive_yd, mesh=mesh_now, use_mesh=use_mesh,
                        move_keys=self.move_keys, release=self._release,
                    )
                    mesh_built_for = s.player.map_id if mesh_now is not None else None
                elif active.stuck(s):
                    sub = None
                    if rounder.tries >= sidesteps or not rounder.stuck(s.player.pos, to, self.now_s(), "walk_to"):
                        return "stuck"
                    assert rounder.step_to is not None
                    sub = Steering(
                        rounder.step_to[0], rounder.step_to[1], arrive_yd,
                        move_keys=self.move_keys, release=self._release,
                    )
                else:
                    if not self.set_held_keys(active.keys(s, self.now_s()), _generation=generation):
                        return "interrupted" if self.armed else "disarmed"
                self.sleep_tick(20.0)
        finally:
            with self._dispatch:
                if generation == self._interlocks.generation:
                    self.release_all()

    def wait_until(self, predicate: Callable[[GameState], bool], *, timeout_s: float = 5.0, hz: float = 20.0) -> bool:
        """Pause until a game condition becomes true, or give up after `timeout_s` seconds.

        Useful right after opening `with WowSDK() as bot:` (waiting for the
        first live frame to arrive) or waiting for a spell cast to finish, a
        target to appear, or health to recover. Works completely read-only while
        disarmed.

        **JavaScript equivalent:** Like `await waitFor(() => condition)` in a
        test helper, except synchronous (blocks the current thread).

        Args:
            predicate: A small function (often a `lambda s: ...`, like a JS
                arrow function `s => ...`) that receives a fresh `GameState` and
                returns `True` when you want to stop waiting.
            timeout_s: Maximum time to wait in **seconds** (default `5.0`).
            hz: How many times per second to check `bot.state()` (default `20.0`).

        Returns:
            `True` as soon as `predicate(state)` returns `True` on a fresh
            snapshot.
            `False` if `timeout_s` elapses first (including if `bot.state()`
            stayed `None`).

        Example:
            ```python
            # Wait up to 5 seconds for the first readable frame:
            if bot.wait_until(lambda s: True, timeout_s=5.0):
                print("Connected to WoW!")

            # Wait up to 3 seconds for your cast to finish:
            bot.wait_until(lambda s: not s.player.casting, timeout_s=3.0)
            ```
        """
        deadline = self.now_s() + timeout_s
        while True:
            s = self.state()
            if s is not None and s.is_fresh(self.clock.mono_ns()) and predicate(s):
                return True
            if self.now_s() >= deadline:
                return False
            self.sleep_tick(hz)
