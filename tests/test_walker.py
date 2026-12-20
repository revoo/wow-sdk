"""Tests for wow_sdk.walker (M5): Steering, Release, MeshSteering, Rounder, plate_bearing."""

from __future__ import annotations

import math
from pathlib import Path

import pytest

from wow_sdk.keys import MoveKeys
from wow_sdk.types import ActionSlot, CombatEvents, GameState, MotionState, PlayerState, TargetState
from wow_sdk.walker import (
    NO_GAIN_S,
    STUCK_S,
    TURN_RATE,
    TURN_START,
    TURN_STOP,
    MeshSteering,
    Release,
    Rounder,
    Steering,
    off_course,
    plate_bearing,
    steer_to,
)

from .test_navmesh import _build_u_corridor_files


def _state(x: float = 0.0, y: float = 0.0, facing: float = 0.0, map_id: int | None = 1433) -> GameState:
    return GameState(
        t_mono_ns=0,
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
        action_slots=tuple(
            ActionSlot(i, False, None, None, None, "none", False, False, False) for i in range(1, 9)
        ),
        plates=(),
        plates_total=0,
        plate_name=None,
    )


def test_off_course_and_plate_bearing() -> None:
    # North = +x, West = +y; facing=0 is north
    assert off_course((0.0, 0.0), 0.0, (10.0, 0.0)) == pytest.approx(0.0)
    assert off_course((0.0, 0.0), 0.0, (0.0, 10.0)) == pytest.approx(math.pi / 2)
    assert off_course((0.0, 0.0), 0.0, (0.0, -10.0)) == pytest.approx(-math.pi / 2)
    # Wrap-around across +/-pi
    assert off_course((0.0, 0.0), math.pi - 0.1, (-10.0, -1.0)) == pytest.approx(
        math.atan2(-1.0, -10.0) - (math.pi - 0.1) + 2 * math.pi, abs=1e-6
    )

    assert plate_bearing(1.0, 0.0) == pytest.approx(1.0)
    assert plate_bearing(1.0, 1.0) == pytest.approx(1.0 - math.pi / 4)
    assert plate_bearing(1.0, -1.0) == pytest.approx(1.0 + math.pi / 4)


def test_steering_hysteresis_arrival_and_stuck() -> None:
    mk = MoveKeys(forward="w", turn_left="q", turn_right="e")
    steer = Steering(50.0, 0.0, arrive_yd=3.0, move_keys=mk)

    # On course -> forward only
    assert steer.keys(_state(0.0, 0.0, 0.0), 0.0) == {"w"}
    assert steer.turning is False

    # Turn beyond TURN_START (0.35), within RUN_WHILE_TURNING (0.8) -> forward + turn_right
    assert steer.keys(_state(0.0, 0.0, TURN_START + 0.05), 0.1) == {"w", "e"}
    assert steer.turning is True

    # Hysteresis: inside TURN_START but still outside TURN_STOP (0.12) -> keeps turning
    assert steer.keys(_state(0.0, 0.0, TURN_STOP + 0.05), 0.2) == {"w", "e"}
    assert steer.turning is True

    # Drops inside TURN_STOP -> stops turning
    assert steer.keys(_state(0.0, 0.0, TURN_STOP - 0.05), 0.3) == {"w"}
    assert steer.turning is False

    # Sharp turn >= RUN_WHILE_TURNING -> turns in place without forward
    assert steer.keys(_state(0.0, 0.0, 1.2), 0.4) == {"e"}

    # Stuck: running for STUCK_S without moving >= 1 yd
    steer2 = Steering(50.0, 0.0, arrive_yd=3.0)
    steer2.keys(_state(0.0, 0.0, 0.0), 1.0)
    assert steer2.stuck() is False
    steer2.keys(_state(0.2, 0.0, 0.0), 1.0 + STUCK_S)
    assert steer2.stuck() is True

    # NO_GAIN_S stuck: creeping 1.1 yd every 2s horizontally without getting closer
    steer3 = Steering(50.0, 0.0, arrive_yd=3.0)
    steer3.keys(_state(0.0, 0.0, 0.0), 0.0)
    steer3.keys(_state(0.0, 1.5, 0.0), 1.5)
    steer3.keys(_state(0.0, 3.0, 0.0), 3.0)
    steer3.keys(_state(0.0, 4.5, 0.0), NO_GAIN_S + 0.1)
    assert steer3.stuck() is True

    # Arrival releases keys
    assert steer.arrived(_state(48.0, 0.0, 0.0)) is True
    assert steer.keys(_state(48.0, 0.0, 0.0), 5.0) == set()


