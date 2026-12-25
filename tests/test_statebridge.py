"""Tests for StateBridgeSDK.lua + wow_sdk.statebridge (M1)."""

from __future__ import annotations

from dataclasses import dataclass, replace
from pathlib import Path

import numpy as np
import pytest

from wow_sdk.clock import ManualClock
from wow_sdk.slot import Latest
from wow_sdk.statebridge import (
    ANCHORS,
    BAR_BG,
    BAR_H,
    BAR_PITCH,
    BAR_W,
    BARS,
    CELL,
    MARGIN,
    MARK,
    N_CELLS,
    PROTOCOL,
    PROTOCOL_MAGIC,
    STRIP_H,
    STRIP_W,
    WORLD_SCALE,
    StateBridgeWorker,
    decode,
    encode,
    guid_hash,
    locate,
    place,
    read,
    render,
)
from wow_sdk.types import (
    ActionSlot,
    CombatEvents,
    GameState,
    MotionState,
    Plate,
    PlayerState,
    TargetState,
)

ADDON_LUA = Path(__file__).resolve().parents[1] / "addon" / "StateBridgeSDK" / "StateBridgeSDK.lua"
THUG_1 = "Creature-0-5250-0-118-449-0000A1B2C3"
THUG_2 = "Creature-0-5250-0-118-449-0000A1B2C4"


def _slots() -> tuple[ActionSlot, ...]:
    return (
        ActionSlot(1, True, "ready", True, False, "in_range", False, False, False),
        ActionSlot(2, True, "gcd", True, False, "in_range", True, False, False),
        ActionSlot(3, True, "cooling", False, True, "out_of_range", False, False, True),
        ActionSlot(4, True, "ready", True, False, "none", False, True, False),
        ActionSlot(5, True, None, None, None, "unknown", False, False, False),
        ActionSlot(6, False, None, None, None, "none", False, False, False),
        ActionSlot(7, False, None, None, None, "none", False, False, False),
        ActionSlot(8, False, None, None, None, "none", False, False, False),
    )


def _sample_state() -> GameState:
    g1 = guid_hash(THUG_1)
    g2 = guid_hash(THUG_2)
    return GameState(
        t_mono_ns=123_000_000,
        frame_id=42,
        counter=0x0ABCDE,
        action_page=1,
        bonus_offset_known=True,
        action_bar_valid=True,
        player=PlayerState(
            health_pct=0.762,
            health_max=491,
            power_pct=0.45,
            power_max=100,
            power_type=3,
            combo_points=3,
            level=16,
            xp=12345,
            xp_max=17600,
            money=1_234_567_890,
            bag_free=7,
            in_combat=True,
            dead=False,
            ghost=False,
            casting=False,
            resting=True,
            mounted=False,
            merchant_open=True,
            gossip_open=False,
            loot_open=False,
            popup_shown=True,
            durability_pct=0.84,
            shapeshift_form=1,
            bonus_bar_offset=1,
            map_id=1436,
            map_x=0.4412,
            map_y=0.6187,
            world_x=-10512.25,
            world_y=1043.5,
            facing=2.41,
            error="facing",
            error_seq=5,
        ),
        target=TargetState(
            exists=True,
            name="Défias Thug",
            guid=g1,
            npc_id=449,
            level=15,
            health_pct=0.3,
            dead=False,
            attackable=True,
            tapped=False,
            has_mana=False,
            casting=True,
            attacking_me=True,
            classification="rareelite",
            lootable=None,
            in_loot_range=None,
            skinnable=None,
            screen_x=0.0,
            screen_y=0.434,
        ),
        motion=MotionState(
            swimming=False,
            falling=False,
            submerged=False,
            stealthed=True,
            falls_seq=2,
            last_fall_s=1.25,
        ),
        events=CombatEvents(
            kills_seq=4,
            target_deaths_seq=1,
            swinging=True,
            breath_s=42.0,
            casts_ok_seq=9,
            casts_failed_seq=2,
            strikes_seq=17,
            strike_outcome="landed",
            strike_crit=True,
            incoming_hits_seq=11,
            incoming_nature_seq=3,
        ),
        action_slots=_slots(),
        plates=(
            Plate(
                size=(200, 50),
                level=15,
                reaction="hostile",
                attackable=True,
                dead=False,
                in_combat=True,
                player=False,
                guid=g1,
                box=(1180, 600, 200, 50),
                screen_x=0.0,
                screen_y=0.434,
                name=None,
                tapped=False,
                classification="normal",
                targets_me=True,
            ),
            Plate(
                size=(160, 40),
                level=None,
                reaction="neutral",
                attackable=True,
                dead=False,
                in_combat=False,
                player=False,
                guid=g2,
                box=(1500, 620, 160, 40),
                screen_x=0.234,
                screen_y=0.444,
                name=None,
                tapped=True,
                classification="elite",
                targets_me=False,
            ),
        ),
        plates_total=2,
        plate_name=(g1, "Défias Thug"),
    )


def _frame(h: int = 1440, w: int = 2560) -> np.ndarray:
    rng = np.random.default_rng(1)
    return rng.integers(0, 120, size=(h, w, 4), dtype=np.uint8)


