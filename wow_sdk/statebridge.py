"""StateBridge SDK v1.0 pixel-strip decoder, synthetic renderer, and background worker."""

from __future__ import annotations

import logging
import math
import threading
from dataclasses import dataclass, replace
from typing import Any, Protocol

import numpy as np

from .clock import Clock
from .slot import Latest
from .types import (
    ActionSlot,
    CdState,
    CombatEvents,
    GameState,
    MotionState,
    Plate,
    PlayerState,
    RangeState,
    Reaction,
    TargetState,
)

logger = logging.getLogger(__name__)

CELL, MARGIN, BAR_W, BAR_H, BAR_GAP = 8, 4, 500, 10, 4
BAR_PITCH = BAR_H + BAR_GAP
MARK, MARK_STRIDE, MARK_TOL = 8, 3, 3
MAX_PLATES, PLATE_CELLS, NAME_CELLS, N_CELLS = 10, 3, 11, 83
STRIP_W = N_CELLS * CELL  # 664 px
STRIP_H = CELL + 3 * BAR_PITCH  # 50 px
SEARCH_W, SEARCH_H = max(STRIP_W, BAR_W) + 160, STRIP_H + 160

ANCHORS: list[tuple[int, int, int]] = [(255, 0, 255), (255, 255, 0), (0, 128, 255)]
PROTOCOL_MAGIC = 0x534401
BAR_BG = (48, 0, 96)


@dataclass(frozen=True, slots=True)
class BarSpec:
    subject: str
    attribute: str
    fill: tuple[int, int, int]


BARS = [
    BarSpec("player", "health_pct", (0, 255, 0)), BarSpec("player", "power_pct", (255, 255, 0)),
    BarSpec("target", "health_pct", (255, 0, 0)),
]

# Cell indices (0..82)
PROTOCOL, COUNTER, FLAGS, SMALL, HEALTH_MAX, POWER_MAX = 3, 4, 5, 6, 7, 8
MAP_ID, MAP_X, MAP_Y, WORLD_X, WORLD_Y, FACING = 9, 10, 11, 12, 13, 14
XP, XP_MAX, MONEY_LO, MONEY_HI = 15, 16, 17, 18
TARGET_NAME, TARGET_GUID, TARGET_NPC_ID, TARGET_META = 19, 30, 31, 32
MOTION, EVENTS, COMBAT_IO, ACTION_BAR = 33, 34, 35, 36
PLATE_COUNT, PLATES, PLATE_NAME_GUID, PLATE_NAME = 40, 41, 71, 72

# FLAGS bits (0..23)
(
    F_COMBAT, F_TARGET, F_DEAD, F_GHOST, F_TARGET_DEAD, F_ATTACKABLE, F_MAP, F_WORLD,
    F_FACING, F_GUID, F_LOOT_KNOWN, F_LOOTABLE, F_NEAR_KNOWN, F_LOOT_NEAR, F_SKIN_KNOWN, F_SKINNABLE,
    F_TAP_KNOWN, F_TAPPED, F_PLAYER_CASTING, F_MERCHANT_OPEN, F_GOSSIP_OPEN, F_LOOT_OPEN, F_RESTING, F_MOUNTED,
) = range(24)

P_ATTACKABLE, P_DEAD, P_COMBAT, P_PLAYER, P_GUID, P_SIZE, P_TAPPED = range(10, 17)
P_CLASS, P_ATT_KNOWN, P_ATT = 17, 20, 21

ERRORS: tuple[str | None, ...] = (None, "facing", "range", "sight", "other", "too_close", None, None)
REACTIONS: tuple[Reaction | None, ...] = (None, "hostile", "neutral", "friendly")
CLASSES: tuple[str | None, ...] = (None, "normal", "elite", "rare", "rareelite", "worldboss", "trivial", "minus")
CD_STATES: tuple[CdState | None, ...] = (None, "ready", "gcd", "cooling")
RANGE_STATES: tuple[RangeState, ...] = ("none", "in_range", "out_of_range", "unknown")
STRIKE_OUTCOMES: tuple[str | None, ...] = (
    None, "landed", "missed", "dodged", "parried", "blocked", "resisted", "immune",
)
FALL_STEP_S, FULL24, WORLD_SCALE, TWO_PI = 0.25, (1 << 24) - 1, 16, 2 * math.pi


