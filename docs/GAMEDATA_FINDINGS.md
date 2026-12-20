# GameData Findings Report: WoW: Forever (Interface 16001) Lua API vs. Pixel Bridge

> [!IMPORTANT]
> **Purpose of this scratchpad:** Complete inventory of what game state WoW: Forever (`1.60.1`, Interface `16001`) exposes cleanly in Lua, what requires **StateBridge** widget/pixel workarounds, what stays invisible without future OpenCV (`cv2`), and what needs live in-game verification (`❓ CHECK IN-GAME`) before locking down the SDK schema and PDF API Manual.

---

## Legend: Transport Tiers & Verification Confidence

Every API capability in this report is tagged with both **how Python gets it** and **how confident we are**:

| Transport Tier | Meaning | Accuracy / Latency |
|---|---|---|
| `Cell (24-bit Lua)` | Plain Lua value encoded as an 8×8 px RGB square (`0..16,777,215`). | Exact (0-bit error in 2,531 sampled frames), per-frame `OnUpdate`. |
| `Widget-Bypass (Pixel)` | Lua value is a **Secret Value** (`issecretvalue == true`), so Lua feeds it straight into a Blizzard widget (`StatusBar`, `SetAlphaFromBoolean`, `ColorCurve`, `Cooldown`) and Python reads the rendered pixels. | ~0.2% resolution on a 500 px `StatusBar` (~1 HP at 491 max HP), per-frame. |
| `Screen Marker` | Lua cannot query screen `(x, y)` coordinates, so Lua pins an 8×8 colored square onto a frame (`C_NamePlate`) and Python locates it in the captured image. | Exact screen pixel bounding box; limited to on-screen plates (≤ 41 yd). |
| `Pure CV (v0.2+)` | Invisible to Lua (no unit token, behind camera, or out of nameplate range); read from `bot.latest_frame()` via OpenCV later. | Heuristic / vision-dependent. |
| `Hard Blocked` | Unavailable to untainted addons (`CLEU`, `#noinstance` positions, hostile aura lists in combat). | Cannot be read by addon or widget. |

| Confidence Tag | Meaning |
|---|---|
| `✅ PROVEN LIVE` | Confirmed running on WoW: Forever `1.60.1` (`16001`) by [M0-findings.md](../docs/M0-findings.md), [probe-build-plan.md](../docs/probe-build-plan.md), [Probe.lua](../addon/StateBridge/Probe.lua), [StateBridge.lua](../addon/StateBridge/StateBridge.lua), or `forever-addon-kit`. |
| `📘 DOCS 16001 / 12.x` | Confirmed present in Blizzard's generated Forever `16001` API documentation (builds `70790` / `71139`) or Mainline `12.0–12.1.5` documentation; minor runtime secrecy nuances possible. |
| `❓ CHECK IN-GAME` | Exists in the API, or has undocumented Forever `16001` secrecy / combat behavior (`?? Maybe can get X — need to check in-game`). |
| `🚫 BLOCKED` | Proven secret/restricted with no plain Lua read path. |

---

## 1. Executive Architecture: WoW: Forever (`16001`) Is a "Third Client"

WoW: Forever is **not** Classic Era under the hood — it is the **1–60 Classic world running Mainline `12.1.5`'s UI & Midnight Secret Values security sandbox**:

- **Client Identifiers:** Interface `16001`, `WOW_PROJECT_ID = 18` (`WOW_PROJECT_CAMELOT`, whereas Retail is `1` and Classic Era is `2`). Classic compatibility shims (`Blizzard_Deprecated/Classic/*`) do **not** load.
- **Classic Globals Removed:** Old globals (`GetSpellInfo`, `GetItemInfo`, `GetSpellCooldown`, `UnitBuff`, `GetTalentInfo`, `GetNumTradeSkills`, `COMBAT_LOG_EVENT_UNFILTERED`) are missing or restricted. Modern namespaces (`C_Spell`, `C_Item`, `C_UnitAuras`, `C_ActionBar`, `C_Traits`, `C_TradeSkillUI`, `C_Secrets`) are required.
- **Secret Values Everywhere:** **4,025 documented API entries** carry `Secret*` metadata on Forever (vs. 3 on Classic Anniversary).
- **What Lua CAN vs. CANNOT Do With a Secret Value:**
  - **Allowed:** Store in locals/tables, pass to Lua functions, concatenate / `string.format` (produces a secret string), inspect `type(v)`, check `issecretvalue(v)` / `issecrettable(t)` / `canaccessvalue(v)` / `C_Secrets.*` (27 predicates), and **pass straight into sanctioned Blizzard widget methods** (`StatusBar:SetValue`, `StatusBar:SetMinMaxValues`, `Texture:SetAlphaFromBoolean`, `ColorCurve`, etc.).
  - **Forbidden (throws Lua error immediately):** Arithmetic (`+`, `-`, `*`, `/`), comparisons (`<`, `>`, `==`, `~=`), truthiness tests (`if secretBool then`), length (`#secret`), table indexing (`t[secret]`), calling, or passing into `C_ChatInfo.SendAddonMessage`.
- **Open World vs. Instance/Boss Divide:**
  - `#noinstance` APIs (`UnitPosition`, `GetPlayerFacing`, `UnitDistanceSquared`) return `nil` or are blocked inside dungeons/raids/battlegrounds.
  - Under instance/encounter lockdowns, `UnitName`, `UnitGUID`, `UnitClass`, `UnitThreatSituation`, `UnitHealthMax`, `UnitPowerMax`, and chat events (`CHAT_MSG_*`) can also flip secret.

> [!TIP]
> **Why StateBridge Has an Unfair Advantage:** Normal WoW addons cannot make decisions from secret values because Lua isn't allowed to read them back out of a widget. Because StateBridge renders those secret values into **flat, pixel-exact UI widgets** and Python captures the screen, our SDK legally reads exact percentages and booleans without reading process memory.

---

## 2. Domain 1 — Player Vitals, Resources & Class State

