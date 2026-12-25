-- Optional companion block: 146 cells for a two-player party (cells 131..276).
-- Observes identity, place, partner position, druid spells, readable auras, supplies, quest offers and quest rewards.
-- Layout matches wow_sdk/companion.py. Any failure blanks this block and leaves the core strip alone.
local _, NS = ...

local BASE, SIZE, MAGIC = 131, 146, 0x434D02
local TWO24, WORLD_SCALE = 16777216, 16
local PARTNER = "party1"

-- Order is part of the wire. Append only, and keep wow_sdk/companion.py in step.
local SPELLS = {
  "Wrath", "Moonfire", "Healing Touch", "Rejuvenation", "Regrowth", "Mark of the Wild", "Thorns", "Rebirth",
  "Cure Poison", "Remove Curse", "Entangling Roots", "Innervate", "Faerie Fire", "Starfire", "Barkskin",
  "Hibernate", "Tranquility", "Hurricane", "Bear Form", "Aquatic Form", "Travel Form", "Cat Form",
  "Abolish Poison", "Dire Bear Form",
}
local SPELL_INDEX = {}
for i, name in ipairs(SPELLS) do SPELL_INDEX[name] = i end

local AURA_BITS = {
  ["Mark of the Wild"] = 1, ["Gift of the Wild"] = 1, ["Thorns"] = 2, ["Rejuvenation"] = 3, ["Regrowth"] = 4,
  ["Drink"] = 5, ["Refreshment"] = 5, ["Food & Drink"] = 5, ["Food"] = 6,
}
local DISPEL_BITS = { Poison = 7, Curse = 8 }
local INSTANCES = { none = 1, party = 2, raid = 3, pvp = 4, arena = 4 }
local POPUPS = {
  DEATH = 2, RECOVER_CORPSE = 3, RECOVER_CORPSE_INSTANCE = 3,
  RESURRECT = 4, RESURRECT_NO_SICKNESS = 4, RESURRECT_NO_TIMER = 4,
}
local REAGENT_SEEDS = { [17034] = true, [17035] = true, [17036] = true, [17037] = true, [17038] = true }
local STAGES = { closed = 1, gossip = 2, greeting = 3, detail = 4, progress = 5, complete = 6 }

local get, secret, hash24 -- Supplied by StateBridgeSDK.lua on each paint.
local cast = { ok = 0, okSpell = 0, failed = 0, failedSpell = 0 }
local spellIds, costs, costsAt = {}, {}, -100
local auras = { player = { at = -1 }, party1 = { at = -1 } }
local supplies = { at = -100, drinks = 0, foods = 0, seeds = 0 }
local cursor, cursorKey = 1, ""
local rewardCursor, rewardKey = 1, 0
local MAX_CHOICES = 8

local function num(v) return type(v) == "number" and not secret(v) end
local function text(v) return type(v) == "string" and not secret(v) and v or nil end
local function pair(v, lo)
  if secret(v) or type(v) ~= "boolean" then return 0 end
  return 2 ^ lo + (v and 2 ^ (lo + 1) or 0)
end
local function coord(v) return math.floor(v * WORLD_SCALE + 0.5) % TWO24 end

local function xy(pos)
  if type(pos) ~= "table" then return end
  local ok, x, y = pcall(function() if pos.GetXY then return pos:GetXY() end return pos.x, pos.y end)
  if ok and num(x) and num(y) then return x, y end
end

local function toWorld(map, pos)
  local x, y = xy(pos)
  if not x or not (C_Map and C_Map.GetWorldPosFromMapPos) then return end
  local vector = CreateVector2D and CreateVector2D(x, y) or pos
  local ok, _, world = pcall(C_Map.GetWorldPosFromMapPos, map, vector)
  if ok then return xy(world) end
end