class FrameLike(Protocol):
    @property
    def frame_id(self) -> int: ...
    @property
    def t_glass_ns(self) -> int: ...
    @property
    def image(self) -> np.ndarray: ...


def guid_hash(guid: str) -> str:
    """24-bit hash of a GUID string as 6 hex digits (mirrors StateBridgeSDK.lua hash24)."""
    h = 0
    for b in guid.encode("utf-8"):
        h = (h * 31 + b) % (1 << 24)
    return f"{h:06x}"


def cell_rect(origin: tuple[int, int], index: int) -> tuple[int, int, int, int]:
    return origin[0] + index * CELL, origin[1], CELL, CELL


def bar_rect(origin: tuple[int, int], k: int) -> tuple[int, int, int, int]:
    return origin[0], origin[1] - BAR_GAP - BAR_H - k * BAR_PITCH, BAR_W, BAR_H


def marker_colour(slot: int) -> tuple[int, int, int]:
    return 40, 200, 24 + 20 * slot


def _rgb(img_bgr: np.ndarray, x: int, y: int, w: int, h: int, inset: int = 2) -> np.ndarray:
    patch = img_bgr[y + inset : y + h - inset, x + inset : x + w - inset, :3]
    return np.median(patch.reshape(-1, 3), axis=0)[::-1].astype(np.int16)


def _near(px: np.ndarray, colour: tuple[int, int, int], tol: int) -> np.ndarray:
    target = np.array(colour[::-1], dtype=np.int16)
    return (np.abs(px[..., :3].astype(np.int16) - target) <= tol).all(axis=-1)


def _word(c: np.ndarray) -> int:
    r, g, b = (int(v) for v in c)
    return r | (g << 8) | (b << 16)


def _signed(w: int) -> int:
    return w - (1 << 24) if w & (1 << 23) else w


def _pair(word: int, known: int, value: int) -> bool | None:
    return bool(word >> value & 1) if word >> known & 1 else None


def _pair_bits(v: bool | None, known: int, value: int) -> int:
    return 0 if v is None else (1 << known) | ((1 << value) if v else 0)


def _name(cells: list[int]) -> str:
    return b"".join(w.to_bytes(3, "little") for w in cells).split(b"\0", 1)[0].decode("utf-8", errors="replace")


def _name_cells(name: str) -> list[int]:
    raw = name.encode("utf-8")[: NAME_CELLS * 3].ljust(NAME_CELLS * 3, b"\0")
    return [int.from_bytes(raw[3 * i : 3 * i + 3], "little") for i in range(NAME_CELLS)]


def _plate(cells: list[int]) -> Plate:
    size, info, guid = cells
    bit = lambda i: bool(info >> i & 1)  # noqa: E731
    return Plate(
        size=(size & 0xFFF, size >> 12) if bit(P_SIZE) else None,
        level=(info & 255) or None, reaction=REACTIONS[(info >> 8) & 3],
        attackable=bit(P_ATTACKABLE), dead=bit(P_DEAD), in_combat=bit(P_COMBAT), player=bit(P_PLAYER),
        guid=f"{guid:06x}" if bit(P_GUID) else None, tapped=bit(P_TAPPED),
        classification=CLASSES[(info >> P_CLASS) & 7], targets_me=_pair(info, P_ATT_KNOWN, P_ATT),
    )


def _plate_cells(p: Plate) -> list[int]:
    info = (p.level or 0) | (REACTIONS.index(p.reaction) << 8) | (CLASSES.index(p.classification) << P_CLASS)
    bits = {P_ATTACKABLE: p.attackable, P_DEAD: p.dead, P_COMBAT: p.in_combat, P_PLAYER: p.player,
            P_GUID: p.guid is not None, P_SIZE: p.size is not None, P_TAPPED: p.tapped}
    info |= sum(1 << i for i, on in bits.items() if on) | _pair_bits(p.targets_me, P_ATT_KNOWN, P_ATT)
    size = (p.size[0] | (p.size[1] << 12)) if p.size else 0
    return [size, info, int(p.guid, 16) if p.guid else 0]


def _decode_action_slot(slot_num: int, bits: int) -> ActionSlot:
    if not (bits & 1):
        return ActionSlot(slot_num, False, None, None, None, "none", False, False, False)
    usable_known = bool((bits >> 3) & 1)
    return ActionSlot(
        slot=slot_num, has_action=True, cd_state=CD_STATES[(bits >> 1) & 3],
        usable=bool((bits >> 4) & 1) if usable_known else None,
        lacking_resource=bool((bits >> 5) & 1) if usable_known else None,
        range_state=RANGE_STATES[(bits >> 6) & 3],
        procced=bool((bits >> 8) & 1), is_current=bool((bits >> 9) & 1), is_interrupt=bool((bits >> 10) & 1),
    )


