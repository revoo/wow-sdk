"""Thin composition facade (`WowSDK`) combining capture, StateBridge decoding, navmesh, interlocks, and steering.

Start here: open `with WowSDK() as bot:` to observe WoW safely with input disabled.
Live input requires `WowSDK(live=True)`, a focused verified WoW: Forever window, and `bot.arm()`.
"""

from __future__ import annotations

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
from .clipboard import _sequence, temporary_text
from .clock import Clock, ManualClock, SystemClock
from .interlocks import Interlocks
from .keys import VK, MoveKeys, parse_hotkey
from .navmesh import NavMesh, NavMeshStore, Route
from .slot import Latest
from .statebridge import StateBridgeWorker
from .types import GameState, Point
from .walker import MeshSteering, Release, Rounder, Steering, steer_to

WalkResult = Literal["arrived", "stuck", "interrupted", "timeout", "disarmed", "no_position"]


@dataclass(frozen=True, slots=True)
class SDKStatus:
    """Diagnostic snapshot returned by `bot.status()` for debugging capture, input, and chat."""

    capturing: bool
    """`True` when capture is healthy (or a `FakeActuator` session is started)."""
    capture_error: str | None
    """Latest capture problem message (e.g. `"game window not found"`), or `None` when healthy."""
    protocol: int | None
    """Active wire protocol version (`2`) when a fresh state is available, else `None`."""
    state_age_ms: float | None
    """Age in milliseconds of the last good decoded state, or `None` if none has arrived yet."""
    observation_fault: str | None
    """Why `state()` is currently `None` (`"no_observation"`, `"decode_loss"`, `"stale_perception"`),
    or `None` when a valid fresh state is present."""
    progressing: bool
    """`True` when the addon's render counter has advanced across consecutive valid frames."""
    focused: bool
    """`True` when the verified WoW: Forever window is currently in the foreground."""
    armed: bool
    """`True` if input is currently armed and eligible to send keystrokes."""
    generation: int
    """Counter incremented on every arm or disarm to invalidate stale actions from earlier sessions."""
    dry_run: bool
    """`True` when observing only (neither `live=True` nor `FakeActuator`)."""
    kill_healthy: bool
    """`True` when the global kill hotkey listener is registered and running (or using a fake actuator)."""
    held_keys: tuple[str, ...]
    """Sorted tuple of key names the actuator currently considers held down."""
    last_refusal: str | None
    """Most recent refusal reason (e.g. `"dry_run"`, `"focus_lost"`, `"chat_open"`, `"rate_limit"`), or `None`."""
    last_error: str | None
    """Most recent latched error (e.g. `"release_uncertain"`, `"input_error"`, `"submitted_*"`), or `None`."""
    disarm_reason: str | None
    """Reason for the most recent disarm (e.g. `"disarmed"`, `"manual"`, `"kill"`, `"stopped"`), or `None`."""
    observation_losses: int
    """Count of transitions from valid observations into an invalid/stale fault state."""
    chat_dropped: int
    """Incoming party messages dropped because the 128-item consumer inbox filled up."""
    chat_gaps: int
    """Detected missing wire 2 chat frame numbers (indicating skipped addon updates)."""
    chat_incomplete: int
    """Partial incoming party messages discarded due to timeout, corruption, or reset."""


@dataclass(frozen=True, slots=True)
class InputResult:
    """Record of one attempted input call (`tap`, `set_held_keys`, or `send_party`).

    `sent=True` only proves delivery at the OS boundary (or recording on a fake actuator).
    It does **not** prove WoW cast a spell or that another player received a chat line.
    """

    id: int
    """Monotonically increasing result ID within this `WowSDK` instance."""
    t_mono_ns: int
    """Monotonic timestamp in nanoseconds when the result was recorded."""
    frame_id: int | None
    """Latest fresh capture `frame_id` at the time of recording, or `None` if unavailable."""
    operation: str
    """Operation name: `"tap"`, `"hold"`, or `"send_party"`."""
    keys: tuple[str, ...]
    """Sorted tuple of keys involved (empty tuple for `"send_party"`)."""
    sent: bool
    """`True` if accepted/delivered (or submit key sent for `send_party`); `False` if refused/failed."""
    reason: str | None
    """Refusal or error code when `sent` is `False`, or `None` on success."""
    recorded: bool
    """`True` if executed against a `FakeActuator` (offline test); `False` for live/dry-run."""


