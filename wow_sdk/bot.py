"""Thin composition facade (`WowSDK`) combining capture, StateBridge decoding, navmesh, interlocks, and steering."""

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
    capturing: bool
    capture_error: str | None
    protocol: int | None
    state_age_ms: float | None
    observation_fault: str | None
    progressing: bool
    focused: bool
    armed: bool
    generation: int
    dry_run: bool
    kill_healthy: bool
    held_keys: tuple[str, ...]
    last_refusal: str | None
    last_error: str | None
    disarm_reason: str | None
    observation_losses: int
    chat_dropped: int
    chat_gaps: int
    chat_incomplete: int


@dataclass(frozen=True, slots=True)
class InputResult:
    id: int
    t_mono_ns: int
    frame_id: int | None
    operation: str
    keys: tuple[str, ...]
    sent: bool
    reason: str | None
    recorded: bool


class _ChatAbort(Exception):
    pass


class WowSDK:
    """Class-agnostic synchronous hardware abstraction facade for WoW: Forever."""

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
        if actuator is not None and (not isinstance(actuator, FakeActuator) or live):
            raise ValueError("actuator injection is for offline recording only")
        if live and sys.platform != "win32":
            raise RuntimeError("live input requires Windows")
        self.clock: Clock = clock if clock is not None else SystemClock()
        self.move_keys: MoveKeys = move_keys if move_keys is not None else MoveKeys()
        self._frame_slot: Latest[Frame] = Latest()
        self._state_slot: Latest[GameState] = Latest()
        self._worker = StateBridgeWorker(self._frame_slot, self._state_slot, self.clock)
        self.navmeshes = NavMeshStore(Path(navmesh_dir) if navmesh_dir is not None else Path("runs/navmesh"))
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
        if self._fake is None:
            raise AttributeError("live interlocks are internal; use status()")
        return self._interlocks

    @property
    def frame_slot(self) -> Latest[Frame]:
        if self._fake is None:
            raise AttributeError("frame injection requires FakeActuator")
        return self._frame_slot

    @property
    def state_slot(self) -> Latest[GameState]:
        if self._fake is None:
            raise AttributeError("state injection requires FakeActuator")
        return self._state_slot

    def start(self) -> None:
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
        self.start()
        return self

    def __exit__(self, *_exc: object) -> None:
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
        with self._dispatch:
            return self._blocker(require_focus=require_focus)

    def arm(self, *, expected_generation: int | None = None) -> None:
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
        return self._interlocks.armed

    @property
    def running(self) -> bool:
        return self.armed

    def now_s(self) -> float:
        return self.clock.mono_ns() / 1e9

    def state(self) -> GameState | None:
        if self._fake is None:
            capture = self._capture
            if capture is None or not capture.healthy or not self._worker.matches_capture(capture.identity):
                return None
            state = self._worker.last_good if self._worker.fault is None else None
        else:
            state = self._state_slot.get()[1]
        return state if state is not None and state.is_fresh(self.clock.mono_ns()) else None

    def latest_frame_packet(self) -> Frame | None:
        return self._frame_slot.get()[1]

    def latest_frame(self) -> np.ndarray | None:
        frame = self.latest_frame_packet()
        return None if frame is None else frame.image[..., :3]

    def party_messages(self) -> tuple[PartyMessage, ...]:
        return self._worker.messages.drain()

    def recent_party_messages(self, after: int = 0) -> tuple[tuple[int, PartyMessage], ...]:
        return self._worker.messages.recent(after)

    def recent_input_results(self, after: int = 0) -> tuple[InputResult, ...]:
        with self._dispatch:
            return tuple(result for result in self._input_results if result.id > after)

    def status(self) -> SDKStatus:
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
        if map_id is None:
            s = self.state()
            map_id = s.player.map_id if s is not None else None
        return self.navmeshes.walking(map_id)

    def find_path(self, to: Point, *, extra_cost: Callable[[Point], float] | None = None) -> Route | str:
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
        """Attempt one /p message in focused WoW. Requires live=True and arm().

        Pass plain text only, up to 180 UTF-8 bytes. Invalid text raises ValueError.
        Uses Enter, clipboard paste and Enter. Keep hands off until it returns.
        The clipboard must be empty or plain text. A newer copy takes priority.

        True means the submit key was sent, not that another player received it.
        False means no confirmed submission. Check status().last_refusal and the
        game before trying again. An interrupted operation can leave chat open.
        No automatic retries. Fake sessions never touch the system clipboard.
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
        s = self.state()
        mesh = self.navmesh(s.player.map_id if s is not None else None) if use_mesh else None
        steer, _, _ = steer_to(
            s, to, arrive_yd, mesh=mesh, use_mesh=use_mesh, move_keys=self.move_keys, release=self._release
        )
        return steer

    def sleep_tick(self, hz: float = 20.0) -> float:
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
        deadline = self.now_s() + timeout_s
        while True:
            s = self.state()
            if s is not None and s.is_fresh(self.clock.mono_ns()) and predicate(s):
                return True
            if self.now_s() >= deadline:
                return False
            self.sleep_tick(hz)
