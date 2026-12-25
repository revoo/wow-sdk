-- StateBridgeSDK wire 2: 103 core cells, 28 optional Q1 cells and 146 optional companion cells in four rows,
-- five bars and nameplate markers.
-- Layout matches wow_sdk/statebridge.py (PROTOCOL_MAGIC = 0x534402). Reads only; sends no input.

local ADDON, NS = ...
local VERSION = "0.4.1"

local CFG = {
  CELL = 8, MARGIN = 4, BAR_W = 500, BAR_H = 10, BAR_GAP = 4, MARK = 8,
  MAX_PLATES = 10, PLATE_CELLS = 3, NAME_CELLS = 11, N_CELLS = 277, COMPANION = 131, BASE_CELLS = 83,
  NAME_HOLD = 0.1, FALL_MIN_S = 0.3, GCD_MAX = 1.5, WORLD_SCALE = 16,
  FULL24 = 16777215, TWO24 = 16777216, PROTOCOL_MAGIC = 0x534402,
  SKIN_LINE = 393, SKINNABLE = UNIT_SKINNABLE_LEATHER or "Skinnable",
  ANCHORS = { {255, 0, 255}, {255, 255, 0}, {0, 255, 128} },
  BAR_BG = { 48, 0, 96 },
  BAR_FILL = { {0, 255, 0}, {255, 255, 0}, {255, 0, 0}, {0, 255, 255}, {255, 128, 0} },
  CLASSES = { normal = 1, elite = 2, rare = 3, rareelite = 4, worldboss = 5, trivial = 6, minus = 7 },
  OUTCOMES = { WOUND = 1, MISS = 2, DODGE = 3, PARRY = 4, BLOCK = 5, RESIST = 6, ABSORB = 6, DEFLECT = 6, REFLECT = 6, IMMUNE = 7, EVADE = 7 },
  CAST_START = { UNIT_SPELLCAST_START = true, UNIT_SPELLCAST_CHANNEL_START = true },
  CAST_END = { UNIT_SPELLCAST_STOP = true, UNIT_SPELLCAST_CHANNEL_STOP = true, UNIT_SPELLCAST_INTERRUPTED = true, UNIT_SPELLCAST_FAILED = true },
}
local IDX = {
  PROTOCOL = 3, COUNTER = 4, FLAGS = 5, SMALL = 6, HEALTH_MAX = 7, POWER_MAX = 8,
  MAP_ID = 9, MAP_X = 10, MAP_Y = 11, WORLD_X = 12, WORLD_Y = 13, FACING = 14,
  XP = 15, XP_MAX = 16, MONEY_LO = 17, MONEY_HI = 18,
  TARGET_NAME = 19, TARGET_GUID = 30, TARGET_NPC_ID = 31, TARGET_META = 32,
  MOTION = 33, EVENTS = 34, COMBAT_IO = 35, ACTION_BAR = 36,
  PLATE_COUNT = 40, PLATES = 41, PLATE_NAME_GUID = 71, PLATE_NAME = 72,
}
local COMBO = (Enum and Enum.PowerType and Enum.PowerType.ComboPoints) or 4
local MANA = (Enum and Enum.PowerType and Enum.PowerType.Mana) or 0
local NATURE = 8

-- Secret value guards --------------------------------------------------------
local function secret(v)
  if issecretvalue == nil then return false end
  local ok, s = pcall(issecretvalue, v)
  return not ok or s == true
end

local function get(fn, ...)
  if type(fn) ~= "function" then return nil end
  local ok, v = pcall(fn, ...)
  if not ok or secret(v) or v == nil then return nil end
  return v
end

local function int(v) return (type(v) == "number") and math.floor(v + 0.5) or 0 end
local function clamp(v, lo, hi) v = int(v); if v < lo then return lo elseif v > hi then return hi end return v end
local function clamp24(v) return clamp(v, 0, CFG.FULL24) end
local function clamp12(v) return clamp(v, 0, 4095) end

local function two(obj, method)
  if type(obj) ~= "table" or type(obj[method]) ~= "function" then return nil end
  local ok, a, b = pcall(obj[method], obj)
  if ok and type(a) == "number" and type(b) == "number" and not secret(a) and not secret(b) then return a, b end
  return nil
end

local function hash24(s)
  local h = 0
  for i = 1, #s do h = (h * 31 + string.byte(s, i)) % CFG.TWO24 end
  return h
end

local function markColour(i) return 40, 200, 24 + 20 * i end

-- Runtime state --------------------------------------------------------------
local st = {
  counter = 0, errors = 0, markErr = nil, lastErr = 0, errSeq = 0,
  castEvents = false, castSeen = false,
  kills = 0, targetDeaths = 0, swingKnown = false, swinging = false,
  castsOk = 0, castsFailed = 0,
  strikes = 0, strikeOutcome = 0, strikeCrit = false,
  pendingCastT = -1, pendingHitT = -1, pendingHitOutcome = 0, pendingHitCrit = false,
  inHits = 0, inNature = 0, falls = 0, lastFallSteps = 0, fallSince = nil,
  merchantOpen = false, gossipOpen = false, lootOpen = false,
  corpse = { guid = nil, at = -1, loot = nil, near = nil, skin = nil },
  skinner = nil, skinnerAt = -100, durability = nil, durabilityAt = -100, scanTip = nil,
}

-- Corpse, bags & durability --------------------------------------------------
local function bagFree()
  local total, fn = 0, C_Container and C_Container.GetContainerNumFreeSlots or GetContainerNumFreeSlots
  for bag = 0, 4 do total = total + int(get(fn, bag)) end
  return total
end

local function knowsSkinning()
  local name = SKINNING or "Skinning"
  if GetProfessions and GetProfessionInfo then
    local ok, p1, p2 = pcall(GetProfessions)
    if ok then
      for _, idx in pairs({ p1, p2 }) do
        local okI, pname, _, _, _, _, _, line = pcall(GetProfessionInfo, idx)
        if okI and (line == CFG.SKIN_LINE or pname == name) then return true end
      end
      return false
    end
  end
  if GetNumSkillLines and GetSkillLineInfo then
    local ok, n = pcall(GetNumSkillLines)
    if ok and type(n) == "number" then
      for i = 1, n do local okI, sname = pcall(GetSkillLineInfo, i); if okI and sname == name then return true end end
      return false
    end
  end
  return nil
