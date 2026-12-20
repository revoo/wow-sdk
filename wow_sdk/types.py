"""Strongly-typed frozen state dataclasses for wow-sdk."""

from __future__ import annotations

from dataclasses import dataclass
from typing import Literal

Point = tuple[float, float]  # (world_x = yards north, world_y = yards west)
Reaction = Literal["hostile", "neutral", "friendly"]
CdState = Literal["ready", "gcd", "cooling"]
RangeState = Literal["none", "in_range", "out_of_range", "unknown"]


@dataclass(frozen=True, slots=True)
class ActionSlot:
    slot: int  # 1..8
    has_action: bool
    cd_state: CdState | None  # None if unanswered/secret
    usable: bool | None
    lacking_resource: bool | None
    range_state: RangeState
    procced: bool
    is_current: bool
    is_interrupt: bool

    @property
    def ready(self) -> bool:
        return self.cd_state == "ready" and self.usable is True


@dataclass(frozen=True, slots=True)
class Plate:
    size: tuple[int, int] | None  # (w, h) px
    level: int | None  # None for "??"
    reaction: Reaction | None
    attackable: bool
    dead: bool
    in_combat: bool
    player: bool
    guid: str | None  # 6-char hex guid_hash
    box: tuple[int, int, int, int] | None = None  # (x, y, w, h) px on screen
    screen_x: float | None = None  # normalized -1 (left) .. 0 (center) .. +1 (right)
    screen_y: float | None = None  # normalized 0 (top) .. 1 (bottom)
    name: str | None = None  # hydrated from GUID->name cache
    tapped: bool = False
    classification: str | None = None
    targets_me: bool | None = None


@dataclass(frozen=True, slots=True)
class PlayerState:
    health_pct: float | None  # 0.0..1.0 from 500 px bar
    health_max: int | None
    power_pct: float | None  # 0.0..1.0 from 500 px bar
    power_max: int | None
    power_type: int  # Enum.PowerType (0=Mana, 1=Rage, 2=Focus, 3=Energy)
    combo_points: int
    level: int
    xp: int
    xp_max: int
    money: int  # copper
    bag_free: int
    in_combat: bool
    dead: bool
    ghost: bool
    casting: bool
    resting: bool
    mounted: bool
    merchant_open: bool
    gossip_open: bool
    loot_open: bool
    popup_shown: bool | None
    durability_pct: float | None  # 0.0..1.0
    shapeshift_form: int
    bonus_bar_offset: int
    map_id: int | None
    map_x: float | None
    map_y: float | None
    world_x: float | None  # yards north
    world_y: float | None  # yards west
    facing: float | None  # radians CCW from north (0..2pi)
    error: str | None  # "facing" | "range" | "sight" | "too_close" | "other"
    error_seq: int

    @property
    def pos(self) -> Point | None:
        return None if (self.world_x is None or self.world_y is None) else (self.world_x, self.world_y)


@dataclass(frozen=True, slots=True)
class TargetState:
    exists: bool
    name: str | None
    guid: str | None  # 6-char hex hash
    npc_id: int | None
    level: int | None
    health_pct: float | None  # 0.0..1.0 from 500 px bar
    dead: bool | None
    attackable: bool | None
    tapped: bool | None
    has_mana: bool | None
    casting: bool | None
    attacking_me: bool | None
    classification: str | None
    lootable: bool | None
    in_loot_range: bool | None
    skinnable: bool | None
    screen_x: float | None = None  # matched from plates by target.guid
    screen_y: float | None = None


@dataclass(frozen=True, slots=True)
class MotionState:
    swimming: bool | None
    falling: bool | None
    submerged: bool | None
    stealthed: bool | None
    falls_seq: int
    last_fall_s: float


@dataclass(frozen=True, slots=True)
class CombatEvents:
    kills_seq: int
    target_deaths_seq: int
    swinging: bool | None
    breath_s: float | None
    casts_ok_seq: int
    casts_failed_seq: int
    strikes_seq: int
    strike_outcome: str | None
    strike_crit: bool
    incoming_hits_seq: int
    incoming_nature_seq: int


@dataclass(frozen=True, slots=True)
class LeaderTarget:
    guid: str | None
    health_pct: float | None
    attackable: bool | None
    dead: bool | None
    ghost: bool | None
    in_combat: bool | None
    player: bool | None
    tapped: bool | None


@dataclass(frozen=True, slots=True)
class LeaderState:
    source: Literal["party_leader", "first_party_member"]
    party_index: int
    guid: str | None
    dead: bool | None
    ghost: bool | None
    in_combat: bool | None
    health_pct: float | None
    target_exists: bool | None
    target: LeaderTarget | None


@dataclass(frozen=True, slots=True)
class GameState:
    t_mono_ns: int  # QPC capture/decode timestamp
    frame_id: int
    counter: int
    player: PlayerState
    target: TargetState
    motion: MotionState
    events: CombatEvents
    action_slots: tuple[ActionSlot, ...]  # length 8
    plates: tuple[Plate, ...]
    plates_total: int
    plate_name: tuple[str, str] | None

    session: int = 1
    chat_edit_open: bool | None = None
    action_page: int | None = None
    bonus_offset_known: bool = False
    action_bar_valid: bool = False
    leader_sample_valid: bool = False
    leader_source: Literal["absent", "party_leader", "first_party_member", "ambiguous"] | None = None
    roster_generation: int | None = None
    leader: LeaderState | None = None
    chat_transport_valid: bool = False

    def age_ms(self, now_ns: int) -> float:
        return (now_ns - self.t_mono_ns) / 1e6

    def is_fresh(self, now_ns: int, max_age_ms: float = 1500.0) -> bool:
        return 0 <= self.age_ms(now_ns) <= max_age_ms

    def slot(self, index: int) -> ActionSlot:
        """1-indexed shortcut: state.slot(1) .. state.slot(8)."""
        if not 1 <= index <= len(self.action_slots):
            raise IndexError(f"slot index {index} out of range 1..{len(self.action_slots)}")
        return self.action_slots[index - 1]
