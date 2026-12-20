"""Headless regression tests for the study-aid `examples/patrol_and_fight.py` bot."""

from __future__ import annotations

from dataclasses import replace

from examples.patrol_and_fight import (
    BotConfig,
    PatrolAndFightBot,
    build_demo_state,
    choose_combat_slot,
    is_valid_target,
    pick_candidate_plate,
    run_demo,
)
from wow_sdk import FakeActuator, GameState, ManualClock, Plate, WowSDK
from wow_sdk.types import ActionSlot


def _plate(
    guid: str,
    *,
    screen_x: float | None = 0.0,
    level: int | None = 15,
    attackable: bool = True,
    dead: bool = False,
    player: bool = False,
    tapped: bool = False,
    classification: str | None = "normal",
) -> Plate:
    return Plate(
        size=(120, 30),
        level=level,
        reaction="hostile",
        attackable=attackable,
        dead=dead,
        in_combat=False,
        player=player,
        guid=guid,
        screen_x=screen_x,
        screen_y=0.45,
        name="Mob",
        tapped=tapped,
        classification=classification,
        targets_me=False,
    )


def _step(bot: WowSDK, brain: PatrolAndFightBot, simulated_state: GameState) -> str:
    # WowSDK.tap() and set_held_keys() inspect bot.state() inside Interlocks,
    # so tests push each snapshot through bot.state_slot just like the live worker.
    bot.state_slot.put(replace(simulated_state, chat_edit_open=False))
    if not bot.armed:
        bot.arm()
    return brain.tick(bot, bot.state(), bot.now_s())


def test_example_patrol_walks_and_advances_waypoints() -> None:
    clock = ManualClock(mono_ns=1_000_000_000)
    fake_actuator = FakeActuator(focused=True)
    bot = WowSDK(actuator=fake_actuator, clock=clock)
    bot.arm()
    brain = PatrolAndFightBot(BotConfig(patrol_square_yd=20.0, arrive_yd=3.0))

    # First tick auto-generates 20 yd square around (0, 0) -> wp 0 is (20, 0) due north (facing=0)
    state_at_start = build_demo_state(clock.mono_ns(), world_north=0.0, world_west=0.0, facing=0.0)
    assert _step(bot, brain, state_at_start) == "PATROL"
    assert brain.waypoints == ((20.0, 0.0), (20.0, 20.0), (0.0, 20.0), (0.0, 0.0))
    assert brain.waypoint_index == 0
    assert fake_actuator.held == {"w"}

    # Reaching wp 0 (20, 0) advances waypoint_index to 1 ((20, 20), to the west/left)
    clock.advance(100_000_000)
    state_near_wp0 = build_demo_state(clock.mono_ns(), world_north=19.5, world_west=0.0, facing=0.0)
    assert _step(bot, brain, state_near_wp0) == "PATROL"
    assert brain.waypoint_index == 1


def test_example_target_picking_and_safety_filters() -> None:
    clock = ManualClock(mono_ns=1_000_000_000)
    unsafe_elite = _plate("e1", screen_x=0.01, classification="elite")
    unsafe_tapped = _plate("t1", screen_x=0.02, tapped=True)
    unsafe_player = _plate("p1", screen_x=0.03, player=True)
    unsafe_boss = _plate("b1", screen_x=0.04, level=None)
    unsafe_high = _plate("h1", screen_x=0.05, level=19)
    safe_far = _plate("s2", screen_x=0.60, level=15)
    safe_center = _plate("s1", screen_x=-0.12, level=16)

    state_with_plates = build_demo_state(
        clock.mono_ns(),
        plates=(unsafe_elite, unsafe_tapped, unsafe_player, unsafe_boss, unsafe_high, safe_far, safe_center),
    )
    picked_plate = pick_candidate_plate(state_with_plates, max_level_above_player=1)
    assert picked_plate is safe_center

    # Target validation rejects "??" level and elites
    boss_target_state = replace(
        state_with_plates,
        target=replace(state_with_plates.target, exists=True, dead=False, attackable=True, tapped=False, level=None),
    )
    assert is_valid_target(boss_target_state, max_level_above_player=1) is False

    elite_target_state = replace(
        boss_target_state,
        target=replace(boss_target_state.target, level=15, classification="rareelite"),
    )
    assert is_valid_target(elite_target_state, max_level_above_player=1) is False


