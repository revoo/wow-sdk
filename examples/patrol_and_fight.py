"""Study-aid example bot: class-agnostic Patrol -> Pull/Fight -> Loot -> Rest FSM.

Read this file top-to-bottom to learn how a real bot sits cleanly on top of `wow-sdk`.

================================================================================
1. ARCHITECTURE AT A GLANCE (20 Hz Tick-Driven Finite State Machine)
================================================================================

Instead of calling blocking actions that go blind inside `time.sleep()`, this bot
uses `wow-sdk`'s **Layer 1 Tick API** at 20 Hz (once every 50 ms):

    Each 50 ms tick:
        1. Read the latest immutable `GameState` snapshot (`game_state = bot.state()`).
        2. Run safety guards (freshness check + dead/ghost check).
        3. Track sequence-counter edges (`error_seq`, `kills_seq`, `strikes_seq`).
        4. Choose ONE mode by strict priority:
               DEAD / STALE  --> release all keys (and disarm if dead)
               FIGHT         --> in_combat OR valid living target selected
               LOOT          --> dead, lootable corpse selected & bag space > 0
               REST          --> low HP out of combat (with hysteresis)
               PATROL        --> scan plates for safe mobs or walk waypoints
        5. Push desired held keys (`bot.set_held_keys(...)`) + at most 1 tap.
        6. Pace to the next 50 ms tick (`bot.sleep_tick(20.0)`).

Notice how `WowSDK` takes care of all hardware & safety work behind the scenes:
  - Focus loss or Alt/Ctrl/Shift held -> soft-pauses and releases movement keys.
  - Lost perception for 30s, runaway >20 keys/s, or `Ctrl+0` -> hard-disarms.
  - Meanwhile, **YOUR** code owns targeting, facing, rotation, and looting policy.

================================================================================
2. IN-GAME SETUP CHECKLIST (WORKS ON ANY CLASS)
================================================================================

Action Bar Slots (watched automatically across Stances / Stealth / Forms `73..120`):
  - Slot 1: Main attack (IMPORTANT: avoid `0-0 yd` melee spells like plain Strike
            because WoW lies and reports `in_range = True` at ANY distance!
            Use a true `5 yd` melee skill or ranged spell so `range_state` works.)
  - Slot 2: Secondary / finisher / heavy-hit skill
  - Slot 3: Ranged pull skill (optional: Throw, Shoot, Moonfire, Heroic Throw...)
  - Slot 4: Emergency defensive / self-heal / Health Potion (used < 35% HP)
  - Slot 5: Out-of-combat Food / Drink / Bandage (used in REST mode)
  - Slots 6..8: Any interrupt (Kick/Pummel/Counterspell) or reactive proc ability
                (Overpower/Execute/Clearcasting) — scanned automatically via
                `ActionSlot.is_interrupt` and `ActionSlot.procced`!

WoW Keybinds & Interface Options:
  - Movement: `w` (forward), `a` (turn left), `d` (turn right)
  - `tab`: Target Nearest Enemy
  - `escape`: Clear Target
  - `f`: Bind "Interact With Target" (used to walk up and loot corpses)
  - Enable **Auto Loot** in WoW Interface Settings

================================================================================
3. HOW TO RUN
================================================================================

  Headless scripted dry-run (works right now on Linux/macOS/Windows without WoW):
      uv run python examples/patrol_and_fight.py --demo

  Live against WoW: Forever on Windows (after `install-addon` & `/sbsdk` check):
      uv run python examples/patrol_and_fight.py --navmesh-dir runs/navmesh
"""

import argparse
import math
from dataclasses import dataclass, replace
from pathlib import Path
from typing import Literal

from wow_sdk import (
    ActionSlot,
    CombatEvents,
    FakeActuator,
    GameState,
    ManualClock,
    MeshSteering,
    MotionState,
    Plate,
    PlayerState,
    Point,
    Rounder,
    Steering,
    TargetState,
    WowSDK,
    off_course,
    plate_bearing,
)

Mode = Literal["PATROL", "FIGHT", "LOOT", "REST"]
UNSAFE_CLASSIFICATIONS = frozenset({"elite", "rareelite", "worldboss"})


