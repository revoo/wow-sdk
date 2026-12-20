"""Starter bot skeleton for `wow-sdk` — copy this file and fill in the `# ... HERE` sections.

================================================================================
HOW TO USE THIS SKELETON
================================================================================

  1. Copy this file to start your own bot:
         cp examples/bot_skeleton.py my_bot.py

  2. Fill in the placeholder blocks marked with `# ADD ... HERE` and
     `# CHECK ... HERE` inside the eight hook functions below. Each hook lists
     all relevant `GameState` fields and `WowSDK` methods right beside it.

  3. Run it against WoW: Forever (after `install-addon` & `/sbsdk` check):
         uv run python examples/bot_skeleton.py --navmesh-dir runs/navmesh

Look at `examples/patrol_and_fight.py` if you want to see a smaller working bot
implemented using these same hooks.
"""

import argparse
from pathlib import Path

from wow_sdk import GameState, WowSDK

# ==============================================================================
# CONFIGURATION CONSTANTS
# ==============================================================================

TICK_HZ = 20.0
DEFAULT_NAVMESH_DIR = Path("runs/navmesh")
DEFAULT_KILL_HOTKEY = "ctrl+0"
REST_BELOW_HEALTH_PCT = 0.70
LOW_DURABILITY_PCT = 0.25

# ADD YOUR WAYPOINTS, NPC LOCATIONS, KEYBINDS, AND ACTION SLOTS HERE
# Example:
#   PATROL_WAYPOINTS = [(-10500.0, 1020.0), (-10440.0, 1085.0)]
#   VENDOR_REPAIR_POS = (-10612.0, 1140.0)
#   MAIN_ATTACK_SLOT = 1
#   FOOD_SLOT = 5
#   INTERACT_KEY = "f"           # Bind "Interact With Target" in WoW
#   TARGET_ENEMY_KEY = "tab"     # Bind "Target Nearest Enemy" in WoW
#   TARGET_NPC_MACRO_KEY = "9"   # e.g. macro: /target Quartermaster Lewis
#   REPAIR_MACRO_KEY = "0"       # e.g. macro: /run RepairAllItems()
#   CONFIRM_POPUP_KEY = "="      # e.g. macro: /click StaticPopup1Button1


# ==============================================================================
# FILL-IN-THE-BLANK BOT HOOKS
# ==============================================================================


def handle_death(bot: WowSDK, game_state: GameState, current_time_s: float) -> None:
    """Called every 50 ms tick while `game_state.player.dead` or `.ghost` is True."""
    # Safe default: stop moving and disarm until you implement a corpse-run loop.
    bot.release_all()

    if bot.armed:
        bot.disarm("player died")

    # ADD DEATH / CORPSE RUN / SPIRIT HEALER CODE HERE
    # Exhaustive fields & primitives for death recovery:
    #   Death / Ghost state (`game_state.player`):
    #     - `dead`                     : bool (True at corpse before clicking Release Spirit)
    #     - `ghost`                    : bool (True while running back from graveyard as a wisp)
    #     - `popup_shown`              : bool | None (True when Release / Rez popup is visible)
    #     - `gossip_open`              : bool (True if talking to a Spirit Healer)
    #   Location (`game_state.player`):
    #     - `pos`                      : (world_x, world_y) tuple | None
    #     - `world_x`, `world_y`       : float | None (yards north, yards west)
    #     - `facing`                   : float | None (0..2pi radians CCW from north)
    #     - `map_id`, `map_x`, `map_y` : int | None and 0.0..1.0 zone map coordinates
    #   Primitives (`bot`):
    #     - `bot.release_all()`        : drop all keys immediately
    #     - `bot.disarm(reason)`       : stop bot permanently on death
    #     - `bot.walker_to(...)`       : tick-first steering toward your corpse or graveyard
    #     - `bot.walk_to(...)`         : blocking helper walk toward recorded death coordinates
    #     - `bot.tap(...)`             : tap a macro key for `/click StaticPopup1Button1` or Spirit Healer