def _encode_action_slot(s: ActionSlot) -> int:
    if not s.has_action:
        return 0
    v = 1 | (CD_STATES.index(s.cd_state) << 1) | (RANGE_STATES.index(s.range_state) << 6)
    if s.usable is not None:
        v |= (1 << 3) | ((1 << 4) if s.usable else 0) | ((1 << 5) if s.lacking_resource else 0)
    return v | ((1 << 8) if s.procced else 0) | ((1 << 9) if s.is_current else 0) | ((1 << 10) if s.is_interrupt else 0)


def find_markers(img_bgr: np.ndarray) -> dict[int, tuple[float, float]]:
    """Find screen centre (x, y) of each plate marker slot (0..9)."""
    h, sub = img_bgr.shape[0], img_bgr[::MARK_STRIDE, ::MARK_STRIDE]
    r0, g0, _ = marker_colour(0)
    hit = ((sub[..., 2] >= r0 - MARK_TOL) & (sub[..., 2] <= r0 + MARK_TOL)
           & (sub[..., 1] >= g0 - MARK_TOL) & (sub[..., 1] <= g0 + MARK_TOL))
    ys, xs = np.nonzero(hit)
    blue = sub[ys, xs, 0].astype(int)
    k = np.rint((blue - 24) / 20).astype(int)
    ok = (np.abs(blue - (24 + 20 * k)) <= MARK_TOL) & (k >= 0) & (k < MAX_PLATES)
    slots = np.full(hit.shape, -1, np.int16)
    slots[ys[ok], xs[ok]] = k[ok]
    a = slots[:-1, :-1]
    core = (a >= 0) & (a == slots[1:, :-1]) & (a == slots[:-1, 1:]) & (a == slots[1:, 1:])
    ys, xs = np.nonzero(core)
    slot, ys, xs = a[ys, xs], ys * MARK_STRIDE, xs * MARK_STRIDE
    keep = ~((xs < SEARCH_W) & (ys >= h - SEARCH_H))
    out: dict[int, tuple[float, float]] = {}
    for i in np.unique(slot[keep]).tolist():
        y, x = ys[keep & (slot == i)], xs[keep & (slot == i)]
        if np.ptp(y) > 2 * MARK or np.ptp(x) > 2 * MARK:
            continue
        y0, x0 = max(0, int(y.min()) - MARK), max(0, int(x.min()) - MARK)
        win = img_bgr[y0 : int(y.max()) + MARK + 1, x0 : int(x.max()) + MARK + 1, :3].astype(int)
        wy, wx = np.nonzero((np.abs(win - np.array(marker_colour(i)[::-1])) <= MARK_TOL).all(axis=2))
        if len(wy) >= MARK * MARK // 4:
            out[i] = (x0 + float(wx.mean()) + 0.5, y0 + float(wy.mean()) + 0.5)
    return out


def place(img_bgr: np.ndarray, state: GameState) -> GameState:
    """Box each plate from its screen marker and attach normalized screen_x/screen_y to plates and target."""
    if not state.plates:
        return state
    img_h, img_w = img_bgr.shape[:2]
    found = find_markers(img_bgr)
    placed: list[Plate] = []
    for i, p in enumerate(state.plates):
        c = found.get(i)
        box, sx, sy = None, None, None
        if c is not None and p.size is not None:
            w, h = p.size
            box = (math.floor(c[0] - w / 2 + 0.5), math.floor(c[1] + MARK / 2 + 0.5), w, h)
            if img_w > 0 and img_h > 0:
                sx = round((box[0] + box[2] / 2) / (img_w / 2) - 1.0, 3)
                sy = round((box[1] + box[3] / 2) / img_h, 3)
        placed.append(replace(p, box=box, screen_x=sx, screen_y=sy))
    target = state.target
    if target.guid is not None:
        m = next((p for p in placed if p.guid == target.guid), None)
        sx, sy = (m.screen_x, m.screen_y) if (m is not None and m.screen_x is not None) else (None, None)
        target = replace(target, screen_x=sx, screen_y=sy)
    return replace(state, plates=tuple(placed), target=target)