| Game Data | Native Lua API | Transport Tier | Status | Notes & Forever `16001` Nuances |
|---|---|---|---|---|
| **Player Health (Current / % / Missing)** | `UnitHealth("player")`, `UnitHealthPercent`, `UnitHealthMissing` | `Widget-Bypass (Pixel)` | `✅ PROVEN LIVE` | Secret in **all** states (even idle!). Feed directly to `StatusBar:SetValue()` (500 px bar = 0.2% resolution, 0.04 pt median error in [M0-findings.md](../docs/M0-findings.md)). |
| **Player Max Health** | `UnitHealthMax("player")` | `Cell (24-bit Lua)` | `✅ PROVEN LIVE` | Plain number in open world (idle & combat). May flip secret inside restricted instances (`C_Secrets.ShouldUnitHealthMaxBeSecret`). |
| **Primary Power (Mana / Rage / Energy / Focus)** | `UnitPower("player", powerType)`, `UnitPowerPercent` | `Widget-Bypass (Pixel)` | `✅ PROVEN LIVE` | Energy is secret in all states on Forever; Mana/Rage/Focus follow the same rule → one generic 500 px bar covers every class! |
| **Primary Power Max & Type** | `UnitPowerMax("player", pt)`, `UnitPowerType("player")` | `Cell (24-bit Lua)` | `✅ PROVEN LIVE` | `0=Mana, 1=Rage, 2=Focus, 3=Energy`. Plain in open world; power bar color or type cell tells Python which resource the bar tracks. |
| **Combo Points** | `UnitPower("player", 4)` / `GetComboPoints("player", "target")` | `Cell (24-bit Lua)` | `✅ PROVEN LIVE` | Plain integer in all states on Forever (`0..5`). |
| **Stances / Stealth / Druid Forms** | `GetShapeshiftForm()`, `GetShapeshiftFormID()`, `IsStealthed()` | `Cell (24-bit Lua)` | `✅ PROVEN LIVE` (`IsStealthed`) / `❓ CHECK IN-GAME` | `IsStealthed()` proven live; `GetShapeshiftForm()` is documented safe in 12.0 (`AURA_DETECTION_ALTERNATIVES.md`), verify in Forever combat. |
| **Shaman Totems (Slots 1–4)** | `GetTotemInfo(slot)` (`haveTotem, name, startTime, duration, icon`) | `Cell (24-bit Lua)` | `❓ CHECK IN-GAME` | `C_Secrets` has a totem predicate (`ShouldTotem...BeSecret`); check whether `haveTotem` stays plain in Forever open-world combat. |
| **Weapon Enchants (Poisons / Imbues / Stones)** | `GetWeaponEnchantInfo()` | `Cell (24-bit Lua)` | `✅ PROVEN LIVE` | Confirmed non-secret in [StateBridge.lua](../addon/StateBridge/StateBridge.lua) (MH & OH active + expiration ms) and 12.0 docs. |
| **Absorbs & Predicted Incoming Heals** | `UnitGetTotalAbsorbs("player")`, `UnitGetIncomingHeals("player")` | `Widget-Bypass (Pixel)` | `❓ CHECK IN-GAME` | Secret in 12.x combat; can feed a `StatusBar` or `UnitHealPredictionCalculator` if ever needed. |
| **Pet Vitals & Happiness** | `UnitExists("pet")`, `UnitIsDead("pet")`, `C_PetInfo.GetPetHappiness()`, `UnitHealth("pet")`, `UnitPower("pet")` | `Cell` + `Widget-Bypass` | `📘 DOCS 16001` / `❓ CHECK IN-GAME` | `GetPetHappiness()` is confirmed Forever-only (`oUF`); `UnitHealth("pet")` likely requires a mini `StatusBar` if building a Hunter/Warlock bot. |
| **Level, XP, Rested, Money** | `UnitLevel`, `UnitXP`, `UnitXPMax`, `GetRestState`, `GetMoney` | `Cell (24-bit Lua)` | `✅ PROVEN LIVE` | All plain integers in open world. |
| **Player Combat Ratings & Primary Stats** | `UnitStat`, `UnitArmor`, `UnitAttackPower`, `GetCritChance`, `GetHaste`, `GetPowerRegen` | `Cell (24-bit Lua)` | `📘 DOCS 16001` | Plain out of combat; `UnitStat` can turn secret when stats are restricted in instances. |
| **Combat / Lockdown Flags** | `UnitAffectingCombat("player")`, `InCombatLockdown()` | `Cell (24-bit Lua)` | `✅ PROVEN LIVE` | Always plain booleans. |

---

## 3. Domain 2 — World Position, Orientation, Movement & Death