def handle_ui_popups_and_npcs(bot: WowSDK, game_state: GameState, current_time_s: float) -> bool:
    """Called out of combat to handle open dialogs (Merchant / Gossip / Popup). Return True if busy."""
    # ADD VENDOR / REPAIR / GOSSIP / POPUP CODE HERE
    # Tip: When interacting with an open UI window, call `bot.set_held_keys(set())` and return True!
    #
    # Exhaustive fields & primitives for UI / Vendors / Dialogs:
    #   Open Window Flags (`game_state.player`):
    #     - `merchant_open`            : bool (True while Vendor / Repair window is open)
    #     - `gossip_open`              : bool (True while NPC gossip / Spirit Healer dialog is open)
    #     - `loot_open`                : bool (True while Loot window is open)
    #     - `popup_shown`              : bool | None (`StaticPopup1:IsShown()`)
    #   Gear & Economy (`game_state.player`):
    #     - `durability_pct`           : float | None (0.0..1.0 lowest equipped item durability)
    #     - `bag_free`                 : int (total free slots across bags 0..4)
    #     - `money`                    : int (copper owned)
    #   Current NPC Target (`game_state.target`):
    #     - `exists`, `name`           : confirm the expected NPC is targeted before selling/repairing
    #     - `npc_id`, `guid`           : exact creature ID and 6-char hex GUID hash
    #   Actions (`bot`):
    #     - `bot.set_held_keys(set())` : stand still while interacting
    #     - `bot.tap("escape")`        : close open dialog or clear NPC target when finished
    #     - `bot.tap(...)`             : press your repair / auto-sell / gossip macro keybind
    return False


def target_npc(bot: WowSDK, game_state: GameState, current_time_s: float) -> bool:
    """Out-of-combat scanner for friendly NPCs (vendors, quest givers, trainers). Return True if busy."""
    # TARGET & INTERACT WITH FRIENDLY NPCs HERE (Vendors, Quest Givers, Flight Masters, Trainers)
    # Exhaustive fields & primitives for finding and approaching friendly NPCs:
    #   Triggers for Visiting an NPC (`game_state.player`):
    #     - `bag_free`                 : int (e.g. visit vendor when `bag_free <= 2`)
    #     - `durability_pct`           : float | None (e.g. visit repair NPC when `< LOW_DURABILITY_PCT`)
    #     - `resting`                  : bool (True inside an Inn or capital city)
    #     - `money`                    : int (copper earned / spent)
    #   Friendly Nameplate Scan (`for plate in game_state.plates:`):
    #     - `plate.reaction`           : "friendly" | "neutral" | "hostile" | None
    #     - `plate.player`             : bool (skip other human players!)
    #     - `plate.dead`               : bool (skip dead NPCs)
    #     - `plate.attackable`         : bool (should be False for friendly NPCs)
    #     - `plate.name`               : str | None (cached from rotating `game_state.plate_name`)
    #     - `plate.guid`               : str | None (6-char hex GUID hash)
    #     - `plate.level`              : int | None
    #     - `plate.screen_x`           : float | None (-1.0 left .. 0.0 center .. +1.0 right)
    #     - `plate.screen_y`           : float | None (0.0 top .. 1.0 bottom)
    #     - `plate.box`, `plate.size`  : pixel bounding box `(x, y, w, h)` and size `(w, h)`
    #   Verify Targeted NPC (`game_state.target`):
    #     - `exists`, `name`, `npc_id`, `guid`
    #   Walking, Facing & Targeting Primitives:
    #     - `bot.walker_to(npc_pos)` / `bot.walk_to(npc_pos)`
    #     - `plate_bearing(game_state.player.facing, plate.screen_x)`
    #     - `bot.tap(...)`             : `/target <NPC Name>` macro key OR Target Nearest Friend bind
    #     - `bot.tap("f")`             : Interact With Target to walk up & open Merchant / Gossip
    return False