def test_release_delay_learning_and_pending() -> None:
    rel = Release()
    assert rel.pending([(0.0, 1.0)], 0.5) == 0.0
    # Coasted 0.2s * TURN_RATE after a 0.5s left turn
    rel.learn(coast=0.2 * TURN_RATE, held_s=0.5)
    assert rel.samples == 1
    assert rel.delay == pytest.approx(0.2)
    assert rel.pending([(0.8, 1.0)], 1.0) == pytest.approx(0.2 * TURN_RATE)

    # Ignore implausible coast > DELAY_MAX
    rel.learn(coast=1.0 * TURN_RATE, held_s=1.2)
    assert rel.samples == 1


def test_mesh_steering_and_back_on(tmp_path: Path) -> None:
    mesh = _build_u_corridor_files(tmp_path / "1433")
    s_start = _state(10.0, 10.0, 0.0)
    steer, yd, note = steer_to(s_start, (10.0, 50.0), mesh=mesh)
    assert isinstance(steer, MeshSteering)
    assert yd > 80.0
    assert "navmesh" in note

    # First key tick aims toward north corner (~40, 15.25), not straight across canyon
    keys = steer.keys(s_start, 0.0)
    assert "w" in keys
    assert steer.arrived(s_start) is False

    # Cutting bends on open left leg: at (39, 15.25), clear_line to (44.75, 20) advances past first corner
    prev_k = steer.k
    steer.keys(_state(39.0, 15.25, 0.0), 1.0)
    assert steer.k >= prev_k

    # Arriving at goal
    assert steer.arrived(_state(10.0, 50.0, 0.0)) is True

    # Stuck slightly off the mesh inserts a back_on recovery waypoint instead of failing immediately
    s_off = _state(10.0, -2.0, 0.0)
    steer.keys(s_off, 2.0)
    steer.keys(s_off, 2.0 + STUCK_S)
    assert steer.stuck(s_off) is False
    assert steer.backs == 1
    assert steer.must == steer.k


def test_rounder_sidesteps_and_clip() -> None:
    r = Rounder()
    assert r.stuck((0.0, 0.0), (10.0, 0.0), 0.0, "test") is True
    assert r.step_to == pytest.approx((0.0, -15.0))  # 15 yd right of +north
    r.stepped()
    assert r.step_to is None

    assert r.stuck((0.0, 0.0), (10.0, 0.0), 1.0, "test") is True
    assert r.step_to == pytest.approx((0.0, 30.0))  # 30 yd left
    assert r.stuck((0.0, 0.0), (10.0, 0.0), 2.0, "test") is True
    assert r.step_to == pytest.approx((0.0, -45.0))  # 45 yd right
    assert r.stuck((0.0, 0.0), (10.0, 0.0), 3.0, "test") is False  # exhausted

    r.arrived()
    assert r.tries == 0

    # Clipping shorter than CLIP_MIN_YD stops rounding
    notes: list[str] = []
    r_clip = Rounder(say=notes.append)
    r_clip.clip = lambda here, _to: (here[0], here[1] - 1.0)
    assert r_clip.stuck((0.0, 0.0), (10.0, 0.0), 0.0, "ledge") is False
    assert len(notes) == 1
