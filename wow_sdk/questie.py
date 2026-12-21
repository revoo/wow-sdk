"""Local read-only QuestieDB Forever baked records. No addon code is executed."""

import base64
import os
import re
from collections import defaultdict
from dataclasses import dataclass
from pathlib import Path
from typing import Any

import cbor2

_DEFAULT = Path(os.environ.get("ProgramFiles(x86)", "C:/Program Files (x86)")) / (
    "World of Warcraft/_forever_/Interface/AddOns/QuestieDB/QuestieDB_Forever.toc"
)
_FIELD = re.compile(rb"## X-(Quest|Npc|Object|Item)-(\d+)-(S|\d+)(?:-(\d+))?: (\S+)")
Ids = tuple[int, ...]


@dataclass(frozen=True, slots=True)
class Reference:
    """An entity associated with a quest. IDs only make sense within their kind."""

    kind: str
    id: int


@dataclass(frozen=True, slots=True)
class Quest:
    """Static quest definition. Objective links are grouped by kind, not live counter order."""

    id: int
    title: str
    description: str
    """Objective instructions from QuestieDB, not the full NPC narrative."""
    level: int | None
    required_level: int | None
    required_races: int | None
    """Raw race mask. Do not infer current eligibility from this alone."""
    required_classes: int | None
    starts_at: tuple[Reference, ...]
    turn_in: tuple[Reference, ...]
    objectives: tuple[Reference, ...]
    requires_all: Ids
    requires_any: Ids
    children: Ids
    next_quest: int | None
    exclusive_to: Ids


@dataclass(frozen=True, slots=True)
class Spawn:
    """Questie AreaTable ID and percentage coordinates. These are not world yards or UI map IDs."""

    area_id: int
    x: float
    y: float


@dataclass(frozen=True, slots=True)
class Entity:
    """NPC or world object. A database link does not prove availability or kill credit."""

    id: int
    name: str
    spawns: tuple[Spawn, ...]
    starts_quests: Ids
    ends_quests: Ids
    objective_for: Ids
    faction_id: int | None


@dataclass(frozen=True, slots=True)
class Item:
    """Known sources by ID. Empty lists mean no recorded sources of that type."""

    id: int
    name: str
    npc_drops: Ids
    object_drops: Ids
    item_drops: Ids
    vendors: Ids
    objective_for: Ids


def _text(value: Any) -> str:
    return value.decode("utf8", "replace") if isinstance(value, bytes) else str(value)


def _group(groups: Any, index: int) -> Any:
    if isinstance(groups, dict):
        return groups.get(index) or ()
    return groups[index - 1] or () if len(groups) >= index else ()


def _refs(groups: Any, *, objectives: bool = False) -> tuple[Reference, ...]:
    refs = []
    kinds = ("npc", "object", "item", "reputation", "kill_credit", "spell")
    for i, kind in enumerate(kinds if objectives else kinds[:3], 1):
        rows = _group(groups, i)
        if i == 4 and rows:
            refs.append(Reference(kind, rows[0]))
            continue
        for row in rows:
            ids = row[0] if objectives else row
            for value in ids if isinstance(ids, list) else (ids,):
                if isinstance(value, int):
                    refs.append(Reference(kind, value))
    return tuple(refs)