def decode(
    words: list[int], bars: dict[str, float | None], *, t_mono_ns: int = 0, frame_id: int = 0
) -> GameState | None:
    """Decode 83 24-bit words and 3 status-bar fills into a GameState. None on protocol mismatch."""
    if len(words) < N_CELLS or words[PROTOCOL] != PROTOCOL_MAGIC:
        return None
    flags, small, pw = words[FLAGS], words[SMALL], words[POWER_MAX]
    meta, mot, ev, cio = words[TARGET_META], words[MOTION], words[EVENTS], words[COMBAT_IO]
    bit = lambda i: bool(flags >> i & 1)  # noqa: E731
    target, has_map, has_world, has_facing = bit(F_TARGET), bit(F_MAP), bit(F_WORLD), bit(F_FACING)

    player = PlayerState(
        health_pct=bars.get("player.health_pct"), health_max=words[HEALTH_MAX] or None,
        power_pct=bars.get("player.power_pct"), power_max=(pw & 0xFFFF) or None,
        power_type=(small >> 4) & 15, combo_points=small & 15, level=(small >> 8) & 255,
        xp=words[XP], xp_max=words[XP_MAX], money=words[MONEY_LO] | (words[MONEY_HI] << 24),
        bag_free=(small >> 16) & 255,
        in_combat=bit(F_COMBAT), dead=bit(F_DEAD), ghost=bit(F_GHOST), casting=bit(F_PLAYER_CASTING),
        resting=bit(F_RESTING), mounted=bit(F_MOUNTED),
        merchant_open=bit(F_MERCHANT_OPEN), gossip_open=bit(F_GOSSIP_OPEN), loot_open=bit(F_LOOT_OPEN),
        popup_shown=_pair(cio, 22, 23), durability_pct=(meta & 127) / 100 if (meta & 128) else None,
        shapeshift_form=(mot >> 16) & 15, bonus_bar_offset=(mot >> 20) & 15,
        map_id=words[MAP_ID] if has_map else None,
        map_x=words[MAP_X] / FULL24 if has_map else None, map_y=words[MAP_Y] / FULL24 if has_map else None,
        world_x=_signed(words[WORLD_X]) / WORLD_SCALE if has_world else None,
        world_y=_signed(words[WORLD_Y]) / WORLD_SCALE if has_world else None,
        facing=words[FACING] / (1 << 24) * TWO_PI if has_facing else None,
        error=ERRORS[(meta >> 8) & 7], error_seq=(meta >> 11) & 15,
    )
    t_state = TargetState(
        exists=target, name=(_name(words[TARGET_NAME : TARGET_NAME + NAME_CELLS]) or None) if target else None,
        guid=f"{words[TARGET_GUID]:06x}" if target and bit(F_GUID) else None,
        npc_id=(words[TARGET_NPC_ID] or None) if target else None,
        level=((pw >> 16) & 255) or None if target else None,
        health_pct=bars.get("target.health_pct") if target else None,
        dead=bit(F_TARGET_DEAD) if target else None, attackable=bit(F_ATTACKABLE) if target else None,
        tapped=bit(F_TAPPED) if target and bit(F_TAP_KNOWN) else None,
        has_mana=_pair(meta, 15, 16) if target else None, casting=_pair(meta, 17, 18) if target else None,
        attacking_me=_pair(meta, 19, 20) if target else None,
        classification=CLASSES[(meta >> 21) & 7] if target else None,
        lootable=bit(F_LOOTABLE) if target and bit(F_LOOT_KNOWN) else None,
        in_loot_range=bit(F_LOOT_NEAR) if target and bit(F_NEAR_KNOWN) else None,
        skinnable=bit(F_SKINNABLE) if target and bit(F_SKIN_KNOWN) else None,
    )
    motion = MotionState(
        swimming=_pair(mot, 0, 1), falling=_pair(mot, 2, 3), submerged=_pair(mot, 4, 5), stealthed=_pair(mot, 6, 7),
        falls_seq=(mot >> 8) & 15, last_fall_s=((mot >> 12) & 15) * FALL_STEP_S,
    )
    events = CombatEvents(
        kills_seq=ev & 15, target_deaths_seq=(ev >> 4) & 15, swinging=_pair(ev, 8, 9),
        breath_s=float(((ev >> 11) & 31) * 2) if (ev >> 10) & 1 else None,
        casts_ok_seq=(ev >> 16) & 15, casts_failed_seq=(ev >> 20) & 15,
        strikes_seq=cio & 63, strike_outcome=STRIKE_OUTCOMES[(cio >> 6) & 7], strike_crit=bool((cio >> 9) & 1),
        incoming_hits_seq=(cio >> 10) & 63, incoming_nature_seq=(cio >> 16) & 63,
    )
    slots = tuple(
        _decode_action_slot(c * 2 + 1 + j, (words[ACTION_BAR + c] >> (12 * j)) & 0xFFF)
        for c in range(4) for j in (0, 1)
    )
    plates = tuple(
        _plate(words[PLATES + i * PLATE_CELLS : PLATES + (i + 1) * PLATE_CELLS])
        for i in range(min(words[PLATE_COUNT], MAX_PLATES))
    )
    p_guid, p_name = words[PLATE_NAME_GUID], _name(words[PLATE_NAME : PLATE_NAME + NAME_CELLS])
    return GameState(
        t_mono_ns=t_mono_ns, frame_id=frame_id, counter=words[COUNTER],
        player=player, target=t_state, motion=motion, events=events, action_slots=slots,
        plates=plates, plates_total=words[PLATE_COUNT],
        plate_name=(f"{p_guid:06x}", p_name) if p_guid and p_name else None,
    )


