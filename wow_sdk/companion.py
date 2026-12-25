"""Optional observations for a two-player party, decoded from wire cells 131..276.

`state.companion` is `None` whenever the installed addon is older, the block is
damaged or it was not painted this frame. The rest of `GameState` stays valid.
Inside it, `None` always means "the client did not tell us", never zero or false.
"""

from __future__ import annotations

from dataclasses import dataclass, replace
from typing import Literal

CELLS, MAGIC = 146, 0x434D02
FULL24, WORLD_SCALE = 0xFFFFFF, 16

SPELLS: tuple[str, ...] = (
    "Wrath", "Moonfire", "Healing Touch", "Rejuvenation", "Regrowth", "Mark of the Wild", "Thorns", "Rebirth",
    "Cure Poison", "Remove Curse", "Entangling Roots", "Innervate", "Faerie Fire", "Starfire", "Barkskin",
    "Hibernate", "Tranquility", "Hurricane", "Bear Form", "Aquatic Form", "Travel Form", "Cat Form",
    "Abolish Poison", "Dire Bear Form",
)
"""Spells the addon watches by name. The order is part of the wire."""

Instance = Literal["none", "party", "raid", "pvp", "other"]
Popup = Literal["none", "death", "recover_corpse", "resurrect", "other"]
Stage = Literal["closed", "gossip", "greeting", "detail", "progress", "complete"]
INSTANCES: tuple[Instance | None, ...] = (None, "none", "party", "raid", "pvp", "other", None, None)
POPUPS: tuple[Popup | None, ...] = (None, "none", "death", "recover_corpse", "resurrect", "other", None, None)
STAGES: tuple[Stage | None, ...] = (None, "closed", "gossip", "greeting", "detail", "progress", "complete", None)
RANKS = (None, "normal", "elite", "rare", "rareelite", "worldboss", "trivial", "minus")
REACTIONS: tuple[Literal["hostile", "neutral", "friendly"] | None, ...] = (None, "hostile", "neutral", "friendly")
COOLDOWNS: tuple[Literal["ready", "gcd", "cooling"] | None, ...] = (None, "ready", "gcd", "cooling")


@dataclass(frozen=True, slots=True)
class Spell:
    """What WoW reports about one watched spell. This never says whether casting it is wise."""

    name: str
    known: bool | None = None
    """Whether the spell is in your spellbook."""
    usable: bool | None = None
    lacking_mana: bool | None = None
    cd_state: Literal["ready", "gcd", "cooling"] | None = None
    target_in_range: bool | None = None
    """Range to your target. `None` without a target or when the client gives no answer."""
    partner_in_range: bool | None = None
    """Range to `party1`."""
    cost: int | None = None
    """Mana cost, when readable."""

    @property
    def ready(self) -> bool:
        """`True` when known, usable and off cooldown. Range is separate."""
        return self.known is True and self.usable is True and self.cd_state == "ready"


@dataclass(frozen=True, slots=True)
class Auras:
    """Selected buffs and debuffs. Readable only outside combat."""

    mark: bool = False
    thorns: bool = False
    rejuvenation: bool = False
    regrowth: bool = False
    drinking: bool = False
    eating: bool = False
    poisoned: bool = False
    cursed: bool = False


@dataclass(frozen=True, slots=True)
class Partner:
    """`party1`, their position and what they have selected."""

    name: str | None = None
    level: int | None = None
    class_id: int | None = None
    race_id: int | None = None
    connected: bool | None = None
    visible: bool | None = None
    in_range: bool | None = None
    """The client's own group range check, about 40 yards."""
    pos: tuple[float, float] | None = None
    """World position in yards (north, west), the same space as `player.pos`."""
    pos_source: Literal["unit", "map"] | None = None
    """`"unit"` is exact. `"map"` is converted from the zone map and slightly coarser."""
    map_id: int | None = None
    auras: Auras | None = None
    target_name: str | None = None
    target_npc_id: int | None = None
    target_level: int | None = None
    target_reaction: Literal["hostile", "neutral", "friendly"] | None = None
    """How the target feels about you."""
    target_rank: str | None = None


@dataclass(frozen=True, slots=True)
class QuestOffer:
    """One quest listed in the open NPC window."""

    id: int
    title: str | None = None
    turn_in: bool = False
    """`True` for a quest already in your log, listed here so it can be handed in."""
    complete: bool = False
    """Whether the window marks that quest as finished."""