def _assert_states_close(got: GameState, exp: GameState) -> None:
    assert (got.t_mono_ns, got.frame_id, got.counter) == (exp.t_mono_ns, exp.frame_id, exp.counter)
    assert got.player.health_pct == (
        None if exp.player.health_pct is None else pytest.approx(exp.player.health_pct, abs=1 / BAR_W)
    )
    assert got.player.power_pct == (
        None if exp.player.power_pct is None else pytest.approx(exp.player.power_pct, abs=1 / BAR_W)
    )
    assert got.player.map_x == (
        None if exp.player.map_x is None else pytest.approx(exp.player.map_x, abs=1e-6)
    )
    assert got.player.map_y == (
        None if exp.player.map_y is None else pytest.approx(exp.player.map_y, abs=1e-6)
    )
    assert got.player.facing == (
        None if exp.player.facing is None else pytest.approx(exp.player.facing, abs=1e-5)
    )
    assert got.player.world_x == (
        None if exp.player.world_x is None else pytest.approx(exp.player.world_x, abs=1 / WORLD_SCALE)
    )
    assert got.player.world_y == (
        None if exp.player.world_y is None else pytest.approx(exp.player.world_y, abs=1 / WORLD_SCALE)
    )
    pskip = {"health_pct", "power_pct", "map_x", "map_y", "facing", "world_x", "world_y"}
    for f in PlayerState.__dataclass_fields__:
        if f not in pskip:
            assert getattr(got.player, f) == getattr(exp.player, f), f"player.{f}"

    assert got.target.health_pct == (
        None if exp.target.health_pct is None else pytest.approx(exp.target.health_pct, abs=1 / BAR_W)
    )
    for f in TargetState.__dataclass_fields__:
        if f != "health_pct":
            assert getattr(got.target, f) == getattr(exp.target, f), f"target.{f}"

    assert got.motion == exp.motion
    assert got.events == exp.events
    assert got.action_slots == exp.action_slots
    assert got.plates == exp.plates
    assert got.plates_total == exp.plates_total
    assert got.plate_name == exp.plate_name


def test_synthetic_round_trip_every_field() -> None:
    exp = _sample_state()
    img = _frame()
    origin = render(img, exp)
    assert locate(img) == origin
    decoded = read(img, origin, t_mono_ns=exp.t_mono_ns, frame_id=exp.frame_id)
    assert decoded is not None
    got = place(img, decoded)
    _assert_states_close(got, exp)
    assert got.slot(1).ready is True
    assert got.slot(2).ready is False
    assert got.slot(3).ready is False


def test_locate_uses_bottom_left_roi() -> None:
    exp = _sample_state()
    img = _frame()
    # Fake 3-cell anchor sequence in top-right (outside bottom-left SEARCH_W x SEARCH_H ROI)
    for i, c in enumerate(ANCHORS):
        x = img.shape[1] - 200 + i * CELL
        y = 40
        img[y : y + CELL, x : x + CELL, :3] = c[::-1]
    assert locate(img) is None

    origin = render(img, exp)
    assert locate(img) == origin


def test_protocol_magic_mismatch_returns_none() -> None:
    assert PROTOCOL_MAGIC == 0x534402
    exp = _sample_state()
    img = _frame()
    origin = render(img, exp)
    # Paint wrong PROTOCOL cell (cell 3)
    x = origin[0] + PROTOCOL * CELL
    y = origin[1]
    img[y : y + CELL, x : x + CELL, :3] = (0x01, 0x02, 0x03)
    assert read(img, origin) is None

    words = encode(exp)
    words[PROTOCOL] = 0x123456
    assert decode(words, {}) is None