end

local function tooltipSays(unit, text)
  if C_TooltipInfo and C_TooltipInfo.GetUnit then
    local ok, data = pcall(C_TooltipInfo.GetUnit, unit)
    if ok and type(data) == "table" and type(data.lines) == "table" then
      local readable = false
      for _, line in ipairs(data.lines) do
        local t = type(line) == "table" and line.leftText
        if type(t) == "string" and not secret(t) then readable = true; if t == text then return true end end
      end
      if readable then return false end
    end
  end
  st.scanTip = st.scanTip or CreateFrame("GameTooltip", "StateBridgeSDKScanTip", nil, "GameTooltipTemplate")
  local ok = pcall(function() st.scanTip:SetOwner(WorldFrame, "ANCHOR_NONE"); st.scanTip:ClearLines(); st.scanTip:SetUnit(unit) end)
  if not ok then return nil end
  local okN, n = pcall(function() return st.scanTip:NumLines() end)
  if not okN or type(n) ~= "number" or secret(n) then return nil end
  for i = 1, n do
    local fs = _G["StateBridgeSDKScanTipTextLeft" .. i]
    if fs and get(fs.GetText, fs) == text then return true end
  end
  return false
end

local function corpseFacts(guid)
  local now = get(GetTime) or 0
  if guid == st.corpse.guid and now - st.corpse.at < 0.25 then return st.corpse.loot, st.corpse.near, st.corpse.skin end
  st.corpse.guid, st.corpse.at, st.corpse.loot, st.corpse.near = guid, now, nil, nil
  if type(CanLootUnit) == "function" then
    local ok, hasLoot, canLoot = pcall(CanLootUnit, guid)
    if ok and type(hasLoot) == "boolean" and not secret(hasLoot) then
      st.corpse.loot = hasLoot
      if hasLoot and type(canLoot) == "boolean" and not secret(canLoot) then st.corpse.near = canLoot end
    end
  end
  if now - st.skinnerAt > 10 then st.skinner, st.skinnerAt = knowsSkinning(), now end
  local says = tooltipSays("target", CFG.SKINNABLE)
  if says == false or st.skinner == false then st.corpse.skin = false
  elseif says == true and st.skinner == true then st.corpse.skin = true
  else st.corpse.skin = nil end
  return st.corpse.loot, st.corpse.near, st.corpse.skin
end

local function lowestDurability()
  local now = get(GetTime) or 0
  if now - st.durabilityAt < 1 then return st.durability end
  st.durabilityAt = now
  local low = nil
  if type(GetInventoryItemDurability) == "function" then
    for slot = 1, 19 do
      local ok, cur, top = pcall(GetInventoryItemDurability, slot)
      if ok and type(cur) == "number" and type(top) == "number" and top > 0 and not secret(cur) and not secret(top) then
        local d = cur / top; if low == nil or d < low then low = d end
      end
    end
  end
  st.durability = low
  return low
end

-- Pixel surface construction -------------------------------------------------
local strip, physH
local cells, markers, bars, painted = {}, {}, {}, {}

local function noSnap(tex)
  if tex.SetSnapToPixelGrid then tex:SetSnapToPixelGrid(false) end
  if tex.SetTexelSnappingBias then tex:SetTexelSnappingBias(0) end
end

local function rgb(tex, c) tex:SetColorTexture(c[1] / 255, c[2] / 255, c[3] / 255, 1) end

local function word(i, v)
  v = clamp24(v)
  if painted[i] == v then return end
  painted[i] = v
  cells[i]:SetColorTexture((v % 256) / 255, (math.floor(v / 256) % 256) / 255, (math.floor(v / 65536) % 256) / 255, 1)
end

-- Forever (interface 16001) returns a player's surname as the second result.
local function unitName(unit)
  local ok, first, last = pcall(UnitName, unit)
  if not ok or secret(first) or type(first) ~= "string" then return nil end
  if not secret(last) and type(last) == "string" and last ~= "" and get(UnitIsPlayer, unit) then
    return first .. " " .. last
  end
  return first
end

local function writeName(base, name)
  name = type(name) == "string" and name or ""
  for i = 0, CFG.NAME_CELLS - 1 do
    local a, b, c = string.byte(name, 3 * i + 1, 3 * i + 3)
    word(base + i, (a or 0) + (b or 0) * 256 + (c or 0) * 65536)
  end
end

