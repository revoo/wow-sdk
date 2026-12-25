-- Fixed keys for a two-player party. Only a keypress activates them. The caller decides when.
local _, NS = ...

local CLEAR = "/cancelform [form]\n"
local MACROS = {
  { "F1", "HealingTouchSelf", CLEAR .. "/cast [@player] Healing Touch" },
  { "F2", "RejuvenationSelf", CLEAR .. "/cast [@player] Rejuvenation" },
  { "F3", "Mark", CLEAR .. "/cast [@party1,help,nodead] Mark of the Wild" },
  { "F4", "MarkSelf", CLEAR .. "/cast [@player] Mark of the Wild" },
  { "F5", "Thorns", CLEAR .. "/cast [@party1,help,nodead] Thorns" },
  { "F6", "Assist", "/assist [@party1,exists]" },
  { "F7", "Moonfire", CLEAR .. "/cast [@target,harm,nodead] Moonfire" },
  { "F8", "HealingTouch", CLEAR .. "/cast [@party1,help,nodead] Healing Touch" },
  { "F9", "Rejuvenation", CLEAR .. "/cast [@party1,help,nodead] Rejuvenation" },
  { "F10", "Follow", "/follow party1" },
  { "F11", "Wrath", CLEAR .. "/cast [@target,harm,nodead] Wrath" },
  { "[", "Rebirth", CLEAR .. "/cast [@party1,help,dead] Rebirth" },
  { ",", "CurePoison", CLEAR .. "/cast [@party1,help,nodead] Cure Poison" },
  { ".", "CurePoisonSelf", CLEAR .. "/cast [@player] Cure Poison" },
  { "\\", "Drink", "" },
  { "-", "StopCasting", "/stopcasting" },
}
-- Plain buttons for calls that need no secure template. Companion.lua supplies the handlers.
local CLICKS = {
  { "`", "OfferNext", "offerNext" }, { "BACKSPACE", "OfferOpen", "offerOpen" },
  { "9", "OfferAccept", "offerAccept" }, { "=", "ReleaseOrReclaim", "releaseOrReclaim" },
  { "0", "ResurrectOrHandIn", "resurrectOrHandIn" },
}
local drink

local function bindMacro(key, name, macro)
  name = "StateBridgeSDK" .. name
  local button = CreateFrame("Button", name, UIParent, "SecureActionButtonTemplate")
  button:RegisterForClicks("AnyDown", "AnyUp")
  button:SetAttribute("type", "macro")
  button:SetAttribute("macrotext", macro)
  SetOverrideBindingClick(button, true, key, name, "LeftButton")
  return button
end

local function bindClick(key, name, handler)
  name = "StateBridgeSDK" .. name
  local button = CreateFrame("Button", name, UIParent)
  button:RegisterForClicks("AnyDown")
  button:SetScript("OnClick", function() if NS[handler] then NS[handler]() end end)
  SetOverrideBindingClick(button, true, key, name, "LeftButton")
end

-- Called outside combat with the best drink in the bags, or nil when there is none.
function NS.setDrink(itemId)
  if drink then drink:SetAttribute("macrotext", itemId and "/use item:" .. itemId or "") end
end

local events = CreateFrame("Frame")
local function bind()
  if InCombatLockdown() then
    events:RegisterEvent("PLAYER_REGEN_ENABLED")
    return
  end
  events:UnregisterEvent("PLAYER_REGEN_ENABLED")
  events:UnregisterEvent("PLAYER_LOGIN")
  for _, row in ipairs(MACROS) do
    local button = bindMacro(row[1], row[2], row[3])
    if row[2] == "Drink" then drink = button end
  end
  for _, row in ipairs(CLICKS) do bindClick(row[1], row[2], row[3]) end
  SetOverrideBinding(events, true, "F12", "INTERACTTARGET")
  NS.bindingsReady = true
end

events:RegisterEvent("PLAYER_LOGIN")
events:SetScript("OnEvent", bind)