| Game Data | Native Lua API | Transport Tier | Status | Notes & Forever `16001` Nuances |
|---|---|---|---|---|
| **World Coordinates `(north, west)`** | `UnitPosition("player")` (`x=north, y=west, z, instance`) | `Cell (24-bit Lua)` | `✅ PROVEN LIVE` | Encoded as signed 1/16 yd (`±524,288 yd`). Exact in open world; **`#noinstance`** (blocked inside dungeons/raids/BGs). |
| **World Height `(Z)`** | 3rd return of `UnitPosition("player")` | `Hard Blocked` | `🚫 BLOCKED` | **Verified live in [HANDOFF.md](../HANDOFF.md#L413-L414):** `z` is `0` across all 412 probe reads (even while falling!). Multi-floor caves/crypts remain ambiguous in 2D `NavMesh.snap()`. |
| **Zone Map ID & Map `(x, y)`** | `C_Map.GetBestMapForUnit("player")`, `C_Map.GetPlayerMapPosition(id, "player")` | `Cell (24-bit Lua)` | `✅ PROVEN LIVE` | Returns `uiMapID` + `0..1` normalized map coords in open world (`#noinstance`). |
| **Zone / Subzone Names & Resting** | `GetZoneText()`, `GetSubZoneText()`, `IsResting()` | `Cell (24-bit Lua)` | `📘 DOCS 16001` | Plain strings / bool (`IsResting()` tells if character is in an Inn or capital city). |
| **Player Facing (Yaw Radians)** | `GetPlayerFacing()` | `Cell (24-bit Lua)` | `✅ PROVEN LIVE` | `0..2π` radians counter-clockwise from north; `#noinstance`. |
| **Movement Speed** | `GetUnitSpeed("player")` | `Cell` (OOC) / `🚫` (Combat) | `✅ PROVEN LIVE` | [M0-findings.md](../docs/M0-findings.md#L25): **turns secret in combat!** Derive speed in Python from `(world_x, world_y)` deltas instead. |
| **Motion Flags (Swim / Fall / Submerged)** | `IsSwimming()`, `IsFalling()`, `IsSubmerged()` | `Cell (24-bit Lua)` | `✅ PROVEN LIVE` | All plain booleans; [StateBridge.lua](../addon/StateBridge/StateBridge.lua) also tracks fall duration (`>= 0.3s`) in `OnUpdate`. |
| **Mounted / Indoors / On Flight Path** | `IsMounted()`, `IsIndoors()`, `UnitOnTaxi("player")`, `IsFlying()` | `Cell (24-bit Lua)` | `📘 DOCS 16001` / `❓ CHECK IN-GAME` | Logged in [Probe.lua](../addon/StateBridge/Probe.lua#L303); verify none turn secret during combat. |
| **Breath / Fatigue Timer** | `GetMirrorTimerInfo(1..3)` + `MIRROR_TIMER_*` | `Cell (24-bit Lua)` | `✅ PROVEN LIVE` | `BREATH` timer (`60000 ms`) verified underwater in `Probe.lua`. |
| **Dead, Ghost, Corpse & Rez State** | `UnitIsDead("player")`, `UnitIsGhost("player")`, `C_DeathInfo.GetCorpseMapPosition(mapID)`, `GetCorpseRecoveryDelay()`, `ResurrectHasSickness()`, `UnitHasIncomingResurrection("player")` | `Cell (24-bit Lua)` | `✅ PROVEN LIVE` (dead/ghost) / `❓ CHECK IN-GAME` (corpse pos & delay) | `C_DeathInfo.GetCorpseMapPosition` gives map `(0..1)` corpse coords (confirm reliability across Forever zones & subzones). |

---

## 4. Domain 3 — Target, Focus, Mouseover & Soft-Targeting

| Game Data | Native Lua API | Transport Tier | Status | Notes & Forever `16001` Nuances |
|---|---|---|---|---|
| **Target Health %** | `UnitHealth("target")`, `UnitHealthMax("target")` | `Widget-Bypass (Pixel)` | `✅ PROVEN LIVE` | **Both current and max HP are secret on targets in all states!** Passing both into `StatusBar:SetMinMaxValues(0, maxHp)` + `SetValue(hp)` worked across 8,200+ live updates with zero errors. |
| **Target Exists / Attackable / Dead / Combat** | `UnitExists`, `UnitCanAttack`, `UnitCanAssist`, `UnitIsEnemy`, `UnitIsDead`, `UnitAffectingCombat` | `Cell (24-bit Lua)` | `✅ PROVEN LIVE` | Note: `UnitCanAttack("player", "target")` is the real attackability check (`UnitIsEnemy` can be false on neutral yellow mobs!). |
| **Target Name, Level, Class & Type** | `UnitName`, `UnitLevel`, `UnitClassification`, `UnitCreatureType`, `UnitCreatureFamily`, `UnitIsPlayer`, `UnitClass` | `Cell (24-bit Lua)` | `✅ PROVEN LIVE` | `UnitClassification` (`normal`, `elite`, `rare`, `rareelite`, `worldboss`, `trivial`, `minus`). Can turn secret in restricted instances. |
| **Target GUID, Spawn Uniqueness & NPC ID** | `UnitGUID("target")` + `strsplit("-", guid)` | `Cell (24-bit Lua)` | `✅ PROVEN LIVE` / `❓ CHECK IN-GAME` | Used as 24-bit `guid_hash` to separate identical-name mobs + `npc_id` (field 6). **Recheck post-Nov 2026 LayerSwap hotfixes:** Blizzard masked realm/spawn bits in some builds to block layer detection — verify field 6 (`npc_id`) & spawn UID uniqueness still hold! |
| **Tapped / Trivial / Has Mana** | `UnitIsTapDenied("target")`, `UnitIsTrivial("target")`, `UnitPowerType("target")`, `UnitPowerMax("target", 0)` | `Cell (24-bit Lua)` | `✅ PROVEN LIVE` | `UnitIsTapDenied` catches mobs tagged by other players; `UnitPowerMax("target", 0)` tells whether a mob has a mana pool (caster). |
| **Target's Target & Aggro / Threat** | `UnitIsUnit("targettarget", "player")`, `UnitThreatSituation("player", "target")`, `UnitDetailedThreatSituation` | `Cell (24-bit Lua)` | `✅ PROVEN LIVE` (open world) | `Probe.lua` confirmed plain in open-world combat; `Threat` can return secret values in instances. |
| **Mouseover Unit** | `UnitExists("mouseover")` + all unit queries above | `Cell (24-bit Lua)` | `✅ PROVEN LIVE` | Works cleanly on hover (`StateBridge.lua` `MOUSE_*` cells). |
| **Soft-Targeting (`softenemy` / `softinteract`)** | `UnitExists("softinteract")`, `UnitName("softinteract")`, `UnitExists("softenemy")` | `Cell (24-bit Lua)` | `❓ CHECK IN-GAME` | Mainline `10.0+` tokens are in the shared UI docs — **huge win if active on Forever!** Would let Python read what corpse, NPC, herb, or ore node is directly in front of you without pressing Tab. |
| **Focus Target (`"focus"`)** | Same unit queries on `"focus"` | `Cell (24-bit Lua)` | `📘 DOCS 16001` | Available whenever your bot uses `/focus` (e.g., tracking a healer or patrol). |

---

## 5. Domain 4 — Nameplates & Spatial Awareness

| Game Data | Native Lua API | Transport Tier | Status | Notes & Forever `16001` Nuances |
|---|---|---|---|---|
| **On-Screen Nameplates List & Screen `(x, y)`** | `C_NamePlate.GetNamePlates()`, `plate:GetSize()` | `Cell` + `Screen Marker` | `✅ PROVEN LIVE` | Max ~41 yd range. Lua pins a uniquely colored 8×8 square to each plate frame; Python locates the squares in the frame and maps `screen_x` to camera bearing (`atan(x)`). |
| **Per-Plate Unit Metadata** | `UnitLevel`, `UnitReaction`, `UnitCanAttack`, `UnitIsDead`, `UnitAffectingCombat`, `UnitIsPlayer`, `UnitIsTapDenied`, `UnitClassification`, `UnitGUID`, `UnitIsUnit(u.."target", "player")`, `UnitThreatSituation` | `Cell (24-bit Lua)` | `✅ PROVEN LIVE` | Up to 10 plates packed in 30 cells + rotating 12-cell plate name (`0.1s` cycle). |
| **Hostile Plates Behind the Camera** | `C_NamePlateManager.IsNamePlateUnitBehindCamera` | `Hard Blocked` | `🚫 BLOCKED` | **Proven live in [probe-build-plan.md](../docs/probe-build-plan.md#L347):** hostile mobs behind the camera are **removed completely** from `GetNamePlates()` (only close friendly NPCs keep a plate). |
| **Off-Target Plate Health %** | `UnitHealth("nameplateN")`, `UnitHealthMax("nameplateN")` | `Widget-Bypass (Pixel)` | `❓ CHECK IN-GAME` | **New SDK opportunity:** today StateBridge only reads Target HP%. Painting 100 px mini-bars for `nameplate1..4` (or `focus`) would give live HP% of multi-pull adds! |
| **Exact Mob `(world_x, world_y)` Coordinates** | `UnitPosition("nameplateN")` / `UnitPosition("target")` | `Hard Blocked` | `🚫 BLOCKED` | Blizzard returns `nil` for non-player/non-party units. Must infer position from nameplate bearing + range brackets + `NavMesh.plate_way()` (or future `cv2`). |

> [!WARNING]
> **Forever Beta Nameplate Event Quirk:** Community testers reported `NAME_PLATE_UNIT_ADDED` can occasionally fire before `plate.namePlateUnitToken` is populated. Sweeping `C_NamePlate.GetNamePlates()` every frame in `OnUpdate` (as `StateBridge.lua` does) avoids this race condition completely.

---

## 6. Domain 5 — Deep Dive: The 8-Slot Action Bar Watcher (`C_ActionBar`)

Because combat is a Day-1 goal for v0.1, replacing `wow-bot`'s hardcoded Rogue spell cells with a **generic 8-slot `C_ActionBar` watcher** gives you a clean, class-agnostic combat sensor for *any* class, spec, or spell rank.

### Verified `C_ActionBar` API Surface (Forever `16001` Build `70790`)

| Need | API Call | Expected Return / Secrecy | Status |
|---|---|---|---|
| **Slot populated?** | `C_ActionBar.HasAction(slot)` | `bool` (plain) | `📘 DOCS 16001` |
| **Spell/Item in slot** | `C_ActionBar.GetSpell(slot)` / `GetActionInfo(slot)` | `spellID` or `(type, id, subType)` — filter `"assistedcombat"` | `📘 DOCS 16001` |
| **Usable & Resource Check** | `C_ActionBar.IsUsableAction(slot)` | `isUsable, isLackingResources` (`C_Spell.IsSpellUsable` is proven plain in combat!) | `📘 DOCS 16001` / `❓ CHECK IN-GAME` |
| **In Range of Target** | `C_ActionBar.IsActionInRange(slot, "target")`, `HasRangeRequirements(slot)` | `true` / `false` / `nil` (note: 0–0 yd melee spells always return `true`!) | `📘 DOCS 16001` / `❓ CHECK IN-GAME` |
| **Cooldown & GCD State** | `C_ActionBar.GetActionCooldown(slot)` | Table `{startTime, duration, isEnabled, modRate, isActive, isOnGCD}`. On `C_Spell.GetSpellCooldown`, `startTime`/`duration` are secret in combat while **`.isActive` & `.isOnGCD` stay plain booleans**! | `📘 DOCS 16001` / `❓ CHECK IN-GAME` |
| **Exact Cooldown % (Optional)** | `C_ActionBar.GetActionCooldownDuration(slot, ignoreGCD)` | `LuaDurationObject` → pipe to `StatusBar:SetTimerDuration` / `Cooldown` | `📘 DOCS 16001` / `❓ CHECK IN-GAME` |
| **Charges & Stack Counts** | `C_ActionBar.GetActionCharges(slot)`, `GetActionUseCount(slot)` | Charge count / item count (check if secret in combat) | `📘 DOCS 16001` / `❓ CHECK IN-GAME` |
| **Active / Auto-Repeat / Interrupt** | `IsCurrentAction(slot)`, `IsAutoRepeatAction(slot)` (Wand/Shoot/Auto Shot), `IsInterruptAction(slot)` | `bool` | `📘 DOCS 16001` |
| **Stance / Stealth Bar Paging** | `C_ActionBar.GetActionBarPage()`, `GetBonusBarOffset()` | Tells you when Stealth / Battle Stance / Bear / Cat form remaps bar 1 (`slots 1..12` → bonus bar `73..120`) | `📘 DOCS 16001` |
| **Proc Glow (Overpower / Clearcasting / etc.)** | `C_SpellActivationOverlay.IsSpellOverlayed(spellID)` | `bool` — documented always safe in 12.0 (`AURA_DETECTION_ALTERNATIVES.md`) | `📘 DOCS 12.0` / `❓ CHECK IN-GAME` |

### Strip Encoding Used in `wow-sdk` v0.1 (`4` Cells = `32 px`, 12 Bits/Slot)

In [IMPLEMENTATION_PLAN.md](IMPLEMENTATION_PLAN.md), the 8 watched slots (`1..8` on the active bar page/bonus bar) pack cleanly at **2 slots per 24-bit cell (`ACTION_BAR_0..3`, 4 cells, 12 bits per slot)** with zero cross-cell bit splitting:

- **Bit `0` — `has_action`:** `HasAction(slot)`
- **Bits `1..2` — Cooldown State:** `0` = unknown, `1` = ready, `2` = GCD only (`isOnGCD`), `3` = cooling (`isActive`)
- **Bit `3` — `usable_known`, Bit `4` — `usable`, Bit `5` — `lacking_resources`:** `IsUsableAction(slot)`
- **Bits `6..7` — Range:** `0` = none/no target, `1` = in range, `2` = out of range, `3` = unknown
- **Bit `8` — `procced`:** `C_SpellActivationOverlay.IsSpellOverlayed(spellID)`
- **Bit `9` — `is_current`:** `IsCurrentAction(slot)` or `IsAutoRepeatAction(slot)`
- **Bit `10` — `is_interrupt`:** `IsInterruptAction(slot)`
- **Bit `11` — Reserved (`0`)**

*(If you want `IsActionInRange` on macros, verify in game whether `#showtooltip` macros forward `IsActionInRange(slot, "target")` properly on Forever `16001`.)*

---

## 7. Domain 6 — Spells, Casts, Channels, Swing Timer & Combat Events

| Game Data | Native Lua API | Transport Tier | Status | Notes & Forever `16001` Nuances |
|---|---|---|---|---|
| **Raw Combat Log (`CLEU`)** | `COMBAT_LOG_EVENT_UNFILTERED` | `Hard Blocked` | `🚫 BLOCKED` | Removed/restricted in `12.0+` & Forever `16001`. Replace with unit events below. |
| **Player Cast Lifecycle** | `UNIT_SPELLCAST_SENT`, `_START`, `_STOP`, `_SUCCEEDED`, `_FAILED`, `_INTERRUPTED` (`"player"`) | `Cell (24-bit Lua)` | `✅ PROVEN LIVE` | Plain `spellID` & outcome events in combat ([probe-build-plan.md](../docs/probe-build-plan.md)). |
| **Player Cast / Channel Progress** | `UnitCastingInfo("player")`, `UnitChannelInfo("player")`, `UnitCastingDuration("player")` | `Cell` or `Widget-Bypass` | `❓ CHECK IN-GAME` | Check whether `startTimeMs` / `endTimeMs` for `"player"` stay plain in Forever combat; if secret, `UnitCastingDuration("player")` → `StatusBar` works cleanly. |
| **Target Is Casting / Channeling** | `UnitCastingInfo("target")`, `UnitChannelInfo("target")` + `UNIT_SPELLCAST_START/STOP` | `Cell (24-bit Lua)` | `✅ PROVEN LIVE` | **Key discovery ([probe-build-plan.md](../docs/probe-build-plan.md)):** `name`, `spellID`, `timing`, and `notInterruptible` are **HIDDEN (secret)** on hostile mobs, **but a secret non-nil return proves `target.is_casting == true`!** |
| **Target Cast Interruptibility (`notInterruptible`)** | 8th return of `UnitCastingInfo("target")` → `SetAlphaFromBoolean` | `Widget-Bypass (Pixel)` | `❓ CHECK IN-GAME` | Secret boolean in Lua — **test passing `notInterruptible` into `Texture:SetAlphaFromBoolean(notInt, 1, 0)`** to extract whether a mob cast can be kicked/counterspelled! |
| **Target Cast Spell School** | `UnitCastingInfo("target")` spellID → school | `Hard Blocked` | `🚫 BLOCKED` | Hostile cast `spellID` & `name` are secret (`nil`/opaque), so Lua cannot identify the spell school of an *in-progress* enemy cast. |
| **Hit / Damage Spell School** | `UNIT_COMBAT` (`unit, action, flag, amount, schoolMask`) | `Cell (24-bit Lua)` | `✅ PROVEN LIVE` | **`schoolMask` IS plain!** (`1=Physical, 2=Holy, 4=Fire, 8=Nature, 16=Frost, 32=Shadow, 64=Arcane`). [StateBridge.lua](../addon/StateBridge/StateBridge.lua) already reads `school == 8` to detect Nature/poison ticks! |
| **Player Spell Metadata (Cast Time / Range / Cost)** | `C_Spell.GetSpellInfo(id)`, `C_Spell.GetSpellPowerCost(id)` | `Cell (24-bit Lua)` | `📘 DOCS 16001` | Static metadata for player-known spells (`❓ CHECK IN-GAME` if tooltip/API exposes player spell school). |
| **Player Strike Outcomes on Target** | `UNIT_COMBAT "target"` (`WOUND`, `MISS`, `DODGE`, `PARRY`, `BLOCK`, `RESIST`, `IMMUNE`, `EVADE`, `CRITICAL`) | `Cell (24-bit Lua)` | `✅ PROVEN LIVE` | Arrives in the **exact same frame** (`0.00 s` lag) as `UNIT_SPELLCAST_SUCCEEDED` (`81/81` paired in `probe-build-plan.md`). Treat `amount` as unreliable/hidden (`70888` hid amount). |
| **Auto-Attack & Swing Timer** | `PLAYER_ENTER_COMBAT`, `PLAYER_LEAVE_COMBAT`, `PLAYER_SWING(duration, swingType)` | `Cell (24-bit Lua)` | `✅ PROVEN LIVE` (`ENTER/LEAVE`) / `❓ CHECK IN-GAME` (`PLAYER_SWING`) | Thunderz confirmed `PLAYER_SWING` fires for melee auto-attacks; verify Hunter Auto Shot & `C_SwingTimer` on current build (`IsTargetWithinSwingRange` returns `nil`). |
| **Kill Credit & Target Death** | `PARTY_KILL` (`killerGUID == player`), `UNIT_DIED` | `Cell (24-bit Lua)` | `✅ PROVEN LIVE` | Tells your kill apart from someone else's kill. |
| **Red UI Error Messages** | `UI_ERROR_MESSAGE` (`errorType, message`) | `Cell (24-bit Lua)` | `✅ PROVEN LIVE` | Gives exact client reason: `facing`, `range`, `sight`, `too_close`, `stunned`, etc. |
| **Loss of Control (Stun / Fear / Root / Silence)** | `C_LossOfControl.GetActiveLossOfControlData(1)`, `LOSS_OF_CONTROL_ADDED` | `Cell (24-bit Lua)` | `❓ CHECK IN-GAME` | Critical combat primitive (`locType`, `duration`, `lockoutSchool`) — verify whether fields stay plain in Forever combat! |
| **Post-Combat Damage Meter** | `C_DamageMeter.GetCombatSessionFromType(1, 7/10)` | `Cell (24-bit Lua)` | `✅ PROVEN LIVE` (OOC) / `🚫` (Combat) | Hidden while in combat; readable 1 s after `PLAYER_REGEN_ENABLED` for damage taken/dealt per spell & mob. |

---

## 8. Domain 7 — Buffs, Debuffs & Auras (The Secret-Value Frontier)

| Game Data | Native Lua API | Transport Tier | Status | Notes & Forever `16001` Workarounds |
|---|---|---|---|---|
| **Player Buffs & Debuffs (Out of Combat)** | `C_UnitAuras.GetAuraDataByIndex("player", i, "HELPFUL" \| "HARMFUL")` | `Cell (24-bit Lua)` | `✅ PROVEN LIVE` | **100% readable out of combat:** `name`, `spellId`, `dispelName` (`Poison/Disease/Curse/Magic`), `applications`, `duration`, `expirationTime` ([probe-build-plan.md](../docs/probe-build-plan.md)). |
| **Player Auras (In Combat)** | `C_UnitAuras.GetAuraDataByIndex` / `GetUnitAuras` | `Hard Blocked` (generic scan) | `✅ PROVEN LIVE` (`🚫` error) | `C_Secrets.ShouldAurasBeSecret()` turns `true`; generic by-index scan throws taint error in combat (`12.1+`). |
| **Exempt Self-Buff Direct Lookup** | `C_Secrets.GetSpellAuraSecrecy(spellID)` + `C_UnitAuras.GetPlayerAuraBySpellID(spellID)` | `Cell (24-bit Lua)` | `❓ CHECK IN-GAME` | Blizzard marks specific self-buffs `NeverSecret (0)` (e.g., Battle Shout, Slice and Dice, Food/Drink, Stealth). Check your class buffs on Forever! |
| **In-Combat Buff Duration Inference** | `auraInstanceID` (`NeverSecret`) + `UNIT_SPELLCAST_SUCCEEDED` + OOC duration cache | `Cell (24-bit Lua)` | `📘 DOCS 12.x` | Proven `JustAC` / `ForeverCDM` pattern: `auraInstanceID` stays plain; track buffs you cast yourself by pairing `SUCCEEDED` with duration learned out of combat. |
| **Hostile Target Debuffs (In Combat)** | `C_UnitAuras.GetAuraDataByIndex("target", ...)` | `Hard Blocked` | `🚫 BLOCKED` | Closed on `12.1+` for tainted code (only engine-driven display containers remain). Track your own DoTs locally via `UNIT_SPELLCAST_SUCCEEDED` + `target_guid`! |
| **Secret Aura Duration Bar** | `C_UnitAuras.GetAuraDuration(unit, auraInstanceID)` → `StatusBar:SetTimerDuration` | `Widget-Bypass (Pixel)` | `❓ CHECK IN-GAME` | Pipes remaining buff/debuff time visually if `auraInstanceID` is known. |

---

## 9. Domain 8 — Range & Distance Checking (Combat-Safe Yard Brackets)

Because `UnitPosition("target")` is blocked, Lua gives **exact distance brackets** instead of floating-point yards:

| Check | Native Lua API | Yard Range | Status | Notes & Gotchas |
|---|---|---|---|---|
| **Any Action Bar Slot** | `C_ActionBar.IsActionInRange(slot, "target")` | Spell's exact yards | `📘 DOCS 16001` / `❓ CHECK IN-GAME` | Class-agnostic way to check melee (`5 yd`), pull (`30 yd`), or heal (`40 yd`) range. |
| **Named Spell Range** | `C_Spell.IsSpellInRange(spellName, "target")` | Spell's exact yards | `✅ PROVEN LIVE` | **Gotcha 1:** Pass spell *name* (rank-specific IDs stop answering after training!). **Gotcha 2:** `0–0 yd` melee spells (like plain Strike) return `true` at *any* range — use a true 5 yd ability. |
| **Consumable / Item Range Checks** | `C_Item.IsItemInRange(itemID, "target")` | `20 yd`, `30 yd`, `35 yd` | `✅ PROVEN LIVE` (Thunderz) | Even without a ranged class spell, keeping cheap range-check items in bags gives clean 20/30/35 yd brackets in combat! |
| **Engine Interact Distance** | `CheckInteractDistance("target", index)` | `1/4 = ~28 yd`, `2 = ~11 yd`, `3 = ~10 yd` | `✅ PROVEN LIVE` (`M0`) / `❓` in combat | Plain in `M0` sweeps; wrap in `pcall` as Mainline docs mark `#nocombat`. |
| **Group Member 40 yd Range** | `UnitInRange(unit)` | `40 yd` (`#grouponly`) | `📘 DOCS 16001` | Works for `party1..4` / `raid1..40`. |

---

## 10. Domain 9 — Bags, Items, Equipment, Loot, Vendor & Professions

| Game Data | Native Lua API | Transport Tier | Status | Notes |
|---|---|---|---|---|
| **Bag Slots, Free Space & Contents** | `C_Container.GetContainerNumFreeSlots`, `GetContainerNumSlots`, `GetContainerItemID`, `GetContainerItemInfo`, `C_Item.GetItemCount`, `C_Item.GetItemInfo` | `Cell (24-bit Lua)` | `✅ PROVEN LIVE` | `GetItemInfo` is async (`ITEM_DATA_LOAD_RESULT`); `GetContainerItemInfo` returns stack count, quality, locked, lootable. |
| **Item Cooldowns (Potions / Hearthstone)** | `C_Item.GetItemCooldown(itemID)` | `Cell (24-bit Lua)` | `✅ PROVEN LIVE` | Proven readable in combat for Health Potions (`StateBridge.lua`) and out of combat for Hearthstone. |
| **Equipped Gear & Durability** | `GetInventoryItemID("player", slot)`, `GetInventoryItemDurability(slot)` | `Cell (24-bit Lua)` | `✅ PROVEN LIVE` | Slots `1..19`; `StateBridge.lua` computes lowest gear durability % (and optionally separates ranged/ammo slot). |
| **Lootable / Skinnable Corpses & Loot Window** | `CanLootUnit(guid)` (`hasLoot, canLoot`), `GetNumLootItems()`, `GetLootSlotInfo(i)`, `GetLootSourceInfo(i)`, `C_TooltipInfo.GetUnit("target")` | `Cell (24-bit Lua)` | `✅ PROVEN LIVE` | `CanLootUnit` + `C_TooltipInfo` (`"Skinnable"`) verified live in `StateBridge.lua`; `LOOT_OPENED` + `GetLootSourceInfo` confirm looted corpse GUID. |
| **Merchant / Vendor & Repair Cost** | `MERCHANT_SHOW`/`CLOSED`, `GetMerchantNumItems()`, `GetMerchantItemInfo(i)`, `CanMerchantRepair()`, `GetRepairAllCost()` | `Cell (24-bit Lua)` | `✅ PROVEN LIVE` (`merchant_open`) / `📘 DOCS` | Full bag/repair automation runs cleanly while merchant is open (`Auto-Loot` / sell macro). |
| **Professions & Recipes** | `GetProfessions()`, `GetProfessionInfo(idx)`, `C_TradeSkillUI.*` | `Cell (24-bit Lua)` | `✅ PROVEN LIVE` (`Skinning`) / `📘 DOCS 16001` | Classic `GetNumTradeSkills` is **removed**; use `C_TradeSkillUI`. |

---

## 11. Domain 10 — Quests, NPC Dialogs, Popups, Taxi & Mail

| Game Data | Native Lua API | Transport Tier | Status | Notes |
|---|---|---|---|---|
| **Quest Log, Objectives & Completed Quests** | `C_QuestLog.GetNumQuestLogEntries`, `GetInfo`, `GetQuestObjectives`, `GetAllCompletedQuestIDs`, `IsComplete` | `Cell (24-bit Lua)` | `✅ PROVEN LIVE` | Proven functional in [Quests.lua](../addon/StateBridge/Quests.lua); slow-changing data can rotate over a time-slotted cell if needed later. |
| **Quest Giver Frame** | `QUEST_DETAIL`, `QUEST_PROGRESS`, `QUEST_COMPLETE`, `GetNumAvailableQuests()`, `GetNumActiveQuests()` | `Cell (24-bit Lua)` | `📘 DOCS 16001` | Lets your bot know whether an NPC dialog is offering, completing, or waiting on a quest. |
| **Gossip Dialogs (Innkeeper / Spirit Healer / Trainer)** | `C_GossipInfo.GetOptions()`, `GetAvailableQuests()`, `GOSSIP_SHOW`/`CLOSED` | `Cell (24-bit Lua)` | `✅ PROVEN LIVE` | Used in [keymap.toml](../config/keymap.toml#L28) for Spirit Healer resurrection. |
| **Active Static Popup Type** | `StaticPopup1:IsShown()`, `StaticPopup1.which` | `Cell (24-bit Lua)` | `❓ CHECK IN-GAME` | Knowing *which* popup is open (`"DEATH"`, `"RECOVER_CORPSE"`, `"RESURRECT_NO_SICKNESS"`, `"PARTY_INVITE"`, `"LOOT_BIND"`) prevents blind `/click StaticPopup1Button1` presses! |
| **Flight Paths (Taxi) & Mail** | `TAXIMAP_OPENED`, `NumTaxiNodes()`, `TaxiNodeName(i)`, `MAIL_SHOW`, `GetInboxNumItems()`, `HasNewMail()` | `Cell (24-bit Lua)` | `📘 DOCS 16001` / `❓ CHECK IN-GAME` | Standard UI queries when interacting with Flight Masters or Mailboxes. |

---

## 12. Domain 11 — Party, Raid, Social & Chat

| Game Data | Native Lua API | Transport Tier | Status | Notes |
|---|---|---|---|---|
| **Group Roster, Roles & Online Status** | `IsInGroup()`, `IsInRaid()`, `GetNumGroupMembers()`, `UnitGroupRolesAssigned`, `UnitIsConnected` | `Cell (24-bit Lua)` | `📘 DOCS 16001` | **Gotcha:** Always check `C_Secrets.ShouldUnitIdentityBeSecret("party"..i)` in restricted instances before reading names/GUIDs. |
| **Party Member Position & HP%** | `UnitPosition("party1..4")`, `UnitHealth("party1..4")` → `StatusBar` | `Cell` + `Widget-Bypass` | `📘 DOCS 16001` / `❓ CHECK IN-GAME` | Useful if you ever build a follower/healer bot; party positions work outdoors (`#noinstance`). |
| **Chat, Whispers & Monster Emotes** | `CHAT_MSG_WHISPER`, `PARTY`, `SYSTEM`, `MONSTER_SAY/YELL/EMOTE` | `Cell` (unrestricted) / `🚫` (lockdown) | `📘 DOCS 16001` | Chat sender & text arrive as **secret values** during Chat Messaging Lockdown (`issecretvalue()` guard required before inspecting or encoding!). |
| **Addon-to-Addon Comms** | `C_ChatInfo.SendAddonMessage` | `Hard Blocked` in instances | `🚫 BLOCKED` | Blocked under instance lockdown (`AddOnMessageLockdown`). |

---

## 13. Domain 12 — The Secret-Value "Widget-Bypass" Playbook (vs. True CV Limits)

Blizzard's Midnight `Secret Values` architecture prevents addons from inspecting secret combat numbers in Lua, **but exposes four sanctioned UI rendering bridges** so addons can still draw unit frames, cast bars, cooldowns, and alert lights. For a pixel-reading SDK, every one of these bridges is a potential data pipe:

| Widget-Bypass Technique | Blizzard API | What It Unlocks for StateBridge | Status |
|---|---|---|---|
| **1. Flat `StatusBar` Fill** | `bar:SetMinMaxValues(0, secretMax)` + `bar:SetValue(secretCur)` | Exact **0.2% resolution** on any secret number/max pair: Player HP%, Player Power%, Target HP%, Pet HP%, Party HP%, Absorbs. | `✅ PROVEN LIVE` |
| **2. Duration `StatusBar` Fill** | `bar:SetTimerDuration(durationObj)` (e.g., `C_ActionBar.GetActionCooldownDuration`, `UnitCastingDuration`, `C_UnitAuras.GetAuraDuration`) | Exact **remaining cooldown %, cast progress %, or buff duration %** even when `duration` / `startTime` numbers are secret in combat! | `❓ CHECK IN-GAME` |
| **3. Boolean Pixel Switch** | `tex:SetAlphaFromBoolean(secretBool, 1, 0)` or `SetVertexColorFromBoolean(secretBool, white, black)` | Converts **any secret boolean** (`notInterruptible`, `UnitIsSpellTarget(unit, "player")`, secret threat/aura flags) into a white vs. black 8×8 pixel cell! | `❓ CHECK IN-GAME` |
| **4. `ColorCurve` Quantizer** | `C_CurveUtil.CreateColorCurve()` (`curve:Evaluate(secretPct)`) | Maps a secret `0..1` percentage into an RGB color gradient, shrinking a 500 px `StatusBar` down to a single 8×8 cell if ~0.5%–1% quantization suffices. | `❓ CHECK IN-GAME` |

### True Hard Boundaries (What Even Widget-Bypasses Cannot Give You — Pure `cv2` Territory for v0.2+)
1. **Hostile Mobs Behind Camera or > 41 yd:** No nameplate exists in Lua at all (`0` plates listed). Requires turning the camera or running `cv2` red-name / silhouette detection on `bot.latest_frame()`.
2. **Exact World `(x, y)` of Enemies or Nodes:** `UnitPosition` only works on `"player"` and `"partyN"` outdoors.
3. **Terrain Height `Z`:** `UnitPosition` returns `z = 0` everywhere on Forever; multi-story interiors/caves require heuristics or visual cues.
4. **World Objects (Herbs, Ore Veins, Fishing Bobbers, Chests):** No Lua unit token exists (except possibly `"softinteract"` right in front of you — `❓ CHECK IN-GAME`). Fishing bobbers and gatherables remain classic `cv2` tasks on `bot.latest_frame()`.
5. **Hostile Cast Spell ID / Spell School & Enemy Debuffs in Combat:** Completely sealed from addons.

---

## 14. Verification Backlog: 15 `"?? Needs In-Game Check"` Items + Copy-Paste `/run` Snippets

Before extending v0.2 beyond v0.1 or writing your final PDF API Manual, run these quick checks in-game on WoW: Forever (out of combat **and** mid-fight against a mob):

| # | Unknown to Verify (`??`) | Why It Matters for Your SDK | Quick In-Game Test (`?` = check chat output) |
|---|---|---|---|
| **1** | `C_ActionBar.GetActionCooldown(1)` in combat | Confirms `.isActive` and `.isOnGCD` are plain booleans (like `C_Spell.GetSpellCooldown`). | `/run local c=C_ActionBar.GetActionCooldown(1); print("sec:", issecretvalue(c.duration), "act:", c.isActive, "gcd:", c.isOnGCD)` |
| **2** | `C_ActionBar.IsActionInRange(1, "target")` in combat | Confirms class-agnostic range works for melee, ranged, and `#showtooltip` macros. | `/run print("req:", C_ActionBar.HasRangeRequirements(1), "inRng:", C_ActionBar.IsActionInRange(1, "target"))` |
| **3** | `C_ActionBar.IsUsableAction(1)` & `GetActionCharges(1)` in combat | Confirms usability, low-resource flag, and charges aren't secret. | `/run local u,m=C_ActionBar.IsUsableAction(1); local ch=C_ActionBar.GetActionCharges(1); print("use:",u,"low:",m,"ch:",ch and not issecretvalue(ch.currentCharges) and ch.currentCharges)` |
| **4** | `C_SpellActivationOverlay.IsSpellOverlayed(spellID)` | Unlocks proc-glow detection (Overpower, Clearcasting, Nightfall, etc.). | `/run print("overlay:", C_SpellActivationOverlay and C_SpellActivationOverlay.IsSpellOverlayed(7384))` *(swap spellID)* |
| **5** | `C_LossOfControl.GetActiveLossOfControlData(1)` while CC'd | Tells your bot immediately if it's Stunned, Feared, Rooted, or Silenced. | `/run local d=C_LossOfControl.GetActiveLossOfControlData(1); print(d and d.locType, d and issecretvalue(d.duration))` |
| **6** | `UnitCastingInfo("player")` start/end times in combat | Tells if caster bots can read exact remaining cast ms directly or via `StatusBar`. | `/run local n,_,_,s,e=UnitCastingInfo("player"); print("cast:", n, "sec:", s and issecretvalue(s))` |
| **7** | `SetAlphaFromBoolean(notInterruptible, 1, 0)` on a casting mob | Could unlock **hostile interruptibility** (`kickable` bool) through a 1-cell widget bypass! | `/run local _,_,_,_,_,_,_,ni=UnitCastingInfo("target"); local t=UIParent:CreateTexture(); t:SetAlphaFromBoolean(ni,1,0); print("ni:", issecretvalue(ni), "alpha:", t:GetAlpha())` |
| **8** | `StatusBar:SetTimerDuration` with `GetActionCooldownDuration` | Could give exact cooldown % remaining in combat for long CDs. | `/run local d=C_ActionBar.GetActionCooldownDuration(1,true); print("durObj:", d, type(d))` |
| **9** | `C_CurveUtil.CreateColorCurve()` availability | Lets a single 8×8 RGB cell encode a quantized secret percentage! | `/run print("ColorCurve:", C_CurveUtil and type(C_CurveUtil.CreateColorCurve))` |
| **10** | Soft-Targeting tokens (`"softenemy"`, `"softinteract"`) | Lets your bot see corpses, herbs/nodes, or mobs directly ahead without Tab! | `/run print("softI:", UnitExists("softinteract"), UnitName("softinteract"), "softE:", UnitExists("softenemy"), UnitName("softenemy"))` |
| **11** | `C_Secrets.GetSpellAuraSecrecy(id)` & `GetPlayerAuraBySpellID(id)` | Shows which class self-buffs remain readable in combat without a timer heuristic. | `/run local id=6673; print("secLvl:", C_Secrets.GetSpellAuraSecrecy(id), "aura:", C_UnitAuras.GetPlayerAuraBySpellID(id))` *(swap your buff ID)* |
| **12** | `GetShapeshiftFormID()` & `GetTotemInfo(1)` in combat | Essential for Warrior stances, Druid forms, Rogue stealth, Shaman totems. | `/run print("form:", GetShapeshiftForm(), GetShapeshiftFormID(), "totem:", GetTotemInfo(1))` |
| **13** | `PLAYER_SWING` event & `UnitHealth("pet")` secrecy | Confirms melee/Auto-Shot swing timing & whether Pet HP needs a mini `StatusBar`. | `/run local h=UnitHealth("pet"); print("petSec:", issecretvalue(h), "happy:", C_PetInfo and C_PetInfo.GetPetHappiness and C_PetInfo.GetPetHappiness())` |
| **14** | `StaticPopup1:IsShown()` & `StaticPopup1.which` | Lets your bot distinguish Death vs. Rez vs. Party Invite before clicking popup button 1. | `/run print("pop:", StaticPopup1 and StaticPopup1:IsShown(), StaticPopup1 and StaticPopup1.which)` |
| **15** | `UnitGUID("target")` format & `C_DeathInfo.GetCorpseMapPosition` | Verifies NPC ID (field 6) & spawn UID survived Nov 2026 LayerSwap hotfixes + corpse coords accuracy. | `/run local m=C_Map.GetBestMapForUnit("player"); print("guid:", UnitGUID("target"), "corpse:", C_DeathInfo.GetCorpseMapPosition(m))` |