def target_mob(bot: WowSDK, game_state: GameState, current_time_s: float) -> bool:
    """Out-of-combat scanner for enemy mobs. Return True if steering toward or pulling a mob."""
    # CHECK FOR MOBS & TARGET / PULL ENEMIES HERE
    # Exhaustive fields & primitives for target selection & pulls:
    #   Nameplate Collection (`game_state`):
    #     - `plates`                   : tuple[Plate, ...] (up to 10 visible nameplates, <= ~41 yd)
    #     - `plates_total`             : int (total plates on screen even if > 10)
    #     - `plate_name`               : tuple[str, str] | None (`(guid, name)` currently rotating)
    #   Per-Plate Inspection (`for plate in game_state.plates:`):
    #     - `plate.attackable`         : bool (must be True)
    #     - `plate.reaction`           : "hostile" | "neutral" | "friendly" | None
    #     - `plate.dead`               : bool (skip corpses)
    #     - `plate.in_combat`          : bool (check if already fighting something)
    #     - `plate.player`             : bool (skip PvP / player units unless intended)
    #     - `plate.tapped`             : bool (True if another player already owns kill/loot)
    #     - `plate.targets_me`         : bool | None (threat / targettarget status)
    #     - `plate.name`               : str | None (hydrated automatically by `StateBridgeWorker`)
    #     - `plate.level`              : int | None (`None` means `"??"` skull boss — treat as unsafe!)
    #     - `plate.classification`     : "normal" | "elite" | "rare" | "rareelite" | "worldboss" | "trivial" | "minus"
    #     - `plate.guid`               : str | None (6-char hex hash; matches `target.guid`)
    #     - `plate.screen_x`           : float | None (-1.0 left .. 0.0 center .. +1.0 right)
    #     - `plate.screen_y`           : float | None (0.0 top .. 1.0 bottom)
    #     - `plate.box`, `plate.size`  : screen pixel rectangle `(x, y, w, h)` and size `(w, h)`
    #   Verify Selected Target (`game_state.target`):
    #     - `exists`, `name`, `npc_id`, `guid`, `level`, `classification`, `attackable`, `tapped`,
    #       `dead`, `has_mana` (caster mob!), `attacking_me`, `health_pct`, `screen_x`, `screen_y`
    #   Facing, Targeting & Pulling Primitives:
    #     - `plate_bearing(game_state.player.facing, plate.screen_x)`
    #     - `off_course(here, facing, to)`
    #     - `bot.set_held_keys(...)`   : turn `"a"` / `"d"` toward `plate.screen_x` and hold `"w"`
    #     - `bot.tap("tab")`           : Target Nearest Enemy
    #     - `bot.tap("escape")`        : Clear Target immediately if Tab picked an unsafe mob
    #     - `bot.tap("3")`             : ranged pull ability slot (`slot.ready` and `range_state`)
    return False