@dataclass(frozen=True, slots=True)
class Reward:
    """One item you may choose on a quest's completion page."""

    name: str
    item_class: int
    """WoW item class. Armor is 4, weapons are 2."""
    item_subclass: int
    """For armor: 1 cloth, 2 leather, 3 mail, 4 plate."""
    usable: bool
    quality: int
    level: int
    """Item level, or `0` while unknown."""
    price: int
    """Vendor price in copper, or `0` while unknown."""


@dataclass(frozen=True, slots=True)
class Dialog:
    """The open NPC or quest window."""

    stage: Stage | None = None
    npc_guid: str | None = None
    """24-bit hash, comparable with `target.guid`."""
    quest_id: int | None = None
    """The quest on a detail, progress or completion page."""
    title: str | None = None
    offer_count: int = 0
    offers: tuple[QuestOffer, ...] | None = None
    """Every offered quest in window order, or `None` until all pages arrived."""
    cursor: int = 0
    """The 1-based offer the addon's open button will pick. `0` without offers."""
    from_partner: bool | None = None
    """Whether `party1` shared this quest."""
    is_partner_target: bool | None = None
    """Whether this NPC is what `party1` has selected."""
    completable: bool | None = None
    """On a progress page, whether the quest can be handed in now."""
    costs_money: bool = False
    """Whether handing it in takes money from you."""
    reward_count: int = 0
    rewards: tuple[Reward, ...] | None = None
    """Reward choices in window order, `()` when there is nothing to choose, `None` until every item is known."""
    reward_cursor: int = 0
    """The 1-based reward the addon would take."""


@dataclass(frozen=True, slots=True)
class CastEvent:
    """Latest spell event. `seq` wraps at 256. `spell` is `None` for unwatched spells."""

    seq: int = 0
    spell: str | None = None


@dataclass(frozen=True, slots=True)
class Companion:
    """Identity, place, supplies, spells and party details for a two-player group."""

    bindings_ready: bool = False
    """Whether the addon bound its keys. `False` after logging in during combat."""
    guid: str | None = None
    name: str | None = None
    class_id: int | None = None
    """WoW class ID. Druid is 11."""
    race_id: int | None = None
    """WoW race ID. Night Elf is 4."""
    auras: Auras | None = None
    zone: str | None = None
    subzone: str | None = None
    instance: Instance | None = None
    indoors: bool | None = None
    on_taxi: bool | None = None
    hour: int | None = None
    """Realm hour, `0` to `23`."""
    popup: Popup | None = None
    auto_loot: bool | None = None
    corpse: tuple[float, float] | None = None
    drinks: int = 0
    """Usable drinks at your level. Refreshed outside combat."""
    foods: int = 0
    seeds: int = 0
    """Rebirth reagents."""
    last_ok: CastEvent = CastEvent()
    last_failed: CastEvent = CastEvent()
    partner: Partner | None = None
    dialog: Dialog = Dialog()
    spells: tuple[Spell, ...] = ()

    def spell(self, name: str) -> Spell:
        """Look up a watched spell. An unwatched name returns a `Spell` with everything unknown."""
        return next((s for s in self.spells if s.name == name), Spell(name))


def _pair(word: int, at: int) -> bool | None:
    return bool(word >> (at + 1) & 1) if word >> at & 1 else None


def _signed(word: int) -> float:
    return (word - (1 << 24) if word & 1 << 23 else word) / WORLD_SCALE


def _text(cells: tuple[int, ...]) -> str | None:
    raw = b"".join(w.to_bytes(3, "little") for w in cells).split(b"\0", 1)[0]
    # A name cut inside a character loses that character.
    return raw.decode("utf-8", errors="ignore") or None


def _guid(word: int) -> str | None:
    return f"{word:06x}" if word else None


def _auras(word: int) -> Auras | None:
    return Auras(*(bool(word >> i & 1) for i in range(1, 9))) if word & 1 else None


def _range(bits: int) -> bool | None:
    return (None, True, False, None)[bits & 3]


def _spell(name: str, w: int) -> Spell:
    known = (None, False, True, None)[w & 3]
    if not known:
        return Spell(name, known)
    readable = bool(w >> 2 & 1)
    return Spell(name, True, bool(w >> 3 & 1) if readable else None, bool(w >> 4 & 1) if readable else None,
                 COOLDOWNS[w >> 5 & 3], _range(w >> 7), _range(w >> 9), w >> 11 & 4095 if w >> 23 else None)


def _cast(word: int) -> CastEvent:
    index = word >> 8 & 255
    return CastEvent(word & 255, SPELLS[index - 1] if 0 < index <= len(SPELLS) else None)


