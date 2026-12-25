"""End-to-end headless tests for WowSDK facade and CLI (M6)."""

from __future__ import annotations

import time
from dataclasses import replace
from pathlib import Path

import numpy as np
import pytest

from wow_sdk import FakeActuator, Frame, GameState, ManualClock, Route, WowSDK
from wow_sdk.cli import install_addon
from wow_sdk.statebridge import render
from wow_sdk.types import ActionSlot, CombatEvents, MotionState, PlayerState, TargetState

from .test_navmesh import _build_u_corridor_files


def _state(
    t_mono_ns: int,
    *,
    x: float | None = 10.0,
    y: float | None = 10.0,
    facing: float | None = 0.0,
    in_combat: bool = False,
    slot2_ready: bool = True,
    map_id: int | None = 1433,
) -> GameState:
    return GameState(
        t_mono_ns=t_mono_ns,
        frame_id=1,
        counter=1,
        player=PlayerState(
            health_pct=0.9,
            health_max=500,
            power_pct=0.8,
            power_max=100,
            power_type=3,
            combo_points=0,
            level=20,
            xp=100,
            xp_max=1000,
            money=500,
            bag_free=8,
            in_combat=in_combat,
            dead=False,
            ghost=False,
            casting=False,
            resting=False,
            mounted=False,
            merchant_open=False,
            gossip_open=False,
            loot_open=False,
            popup_shown=None,
            durability_pct=1.0,
            shapeshift_form=0,
            bonus_bar_offset=0,
            map_id=map_id,
            map_x=0.5,
            map_y=0.5,
            world_x=x,
            world_y=y,
            facing=facing,
            error=None,
            error_seq=0,
        ),
        target=TargetState(
            exists=False,
            name=None,
            guid=None,
            npc_id=None,
            level=None,
            health_pct=None,
            dead=None,
            attackable=None,
            tapped=None,
            has_mana=None,
            casting=None,
            attacking_me=None,
            classification=None,
            lootable=None,
            in_loot_range=None,
            skinnable=None,
        ),
        motion=MotionState(False, False, False, False, 0, 0.0),
        events=CombatEvents(0, 0, False, None, 0, 0, 0, None, False, 0, 0),
        action_slots=(
            ActionSlot(1, True, "ready", True, False, "in_range", False, False, False),
            ActionSlot(
                2,
                True,
                "ready" if slot2_ready else "cooling",
                slot2_ready,
                False,
                "in_range",
                False,
                False,
                False,
            ),
            *(ActionSlot(i, False, None, None, None, "none", False, False, False) for i in range(3, 9)),
        ),
        plates=(),
        plates_total=0,
        plate_name=None,
        chat_edit_open=False,
    )


def _push_rendered_frame(bot: WowSDK, s: GameState, frame_id: int = 1) -> None:
    img = np.zeros((1080, 1920, 4), dtype=np.uint8)
    render(img, s)
    frame = Frame(frame_id=frame_id, t_glass_ns=s.t_mono_ns, wall_ms=1000.0, image=img)
    bot.frame_slot.put(frame)


def test_headless_worker_loop_and_latest_frame(tmp_path: Path) -> None:
    _build_u_corridor_files(tmp_path / "1433")
    clock = ManualClock(mono_ns=1_000_000_000)
    act = FakeActuator()
    with WowSDK(navmesh_dir=tmp_path, actuator=act, clock=clock) as bot:
        assert bot.latest_frame() is None
        s0 = _state(clock.mono_ns(), x=10.0, y=10.0, facing=0.0, in_combat=True)
        _push_rendered_frame(bot, s0, frame_id=1)

        # Wait in real time for the background StateBridgeWorker thread to decode frame 1
        assert bot.state_slot.wait_newer(0, timeout=2.0) is not None
        assert bot.wait_until(lambda s: s.player.in_combat, timeout_s=1.0, hz=50.0) is True
        bgr = bot.latest_frame()
        assert bgr is not None and bgr.shape == (1080, 1920, 3)

        # find_path over U-corridor navmesh
        route = bot.find_path((10.0, 50.0))
        assert isinstance(route, Route) and route.length_yd > 80.0

        # Tap and held keys under arm and disarm
        assert bot.tap("2") is False  # disarmed
        bot.arm()
        assert bot.running is True
        assert bot.tap("2") is True
        assert act.tapped == ["2"]

        assert bot.set_held_keys({"w", "a"}) is True
        assert act.held == {"w", "a"}
        keys_before_release = len(bot.interlocks.keys)
        assert bot.set_held_keys({"w"}) is True  # diffs cleanly: lets go 'a', keeps 'w'
        assert act.held == {"w"}
        assert len(bot.interlocks.keys) == keys_before_release

        # Lost focus releases held keys and requires rearm
        act.is_focused = False
        assert bot.set_held_keys({"w"}) is False
        assert act.held == set()
        assert not bot.armed

        # Disarm -> running becomes False
        bot.disarm("done")
        assert bot.running is False