@dataclass(frozen=True, slots=True)
class BotConfig:
    """Knobs for the study-aid bot. Tweak these instead of editing the FSM below."""

    # Loop pacing & patrol geometry
    tick_hz: float = 20.0
    waypoints: tuple[Point, ...] = ()  # Empty => auto-build a square around start pos
    arrive_yd: float = 3.0
    patrol_square_yd: float = 20.0

    # Health & target safety thresholds
    rest_below_hp: float = 0.70  # Enter REST below 70% HP
    rest_until_hp: float = 0.92  # Leave REST only once >= 92% HP (hysteresis!)
    emergency_hp: float = 0.35  # Press defensive slot < 35% HP mid-fight
    max_level_above_player: int = 1

    # Keybinds
    interact_key: str = "f"
    tab_key: str = "tab"
    clear_target_key: str = "escape"

    # Action bar slot assignments (1..8)
    main_slot: int = 1
    secondary_slot: int = 2
    pull_slot: int = 3
    defensive_slot: int = 4
    food_slot: int = 5

    # Facing deadzone & debounce cooldowns
    face_deadzone_x: float = 0.18  # Normalized screen_x deadzone (-1 left .. +1 right)
    tap_cooldown_s: float = 0.25
    tab_cooldown_s: float = 0.70
    food_cooldown_s: float = 8.0
    loot_timeout_s: float = 5.0


# ==============================================================================
# PURE DECISION HELPERS (Stateless functions: easy to read & unit-test)
# ==============================================================================


def make_square_patrol(start: Point, side_yd: float) -> tuple[Point, ...]:
    """Build a 4-corner patrol box around `start`.

    Remember WoW Forever's world coordinate axes:
      - `pos[0]` = `world_x` = yards NORTH  (+ is north, - is south)
      - `pos[1]` = `world_y` = yards WEST   (+ is west,  - is east)
      - `facing = 0` looks straight NORTH; turning LEFT increases `facing` toward +pi/2 (WEST).
    """
    start_north, start_west = start
    return (
        (start_north + side_yd, start_west),
        (start_north + side_yd, start_west + side_yd),
        (start_north, start_west + side_yd),
        (start_north, start_west),
    )


def is_valid_target(game_state: GameState, max_level_above_player: int) -> bool:
    """Return True if our current target is safe and alive to fight.

    Notice how tri-state `bool | None` fields work in StateBridge:
      - `target.dead is not False` rejects BOTH dead mobs (`True`) and unreadable (`None`).
      - `target.attackable is True` requires positive confirmation we can hit it.
      - `target.tapped is True` avoids wasting time on another player's tag (while
        still letting `None` through if tap state wasn't reported yet).
      - `target.level is None` happens for `"??"` skull bosses (Lua `-1`), so treat as unsafe!
    """
    target = game_state.target
    if not target.exists or target.dead is not False or target.attackable is not True or target.tapped is True:
        return False

    if target.classification in UNSAFE_CLASSIFICATIONS:
        return False

    if target.level is None or target.level > game_state.player.level + max_level_above_player:
        return False

    return True


def pick_candidate_plate(game_state: GameState, max_level_above_player: int) -> Plate | None:
    """Choose the safest visible enemy nameplate closest to screen center.

    Because the SDK intentionally omits `Aim` / `plate_way`, YOUR bot decides which
    on-screen `Plate` looks juicy and turns toward it using `plate_bearing()`.
    """
    closest_plate: Plate | None = None
    closest_abs_screen_x = math.inf

    for plate in game_state.plates:
        if plate.screen_x is None or plate.dead or plate.player or not plate.attackable or plate.tapped:
            continue

        if plate.classification in UNSAFE_CLASSIFICATIONS:
            continue

        if plate.level is None or plate.level > game_state.player.level + max_level_above_player:
            continue

        if abs(plate.screen_x) < closest_abs_screen_x:
            closest_plate = plate
            closest_abs_screen_x = abs(plate.screen_x)

    return closest_plate