local function partnerPosition()
  if type(UnitPosition) == "function" then
    local okP, _, _, _, here = pcall(UnitPosition, "player")
    local ok, x, y, _, there = pcall(UnitPosition, PARTNER)
    if ok and num(x) and num(y) and not (x == 0 and y == 0) then
      if okP and num(here) and num(there) and here ~= there then return end
      return x, y, 0
    end
  end
  local map = C_Map and get(C_Map.GetBestMapForUnit, "player")
  if not map or map ~= get(C_Map.GetBestMapForUnit, PARTNER) then return end
  local x, y = toWorld(map, get(C_Map.GetPlayerMapPosition, map, PARTNER))
  if x then return x, y, 1 end
end

-- Auras are plain outside combat. In combat the client hides them, so report unknown.
local function auraWord(unit)
  local cache, now = auras[unit], get(GetTime) or 0
  if now >= cache.at and now - cache.at < 0.25 then return cache.word end
  cache.at, cache.word = now, 0
  if not (C_UnitAuras and C_UnitAuras.GetAuraDataByIndex) or get(UnitAffectingCombat, "player") ~= false then
    return 0
  end
  if C_Secrets and C_Secrets.ShouldAurasBeSecret and get(C_Secrets.ShouldAurasBeSecret) ~= false then return 0 end
  local bits = {}
  for _, filter in ipairs({ "HELPFUL", "HARMFUL" }) do
    for i = 1, 40 do
      local ok, aura = pcall(C_UnitAuras.GetAuraDataByIndex, unit, i, filter)
      if not ok or secret(aura) then return 0 end
      if aura == nil then break end
      if secret(aura.name) or secret(aura.dispelName) then return 0 end
      local bit
      if filter == "HELPFUL" then bit = AURA_BITS[aura.name] else bit = aura.dispelName and DISPEL_BITS[aura.dispelName] end
      if bit then bits[bit] = true end
    end
  end
  local word = 1
  for bit in pairs(bits) do word = word + 2 ^ bit end
  cache.word = word
  return word
end

local function itemUse(id)
  if not (C_Item and C_Item.GetItemSpell) then return end
  return text(get(C_Item.GetItemSpell, id))
end

-- Pick the strongest usable drink for the Drink button. Macro text can only change outside combat.
local function scanBags()
  local now = get(GetTime) or 0
  if now >= supplies.at and now - supplies.at < 5 or get(InCombatLockdown) ~= false then return end
  if not (C_Container and C_Container.GetContainerNumSlots and C_Container.GetContainerItemID) then return end
  local drinks, foods, seeds, best, bestLevel = 0, 0, 0, nil, -1
  local level = get(UnitLevel, "player") or 0
  for bag = 0, 4 do
    for slot = 1, get(C_Container.GetContainerNumSlots, bag) or 0 do
      local id = get(C_Container.GetContainerItemID, bag, slot)
      if num(id) then
        local info = get(C_Container.GetContainerItemInfo, bag, slot)
        local count = type(info) == "table" and num(info.stackCount) and info.stackCount or 1
        if REAGENT_SEEDS[id] then seeds = seeds + count end
        local use = itemUse(id)
        if use == "Drink" or use == "Refreshment" then
          local ok, _, _, _, _, need = pcall(C_Item.GetItemInfo, id)
          need = ok and num(need) and need or 0
          if need <= level then
            drinks = drinks + count
            if need > bestLevel then best, bestLevel = id, need end
          end
        elseif use == "Food" then foods = foods + count end
      end
    end
  end
  supplies.at, supplies.drinks, supplies.foods, supplies.seeds = now, drinks, foods, seeds
  if NS.setDrink then pcall(NS.setDrink, best) end
end

local function rangeBits(name, unit, exists)
  if exists ~= true or not (C_Spell and C_Spell.IsSpellInRange) then return 0 end
  local near = get(C_Spell.IsSpellInRange, name, unit)
  if near == true or near == 1 then return 1 elseif near == false or near == 0 then return 2 end
  return 0
end

