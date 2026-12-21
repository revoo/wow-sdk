"""Strongly-typed frozen state dataclasses returned by `bot.state()`.

Every dataclass uses `frozen=True` (immutable, like `Object.freeze()` in JS) so a
saved snapshot never changes under your feet while a newer frame arrives.

Many fields are `T | None` (Python's union syntax, like `T | null` in TypeScript).
Always check with `is not None` rather than truthiness so `0`, `0.0`, and `False`
are not confused with missing or unreadable data.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Literal

Point = tuple[float, float]  # (world_x = yards north, world_y = yards west)
Reaction = Literal["hostile", "neutral", "friendly"]
CdState = Literal["ready", "gcd", "cooling"]
RangeState = Literal["none", "in_range", "out_of_range", "unknown"]


@dataclass(frozen=True, slots=True)
class ActionSlot:
    """Observation for one watched action bar slot (`1`..`8`).

    Note: A ready slot only describes what WoW reports for that button. It does
    not know which spell you placed there or whether you should press it.
    """

    slot: int
    """1-based action bar slot number (`1` through `8`)."""
    has_action: bool
    """`True` if the slot contains a spell, item, or macro; `False` if empty.

    Check `state.action_bar_valid` first to tell an invalid bar mapping apart
    from eight genuinely empty slots.
    """
    cd_state: CdState | None
    """Cooldown state: `"ready"`, `"gcd"`, `"cooling"`, or `None` if empty or unavailable."""
    usable: bool | None
    """Whether WoW reports the action as usable right now, or `None` if empty/unknown."""
    lacking_resource: bool | None
    """`True` if unusable due to missing mana/rage/focus/energy, or `None` if empty/unknown."""
    range_state: RangeState
    """Range check vs. current target: `"in_range"`, `"out_of_range"`, `"none"`, or `"unknown"`."""
    procced: bool
    """`True` if WoW's spell activation glow overlay is active on this slot."""
    is_current: bool
    """`True` if the action is queued or actively toggling (e.g. Auto Attack / Shoot)."""
    is_interrupt: bool
    """`True` if the addon tagged this slot as an interrupt ability."""

    @property
    def ready(self) -> bool:
        """`True` when `cd_state == "ready"` and `usable is True`.

        Does not check `range_state` or whether the current target is appropriate.
        """
        return self.cd_state == "ready" and self.usable is True


@dataclass(frozen=True, slots=True)
class Plate:
    """One visible on-screen nameplate (up to 10 transmitted per frame).

    Screen coordinates and `name` are attached by `StateBridgeWorker` when matching
    markers and rotating names are seen.
    """

    size: tuple[int, int] | None
    """Nameplate frame size `(width, height)` in pixels, or `None` if unavailable."""
    level: int | None
    """Unit level, or `None` for skull/`"??"` bosses or unreadable level."""
    reaction: Reaction | None
    """Reaction toward player: `"hostile"`, `"neutral"`, `"friendly"`, or `None` if unknown."""
    attackable: bool
    """`True` if WoW allows attacking this unit (`UnitCanAttack`)."""
    dead: bool
    """`True` if the unit is dead."""
    in_combat: bool
    """`True` if the unit is currently in combat."""
    player: bool
    """`True` if the unit is a player character."""
    guid: str | None
    """6-char hex 24-bit GUID hash for matching `target.guid`, or `None` if unavailable.

    Hash values are compact hints for matching frames, not full unique WoW GUIDs.
    """
    box: tuple[int, int, int, int] | None = None
    """On-screen bounding box `(x, y, w, h)` in pixels, or `None` if marker not found."""
    screen_x: float | None = None
    """Normalized horizontal position: `-1.0` (left), `0.0` (center), `+1.0` (right), or `None`."""
    screen_y: float | None = None
    """Normalized vertical position: `0.0` (top) to `1.0` (bottom), or `None` if unplaced."""
    name: str | None = None
    """Unit name from the SDK's rotating GUID-to-name cache, or `None` if not yet seen.

    Limited to 33 UTF-8 bytes (may be fewer characters for accented text). On WoW: Forever,
    player names include the surname when exposed by `UnitName`.
    """
    tapped: bool = False
    """`True` if another player/group already owns the kill/loot tag."""
    classification: str | None = None
    """Unit rank (`"normal"`, `"elite"`, `"rare"`, `"rareelite"`, `"worldboss"`, `"trivial"`, `"minus"`), or `None`."""
    targets_me: bool | None = None
    """`True` if this unit is targeting/threatening the player, `False` if not, or `None` if unknown."""