def test_example_fight_interrupt_proc_emergency_and_facing_error() -> None:
    clock = ManualClock(mono_ns=1_000_000_000)
    fake_actuator = FakeActuator(focused=True)
    bot = WowSDK(actuator=fake_actuator, clock=clock)
    bot.arm()
    config = BotConfig()
    brain = PatrolAndFightBot(config)

    # 1. Interrupt takes priority over main/proc when target is casting
    casting_state = build_demo_state(
        clock.mono_ns(),
        in_combat=True,
        target_exists=True,
        target_casting=True,
        target_screen_x=0.0,
        slot1_range="in_range",
        slot6_proc=True,
        slot7_interrupt_ready=True,
    )
    assert choose_combat_slot(casting_state, config) == 7
    assert _step(bot, brain, casting_state) == "FIGHT"
    assert fake_actuator.tapped[-1] == "7"

    # 2. Proc overlay takes priority over regular main/secondary attacks
    clock.advance(500_000_000)
    proc_state = build_demo_state(
        clock.mono_ns(),
        in_combat=True,
        target_exists=True,
        target_screen_x=0.0,
        slot1_range="in_range",
        slot6_proc=True,
    )
    assert choose_combat_slot(proc_state, config) == 6
    assert _step(bot, brain, proc_state) == "FIGHT"
    assert fake_actuator.tapped[-1] == "6"

    # 3. Emergency defensive (< 35% HP) beats everything else
    clock.advance(500_000_000)
    low_health_state = replace(
        casting_state,
        t_mono_ns=clock.mono_ns(),
        player=replace(casting_state.player, health_pct=0.25),
    )
    assert choose_combat_slot(low_health_state, config) == 4
    assert _step(bot, brain, low_health_state) == "FIGHT"
    assert fake_actuator.tapped[-1] == "4"

    # 4. New "facing" error with off-screen target triggers left turn spin
    clock.advance(500_000_000)
    facing_error_state = build_demo_state(
        clock.mono_ns(),
        in_combat=True,
        target_exists=True,
        target_screen_x=None,
        slot1_range="in_range",
    )
    facing_error_state = replace(
        facing_error_state,
        player=replace(facing_error_state.player, error="facing", error_seq=1),
    )
    assert _step(bot, brain, facing_error_state) == "FIGHT"
    assert "a" in fake_actuator.held

    # 5. Out-of-range melee + roughly facing holds forward ("w") to close gap
    clock.advance(1_000_000_000)  # spin window expires
    out_of_range_state = build_demo_state(
        clock.mono_ns(),
        in_combat=True,
        target_exists=True,
        target_screen_x=0.05,
        slot1_range="out_of_range",
    )
    # Put defensive slot on cooldown so main range move-closer isn't skipped
    slots_cooling = list(out_of_range_state.action_slots)
    slots_cooling[3] = ActionSlot(4, True, "cooling", True, False, "none", False, False, False)
    out_of_range_state = replace(out_of_range_state, action_slots=tuple(slots_cooling))
    assert _step(bot, brain, out_of_range_state) == "FIGHT"
    assert "w" in fake_actuator.held