def test_walk_to_arrived_interrupted_timeout_and_no_pos(monkeypatch: pytest.MonkeyPatch) -> None:
    clock = ManualClock(mono_ns=10_000_000_000)
    act = FakeActuator()
    bot = WowSDK(actuator=act, clock=clock)

    pos_x = [0.0]
    orig_sleep = bot.sleep_tick

    def advancing_sleep(hz: float = 20.0) -> float:
        res = orig_sleep(hz)
        pos_x[0] += 1.0
        bot.state_slot.put(_state(clock.mono_ns(), x=pos_x[0], y=0.0, facing=0.0))
        return res

    bot.state_slot.put(_state(clock.mono_ns(), x=0.0, y=0.0, facing=0.0))
    bot.arm()
    monkeypatch.setattr(bot, "sleep_tick", advancing_sleep)
    assert bot.walk_to((5.0, 0.0), arrive_yd=2.0, use_mesh=False) == "arrived"
    assert act.held == set()

    # Interrupted by stop_if
    bot.state_slot.put(_state(clock.mono_ns(), x=0.0, y=0.0, facing=0.0, in_combat=True))
    assert bot.walk_to((50.0, 0.0), use_mesh=False, stop_if=lambda s: s.player.in_combat) == "interrupted"

    # no_position
    bot.state_slot.put(_state(clock.mono_ns(), x=None, y=None, facing=None))
    assert bot.walk_to((50.0, 0.0), use_mesh=False) == "no_position"

    # Timeout with stationary player
    monkeypatch.undo()
    bot.state_slot.put(_state(clock.mono_ns(), x=0.0, y=0.0, facing=0.0))
    res = bot.walk_to((100.0, 0.0), use_mesh=False, timeout_s=0.1)
    assert res == "timeout"

    # Disarmed mid-walk
    bot.disarm("test")
    assert bot.walk_to((50.0, 0.0), use_mesh=False) == "disarmed"


def test_walk_to_stuck_exhausts_sidesteps(monkeypatch: pytest.MonkeyPatch) -> None:
    clock = ManualClock(mono_ns=5_000_000_000)
    act = FakeActuator()
    bot = WowSDK(actuator=act, clock=clock)

    orig_sleep = bot.sleep_tick
    facing = [0.0]

    def blocked_sleep(hz: float = 20.0) -> float:
        res = orig_sleep(hz)
        # Allow turning in place while keeping position pinned at (0, 0) (blocked by obstacle)
        turn = (1 if "a" in act.held else 0) - (1 if "d" in act.held else 0)
        facing[0] = (facing[0] + turn * 0.25) % (2 * 3.141592653589793)
        bot.state_slot.put(_state(clock.mono_ns(), x=0.0, y=0.0, facing=facing[0]))
        return res

    bot.state_slot.put(_state(clock.mono_ns(), x=0.0, y=0.0, facing=0.0))
    bot.arm()
    monkeypatch.setattr(bot, "sleep_tick", blocked_sleep)
    assert bot.walk_to((100.0, 0.0), use_mesh=False, sidesteps=2, timeout_s=20.0) == "stuck"
    assert act.held == set()