@dataclass(frozen=True, slots=True)
class PlayerState:
    """Observed state of your own character.

    Percentages are fractions from `0.0` to `1.0` (not `0` to `100`).
    Positions use `(world_x=north, world_y=west)` in yards.
    """

    health_pct: float | None
    """Fraction from `0.0` to `1.0` (`0.75` = 75% HP), decoded from a 500 px bar.

    `None` means the bar could not be read (hidden or occluded), NOT zero health.
    Always check `is not None`.
    """
    health_max: int | None
    """Maximum health in HP, or `None` if unavailable/secret (e.g. restricted contexts)."""
    power_pct: float | None
    """Fraction from `0.0` to `1.0` (`0.5` = 50% power), decoded from a 500 px bar.

    `None` means unavailable, NOT empty power.
    """
    power_max: int | None
    """Maximum mana/rage/focus/energy, or `None` if unavailable/0."""
    power_type: int
    """WoW `Enum.PowerType`: `0`=Mana, `1`=Rage, `2`=Focus, `3`=Energy."""
    combo_points: int
    """Current combo points (`0`..`15` bit width; typically `0`..`5` in game)."""
    level: int
    """Player character level (`0`..`255`)."""
    xp: int
    """Current experience points toward the next level."""
    xp_max: int
    """Experience points required for the next level."""
    money: int
    """Total money owned, in **copper** (`100` = 1 silver, `10_000` = 1 gold)."""
    bag_free: int
    """Number of free inventory slots across bags."""
    in_combat: bool
    """`True` while the player is flagged in combat."""
    dead: bool
    """`True` while dead at your corpse before releasing spirit."""
    ghost: bool
    """`True` while running back as a ghost/wisp."""
    casting: bool
    """`True` while the player is casting or channeling."""
    resting: bool
    """`True` while in a rested area (inn or capital city)."""
    mounted: bool
    """`True` while mounted."""
    merchant_open: bool
    """`True` while a vendor/merchant window is open."""
    gossip_open: bool
    """`True` while an NPC gossip dialog is open."""
    loot_open: bool
    """`True` while the loot window is open."""
    popup_shown: bool | None
    """`True` if a `StaticPopup1` dialog is shown, `False` if hidden, `None` if unknown."""
    durability_pct: float | None
    """Lowest equipped item durability as a fraction `0.0`..`1.0`, or `None` if unknown."""
    shapeshift_form: int
    """Current shapeshift/stance index (`0` = humanoid/default)."""
    bonus_bar_offset: int
    """Active bonus bar offset (e.g. stealth/stance/form paging).

    Check `state.bonus_offset_known` to distinguish real `0` from unknown.
    """
    map_id: int | None
    """Current zone `uiMapID`, or `None` if unavailable."""
    map_x: float | None
    """Normalized zone map X coordinate `0.0` (west) .. `1.0` (east), or `None`."""
    map_y: float | None
    """Normalized zone map Y coordinate `0.0` (north) .. `1.0` (south), or `None`."""
    world_x: float | None
    """World coordinate in yards **north** (`+` north, `-` south), or `None`."""
    world_y: float | None
    """World coordinate in yards **west** (`+` west, `-` east), or `None`."""
    facing: float | None
    """Character facing in **radians** CCW from north (`0` to `2*pi`), or `None`.

    `0` = north, `pi/2` = west, `pi` = south, `3*pi/2` = east.
    """
    error: str | None
    """Most recent UI error kind: `"facing"`, `"range"`, `"sight"`, `"too_close"`, `"other"`, or `None`."""
    error_seq: int
    """Wrapping 4-bit counter (`0`..`15`). Compare `!= last_error_seq` to detect a new error."""

    @property
    def pos(self) -> Point | None:
        """`(world_x, world_y)` tuple in yards `(north, west)`, or `None` if either is missing."""
        return None if (self.world_x is None or self.world_y is None) else (self.world_x, self.world_y)