def handle_combat(bot: WowSDK, game_state: GameState, current_time_s: float) -> None:
    """Called every 50 ms tick when in combat OR targeting a living attackable mob."""
    # Safe default until you write your rotation: stop walking.
    bot.set_held_keys(set())

    # ADD COMBAT CODE HERE
    # Exhaustive fields & primitives for combat & facing:
    #   Player Vitals & Class State (`game_state.player`):
    #     - `health_pct`, `health_max` : 0.0..1.0 bar fill & integer max HP
    #     - `power_pct`, `power_max`   : 0.0..1.0 bar fill & integer max Mana/Rage/Focus/Energy
    #     - `power_type`               : int (0=Mana, 1=Rage, 2=Focus, 3=Energy)
    #     - `combo_points`             : int (0..5)
    #     - `in_combat`, `casting`     : bool
    #     - `shapeshift_form`          : int (stance / form index from `GetShapeshiftForm()`)
    #     - `bonus_bar_offset`         : int (active stealth/stance bonus bar `73..120`)
    #     - `error`, `error_seq`       : "facing" | "range" | "sight" | "too_close" | "other" | None
    #                                    + wrapping counter mod 16 (`error_seq != last_error_seq`)
    #   Target Combat State (`game_state.target`):
    #     - `exists`, `health_pct`     : bool and 0.0..1.0 bar fill
    #     - `dead`, `attackable`, `tapped`, `has_mana`, `casting`, `attacking_me` : tri-state bool | None
    #     - `level`, `classification`, `name`, `npc_id`, `guid`
    #     - `screen_x`, `screen_y`     : normalized nameplate position (for facing turns!)
    #   Watched Action Bar Slots 1..8 (`game_state.action_slots` & `game_state.slot(1..8)`):
    #     - `slot.slot`                : 1..8
    #     - `slot.has_action`          : bool
    #     - `slot.ready`               : bool (`cd_state == "ready" and usable is True`)
    #     - `slot.cd_state`            : "ready" | "gcd" | "cooling" | None
    #     - `slot.usable`, `slot.lacking_resource` : bool | None
    #     - `slot.range_state`         : "in_range" | "out_of_range" | "none" | "unknown"
    #                                    (avoid `0-0 yd` melee spells — use a true 5 yd skill!)
    #     - `slot.procced`             : bool (`IsSpellOverlayed` proc glow)
    #     - `slot.is_current`          : bool (queued or Auto-Shot / Wand / Auto Attack active)
    #     - `slot.is_interrupt`        : bool (kick / pummel / counterspell)
    #   Live Combat Events (`game_state.events`):
    #     - `swinging`                 : bool | None (auto-attack active)
    #     - `casts_ok_seq`, `casts_failed_seq` : player cast sequence counters (mod 16)
    #     - `kills_seq`, `target_deaths_seq`   : kill & target death counters (mod 16)
    #     - `strikes_seq`, `strike_outcome`, `strike_crit` : "landed"|"missed"|"dodged"|"parried"|...
    #     - `incoming_hits_seq`, `incoming_nature_seq`     : hits taken on player (mod 64)
    #   Actuation Primitives (`bot`):
    #     - `bot.set_held_keys(...)`, `bot.tap("1")`, `bot.release_all()`, `bot.move_keys`


def handle_loot_and_skin(bot: WowSDK, game_state: GameState, current_time_s: float) -> None:
    """Called every 50 ms tick when targeting a dead corpse that can be looted or skinned."""
    bot.set_held_keys(set())

    # ADD LOOTING & SKINNING CODE HERE
    # Exhaustive fields & primitives for looting & skinning corpses:
    #   Corpse State (`game_state.target`):
    #     - `exists`, `dead`           : bool and bool | None
    #     - `lootable`                 : bool | None (True when corpse still holds loot for you)
    #     - `in_loot_range`            : bool | None (True when close enough to loot)
    #     - `skinnable`                : bool | None (True if you know Skinning & tooltip says Skinnable)
    #     - `guid`, `name`             : corpse identity
    #     - `screen_x`, `screen_y`     : normalized nameplate coordinates (if visible)
    #   Player State (`game_state.player`):
    #     - `loot_open`                : bool (True while loot window is visible)
    #     - `bag_free`                 : int (stop looting when 0)
    #     - `money`                    : int (track copper gained)
    #     - `casting`                  : bool (True while Skinning / Herb / Mine cast bar runs)
    #   Primitives (`bot`):
    #     - `bot.set_held_keys(...)`   : walk forward toward corpse if `in_loot_range is False`
    #     - `bot.tap("f")`             : press Interact With Target (with Auto Loot enabled)
    #     - `bot.tap("escape")`        : clear target once finished or if loot times out


def handle_rest_and_buffs(bot: WowSDK, game_state: GameState, current_time_s: float) -> None:
    """Called every 50 ms tick when out of combat and below `REST_BELOW_HEALTH_PCT`."""
    bot.set_held_keys(set())

    # ADD REST, RECOVERY, BUFFS, STANCE & STEALTH CODE HERE
    # Exhaustive fields & primitives for recovery, self-buffs & stealth:
    #   Player Vitals (`game_state.player`):
    #     - `health_pct`, `health_max` : rest until high HP (tip: track hysteresis e.g. 70% -> 92%)
    #     - `power_pct`, `power_max`, `power_type` : recover mana/energy before next pull
    #   Out-of-Combat States (`game_state.player`):
    #     - `in_combat`, `casting`, `resting` (Inn/city), `mounted`
    #     - `shapeshift_form`, `bonus_bar_offset`
    #     - `level`, `xp`, `xp_max`
    #   Stealth & Water Checks (`game_state.motion` & `game_state.events`):
    #     - `stealthed`                : bool | None (check False before pressing Stealth toggle!)
    #     - `swimming`, `submerged`, `breath_s`
    #   Primitives (`bot`):
    #     - `game_state.slot(5).ready` : verify food/drink/buff slot is ready
    #     - `bot.set_held_keys(set())` : stand still while eating/drinking/casting buff
    #     - `bot.tap("5")`             : eat/drink or cast self-buff
    #     - `bot.wait_until(predicate, timeout_s=...)` : optional blocking wait


