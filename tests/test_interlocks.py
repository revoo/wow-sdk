"""Tests for wow_sdk.keys, wow_sdk.actuator, and wow_sdk.interlocks (M4)."""

from __future__ import annotations

import pytest

from wow_sdk.actuator import FakeActuator
from wow_sdk.clock import ManualClock
from wow_sdk.interlocks import MAX_KEYS_PER_S, PERCEPTION_GRACE_S, Interlocks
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


def test_interlocks_soft_pauses_and_hard_disarms() -> None:
    clock = ManualClock(mono_ns=10_000_000_000)
    act = FakeActuator()
    disarms: list[str] = []
    locks = Interlocks(clock)

    def _on_disarm(reason: str) -> None:
        act.release_all()
        disarms.append(reason)

    locks.on_disarm.append(_on_disarm)

    fresh = _state(t_mono_ns=clock.mono_ns())
    assert locks.armed is False
    assert Interlocks.all_hold(locks.evaluate(fresh, focused=True)) is False

    # Arm and verify all hold
    locks.arm()
    assert locks.armed is True
    assert Interlocks.all_hold(locks.evaluate(fresh, focused=True, hands_off=True)) is True

    # Soft pause on lost focus -> stays armed
    act.hold("w")
    checks = locks.evaluate(fresh, focused=False, hands_off=True)
    assert Interlocks.all_hold(checks) is False
    assert checks["game focused"] is False
    assert locks.armed is True

    # Soft pause on modifier held -> stays armed
    checks = locks.evaluate(fresh, focused=True, hands_off=False)
    assert Interlocks.all_hold(checks) is False
    assert checks["Ctrl/Alt/Shift up"] is False
    assert locks.armed is True

    # 30s perception grace: soft pause < 30s, resets on fresh frame, hard disarm at 30s
    assert Interlocks.all_hold(locks.evaluate(None, focused=True)) is False
    assert locks.armed is True
    clock.advance(int((PERCEPTION_GRACE_S - 1.0) * 1e9))
    assert Interlocks.all_hold(locks.evaluate(None, focused=True)) is False
    assert locks.armed is True  # still within 30s grace

    # Fresh frame resets grace window
    fresh = _state(t_mono_ns=clock.mono_ns())
    assert Interlocks.all_hold(locks.evaluate(fresh, focused=True)) is True

    # Missing perception for full 30s -> hard disarm & release_all callback
    clock.advance(2_000_000_000)  # now fresh is stale (>1500ms)
    assert Interlocks.all_hold(locks.evaluate(fresh, focused=True)) is False
    assert locks.armed is True
    clock.advance(int(PERCEPTION_GRACE_S * 1e9))
    assert Interlocks.all_hold(locks.evaluate(fresh, focused=True)) is False
    assert locks.armed is False
    assert locks.reason == "interlock: perception"
    assert disarms == ["interlock: perception"]
    assert act.held == set()


def test_interlocks_rate_limit_time_cap_and_health() -> None:
    clock = ManualClock(mono_ns=1_000_000_000)
    act = FakeActuator()
    healthy = True
    locks = Interlocks(clock, cap_s=5.0, health={"kill key": lambda: healthy})
    locks.on_disarm.append(lambda _r: act.release_all())
    locks.arm()
    assert locks.run_left_s() == pytest.approx(5.0)

    # 20 keys within 1s is allowed; 21st trips rate limit
    for _ in range(MAX_KEYS_PER_S):
        locks.note_key()
    fresh = _state(t_mono_ns=clock.mono_ns())
    assert Interlocks.all_hold(locks.evaluate(fresh, focused=True)) is True

    locks.note_key()
    assert Interlocks.all_hold(locks.evaluate(fresh, focused=True)) is False
    assert locks.armed is False
    assert locks.reason == "interlock: rate limit"

    # Time cap disarm
    locks.arm()
    clock.advance(6_000_000_000)
    fresh = _state(t_mono_ns=clock.mono_ns())
    assert Interlocks.all_hold(locks.evaluate(fresh, focused=True)) is False
    assert locks.reason == "interlock: time cap"

    # Health check disarm
    locks.arm()
    healthy = False
    assert Interlocks.all_hold(locks.evaluate(fresh, focused=True)) is False
    assert locks.reason == "interlock: kill key"