@dataclass(frozen=True, slots=True)
class TargetState:
    """Observed state of the player's currently selected target.

    When `exists` is `False`, all other target fields are `None`. Use `is not None`
    (or `is True` / `is False`) on tri-state `bool | None` fields so unknown is never
    mistaken for `False`.
    """

    exists: bool
    """`True` if a target is currently selected."""
    name: str | None
    """Target name, or `None` if no target or unreadable.

    Encoded in **33 UTF-8 bytes**, which can be fewer than 33 characters for
    accented/non-ASCII text. On WoW: Forever, `StateBridgeSDK` joins the player's
    surname returned as the second result of `UnitName`.
    """
    guid: str | None
    """6-char hex 24-bit GUID hash for matching plates, or `None` if unavailable.

    Compact hint only — not a full collision-free WoW GUID.
    """
    npc_id: int | None
    """Numeric creature/NPC ID from the GUID, or `None` for players/no target/unknown."""
    level: int | None
    """Target level, or `None` if skull/`"??"` boss, no target, or unknown."""
    health_pct: float | None
    """Fraction from `0.0` to `1.0` (`0.75` = 75% health).

    `None` means the reading is unavailable (no target or unreadable bar).
    Use `is not None` so `0.0` health still counts as a reading.
    """
    dead: bool | None
    """`True` if dead, `False` if alive, or `None` if no target/unknown."""
    attackable: bool | None
    """`True` if attackable (`UnitCanAttack`), `False` if not, or `None` if no target/unknown."""
    tapped: bool | None
    """`True` if tapped by another player, `False` if available, or `None` if unknown."""
    has_mana: bool | None
    """`True` if target has a mana pool, `False` if not, or `None` if unknown."""
    casting: bool | None
    """`True` if target is casting/channeling, `False` if not, or `None` if unknown."""
    attacking_me: bool | None
    """`True` if target is targeting/threatening the player, `False` if not, or `None` if unknown."""
    classification: str | None
    """Rank: `"normal"`, `"elite"`, `"rare"`, `"rareelite"`, `"worldboss"`, `"trivial"`, `"minus"`, or `None`."""
    lootable: bool | None
    """`True` if corpse holds loot for you, `False` if not, or `None` if unknown."""
    in_loot_range: bool | None
    """`True` if close enough to loot, `False` if too far, or `None` if unknown."""
    skinnable: bool | None
    """`True` if corpse is skinnable, `False` if not, or `None` if unknown."""
    screen_x: float | None = None
    """Horizontal nameplate position `-1.0` (left) .. `0.0` (center) .. `+1.0` (right), or `None`."""
    screen_y: float | None = None
    """Vertical nameplate position `0.0` (top) .. `1.0` (bottom), or `None`."""


@dataclass(frozen=True, slots=True)
class MotionState:
    """Player movement and stealth states plus fall tracking."""

    swimming: bool | None
    """`True` while swimming, `False` if not, or `None` if unknown."""
    falling: bool | None
    """`True` while airborne/falling, `False` if grounded, or `None` if unknown."""
    submerged: bool | None
    """`True` while underwater (breath bar active), `False` if not, or `None` if unknown."""
    stealthed: bool | None
    """`True` while stealthed, `False` if visible, or `None` if unknown."""
    falls_seq: int
    """Wrapping 4-bit counter (`0`..`15`) incremented when a fall completes."""
    last_fall_s: float
    """Duration of the most recent fall in seconds, quantized to 0.25 s steps (max 3.75 s)."""


