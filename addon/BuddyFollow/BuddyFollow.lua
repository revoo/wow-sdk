-- No saved macro or action-bar slot. Only a key press activates the secure button.
local owner = CreateFrame("Frame")
local name = "BuddyFollowPartyOne"
local action = "CLICK " .. name .. ":LeftButton"
local button, index

local function duo()
  return not IsInRaid() and GetNumSubgroupMembers() == 1 and UnitExists("party1")
end

-- StateBridgeSDK polls this on every frame, including during combat lockdown.
function StateBridgeSDKFollowKey()
  if not index or not duo() then return end
  local key = "F" .. index
  if GetBindingAction(key, false) == "" and GetBindingAction(key, true) == action
     and button:GetAttribute("type") == "macro"
     and button:GetAttribute("macrotext") == "/follow party1" then
    return index
  end
end

local function refresh()
  if InCombatLockdown() then return end
  if index then
    if StateBridgeSDKFollowKey() then return end
    index = nil
    ClearOverrideBindings(owner)
  end
  if not duo() then return end
  if not button then
    button = CreateFrame("Button", name, UIParent, "SecureActionButtonTemplate")
    button:RegisterForClicks("AnyDown", "AnyUp")
    button:SetAttribute("type", "macro")
    button:SetAttribute("macrotext", "/follow party1")
  end
  for n = 12, 1, -1 do
    local key = "F" .. n
    if GetBindingAction(key, false) == "" and GetBindingAction(key, true) == "" then
      SetOverrideBindingClick(owner, false, key, name, "LeftButton")
      index = n
      if StateBridgeSDKFollowKey() then
        print("BuddyFollow: /follow party1 bound to " .. key)
        return
      end
      index = nil
      ClearOverrideBindings(owner)
      break
    end
  end
  print("BuddyFollow: no verified free function key")
end

owner:RegisterEvent("PLAYER_ENTERING_WORLD")
owner:RegisterEvent("GROUP_ROSTER_UPDATE")
owner:RegisterEvent("PLAYER_REGEN_ENABLED")
owner:SetScript("OnEvent", function()
  local ok = pcall(refresh)
  if not ok then
    index = nil
    print("BuddyFollow: binding unavailable")
  end
end)