def locate(img_bgr: np.ndarray, tol: int = 24) -> tuple[int, int] | None:
    """Find cell 0's top-left pixel by the 3-cell anchor sequence in the bottom-left ROI."""
    h, w = img_bgr.shape[:2]
    y0, x1 = max(0, h - SEARCH_H), min(w, SEARCH_W)
    roi = img_bgr[y0:h, 0:x1]
    first = _near(roi, ANCHORS[0], tol)
    ys, xs = np.nonzero(first)
    for ry, x in zip(ys.tolist(), xs.tolist(), strict=True):
        if (x > 0 and first[ry, x - 1]) or (ry > 0 and first[ry - 1, x]):
            continue
        y = y0 + ry
        if x + N_CELLS * CELL <= w and y + CELL <= h and anchors_ok(img_bgr, (x, y), tol):
            return x, y
    return None


def anchors_ok(img_bgr: np.ndarray, origin: tuple[int, int], tol: int = 2) -> bool:
    return all((np.abs(_rgb(img_bgr, *cell_rect(origin, i)) - np.array(c)) <= tol).all() for i, c in enumerate(ANCHORS))


def read_words(img_bgr: np.ndarray, origin: tuple[int, int]) -> list[int]:
    return [_word(_rgb(img_bgr, *cell_rect(origin, i))) for i in range(N_CELLS)]