def handle_patrol(bot: WowSDK, game_state: GameState, current_time_s: float) -> None:
    """Called every 50 ms tick when healthy and idle with no mobs or NPCs selected."""
    bot.set_held_keys(set())

    # ADD WALKING / PATROL / NAVIGATION CODE HERE
    # Exhaustive fields & primitives for world movement & NavMesh steering:
    #   World & Map Coordinates (`game_state.player`):
    #     - `pos`                      : (world_x, world_y) tuple | None -> (north, west) in yards
    #     - `world_x`, `world_y`       : float | None (+world_x = NORTH, +world_y = WEST)
    #     - `facing`                   : float | None (radians CCW from north, 0..2pi)
    #     - `map_id`, `map_x`, `map_y` : zone map ID and normalized 0.0..1.0 map coordinates
    #   Motion & Terrain Hazards (`game_state.motion` & `game_state.events`):
    #     - `swimming`, `falling`, `submerged`, `stealthed` : bool | None
    #     - `falls_seq`, `last_fall_s` : wrapping fall counter mod 16 + last fall duration in seconds
    #     - `breath_s`                 : float | None (underwater breath seconds remaining)
    #   Layer 1 Tick-First Navigation Primitives (`wow_sdk`):
    #     - `bot.walker_to(waypoint, arrive_yd=3.0, use_mesh=True)` -> returns `MeshSteering` or `Steering`
    #     - `walker.arrived(game_state)` / `walker.keys(game_state, current_time_s)` / `walker.stuck(game_state)`
    #     - `Rounder`                  : alternating 15 / -30 / 45 yd obstacle sidesteps
    #     - `bot.navmesh(map_id)`      : triggers/returns background-loaded `NavMesh | None`
    #     - `bot.find_path(to, extra_cost=...)` -> `Route` (`points`, `corners`, `length_yd`, `drop_yd`)
    #     - `off_course(here, facing, to)` : signed radians left (+) / right (-) toward `to`
    #   Layer 2 Blocking Convenience Helpers (`wow_sdk`):
    #     - `bot.walk_to(waypoint, arrive_yd=3.0, use_mesh=True, sidesteps=3, stop_if=..., timeout_s=...)`
    #     - `bot.wait_until(predicate, timeout_s=5.0, hz=20.0)`


# ==============================================================================
# CORE 20 HZ TICK DISPATCHER
# ==============================================================================