def _partner(c: tuple[int, ...]) -> Partner | None:
    info, about = c[16], c[20]
    if not any(c[16:44]):
        return None
    return Partner(
        name=_text(c[21:32]), level=(info >> 7 & 255) or None, class_id=(info >> 15 & 31) or None,
        race_id=(about & 255) or None, connected=_pair(info, 1), visible=_pair(info, 3), in_range=_pair(info, 5),
        pos=(_signed(c[17]), _signed(c[18])) if info & 1 else None,
        pos_source=("map" if info >> 20 & 1 else "unit") if info & 1 else None,
        map_id=c[19] or None, auras=_auras(c[45]), target_name=_text(c[33:44]), target_npc_id=c[32] or None,
        target_level=(about >> 8 & 255) or None, target_reaction=REACTIONS[about >> 16 & 3],
        target_rank=RANKS[about >> 18 & 7],
    )


class CompanionReader:
    """Decode each block and collect rotating quest offers from the same window."""

    def __init__(self) -> None:
        self._key: tuple[object, ...] = ()
        self._rows: dict[int, QuestOffer] = {}
        self._names: dict[int, str] = {}

    def feed(self, cells: tuple[int, ...], counter: int) -> Companion | None:
        """Return the block's observations, or `None` when it is absent, stale or damaged."""
        if len(cells) != CELLS or cells[0] != MAGIC or cells[1] != counter:
            return None
        checksum = 0
        for value in cells[1:-1]:
            checksum = (checksum * 31 + value) & FULL24
        if checksum != cells[-1]:
            return None
        flags = cells[2]
        return Companion(
            bindings_ready=bool(flags & 1), guid=_guid(cells[3]), name=_text(cells[5:16]),
            class_id=(cells[4] & 31) or None, race_id=(cells[4] >> 5 & 255) or None, auras=_auras(cells[44]),
            zone=_text(cells[71:82]), subzone=_text(cells[82:93]), instance=INSTANCES[flags >> 5 & 7],
            indoors=_pair(flags, 1), on_taxi=_pair(flags, 3), hour=flags >> 12 & 31 if flags & 2048 else None,
            popup=POPUPS[flags >> 8 & 7], auto_loot=_pair(flags, 18),
            corpse=(_signed(cells[49]), _signed(cells[50])) if flags & 131072 else None,
            drinks=cells[46] & 255, foods=cells[46] >> 8 & 255, seeds=cells[46] >> 16,
            last_ok=_cast(cells[47]), last_failed=_cast(cells[48]), partner=_partner(cells),
            dialog=self._dialog(cells),
            spells=tuple(_spell(name, cells[93 + i]) for i, name in enumerate(SPELLS)),
        )

    def _dialog(self, c: tuple[int, ...]) -> Dialog:
        word = c[51]
        stage, count, index = STAGES[word & 7], word >> 3 & 31, word >> 13 & 31
        npc, title = _guid(c[52]), _text(c[55:71])
        key = stage, npc, count, c[53], c[117] & 15
        if key != self._key:
            self._key, self._rows, self._names = key, {}, {}
        dialog = Dialog(stage, npc, c[53] or None, None, count, None, word >> 8 & 31, _pair(word, 18), _pair(word, 20))
        if stage not in ("gossip", "greeting"):
            return self._rewards(replace(dialog, title=title), c)
        if 0 < index <= count:
            self._rows[index] = QuestOffer(c[54], title, bool(word >> 22 & 1), bool(word >> 23 & 1))
        complete = len(self._rows) == count
        return replace(dialog, offers=tuple(self._rows[i] for i in range(1, count + 1)) if complete else None)

    def _rewards(self, dialog: Dialog, c: tuple[int, ...]) -> Dialog:
        header = c[117]
        dialog = replace(dialog, costs_money=bool(header >> 15 & 1))
        if dialog.stage == "progress":
            return replace(dialog, completable=_pair(header, 4))
        if dialog.stage != "complete":
            return dialog
        count, page, name = header & 15, header >> 10 & 15, _text(c[134:145])
        if 0 < page <= count and name:
            self._names[page] = name
        rewards = None
        if header >> 14 & 1 and len(self._names) == count:
            rewards = tuple(
                Reward(self._names[i + 1], f & 31, f >> 5 & 31, bool(f >> 10 & 1), f >> 11 & 7, f >> 14 & 511,
                       c[126 + i])
                for i, f in enumerate(c[118:118 + count]))
        return replace(dialog, reward_count=count, rewards=rewards, reward_cursor=header >> 6 & 15)