def test_no_target_and_no_position() -> None:
    base = _sample_state()
    s = replace(
        base,
        player=replace(
            base.player,
            map_id=None,
            map_x=None,
            map_y=None,
            world_x=None,
            world_y=None,
            facing=None,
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
    )
    img = _frame()
    origin = render(img, s)
    got = read(img, origin)
    assert got is not None
    assert got.player.pos is None
    assert (got.player.map_id, got.player.facing) == (None, None)
    assert got.target.exists is False
    assert (got.target.name, got.target.guid, got.target.npc_id, got.target.level) == (None, None, None, None)
    assert (got.target.health_pct, got.target.casting, got.target.attacking_me) == (None, None, None)


def test_worker_hydrates_and_evicts_plate_names() -> None:
    @dataclass(frozen=True)
    class FakeFrame:
        frame_id: int
        t_glass_ns: int
        image: np.ndarray

    frames: Latest[FakeFrame] = Latest()
    states: Latest[GameState] = Latest()
    clock = ManualClock()
    worker = StateBridgeWorker(frames, states, clock, max_names=2)

    s1 = _sample_state()
    img1 = _frame()
    render(img1, s1)
    got1 = worker.decode_frame(FakeFrame(1, 100, img1))
    assert got1 is not None
    assert got1.plates[0].name == "Défias Thug"

    # Frame 2 rotates to plate 2's name while keeping plate 1's cached name
    g2 = guid_hash(THUG_2)
    no_target = replace(s1.target, exists=False, name=None, guid=None)
    s2 = replace(s1, target=no_target, plate_name=(g2, "Harvest Watcher"))
    img2 = _frame()
    render(img2, s2)
    got2 = worker.decode_frame(FakeFrame(2, 200, img2))
    assert got2 is not None
    assert got2.plates[0].name == "Défias Thug"
    assert got2.plates[1].name == "Harvest Watcher"

    # Third distinct GUID evicts oldest (g1) because max_names=2
    s3 = replace(s1, target=no_target, plate_name=("abcdef", "Kobold Geomancer"))
    img3 = _frame()
    render(img3, s3)
    got3 = worker.decode_frame(FakeFrame(3, 300, img3))
    assert got3 is not None
    assert got3.plates[0].name is None
    assert got3.plates[1].name == "Harvest Watcher"

    # Exercise background thread start/stop
    worker.start()
    try:
        frames.put(FakeFrame(4, 0, img2))
        res = states.wait_newer(0, timeout=1.0)
        assert res is not None
        assert res[1].frame_id == 4
    finally:
        worker.stop()


# --- Real Lua VM tests (lupa) ------------------------------------------------------------------

lupa = pytest.importorskip("lupa")

MOCK_LUA = r"""
local SECRET_NUM = {}
function make_secret(val)
  local s = setmetatable({}, { __tostring = function() return "(secret)" end })
  SECRET_NUM[s] = val
  return s
end
function issecretvalue(v) return SECRET_NUM[v] ~= nil or v == SECRET_FLAG end
SECRET_FLAG = setmetatable({}, { __tostring = function() return "(secret)" end })

Enum = { PowerType = { Mana = 0, Rage = 1, Focus = 2, Energy = 3, ComboPoints = 4 } }
T = 0
function GetTime() return T end
function GetPhysicalScreenSize() return 2560, 1440 end

S = {
  combat = true, target = true, dead = false, ghost = false,
  resting = true, mounted = false,
  merchant = true, gossip = false, loot = false,
  x = -10512.25, y = 1043.5, facing = 2.41,
  guid = "Creature-0-5250-0-118-449-0000A1B2C3",
  hp = 374, hpMax = 491, pwr = 45, pwrMax = 100, ptype = 3,
  thp = 90, thpMax = 300,
  page = 1, bonus = 0, form = 1,
  playerCast = nil, targetCast = nil,
  stealthed = true, falling = false, swimming = false, submerged = false,
  popup = false,
}

UNIT_NAME = string.char(68, 195, 169) .. "fias Thug"
function UnitAffectingCombat(u) if u == "nameplate2" then return false end return S.combat end
function UnitReaction(u) if u == "nameplate2" then return 4 end return 2 end
function UnitIsPlayer() return false end
function UnitIsUnit(a, b) return a == b or (a == "nameplate3" and b == "player") end
function UnitExists(u)
  if u == "target" then return S.target end
  return true
end
function UnitIsDead(u) if u == "player" then return S.dead end return false end
function UnitIsGhost() return S.ghost end
function UnitCanAttack() return true end
function UnitIsTapDenied(u) return u == "nameplate2" end
function UnitClassification(u) if u == "target" then return "rareelite" end return "normal" end
function UnitName(u) if u == "nameplate2" then return "Harvest Watcher" end return UNIT_NAME end
function UnitGUID(u)
  if u == "target" or u == "nameplate1" then return S.guid end
  if u == "nameplate2" then return "Creature-0-5250-0-118-449-0000A1B2C4" end
  return "Player-5250-0A1B2C3D"
end
function UnitLevel(u)
  if u == "target" or u == "nameplate1" then return 15 elseif u == "nameplate2" then return -1 end
  return 16
end
function UnitHealth(u) if u == "player" then return S.hp end return S.thp end
function UnitHealthMax(u) if u == "target" then return S.thpMax end return S.hpMax end
function UnitPower(_, t) if t == 4 then return 3 end return S.pwr end
function UnitPowerMax(u, t)
  if t == 4 then return 5 end
  if t == 0 then return u == "target" and 0 or 0 end
  return S.pwrMax
end
function UnitPowerType() return S.ptype, "ENERGY" end
function UnitXP() return 12345 end
function UnitXPMax() return 17600 end
function GetMoney() return 1234567890 end
function GetPlayerFacing() return S.facing end
function UnitPosition() return S.x, S.y, 0, 0 end
function GetUnitSpeed() error("GetUnitSpeed must never be called") end
function IsResting() return S.resting end
function IsMounted() return S.mounted end
function IsSwimming() return S.swimming end
function IsFalling() return S.falling end
function IsSubmerged() return S.submerged end
function IsStealthed() return S.stealthed end
function GetShapeshiftForm() return S.form end
function GetInventoryItemDurability(slot) if slot == 1 then return 84, 100 end return nil end
function UnitThreatSituation(_, u) if u == "target" or u == "nameplate1" then return 3 end return nil end
function UnitCastingInfo(u) if u == "player" then return S.playerCast end return S.targetCast end
function UnitChannelInfo() return nil end
function GetMirrorTimerInfo() return nil end

C_Map = {
  GetBestMapForUnit = function() return 1436 end,
  GetPlayerMapPosition = function() return { x = 0.4412, y = 0.6187 } end,
}
C_Container = { GetContainerNumFreeSlots = function(bag) if bag == 0 then return 3 end return 1 end }

SLOTS = {
  [1] = {
    has = true, cd = { isActive = false, isOnGCD = false }, usable = true, lacking = false,
    rngReq = true, inRng = true, spell = 100, proc = false, cur = false, int = false,
  },
  [2] = {
    has = true, cd = { isActive = true, isOnGCD = true }, usable = true, lacking = false,
    rngReq = true, inRng = true, spell = 101, proc = true, cur = false, int = false,
  },
  [3] = {
    has = true, cd = { isActive = true, isOnGCD = false }, usable = false, lacking = true,
    rngReq = true, inRng = false, spell = 102, proc = false, cur = false, int = true,
  },
  [4] = {
    has = true, cd = { isActive = false, isOnGCD = false }, usable = true, lacking = false,
    rngReq = false, inRng = nil, spell = 103, proc = false, cur = true, int = false,
  },
  [73] = {
    has = true, cd = { isActive = false, isOnGCD = false }, usable = true, lacking = false,
    rngReq = true, inRng = true, spell = 201, proc = true, cur = false, int = false,
  },
  [85] = {
    has = true, cd = { isActive = true, isOnGCD = false }, usable = false, lacking = true,
    rngReq = false, inRng = nil, spell = 301, proc = false, cur = false, int = true,
  },
}

C_ActionBar = {
  GetActionBarPage = function() return S.page end,
  GetBonusBarOffset = function() return S.bonus end,
  HasAction = function(slot) return SLOTS[slot] ~= nil and SLOTS[slot].has or false end,
  GetActionCooldown = function(slot) return SLOTS[slot] and SLOTS[slot].cd or nil end,
  IsUsableAction = function(slot)
    local s = SLOTS[slot]
    if s then return s.usable, s.lacking end
    return false, false
  end,
  HasRangeRequirements = function(slot) local s = SLOTS[slot]; return s and s.rngReq end,
  IsActionInRange = function(slot, unit) local s = SLOTS[slot]; return s and s.inRng end,
  GetSpell = function(slot) local s = SLOTS[slot]; return s and s.spell or 0 end,
  IsCurrentAction = function(slot) local s = SLOTS[slot]; return s and s.cur or false end,
  IsAutoRepeatAction = function() return false end,
  IsInterruptAction = function(slot) local s = SLOTS[slot]; return s and s.int or false end,
}
C_SpellActivationOverlay = {
  IsSpellOverlayed = function(sid) return sid == 101 or sid == 201 end,
}

local K = 0.64 * 1440 / 768
function plate(token, cx, cy, w, h)
  return {
    namePlateUnitToken = token,
    GetCenter = function() return cx / K, (1440 - cy) / K end,
    GetSize = function() return w / K, h / K end,
    GetEffectiveScale = function() return 0.64 end,
  }
end
PLATES_LIST = {
  plate("nameplate1", 1280, 625, 200, 50),
  plate("nameplate2", 1580, 640, 160, 40),
  plate("nameplate3", 1280, 900, 200, 50),
}
C_NamePlate = { GetNamePlates = function() return PLATES_LIST end }

SlashCmdList = {}
PRINTED_LINES = {}
function print(...) PRINTED_LINES[#PRINTED_LINES + 1] = table.concat({...}, " ") end

TEXTURES, BARS_MADE, ALL = {}, {}, {}
local function region()
  local r = { shown = true, points = {} }
  function r:SetSize(w, h) self.w, self.h = w, h end
  function r:SetPoint(p, rel, rp, x, y)
    self.points[#self.points + 1] = { p, rp, x or 0, y or 0, rel }
  end
  function r:ClearAllPoints() self.points = {} end
  function r:IsShown() return self.shown end
  function r:SetAllPoints() end
  function r:Show() self.shown = true end
  function r:Hide() self.shown = false end
  return r
end
local function texture()
  local t = region()
  function t:SetColorTexture(r, g, b) self.rgb = { r, g, b } end
  function t:SetSnapToPixelGrid() end
  function t:SetTexelSnappingBias() end
  TEXTURES[#TEXTURES + 1] = t
  return t
end
function CreateFrame(kind)
  local f = region()
  f.textures = {}
  function f:CreateTexture() local t = texture(); f.textures[#f.textures + 1] = t; return t end
  function f:SetIgnoreParentScale(v) self.ignore = v end
  function f:SetScale(s) self.scale = s end
  function f:SetFrameStrata() end
  function f:SetFrameLevel() end
  function f:SetScript(k, fn) self[k] = fn end
  function f:RegisterEvent() end
  function f:RegisterUnitEvent() end
  if kind == "StatusBar" then
    f.tex = texture()
    function f:SetStatusBarTexture() end
    function f:SetStatusBarColor() end
    function f:GetStatusBarTexture() return self.tex end
    function f:SetMinMaxValues(a, b) self.min, self.max = SECRET_NUM[a] or a, SECRET_NUM[b] or b end
    function f:SetValue(v) self.value = SECRET_NUM[v] or v end
    BARS_MADE[#BARS_MADE + 1] = f
  end
  ALL[#ALL + 1] = f
  return f
end
UIParent = CreateFrame("Frame")
MerchantFrame = { IsShown = function() return S.merchant end }
GossipFrame = { IsShown = function() return S.gossip end }
LootFrame = { IsShown = function() return S.loot end }
StaticPopup1 = { IsShown = function() return S.popup end }
UIErrorsFrame = { off = {} }
function UIErrorsFrame:UnregisterEvent(ev) self.off[ev] = true end
"""


@pytest.fixture()
def lua():
    runtime = lupa.LuaRuntime(unpack_returned_tuples=True)
    runtime.execute(MOCK_LUA)
    runtime.globals().SRC = ADDON_LUA.read_text(encoding="utf-8")
    runtime.globals().CHAT_SRC = ADDON_LUA.with_name("Chat.lua").read_text(encoding="utf-8")
    runtime.globals().COMPANION_SRC = ADDON_LUA.with_name("Companion.lua").read_text(encoding="utf-8")
    runtime.execute("""
      NS = {}
      assert(load(CHAT_SRC))("StateBridgeSDK", NS)
      assert(load(COMPANION_SRC))("StateBridgeSDK", NS)
      assert(load(SRC))("StateBridgeSDK", NS)
    """)
    runtime.execute(
        """
      function emit_event(ev, ...)
        for _, f in ipairs(ALL) do if f.OnEvent then f.OnEvent(f, ev, ...) end end
      end
      emit_event("PLAYER_LOGIN")
      function frame()
        for _, f in ipairs(ALL) do if f.OnUpdate then f.OnUpdate(f, 0.016) end end
      end
    """
    )
    return runtime


def _lua_image(runtime) -> tuple[np.ndarray, tuple[int, int]]:
    g = runtime.globals()
    img = _frame()
    h = img.shape[0]
    ox, oy = MARGIN, h - MARGIN - CELL
    cells = [
        t
        for t in g.TEXTURES.values()
        if t.w == CELL
        and t.h == CELL
        and len(t.points) >= 1
        and (t.points[1][1], t.points[1][2]) == ("BOTTOMLEFT", "BOTTOMLEFT")
    ]
    assert len(cells) == N_CELLS
    for t in cells:
        x = ox + t.points[1][3]
        y = oy - t.points[1][4]
        rgb = [round(c * 255) for c in t.rgb.values()]
        img[y : y + CELL, x : x + CELL, :3] = rgb[::-1]
    for k, b in enumerate(g.BARS_MADE.values()):
        if not b.shown:
            continue
        y = oy + CELL - b.points[1][4] - BAR_H
        img[y : y + BAR_H, ox : ox + BAR_W, :3] = BAR_BG[::-1]
        n = round(BAR_W * b.value / b.max)
        img[y : y + BAR_H, ox : ox + n, :3] = BARS[k].fill[::-1]
    scale_k = 0.64 * 1440 / 768
    for f in g.ALL.values():
        if f.w != MARK or f.h != MARK or not f.shown:
            continue
        plate_tbl = f.points[1][5]
        (cx, cy), (_, ph) = plate_tbl.GetCenter(), plate_tbl.GetSize()
        x, top = round(cx * scale_k), round(h - (cy + ph / 2) * scale_k)
        rgb = [round(c * 255) for c in f.textures[1].rgb.values()]
        img[top - MARK : top, x - MARK // 2 : x + MARK // 2, :3] = rgb[::-1]
    return img, (ox, oy)


def test_lua_geometry_and_ui_errors_preserved(lua) -> None:
    lua.execute("frame()")
    g = lua.globals()
    strip = next(f for f in g.ALL.values() if f.OnUpdate)
    assert strip.ignore is True and strip.scale == pytest.approx(768 / 1440)
    assert (strip.w, strip.h) == (STRIP_W, STRIP_H)
    assert (STRIP_W, STRIP_H) == (664, 102)
    p = strip.points[1]
    assert (p[1], p[2], p[3], p[4]) == ("BOTTOMLEFT", "BOTTOMLEFT", MARGIN, MARGIN)
    bars = list(g.BARS_MADE.values())
    assert [(b.w, b.h, b.points[1][4]) for b in bars] == [
        (BAR_W, BAR_H, CELL + 4 + k * BAR_PITCH) for k in range(len(BARS))
    ]
    # Hard guardrail: UIErrorsFrame:UnregisterEvent MUST NOT be called
    assert len(g.UIErrorsFrame.off) == 0


def test_lua_full_round_trip(lua) -> None:
    lua.execute("T = 1000; for _ = 1, 3 do frame() end")
    img, origin = _lua_image(lua)
    assert locate(img) == origin
    decoded = read(img, origin, t_mono_ns=500, frame_id=7)
    assert decoded is not None
    got = place(img, decoded)

    assert got.counter == 3
    assert got.player.health_pct == pytest.approx(374 / 491, abs=1 / BAR_W)
    assert got.player.health_max == 491
    assert got.player.power_pct == pytest.approx(0.45, abs=1 / BAR_W)
    assert got.player.power_max == 100
    assert got.player.power_type == 3
    assert got.player.combo_points == 3
    assert got.player.level == 16
    assert got.player.xp == 12345
    assert got.player.xp_max == 17600
    assert got.player.money == 1_234_567_890
    assert got.player.bag_free == 7
    assert got.player.in_combat is True
    assert got.player.resting is True
    assert got.player.merchant_open is True
    assert got.player.durability_pct == pytest.approx(0.84)
    assert got.player.shapeshift_form == 1
    assert got.player.bonus_bar_offset == 0
    assert got.player.world_x == pytest.approx(-10512.25, abs=1 / WORLD_SCALE)
    assert got.player.world_y == pytest.approx(1043.5, abs=1 / WORLD_SCALE)
    assert got.player.facing == pytest.approx(2.41, abs=1e-5)

    assert got.target.exists is True
    assert got.target.name == "Défias Thug"
    assert got.target.guid == guid_hash(THUG_1)
    assert got.target.npc_id == 449
    assert got.target.level == 15
    assert got.target.health_pct == pytest.approx(90 / 300, abs=1 / BAR_W)
    assert got.target.classification == "rareelite"
    assert got.target.attacking_me is True
    assert got.target.casting is False
    assert got.target.screen_x == pytest.approx(0.0, abs=0.01)
    assert got.target.screen_y is not None

    assert got.plates_total == 2
    assert len(got.plates) == 2
    assert got.plates[1].level is None  # -1 -> "??" -> None
    assert got.plates[1].reaction == "neutral"
    assert got.plates[1].tapped is True
    assert got.slot(1).ready is True
    assert got.slot(2).cd_state == "gcd"
    assert got.slot(2).procced is True
    assert got.slot(3).cd_state == "cooling"
    assert got.slot(3).lacking_resource is True
    assert got.slot(3).is_interrupt is True
    assert got.slot(4).is_current is True
    assert got.slot(4).range_state == "none"


def test_lua_secret_values_zero_errors(lua) -> None:
    lua.execute(
        """
      S.hp = make_secret(250)
      S.hpMax = make_secret(500)
      S.pwr = make_secret(60)
      S.thp = make_secret(150)
      S.thpMax = make_secret(300)
      S.playerCast = make_secret("Fireball")
      S.targetCast = make_secret("Shadow Bolt")
      SLOTS[1].cd = { startTime = make_secret(100), duration = make_secret(15), isActive = false, isOnGCD = false }
      SLOTS[2].cd = { startTime = make_secret(100), duration = make_secret(1.5), isActive = true, isOnGCD = true }
      SLOTS[3].cd = { startTime = make_secret(100), duration = make_secret(30), isActive = true, isOnGCD = false }
      -- Secret usable & range returns on slot 4
      SLOTS[4].usable = SECRET_FLAG
      SLOTS[4].lacking = SECRET_FLAG
      SLOTS[4].rngReq = true
      SLOTS[4].inRng = SECRET_FLAG
      -- Fallback path: isActive nil, plain duration
      SLOTS[5] = {
        has = true, cd = { startTime = 0, duration = 12, isActive = nil, isOnGCD = nil },
        usable = true, lacking = false, rngReq = true, inRng = nil, spell = 0, proc = false, cur = false, int = false,
      }
      frame()
    """
    )
    img, origin = _lua_image(lua)
    got = read(img, origin)
    assert got is not None
    # StatusBar widgets still decode exact fills when Lua numbers are secret!
    assert got.player.health_pct == pytest.approx(0.5, abs=1 / BAR_W)
    assert got.player.health_max is None  # secret UnitHealthMax -> 0 -> None
    assert got.player.power_pct == pytest.approx(0.6, abs=1 / BAR_W)
    assert got.target.health_pct == pytest.approx(0.5, abs=1 / BAR_W)
    # Secret cast returns prove casting == True!
    assert got.player.casting is True
    assert got.target.casting is True
    # ActionBar cooldowns stay readable via plain isActive/isOnGCD even while duration is secret
    assert got.slot(1).cd_state == "ready"
    assert got.slot(2).cd_state == "gcd"
    assert got.slot(3).cd_state == "cooling"
    assert got.slot(4).usable is None
    assert got.slot(4).lacking_resource is None
    assert got.slot(4).range_state == "unknown"
    assert got.slot(5).cd_state == "cooling"
    assert got.slot(5).range_state == "unknown"
    # Zero Lua errors
    lua.execute("SlashCmdList.STATEBRIDGESDK('')")
    lines = list(lua.globals().PRINTED_LINES.values())
    assert any("StateBridgeSDK 0.4.1:" in line and "0 errors" in line for line in lines)


def test_lua_bonus_bar_offset_and_combat_events(lua) -> None:
    lua.execute(
        """
      S.bonus = 1
      T = 100.0
      emit_event("UNIT_SPELLCAST_SUCCEEDED", "player", "c1", 100)
      emit_event("UNIT_COMBAT", "target", "WOUND", "CRITICAL", 42, 1)
      emit_event("UNIT_COMBAT", "player", "WOUND", "", make_secret(12), 1)
      emit_event("UNIT_COMBAT", "player", "WOUND", "", make_secret(8), 8)
      emit_event("PARTY_KILL", "Player-5250-0A1B2C3D", S.guid)
      emit_event("UNIT_DIED", S.guid)
      emit_event("UI_ERROR_MESSAGE", 1, "Target needs to be in front of you.")
      S.falling = true
      frame()
      T = 101.0
      S.falling = false
      S.popup = true
      frame()
    """
    )
    img, origin = _lua_image(lua)
    got = read(img, origin)
    assert got is not None
    assert got.player.bonus_bar_offset == 1
    assert got.slot(1).procced is True  # slot 73 (spell 201)
    assert got.events.strikes_seq == 1
    assert got.events.strike_outcome == "landed"
    assert got.events.strike_crit is True
    assert got.events.incoming_hits_seq == 1
    assert got.events.incoming_nature_seq == 1
    assert got.events.kills_seq == 1
    assert got.events.target_deaths_seq == 1
    assert got.player.error_seq == 1
    assert got.player.popup_shown is True
    assert got.motion.falls_seq == 1
    assert got.motion.last_fall_s == pytest.approx(1.0)

    # Bonus bar 2 -> slot 85 (interrupt + lacking resource)
    lua.execute("S.bonus = 2; frame()")
    img2, origin2 = _lua_image(lua)
    got2 = read(img2, origin2)
    assert got2 is not None
    assert got2.player.bonus_bar_offset == 2
    assert got2.slot(1).is_interrupt is True
    assert got2.slot(1).lacking_resource is True


def test_wire2_loss_wrap_and_reacquisition() -> None:
    from wow_sdk.capture import Frame
    from wow_sdk.statebridge import COMMIT, cell_rect

    clock = ManualClock()
    worker = StateBridgeWorker(Latest(), Latest(), clock)
    state = _sample_state()
    identity = object()

    def push(frame_id, counter, *, session=1, crop=False, partial=False, future=False, source=identity):
        image = _frame()
        origin = render(image, replace(state, counter=counter, session=session))
        if crop:
            image = image[:, :400]
        if partial:
            x, y, w, h = cell_rect(origin, COMMIT)
            image[y:y + h, x:x + w] = 0
        worker._process(Frame(frame_id, clock.mono_ns() + int(future), 0, image, capture_identity=source))

    push(1, 0xFFFFFF)
    assert worker.last_good is not None and not worker.advanced
    push(2, 0)
    assert worker.advanced
    clock.advance(1_000_000_000)
    push(3, 0)
    assert worker.last_good.t_mono_ns == 0
    clock.advance(600_000_000)
    push(4, 0)
    assert worker.fault == "stale_perception" and worker.states.get()[1] is None
    push(5, 1)
    assert not worker.advanced
    push(6, 2, crop=True)
    assert worker.fault == "decode_loss"
    push(7, 3, partial=True)
    assert worker.fault == "decode_loss"
    push(8, 4, future=True)
    assert worker.fault == "stale_perception"
    push(9, 5)
    push(10, 6)
    assert worker.advanced
    push(11, 1, session=2)
    assert not worker.advanced and worker.fault is None
    push(12, 2, session=2, source=object())
    assert not worker.advanced


def test_idle_chat_can_remain_shown_and_active(lua) -> None:
    lua.execute("""
        NUM_CHAT_WINDOWS = 1
        ChatFrame1EditBox = {
            IsShown = function() return true end,
            HasFocus = function() return false end,
        }
        ChatEdit_GetActiveWindow = function() return ChatFrame1EditBox end
    """)
    for setup, expected in [
        ("", False),
        ("ChatFrame1EditBox.HasFocus = function() return true end", True),
        ("ChatFrame1EditBox.HasFocus = nil", None),
    ]:
        lua.execute(setup + "; T = T + 0.13; frame()")
        image, origin = _lua_image(lua)
        state = read(image, origin)
        assert state is not None and state.chat_edit_open is expected


def test_wire2_real_lua_optional_fields_and_chat(lua) -> None:
    from wow_sdk.capture import Frame

    lua.execute("""
        NUM_CHAT_WINDOWS = 2
        ChatFrame1EditBox = { HasFocus = function() return false end }
        ChatFrame2EditBox = { HasFocus = function() return true end }
        local guid, hp, max, exists = UnitGUID, UnitHealth, UnitHealthMax, UnitExists
        local partner = "Player-Partner"
        function UnitGUID(u)
          if u == "party1" then return partner end
          if u:match("^party") then return nil end
          return guid(u)
        end
        function UnitExists(u)
          if u == "party1" or u == "party1target" then return true end
          if u:match("^party") then return false end
          return exists(u)
        end
        function UnitHealth(u)
          if u:match("^party") then return make_secret(72) end
          return hp(u)
        end
        function UnitHealthMax(u)
          if u:match("^party") then return make_secret(100) end
          return max(u)
        end
        function UnitIsGroupLeader(u) return false end
        function GetNumSubgroupMembers() return 1 end
        function replacePartner() partner = "Player-Replacement" end
        function chat(text, sender)
          emit_event("CHAT_MSG_PARTY", text, "short name", nil, nil, nil, nil, nil, nil, nil, nil, nil, sender)
        end
        T = 100
        chat(string.rep("a", 179) .. "é", "Player-Partner")
        frame()
    """)
    clock = ManualClock()
    worker = StateBridgeWorker(Latest(), Latest(), clock)
    for i in range(12):
        lua.execute("T = T + 0.13; frame()" if i else "frame()")
        image, _ = _lua_image(lua)
        worker._process(Frame(i + 1, clock.mono_ns(), 0, image))
        clock.advance(130_000_000)
    assert worker.advanced
    got = worker.states.get()[1]
    assert got is not None and got.chat_edit_open is True
    assert got.leader is not None and got.leader.source == "first_party_member"
    assert got.leader.health_pct == pytest.approx(0.72)
    assert got.leader.target is not None and got.leader.target.guid is None
    (message,) = worker.messages.drain()
    assert message.text == "a" * 179 and message.truncated
    assert message.matches_leader is True and message.own is False
    assert worker.messages.drain() == ()
    assert len(worker.messages.recent()) == 1

    lua.execute("""
        replacePartner()
        ChatFrame2EditBox.HasFocus = function() error("bad edit frame") end
        C_ActionBar.GetActionBarPage = function() return nil end
        GetActionBarPage = nil
        NS.paintChat = function(write) write(89, 4); error("partial chat paint") end
        T = T + 0.13; frame()
    """)
    image, origin = _lua_image(lua)
    lost = read(image, origin)
    assert lost is not None and lost.chat_edit_open is None and not lost.chat_transport_valid
    assert not lost.action_bar_valid and lost.action_page is None and not lost.slot(1).has_action
    assert lost.roster_generation != got.roster_generation

    # Inject a fault in a core paint group after magic was previously committed.
    lua.execute("BARS_MADE[1].Hide = function() error('broken widget') end; frame()")
    image, origin = _lua_image(lua)
    assert read(image, origin) is None


def test_legacy_strip_stops_sdk_before_paint(lua):
    strip = next(f for f in lua.globals().ALL.values() if f.OnUpdate)
    lua.execute("StateBridgeStrip = {}; function print(msg) warning = msg end; frame()")
    assert strip.shown is False
    assert strip.OnUpdate is None
    assert "Disable the old StateBridge" in lua.globals().warning


def test_forever_surname(lua):
    lua.execute("""
        function UnitIsPlayer() return true end
        function UnitName() return "Theodore", surname end
        surname = "Oakheart"
    """)
    for surname, expected in [("Oakheart", "Theodore Oakheart"), ("", "Theodore"), (None, "Theodore")]:
        lua.globals().surname = surname
        lua.execute("frame()")
        state = read(*_lua_image(lua))
        assert state is not None and state.target.name == expected


def test_quest_pages_lifecycle(lua):
    from wow_sdk.capture import Frame

    lua.execute("""
        ids = {41, 42}
        done = {9,8,7,6,5,4,3,2,1}
        C_QuestLog = {
          GetNumQuestLogEntries = function() return #ids + 1, #ids end,
          GetInfo = function(i)
            if i == 1 then return {isHeader=true} end
            return {questID=ids[i-1]}
          end,
          GetQuestObjectives = function(id)
            return {{numFulfilled=have or 0,numRequired=5}, {numRequired=5000}}
          end,
          IsComplete = function(id) return id == 41 end,
          IsFailed = function(id) return id == 42 end,
          GetAllCompletedQuestIDs = function() return done end
        }
        shown = true
        QuestFrame = {IsShown = function() return shown end}
        function GetQuestID() return 41 end
    """)
    clock = ManualClock()
    worker = StateBridgeWorker(Latest(), Latest(), clock)

    def sample(t, identity="game"):
        lua.globals().T = t
        lua.execute("frame()")
        image, _ = _lua_image(lua)
        worker._process(Frame(int(t * 100), clock.mono_ns(), 0, image, capture_identity=identity))
        state = worker.last_good
        assert state and state.quests and state.player.health_pct is not None
        return state.quests

    first = sample(100)
    assert first.log is None and first.completed is None and first.dialog_id == 41
    assert sample(100.17).log is None  # missed page one
    q = sample(100.26)
    assert q.completed == tuple(range(1, 10))
    assert q.log and [v.id for v in q.log] == [41, 42]
    assert q.log[0].complete and q.log[1].failed
    assert q.log[0].objectives[0].have == 0
    assert q.log[1].objectives[1].need is None
    assert sample(100.34, "other").log is None
    lua.execute("ids = {42}; shown = false; have = 4")
    changed = sample(101, "other")
    assert changed.log and changed.log[0].objectives[0].have == 4
    assert changed.dialog_open is False and changed.dialog_id is None
    lua.execute("ids = {}; done = {}")
    empty = sample(132, "other")
    assert empty.log == () and empty.completed == ()
    lua.execute("C_QuestLog = nil")
    unknown = sample(165, "other")
    assert unknown.log is None and unknown.completed is None


def test_a_log_that_was_empty_since_login_is_empty_not_unreadable(lua):
    lua.execute("""
        C_QuestLog = {
          GetNumQuestLogEntries = function() return 0, 0 end,
          GetAllCompletedQuestIDs = function() return {} end
        }
        T = 100
        frame()
    """)
    state = read(*_lua_image(lua))
    assert state is not None and state.quests is not None
    assert state.quests.log == () and state.quests.completed == ()
    lua.execute("C_QuestLog.GetNumQuestLogEntries = function() error('not loaded') end; T = 101; frame()")
    broken = read(*_lua_image(lua))
    assert broken is not None and broken.quests is not None and broken.quests.log is None


def test_bad_quest_extension_never_invalidates_core(lua):
    from wow_sdk.statebridge import read_words

    lua.execute("frame()")
    image, origin = _lua_image(lua)
    words = read_words(image, origin)
    assert decode(words, {}).quests is not None
    words[107] ^= 1
    assert decode(words, {}).quests is None
    assert decode(words[:103], {}).quests is None



def test_fixed_party_bindings(lua):
    lua.execute("""
        local create = CreateFrame
        bound = {}
        function CreateFrame(kind, name, parent, template)
          local button = create(kind)
          function button:UnregisterEvent() end
          if kind == "Frame" then return button end
          assert(kind == "Button")
          button.name, button.secure = name, template == "SecureActionButtonTemplate"
          function button:RegisterForClicks(...) self.clicks = table.concat({...}, ",") end
          function button:SetAttribute(k, v) assert(self.secure and not locked); self[k] = v end
          return button
        end
        locked = true
        function InCombatLockdown() return locked end
        function SetOverrideBindingClick(button, priority, key, name, click)
          assert(not locked and priority and name == button.name and click == "LeftButton" and not bound[key])
          bound[key] = button
        end
        function SetOverrideBinding(_, priority, key, command) assert(not locked and priority); bound[key] = command end
    """)
    lua.globals().BINDINGS_SRC = ADDON_LUA.with_name("Bindings.lua").read_text()
    lua.execute('assert(load(BINDINGS_SRC))("StateBridgeSDK", NS)')
    lua.execute('emit_event("PLAYER_LOGIN"); assert(next(bound) == nil and not NS.bindingsReady)')
    lua.execute('locked=false; emit_event("PLAYER_REGEN_ENABLED"); assert(NS.bindingsReady)')
    bound = dict(lua.globals().bound)
    assert bound.pop("F12") == "INTERACTTARGET"
    macros = {key: b.macrotext.removeprefix("/cancelform [form]\n") for key, b in bound.items() if b.secure}
    assert all(b.type == "macro" for b in bound.values() if b.secure)
    assert macros == {
        "F1": "/cast [@player] Healing Touch",
        "F2": "/cast [@player] Rejuvenation",
        "F3": "/cast [@party1,help,nodead] Mark of the Wild",
        "F4": "/cast [@player] Mark of the Wild",
        "F5": "/cast [@party1,help,nodead] Thorns",
        "F6": "/assist [@party1,exists]",
        "F7": "/cast [@target,harm,nodead] Moonfire",
        "F8": "/cast [@party1,help,nodead] Healing Touch",
        "F9": "/cast [@party1,help,nodead] Rejuvenation",
        "F10": "/follow party1",
        "F11": "/cast [@target,harm,nodead] Wrath",
        "[": "/cast [@party1,help,dead] Rebirth",
        ",": "/cast [@party1,help,nodead] Cure Poison",
        ".": "/cast [@player] Cure Poison",
        "\\": "",
        "-": "/stopcasting",
    }
    # Plain buttons fire once, on key down, and reach the companion handlers.
    assert {key: b.clicks for key, b in bound.items() if not b.secure} == dict.fromkeys(
        ["`", "BACKSPACE", "9", "=", "0"], "AnyDown")
    lua.execute("NS.offerNext = function() STEPPED = true end; bound['`']:OnClick(); assert(STEPPED)")
    lua.execute("NS.setDrink(159)")
    assert bound["\\"].macrotext == "/use item:159"
    lua.execute("NS.setDrink(nil)")
    assert bound["\\"].macrotext == ""
    # Every key the addon binds must exist in the SDK's key table.
    from wow_sdk.keys import VK

    assert {key.lower() for key in dict(lua.globals().bound)} <= VK.keys()
    assert N_CELLS == 277
