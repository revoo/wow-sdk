-- F10 is reserved for native follow. Only a keypress activates this button.
local button = CreateFrame("Button", "StateBridgeSDKFollow", UIParent, "SecureActionButtonTemplate")
button:RegisterForClicks("AnyDown", "AnyUp")
button:SetAttribute("type", "macro")
button:SetAttribute("macrotext", "/follow party1")

local function bind()
  if InCombatLockdown() then
    button:RegisterEvent("PLAYER_REGEN_ENABLED")
    return
  end
  button:UnregisterEvent("PLAYER_REGEN_ENABLED")
  SetOverrideBindingClick(button, true, "F10", "StateBridgeSDKFollow", "LeftButton")
end

button:RegisterEvent("PLAYER_LOGIN")
button:SetScript("OnEvent", bind)