def choose_combat_slot(game_state: GameState, config: BotConfig) -> int | None:
    """Pick which bar slot `1..8` to press next using class-agnostic SDK signals.

    Priority order:
      1. Emergency heal / defensive cooldown (`config.defensive_slot`) if HP < 35%.
      2. Any slot marked `is_interrupt` while `target.casting is True`.
      3. Any slot glowing with a reactive `procced` overlay (`IsSpellOverlayed`).
      4. Secondary / finisher (`config.secondary_slot`) when ready and not out of range.
      5. Main attack (`config.main_slot`) when ready and not out of range.
    """
    player_health_pct = game_state.player.health_pct
    if player_health_pct is not None and player_health_pct < config.emergency_hp:
        defensive_slot = game_state.slot(config.defensive_slot)
        if defensive_slot.ready:
            return defensive_slot.slot

    if game_state.target.casting is True:
        for action_slot in game_state.action_slots:
            if action_slot.is_interrupt and action_slot.ready and action_slot.range_state != "out_of_range":
                return action_slot.slot

    for action_slot in game_state.action_slots:
        if action_slot.procced and action_slot.ready and action_slot.range_state != "out_of_range":
            return action_slot.slot

    for slot_index in (config.secondary_slot, config.main_slot):
        candidate_slot = game_state.slot(slot_index)
        if candidate_slot.ready and candidate_slot.range_state != "out_of_range":
            return candidate_slot.slot

    return None


# ==============================================================================
# FINITE STATE MACHINE (Stateful tick logic)
# ==============================================================================