local function spellWord(name, hasTarget, hasPartner)
  if not (C_Spell and C_Spell.GetSpellInfo) then return 0 end
  -- By name this resolves only spells in the player's own book.
  local ok, info = pcall(C_Spell.GetSpellInfo, name)
  if not ok then return 0 end
  if info == nil then return 1 end
  local v = 2
  if C_Spell.IsSpellUsable then
    local okU, usable, lacking = pcall(C_Spell.IsSpellUsable, name)
    if okU and type(usable) == "boolean" and not secret(usable) then
      v = v + 4 + (usable and 8 or 0)
      local short = type(lacking) == "boolean" and not secret(lacking) and lacking
      if short then v = v + 16 end
      -- The book can list spells for later levels. Two independent answers must agree before hiding one.
      if not usable and not short and type(info) == "table" and C_SpellBook
          and get(C_SpellBook.IsSpellKnown, info.spellID) == false then return 1 end
    end
  end
  local cd = get(C_Spell.GetSpellCooldown, name)
  if type(cd) == "table" then
    local okC, active, onGcd = pcall(function() return cd.isActive, cd.isOnGCD end)
    if okC and type(active) == "boolean" and not secret(active) then
      v = v + 32 * ((not active and 1) or (type(onGcd) == "boolean" and not secret(onGcd) and onGcd and 2) or 3)
    end
  end
  v = v + 128 * rangeBits(name, "target", hasTarget) + 512 * rangeBits(name, PARTNER, hasPartner)
  local cost = costs[name]
  if cost then v = v + 2048 * math.min(cost, 4095) + 8388608 end
  return v
end

local function refreshCosts()
  local now = get(GetTime) or 0
  if now >= costsAt and now - costsAt < 5 then return end
  costsAt = now
  if not (C_Spell and C_Spell.GetSpellPowerCost) then return end
  for _, name in ipairs(SPELLS) do
    local rows = get(C_Spell.GetSpellPowerCost, name)
    if type(rows) == "table" then
      for _, row in ipairs(rows) do
        if type(row) == "table" and num(row.cost) and (row.type == nil or row.type == 0) then costs[name] = row.cost end
      end
    end
  end
end

-- Quest offers ---------------------------------------------------------------
local function visible(frame) return frame and get(frame.IsVisible or frame.IsShown, frame) == true end

local function dialogStage()
  if visible(QuestFrameDetailPanel) then return "detail" end
  if visible(QuestFrameProgressPanel) then return "progress" end
  if visible(QuestFrameRewardPanel) then return "complete" end
  if visible(QuestFrameGreetingPanel) then return "greeting" end
  if visible(GossipFrame) then return "gossip" end
  if QuestFrame or GossipFrame then return "closed" end
end