local function build()
  physH = select(2, GetPhysicalScreenSize())
  strip = CreateFrame("Frame", "StateBridgeSDKStrip", UIParent)
  strip:SetIgnoreParentScale(true)
  strip:SetScale(768 / physH)
  strip:SetFrameStrata("TOOLTIP")
  strip:SetFrameLevel(9000)
  strip:SetSize(CFG.BASE_CELLS * CFG.CELL, 102)
  strip:SetPoint("BOTTOMLEFT", UIParent, "BOTTOMLEFT", CFG.MARGIN, CFG.MARGIN)
  for i = 0, CFG.N_CELLS - 1 do
    local t = strip:CreateTexture(nil, "ARTWORK"); t:SetSize(CFG.CELL, CFG.CELL)
    -- Row 0 sits under the bars. Rows 1..3 stack above them. The companion block starts its own row.
    local column, y = i, 0
    if i >= CFG.COMPANION then
      column = i - CFG.COMPANION
      y = 86 + math.floor(column / CFG.BASE_CELLS) * CFG.CELL
      column = column % CFG.BASE_CELLS
    elseif i >= CFG.BASE_CELLS then column, y = i - CFG.BASE_CELLS, 78 end
    t:SetPoint("BOTTOMLEFT", strip, "BOTTOMLEFT", column * CFG.CELL, y)
    noSnap(t); rgb(t, CFG.ANCHORS[i + 1] or { 0, 0, 0 }); cells[i] = t
  end
  for i = 0, CFG.MAX_PLATES - 1 do
    local m = CreateFrame("Frame", nil, UIParent)
    m:SetIgnoreParentScale(true); m:SetScale(768 / physH); m:SetSize(CFG.MARK, CFG.MARK); m:SetFrameStrata("TOOLTIP")
    local t = m:CreateTexture(nil, "ARTWORK"); t:SetAllPoints(m); noSnap(t); rgb(t, { markColour(i) })
    m:Hide(); markers[i] = m
  end
  for k, fill in ipairs(CFG.BAR_FILL) do
    local b = CreateFrame("StatusBar", nil, strip); b:SetSize(CFG.BAR_W, CFG.BAR_H)
    b:SetPoint("BOTTOMLEFT", strip, "BOTTOMLEFT", 0, CFG.CELL + CFG.BAR_GAP + (k - 1) * (CFG.BAR_H + CFG.BAR_GAP))
    b:SetStatusBarTexture("Interface\\Buttons\\WHITE8X8"); b:SetStatusBarColor(fill[1] / 255, fill[2] / 255, fill[3] / 255, 1)
    local tex = b:GetStatusBarTexture(); if tex then noSnap(tex) end
    local bg = b:CreateTexture(nil, "BACKGROUND"); bg:SetAllPoints(b); noSnap(bg); rgb(bg, CFG.BAR_BG)
    b:SetMinMaxValues(0, 1); b:SetValue(0); b:Hide(); bars[k] = b
  end
end

local function feed(b, maxFn, valueFn)
  if pcall(function() b:SetMinMaxValues(0, maxFn()); b:SetValue(valueFn()) end) then b:Show() else b:Hide() end
end

local function castCall(fn, unit)
  if type(fn) ~= "function" then return nil end
  local ok, name = pcall(fn, unit)
  if not ok then return nil end
  return secret(name) or (name ~= nil)
end

local function playerCasting() return (castCall(UnitCastingInfo, "player") == true) or (castCall(UnitChannelInfo, "player") == true) end

local function targetCasting()
  local c, ch = castCall(UnitCastingInfo, "target"), castCall(UnitChannelInfo, "target")
  if c or ch then return true elseif c ~= nil and ch ~= nil then return false end
  if st.castEvents then return st.castSeen end
end

local function targetMana()
  local m = get(UnitPowerMax, "target", MANA)
  if type(m) == "number" then return m > 0 end
end

local function attackingMe(unit)
  local isUs, status = get(UnitIsUnit, unit .. "target", "player"), UnitThreatSituation and get(UnitThreatSituation, "player", unit)
  if type(status) == "number" and status >= 2 then return true end
  if type(isUs) == "boolean" then return isUs end
  if type(status) == "number" then return false end
end

local function unitInfo(unit)
  local info = 0
  local function bit(b, on) if on then info = info + 2 ^ b end end
  local level = int(get(UnitLevel, unit)); if level < 0 or level > 255 then level = 0 end
  local r, reaction = get(UnitReaction, unit, "player"), 0
  if type(r) == "number" then reaction = (r <= 3 and 1) or (r == 4 and 2) or 3 end
  info = level + reaction * 256
  bit(10, get(UnitCanAttack, "player", unit)); bit(11, get(UnitIsDead, unit))
  bit(12, get(UnitAffectingCombat, unit)); bit(13, get(UnitIsPlayer, unit)); bit(16, get(UnitIsTapDenied, unit))
  local guid, hash = get(UnitGUID, unit), 0
  if type(guid) == "string" and guid ~= "" then bit(14, true); hash = hash24(guid) end
  return info, hash, guid
end

local function parseNpcId(guid)
  if type(guid) ~= "string" then return 0 end
  local kind, id = guid:match("^(%a+)%-[^%-]+%-[^%-]+%-[^%-]+%-[^%-]+%-(%d+)%-")
  return (kind == "Creature" or kind == "Vehicle") and (tonumber(id) or 0) or 0
end

local function breath()
  if type(GetMirrorTimerInfo) ~= "function" then return nil end
  for i = 1, 3 do
    local ok, timer, value, _, scale, paused = pcall(GetMirrorTimerInfo, i)
    if ok and timer == "BREATH" and type(value) == "number" and not secret(value) and (scale or 0) < 0 and not paused then
      return value / 1000
    end
  end
end

local function pairBits(v, lo)
  return (type(v) == "boolean" and not secret(v)) and (2 ^ lo + (v and 2 ^ (lo + 1) or 0)) or 0
end

-- 8-slot C_ActionBar encoder (cells 36..39) ----------------------------------
local function actionSlotBits(slot, hasTarget)
  local ab = C_ActionBar
  if get((ab and ab.HasAction) or HasAction, slot) ~= true then return 0 end
  local v, cd = 1, 0
  local info = get((ab and ab.GetActionCooldown) or GetActionCooldown, slot)
  if type(info) == "table" then
    local okA, active, onGcd = pcall(function() return info.isActive, info.isOnGCD end)
    if okA and type(active) == "boolean" and not secret(active) then
      cd = (not active and 1) or (type(onGcd) == "boolean" and not secret(onGcd) and onGcd and 2) or 3
    else
      local okD, dur = pcall(function() return info.duration end)
      if okD and type(dur) == "number" and not secret(dur) then cd = (dur > CFG.GCD_MAX and 3) or (dur > 0 and 2) or 1 end
    end
  end
  v = v + cd * 2
  local usableFn = (ab and ab.IsUsableAction) or IsUsableAction
  if type(usableFn) == "function" then
    local okU, usable, lacking = pcall(usableFn, slot)
    if okU and type(usable) == "boolean" and not secret(usable) then
      v = v + 8 + (usable and 16 or 0)
      if type(lacking) == "boolean" and not secret(lacking) and lacking then v = v + 32 end
    end
  end
  local rng = 0
  if hasTarget then
    local hasRngFn, hasRng = ab and ab.HasRangeRequirements, nil
    if type(hasRngFn) == "function" then hasRng = get(hasRngFn, slot) end
    if hasRng ~= false then
      local inRng = get((ab and ab.IsActionInRange) or IsActionInRange, slot, "target")
      rng = (inRng == true and 1) or (inRng == false and 2) or 3
    end
  end
  v = v + rng * 64
  local sid = ab and get(ab.GetSpell, slot)
  if type(sid) == "number" and sid > 0 and C_SpellActivationOverlay and get(C_SpellActivationOverlay.IsSpellOverlayed, sid) == true then
    v = v + 256
  end
  if get((ab and ab.IsCurrentAction) or IsCurrentAction, slot) == true
      or get((ab and ab.IsAutoRepeatAction) or IsAutoRepeatAction, slot) == true then v = v + 512 end
  if ab and get(ab.IsInterruptAction, slot) == true then v = v + 1024 end
  return v