def test_wait_until_timeout_and_unknown_key() -> None:
    clock = ManualClock(mono_ns=1_000_000_000)
    act = FakeActuator()
    bot = WowSDK(actuator=act, clock=clock)
    bot.arm()
    s = _state(clock.mono_ns())
    bot.state_slot.put(replace(s, player=replace(s.player, in_combat=False)))
    assert bot.wait_until(lambda st: st.player.in_combat, timeout_s=0.15, hz=20.0) is False
    with pytest.raises(ValueError):
        bot.tap("invalid_key_xyz")


def test_cli_install_addon(tmp_path: Path) -> None:
    missing = tmp_path / "nope"
    assert install_addon(missing) == 1

    wow_dir = tmp_path / "_forever_"
    wow_dir.mkdir()
    assert install_addon(wow_dir) == 0
    dest = wow_dir / "Interface" / "AddOns" / "StateBridgeSDK"
    assert (dest / "StateBridgeSDK.toc").is_file()
    assert (dest / "StateBridgeSDK.lua").is_file()
    assert (dest / "Chat.lua").is_file()
    assert (dest / "Bindings.lua").is_file()
    assert "Bindings.lua" in (dest / "StateBridgeSDK.toc").read_text()
    (dest / "local.txt").write_text("original")
    assert install_addon(wow_dir) == 0
    backup, = dest.parent.glob("StateBridgeSDK.backup-*")
    assert (backup / "local.txt").read_text() == "original"


def test_incomplete_source_preserves_installed_addon(tmp_path: Path, monkeypatch) -> None:
    monkeypatch.setattr("wow_sdk.cli.ADDON_SOURCE", tmp_path / "missing")
    dest = tmp_path / "Interface" / "AddOns" / "StateBridgeSDK"
    dest.mkdir(parents=True)
    previous = dest / "Chat.lua"
    previous.write_text("original")
    assert install_addon(tmp_path) == 1
    assert previous.read_text() == "original"


def test_walk_to_focus_loss_requires_rearm(monkeypatch: pytest.MonkeyPatch) -> None:
    clock = ManualClock(mono_ns=1_000_000_000)
    act = FakeActuator(focused=True)
    bot = WowSDK(actuator=act, clock=clock)

    orig_sleep = bot.sleep_tick
    ticks, pos_x = [0], [0.0]

    def pause_then_move_sleep(hz: float = 20.0) -> float:
        res = orig_sleep(hz)
        ticks[0] += 1
        if ticks[0] == 1:
            act.is_focused = False
        elif "w" in act.held:
            pos_x[0] += 1.0
        bot.state_slot.put(_state(clock.mono_ns(), x=pos_x[0], y=0.0, facing=0.0))
        return res

    bot.state_slot.put(_state(clock.mono_ns(), x=0.0, y=0.0, facing=0.0))
    bot.arm()
    monkeypatch.setattr(bot, "sleep_tick", pause_then_move_sleep)
    assert bot.walk_to((10.0, 0.0), arrive_yd=2.0, use_mesh=False, sidesteps=0, timeout_s=10.0) == "disarmed"
    assert not act.held
    act.is_focused = True
    assert not bot.tap("1")
    bot.arm()
    assert bot.walk_to((10.0, 0.0), arrive_yd=2.0, use_mesh=False, sidesteps=0, timeout_s=10.0) == "arrived"
    assert act.held == set()