def run_tick(bot: WowSDK, game_state: GameState | None, current_time_s: float) -> str:
    """Execute one 50 ms decision cycle and return the chosen state name."""
    # Guard 1: Never send input if pixels haven't arrived yet or the latest frame is > 1.5s old.
    # Related frame metadata: `game_state.age_ms(bot.clock.mono_ns())`, `frame_id`, `counter`, `t_mono_ns`.
    if game_state is None or not game_state.is_fresh(bot.clock.mono_ns()):
        bot.release_all()
        return "WAIT"

    # Guard 2: Handle character death immediately.
    if game_state.player.dead or game_state.player.ghost:
        handle_death(bot, game_state, current_time_s)
        return "DEAD"

    # ADD OPTIONAL OPENCV / SCREEN VISION CODE HERE
    # `frame_bgr = bot.latest_frame()` -> returns H x W x 3 BGR numpy array (or None) for v0.2+ CV!

    # ADD SEQUENCE COUNTER & EVENT EDGE-DETECTION HERE
    # Compare `last_*_seq != seq` across:
    #   - `game_state.player.error_seq` (with `game_state.player.error`)
    #   - `game_state.events`: `kills_seq`, `target_deaths_seq`, `casts_ok_seq`, `casts_failed_seq`,
    #     `strikes_seq`, `incoming_hits_seq`, `incoming_nature_seq`
    #   - `game_state.motion.falls_seq`

    target = game_state.target
    has_living_attackable_target = target.exists and target.dead is False and target.attackable is True

    # 1. Highest priority: Combat
    if game_state.player.in_combat or has_living_attackable_target:
        handle_combat(bot, game_state, current_time_s)
        return "FIGHT"

    # 2. Second priority: Open UI dialogs (Merchant / Gossip / Popup)
    if handle_ui_popups_and_npcs(bot, game_state, current_time_s):
        return "UI"

    # 3. Third priority: Loot or skin a dead corpse
    if target.exists and target.dead is True and (target.lootable is True or target.skinnable is True):
        handle_loot_and_skin(bot, game_state, current_time_s)
        return "LOOT"

    # 4. Fourth priority: Rest / recover / re-buff when health is low out of combat
    player_health_pct = game_state.player.health_pct
    if player_health_pct is not None and player_health_pct < REST_BELOW_HEALTH_PCT:
        handle_rest_and_buffs(bot, game_state, current_time_s)
        return "REST"

    # 5. Fifth priority: Seek friendly NPCs (vendors, repairs, quest givers) when needed
    if target_npc(bot, game_state, current_time_s):
        return "NPC"

    # 6. Sixth priority: Look for nearby enemy mobs to target & pull
    if target_mob(bot, game_state, current_time_s):
        return "PULL"

    # 7. Default fallback: Walk along your patrol route
    handle_patrol(bot, game_state, current_time_s)
    return "PATROL"


# ==============================================================================
# ENTRYPOINT (Live Game Connection + Safety Loop)
# ==============================================================================