end

local function actionIndex(v, lo, hi)
  if type(v) == "number" and v >= lo and v <= hi and v == math.floor(v) then return v end
end

local function paintActionBar(hasTarget, page, bonus)
  local base = bonus and ((bonus > 0 and 72 + (bonus - 1) * 12) or (page and (page - 1) * 12))
  for c = 0, 3 do
    local bits = base and (actionSlotBits(base + c * 2 + 1, hasTarget)
      + actionSlotBits(base + c * 2 + 2, hasTarget) * 4096) or 0
    word(IDX.ACTION_BAR + c, bits)
  end
  return base ~= nil
end

-- Nameplates (cells 40..82) --------------------------------------------------
local function plateCells(plate, unit)
  local info, hash = unitInfo(unit)
  local att = attackingMe(unit)
  if att ~= nil then info = info + 2 ^ 20 + (att and 2 ^ 21 or 0) end
  info = info + pairBits(get(UnitIsUnit, unit .. "target", "party1"), 22)
  info = info + (CFG.CLASSES[get(UnitClassification, unit)] or 0) * 2 ^ 17
  local size, w, h = 0, two(plate, "GetSize")
  local scale = get(plate.GetEffectiveScale, plate)
  if w and type(scale) == "number" then
    local k = scale * physH / 768
    info = info + 2 ^ 15; size = clamp12(w * k) + clamp12(h * k) * 4096
  end
  return size, info, hash
end

local function pin(m, plate)
  local ok, err = pcall(function() m:ClearAllPoints(); m:SetPoint("BOTTOM", plate, "TOP", 0, 0) end)
  if ok then m:Show() return end
  m:Hide()
  if not st.markErr then st.markErr = tostring(err); print("|cffff5555StateBridgeSDK: can't pin marker: " .. st.markErr) end
end

local function paintPlates()
  local list, n, units = (C_NamePlate and get(C_NamePlate.GetNamePlates)) or {}, 0, {}
  for _, plate in ipairs(type(list) == "table" and list or {}) do
    local unit = plate.namePlateUnitToken or (plate.UnitFrame and plate.UnitFrame.unit)
    if unit and not get(UnitIsUnit, unit, "player") then
      n = n + 1
      if n <= CFG.MAX_PLATES then
        local base, a, b, c = IDX.PLATES + (n - 1) * CFG.PLATE_CELLS, plateCells(plate, unit)
        word(base, a); word(base + 1, b); word(base + 2, c); pin(markers[n - 1], plate); units[n] = unit
      end
    end
  end
  word(IDX.PLATE_COUNT, n)
  for i = IDX.PLATES + math.min(n, CFG.MAX_PLATES) * CFG.PLATE_CELLS, IDX.PLATE_NAME_GUID - 1 do word(i, 0) end
  for i = math.min(n, CFG.MAX_PLATES), CFG.MAX_PLATES - 1 do markers[i]:Hide() end
  local unit = #units > 0 and units[math.floor((get(GetTime) or 0) / CFG.NAME_HOLD) % #units + 1]
  local guid, name = unit and get(UnitGUID, unit), unit and unitName(unit)
  if type(guid) == "string" and guid ~= "" and type(name) == "string" then
    word(IDX.PLATE_NAME_GUID, hash24(guid)); writeName(IDX.PLATE_NAME, name)
  else
    word(IDX.PLATE_NAME_GUID, 0); writeName(IDX.PLATE_NAME, "")
  end
end

-- Per-frame paint ------------------------------------------------------------
local function frameOpen(frame, evFlag)
  if frame and frame.IsShown then return get(frame.IsShown, frame) == true or evFlag end
  return evFlag
end

local serial, generation = nil, 0
local signature, pairedUnit, pairedGuid, pairedIndex, leaderSource
local rosterEvent = false

local function guidOf(unit)
  local guid = get(UnitGUID, unit)
  return (type(guid) == "string" and guid ~= "") and guid or nil
end

local function updateRoster()
  local fallback, selected, leaderCount, found = nil, nil, 0, 0
  local uncertain, unknownGuid = get(IsInRaid) == true, false
  local guids, stamp, seen = {}, {}, {}
  for i = 1, 4 do
    local unit = "party" .. i
    local guid = guidOf(unit)
    if get(UnitExists, unit) == true then
      local leader = get(UnitIsGroupLeader, unit)
      found = found + 1
      fallback = fallback or i
      if type(leader) ~= "boolean" then uncertain = true end
      if leader == true then selected, leaderCount = i, leaderCount + 1 end
      stamp[i] = (guid or "?") .. (leader == true and "+" or "-")
      guids[i] = guid
      if guid and seen[guid] then uncertain = true end
      if guid then seen[guid] = true else unknownGuid = true end
    else
      stamp[i] = ""
    end
  end
  local num = get(GetNumSubgroupMembers)
  if type(num) == "number" and num ~= found then uncertain = true end
  local source = 0
  if uncertain or leaderCount > 1 then
    source, selected = 3, nil
  elseif selected then
    source = 1
  elseif fallback then
    source, selected = 2, fallback
  end
  local nextStamp = table.concat(stamp, ";") .. ":" .. source
  if nextStamp ~= signature or rosterEvent and unknownGuid then
    generation = (generation + 1) % 256
    signature = nextStamp
    NS.resetChat()
  end
  rosterEvent = false
  pairedIndex, leaderSource = selected, source
  pairedUnit, pairedGuid = selected and "party" .. selected, selected and guids[selected]
