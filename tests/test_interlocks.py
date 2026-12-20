"""Tests for wow_sdk.keys, wow_sdk.actuator, and wow_sdk.interlocks (M4)."""

from __future__ import annotations

import pytest

from wow_sdk.actuator import FakeActuator
from wow_sdk.clock import ManualClock
from wow_sdk.interlocks import MAX_KEYS_PER_S, Interlocks
from wow_sdk.keys import VK, MoveKeys, parse_hotkey
from wow_sdk.types import ActionSlot, CombatEvents, GameState, MotionState, PlayerState, TargetState


def _state(t_mono_ns: int = 0) -> GameState:
    return GameState(
        t_mono_ns=t_mono_ns,
        frame_id=1,
        counter=1,
        player=PlayerState(
            health_pct=1.0,
            health_max=100,
            power_pct=1.0,
            power_max=100,
            power_type=3,
            combo_points=0,
            level=1,
            xp=0,
            xp_max=400,
            money=0,
            bag_free=10,
            in_combat=False,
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
            map_id=1433,
            map_x=0.5,
            map_y=0.5,
            world_x=0.0,
            world_y=0.0,
            facing=0.0,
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
        action_slots=tuple(
            ActionSlot(i, False, None, None, None, "none", False, False, False) for i in range(1, 9)
        ),
        plates=(),
        plates_total=0,
        plate_name=None,
    )


def test_keys_and_move_keys() -> None:
    hk = parse_hotkey("Ctrl+Shift+0")
    assert hk.mods == 0x2 | 0x4
    assert hk.vk == VK["0"]
    with pytest.raises(ValueError):
        parse_hotkey("hyper+w")

    mk = MoveKeys(forward="W", turn_left="Q", turn_right="E")
    assert (mk.forward, mk.turn_left, mk.turn_right) == ("w", "q", "e")
    with pytest.raises(ValueError):
        MoveKeys(forward="nonexistent_key")


def test_fake_actuator() -> None:
    act = FakeActuator()
    act.hold("w")
    act.hold("w")  # idempotent while held
    assert act.held == {"w"}
    assert act.pressed == ["w"]

    act.tap("1")
    assert act.tapped == ["1"]
    assert act.held == {"w"}

    released = act.release_all()
    assert released == ["w"]
    assert act.held == set()
    assert act.released == ["1", "w"]


@pytest.mark.parametrize("focused,hands_off,visible,reason", [
    (False, True, True, "focus_lost"),
    (True, False, True, "modifiers_down"),
    (True, True, False, "stale_perception"),
])
def test_interlocks_disarm_and_release(focused, hands_off, visible, reason) -> None:
    clock = ManualClock()
    act = FakeActuator()
    locks = Interlocks(clock)
    locks.on_disarm.append(lambda _: act.release_all())
    locks.arm()
    act.hold("w")
    state = _state(clock.mono_ns()) if visible else None
    assert not Interlocks.all_hold(locks.evaluate(state, focused, hands_off))
    assert not locks.armed
    assert locks.reason == reason
    assert not act.held


def test_interlocks_rate_limit_time_cap_and_health() -> None:
    clock = ManualClock(mono_ns=1_000_000_000)
    healthy = True
    locks = Interlocks(clock, cap_s=5.0, health={"kill_unavailable": lambda: healthy})
    locks.arm()
    assert locks.run_left_s() == pytest.approx(5.0)
    assert locks.reserve(MAX_KEYS_PER_S - 1)
    assert not locks.reserve(2)
    assert locks.reserve(1)
    locks.disarm("kill")
    locks.arm()
    assert not locks.reserve(1)
    clock.advance(1_000_000_000)
    assert locks.reserve(20)
    clock.advance(5_000_000_000)
    fresh = _state(t_mono_ns=clock.mono_ns())
    assert not Interlocks.all_hold(locks.evaluate(fresh, focused=True))
    assert locks.reason == "time_cap"
    locks.arm()
    healthy = False
    assert not Interlocks.all_hold(locks.evaluate(fresh, focused=True))
    assert locks.reason == "kill_unavailable"