@dataclass(frozen=True, slots=True)
class CombatEvents:
    """Wrapping sequence counters and combat telemetry reported by the addon.

    Save the previous `*_seq` value and compare `!=` to detect new events once.
    Initialize your saved value from the first snapshot so startup does not
    look like a burst of fake events.
    """

    kills_seq: int
    """Wrapping 4-bit kill counter (`0`..`15`)."""
    target_deaths_seq: int
    """Wrapping 4-bit counter (`0`..`15`) for target deaths."""
    swinging: bool | None
    """`True` if auto-attack swing is active, `False` if not, or `None` if unknown."""
    breath_s: float | None
    """Estimated remaining underwater breath in seconds (2 s steps), or `None` if not submerged."""
    casts_ok_seq: int
    """Wrapping 4-bit counter (`0`..`15`) for successful player casts."""
    casts_failed_seq: int
    """Wrapping 4-bit counter (`0`..`15`) for failed player casts."""
    strikes_seq: int
    """Wrapping 6-bit counter (`0`..`63`) for outgoing strikes."""
    strike_outcome: str | None
    """Outcome of latest strike: `"landed"`, `"missed"`, `"dodged"`, `"parried"`, `"blocked"`,
    `"resisted"`, `"immune"`, or `None`."""
    strike_crit: bool
    """`True` if the latest strike was a critical hit."""
    incoming_hits_seq: int
    """Wrapping 6-bit counter (`0`..`63`) for incoming hits taken by the player."""
    incoming_nature_seq: int
    """Wrapping 6-bit counter (`0`..`63`) for incoming nature hits taken by the player."""


@dataclass(frozen=True, slots=True)
class LeaderTarget:
    """Observed state of the paired party member's target.

    These are passive observations only — reading a leader's target never
    selects it or authorizes attacking it.
    """

    guid: str | None
    """6-char hex 24-bit GUID hash of the leader's target, or `None` if unavailable."""
    health_pct: float | None
    """Fraction from `0.0` to `1.0` (`0.5` = 50% HP), or `None` if unreadable."""
    attackable: bool | None
    """`True` if attackable, `False` if not, or `None` if unknown."""
    dead: bool | None
    """`True` if dead, `False` if alive, or `None` if unknown."""
    ghost: bool | None
    """`True` if ghost, `False` if not, or `None` if unknown."""
    in_combat: bool | None
    """`True` if in combat, `False` if not, or `None` if unknown."""
    player: bool | None
    """`True` if a player character, `False` if NPC, or `None` if unknown."""
    tapped: bool | None
    """`True` if tapped by another player/group, `False` if not, or `None` if unknown."""


@dataclass(frozen=True, slots=True)
class LeaderState:
    """Observed state of the paired party member (leader or first member fallback).

    Party membership and leader status are observations only — your code decides
    who is allowed to issue orders.
    """

    source: Literal["party_leader", "first_party_member"]
    """How the paired unit was chosen: `"party_leader"` or `"first_party_member"` fallback."""
    party_index: int
    """Party unit index (`1`..`4`, corresponding to `"party1"`..`"party4"`)."""
    guid: str | None
    """6-char hex 24-bit GUID hash of the paired member, or `None` if unavailable."""
    dead: bool | None
    """`True` if dead, `False` if alive, or `None` if unknown."""
    ghost: bool | None
    """`True` if ghost, `False` if not, or `None` if unknown."""
    in_combat: bool | None
    """`True` if in combat, `False` if not, or `None` if unknown."""
    health_pct: float | None
    """Fraction from `0.0` to `1.0` (`0.75` = 75% HP), or `None` if unreadable."""
    target_exists: bool | None
    """`True` if the paired member has a target selected, `False` if not, or `None` if unknown."""
    target: LeaderTarget | None
    """Details about the paired member's target when `target_exists` is `True`, else `None`."""