end

function NS.chatIdentities()
  updateRoster()
  return pairedGuid, guidOf("player")
end

local function paintLeader()
  local info = leaderSource + (pairedIndex or 0) * 4 + generation * 32
  if not pairedUnit then word(85, info); return end
  local u, t = pairedUnit, pairedUnit .. "target"
  local targetExists = get(UnitExists, t)
  info = info + pairBits(get(UnitIsDead, u), 13) + pairBits(get(UnitIsGhost, u), 15)
    + pairBits(get(UnitAffectingCombat, u), 17) + pairBits(targetExists, 19)
  if pairedGuid then info = info + 2 ^ 21; word(86, hash24(pairedGuid)) end
  feed(bars[4], function() return UnitHealthMax(u) end, function() return UnitHealth(u) end)
  if targetExists == true then
    local guid = guidOf(t)
    if guid then info = info + 2 ^ 22; word(87, hash24(guid)) end
    local facts = {get(UnitCanAttack, "player", t), get(UnitIsDead, t), get(UnitIsGhost, t),
      get(UnitAffectingCombat, t), get(UnitIsPlayer, t), get(UnitIsTapDenied, t)}
    local flags = 0
    for i = 1, 6 do
      if type(facts[i]) == "boolean" then
        flags = flags + 2 ^ (i + 7) + (facts[i] and 2 ^ (i - 1) or 0)
      end
    end
    word(88, flags)
    feed(bars[5], function() return UnitHealthMax(t) end, function() return UnitHealth(t) end)
  end
  word(85, info)
end

local function editBits()
  -- Forever can leave an idle edit box shown and registered as active.
  local count = get(function() return NUM_CHAT_WINDOWS end)
  local known = type(count) == "number" and count >= 1 and count <= 100 and count == math.floor(count)
  for i = 1, known and count or 10 do
    local box = _G["ChatFrame" .. i .. "EditBox"]
    local focused = box and get(box.HasFocus, box)
    if focused == true then return 3 end
    if focused ~= false then known = false end
  end
  return known and 2 or 0
end

-- Optional Q1 extension. A missing API or broken quest sample must never stop the main strip.
local logRows, history, logVersion, doneVersion = nil, nil, 0, 0
-- nil differs from the "" of an empty log, so an empty log gets a version too. Version 0 means unreadable.
local nextLog, nextHistory, lastLog, lastHistory = 0, 0, nil, nil
local function validNumber(n, limit)
  return not secret(n) and type(n) == "number" and n >= 0 and n < limit and n == math.floor(n)
end

local function flagValue(value)
  if not secret(value) then
    if value == true or value == 1 then return 2 end
    if value == false or value == 0 then return 1 end
  end
  return 0
end