class PatrolAndFightBot:
    """Minimal, heavily commented 4-mode FSM built purely on `WowSDK` primitives."""

    def __init__(self, config: BotConfig | None = None) -> None:
        self.config = config or BotConfig()
        self.mode: Mode = "PATROL"

        # Patrol / steering bookkeeping (owned by the user bot)
        self.waypoints: tuple[Point, ...] = self.config.waypoints
        self.waypoint_index = 0
        self.walker: MeshSteering | Steering | None = None
        self.mesh_built_for: int | None = None
        self.rounder = Rounder()
        self.sidestep: Steering | None = None

        # Debounce timers so we don't mash keys faster than WoW's frame rate
        self.last_tap_s = -100.0
        self.last_tab_s = -100.0
        self.last_food_s = -100.0
        self.loot_started_s = 0.0
        self.spin_until_s = -100.0

        # Mod-16 / mod-64 sequence counters for one-shot edge detection!
        # Wait to learn the starting sequence on frame 0 so we don't false-fire.
        self.last_error_seq: int | None = None
        self.last_kills_seq: int | None = None
        self.last_strikes_seq: int | None = None
        self.warned_low_durability = False
        self.warned_bags_full = False

    def _tap_debounced(self, bot: WowSDK, key: str, current_time_s: float, min_interval_s: float) -> bool:
        if current_time_s - self.last_tap_s < min_interval_s:
            return False

        if bot.tap(key):
            self.last_tap_s = current_time_s
            return True

        return False

    def _update_sequences(self, game_state: GameState, current_time_s: float) -> None:
        """Detect NEW events from wrapping sequence counters (`!= last_seq`)."""
        if self.last_error_seq is None:
            self.last_error_seq = game_state.player.error_seq
        elif game_state.player.error_seq != self.last_error_seq:
            self.last_error_seq = game_state.player.error_seq
            if game_state.player.error == "facing":
                # A melee mob is behind our camera (likely no nameplate visible); spin ~0.45s!
                print(f"[{self.mode}] New 'facing' error (#{game_state.player.error_seq}) -> spinning")
                self.spin_until_s = current_time_s + 0.45

        if self.last_kills_seq is None:
            self.last_kills_seq = game_state.events.kills_seq
        elif game_state.events.kills_seq != self.last_kills_seq:
            self.last_kills_seq = game_state.events.kills_seq
            print(f"[{self.mode}] Mob killed! (kills_seq={game_state.events.kills_seq})")

        if self.last_strikes_seq is None:
            self.last_strikes_seq = game_state.events.strikes_seq
        elif game_state.events.strikes_seq != self.last_strikes_seq:
            self.last_strikes_seq = game_state.events.strikes_seq
            if game_state.events.strike_crit:
                print(f"[{self.mode}] Crit strike! (outcome={game_state.events.strike_outcome})")

    def _choose_mode(self, game_state: GameState) -> Mode:
        """Strict priority arbitration: FIGHT > LOOT > REST > PATROL."""
        if game_state.player.in_combat or is_valid_target(game_state, self.config.max_level_above_player):
            return "FIGHT"

        target = game_state.target
        if target.exists and target.dead is True and target.lootable is True and game_state.player.bag_free > 0:
            return "LOOT"

        player_health_pct = game_state.player.health_pct
        needs_rest = player_health_pct is not None and (
            player_health_pct < self.config.rest_below_hp
            or (self.mode == "REST" and player_health_pct < self.config.rest_until_hp)
        )
        if needs_rest:
            return "REST"

        return "PATROL"

    def _face_screen_x(self, bot: WowSDK, screen_x: float | None) -> set[str]:
        """Convert normalized target/plate `screen_x` (-1..+1) into left/right turn keys."""
        if screen_x is None:
            return set()

        if screen_x < -self.config.face_deadzone_x:
            return {bot.move_keys.turn_left}

        if screen_x > self.config.face_deadzone_x:
            return {bot.move_keys.turn_right}

        return set()

    def _compute_combat_movement_keys(
        self, bot: WowSDK, game_state: GameState, current_time_s: float
    ) -> set[str]:
        """Steer toward target `screen_x` and close melee gap when safe to move."""
        target_screen_x = game_state.target.screen_x
        if target_screen_x is not None and current_time_s < self.spin_until_s:
            # Target's nameplate is visible on screen again; stop blind spinning and steer directly.
            self.spin_until_s = current_time_s

        if current_time_s < self.spin_until_s and target_screen_x is None:
            desired_held_keys = {bot.move_keys.turn_left}
        else:
            desired_held_keys = self._face_screen_x(bot, target_screen_x)

        main_attack_slot = game_state.slot(self.config.main_slot)
        ranged_pull_slot = game_state.slot(self.config.pull_slot)
        waiting_on_ranged_pull = (
            not game_state.player.in_combat
            and main_attack_slot.range_state == "out_of_range"
            and ranged_pull_slot.ready
            and ranged_pull_slot.range_state == "in_range"
        )
        roughly_facing = (target_screen_x is None or abs(target_screen_x) <= 0.5) and (
            current_time_s >= self.spin_until_s
        )

        if (
            main_attack_slot.range_state == "out_of_range"
            and not waiting_on_ranged_pull
            and roughly_facing
            and not game_state.player.casting
        ):
            desired_held_keys.add(bot.move_keys.forward)

        return desired_held_keys

    def _try_cast_combat_ability(self, bot: WowSDK, game_state: GameState, current_time_s: float) -> None:
        """Select and tap at most one combat ability when not already casting."""
        if game_state.player.casting:
            return

        chosen_slot_index = choose_combat_slot(game_state, self.config)
        main_attack_slot = game_state.slot(self.config.main_slot)
        ranged_pull_slot = game_state.slot(self.config.pull_slot)

        # Fall back to our ranged pull slot whenever melee is out of range and ranged is ready.
        if (
            (chosen_slot_index is None or chosen_slot_index == self.config.main_slot)
            and main_attack_slot.range_state == "out_of_range"
            and ranged_pull_slot.ready
            and ranged_pull_slot.range_state == "in_range"
        ):
            chosen_slot_index = ranged_pull_slot.slot

        if chosen_slot_index is not None:
            self._tap_debounced(bot, str(chosen_slot_index), current_time_s, self.config.tap_cooldown_s)

    def _tick_fight(self, bot: WowSDK, game_state: GameState, current_time_s: float) -> None:
        # Reset any patrol route so PATROL recomputes cleanly from where combat ends.
        self.walker = None
        self.sidestep = None
        self.mesh_built_for = None

        # Case A: In combat without a valid living target (mob hit us first or corpse still selected)
        if not is_valid_target(game_state, self.config.max_level_above_player):
            desired_held_keys = {bot.move_keys.turn_left} if current_time_s < self.spin_until_s else set()
            bot.set_held_keys(desired_held_keys)

            if current_time_s - self.last_tab_s >= self.config.tab_cooldown_s and bot.tap(self.config.tab_key):
                self.last_tab_s = current_time_s
            return

        # Case B: Valid target -> steer facing + close gap, then press best ready ability
        desired_held_keys = self._compute_combat_movement_keys(bot, game_state, current_time_s)
        bot.set_held_keys(desired_held_keys)

        self._try_cast_combat_ability(bot, game_state, current_time_s)

    def _tick_loot(self, bot: WowSDK, game_state: GameState, current_time_s: float) -> None:
        self.walker = None

        if current_time_s - self.loot_started_s > self.config.loot_timeout_s:
            print("[LOOT] Timed out waiting to loot; clearing target.")
            bot.set_held_keys(set())
            self._tap_debounced(bot, self.config.clear_target_key, current_time_s, self.config.tap_cooldown_s)
            return

        # Walk closer if CanLootUnit reports we're out of loot range; otherwise stand still.
        if game_state.target.in_loot_range is False:
            desired_held_keys = self._face_screen_x(bot, game_state.target.screen_x)
            if game_state.target.screen_x is None or abs(game_state.target.screen_x) <= 0.5:
                desired_held_keys.add(bot.move_keys.forward)
            bot.set_held_keys(desired_held_keys)
        else:
            bot.set_held_keys(set())

        if not game_state.player.loot_open:
            self._tap_debounced(bot, self.config.interact_key, current_time_s, 0.60)

    def _tick_rest(self, bot: WowSDK, game_state: GameState, current_time_s: float) -> None:
        self.walker = None
        bot.set_held_keys(set())

        food_action_slot = game_state.slot(self.config.food_slot)
        if food_action_slot.ready and current_time_s - self.last_food_s >= self.config.food_cooldown_s:
            if bot.tap(str(self.config.food_slot)):
                self.last_food_s = current_time_s
                player_health_pct = game_state.player.health_pct
                health_label = f"{player_health_pct:.0%}" if player_health_pct is not None else "unknown"
                print(f"[REST] Eating/drinking from slot {self.config.food_slot} (HP={health_label}).")

    def _check_housekeeping_warnings(self, game_state: GameState) -> None:
        durability_pct = game_state.player.durability_pct
        if durability_pct is not None and durability_pct < 0.25 and not self.warned_low_durability:
            self.warned_low_durability = True
            print(f"[PATROL] Warning: gear durability low ({durability_pct:.0%}).")

        if game_state.player.bag_free == 0 and not self.warned_bags_full:
            self.warned_bags_full = True
            print("[PATROL] Warning: bags are full; skipping opportunistic pulls.")

    def _try_opportunistic_pull(self, bot: WowSDK, game_state: GameState, current_time_s: float) -> bool:
        durability_pct = game_state.player.durability_pct
        durability_ok = durability_pct is None or durability_pct >= 0.25
        if game_state.player.bag_free <= 0 or not durability_ok:
            return False

        candidate_plate = pick_candidate_plate(game_state, self.config.max_level_above_player)
        if candidate_plate is None or candidate_plate.screen_x is None:
            return False

        # Pause waypoint following while turning toward & tab-targeting an enemy nameplate.
        self.walker = None
        desired_held_keys = self._face_screen_x(bot, candidate_plate.screen_x)
        if abs(candidate_plate.screen_x) <= 0.5:
            desired_held_keys.add(bot.move_keys.forward)
        bot.set_held_keys(desired_held_keys)

        if current_time_s - self.last_tab_s >= self.config.tab_cooldown_s and bot.tap(self.config.tab_key):
            self.last_tab_s = current_time_s
            if game_state.player.facing is not None:
                # Demonstrate how `plate_bearing()` converts screen_x into a world bearing in radians:
                bearing_rad = plate_bearing(game_state.player.facing, candidate_plate.screen_x)
                mob_label = candidate_plate.name or "mob"
                print(f"[PATROL] Targeting {mob_label} near bearing {math.degrees(bearing_rad):.0f} deg.")

        return True

    def _ensure_patrol_walker(self, bot: WowSDK, game_state: GameState) -> None:
        """Build or upgrade patrol steering (straight Steering -> MeshSteering once navmesh loads)."""
        assert game_state.player.pos is not None

        if not self.waypoints:
            self.waypoints = make_square_patrol(game_state.player.pos, self.config.patrol_square_yd)
            print(f"[PATROL] Auto-generated {self.config.patrol_square_yd:.0f} yd square patrol: {self.waypoints}")

        target_waypoint = self.waypoints[self.waypoint_index]
        loaded_mesh = bot.navmesh(game_state.player.map_id) if game_state.player.map_id is not None else None
        mesh_became_ready = (
            game_state.player.map_id is not None
            and loaded_mesh is not None
            and self.mesh_built_for != game_state.player.map_id
        )

        if self.walker is None or mesh_became_ready:
            self.walker = bot.walker_to(target_waypoint, arrive_yd=self.config.arrive_yd, use_mesh=True)
            self.mesh_built_for = game_state.player.map_id if loaded_mesh is not None else None

            distance_yd = math.dist(game_state.player.pos, target_waypoint)
            mesh_note = " (over navmesh)" if isinstance(self.walker, MeshSteering) else ""
            waypoint_num = self.waypoint_index + 1
            print(f"[PATROL] Walking to wp {waypoint_num}/{len(self.waypoints)} ({distance_yd:.0f} yd){mesh_note}")

    def _select_active_patrol_walker(
        self, bot: WowSDK, game_state: GameState, current_time_s: float
    ) -> MeshSteering | Steering | None:
        """Advance waypoints on arrival and trigger Rounder sidesteps when stuck."""
        assert game_state.player.pos is not None

        self._ensure_patrol_walker(bot, game_state)
        assert self.walker is not None

        if self.walker.arrived(game_state):
            self.waypoint_index = (self.waypoint_index + 1) % len(self.waypoints)
            self.rounder.arrived()
            self.walker = None
            self.sidestep = None
            self._ensure_patrol_walker(bot, game_state)
            assert self.walker is not None

        active_walker: MeshSteering | Steering = self.sidestep if self.sidestep is not None else self.walker

        if self.sidestep is not None and self.sidestep.arrived(game_state):
            self.sidestep = None
            self.rounder.stepped()
            self.walker = None
            self._ensure_patrol_walker(bot, game_state)
            assert self.walker is not None
            return self.walker

        if active_walker.stuck(game_state):
            goal_waypoint = self.waypoints[self.waypoint_index]
            if self.rounder.stuck(game_state.player.pos, goal_waypoint, current_time_s, "patrol"):
                assert self.rounder.step_to is not None
                self.sidestep = Steering(
                    self.rounder.step_to[0],
                    self.rounder.step_to[1],
                    self.config.arrive_yd,
                    move_keys=bot.move_keys,
                )
                return self.sidestep

            print("[PATROL] Rounder sidesteps exhausted -> skipping to next waypoint.")
            self.rounder.arrived()
            self.waypoint_index = (self.waypoint_index + 1) % len(self.waypoints)
            self.walker = None
            self.sidestep = None
            return None

        return active_walker

    def _tick_patrol(self, bot: WowSDK, game_state: GameState, current_time_s: float) -> None:
        self._check_housekeeping_warnings(game_state)

        # Clear empty dead targets left over from earlier kills.
        if game_state.target.exists and game_state.target.dead is True:
            bot.set_held_keys(set())
            self._tap_debounced(bot, self.config.clear_target_key, current_time_s, self.config.tap_cooldown_s)
            return

        # Scan on-screen enemy nameplates before falling back to waypoint patrol.
        if self._try_opportunistic_pull(bot, game_state, current_time_s):
            return

        if game_state.player.pos is None or game_state.player.facing is None:
            bot.release_all()
            return

        active_walker = self._select_active_patrol_walker(bot, game_state, current_time_s)
        if active_walker is not None:
            bot.set_held_keys(active_walker.keys(game_state, current_time_s))

    def tick(self, bot: WowSDK, game_state: GameState | None, current_time_s: float) -> str:
        """Execute ONE 50 ms decision tick and return the resulting state label."""
        # Guard 1: Never press keys blindly on missing or stale (>1.5s old) frames.
        if game_state is None or not game_state.is_fresh(bot.clock.mono_ns()):
            bot.release_all()
            return "WAIT"

        # Guard 2: Stop cleanly if our character died.
        if game_state.player.dead or game_state.player.ghost:
            bot.release_all()
            if bot.armed:
                print("[DEAD] Character died — releasing keys and disarming bot.")
                bot.disarm("player died")
            return "DEAD"

        # Optional v0.2 CV hook example:
        #   frame_bgr = bot.latest_frame()  # -> zero-cv2 inside SDK; run your own OpenCV here!

        self._update_sequences(game_state, current_time_s)

        next_mode = self._choose_mode(game_state)
        if next_mode != self.mode:
            print(f"[FSM] {self.mode} -> {next_mode}")
            if next_mode == "LOOT":
                self.loot_started_s = current_time_s
            self.mode = next_mode

        if self.mode == "FIGHT":
            self._tick_fight(bot, game_state, current_time_s)
        elif self.mode == "LOOT":
            self._tick_loot(bot, game_state, current_time_s)
        elif self.mode == "REST":
            self._tick_rest(bot, game_state, current_time_s)
        else:
            self._tick_patrol(bot, game_state, current_time_s)

        return self.mode