class QuestieDB:
    """Open the installed Forever TOC once, even with WoW closed.

    Pass a path to QuestieDB_Forever.toc for a custom installation.
    Example: db = QuestieDB(), then db.quest(7). Missing records return None.
    These are baked records without runtime Lua patches or localization overlays.
    """

    def __init__(self, path: str | Path = _DEFAULT) -> None:
        self.path = Path(path)
        fields: dict[tuple[str, int], dict[str, bytes]] = defaultdict(dict)
        headers = {}
        with self.path.open("rb") as source:
            for line in source:
                if match := _FIELD.match(line):
                    entity, number, field, part, payload = match.groups()
                    key = field.decode() + ("-" + part.decode() if part else "")
                    fields[entity.decode(), int(number)][key] = payload
                elif line.startswith(b"## ") and b": " in line and len(line) < 150:
                    label, value = line[3:].rstrip(b"\r\n").split(b": ", 1)
                    if label in (b"Version", b"X-Flavor", b"X-Mode", b"X-Contract-Version", b"X-BUILD-COMMIT"):
                        headers[label] = value.decode()
        if (headers.get(b"X-Flavor"), headers.get(b"X-Mode"), headers.get(b"X-Contract-Version")) != (
            "Forever", "baked", "6"
        ) or not fields:
            raise ValueError("Expected QuestieDB Forever baked contract 6")
        self.version = headers.get(b"Version", "unknown")
        self.build = headers.get(b"X-BUILD-COMMIT", "unknown")
        self._fields = fields
        self._objectives: dict[Reference, list[int]] = defaultdict(list)
        for kind, qid in fields:
            if kind == "Quest":
                for ref in set(_refs(self._field(fields[kind, qid], "10") or (), objectives=True)):
                    self._objectives[ref].append(qid)

    @staticmethod
    def _field(fields: dict[str, bytes], key: str) -> Any:
        payload = fields.get(key)
        if not payload:
            return None
        if payload.startswith(b"~"):
            count = int(payload.strip(b"~"))
            try:
                payload = b"".join(fields[f"{key}-{i}"] for i in range(1, count + 1))
            except KeyError as exc:
                raise ValueError("Incomplete QuestieDB metadata") from exc
        return cbor2.loads(base64.b64decode(payload, validate=True))

    def _row(self, kind: str, number: int, *columns: int) -> dict[int, Any] | None:
        if not (fields := self._fields.get((kind, number))):
            return None
        row = self._field(fields, "S") or {}
        if isinstance(row, list):
            row = {i: value for i, value in enumerate(row, 1) if value is not None}
        if 1 not in row:
            return None
        for i in columns:
            if str(i) in fields:
                row[i] = self._field(fields, str(i))
        return row

    def quest(self, quest_id: int) -> Quest | None:
        """Look up title, requirements, entity links and turn-ins by quest ID."""
        r = self._row("Quest", quest_id, 2, 3, 8, 10, 12, 13, 14, 16)
        if not r:
            return None
        return Quest(quest_id, _text(r[1]), "\n".join(map(_text, r.get(8, ()))), r.get(5), r.get(4),
                     r.get(6), r.get(7), _refs(r.get(2, ())), _refs(r.get(3, ())),
                     _refs(r.get(10, ()), objectives=True), tuple(r.get(12, ())), tuple(r.get(13, ())),
                     tuple(r.get(14, ())), r.get(22), tuple(r.get(16, ())))

    def _entity(self, kind: str, number: int, start: int, end: int, pos: int, faction: int) -> Entity | None:
        r = self._row(kind, number, start, end, pos)
        if not r:
            return None
        locations = r.get(pos, {})
        areas = locations.items() if isinstance(locations, dict) else enumerate(locations, 1)
        spawns = tuple(Spawn(zone, xy[0], xy[1]) for zone, points in areas for xy in points or ())
        return Entity(number, _text(r[1]), spawns, tuple(r.get(start, ())), tuple(r.get(end, ())),
                      tuple(self._objectives.get(Reference(kind.lower(), number), ())), r.get(faction))

    def npc(self, npc_id: int) -> Entity | None:
        """Look up an NPC by state.target.npc_id, including spawns and direct quest links."""
        return self._entity("Npc", npc_id, 10, 11, 7, 12)

    def object(self, object_id: int) -> Entity | None:
        """Look up a world object by ID, including spawns and quest links."""
        return self._entity("Object", object_id, 2, 3, 4, 6)

    def item(self, item_id: int) -> Item | None:
        """Look up item sources by ID. Use db.npc(id) to resolve a drop source."""
        r = self._row("Item", item_id, 2, 3, 4, 14)
        if not r:
            return None
        return Item(item_id, _text(r[1]), tuple(r.get(2, ())), tuple(r.get(3, ())), tuple(r.get(4, ())),
                    tuple(r.get(14, ())), tuple(self._objectives.get(Reference("item", item_id), ())))