def test_walk_to_upgrades_to_navmesh_after_async_load(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    _build_u_corridor_files(tmp_path / "1433")
    clock = ManualClock(mono_ns=2_000_000_000)
    act = FakeActuator(focused=True)
    bot = WowSDK(navmesh_dir=tmp_path, actuator=act, clock=clock)

    orig_sleep = bot.sleep_tick
    seen_after_load: list[set[str]] = []
    ready_to_record = [False]

    def sync_sleep(hz: float = 20.0) -> float:
        if ready_to_record[0]:
            seen_after_load.append(set(act.held))
        else:
            deadline = time.monotonic() + 2.0
            while bot.navmeshes.loading(1433) and time.monotonic() < deadline:
                time.sleep(0.01)
            ready_to_record[0] = True
        res = orig_sleep(hz)
        bot.state_slot.put(_state(clock.mono_ns(), x=10.0, y=10.0, facing=0.0, map_id=1433))
        return res

    bot.state_slot.put(_state(clock.mono_ns(), x=10.0, y=10.0, facing=0.0, map_id=1433))
    bot.arm()
    monkeypatch.setattr(bot, "sleep_tick", sync_sleep)
    res = bot.walk_to(
        (10.0, 50.0),
        use_mesh=True,
        timeout_s=5.0,
        stop_if=lambda _s: len(seen_after_load) >= 1,
    )
    assert res == "interrupted"
    # Once U-corridor navmesh finishes loading, walk_to upgrades from turning left ("a") across the canyon
    # to walking north ("w") around the corridor corner.
    assert seen_after_load == [{"w"}]


def test_dispatch_budget_fault_and_dry_run(monkeypatch) -> None:
    # Mock a Windows capture construction without starting any capture or Windows hotkeys.
    from wow_sdk import bot as bot_module
    from wow_sdk.capture import WindowCaptureSource

    clock = ManualClock()
    act = FakeActuator()
    bot = WowSDK(actuator=act, clock=clock)
    bot.state_slot.put(_state(clock.mono_ns(), x=0, y=0, facing=0))
    bot.arm()
    for _ in range(19):
        assert bot.tap("1")
    assert not bot.set_held_keys({"a", "w"})
    assert bot.status().last_refusal == "rate_limit"
    assert len(act.pressed) == 19
    assert bot.set_held_keys({"w"})
    bot.disarm("kill")
    bot.arm()
    assert not bot.tap("1")
    assert act.held == set()

    monkeypatch.setattr(bot_module.sys, "platform", "win32")
    dry = WowSDK(clock=clock)
    assert isinstance(dry._capture, WindowCaptureSource)
    assert dry.status().dry_run
    dry.arm()
    assert not dry.armed and not dry.tap("w")
    assert dry.status().last_refusal == "dry_run"


def test_uncertain_release_attempts_every_key_and_latches() -> None:
    class FaultyActuator(FakeActuator):
        def _up(self, key: str) -> None:
            if key == "a":
                raise OSError("synthetic key-up error")
            super()._up(key)

    clock = ManualClock()
    act = FaultyActuator()
    bot = WowSDK(actuator=act, clock=clock)
    bot.state_slot.put(_state(clock.mono_ns(), x=0, y=0, facing=0))
    bot.arm()
    assert bot.set_held_keys({"a", "w"})
    bot.disarm("kill")
    assert act.held == {"a"} and "w" in act.released
    assert bot.status().last_error == "release_uncertain"
    bot.arm()
    assert not bot.armed
    assert not bot.tap("w")

def test_held_keys_release_on_watchdog_fault_without_owner_polling() -> None:
    import threading

    class WatchedActuator(FakeActuator):
        released_key = threading.Event()

        def _up(self, key: str) -> None:
            super()._up(key)
            self.released_key.set()

    clock = ManualClock()
    actuator = WatchedActuator()
    with WowSDK(actuator=actuator, clock=clock) as bot:
        bot.state_slot.put(_state(clock.mono_ns(), x=0, y=0, facing=0))
        bot.arm()
        assert bot.set_held_keys({"w"})
        clock.advance(1_500_000_001)
        assert actuator.released_key.wait(1)
        assert not bot.armed and actuator.held == set()


def test_second_down_failure_releases_first_down() -> None:
    class FaultyActuator(FakeActuator):
        def _down(self, key: str) -> None:
            if key == "w":
                raise OSError("synthetic second down failed")
            super()._down(key)

    clock = ManualClock()
    actuator = FaultyActuator()
    bot = WowSDK(actuator=actuator, clock=clock)
    bot.state_slot.put(_state(clock.mono_ns(), x=0, y=0, facing=0))
    bot.arm()
    with pytest.raises(OSError):
        bot.set_held_keys({"a", "w"})
    assert actuator.events == [("down", "a"), ("up", "a")]
    assert not bot.armed
    assert bot.status().last_error == "input_error"

def test_live_gates_with_mocked_capture_registration_and_window(monkeypatch) -> None:
    import threading

    from wow_sdk import bot as bot_module

    class RecordingLiveActuator(FakeActuator):
        def __init__(self, verified_hwnd):
            super().__init__()
            self.verified_hwnd = verified_hwnd
            self.dispatched = threading.Event()

        def focused(self):
            return super().focused() and self.verified_hwnd() == 9

        def _down(self, key):
            super()._down(key)
            self.dispatched.set()

    class RecordingCapture:
        def __init__(self, clock, slot, *_args, **_kwargs):
            self.clock, self.slot = clock, slot
            self.identity = object()
            self.error = None
            self.healthy = False
            self.verified = True

        def start(self):
            self.healthy = True

        def stop(self):
            self.healthy = False

        def verified_hwnd(self):
            return 9 if self.verified and self.healthy else None

        def publish(self, number, *, edit=False):
            t = self.clock.mono_ns()
            state = replace(_state(t, x=0, y=0, facing=0), counter=number, chat_edit_open=edit)
            image = np.zeros((150, 750, 3), dtype=np.uint8)
            render(image, state)
            self.slot.put(Frame(number, t, 0, image, capture_identity=self.identity))

    class RecordingKill:
        def __init__(self, _bindings, handlers):
            self.handlers = handlers
            self.alive = False
            self.acknowledged = False

        def start(self):
            self.alive = True

        def stop(self):
            self.alive = False

        def healthy(self, name):
            return self.alive and self.acknowledged and name == "kill"

    monkeypatch.setattr(bot_module.sys, "platform", "win32")
    monkeypatch.setattr(bot_module, "WindowCaptureSource", RecordingCapture)
    monkeypatch.setattr(bot_module, "_LiveActuator", RecordingLiveActuator)
    monkeypatch.setattr(bot_module, "Hotkeys", RecordingKill)
    clock = ManualClock()
    with WowSDK(live=True, clock=clock) as bot:
        capture, kill, act = bot._capture, bot._hotkeys, bot._actuator
        assert isinstance(capture, RecordingCapture) and isinstance(kill, RecordingKill)
        assert isinstance(act, RecordingLiveActuator)

        def publish(number, *, edit=False):
            version = bot._state_slot.get()[0]
            capture.publish(number, edit=edit)
            assert bot._state_slot.wait_newer(version, timeout=2) is not None

        assert bot.arm_blocker() == "kill_unavailable"
        kill.acknowledged = True
        publish(1)
        assert bot.state() is not None and bot.arm_blocker() == "no_progress"
        publish(2, edit=None)
        assert bot.arm_blocker() == "chat_unknown"
        publish(3, edit=True)
        assert bot.arm_blocker() == "chat_open"
        publish(4)
        act.is_hands_off = False
        assert bot.arm_blocker() == "modifiers_down"
        act.is_hands_off = True
        capture.verified = False
        assert bot.arm_blocker() == "window_unverified"
        capture.verified = True
        bot.arm()
        assert bot.armed

        result = []
        caller = threading.Thread(target=lambda: result.append(bot.tap("1")))
        caller.start()
        assert act.dispatched.wait(1)
        kill.handlers["kill"]()
        caller.join(1)
        assert result == [True]  # kill released the already delivered down
        assert act.events == [("down", "1"), ("up", "1")]
        assert not bot.armed

        bot.arm()
        assert bot.set_held_keys({"w"})
        kill.alive = False
        assert not bot.tap("2") and not act.held
        assert bot.status().last_refusal == "kill_unavailable"
        kill.alive = True
        bot.arm()
        assert bot.set_held_keys({"w"})
        capture.identity = object()
        assert not bot.tap("2") and not act.held
        assert bot.status().last_refusal == "no_progress"