# ==============================================================================
# HEADLESS DEMO & LIVE ENTRYPOINT
# ==============================================================================


def build_demo_state(
    mono_ns: int,
    *,
    world_north: float = 0.0,
    world_west: float = 0.0,
    facing: float = 0.0,
    health_pct: float = 1.0,
    in_combat: bool = False,
    target_exists: bool = False,
    target_dead: bool = False,
    target_lootable: bool = False,
    target_casting: bool = False,
    target_screen_x: float | None = None,
    slot1_range: Literal["none", "in_range", "out_of_range", "unknown"] = "none",
    slot3_pull_ready: bool = False,
    slot6_proc: bool = False,
    slot7_interrupt_ready: bool = False,
    plates: tuple[Plate, ...] = (),
) -> GameState:
    """Build a complete synthetic `GameState` snapshot for `--demo` and unit tests."""
    return GameState(
        t_mono_ns=mono_ns,
        frame_id=1,
        counter=1,
        player=PlayerState(
            health_pct=health_pct,
            health_max=500,
            power_pct=1.0,
            power_max=100,
            power_type=3,
            combo_points=0,
            level=15,
            xp=0,
            xp_max=1000,
            money=0,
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
            map_id=1433,
            map_x=0.5,
            map_y=0.5,
            world_x=world_north,
            world_y=world_west,
            facing=facing,
            error=None,
            error_seq=0,
        ),
        target=TargetState(
            exists=target_exists,
            name="Riverpaw Gnoll" if target_exists else None,
            guid="abc123" if target_exists else None,
            npc_id=117 if target_exists else None,
            level=15 if target_exists else None,
            health_pct=0.0 if target_dead else (0.6 if target_exists else None),
            dead=target_dead if target_exists else None,
            attackable=target_exists or None,
            tapped=False if target_exists else None,
            has_mana=False if target_exists else None,
            casting=target_casting if target_exists else None,
            attacking_me=in_combat if target_exists else None,
            classification="normal" if target_exists else None,
            lootable=target_lootable if target_exists else None,
            in_loot_range=True if target_lootable else None,
            skinnable=False if target_dead else None,
            screen_x=target_screen_x,
        ),
        motion=MotionState(False, False, False, False, 0, 0.0),
        events=CombatEvents(0, 0, False, None, 0, 0, 0, None, False, 0, 0),
        action_slots=(
            ActionSlot(1, True, "ready", True, False, slot1_range, False, False, False),
            ActionSlot(2, True, "cooling", False, False, slot1_range, False, False, False),
            ActionSlot(
                3,
                True,
                "ready" if slot3_pull_ready else "cooling",
                slot3_pull_ready,
                False,
                "in_range" if slot3_pull_ready else "none",
                False,
                False,
                False,
            ),
            ActionSlot(4, True, "ready", True, False, "none", False, False, False),
            ActionSlot(5, True, "ready", True, False, "none", False, False, False),
            ActionSlot(6, True, "ready", True, False, "in_range", slot6_proc, False, False),
            ActionSlot(
                7,
                True,
                "ready" if slot7_interrupt_ready else "cooling",
                slot7_interrupt_ready,
                False,
                "in_range",
                False,
                False,
                True,
            ),
            ActionSlot(8, False, None, None, None, "none", False, False, False),
        ),
        plates=plates,
        plates_total=len(plates),
        plate_name=None,
    )