def main(argv: list[str] | None = None) -> int:
    # ==========================================================================
    # EXHAUSTIVE CLI MANUAL (Run all commands from inside `SDK/wow-sdk/`)
    # ==========================================================================
    #
    # 1. FIRST-TIME ENVIRONMENT SETUP
    #      cd SDK/wow-sdk
    #      uv sync
    #
    # 2. INSTALL & VERIFY THE IN-GAME ADDON (Do this before running any bot!)
    #    Copies `addon/StateBridgeSDK` into `<wow-dir>\Interface\AddOns\StateBridgeSDK`.
    #      uv run python -m wow_sdk install-addon
    #      uv run python -m wow_sdk install-addon --wow-dir "D:\Games\WoW\_forever_"
    #
    #    Important in-game steps:
    #      - First install requires a FULL restart of WoW: Forever (new `.toc` files
    #        are only scanned on client launch; later Lua edits only need `/reload`).
    #      - Enable "StateBridgeSDK" on the character-select AddOns screen and log in.
    #      - Type `/sbsdk` in WoW chat and confirm it prints `frame > 0, 0 errors`.
    #
    # 3. LIVE TELEMETRY & RECORDING WAYPOINTS (`inspect`)
    #    Prints FPS, HP%, Power%, world `(north, west)` coords, facing, target,
    #    visible nameplates, and all 8 action bar slots live in your terminal:
    #      uv run python -m wow_sdk inspect
    #      uv run python -m wow_sdk inspect --hz 10.0
    #      uv run python -m wow_sdk inspect --window-title "World of Warcraft"
    #
    #    Tip: Run `inspect`, walk around in game, and copy the printed `pos=(n, w)`
    #    numbers into your bot's `PATROL_WAYPOINTS` and `VENDOR_REPAIR_POS` constants!
    #
    # 4. TEST NAVMESH & STEERING WALKING (`test-walk`)
    #    Waits for StateBridgeSDK, prompts Enter to arm, walks to `(north, west)`:
    #      uv run python -m wow_sdk test-walk 1250.0 -420.0
    #      uv run python -m wow_sdk test-walk -- -10500.0 1020.0
    #        (Notice `--` stops argparse from reading negative `-10500.0` as a flag!)
    #
    #    Optional `test-walk` flags:
    #      --arrive-yd 3.0            Distance in yards considered "arrived" (default 3.0)
    #      --navmesh-dir runs/navmesh Folder containing prebuilt `<map_id>/` meshes
    #      --no-mesh                  Disable navmesh A* and walk straight-line only
    #      --kill-hotkey ctrl+0       Global emergency disarm hotkey (default `ctrl+0`)
    #      --window-title TEXT        Match a specific window title substring
    #
    # 5. RUNNING THIS BOT SCRIPT (or your copied `my_bot.py`)
    #      uv run python examples/bot_skeleton.py
    #      uv run python examples/bot_skeleton.py --navmesh-dir runs/navmesh
    #      uv run python examples/bot_skeleton.py --kill-hotkey "ctrl+shift+0"
    #      uv run python examples/bot_skeleton.py --window-title "World of Warcraft"
    #      uv run python examples/bot_skeleton.py --help
    #
    #    Runtime Controls While Running:
    #      - `Enter`                  Arm the bot once you have focused the WoW window
    #      - Focus WoW window         Required (Alt-Tab out soft-pauses & drops keys)
    #      - Release Ctrl/Alt/Shift   Required (holding modifiers soft-pauses safely)
    #      - `Ctrl+0` (or custom)     Global instant emergency stop (`disarm` + key up)
    #      - `Ctrl+C` in terminal     Clean shutdown
    #
    # 6. REFERENCE EXAMPLE & DEVELOPER CHECKS
    #      uv run python examples/patrol_and_fight.py --demo          # Headless dry-run
    #      uv run python examples/patrol_and_fight.py --navmesh-dir runs/navmesh
    #      uv run --python 3.13 pytest -v                             # Unit + Lua tests
    #      uv run --python 3.13 ruff check wow_sdk tests examples     # Linter
    #      uv run --python 3.13 mypy wow_sdk tests examples           # Type checker

    argument_parser = argparse.ArgumentParser(description="Barebones starter bot skeleton for wow-sdk")
    argument_parser.add_argument(
        "--navmesh-dir",
        type=Path,
        default=DEFAULT_NAVMESH_DIR,
        help=f"Directory with per-zone `<map_id>/` navmeshes (default: {DEFAULT_NAVMESH_DIR})",
    )
    argument_parser.add_argument(
        "--window-title",
        default=None,
        help="Optional window title substring (default: auto-detect WoW `_forever_` client)",
    )
    argument_parser.add_argument(
        "--kill-hotkey",
        default=DEFAULT_KILL_HOTKEY,
        help=f"Global Win32 emergency disarm hotkey (default: {DEFAULT_KILL_HOTKEY})",
    )
    args = argument_parser.parse_args(argv)

    with WowSDK(navmesh_dir=args.navmesh_dir, kill_hotkey=args.kill_hotkey, window_title=args.window_title) as bot:
        print("Waiting for StateBridgeSDK pixel strip...")

        if not bot.wait_until(lambda game_state: game_state.player.pos is not None, timeout_s=20.0):
            print("Timed out waiting for player position from StateBridgeSDK.")
            return 1

        initial_state = bot.state()
        assert initial_state is not None

        if initial_state.player.map_id is not None:
            bot.navmesh(initial_state.player.map_id)  # Pre-warm async navmesh loader before arming

        print(f"Ready at pos={initial_state.player.pos} (map_id={initial_state.player.map_id}).")
        print(f"Focus WoW and press Enter to arm ({args.kill_hotkey} disarms anytime)...")
        input()

        bot.arm()

        try:
            while bot.running:
                run_tick(bot, bot.state(), bot.now_s())
                bot.sleep_tick(TICK_HZ)
        except KeyboardInterrupt:
            bot.disarm("keyboard interrupt")

        print(f"Stopped clean (reason: {bot.interlocks.reason}).")
        return 0


if __name__ == "__main__":
    raise SystemExit(main())
