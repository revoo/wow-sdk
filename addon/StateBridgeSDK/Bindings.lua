-- Fixed party1 macros. Only a keypress activates a secure button.
local function bindMacro(key, name, macro)
  local button = CreateFrame("Button", name, UIParent, "SecureActionButtonTemplate")
  button:RegisterForClicks("AnyDown", "AnyUp")
  button:SetAttribute("type", "macro")
  button:SetAttribute("macrotext", macro)
  SetOverrideBindingClick(button, true, key, name, "LeftButton")
end

local events = CreateFrame("Frame")
local function bind()
  if InCombatLockdown() then
    events:RegisterEvent("PLAYER_REGEN_ENABLED")
    return
  end
  events:UnregisterEvent("PLAYER_REGEN_ENABLED")
  events:UnregisterEvent("PLAYER_LOGIN")
  bindMacro("F10", "StateBridgeSDKFollow", "/follow party1")
  bindMacro("F9", "StateBridgeSDKRejuvenation", "/cast [@party1,help,nodead] Rejuvenation")
  bindMacro("F8", "StateBridgeSDKHealingTouch", "/cast [@party1,help,nodead] Healing Touch")
end

events:RegisterEvent("PLAYER_LOGIN")
events:SetScript("OnEvent", bind)