def run_demo() -> int:
    """Offline narrated simulation showing every FSM mode with FakeActuator + ManualClock."""
    print("=== Running headless PatrolAndFightBot demo (FakeActuator + ManualClock) ===")

    clock = ManualClock(mono_ns=1_000_000_000)
    fake_actuator = FakeActuator(focused=True)
    bot = WowSDK(actuator=fake_actuator, clock=clock)
    bot.arm()

    brain = PatrolAndFightBot(BotConfig(waypoints=((20.0, 0.0), (20.0, 20.0)), patrol_square_yd=20.0))

    heading_err_rad = off_course((0.0, 0.0), 0.0, (20.0, 0.0))
    print(f"Initial off_course heading error to wp 1: {math.degrees(heading_err_rad):.1f} deg")

    gnoll_plate = Plate(
        size=(120, 30),
        level=15,
        reaction="hostile",
        attackable=True,
        dead=False,
        in_combat=False,
        player=False,
        guid="abc123",
        screen_x=0.05,
        screen_y=0.45,
        name="Riverpaw Gnoll",
        tapped=False,
        classification="normal",
        targets_me=False,
    )

    phases = [
        ("1. Patrol toward waypoint", build_demo_state(clock.mono_ns(), world_north=0.0, world_west=0.0, facing=0.0)),
        ("2. Spot nameplate & pull with Tab", build_demo_state(clock.mono_ns(), plates=(gnoll_plate,))),
        (
            "3. Mob targeted out of melee -> ranged pull (slot 3)",
            build_demo_state(
                clock.mono_ns(),
                target_exists=True,
                target_screen_x=0.05,
                slot1_range="out_of_range",
                slot3_pull_ready=True,
            ),
        ),
        (
            "4. Combat + mob casting -> auto interrupt (slot 7)",
            build_demo_state(
                clock.mono_ns(),
                in_combat=True,
                target_exists=True,
                target_casting=True,
                target_screen_x=0.0,
                slot1_range="in_range",
                slot7_interrupt_ready=True,
            ),
        ),
        (
            "5. Combat + proc glow -> auto proc (slot 6)",
            build_demo_state(
                clock.mono_ns(),
                in_combat=True,
                target_exists=True,
                target_screen_x=0.0,
                slot1_range="in_range",
                slot6_proc=True,
            ),
        ),
        (
            "6. Target dead & lootable -> interact (f)",
            build_demo_state(
                clock.mono_ns(),
                health_pct=0.62,
                target_exists=True,
                target_dead=True,
                target_lootable=True,
            ),
        ),
        ("7. Low HP out of combat -> Rest (slot 5 food)", build_demo_state(clock.mono_ns(), health_pct=0.62)),
    ]

    for phase_label, simulated_state in phases:
        fake_actuator.tapped.clear()
        bot.state_slot.put(replace(simulated_state, t_mono_ns=clock.mono_ns()))
        resulting_mode = brain.tick(bot, bot.state(), bot.now_s())
        print(
            f"  {phase_label:<50} => mode={resulting_mode:<6} "
            f"held={sorted(fake_actuator.held)} tapped={fake_actuator.tapped}"
        )
        clock.advance(1_000_000_000)

    bot.disarm("demo complete")
    print("=== Demo complete ===")
    return 0