def test_example_loot_and_rest_modes() -> None:
    clock = ManualClock(mono_ns=1_000_000_000)
    fake_actuator = FakeActuator(focused=True)
    bot = WowSDK(actuator=fake_actuator, clock=clock)
    bot.arm()
    brain = PatrolAndFightBot(BotConfig(rest_below_hp=0.70, rest_until_hp=0.92))

    # Dead lootable target -> LOOT mode taps interact ('f')
    loot_state = build_demo_state(
        clock.mono_ns(),
        health_pct=0.60,
        target_exists=True,
        target_dead=True,
        target_lootable=True,
    )
    assert _step(bot, brain, loot_state) == "LOOT"
    assert fake_actuator.held == set()
    assert fake_actuator.tapped[-1] == "f"

    # After target clears, HP 0.60 (< 0.70) enters REST and taps food slot ('5')
    clock.advance(500_000_000)
    rest_start_state = build_demo_state(clock.mono_ns(), health_pct=0.60)
    assert _step(bot, brain, rest_start_state) == "REST"
    assert fake_actuator.tapped[-1] == "5"
    assert fake_actuator.held == set()

    # Hysteresis: at HP 0.80 (>= 0.70 but < 0.92), stay in REST without moving
    clock.advance(500_000_000)
    rest_mid_state = build_demo_state(clock.mono_ns(), health_pct=0.80)
    assert _step(bot, brain, rest_mid_state) == "REST"
    assert fake_actuator.held == set()

    # Reaching >= 0.92 returns to PATROL
    clock.advance(500_000_000)
    recovered_state = build_demo_state(clock.mono_ns(), health_pct=0.95)
    assert _step(bot, brain, recovered_state) == "PATROL"
    assert "w" in fake_actuator.held


def test_example_dead_disarms_and_demo_runs() -> None:
    clock = ManualClock(mono_ns=1_000_000_000)
    fake_actuator = FakeActuator(focused=True)
    bot = WowSDK(actuator=fake_actuator, clock=clock)
    bot.arm()
    brain = PatrolAndFightBot()

    live_state = build_demo_state(clock.mono_ns())
    assert _step(bot, brain, live_state) == "PATROL"
    assert fake_actuator.held == {"w"}

    clock.advance(500_000_000)
    dead_state = replace(live_state, t_mono_ns=clock.mono_ns(), player=replace(live_state.player, dead=True))
    assert _step(bot, brain, dead_state) == "DEAD"
    assert fake_actuator.held == set()
    assert bot.armed is False

    assert run_demo() == 0


def test_bot_skeleton_routes_every_mode() -> None:
    from examples.bot_skeleton import handle_ui_popups_and_npcs, run_tick, target_mob, target_npc

    clock = ManualClock(mono_ns=1_000_000_000)
    fake_actuator = FakeActuator(focused=True)
    bot = WowSDK(actuator=fake_actuator, clock=clock)
    bot.arm()

    assert run_tick(bot, None, bot.now_s()) == "WAIT"

    patrol_state = build_demo_state(clock.mono_ns())
    bot.state_slot.put(replace(patrol_state, chat_edit_open=False))
    bot.arm()
    assert handle_ui_popups_and_npcs(bot, patrol_state, bot.now_s()) is False
    assert target_npc(bot, patrol_state, bot.now_s()) is False
    assert target_mob(bot, patrol_state, bot.now_s()) is False
    assert run_tick(bot, bot.state(), bot.now_s()) == "PATROL"
    assert fake_actuator.held == set()

    fight_state = build_demo_state(clock.mono_ns(), in_combat=True)
    bot.state_slot.put(replace(fight_state, chat_edit_open=False))
    assert run_tick(bot, bot.state(), bot.now_s()) == "FIGHT"

    loot_state = build_demo_state(clock.mono_ns(), target_exists=True, target_dead=True, target_lootable=True)
    bot.state_slot.put(loot_state)
    assert run_tick(bot, bot.state(), bot.now_s()) == "LOOT"

    skin_state = replace(loot_state, target=replace(loot_state.target, lootable=False, skinnable=True))
    bot.state_slot.put(replace(skin_state, chat_edit_open=False))
    assert run_tick(bot, bot.state(), bot.now_s()) == "LOOT"

    rest_state = build_demo_state(clock.mono_ns(), health_pct=0.50)
    bot.state_slot.put(replace(rest_state, chat_edit_open=False))
    assert run_tick(bot, bot.state(), bot.now_s()) == "REST"

    dead_state = replace(patrol_state, player=replace(patrol_state.player, dead=True))
    bot.state_slot.put(replace(dead_state, chat_edit_open=False))
    assert run_tick(bot, bot.state(), bot.now_s()) == "DEAD"
    assert bot.armed is False