local function offers(stage)
  local rows = {}
  if stage == "gossip" and C_GossipInfo then
    for _, quest in ipairs(get(C_GossipInfo.GetAvailableQuests) or {}) do
      if num(quest.questID) then rows[#rows + 1] = { id = quest.questID, title = text(quest.title) } end
    end
    for _, quest in ipairs(get(C_GossipInfo.GetActiveQuests) or {}) do
      if num(quest.questID) then
        rows[#rows + 1] = { id = quest.questID, title = text(quest.title), active = true,
          done = not secret(quest.isComplete) and quest.isComplete == true }
      end
    end
  elseif stage == "greeting" then
    for i = 1, get(GetNumAvailableQuests) or 0 do
      local ok, _, _, _, _, id = pcall(GetAvailableQuestInfo, i)
      rows[#rows + 1] = { id = ok and num(id) and id or 0, title = text(get(GetAvailableTitle, i)), greeting = i }
    end
    for i = 1, get(GetNumActiveQuests) or 0 do
      local ok, title, done = pcall(GetActiveTitle, i)
      local id = get(GetActiveQuestID, i)
      rows[#rows + 1] = { id = num(id) and id or 0, title = ok and text(title) or nil, greeting = i, active = true,
        done = ok and not secret(done) and done == true }
    end
  end
  while #rows > 31 do table.remove(rows) end
  return rows
end

local function npcUnit(stage)
  if stage == "gossip" or stage == "greeting" then return "npc" end
  return "questnpc"
end

local function currentOffers()
  local stage = dialogStage()
  local rows = offers(stage)
  local key = tostring(stage) .. ":" .. tostring(get(UnitGUID, npcUnit(stage))) .. ":" .. #rows
  if key ~= cursorKey then cursorKey, cursor = key, 1 end
  if cursor > #rows then cursor = 1 end
  return stage, rows
end

-- Reward choices on the completion page. Item facts can take a moment to load.
local function rewardChoices()
  local count = get(GetNumQuestChoices)
  if not num(count) then return end
  local quest = get(GetQuestID) or 0
  if quest ~= rewardKey then rewardKey, rewardCursor = quest, 1 end
  if rewardCursor > count then rewardCursor = 1 end
  local rows, ready = {}, count <= MAX_CHOICES
  for i = 1, math.min(count, MAX_CHOICES) do
    local row = { facts = 0, price = 0 }
    local ok, title, _, _, quality, usable = pcall(GetQuestItemInfo, "choice", i)
    row.name = ok and text(title) or nil
    local link = get(GetQuestItemLink, "choice", i)
    local okI, id, _, _, _, _, class, subclass
    if link then okI, id, _, _, _, _, class, subclass = pcall(C_Item.GetItemInfoInstant, link) end
    if okI and num(id) and num(class) and num(subclass) then
      local okF, _, _, _, level, _, _, _, _, _, _, price = pcall(C_Item.GetItemInfo, link)
      level, price = okF and num(level) and level or 0, okF and num(price) and price or 0
      row.price = price
      row.facts = 8388608 + class % 32 + subclass % 32 * 32 + (usable == true and 1024 or 0)
        + (num(quality) and quality or 0) % 8 * 2048 + math.min(level, 511) * 16384
    else ready = false end
    if not row.name then ready = false end
    rows[i] = row
  end
  return count, rows, ready
end

-- Button handlers in Bindings.lua. Each performs one visible step for one keypress.
function NS.offerNext()
  if not get then return end
  if dialogStage() == "complete" then
    local count = rewardChoices()
    rewardCursor = rewardCursor % math.max(1, count or 1) + 1
    return
  end
  local _, rows = currentOffers()
  cursor = cursor % math.max(1, #rows) + 1
end

function NS.offerOpen()
  if not get then return end
  local stage, rows = currentOffers()
  local row = rows[cursor]
  if not row then return end
  if stage == "gossip" then
    if row.active then C_GossipInfo.SelectActiveQuest(row.id) else C_GossipInfo.SelectAvailableQuest(row.id) end
  elseif stage == "greeting" then
    if row.active then SelectActiveQuest(row.greeting) else SelectAvailableQuest(row.greeting) end
  end
end

function NS.offerAccept()
  if not get or dialogStage() ~= "detail" then return end
  if QuestGetAutoAccept and get(QuestGetAutoAccept) == true then CloseQuest() else AcceptQuest() end
end

-- Dead releases, ghost reclaims the body. A pending resurrection has its own key.
function NS.releaseOrReclaim()
  if get and get(UnitIsGhost, "player") == true then RetrieveCorpse()
  elseif get and get(UnitIsDead, "player") == true then RepopMe() end
end

-- Dead takes a resurrection. Alive hands in the visible quest, unless that would cost money.
function NS.resurrectOrHandIn()
  if not get then return end
  if get(UnitIsDead, "player") == true or get(UnitIsGhost, "player") == true then AcceptResurrect() return end
  local stage = dialogStage()
  if (stage ~= "progress" and stage ~= "complete") or get(GetQuestMoneyToGet) ~= 0 then return end
  if stage == "progress" then
    local able = get(IsQuestCompletable)
    if able == true or able == 1 then CompleteQuest() end
    return
  end
  local count = rewardChoices()
  if count then GetQuestReward(count > 0 and rewardCursor or 0) end
end

-- Paint ----------------------------------------------------------------------
function NS.paintCompanion(write, counter, lib)
  get, secret, hash24 = lib.get, lib.secret, lib.hash24
  local data = {}
  local function put(at, v) data[at] = v end
  local function name(at, cells, value)
    value = text(value) or ""
    for i = 0, cells - 1 do
      local a, b, c = value:byte(3 * i + 1, 3 * i + 3)
      data[at + i] = (a or 0) + (b or 0) * 256 + (c or 0) * 65536
    end
  end
  local function guid(unit)
    local id = text(get(UnitGUID, unit))
    return id and id ~= "" and hash24(id) or 0
  end
  local function identity(fn, unit)
    local ok, _, _, id = pcall(fn, unit)
    return ok and num(id) and id or 0
  end

  scanBags()
  refreshCosts()
  put(1, counter)
  local flags = (NS.bindingsReady and 1 or 0) + pair(get(IsIndoors), 1) + pair(get(UnitOnTaxi, "player"), 3)
  local okI, _, kind = pcall(IsInInstance)
  flags = flags + ((okI and text(kind) and (INSTANCES[kind] or 5)) or 0) * 32
  local popup = 0
  for i = 1, 4 do
    local frame = _G["StaticPopup" .. i]
    local shown = frame and get(frame.IsShown, frame)
    local known = shown == true and POPUPS[text(frame.which) or ""]
    if known then popup = known
    elseif shown == true and popup < 2 then popup = 5
    elseif shown == false and popup == 0 then popup = 1 end
  end
  flags = flags + popup * 256
  local hour = get(GetGameTime)
  if num(hour) and hour >= 0 and hour < 24 then flags = flags + 2048 + hour * 4096 end
  local map = C_Map and get(C_Map.GetBestMapForUnit, "player")
  if map and get(UnitIsGhost, "player") == true and C_DeathInfo then
    local x, y = toWorld(map, get(C_DeathInfo.GetCorpseMapPosition, map))
    if x then flags = flags + 131072; put(49, coord(x)); put(50, coord(y)) end
  end
  local loot = C_CVar and get(C_CVar.GetCVarBool, "autoLootDefault")
  put(2, flags + pair(loot, 18))
  put(3, guid("player"))
  put(4, identity(UnitClass, "player") % 32 + identity(UnitRace, "player") % 256 * 32)
  name(5, 11, lib.unitName("player"))

  local hasPartner, hasTarget = get(UnitExists, PARTNER), get(UnitExists, "target")
  if hasPartner == true then
    local info = pair(get(UnitIsConnected, PARTNER), 1) + pair(get(UnitIsVisible, PARTNER), 3)
    local okR, near, checked = pcall(UnitInRange, PARTNER)
    if okR and not secret(checked) and checked == true then info = info + pair(near, 5) end
    local level = get(UnitLevel, PARTNER)
    if num(level) and level > 0 and level < 256 then info = info + level * 128 end
    info = info + identity(UnitClass, PARTNER) % 32 * 32768
    local x, y, source = partnerPosition()
    if x then info = info + 1 + source * 1048576; put(17, coord(x)); put(18, coord(y)) end
    put(16, info)
    local where = C_Map and get(C_Map.GetBestMapForUnit, PARTNER)
    put(19, num(where) and where or 0)
    local about = identity(UnitRace, PARTNER) % 256
    local t = PARTNER .. "target"
    if get(UnitExists, t) == true then
      local tl, r = get(UnitLevel, t), get(UnitReaction, t, "player")
      if num(tl) and tl > 0 and tl < 256 then about = about + tl * 256 end
      if num(r) then about = about + ((r <= 3 and 1) or (r == 4 and 2) or 3) * 65536 end
      about = about + (lib.classes[get(UnitClassification, t)] or 0) * 262144
      put(32, lib.npcId(get(UnitGUID, t)))
      name(33, 11, lib.unitName(t))
    end
    put(20, about)
    name(21, 11, lib.unitName(PARTNER))
    put(45, auraWord(PARTNER))
  end
  put(44, auraWord("player"))
  put(46, math.min(supplies.drinks, 255) + math.min(supplies.foods, 255) * 256 + math.min(supplies.seeds, 255) * 65536)
  put(47, cast.ok + cast.okSpell * 256)
  put(48, cast.failed + cast.failedSpell * 256)

  local stage, rows = currentOffers()
  local index = #rows > 0 and math.floor((get(GetTime) or 0) * 10) % #rows + 1 or 0
  local unit = npcUnit(stage)
  put(51, (STAGES[stage] or 0) + #rows * 8 + (#rows > 0 and cursor or 0) * 256 + index * 8192
    + (stage and stage ~= "closed" and pair(get(UnitIsUnit, unit, PARTNER), 18) + pair(get(UnitIsUnit, unit, PARTNER .. "target"), 20) or 0)
    + (index > 0 and rows[index].active and 4194304 or 0) + (index > 0 and rows[index].done and 8388608 or 0))
  if stage and stage ~= "closed" then put(52, guid(unit)) end
  if stage == "detail" or stage == "progress" or stage == "complete" then
    local id = get(GetQuestID)
    put(53, num(id) and id or 0)
    name(55, 16, get(GetTitleText))
  elseif index > 0 then
    put(54, rows[index].id)
    name(55, 16, rows[index].title)
  end
  name(71, 11, get(GetZoneText))
  name(82, 11, get(GetSubZoneText))
  for i, spell in ipairs(SPELLS) do put(92 + i, spellWord(spell, hasTarget, hasPartner)) end

  if stage == "progress" or stage == "complete" then
    local money = get(GetQuestMoneyToGet)
    local header = (num(money) and money > 0) and 32768 or 0
    if stage == "progress" then
      local able = get(IsQuestCompletable)
      if able == 1 then able = true end
      header = header + pair(able, 4)
    else
      local count, choices, ready = rewardChoices()
      if count then
        local page = #choices > 0 and math.floor((get(GetTime) or 0) * 10) % #choices + 1 or 0
        header = header + math.min(count, 15) + (count > 0 and rewardCursor or 0) * 64 + page * 1024 + (ready and 16384 or 0)
        for i, row in ipairs(choices) do put(117 + i, row.facts); put(125 + i, row.price % TWO24) end
        if page > 0 then name(134, 11, choices[page].name) end
      end
    end
    put(117, header)
  end

  local sum = 0
  for i = 1, SIZE - 2 do
    local v = data[i] or 0
    write(BASE + i, v)
    sum = (sum * 31 + v) % TWO24
  end
  write(BASE + SIZE - 1, sum)
  write(BASE, MAGIC)
end

local function spellFromId(id)
  if issecretvalue and issecretvalue(id) or type(id) ~= "number" then return 0 end
  if spellIds[id] == nil then
    local ok, info = pcall(function() return C_Spell.GetSpellInfo(id) end)
    spellIds[id] = ok and type(info) == "table" and SPELL_INDEX[info.name] or 0
  end
  return spellIds[id]
end

local events = CreateFrame("Frame")
events:SetScript("OnEvent", function(_, event, unit, _, spellId)
  if event == "BAG_UPDATE_DELAYED" then supplies.at = -100; return end
  if event == "SPELLS_CHANGED" then costsAt = -100; return end
  if unit ~= "player" then return end
  if event == "UNIT_SPELLCAST_SUCCEEDED" then
    cast.ok, cast.okSpell = (cast.ok + 1) % 256, spellFromId(spellId)
  elseif event == "UNIT_SPELLCAST_FAILED" or event == "UNIT_SPELLCAST_INTERRUPTED" then
    cast.failed, cast.failedSpell = (cast.failed + 1) % 256, spellFromId(spellId)
  end
end)
for _, event in ipairs({ "UNIT_SPELLCAST_SUCCEEDED", "UNIT_SPELLCAST_FAILED", "UNIT_SPELLCAST_INTERRUPTED",
                         "BAG_UPDATE_DELAYED", "SPELLS_CHANGED" }) do
  pcall(events.RegisterEvent, events, event)
end
