"""Strongly-typed, read-only game snapshots returned by `bot.state()`.

Every dataclass in this module is frozen (`frozen=True`), meaning once you receive
a `GameState` snapshot, its values never change out from under you while newer
frames arrive in the background.

**JavaScript equivalents:**
- `frozen=True` works like `Object.freeze()` — reading is safe, mutating raises an error.
- `T | None` works like `T | null` in TypeScript. Always check `is not None` rather
  than `if value:` for numbers and booleans, because `0`, `0.0`, and `False` are real
  game readings — not missing data.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Literal

from .companion import Companion
from .quests import Quests

Point = tuple[float, float]  # (world_x = yards north, world_y = yards west)
Reaction = Literal["hostile", "neutral", "friendly"]
CdState = Literal["ready", "gcd", "cooling"]
RangeState = Literal["none", "in_range", "out_of_range", "unknown"]


@dataclass(frozen=True, slots=True)
class ActionSlot:
    """Observed status of one watched action bar button (`1` through `8`).

    Access slots with `state.slot(1)` through `state.slot(8)`. Useful for checking
    whether a spell is off cooldown, whether you have enough mana/rage/energy, or
    whether your target is in range before deciding to press the key.

    Note:
        This only tells you what WoW reports for that button's state. The SDK
        does not know which spell you placed in slot 1, what key is bound to it,
        or whether pressing it is a good idea — your code owns those mappings.
    """

    slot: int
    """Which action bar slot this is (`1` through `8`, 1-based like WoW's bar)."""
    has_action: bool
    """Whether something (a spell, item, or macro) is placed in this slot.

    `True` if the button has an action, `False` if it is empty.

    Note:
        Check `state.action_bar_valid` first. If the bar mapping failed to decode
        this frame, all 8 slots fall back to `has_action=False` even if your bar
        is full in game.
    """
    cd_state: CdState | None
    """Current cooldown status of this button.

    Values:
    - `"ready"` — off cooldown (not on GCD or ability cooldown).
    - `"gcd"` — waiting on the Global Cooldown only.
    - `"cooling"` — on a longer spell or item cooldown.
    - `None` — the slot is empty or its cooldown could not be read.
    """
    usable: bool | None
    """Whether WoW currently lets you activate this slot.

    `True` if usable right now, `False` if blocked (missing resources, wrong
    stance, unusable in combat, etc.), or `None` if the slot is empty or unknown.
    """
    lacking_resource: bool | None
    """Whether this slot is unusable specifically because you lack mana, rage, energy, or focus.

    Useful for telling "out of mana" apart from "wrong stance or target".
    `None` if the slot is empty or unknown.
    """
    range_state: RangeState
    """Whether your current target is within range of this slot's ability.

    Values:
    - `"in_range"` — target is close enough for this spell/item.
    - `"out_of_range"` — target is too far (or too close, e.g. hunter dead zone).
    - `"none"` — the ability has no range check (such as self-buffs or AoE).
    - `"unknown"` — no target selected, empty slot, or range could not be checked.
    """
    procced: bool
    """Whether WoW's golden "spell activation" glow overlay is flashing on this slot.

    Useful for reacting to free/instant procs without tracking every buff manually.
    """
    is_current: bool
    """Whether this slot is currently active or queued (for example, Auto Attack or Shoot toggled on).

    Useful so you do not accidentally toggle Auto Attack *off* by pressing it twice.
    """
    is_interrupt: bool
    """Whether the `StateBridgeSDK` addon recognized this slot as an interrupt ability."""

    @property
    def ready(self) -> bool:
        """Quick check for whether this slot is off cooldown and WoW says it is usable.

        Shortcut for `slot.cd_state == "ready" and slot.usable is True`.

        Returns:
            `True` if off cooldown and usable; `False` otherwise (including when
            the slot is empty or unknown).

        Example:
            ```python
            slot1 = state.slot(1)
            if state.action_bar_valid and slot1.ready and slot1.range_state == "in_range":
                print("Slot 1 is ready and in range!")
            ```

        Note:
            `ready` does **not** check `range_state`, whether you have the right
            target selected, or whether `state.action_bar_valid` is `True`.
        """
        return self.cd_state == "ready" and self.usable is True


@dataclass(frozen=True, slots=True)
class Plate:
    """One visible enemy or friendly nameplate currently on your screen.

    WoW can show many nameplates at once; the addon transmits up to 10 per frame
    in `state.plates`. Useful for spotting nearby adds, seeing who is attacking
    you, or checking which direction a unit is on screen.

    Note:
        Screen positions (`box`, `screen_x`, `screen_y`) are filled in when the
        SDK finds the plate's pixel marker on screen. `name` is filled in
        gradually as the addon rotates names through its GUID-to-name cache.
    """

    size: tuple[int, int] | None
    """On-screen pixel dimensions `(width, height)` of the nameplate frame, or `None` if unavailable."""
    level: int | None
    """Unit's level (for example `12`), or `None` for skull/`"??"` bosses or unreadable levels."""
    reaction: Reaction | None
    """How this unit reacts to you: `"hostile"`, `"neutral"`, `"friendly"`, or `None` if unknown."""
    attackable: bool
    """Whether WoW allows you to attack this unit (`UnitCanAttack`)."""
    dead: bool
    """Whether this unit is dead (`True`) or alive (`False`)."""
    in_combat: bool
    """Whether this unit is currently flagged in combat."""
    player: bool
    """Whether this unit is another player character (`True`) rather than an NPC (`False`)."""
    guid: str | None
    """Short 6-character hex ID (24-bit hash of WoW's unit GUID), or `None` if unavailable.

    Useful for matching a nameplate against `state.target.guid` or
    `state.leader.target.guid`.

    Note:
        This is a compact hash for matching units within the current scene, not
        a full collision-free WoW GUID.
    """
    box: tuple[int, int, int, int] | None = None
    """Bounding box `(x, y, width, height)` in window pixels, or `None` if the marker was not found."""
    screen_x: float | None = None
    """Horizontal position on screen, or `None` if the plate marker was not found.

    **Scale:** `-1.0` (far left edge) .. `0.0` (center of screen) .. `+1.0` (far right edge).
    Useful with `plate_bearing()` to estimate which direction to turn.
    """
    screen_y: float | None = None
    """Vertical position on screen, or `None` if the plate marker was not found.

    **Scale:** `0.0` (top of screen) .. `1.0` (bottom of screen).
    """
    name: str | None = None
    """Unit's name from the SDK's rotating name cache, or `None` if not seen yet.

    Limitations:
    - Names take a moment to populate when many new plates appear at once.
    - Encoded in up to **33 UTF-8 bytes** (fewer than 33 characters for accented text).
    - On WoW: Forever, player names include their surname when provided by `UnitName`.
    """
    tapped: bool = False
    """Whether another player or group already owns the kill/loot tag on this mob."""
    classification: str | None = None
    """Unit difficulty rank: `"normal"`, `"elite"`, `"rare"`, `"rareelite"`, `"worldboss"`, `"trivial"`, `"minus"`,
    or `None` if unknown."""
    targets_me: bool | None = None
    """Whether this unit is currently targeting or threatening your character.

    `True` if targeting you, `False` if not, or `None` if unknown.
    """
    targets_partner: bool | None = None
    """Whether this unit is currently targeting `party1`, or `None` if unknown."""


@dataclass(frozen=True, slots=True)
class PlayerState:
    """Everything observed about your own character in this snapshot.

    Access via `state.player`. Includes health, mana/rage/energy, combat flags,
    bag space, world coordinates, facing angle, and recent UI errors.

    **Important conventions:**
    - Percentages (`health_pct`, `power_pct`, `durability_pct`) are fractions
      from `0.0` to `1.0` (`0.75` means 75%, **not** `75`).
    - Missing values are `None` (never `0`). Always check `is not None`.
    - World coordinates are `(world_x=north, world_y=west)` in yards.
    """

    health_pct: float | None
    """Your current health as a fraction from `0.0` (0%) to `1.0` (100%).

    Decoded from a 500-pixel color bar (`0.75` = 75% HP). Returns `None` if the
    bar is hidden or covered — **`None` means unreadable, NOT dead/zero HP**.

    Example:
        ```python
        hp = state.player.health_pct
        if hp is not None and hp < 0.40:
            print(f"Low health: {hp:.0%}")
        ```
    """
    health_max: int | None
    """Your maximum health in hit points (for example `1240`), or `None` if unavailable."""
    power_pct: float | None
    """Your current mana, rage, focus, or energy as a fraction from `0.0` to `1.0`.

    `0.50` means 50%. Returns `None` if the bar could not be read — **`None`
    means unreadable, NOT empty power**. Check `is not None` before comparing.
    """
    power_max: int | None
    """Your maximum mana, rage, focus, or energy, or `None` if unavailable or zero."""
    power_type: int
    """Which primary resource bar your character uses right now (`Enum.PowerType`).

    Common values: `0` = Mana, `1` = Rage, `2` = Focus, `3` = Energy.
    Useful for classes that change resources when shifting forms (like Druids).
    """
    combo_points: int
    """Current combo points (`0` to `5` in normal play; 4-bit field supports `0`..`15`)."""
    level: int
    """Your character's current level (`0`..`255`)."""
    xp: int
    """Current experience points earned toward the next level."""
    xp_max: int
    """Total experience points needed to reach the next level."""
    money: int
    """Your total gold/silver/copper stored as **copper**.

    **Units:** `100` = 1 silver, `10_000` = 1 gold.

    Example:
        ```python
        gold = state.player.money // 10_000
        silver = (state.player.money % 10_000) // 100
        copper = state.player.money % 100
        ```
    """
    bag_free: int
    """Number of empty inventory slots left across your bags."""
    in_combat: bool
    """Whether your character is currently flagged in combat."""
    dead: bool
    """Whether you are dead at your corpse (before clicking Release Spirit)."""
    ghost: bool
    """Whether you are running back to your corpse as a ghost or wisp."""
    casting: bool
    """Whether you are currently casting or channeling a spell.

    Useful so your loop waits for a cast to finish instead of spamming keys.
    """
    resting: bool
    """Whether you are in a rested area (such as an inn or capital city)."""
    mounted: bool
    """Whether you are currently mounted."""
    merchant_open: bool
    """Whether a vendor/merchant trade window is currently open."""
    gossip_open: bool
    """Whether an NPC dialog/gossip window is currently open."""
    loot_open: bool
    """Whether a loot window is currently open."""
    popup_shown: bool | None
    """Whether a WoW confirmation popup (`StaticPopup1`, like a summon or resurrect prompt) is visible.

    `True` if visible, `False` if hidden, or `None` if unknown this frame.
    """
    durability_pct: float | None
    """Durability of your most damaged equipped item as a fraction `0.0`..`1.0`, or `None` if unknown."""
    shapeshift_form: int
    """Current stance, aura, or shapeshift form index (`0` = normal/humanoid form)."""
    bonus_bar_offset: int
    """Active bonus action bar offset (changes in stealth, bear/cat form, stances, etc.).

    Note:
        Check `state.bonus_offset_known` first to be sure `0` means "normal bar"
        rather than "not known this frame".
    """
    map_id: int | None
    """WoW numeric zone `uiMapID` (for example Elwynn Forest), or `None` if unavailable."""
    map_x: float | None
    """Horizontal zone-map position from `0.0` (west edge) to `1.0` (east edge), or `None`."""
    map_y: float | None
    """Vertical zone-map position from `0.0` (north edge) to `1.0` (south edge), or `None`."""
    world_x: float | None
    """World position in **yards north** (`+` = north, `-` = south), or `None` if unavailable.

    Prefer `state.player.pos` when you need both `(world_x, world_y)` together.
    """
    world_y: float | None
    """World position in **yards west** (`+` = west, `-` = east), or `None` if unavailable.

    Prefer `state.player.pos` when you need both `(world_x, world_y)` together.
    """
    facing: float | None
    """Direction your character is facing in **radians** counter-clockwise from north, or `None`.

    **Compass values:**
    - `0` = North
    - `math.pi / 2` (~1.57) = West
    - `math.pi` (~3.14) = South
    - `3 * math.pi / 2` (~4.71) = East
    """
    error: str | None
    """Kind of the most recent red WoW UI error message, or `None` if none.

    Values: `"facing"`, `"range"`, `"sight"`, `"too_close"`, `"other"`, or `None`.
    Combine with `error_seq` so you only react to *new* errors once.
    """
    error_seq: int
    """Counter (`0`..`15`, wraps back to `0`) that increments each time a new UI error fires.

    Save the last value you saw and compare `state.player.error_seq != last_seq`
    to detect a fresh error without reacting to an old one repeatedly.
    """

    @property
    def pos(self) -> Point | None:
        """Your character's 2D world position as `(north_yards, west_yards)`, or `None`.

        Convenience shortcut combining `world_x` and `world_y` so you can pass
        it directly to `math.dist()`, `off_course()`, or `bot.find_path()`.

        Returns:
            `(world_x, world_y)` tuple in yards, or `None` if either coordinate
            is unavailable (for example inside an instance where WoW hides coords).

        Example:
            ```python
            import math

            if state.player.pos is not None:
                dist = math.dist(state.player.pos, destination)
                print(f"{dist:.1f} yards away")
            ```
        """
        return None if (self.world_x is None or self.world_y is None) else (self.world_x, self.world_y)


@dataclass(frozen=True, slots=True)
class TargetState:
    """Everything observed about your currently selected target in WoW.

    Access via `state.target`. Always check `state.target.exists` first: when no
    target is selected, `exists` is `False` and every other field is `None`.

    Note:
        Many fields here are `bool | None` (tri-state): `True`, `False`, or
        `None` ("could not tell"). Compare explicitly (`is True`, `is False`, or
        `is not None`) so unknown data is never confused with `False`.
    """

    exists: bool
    """Whether you currently have any unit targeted (`True`) or no target (`False`)."""
    name: str | None
    """Display name of your selected target, or `None` if nothing is targeted or unreadable.

    Limitations:
    - Fits up to **33 UTF-8 bytes** (accented characters use multiple bytes, so
      long non-ASCII names can truncate earlier than 33 characters).
    - On WoW: Forever, `StateBridgeSDK` joins the player's surname (returned as
      the second value of `UnitName`).
    """
    guid: str | None
    """Short 6-character hex ID (24-bit hash of the target's GUID), or `None` if unavailable.

    Useful for checking whether your target matches `state.leader.target.guid`
    or one of `state.plates`. Compact matching hint only — not a full unique GUID.
    """
    npc_id: int | None
    """Numeric WoW creature ID (for example `40` for Kobold Miner), or `None` for players or no target."""
    level: int | None
    """Target's level, or `None` for skull/`"??"` bosses, no target, or unknown."""
    health_pct: float | None
    """Target's health as a fraction from `0.0` (0%) to `1.0` (100%), or `None` if unreadable.

    `0.75` means 75% HP. `None` means no target or the health bar could not be
    read — **not** zero health. Always check `is not None`.

    Example:
        ```python
        hp = state.target.health_pct
        if state.target.exists and hp is not None:
            print(f"{state.target.name}: {hp:.0%}")
        ```
    """
    dead: bool | None
    """Whether the target is dead (`True`), alive (`False`), or unknown/no target (`None`)."""
    attackable: bool | None
    """Whether WoW lets you attack this target (`UnitCanAttack`), or `None` if no target/unknown."""
    tapped: bool | None
    """Whether another player/group already tagged this mob (`True`), available (`False`), or unknown (`None`)."""
    has_mana: bool | None
    """Whether the target has a mana bar (`True`, e.g. casters/healers), no mana (`False`), or unknown (`None`)."""
    casting: bool | None
    """Whether the target is currently casting or channeling a spell, or `None` if unknown.

    Useful for deciding when to use an interrupt ability.
    """
    attacking_me: bool | None
    """Whether the target is currently targeting/threatening you, or `None` if unknown."""
    classification: str | None
    """Target difficulty rank: `"normal"`, `"elite"`, `"rare"`, `"rareelite"`, `"worldboss"`, `"trivial"`, `"minus"`,
    or `None`."""
    lootable: bool | None
    """Whether this dead target has loot waiting for you, or `None` if unknown."""
    in_loot_range: bool | None
    """Whether you are close enough to loot this corpse right now, or `None` if unknown."""
    skinnable: bool | None
    """Whether this corpse can be skinned, or `None` if unknown."""
    screen_x: float | None = None
    """Target nameplate's horizontal position (`-1.0` left .. `0.0` center .. `+1.0` right), or `None`.

    Only populated when the target also has a visible nameplate marker on screen.
    """
    screen_y: float | None = None
    """Target nameplate's vertical position (`0.0` top .. `1.0` bottom), or `None`.

    Only populated when the target also has a visible nameplate marker on screen.
    """


@dataclass(frozen=True, slots=True)
class MotionState:
    """Movement, swimming, stealth, and falling state for your character.

    Access via `state.motion`. Boolean fields are `bool | None` so unreadable
    states stay `None` instead of pretending to be `False`.
    """

    swimming: bool | None
    """Whether your character is currently swimming, or `None` if unknown."""
    falling: bool | None
    """Whether your character is currently in mid-air / falling, or `None` if unknown."""
    submerged: bool | None
    """Whether your character is underwater (breath bar active), or `None` if unknown."""
    stealthed: bool | None
    """Whether your character is currently stealthed, or `None` if unknown."""
    falls_seq: int
    """Counter (`0`..`15`, wraps to `0`) that increments each time you land from a fall.

    Compare `state.motion.falls_seq != last_falls_seq` to detect a new fall once.
    """
    last_fall_s: float
    """How long your most recent fall lasted, in **seconds** (0.25 s steps, capped at 3.75 s)."""


@dataclass(frozen=True, slots=True)
class CombatEvents:
    """Wrapping event counters and combat feedback reported by the addon.

    Access via `state.events`. Useful for verifying whether a keypress actually
    produced a cast (`casts_ok_seq` vs `casts_failed_seq`), whether a mob died,
    or whether you are taking hits.

    **How to use `*_seq` counters:**
    Because snapshots repeat at ~30 Hz, an event is represented as a small
    counter that bumps by 1 each time it happens (wrapping back to `0` after its
    maximum). Save the counter from your first snapshot and compare `!=` so you
    notice each new event exactly once.

    Example:
        ```python
        # Save initial counter before tapping a spell:
        before = state.events.casts_ok_seq
        bot.tap("1")
        # On a later snapshot:
        if new_state.events.casts_ok_seq != before:
            print("WoW confirmed a spell cast succeeded!")
        ```
    """

    kills_seq: int
    """Wrapping counter (`0`..`15`) incremented when you score a kill."""
    target_deaths_seq: int
    """Wrapping counter (`0`..`15`) incremented when your target dies."""
    swinging: bool | None
    """Whether auto-attack swinging is currently active, or `None` if unknown."""
    breath_s: float | None
    """Estimated remaining underwater breath in **seconds** (2 s steps), or `None` when not underwater."""
    casts_ok_seq: int
    """Wrapping counter (`0`..`15`) incremented when one of your spell casts succeeds.

    Compare before and after `bot.tap(...)` to distinguish "key pressed" from
    "spell actually went off".
    """
    casts_failed_seq: int
    """Wrapping counter (`0`..`15`) incremented when one of your spell casts fails or is interrupted."""
    strikes_seq: int
    """Wrapping counter (`0`..`63`) incremented on each outgoing melee/spell strike."""
    strike_outcome: str | None
    """Result of your latest outgoing strike, or `None` if none recorded.

    Values: `"landed"`, `"missed"`, `"dodged"`, `"parried"`, `"blocked"`,
    `"resisted"`, `"immune"`, or `None`.
    """
    strike_crit: bool
    """Whether your latest outgoing strike was a critical hit."""
    incoming_hits_seq: int
    """Wrapping counter (`0`..`63`) incremented when you take a hit from an enemy."""
    incoming_nature_seq: int
    """Wrapping counter (`0`..`63`) incremented when you take a Nature-school hit."""


@dataclass(frozen=True, slots=True)
class LeaderTarget:
    """Observed details about your paired party member's current target.

    Access via `state.leader.target` (only present when `state.leader` exists and
    `state.leader.target_exists` is `True`). Useful for seeing whether your
    partner is targeting a live, attackable mob and checking its health.

    Note:
        This is a passive observation only. Reading your leader's target never
        selects it in WoW and never authorizes attacking it — your code decides
        if and when to assist.
    """

    guid: str | None
    """Short 6-character hex ID (24-bit GUID hash) of the leader's target, or `None` if unknown.

    Compare with `state.target.guid` to check whether you and your partner are
    targeting the same unit.
    """
    health_pct: float | None
    """Leader's target health as a fraction `0.0`..`1.0` (`0.5` = 50% HP), or `None` if unreadable."""
    attackable: bool | None
    """Whether the leader's target is attackable (`True`), not (`False`), or unknown (`None`)."""
    dead: bool | None
    """Whether the leader's target is dead (`True`), alive (`False`), or unknown (`None`)."""
    ghost: bool | None
    """Whether the leader's target is a ghost (`True`), not (`False`), or unknown (`None`)."""
    in_combat: bool | None
    """Whether the leader's target is currently in combat, or `None` if unknown."""
    player: bool | None
    """Whether the leader's target is a player (`True`), an NPC (`False`), or unknown (`None`)."""
    tapped: bool | None
    """Whether the leader's target is tapped by someone outside your group, or `None` if unknown."""


@dataclass(frozen=True, slots=True)
class LeaderState:
    """Observed state of your paired party member (party leader or first member fallback).

    Access via `state.leader` (which is `None` when solo or when pairing is
    ambiguous). Useful for healing your partner, checking whether they entered
    combat, or inspecting what they have targeted.

    Note:
        Party membership and leader status are observations only — they do not
        grant command permission. Your code decides who is allowed to give orders.
    """

    source: Literal["party_leader", "first_party_member"]
    """How the addon picked this party member.

    Values:
    - `"party_leader"` — unit is explicitly marked as the party leader.
    - `"first_party_member"` — no leader matched, so the addon fell back to `party1`.
    """
    party_index: int
    """Which WoW party slot this unit occupies (`1`..`4`, matching `"party1"`..`"party4"`)."""
    guid: str | None
    """Short 6-character hex ID (24-bit GUID hash) of the paired party member, or `None`."""
    dead: bool | None
    """Whether the paired member is dead (`True`), alive (`False`), or unknown (`None`)."""
    ghost: bool | None
    """Whether the paired member is a ghost (`True`), not (`False`), or unknown (`None`)."""
    in_combat: bool | None
    """Whether the paired member is currently in combat, or `None` if unknown."""
    health_pct: float | None
    """Paired member's health as a fraction `0.0`..`1.0` (`0.75` = 75% HP), or `None` if unreadable.

    `None` means the bar could not be read — **not** zero HP. Check `is not None`.
    """
    target_exists: bool | None
    """Whether the paired member currently has a target selected, or `None` if unknown."""
    target: LeaderTarget | None
    """Details about the paired member's target when `target_exists` is `True`, otherwise `None`."""


@dataclass(frozen=True, slots=True)
class GameState:
    """A complete, read-only snapshot of WoW at one moment in time, returned by `bot.state()`.

    Think of `GameState` like a photograph: once `bot.state()` hands it to you,
    none of its fields ever change, even as newer frames arrive in the background.
    Call `bot.state()` again whenever you want fresh data.

    **JavaScript equivalent:** A deeply frozen (`Object.freeze`) state object.

    Example:
        ```python
        state = bot.state()
        if state is not None:
            print("HP:", state.player.health_pct)
            print("Target:", state.target.name)
            print("Slot 1 ready:", state.slot(1).ready)
        ```
    """

    t_mono_ns: int
    """Stopwatch timestamp (in nanoseconds) when this frame was captured.

    Uses the same monotonic clock as `bot.clock.mono_ns()`. Used by `age_ms()`
    and `is_fresh()`.
    """
    frame_id: int
    """Capture frame number that produced this snapshot (always increases by 1 per captured image).

    Distinct from `counter`, which is written by the WoW addon itself.
    """
    counter: int
    """Wrapping 24-bit render counter written by `StateBridgeSDK` on every in-game update.

    The SDK watches this counter to tell whether WoW and the addon are actively
    updating (as opposed to capturing the same frozen screenshot repeatedly).
    """
    player: PlayerState
    """Your character's health, power, position, facing, combat flags, bags, and UI errors."""
    target: TargetState
    """Your currently selected target. Check `state.target.exists` before reading other fields."""
    motion: MotionState
    """Whether you are swimming, falling, underwater, or stealthed, plus recent fall duration."""
    events: CombatEvents
    """Wrapping event counters for kills, spell casts (`casts_ok_seq`), strikes, and incoming hits."""
    action_slots: tuple[ActionSlot, ...]
    """All 8 watched action bar slots in a 0-based tuple.

    Prefer `state.slot(1)` through `state.slot(8)` so slot numbers match WoW's
    1-based action bar instead of subtracting 1 yourself.
    """
    plates: tuple[Plate, ...]
    """Up to 10 visible on-screen nameplates detected this frame."""
    plates_total: int
    """Total number of visible nameplates WoW reported (may exceed `len(state.plates)` if > 10)."""
    plate_name: tuple[str, str] | None
    """Latest `(guid_hash, name)` pair rotated out by the addon this frame, or `None`.

    Note:
        The SDK automatically caches these into `Plate.name` for you — most code
        should just read `plate.name` directly.
    """

    session: int = 1
    """Non-zero 24-bit addon session ID that changes whenever you `/reload` or relog in WoW."""
    chat_edit_open: bool | None = None
    """Whether a WoW chat typing box is currently open.

    Values:
    - `True` — you are typing in chat right now.
    - `False` — chat box is closed.
    - `None` — could not tell this frame.

    Note:
        Live input automatically refuses to arm or press normal keys whenever
        this is `True` or `None` so your bot never spams `"1111www"` into chat.
    """
    action_page: int | None = None
    """Active WoW action bar page number (`1`..`6`), or `None` if unknown."""
    bonus_offset_known: bool = False
    """`True` when `player.bonus_bar_offset` was decoded reliably this frame."""
    action_bar_valid: bool = False
    """`True` when `action_slots` represent a real decoded bar mapping.

    When `False`, all 8 slots contain fallback empty values — do not treat them
    as genuinely empty buttons.
    """
    leader_sample_valid: bool = False
    """`True` when the party/leader pixel group decoded cleanly this frame."""
    leader_source: Literal["absent", "party_leader", "first_party_member", "ambiguous"] | None = None
    """Why `state.leader` is populated or `None`.

    Values:
    - `"party_leader"` — paired with the party leader (`state.leader` is set).
    - `"first_party_member"` — paired with `party1` fallback (`state.leader` is set).
    - `"absent"` — not in a party (`state.leader` is `None`).
    - `"ambiguous"` — party state could not be paired safely (`state.leader` is `None`).
    - `None` — leader cells did not decode validly this frame.
    """
    roster_generation: int | None = None
    """Wrapping 8-bit counter (`0`..`255`) that increments whenever someone joins, leaves, or changes party order.

    Useful for noticing that `"party1"` might now refer to a different player.
    """
    leader: LeaderState | None = None
    """Snapshot of your paired party member and their target, or `None` if solo/ambiguous/unreadable."""
    chat_transport_valid: bool = False
    """`True` when the incoming party-chat pixel group decoded cleanly this frame."""

    quests: Quests | None = None
    """Optional Q1 observations. Check quests.log and quests.completed separately for None."""
    companion: Companion | None = None
    """Optional party, place, spell and dialog observations. `None` with an older addon or a damaged block."""

    def age_ms(self, now_ns: int) -> float:
        """Calculate how old this snapshot is, in milliseconds.

        Useful for logging capture latency or deciding whether a saved snapshot
        is still fresh enough for a time-sensitive action (like interrupting a cast).

        Args:
            now_ns: Current stopwatch reading from `bot.clock.mono_ns()`.

        Returns:
            Age in milliseconds (`float`). A negative number means `now_ns` is
            earlier than this snapshot's timestamp (for example, a mismatched clock).

        Example:
            ```python
            age = state.age_ms(bot.clock.mono_ns())
            print(f"Snapshot is {age:.1f} ms old")
            ```
        """
        return (now_ns - self.t_mono_ns) / 1e6

    def is_fresh(self, now_ns: int, max_age_ms: float = 1500.0) -> bool:
        """Check whether this game snapshot is recent enough to trust.

        Imagine WoW freezes or the addon stops transmitting. You wouldn't want
        your bot making combat or healing decisions based on information from
        10 seconds ago. By default, snapshots older than 1.5 seconds (1,500 ms)
        are considered stale.

        Args:
            now_ns: Current stopwatch time from `bot.clock.mono_ns()`.
            max_age_ms: Maximum acceptable age in milliseconds (default `1500.0`).

        Returns:
            `True` if the snapshot is between `0` and `max_age_ms` milliseconds old.
            `False` if it is too old or has a future timestamp.

        Example:
            ```python
            # Only trust observations less than 200 ms old (for example, interrupts).
            if state.is_fresh(bot.clock.mono_ns(), max_age_ms=200):
                print(state.player.health_pct)
            ```

        Note:
            `bot.state()` already performs the default 1,500 ms freshness check
            automatically. You only need to call `is_fresh()` yourself after a
            delay (like waiting on an LLM response) or when you want a stricter limit.
        """
        return 0 <= self.age_ms(now_ns) <= max_age_ms

    def slot(self, index: int) -> ActionSlot:
        """Look up one watched action bar slot by its 1-based WoW slot number.

        Saves you from having to remember 0-based indexing (`state.action_slots[0]`)
        when checking slots 1 through 8.

        Args:
            index: 1-based slot number from `1` to `8` (matching your WoW bar).

        Returns:
            The `ActionSlot` observation for that button (cooldown, usability,
            range, proc glow, etc.).

        Raises:
            IndexError: If `index` is less than `1` or greater than `len(state.action_slots)`.

        Example:
            ```python
            if state.action_bar_valid and state.slot(1).ready:
                print("Button 1 is ready!")
            ```

        Note:
            Check `state.action_bar_valid` first to be sure the bar decoded cleanly.
        """
        if not 1 <= index <= len(self.action_slots):
            raise IndexError(f"slot index {index} out of range 1..{len(self.action_slots)}")
        return self.action_slots[index - 1]