@dataclass(frozen=True, slots=True)
class GameState:
    """Immutable wire 2 observation snapshot returned by `bot.state()`.

    Saving a `GameState` keeps its values frozen even as newer frames arrive.
    Call `bot.state()` again for newer readings, or `state.is_fresh(...)` after
    a delay to verify your saved copy is still recent.
    """

    t_mono_ns: int
    """Monotonic capture/decode timestamp in nanoseconds (matches `bot.clock.mono_ns()`)."""
    frame_id: int
    """Monotonically increasing capture frame number (distinct from addon `counter`)."""
    counter: int
    """24-bit wrapping render counter written by `StateBridgeSDK` on each update."""
    player: PlayerState
    """Your character's health, power, position, facing, bags, UI flags, and errors."""
    target: TargetState
    """Currently selected target (`target.exists` is `False` when nothing is targeted)."""
    motion: MotionState
    """Swimming, falling, submerged, stealth, and fall duration."""
    events: CombatEvents
    """Wrapping sequence counters for kills, casts, strikes, and incoming hits."""
    action_slots: tuple[ActionSlot, ...]
    """Tuple of 8 watched action bar slots. Prefer `state.slot(1)`..`state.slot(8)` for 1-based lookup."""
    plates: tuple[Plate, ...]
    """Up to 10 visible on-screen nameplates."""
    plates_total: int
    """Total number of visible nameplates reported by WoW (can be greater than `len(plates)`)."""
    plate_name: tuple[str, str] | None
    """Currently rotating `(guid_hash, name)` pair from the addon, or `None`."""

    session: int = 1
    """Non-zero 24-bit addon session ID; changes when the WoW UI reloads."""
    chat_edit_open: bool | None = None
    """`True` if a WoW chat edit box is open, `False` if closed, or `None` if unknown.

    Live input refuses to arm or press keys when `True` or `None` (except during
    the paste/submit steps of `send_party()`).
    """
    action_page: int | None = None
    """Current action bar page reported by the addon, or `None` if unknown."""
    bonus_offset_known: bool = False
    """`True` when `player.bonus_bar_offset` was read reliably from the addon."""
    action_bar_valid: bool = False
    """`True` when `action_slots` reflect a valid decoded bar mapping (not just fallback zeros)."""
    leader_sample_valid: bool = False
    """`True` when the wire 2 leader group decoded cleanly this frame."""
    leader_source: Literal["absent", "party_leader", "first_party_member", "ambiguous"] | None = None
    """Party pairing status: `"party_leader"`, `"first_party_member"`, `"absent"`, `"ambiguous"`, or `None`."""
    roster_generation: int | None = None
    """Wrapping 8-bit party roster generation (`0`..`255`); increments on party composition changes."""
    leader: LeaderState | None = None
    """Paired party member snapshot when `leader_source` is `"party_leader"` or `"first_party_member"`, else `None`."""
    chat_transport_valid: bool = False
    """`True` when the wire 2 party-chat transport cells decoded validly this frame."""

    def age_ms(self, now_ns: int) -> float:
        """Return how old this snapshot is in milliseconds (`(now_ns - t_mono_ns) / 1e6`).

        Pass `bot.clock.mono_ns()` as `now_ns`. A negative value means `now_ns`
        is earlier than this snapshot's timestamp.
        """
        return (now_ns - self.t_mono_ns) / 1e6

    def is_fresh(self, now_ns: int, max_age_ms: float = 1500.0) -> bool:
        """Check whether this saved snapshot is between `0` and `max_age_ms` ms old.

        `bot.state()` already runs this check with the default 1,500 ms limit.
        Call `is_fresh()` after a delay or when you want a stricter limit:

        ```python
        if state.is_fresh(bot.clock.mono_ns(), max_age_ms=200):
            print("Fresh within 200 ms!")
        ```
        """
        return 0 <= self.age_ms(now_ns) <= max_age_ms

    def slot(self, index: int) -> ActionSlot:
        """Return the action bar slot for 1-based `index` (`state.slot(1)` .. `state.slot(8)`).

        Raises `IndexError` if `index` is outside `1..len(self.action_slots)`.
        """
        if not 1 <= index <= len(self.action_slots):
            raise IndexError(f"slot index {index} out of range 1..{len(self.action_slots)}")
        return self.action_slots[index - 1]
