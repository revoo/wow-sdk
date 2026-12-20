"""Thin composition facade (`WowSDK`) combining capture, StateBridge decoding, navmesh, interlocks, and steering."""

from __future__ import annotations

import sys
import time
from collections.abc import Callable
from pathlib import Path
from typing import Literal

import numpy as np

from .actuator import Hotkeys, KeyActuator, LiveActuator
from .capture import Frame, WindowCaptureSource, find_forever_window, find_window_by_title
from .clock import Clock, ManualClock, SystemClock
from .interlocks import Interlocks
from .keys import VK, MoveKeys, parse_hotkey
from .navmesh import NavMesh, NavMeshStore, Route
from .slot import Latest
from .statebridge import StateBridgeWorker
from .types import GameState, Point
from .walker import MeshSteering, Release, Rounder, Steering, steer_to

WalkResult = Literal["arrived", "stuck", "interrupted", "timeout", "disarmed", "no_position"]


class WowSDK:
    """Class-agnostic synchronous hardware abstraction facade for WoW: Forever."""

    def __init__(
        self,
        navmesh_dir: Path | str | None = None,
        move_keys: MoveKeys | None = None,
        kill_hotkey: str = "ctrl+0",
        max_hz: float = 30.0,
        actuator: KeyActuator | None = None,
        clock: Clock | None = None,
        window_title: str | None = None,
    ) -> None:
        self.clock: Clock = clock if clock is not None else SystemClock()
        self.move_keys: MoveKeys = move_keys if move_keys is not None else MoveKeys()
        self._frame_slot: Latest[Frame] = Latest()
        self._state_slot: Latest[GameState] = Latest()
        self.worker = StateBridgeWorker(self._frame_slot, self._state_slot, self.clock)
        self.navmeshes = NavMeshStore(Path(navmesh_dir) if navmesh_dir is not None else Path("runs/navmesh"))
        self._release = Release()
        self._last_tick_ns: int | None = None

        def _find_window() -> int | None:
            if window_title:
                return find_window_by_title(window_title)
            win = find_forever_window()
            return None if win is None else win.hwnd

        if actuator is not None:
            self.actuator: KeyActuator = actuator
            self.capture: WindowCaptureSource | None = None
            self.hotkeys: Hotkeys | None = None
            self.interlocks = Interlocks(self.clock)
        else:
            if sys.platform != "win32":
                raise RuntimeError("LiveActuator requires Windows; pass actuator=FakeActuator() for headless use")
            self.actuator = LiveActuator(_find_window)
            self.capture = WindowCaptureSource(
                self.clock, self._frame_slot, _find_window, max_hz=max_hz,
                what=window_title or "game window", stall_s=None if window_title else 5.0,
            )
            hk = Hotkeys({"kill": parse_hotkey(kill_hotkey)}, {"kill": lambda: self.disarm("kill hotkey")})
            self.hotkeys = hk
            self.interlocks = Interlocks(
                self.clock,
                health={"kill key": lambda: hk.alive and "kill" not in hk.failed},
            )
        self.interlocks.on_disarm.append(lambda _reason: self.release_all())

    @property
    def frame_slot(self) -> Latest[Frame]:
        return self._frame_slot

    @property
    def state_slot(self) -> Latest[GameState]:
        return self._state_slot

    def start(self) -> None:
        self.worker.start()
        if self.capture is not None:
            self.capture.start()
        if self.hotkeys is not None:
            self.hotkeys.start()

    def stop(self) -> None:
        try:
            self.disarm("stopped")
        finally:
            if self.hotkeys is not None:
                self.hotkeys.stop()
            if self.capture is not None:
                self.capture.stop()
            self.worker.stop()

    def __enter__(self) -> WowSDK:
        self.start()
        return self

    def __exit__(self, *_exc: object) -> None:
        self.stop()

    def arm(self) -> None:
        self.interlocks.arm()

    def disarm(self, reason: str = "manual") -> None:
        self.interlocks.disarm(reason)

    @property
    def armed(self) -> bool:
        return self.interlocks.armed

    @property
    def running(self) -> bool:
        return self.interlocks.armed

    def now_s(self) -> float:
        return self.clock.mono_ns() / 1e9

    def state(self) -> GameState | None:
        return self._state_slot.get()[1]

    def latest_frame(self) -> np.ndarray | None:
        frame = self._frame_slot.get()[1]
        return None if frame is None else frame.image[..., :3]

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

    def _can_act(self) -> bool:
        checks = self.interlocks.evaluate(self.state(), self.actuator.focused(), self.actuator.hands_off())
        if not Interlocks.all_hold(checks):
            self.release_all()
            return False
        return True

    def set_held_keys(self, keys: set[str]) -> bool:
        if not self._can_act():
            return False
        want = {k.lower() for k in keys}
        for k in want:
            if k not in VK:
                raise ValueError(f"unknown key: {k!r}")
        for k in sorted(self.actuator.held - want):
            self.actuator.let_go(k)
        for k in sorted(want - self.actuator.held):
            self.actuator.hold(k)
            self.interlocks.note_key()
        return True

    def tap(self, key: str) -> bool:
        if not self._can_act():
            return False
        k = key.lower()
        if k not in VK:
            raise ValueError(f"unknown key: {k!r}")
        self.actuator.tap(k)
        self.interlocks.note_key()
        return True

    def release_all(self) -> None:
        self.actuator.release_all()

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
        start_s, rounder, sub = self.now_s(), Rounder(), None
        s0 = self.state()
        mesh0 = self.navmesh(s0.player.map_id) if (use_mesh and s0 is not None) else None
        walker, _, _ = steer_to(
            s0, to, arrive_yd, mesh=mesh0, use_mesh=use_mesh, move_keys=self.move_keys, release=self._release
        )
        mesh_built_for: int | None = s0.player.map_id if (mesh0 is not None and s0 is not None) else None
        try:
            while True:
                if not self.armed:
                    return "disarmed"
                if timeout_s is not None and (self.now_s() - start_s) >= timeout_s:
                    return "timeout"
                s = self.state()
                if s is None or not s.is_fresh(self.clock.mono_ns()):
                    self.set_held_keys(set())
                    if not self.armed:
                        return "disarmed"
                    self.sleep_tick(20.0)
                    continue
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
                if not self._can_act():
                    active.update(False, s.player.pos, self.now_s())
                    active.last_s = None
                    if not self.armed:
                        return "disarmed"
                    self.sleep_tick(20.0)
                    continue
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
                    self.set_held_keys(active.keys(s, self.now_s()))
                self.sleep_tick(20.0)
        finally:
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