class _ChatAbort(Exception):
    pass


class WowSDK:
    """Synchronous hardware abstraction layer for WoW: Forever (Interface 16001).

    Opens in **read-only, disarmed mode** by default. Use Python's `with` statement
    (similar to a guaranteed `try { ... } finally { bot.stop(); }` in JS) so capture,
    background threads, and held keys are always cleaned up on exit or error:

    ```python
    from wow_sdk import WowSDK

    with WowSDK() as bot:
        if bot.wait_until(lambda s: s.target.exists, timeout_s=5.0):
            state = bot.state()
            if state is not None:  # Python's None is like JS null.
                print(state.target.name, state.player.health_pct)
    ```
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
        """Configure a `WowSDK` session (does not start capture until `start()` or `with`).

        Defaults to **read-only dry-run mode** — no keys can be sent unless you pass
        `live=True` (Windows only) and later call `arm()` while WoW is focused.

        Parameters:
            navmesh_dir: Folder with `<map_id>/` navmesh files. Defaults to `"runs/navmesh"`.
            move_keys: Movement bindings for steering helpers (`MoveKeys(forward="w", ...)`).
            kill_hotkey: Global emergency disarm shortcut (default `"ctrl+0"`).
            max_hz: Maximum capture rate in frames per second (default `30.0`).
            actuator: Pass a `FakeActuator` for offline testing (cannot be combined with `live=True`).
            clock: Custom `Clock` for tests (defaults to `SystemClock`).
            window_title: Capture-only title substring override (disables live input even if `live=True`).
            live: Keyword-only opt-in enabling Windows live input (default `False`).
            cap_s: Optional max armed duration in seconds before auto-disarm (`None` = no limit).

        Raises:
            ValueError: If `actuator` is not a `FakeActuator`, is combined with `live=True`,
                or `kill_hotkey` contains an unknown key/modifier.
            RuntimeError: If `live=True` on a non-Windows platform.
        """
        if actuator is not None and (not isinstance(actuator, FakeActuator) or live):
            raise ValueError("actuator injection is for offline recording only")
        if live and sys.platform != "win32":
            raise RuntimeError("live input requires Windows")
        self.clock: Clock = clock if clock is not None else SystemClock()
        """Stopwatch (`mono_ns`) and calendar (`wall_ns`) clock used by this session."""
        self.move_keys: MoveKeys = move_keys if move_keys is not None else MoveKeys()
        """Movement key bindings used by `walker_to()` and `walk_to()`."""
        self._frame_slot: Latest[Frame] = Latest()
        self._state_slot: Latest[GameState] = Latest()
        self._worker = StateBridgeWorker(self._frame_slot, self._state_slot, self.clock)
        self.navmeshes = NavMeshStore(Path(navmesh_dir) if navmesh_dir is not None else Path("runs/navmesh"))
        """Per-zone navmesh cache and background loader."""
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
        """Access the internal `Interlocks` tracker (offline `FakeActuator` sessions only).

        Raises `AttributeError` in live or dry-run sessions; use `status()` instead.
        """
        if self._fake is None:
            raise AttributeError("live interlocks are internal; use status()")
        return self._interlocks

    @property
    def frame_slot(self) -> Latest[Frame]:
        """Inject synthetic `Frame` objects during offline `FakeActuator` tests.

        Raises `AttributeError` in live or dry-run sessions.
        """
        if self._fake is None:
            raise AttributeError("frame injection requires FakeActuator")
        return self._frame_slot

    @property
    def state_slot(self) -> Latest[GameState]:
        """Inject synthetic `GameState` snapshots during offline `FakeActuator` tests.

        Raises `AttributeError` in live or dry-run sessions.
        """
        if self._fake is None:
            raise AttributeError("state injection requires FakeActuator")
        return self._state_slot

    def start(self) -> None:
        """Start the decoder, Windows capture (if applicable), kill listener (`live=True`), and safety watchdog.

        Safe to call more than once; repeated calls while started do nothing.
        Always pair with `stop()`, or prefer `with WowSDK() as bot:` which calls both automatically.
        Input always starts **disarmed**.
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
        """Disarm, attempt to release all held keys, stop all background threads, and clear frames.

        Called automatically when exiting a `with WowSDK() as bot:` block.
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
        """Called on entering `with WowSDK() as bot:`; starts capture/decoding and returns `self`."""
        self.start()
        return self

    def __exit__(self, *_exc: object) -> None:
        """Called on leaving `with WowSDK() as bot:` (even on exceptions); disarms, releases keys, and stops."""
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
        """Return the reason `arm()` would currently refuse, or `None` if all safety gates pass.

        Common codes: `"dry_run"`, `"kill_unavailable"`, `"capture_unavailable"`,
        `"window_unverified"`, `"no_progress"`, `"stale_perception"`, `"decode_loss"`,
        `"chat_open"`, `"chat_unknown"`, `"modifiers_down"`, `"focus_lost"`,
        `"release_uncertain"`, `"time_cap"`.

        Pass `require_focus=False` to check everything except window focus.
        """
        with self._dispatch:
            return self._blocker(require_focus=require_focus)

    def arm(self, *, expected_generation: int | None = None) -> None:
        """Enable live (or fake) input if every safety gate passes right now.

        Does not throw on refusal — **always check `bot.armed` afterwards** (and inspect
        `bot.status().last_refusal` if `False`).

        Requires: `live=True` (or `FakeActuator`), healthy kill hotkey, healthy capture
        of the uniquely verified WoW: Forever window, advancing fresh observations,
        known-closed chat edit box, no modifier keys held, and window focus.

        If `expected_generation` is given and no longer matches `status().generation`,
        the call is ignored (prevents delayed arming after a disarm or kill).

        ```python
        bot.arm()
        if not bot.armed:
            print("Arm refused:", bot.status().last_refusal)
        ```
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
        """Disable input immediately, bump `generation`, and attempt to release all held keys.

        Safe to call even when already disarmed. Releasing keys cannot cancel native
        in-game `/follow` or auto-run.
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
        """`True` if input is currently armed and eligible to send keystrokes."""
        return self._interlocks.armed

    @property
    def running(self) -> bool:
        """Compatibility alias for `armed` (does **not** indicate whether capture is running).

        Check `bot.status().capturing` to see if capture is active.
        """
        return self.armed

    def now_s(self) -> float:
        """Return monotonic elapsed time in seconds (`self.clock.mono_ns() / 1e9`)."""
        return self.clock.mono_ns() / 1e9

    def state(self) -> GameState | None:
        """Return the latest reliable snapshot immediately, or `None` if unavailable or stale.

        Already checks freshness (default 1,500 ms) and verifies capture health and
        counter alignment. Call it again for newer data — a saved snapshot never mutates.

        ```python
        state = bot.state()
        if state is not None:  # Python's None is similar to JavaScript's null.
            print(state.target.name)
        ```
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
        """Return the newest captured `Frame` (including `frame_id`, timestamps, and BGRA image), or `None`."""
        return self._frame_slot.get()[1]

    def latest_frame(self) -> np.ndarray | None:
        """Return the newest captured screenshot as an `H x W x 3` BGR NumPy array, or `None`.

        Useful for optional OpenCV experiments (`wow-sdk` itself does not require `cv2` at runtime).
        """
        frame = self.latest_frame_packet()
        return None if frame is None else frame.image[..., :3]

    def party_messages(self) -> tuple[PartyMessage, ...]:
        """Drain and return all unread completed party messages once, in arrival order.

        **Side effect:** Clears the consumer inbox so each message is delivered once.
        Queue holds up to 128 messages; if full, oldest messages drop (`status().chat_dropped`).
        Use `recent_party_messages()` for non-destructive observer access (e.g. a dashboard).
        """
        return self._worker.messages.drain()

    def recent_party_messages(self, after: int = 0) -> tuple[tuple[int, PartyMessage], ...]:
        """Return `(sequence_number, PartyMessage)` pairs newer than `after` without draining the inbox.

        Safe for multiple viewers/dashboards — never consumes messages from `party_messages()`.
        Retains at most the latest 128 messages.
        """
        return self._worker.messages.recent(after)

    def recent_input_results(self, after: int = 0) -> tuple[InputResult, ...]:
        """Return `InputResult` records with `id > after` (keeps the latest 256 attempts)."""
        with self._dispatch:
            return tuple(result for result in self._input_results if result.id > after)

    def status(self) -> SDKStatus:
        """Return a diagnostic `SDKStatus` snapshot explaining capture, state, arming, refusals, and chat health.

        Check this first when `bot.state()` returns `None` or an input call returns `False`:

        ```python
        st = bot.status()
        print(st.observation_fault, st.capture_error, st.last_refusal, st.last_error)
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
        """Return the loaded `NavMesh` for `map_id` (or current player map), or start loading it in the background.

        Returns `None` while loading or if no mesh exists under `navmesh_dir`. Never blocks on disk I/O.
        """
        if map_id is None:
            s = self.state()
            map_id = s.player.map_id if s is not None else None
        return self.navmeshes.walking(map_id)

    def find_path(self, to: Point, *, extra_cost: Callable[[Point], float] | None = None) -> Route | str:
        """Compute a navmesh `Route` from the player's current position to `to` (`(north, west)` in yards).

        May load the zone's mesh synchronously on first call. Returns a human-readable error string
        if player position is unknown, no mesh exists, or no path connects start and goal.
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
        """Replace the currently held keys with `keys` (case-insensitive names from `VK`).

        Keys removed since the last call are released first. New key-downs count against
        the sliding 20-downs/second budget and require `live=True` (or `FakeActuator`),
        `arm()`, focus, closed chat, and released modifiers. Passing `set()` releases holds.

        Returns `True` if accepted at the OS boundary (or recorded on a fake actuator),
        `False` if refused (check `status().last_refusal`). Note that `set_held_keys(set())`
        succeeds even when disarmed or in dry-run so cleanup always works.

        Raises `ValueError` if any key name is not in `VK`.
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
        """Press and release one key (case-insensitive name from `VK`).

        Live taps hold the key for ~30 ms (`TAP_HOLD_S`) using Win32 hardware scan codes
        so WoW recognizes the input. Counts as 1 down against the 20-downs/second budget.

        Returns `True` when down and up were delivered at the OS boundary (or recorded
        on a fake actuator). This does **not** prove WoW cast a spell or acted on it —
        check subsequent `GameState` observations (e.g. `casts_ok_seq` or cooldowns).
        Returns `False` if refused (check `status().last_refusal`).

        Raises `ValueError` if `key` is not in `VK`.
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

    def _party_clipboard(self, text: str) -> AbstractContextManager[int | None]:
        return nullcontext(None) if self._fake is not None else temporary_text(text)

    def send_party(self, text: str) -> bool:
        """Attempt one `/p <text>` message in focused WoW. Requires `live=True` and `arm()`.

        Pass one printable plain-text line up to 180 UTF-8 bytes with no leading `/`.
        Invalid text raises `ValueError`. Sequence: Enter -> paste `/p <text>` -> Enter,
        waiting up to 1.5 s per step for advancing observations and edit-box state changes.
        Keep hands off the keyboard until it returns. Reserves 4 events in the 20/s budget.

        The Windows clipboard must be empty or plain text; images/rich text are refused
        (`clipboard_not_plain_text`). Earlier text is restored unless you copied something
        newer during the call (`clipboard_changed`). Fake sessions never touch the clipboard.

        Returns `True` when the submit Enter key was sent — **not** proof that WoW sent
        the line or that a party member saw it. Returns `False` on refusal or interruption
        (disarms and sets `status().last_refusal`; an interrupted call can leave a draft
        open in chat). No automatic retries.
        """
        if (not isinstance(text, str) or not text.strip() or text.lstrip().startswith("/")
                or not text.isprintable() or len(text.encode("utf-8")) > 180):
            raise ValueError("expected one printable party message, no leading slash, up to 180 UTF-8 bytes")
        with self._dispatch:
            generation = self._interlocks.generation
            if self._sending:
                return self._record("send_party", set(), "chat_busy")
            if self._actuator and self._actuator.held:
                return self._record("send_party", set(), "key_held")
            if reason := self._down_blocker(generation, 4):
                return self._record("send_party", set(), reason)
            self._sending = True
        submitted = False
        reason = None
        try:
            with self._party_clipboard("/p " + text) as token:
                self._chat_step(generation, "open", token)
                counter = self._chat_step(generation, "paste", token)
                self._chat_step(generation, "submit", token, counter)
                submitted = True
                self._chat_step(generation, "closed", None)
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
                self._record("send_party", set(), None if submitted else reason or "chat_interrupted")
        return submitted

    def _chat_step(self, generation: int, step: str, token: int | None, previous: int | None = None) -> int:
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
                if token is not None and _sequence() != token:
                    raise _ChatAbort("clipboard_changed")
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
        """Attempt to release every key the actuator considers held down, even across faults.

        If a key-up fails, sets `status().last_error = "release_uncertain"` and disarms.
        Cannot cancel native in-game `/follow` or auto-run.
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
        """Build a tick-by-tick steering helper toward `to` (`(north, west)` in yards).

        Returns `MeshSteering` if a loaded navmesh has a multi-corner route, otherwise
        straight-line `Steering`. `arrive_yd` is the stopping radius in yards (default `3.0`).
        Call `walker.keys(state, bot.now_s())` each tick and pass the result to `set_held_keys()`.
        """
        s = self.state()
        mesh = self.navmesh(s.player.map_id if s is not None else None) if use_mesh else None
        steer, _, _ = steer_to(
            s, to, arrive_yd, mesh=mesh, use_mesh=use_mesh, move_keys=self.move_keys, release=self._release
        )
        return steer

    def sleep_tick(self, hz: float = 20.0) -> float:
        """Sleep the remaining time budget for one loop tick at `hz` (default `20.0` = 50 ms) and return `now_s()`.

        With `ManualClock`, advances the clock by one period immediately instead of sleeping.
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
        """Blocking helper that steers to `to` (`(north, west)` in yards) at 20 Hz and releases keys on exit.

        Returns one of: `"arrived"`, `"stuck"`, `"interrupted"`, `"timeout"`, `"disarmed"`, `"no_position"`.
        Requires `arm()` before calling; returns `"disarmed"` immediately otherwise.

        Parameters:
            to: Destination `(world_x=north, world_y=west)` in yards.
            arrive_yd: Stopping radius in yards (default `3.0`).
            use_mesh: Upgrade to navmesh routing when loaded (default `True`).
            sidesteps: Max alternating blind sidesteps when stuck (default `3`).
            stop_if: Optional predicate receiving `GameState`; returning `True` stops with `"interrupted"`.
            timeout_s: Optional timeout in seconds (`None` = no timeout).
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
        """Poll `bot.state()` at `hz` until `predicate(state)` returns `True` or `timeout_s` elapses.

        Works while disarmed (read-only). Returns `True` if matched in time, `False` on timeout.

        ```python
        if bot.wait_until(lambda s: s.target.exists, timeout_s=5.0):
            print("Target selected!")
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