def read_bar(img_bgr: np.ndarray, origin: tuple[int, int], k: int, tol: int = 16) -> float | None:
    x, y, w, h = bar_rect(origin, k)
    if y < 0 or x + w > img_bgr.shape[1]:
        return None
    row = img_bgr[y + h // 2, x : x + w]
    fill, bg = _near(row, BARS[k].fill, tol), _near(row, BAR_BG, tol)
    n = w if fill.all() else int(np.argmin(fill))
    return n / w if (fill[:n].all() and bg[n:].all()) else None


def read(img_bgr: np.ndarray, origin: tuple[int, int], *, t_mono_ns: int = 0, frame_id: int = 0) -> GameState | None:
    """Decode the strip at `origin`, or return None when anchors or protocol magic do not match."""
    if not anchors_ok(img_bgr, origin):
        return None
    words = read_words(img_bgr, origin)
    if words[PROTOCOL] != PROTOCOL_MAGIC:
        return None
    bars = {f"{b.subject}.{b.attribute}": read_bar(img_bgr, origin, k) for k, b in enumerate(BARS)}
    return decode(words, bars, t_mono_ns=t_mono_ns, frame_id=frame_id)


def encode(state: GameState) -> list[int]:
    """Encode a GameState back into 83 24-bit words for synthetic rendering and round-trip tests."""
    p, t, m, ev = state.player, state.target, state.motion, state.events
    w = [0] * N_CELLS
    for i, c in enumerate(ANCHORS):
        w[i] = c[0] | (c[1] << 8) | (c[2] << 16)
    w[PROTOCOL], w[COUNTER] = PROTOCOL_MAGIC, state.counter & FULL24
    bits = [
        p.in_combat, t.exists, p.dead, p.ghost, bool(t.dead) if t.exists else False,
        bool(t.attackable) if t.exists else False, p.map_id is not None,
        p.world_x is not None and p.world_y is not None, p.facing is not None,
        t.exists and t.guid is not None, t.exists and t.lootable is not None, t.exists and bool(t.lootable),
        t.exists and t.in_loot_range is not None, t.exists and bool(t.in_loot_range),
        t.exists and t.skinnable is not None, t.exists and bool(t.skinnable),
        t.exists and t.tapped is not None, t.exists and bool(t.tapped),
        p.casting, p.merchant_open, p.gossip_open, p.loot_open, p.resting, p.mounted,
    ]
    w[FLAGS] = sum(1 << i for i, on in enumerate(bits) if on)
    w[SMALL] = (p.combo_points & 15) | ((p.power_type & 15) << 4) | ((p.level & 255) << 8) | ((p.bag_free & 255) << 16)
    w[HEALTH_MAX] = (p.health_max or 0) & FULL24
    w[POWER_MAX] = ((p.power_max or 0) & 0xFFFF) | (((t.level or 0) & 0xFF) << 16 if t.exists else 0)
    if p.map_id is not None:
        w[MAP_ID] = p.map_id & FULL24
        w[MAP_X], w[MAP_Y] = round((p.map_x or 0.0) * FULL24) & FULL24, round((p.map_y or 0.0) * FULL24) & FULL24
    if p.world_x is not None and p.world_y is not None:
        w[WORLD_X], w[WORLD_Y] = round(p.world_x * WORLD_SCALE) & FULL24, round(p.world_y * WORLD_SCALE) & FULL24
    if p.facing is not None:
        w[FACING] = round(p.facing / TWO_PI * (1 << 24)) & FULL24
    w[XP], w[XP_MAX] = p.xp & FULL24, p.xp_max & FULL24
    w[MONEY_LO], w[MONEY_HI] = p.money & FULL24, (p.money >> 24) & FULL24
    w[TARGET_NAME : TARGET_NAME + NAME_CELLS] = _name_cells((t.name or "") if t.exists else "")
    w[TARGET_GUID] = int(t.guid, 16) if (t.exists and t.guid) else 0
    w[TARGET_NPC_ID] = (t.npc_id or 0) & FULL24 if t.exists else 0
    dura = (round(p.durability_pct * 100) | 128) if p.durability_pct is not None else 0
    err_code = ERRORS.index(p.error) if p.error in ERRORS else 0
    meta = dura | ((err_code & 7) << 8) | ((p.error_seq & 15) << 11)
    if t.exists:
        meta |= (_pair_bits(t.has_mana, 15, 16) | _pair_bits(t.casting, 17, 18)
                 | _pair_bits(t.attacking_me, 19, 20) | (CLASSES.index(t.classification) << 21))
    w[TARGET_META] = meta
    w[MOTION] = (_pair_bits(m.swimming, 0, 1) | _pair_bits(m.falling, 2, 3) | _pair_bits(m.submerged, 4, 5)
                 | _pair_bits(m.stealthed, 6, 7) | ((m.falls_seq & 15) << 8)
                 | (min(15, round(m.last_fall_s / FALL_STEP_S)) << 12)
                 | ((p.shapeshift_form & 15) << 16) | ((p.bonus_bar_offset & 15) << 20))
    br = (1 << 10) | (min(31, math.ceil(ev.breath_s / 2)) << 11) if ev.breath_s is not None else 0
    w[EVENTS] = ((ev.kills_seq & 15) | ((ev.target_deaths_seq & 15) << 4) | _pair_bits(ev.swinging, 8, 9)
                 | br | ((ev.casts_ok_seq & 15) << 16) | ((ev.casts_failed_seq & 15) << 20))
    out_idx = STRIKE_OUTCOMES.index(ev.strike_outcome) if ev.strike_outcome in STRIKE_OUTCOMES else 0
    w[COMBAT_IO] = ((ev.strikes_seq & 63) | ((out_idx & 7) << 6) | ((1 << 9) if ev.strike_crit else 0)
                    | ((ev.incoming_hits_seq & 63) << 10) | ((ev.incoming_nature_seq & 63) << 16)
                    | _pair_bits(p.popup_shown, 22, 23))
    slots = list(state.action_slots[:8])
    while len(slots) < 8:
        slots.append(ActionSlot(len(slots) + 1, False, None, None, None, "none", False, False, False))
    for k in range(4):
        w[ACTION_BAR + k] = _encode_action_slot(slots[k * 2]) | (_encode_action_slot(slots[k * 2 + 1]) << 12)
    w[PLATE_COUNT] = state.plates_total & FULL24
    for i, plate in enumerate(state.plates[:MAX_PLATES]):
        w[PLATES + i * PLATE_CELLS : PLATES + (i + 1) * PLATE_CELLS] = _plate_cells(plate)
    if state.plate_name is not None:
        w[PLATE_NAME_GUID] = int(state.plate_name[0], 16)
        w[PLATE_NAME : PLATE_NAME + NAME_CELLS] = _name_cells(state.plate_name[1])
    return w


def render(img_bgr: np.ndarray, state: GameState, margin: int = MARGIN) -> tuple[int, int]:
    """Paint the 83-cell strip, 3 status bars, and plate markers into `img_bgr`. Returns strip origin."""
    origin = (margin, img_bgr.shape[0] - margin - CELL)

    def fill(rect: tuple[int, int, int, int], rgb: tuple[int, int, int]) -> None:
        x, y, ww, hh = rect
        img_bgr[y : y + hh, x : x + ww, :3] = rgb[::-1]

    for i, v in enumerate(encode(state)):
        fill(cell_rect(origin, i), (v & 255, (v >> 8) & 255, (v >> 16) & 255))
    target_hp = state.target.health_pct if state.target.exists else None
    bar_vals = [state.player.health_pct, state.player.power_pct, target_hp]
    for k, b in enumerate(BARS):
        f = bar_vals[k]
        if f is not None:
            x, y, ww, hh = bar_rect(origin, k)
            fill((x, y, ww, hh), BAR_BG)
            fill((x, y, round(ww * f), hh), b.fill)
    for i, plate in enumerate(state.plates[:MAX_PLATES]):
        if plate.box is not None:
            x, y, ww, _ = plate.box
            fill((x + ww // 2 - MARK // 2, y - MARK, MARK, MARK), marker_colour(i))
    return origin


class StateBridgeWorker:
    """Decodes captured frames directly into `Latest[GameState]` with an LRU GUID->name cache."""

    def __init__(self, frames: Latest[Any], states: Latest[GameState], clock: Clock, *, max_names: int = 512) -> None:
        self.frames, self.states, self.clock, self.max_names = frames, states, clock, max_names
        self._names: dict[str, str] = {}
        self._origin: tuple[int, int] | None = None
        self._stop = threading.Event()
        self._thread: threading.Thread | None = None

    def _remember_name(self, guid: str | None, name: str | None) -> None:
        if not guid or not name:
            return
        self._names.pop(guid, None)
        self._names[guid] = name
        while len(self._names) > self.max_names:
            self._names.pop(next(iter(self._names)))

    def decode_frame(self, frame: FrameLike) -> GameState | None:
        img = frame.image
        s = read(img, self._origin, t_mono_ns=frame.t_glass_ns, frame_id=frame.frame_id) if self._origin else None
        if s is None:
            origin = locate(img)
            if origin is None:
                self._origin = None
                return None
            self._origin = origin
            s = read(img, origin, t_mono_ns=frame.t_glass_ns, frame_id=frame.frame_id)
        if s is None:
            return None
        s = place(img, s)
        if s.plate_name is not None:
            self._remember_name(s.plate_name[0], s.plate_name[1])
        if s.target.exists:
            self._remember_name(s.target.guid, s.target.name)
        if s.plates:
            s = replace(s, plates=tuple(replace(p, name=self._names.get(p.guid or "")) for p in s.plates))
        return s

    def _run(self) -> None:
        ver = 0
        while not self._stop.is_set():
            got = self.frames.wait_newer(ver, timeout=0.1)
            if got is None:
                continue
            ver, frame = got
            try:
                state = self.decode_frame(frame)
            except Exception:
                logger.exception("StateBridgeWorker decode error")
                continue
            if state is not None:
                self.states.put(state)

    def start(self) -> None:
        if self._thread is not None and self._thread.is_alive():
            return
        self._stop.clear()
        self._thread = threading.Thread(target=self._run, name="statebridge-decoder", daemon=True)
        self._thread.start()

    def stop(self) -> None:
        self._stop.set()
        if self._thread is not None:
            self._thread.join(timeout=2.0)
            self._thread = None


StateBridgeDecoder = StateBridgeWorker