def main(argv: list[str] | None = None) -> int:
    argument_parser = argparse.ArgumentParser(description="Study-aid Patrol & Fight bot on wow-sdk")
    argument_parser.add_argument("--demo", action="store_true", help="Run offline headless dry-run (no WoW needed)")
    argument_parser.add_argument("--navmesh-dir", type=Path, default=Path("runs/navmesh"))
    argument_parser.add_argument("--window-title", default=None)
    argument_parser.add_argument("--kill-hotkey", default="ctrl+0")
    args = argument_parser.parse_args(argv)

    if args.demo:
        return run_demo()

    config = BotConfig()
    brain = PatrolAndFightBot(config)

    with WowSDK(navmesh_dir=args.navmesh_dir, kill_hotkey=args.kill_hotkey, window_title=args.window_title) as bot:
        print("Waiting for StateBridgeSDK pixel strip (make sure /sbsdk prints 0 errors)...")
        if not bot.wait_until(lambda game_state: game_state.player.pos is not None, timeout_s=20.0):
            print("Timed out waiting for valid player position from StateBridgeSDK.")
            return 1

        initial_state = bot.state()
        assert initial_state is not None and initial_state.player.pos is not None
        if initial_state.player.map_id is not None:
            bot.navmesh(initial_state.player.map_id)  # Kick off async navmesh load before arming

        print(
            f"Connected! map_id={initial_state.player.map_id}, "
            f"start_pos={initial_state.player.pos}, HP={initial_state.player.health_pct}"
        )
        print(f"Focus WoW and press Enter to arm ({args.kill_hotkey} disarms anytime)...")
        input()

        bot.arm()
        try:
            while bot.running:
                brain.tick(bot, bot.state(), bot.now_s())
                bot.sleep_tick(config.tick_hz)
        except KeyboardInterrupt:
            bot.disarm("keyboard interrupt")

        print(f"Stopped clean (reason: {bot.interlocks.reason}).")
        return 0


if __name__ == "__main__":
    raise SystemExit(main())