local function readLog()
  local q = C_QuestLog
  local n, expected = q.GetNumQuestLogEntries()
  if not validNumber(n, 512) then return end
  local rows, signature = {}, {}
  for index = 1, n do
    local info = q.GetInfo(index)
    if not info or secret(info.isHeader) then return end
    if not info.isHeader then
      local id = info.questID
      if not validNumber(id, CFG.TWO24) or id == 0 then return end
      local complete, failed = flagValue(get(q.IsComplete, id)), flagValue(get(q.IsFailed, id))
      if not secret(info.isComplete) then
        if info.isComplete == -1 then failed = 2 end
        if complete == 0 then complete = flagValue(info.isComplete) end
      end
      local objs = get(q.GetQuestObjectives, id)
      local count = type(objs) == "table" and #objs <= 8 and #objs or 15
      local row = {id, complete + failed * 4 + count * 16}
      for j = 1, count == 15 and 0 or count do
        local have, need = objs[j].numFulfilled, objs[j].numRequired
        row[j + 2] = (validNumber(have, 4095) and have or 4095)
          + (validNumber(need, 4095) and need or 4095) * 4096
      end
      rows[#rows + 1] = row
      signature[#signature + 1] = table.concat(row, ",")
    end
  end
  if expected ~= nil and (not validNumber(expected, 512) or #rows ~= expected) then return end
  return rows, table.concat(signature, ";")
end

local function readHistory()
  local ids = C_QuestLog.GetAllCompletedQuestIDs()
  if type(ids) ~= "table" then return end
  local copy = {}
  for i, id in ipairs(ids) do
    if not validNumber(id, CFG.TWO24) or id == 0 then return end
    copy[i] = id
  end
  table.sort(copy)
  return copy, table.concat(copy, ",")
end

local function paintQuests()
  local now = GetTime()
  if now >= nextLog then
    nextLog = now + 0.5
    local ok, rows, key = pcall(readLog)
    logRows = ok and rows or nil
    if key ~= lastLog then logVersion, lastLog = logVersion % CFG.FULL24 + 1, key end
  end
  if now >= nextHistory and not get(InCombatLockdown) then
    nextHistory = now + 30
    local ok, ids, key = pcall(readHistory)
    history = ok and ids or nil
    if key ~= lastHistory then doneVersion, lastHistory = doneVersion % CFG.FULL24 + 1, key end
  end
  local slot = math.floor(now * 12)
  local data = {[104] = st.counter}
  if logRows then
    local i = slot % math.max(1, #logRows)
    data[105], data[106] = logVersion, #logRows * 1024 + i
    for j, value in ipairs(logRows[i + 1] or {}) do data[106 + j] = value end
  end
  if history and now < nextHistory + 30 then
    local offset = (slot % math.max(1, math.ceil(#history / 8))) * 8
    data[117], data[118], data[119] = doneVersion, #history, offset
    for j = 1, 8 do data[119 + j] = history[offset + j] end
  end
  local shown = QuestFrame and get(QuestFrame.IsShown, QuestFrame)
  data[129] = flagValue(shown)
  if shown == true then
    local id = get(GetQuestID)
    if validNumber(id, CFG.TWO24) then data[128] = id end
  end
  local sum = 0
  for i = 104, 129 do
    local v = data[i] or 0
    word(i, v)
    sum = (sum * 31 + v) % CFG.TWO24
  end
  word(130, sum)
  word(103, 0x513001)
end

local companionLib = { get = get, secret = secret, hash24 = hash24, unitName = unitName, npcId = parseNpcId,
  classes = CFG.CLASSES }

local function paintFrame()
  for i = 4, 102 do word(i, 0) end
  for i = 1, #bars do bars[i]:Hide() end
  st.counter = (st.counter + 1) % CFG.TWO24
  local target, flags = get(UnitExists, "target") == true, 0
  local function flag(b, on) if on then flags = flags + 2 ^ b end end
  flag(0, get(UnitAffectingCombat, "player") == true); flag(1, target)
  flag(2, get(UnitIsDead, "player") == true); flag(3, get(UnitIsGhost, "player") == true)
  if target then flag(4, get(UnitIsDead, "target") == true); flag(5, get(UnitCanAttack, "player", "target") == true) end

  local map = C_Map and get(C_Map.GetBestMapForUnit, "player")
  local pos = map and get(C_Map.GetPlayerMapPosition, map, "player")
  local mx, my = pos and get(function() return pos.x end), pos and get(function() return pos.y end)
  if type(map) == "number" and type(mx) == "number" and type(my) == "number" then
    flag(6, true); word(IDX.MAP_ID, map); word(IDX.MAP_X, mx * CFG.FULL24); word(IDX.MAP_Y, my * CFG.FULL24)
  else word(IDX.MAP_ID, 0); word(IDX.MAP_X, 0); word(IDX.MAP_Y, 0) end

  local okW, wx, wy = pcall(UnitPosition, "player")
  if okW and type(wx) == "number" and type(wy) == "number" and not secret(wx) and not secret(wy) then
    flag(7, true); word(IDX.WORLD_X, int(wx * CFG.WORLD_SCALE) % CFG.TWO24); word(IDX.WORLD_Y, int(wy * CFG.WORLD_SCALE) % CFG.TWO24)
  else word(IDX.WORLD_X, 0); word(IDX.WORLD_Y, 0) end

  local facing = get(GetPlayerFacing)
  if type(facing) == "number" then flag(8, true); word(IDX.FACING, int(facing / (2 * math.pi) * CFG.TWO24) % CFG.TWO24)
  else word(IDX.FACING, 0) end

  local guid = target and get(UnitGUID, "target")
  if type(guid) == "string" and guid ~= "" then flag(9, true); word(IDX.TARGET_GUID, hash24(guid)); word(IDX.TARGET_NPC_ID, parseNpcId(guid))
  else word(IDX.TARGET_GUID, 0); word(IDX.TARGET_NPC_ID, 0) end

  if type(guid) == "string" and guid ~= "" and get(UnitIsDead, "target") == true then
    local loot, near, skin = corpseFacts(guid)
    if loot ~= nil then flag(10, true); flag(11, loot) end
    if near ~= nil then flag(12, true); flag(13, near) end
    if skin ~= nil then flag(14, true); flag(15, skin) end
  end

  local tapped = target and get(UnitIsTapDenied, "target")
  if type(tapped) == "boolean" then flag(16, true); flag(17, tapped) end
  flag(18, playerCasting()); flag(19, frameOpen(MerchantFrame, st.merchantOpen))
  flag(20, frameOpen(GossipFrame, st.gossipOpen)); flag(21, frameOpen(LootFrame, st.lootOpen))
  flag(22, get(IsResting) == true); flag(23, get(IsMounted) == true); word(IDX.FLAGS, flags)

  word(IDX.SMALL, clamp(get(UnitPower, "player", COMBO), 0, 15) + clamp(get(UnitPowerType, "player"), 0, 15) * 16
    + clamp(get(UnitLevel, "player"), 0, 255) * 256 + clamp(bagFree(), 0, 255) * 65536)
  word(IDX.HEALTH_MAX, clamp24(get(UnitHealthMax, "player")))
  local tlevel = target and int(get(UnitLevel, "target")) or 0; if tlevel < 0 or tlevel > 255 then tlevel = 0 end
  word(IDX.POWER_MAX, clamp(get(UnitPowerMax, "player"), 0, 65535) + tlevel * 65536)
  word(IDX.XP, clamp24(get(UnitXP, "player"))); word(IDX.XP_MAX, clamp24(get(UnitXPMax, "player")))
  local money = math.max(0, int(get(GetMoney)))
  word(IDX.MONEY_LO, money % CFG.TWO24); word(IDX.MONEY_HI, math.floor(money / CFG.TWO24))
  writeName(IDX.TARGET_NAME, target and unitName("target") or "")

  local dura = lowestDurability()
  local meta = (dura and (clamp(dura * 100, 0, 100) + 128) or 0) + st.lastErr * 256 + st.errSeq * 2048
  if target then
    local mana, cast, att = targetMana(), targetCasting(), attackingMe("target")
    if mana ~= nil then meta = meta + 32768 + (mana and 65536 or 0) end
    if cast ~= nil then meta = meta + 131072 + (cast and 262144 or 0) end
    if att ~= nil then meta = meta + 524288 + (att and 1048576 or 0) end
    meta = meta + (CFG.CLASSES[get(UnitClassification, "target")] or 0) * 2097152
  end
  word(IDX.TARGET_META, meta)

  local now, falling = get(GetTime) or 0, get(IsFalling)
  if type(falling) ~= "boolean" then falling = nil end
  if falling == true then st.fallSince = st.fallSince or now
  elseif st.fallSince then
    local secs = now - st.fallSince; st.fallSince = nil
    if secs >= CFG.FALL_MIN_S then st.falls = (st.falls + 1) % 16; st.lastFallSteps = math.min(15, math.floor(secs / 0.25 + 0.5)) end
  end
  local swimming, submerged, stealthed = get(IsSwimming), get(IsSubmerged), get(IsStealthed)
  if type(swimming) ~= "boolean" then swimming = nil end
  if type(submerged) ~= "boolean" then submerged = nil end
  if type(stealthed) ~= "boolean" then stealthed = nil end
  local form = clamp(get(GetShapeshiftForm), 0, 15)
  local page = actionIndex((C_ActionBar and get(C_ActionBar.GetActionBarPage)) or get(GetActionBarPage), 1, 255)
  local bonus = actionIndex((C_ActionBar and get(C_ActionBar.GetBonusBarOffset)) or get(GetBonusBarOffset), 0, 15)
  word(IDX.MOTION, pairBits(swimming, 0) + pairBits(falling, 2) + pairBits(submerged, 4) + pairBits(stealthed, 6)
    + st.falls * 256 + st.lastFallSteps * 4096 + form * 65536 + (bonus or 0) * 1048576)

  local ev, br = st.kills + st.targetDeaths * 16, breath()
  if st.swingKnown then ev = ev + 256 + (st.swinging and 512 or 0) end
  if br then ev = ev + 1024 + math.min(math.ceil(br / 2), 31) * 2048 end
  word(IDX.EVENTS, ev + st.castsOk * 65536 + st.castsFailed * 1048576)
  local popShown = StaticPopup1 and StaticPopup1.IsShown and get(StaticPopup1.IsShown, StaticPopup1)
  local popBits = (type(popShown) == "boolean") and (4194304 + (popShown and 8388608 or 0)) or 0
  word(IDX.COMBAT_IO, st.strikes + st.strikeOutcome * 64 + (st.strikeCrit and 512 or 0) + st.inHits * 1024 + st.inNature * 65536 + popBits)

  local mapping = paintActionBar(target, page, bonus)
  local meta2 = 0xCE0000 + editBits() + (page or 0) * 4 + (bonus and 1024 or 0) + (mapping and 2048 or 0)
  word(85, generation * 32)
  local rosterOK = pcall(updateRoster)
  local leaderOK = rosterOK and pcall(paintLeader)
  if leaderOK then meta2 = meta2 + 4096
  else
    word(85, generation * 32)
    for i = 86, 88 do word(i, 0) end
    bars[4]:Hide(); bars[5]:Hide()
  end
  if rosterOK and pcall(NS.paintChat, word) then meta2 = meta2 + 8192
  else
    NS.resetChat()
    for i = 89, 101 do word(i, 0) end
  end
  word(83, serial); word(84, meta2)
  feed(bars[1], function() return UnitHealthMax("player") end, function() return UnitHealth("player") end)
  feed(bars[2], function() return UnitPowerMax("player") end, function() return UnitPower("player") end)
  if target then feed(bars[3], function() return UnitHealthMax("target") end, function() return UnitHealth("target") end) else bars[3]:Hide() end

  local okP, errP = pcall(paintPlates)
  if not okP then
    word(IDX.PLATE_COUNT, 0); for i = 0, CFG.MAX_PLATES - 1 do markers[i]:Hide() end; error("nameplates: " .. tostring(errP))
  end
  word(103, 0)
  pcall(paintQuests)
  word(CFG.COMPANION, 0)
  if NS.paintCompanion then
    local okC, errC = pcall(NS.paintCompanion, word, st.counter, companionLib)
    if not okC then
      word(CFG.COMPANION, 0)
      if not st.companionErr then st.companionErr = tostring(errC) end
    end
  end
  word(IDX.COUNTER, st.counter)
  word(102, st.counter)
  word(IDX.PROTOCOL, CFG.PROTOCOL_MAGIC)
end

-- Event handlers & lifecycle -------------------------------------------------
local function onUiError(a, b)
  local msg = type(b) == "string" and b or a
  if type(msg) ~= "string" or secret(msg) then return end
  local code = 4
  if msg == ERR_BADATTACKFACING or msg == SPELL_FAILED_UNIT_NOT_INFRONT then code = 1
  elseif msg == SPELL_FAILED_OUT_OF_RANGE or msg == ERR_OUT_OF_RANGE or msg == ERR_BADATTACKPOS then code = 2
  elseif msg == SPELL_FAILED_LINE_OF_SIGHT then code = 3
  elseif msg == SPELL_FAILED_TOO_CLOSE then code = 5 end
  st.lastErr, st.errSeq = code, (st.errSeq + 1) % 16
end

local function pairStrike(outcome, crit)
  st.strikes, st.strikeOutcome, st.strikeCrit = (st.strikes + 1) % 64, outcome, crit
  st.pendingCastT, st.pendingHitT = -1, -1
end

local function onPlayerCast(ev, unit)
  if unit ~= "player" then return end
  if ev == "UNIT_SPELLCAST_SUCCEEDED" then
    st.castsOk = (st.castsOk + 1) % 16
    local now = get(GetTime) or 0
    if st.pendingHitT == now then pairStrike(st.pendingHitOutcome, st.pendingHitCrit) else st.pendingCastT = now end
  elseif ev == "UNIT_SPELLCAST_FAILED" then st.castsFailed = (st.castsFailed + 1) % 16 end
end

local function onUnitCombat(unit, action, flag, _amount, school)
  if unit == "target" then
    if action == nil or secret(action) then return end
    local outcome = CFG.OUTCOMES[action]; if outcome == nil then return end
    local crit, now = (type(flag) == "string" and not secret(flag) and flag == "CRITICAL"), get(GetTime) or 0
    if st.pendingCastT == now then pairStrike(outcome, crit)
    else st.pendingHitT, st.pendingHitOutcome, st.pendingHitCrit = now, outcome, crit end
    return
  end
  if unit ~= "player" then return end
  local act = (action ~= nil and not secret(action)) and action or nil
  local sch = (type(school) == "number" and not secret(school)) and school or nil
  if act ~= "HEAL" and act ~= "ENERGIZE" then
    if sch == NATURE then st.inNature = (st.inNature + 1) % 64 else st.inHits = (st.inHits + 1) % 64 end
  end
end

local f = CreateFrame("Frame")
f:SetScript("OnEvent", function(_, ev, ...)
  if ev == "QUEST_TURNED_IN" then nextHistory, nextLog = 0, 0; history = nil; return end
  if ev == "UI_ERROR_MESSAGE" then onUiError(...) return end
  if ev == "UNIT_COMBAT" then if not pcall(onUnitCombat, ...) then st.inHits = (st.inHits + 1) % 64 end; return end
  if ev == "UNIT_SPELLCAST_SUCCEEDED" or ev == "UNIT_SPELLCAST_FAILED" then
    local unit = ...; if unit == "player" then pcall(onPlayerCast, ev, unit) return end
  end
  if ev == "PARTY_KILL" then
    local a = ...; if type(a) == "string" and not secret(a) and a == get(UnitGUID, "player") then st.kills = (st.kills + 1) % 16 end; return
  end
  if ev == "UNIT_DIED" then
    local g = ...; if type(g) == "string" and not secret(g) and g == get(UnitGUID, "target") then st.targetDeaths = (st.targetDeaths + 1) % 16 end; return
  end
  if ev == "PLAYER_ENTER_COMBAT" then st.swingKnown, st.swinging = true, true return end
  if ev == "PLAYER_LEAVE_COMBAT" then st.swingKnown, st.swinging = true, false return end
  if ev == "MERCHANT_SHOW" then st.merchantOpen = true return elseif ev == "MERCHANT_CLOSED" then st.merchantOpen = false return end
  if ev == "GOSSIP_SHOW" then st.gossipOpen = true return elseif ev == "GOSSIP_CLOSED" then st.gossipOpen = false return end
  if ev == "LOOT_OPENED" then st.lootOpen = true return elseif ev == "LOOT_CLOSED" then st.lootOpen = false return end
  if ev == "PLAYER_TARGET_CHANGED" then st.castSeen = false return end
  if CFG.CAST_START[ev] then if (...) == "target" then st.castSeen = true end return end
  if CFG.CAST_END[ev] then if (...) == "target" then st.castSeen = false end return end
  if ev == "GROUP_ROSTER_UPDATE" then rosterEvent = true; return end
  if ev ~= "PLAYER_LOGIN" or serial then return end
  local previous = StateBridgeSDKLoadSerial
  if type(previous) ~= "number" or previous ~= math.floor(previous) or previous < 0 or previous > CFG.FULL24 then
    previous = 0
  end
  serial = previous % CFG.FULL24 + 1
  StateBridgeSDKLoadSerial = serial

  st.swingKnown = true; build()
  -- Do NOT unregister UI_ERROR_MESSAGE from UIErrorsFrame; keep Blizzard error text visible.
  strip:SetScript("OnUpdate", function()
    -- Check after PLAYER_LOGIN so both addon load orders are covered.
    if StateBridgeStrip then
      strip:Hide()
      strip:SetScript("OnUpdate", nil)
      for i = 0, CFG.MAX_PLATES - 1 do markers[i]:Hide() end
      print("|cffff5555StateBridgeSDK stopped. Disable the old StateBridge addon and /reload.|r")
      return
    end
    word(IDX.PROTOCOL, 0)
    local ok, err = pcall(paintFrame)
    if not ok then st.errors = st.errors + 1; if st.errors <= 3 then print("|cffff5555StateBridgeSDK: " .. tostring(err)) end end
  end)
  print("|cff2ee6a6StateBridgeSDK " .. VERSION .. " running.|r /sbsdk for status.")
end)

f:RegisterEvent("PLAYER_LOGIN"); f:RegisterEvent("UI_ERROR_MESSAGE")
f:RegisterEvent("GROUP_ROSTER_UPDATE")
pcall(f.RegisterEvent, f, "QUEST_TURNED_IN")
do
  local castOk = pcall(f.RegisterEvent, f, "PLAYER_TARGET_CHANGED")
  for ev in pairs(CFG.CAST_START) do castOk = pcall(f.RegisterEvent, f, ev) and castOk end
  for ev in pairs(CFG.CAST_END) do castOk = pcall(f.RegisterEvent, f, ev) and castOk end
  st.castEvents = castOk
  local _ = (f.RegisterUnitEvent and pcall(f.RegisterUnitEvent, f, "UNIT_COMBAT", "player", "target"))
    or pcall(f.RegisterEvent, f, "UNIT_COMBAT")
  for _, ev in ipairs({ "UNIT_SPELLCAST_SUCCEEDED", "PARTY_KILL", "UNIT_DIED", "PLAYER_ENTER_COMBAT",
                        "PLAYER_LEAVE_COMBAT", "MERCHANT_SHOW", "MERCHANT_CLOSED", "GOSSIP_SHOW",
                        "GOSSIP_CLOSED", "LOOT_OPENED", "LOOT_CLOSED" }) do
    pcall(f.RegisterEvent, f, ev)
  end
end

SLASH_STATEBRIDGESDK1 = "/sbsdk"
SlashCmdList.STATEBRIDGESDK = function()
  print(("StateBridgeSDK %s: frame %d, %d errors"):format(VERSION, st.counter, st.errors))
  print(("  dropped party messages: %d"):format(NS.chatDropped()))
  print(("  keys bound: %s, companion block: %s"):format(NS.bindingsReady and "yes" or "no",
    st.companionErr or (NS.paintCompanion and "ok" or "missing")))
  local shown = 0; for i = 0, CFG.MAX_PLATES - 1 do if markers[i] and markers[i]:IsShown() then shown = shown + 1 end end
  print(("  plates: %d markers shown%s"):format(shown, st.markErr and (" (pin err: " .. st.markErr .. ")") or ""))
end
