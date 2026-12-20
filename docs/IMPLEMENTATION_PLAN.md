# `wow-sdk` v0.1 — Barebones SDK Implementation Plan

> **Target audience:** Implementing AI agent (follow sequentially from M0 to M7 without deviating from contracts).
> **Companion reference:** [GAMEDATA_FINDINGS.md](GAMEDATA_FINDINGS.md) (WoW: Forever Interface `16001` API capabilities, Secret Values behavior, and in-game verification checklist).
> **Source repository:** `revoo/wow-bot` (`..` relative to this `SDK/` directory).

---

## 1. Mission, Scope & Hard Non-Negotiable Guardrails

**Goal:** Build `wow-sdk` v0.1 — a clean, readable, class-agnostic **~3,000-LOC hardware abstraction layer (HAL)** over WoW: Forever (`1.60.1`, Interface `16001`) by porting only the core plumbing primitives from `revoo/wow-bot` (`50,359` LOC → ~`3,000` LOC, a ~94% cut).

### Runtime & Dev Dependencies (`pyproject.toml`)
- **Python:** `>=3.13` (matches `revoo/wow-bot`)
- **Runtime dependencies (ONLY 2):**
  - `numpy>=2.0`
  - `windows-capture>=2.0.1; sys_platform == "win32"` *(platform marker ensures `pytest`, `ruff`, and `mypy` work cleanly on Linux/macOS CI too)*
- **Dev dependencies:**
  - `pytest>=8.0`
  - `ruff>=0.8`
  - `mypy>=1.14`
  - `lupa>=2.4` *(runs `StateBridgeSDK.lua` in a real Lua VM inside unit tests)*

### Hard Guardrails ("DO NOT" Rules)
1. **ZERO mixins and ZERO multiple inheritance.** Every class uses plain `HAS-A` composition and explicit constructor arguments.
2. **ZERO internal EventBus, Pydantic envelopes, FastAPI gateway, React UI, SQLite recorder, simulator suite, or LLM commander.**
3. **ZERO `asyncio` / `async def`.** Plain synchronous Python: a **tick-first Layer 1 core** plus **~15-line Layer 2 blocking wrappers** (`walk_to`, `wait_until`).
4. **ZERO `cv2` (`opencv-python`) at runtime.** `import cv2` is allowed **ONLY lazily inside offline build methods** in `clearance.py`. Expose `bot.latest_frame() -> np.ndarray | None` so the user can plug in `cv2` themselves in v0.2+.
5. **ZERO hardcoded class mechanics or targeting/facing policy.** No Rogue spells (`Sinister Strike`, `Eviscerate`, `Throw`, `Vanish`, `Poisons`), no `Flash Powder`, no hardcoded Rogue `GAME_KEYS` in `keys.py`, and no `Aim` / `plate_way` policy in the SDK (expose raw `plates`, `target.screen_x`, `action_slots`, and `plate_bearing` primitives so the user writes their own targeting logic).
6. **ZERO offline navmesh builder (`tools/navmesh/`).** v0.1 loads prebuilt `runs/navmesh/<map_id>/` folders via a configurable `navmesh_dir: Path`.
7. **Do NOT mute `UIErrorsFrame` in Lua.** Unlike `wow-bot`'s `StateBridge.lua` line `1311`, keep Blizzard's normal red error text visible on screen.
8. **Small, strict files:** Every module stays concise, passes `ruff check .`, passes `mypy` with zero errors, and uses Python `logging` instead of custom bus events.

---

## 2. Target Repository Structure

When scaffolding the new `wow-sdk` repository (or staging inside `SDK/`), create this exact layout:

```text
wow-sdk/
├── pyproject.toml                 # numpy + windows-capture (win32); dev: pytest, ruff, mypy, lupa
├── README.md                      # Quickstart, addon install, 20-line example bot
├── addon/
│   └── StateBridgeSDK/
│       ├── StateBridgeSDK.toc     # ## Interface: 16001, Version: 0.1.0
│       └── StateBridgeSDK.lua     # ~550 LOC: 83 cells + 3 flat bars + 10 plate markers
├── wow_sdk/
│   ├── __init__.py                # Public exports
│   ├── clock.py                   # SystemClock, ManualClock, Clock protocol
│   ├── slot.py                    # Latest[T] lock-safe single-slot mailbox
│   ├── types.py                   # Frozen dataclasses: GameState, PlayerState, TargetState, ActionSlot, Plate, MotionState, CombatEvents
│   ├── capture.py                 # Win32 HWND finder + WGC 30 Hz capture + stall recovery + latest_frame()
│   ├── statebridge.py             # Pure-numpy 83-cell + 3-bar + nameplate marker decoder + GUID->name cache + synthetic render()
│   ├── clearance.py               # Cliff/wall clearance rasters (lazy `import cv2` on build only)
│   ├── navmesh.py                 # Runtime A* + funnel + roads + clear_line/back_on/room/snap
│   ├── keys.py                    # Win32 VK map + parse_hotkey() (no Rogue GAME_KEYS)
│   ├── actuator.py                # KeyActuator, LiveActuator (Win32 SendInput + focus/mod guards), FakeActuator, Hotkeys (Ctrl+0 kill)
│   ├── interlocks.py              # Hard/soft safety interlocks directly over GameState
│   ├── walker.py                  # Steering + Release delay learning + MeshSteering + Rounder + plate_bearing
│   ├── bot.py                     # Thin composition facade `WowSDK` (Layer 1 tick API + Layer 2 sync wrappers)
│   └── cli.py                     # `python -m wow_sdk inspect`, `test-walk <x> <y>`, `install-addon`
└── tests/
    ├── test_statebridge.py        # Synthetic round-trip + Lupa Lua VM round-trip against StateBridgeSDK.lua
    ├── test_navmesh.py            # Synthetic triangle-mesh A*, funnel, clearance.load() asserting "cv2" not in sys.modules
    ├── test_walker.py             # Steering, Release coast learning, MeshSteering, Rounder, plate_bearing
    ├── test_interlocks.py         # Arm/disarm, stale-frame grace, focus pause, modifier pause, rate limit, kill key
    └── test_bot.py                # End-to-end FakeActuator + ManualClock tick loop & walk_to interrupt tests
```

---

## 3. Exact Source-to-Target Porting Map & The 5 Critical Snip Points

### Source Mapping (`revoo/wow-bot` → `wow-sdk`)

| Target File | Ported From (`revoo/wow-bot`) | What to Keep | What to Strip / Change |
|---|---|---|---|
| `addon/StateBridgeSDK/StateBridgeSDK.lua` | `addon/StateBridge/StateBridge.lua` | `noSnap`, `rgb`, `word`, `build()`, `feed()`, `corpseFacts()`, `lowestDurability()`, `paintPlates()`, `writeName()`, `onUiError()`, `onUnitCombat()`, `targetCasting()`, `paintMotion()` | Strip Rogue cells (`THROWN`, `COOLDOWNS*`, `SPELLS`, `STRIKES` spell codes, `USABLE`, `RECAP*`, `LOOT`, `MOVES`, `QUESTS`, `BUFFS`, `HEARTH`, `/sb map`), add generic `ACTION_BAR_0..3`, remove `UIErrorsFrame:UnregisterEvent` |
| `wow_sdk/clock.py` | `agent/core/clock.py` | Entire file (`Clock`, `SystemClock`, `ManualClock`) | Drop `iso_utc` / `session_id` if unused |
| `wow_sdk/slot.py` | `agent/core/slot.py` | Entire `Latest[T]` class | None — verbatim |
| `wow_sdk/capture.py` | `agent/capture/gamewin.py`, `agent/capture/window.py`, `agent/capture/frames.py` | `GameWindow`, `find_forever_window()`, `find_window_by_title()`, `Frame`, `WindowCaptureSource` + WGC stall watchdog | **Snip 3:** remove `Bus`, `FrameCaptured`, `SensorStatus`, `CpuMeter`/`Samples`; guard `windows_capture` / `ctypes.windll` import for non-Windows test runs |
| `wow_sdk/statebridge.py` | `agent/perception/statebridge.py` | `_rgb`, `_near`, `guid_hash`, `locate()`, bar reading, `place()` marker finder, `render()` test painter, UTF-8 name decode | Rewrite cell offsets to exact 83-cell SDK v1 layout; return `GameState`; add small ~60-line `StateBridgeDecoder` thread with GUID→name cache (replace `statebridge_source.py`) |
| `wow_sdk/clearance.py` | `agent/geo/clearance.py` | Entire file | **Snip 5:** move `import cv2` inside `_distance()` and `terrain_low()` only |
| `wow_sdk/navmesh.py` | `agent/geo/navmesh.py` | Entire `NavMesh`, `Roads`, `Route`, `funnel`, `merge`, `densify`, `shared()`, `walking()`, `loading()` | Make `ROOT` configurable via `NavMeshManager(root: Path)` (default `Path("runs/navmesh")`) instead of module-global only |
| `wow_sdk/keys.py` | `agent/act/keys.py` | `VK`, `MODS`, `Hotkey`, `parse_hotkey()` | **Snip 4:** remove hardcoded Rogue `GAME_KEYS` & `Keymap.load()` |
| `wow_sdk/actuator.py` | `agent/act/actuator.py`, `agent/act/hotkeys.py` | `KeyActuator`, `LiveActuator` (`SendInput`), `Hotkeys` (`RegisterHotKey` kill thread) | Replace `SimActuator` with clean `FakeActuator` (records `pressed`/`tapped`/`held` for tests); guard `ctypes.WinDLL` on non-Windows |
| `wow_sdk/interlocks.py` | `agent/act/interlocks.py` | `Interlocks` (`arm`, `disarm`, `note_key`, `evaluate`, `all_hold`, 30s perception grace, rate limit, focus/mod check) | **Snip 1:** replace `r: Reader` with `state: GameState | None` checking `state is not None and state.is_fresh(now_ns)` |
| `wow_sdk/walker.py` | `agent/act/walker.py`, `agent/act/lookround.py` | `off_course`, `plate_bearing`, `Progress`, `Release`, `Steering`, `MeshSteering`, `steer_to`, `Rounder` | **Snip 1:** replace `Reader` with `GameState` (`s.player.pos`, `s.player.facing`); strip `plate_way` and `Aim` (targeting/facing policy stays in user bot scripts; keep 1-line pure math `plate_bearing(facing, screen_x)`) |
| `wow_sdk/bot.py` & `cli.py` | New (~200 LOC total) + `tools/statebridge.py` (`install()`) | Clean composition facade + CLI | Brand new |

### The 5 Critical Snip Points (Do These Exactly)

1. **Snip 1 — Sever `decide/engine.py` (`Reader`) from `walker.py` & `interlocks.py`:**
   - *In `wow-bot`:* `walker.py` and `interlocks.py` import `Reader` from `agent/decide/engine.py` only to call `r.get("player.world_x")` and `r.status("player.health_pct")`.
   - *In `wow-sdk`:* Every function takes `s: GameState` (or `GameState | None`). Read `s.player.world_x`, `s.player.facing`, `s.is_fresh(now_ns)` directly. Delete all `r.reads.append(...)` instrumentation lines.
2. **Snip 2 — Sever `core/bus.py` & `agent/maps.py` from `statebridge`:**
   - *In `wow-bot`:* `statebridge_source.py` is 690 LOC publishing 100+ JSON `Observation` strings onto `Bus` and hooking `/sb map`.
   - *In `wow-sdk`:* Do NOT port `statebridge_source.py` or `agent/maps.py`. Decode frames directly into `GameState` inside a tiny background worker (`StateBridgeWorker`) that keeps a `dict[str, str]` GUID→name cache (`max 512 entries`) and writes to `Latest[GameState]`.
3. **Snip 3 — Sever `core/bus.py` & `core/envelope.py` from `capture.py`:**
   - *In `wow-bot`:* `window.py` and `frames.py` publish `Log`, `FrameCaptured`, and `SensorStatus` onto `Bus`.
   - *In `wow-sdk`:* Replace every `self.bus.publish(...)` call with `logger = logging.getLogger(__name__)`.
4. **Snip 4 — Sever hardcoded Rogue `GAME_KEYS` from `keys.py`:**
   - *In `wow-bot`:* `Keymap.load()` enforces Rogue bindings (`throw`, `sinister_strike`, `eviscerate`).
   - *In `wow-sdk`:* `keys.py` provides `VK` lookup, `parse_hotkey()`, and a simple `MoveKeys(forward="w", turn_left="a", turn_right="d")` config. `bot.tap("1")` / `bot.hold("space")` accept any key name in `VK` directly.
5. **Snip 5 — Lazy-import `cv2` in `clearance.py`:**
   - *In `wow-bot`:* Line `28` of `agent/geo/clearance.py` has top-level `import cv2`, forcing `opencv-python` on runtime even when loading prebuilt `clearance.npz`.
   - *In `wow-sdk`:* Remove top-level `import cv2` and import it locally inside `_distance()` and `terrain_low()` only. Loading cached `clearance.npz` requires **only `numpy`**.

---

## 4. StateBridge SDK v1.0 Pixel-Strip Protocol (`83` Cells · `664 px` + `3 × 500 px` Bars)

> [!IMPORTANT]
> Both `addon/StateBridgeSDK/StateBridgeSDK.lua` and `wow_sdk/statebridge.py` **MUST** share these exact constants, offsets, bit masks, and bar specs. Verify every single cell in `tests/test_statebridge.py` via both Python synthetic rendering and a `lupa` Lua VM run of `StateBridgeSDK.lua`.

### A. Physical Pixel Geometry & Rendering Rules
- `CELL = 8`, `MARGIN = 4`, `BAR_W = 500`, `BAR_H = 10`, `BAR_GAP = 4`, `BAR_PITCH = 14`
- `MARK = 8`, `MAX_PLATES = 10`, `NAME_CELLS = 11` (33 bytes UTF-8, 0-padded, 3 bytes per 24-bit cell)
- `N_CELLS = 83`, `STRIP_W = 83 * 8 = 664 px`, `STRIP_H = 8 + 3 * 14 = 50 px`
- `ANCHORS = [(255, 0, 255), (255, 255, 0), (0, 128, 255)]` (Cells `0, 1, 2`)
- `PROTOCOL_MAGIC = 0x534401` (Cell `3` — `"SD\x01"`, rejects incompatible/old addon strips immediately)
- `BAR_BG = (48, 0, 96)`, `BARS`:
  - Bar `0` (`k=0`, bottom-most bar above strip): `player.health_pct`, fill `(0, 255, 0)` — `UnitHealth("player")` / `UnitHealthMax("player")`
  - Bar `1` (`k=1`): `player.power_pct`, fill `(255, 255, 0)` — `UnitPower("player")` / `UnitPowerMax("player")` (**generic primary power — do NOT hardcode Energy!**)
  - Bar `2` (`k=2`, top bar): `target.health_pct`, fill `(255, 0, 0)` — `UnitHealth("target")` / `UnitHealthMax("target")` (hidden via `bar:Hide()` when `not UnitExists("target")`)
- **Required Lua Frame Attributes:**
  - `strip:SetIgnoreParentScale(true)` and `strip:SetScale(768 / physH)` where `physH = select(2, GetPhysicalScreenSize())`
  - `strip:SetFrameStrata("TOOLTIP")`, `strip:SetFrameLevel(9000)`
  - `SetSnapToPixelGrid(false)` and `SetTexelSnappingBias(0)` on every texture and `bar:GetStatusBarTexture()`
  - `word(i, v)`: `R = v % 256`, `G = floor(v / 256) % 256`, `B = floor(v / 65536) % 256` (clamped `0..16777215`)
  - **Secret Guard (`get(fn, ...)`):** `pcall(fn, ...)`; return `nil` if call fails, returns `nil`, or `issecretvalue(v) == true`. **NEVER** do math, comparisons, or `if secretVal` branching on potentially secret returns.
  - **200-local Lua limit:** WoW Lua 5.1 limits a chunk/block to 200 locals — group helper tables/locals in `do ... end` blocks if approaching ~150 locals.

### B. Exact Cell Map (`0..82`)

| Index | Name | Bit / Byte Layout (24 bits per cell) | Decoded `GameState` Field(s) |
|---|---|---|---|
| `0..2` | `ANCHORS` | `(255,0,255)`, `(255,255,0)`, `(0,128,255)` | Used by `locate()` |
| `3` | `PROTOCOL` | Constant `0x534401` | Must match `PROTOCOL_MAGIC`, else `read()` returns `None` |
| `4` | `COUNTER` | `(counter + 1) % 2^24` in `OnUpdate` | `state.counter` |
| `5` | `FLAGS` | `0`: `in_combat`, `1`: `target_exists`, `2`: `dead`, `3`: `ghost`, `4`: `target_dead`, `5`: `target_attackable`, `6`: `has_map`, `7`: `has_world`, `8`: `has_facing`, `9`: `has_target_guid`, `10`: `loot_known`, `11`: `target_lootable`, `12`: `loot_near_known`, `13`: `target_in_loot_range`, `14`: `skin_known`, `15`: `target_skinnable`, `16`: `tapped_known`, `17`: `target_tapped`, `18`: `player_casting`, `19`: `merchant_open`, `20`: `gossip_open`, `21`: `loot_open`, `22`: `resting`, `23`: `mounted` | `PlayerState` / `TargetState` booleans (`None` when `*_known` or `target_exists` is false!) |
| `6` | `SMALL` | `bits 0..3`: `combo_points` (`UnitPower("player", 4)`), `4..7`: `power_type` (`UnitPowerType("player")`), `8..15`: `level`, `16..23`: `bag_free` (`bags 0..4`) | `player.combo_points`, `player.power_type`, `player.level`, `player.bag_free` |
| `7` | `HEALTH_MAX` | `UnitHealthMax("player")` (24-bit int) | `player.health_max` (`None` if secret/0) |
| `8` | `POWER_MAX` | `bits 0..15`: `UnitPowerMax("player")` (0..65535), `bits 16..23`: `target_level` (`0` = `"??"` / no target) | `player.power_max`, `target.level` |
| `9` | `MAP_ID` | `C_Map.GetBestMapForUnit("player")` (when `has_map`) | `player.map_id` |
| `10..11` | `MAP_X`, `MAP_Y` | `map_x * 16777215`, `map_y * 16777215` (when `has_map`) | `player.map_x`, `player.map_y` (`0.0..1.0`) |
| `12..13` | `WORLD_X`, `WORLD_Y` | `int(wx * 16) % 2^24`, `int(wy * 16) % 2^24` (two's complement signed `1/16 yd`) | `player.world_x` (north), `player.world_y` (west) |
| `14` | `FACING` | `int(facing / 2pi * 2^24) % 2^24` (`GetPlayerFacing()`) | `player.facing` (`0..2pi` radians) |
| `15..16` | `XP`, `XP_MAX` | `UnitXP("player")`, `UnitXPMax("player")` | `player.xp`, `player.xp_max` |
| `17..18` | `MONEY_LO`, `MONEY_HI` | `money % 2^24`, `floor(money / 2^24)` (`GetMoney()` copper) | `player.money` |
| `19..29` | `TARGET_NAME` | 11 cells × 3 UTF-8 bytes = 33 bytes, 0-padded | `target.name` |
| `30` | `TARGET_GUID` | `hash24(UnitGUID("target"))` (`h = (h * 31 + byte) % 2^24`) | `target.guid` (`6-char hex` or `None`) |
| `31` | `TARGET_NPC_ID` | Field 6 of `UnitGUID("target")` (`tonumber(select(6, strsplit("-", guid)))` for Creature/Vehicle, else `0`) | `target.npc_id` (`int | None`) |
| `32` | `TARGET_META` | `0..6`: `durability_pct` (0..100), `7`: `durability_known`, `8..10`: `error_code` (`0=None, 1=facing, 2=range, 3=sight, 4=other, 5=too_close`), `11..14`: `error_seq` (mod 16), `15`: `target_mana_known`, `16`: `target_has_mana`, `17`: `target_cast_known`, `18`: `target_casting`, `19`: `target_att_known`, `20`: `target_attacking_me`, `21..23`: `target_classification` (`0=unknown, 1=normal, 2=elite, 3=rare, 4=rareelite, 5=worldboss, 6=trivial, 7=minus`) | `player.durability_pct`, `player.error`, `player.error_seq`, `target.has_mana`, `target.casting`, `target.attacking_me`, `target.classification` |
| `33` | `MOTION` | `0/1`: `swim_known/swimming`, `2/3`: `fall_known/falling`, `4/5`: `sub_known/submerged`, `6/7`: `stealth_known/stealthed`, `8..11`: `falls_seq` (falls >= 0.3s, mod 16), `12..15`: `last_fall_steps` (0.25s steps, max 15), `16..19`: `shapeshift_form` (`GetShapeshiftForm()`, 0..15), `20..23`: `bonus_bar_offset` (`GetBonusBarOffset()`, 0..15) | `motion.*`, `player.shapeshift_form`, `player.bonus_bar_offset` |
| `34` | `EVENTS` | `0..3`: `kills_seq` (`PARTY_KILL` where killer == playerGUID, mod 16), `4..7`: `target_deaths_seq` (`UNIT_DIED` where dest == targetGUID, mod 16), `8/9`: `swing_known/swinging`, `10`: `breath_active`, `11..15`: `breath_2s` (`ceil(left / 2)`, 0..31), `16..19`: `casts_ok_seq` (player `UNIT_SPELLCAST_SUCCEEDED`, mod 16), `20..23`: `casts_failed_seq` (player `UNIT_SPELLCAST_FAILED`, mod 16) | `events.*` |
| `35` | `COMBAT_IO` | `0..5`: `strikes_seq` (`UNIT_COMBAT "target"` paired in same `GetTime()` frame as player `SUCCEEDED`, mod 64), `6..8`: `strike_outcome` (`0=None, 1=landed(WOUND), 2=missed, 3=dodged, 4=parried, 5=blocked, 6=resisted, 7=immune/evade`), `9`: `strike_crit`, `10..15`: `incoming_hits_seq` (non-Nature `UNIT_COMBAT "player"`, mod 64), `16..21`: `incoming_nature_seq` (Nature `school==8` `UNIT_COMBAT "player"`, mod 64), `22/23`: `popup_known/popup_shown` (`StaticPopup1:IsShown()`) | `events.strikes`, `events.strike_outcome`, `events.strike_crit`, `events.incoming_hits`, `events.incoming_nature`, `player.popup_shown` |
| `36..39` | `ACTION_BAR_0..3` | **8 watched action slots (`1..8` on active bar page / bonus bar), 2 slots per cell (12 bits each):** see Section 4.C below | `state.action_slots` (`tuple[ActionSlot, ...]` len 8) |
| `40` | `PLATE_COUNT` | Total visible nameplates on screen | `state.plates_total` |
| `41..70` | `PLATES` | `10` slots × `3` cells (`size = w \| h<<12`, `info`, `guid_hash`) + `8×8` screen markers `RGB(40, 200, 24 + 20*i)` | `state.plates` (`tuple[Plate, ...]`) |
| `71` | `PLATE_NAME_GUID` | `guid_hash` of the plate whose name is currently in cells `72..82` | `state.plate_name` (`(guid, name)`) |
| `72..82` | `PLATE_NAME` | 11 cells × 3 UTF-8 bytes, rotating one plate every `0.1 s` | Combined with GUID→name cache into `Plate.name` |

### C. Detailed Spec for `ACTION_BAR_0..3` (Cells `36..39`, 8 Slots)

1. **Effective slot lookup (handles Stealth / Druid Forms / Warrior Stances automatically):**
   ```lua
   local page = get(C_ActionBar and C_ActionBar.GetActionBarPage) or get(GetActionBarPage) or 1
   local bonus = get(C_ActionBar and C_ActionBar.GetBonusBarOffset) or get(GetBonusBarOffset) or 0
   local base = (bonus > 0) and (72 + (bonus - 1) * 12) or ((page - 1) * 12)
   -- Watched index idx in 1..8 maps to: local slot = base + idx
   ```
2. **Per-slot 12-bit packing** (`cell_offset = floor((idx - 1) / 2)`, `shift = ((idx - 1) % 2 == 0) and 1 or 4096`):
   - `bit 0`: `has_action` (`C_ActionBar.HasAction(slot) == true`)
   - `bits 1..2`: `cd_state`:
     - Read `info = get(C_ActionBar.GetActionCooldown, slot)`.
     - If `type(info) ~= "table"`: `0` (`unknown`)
     - Check `active = info.isActive` and `onGcd = info.isOnGCD` (guard BOTH with `secret()`!).
     - Fallback when `isActive == nil`: inspect plain `info.duration` (`> 1.5` → cooling, `> 0` → gcd, `0` → ready).
     - Encode: `0=unknown, 1=ready, 2=gcd, 3=cooling`.
   - `bit 3`: `usable_known`, `bit 4`: `usable`, `bit 5`: `lacking_resource` (via `pcall(C_ActionBar.IsUsableAction, slot)`, guarding both booleans with `secret()`)
   - `bits 6..7`: `range_state`:
     - If no target or `HasRangeRequirements(slot) == false`: `0` (`none`)
     - Else call `inRng = get(C_ActionBar.IsActionInRange, slot, "target")`:
       - `inRng == true`: `1` (`in_range`)
       - `inRng == false`: `2` (`out_of_range`)
       - `inRng == nil`: `3` (`unknown`)
   - `bit 8`: `procced` — read `sid = get(C_ActionBar.GetSpell, slot)`; if `type(sid) == "number" and sid > 0 and C_SpellActivationOverlay`, check `get(C_SpellActivationOverlay.IsSpellOverlayed, sid) == true`
   - `bit 9`: `is_current` — `get(C_ActionBar.IsCurrentAction, slot) == true or get(C_ActionBar.IsAutoRepeatAction, slot) == true`
   - `bit 10`: `is_interrupt` — `get(C_ActionBar.IsInterruptAction, slot) == true`
   - `bit 11`: `0` (reserved)

---

## 5. Exact Python Public API Contract

### A. Strongly-Typed State Models (`wow_sdk/types.py`)

```python
from __future__ import annotations
from dataclasses import dataclass
from typing import Literal

Point = tuple[float, float]  # (world_x = yards north, world_y = yards west)
Reaction = Literal["hostile", "neutral", "friendly"]
CdState = Literal["ready", "gcd", "cooling"]
RangeState = Literal["none", "in_range", "out_of_range", "unknown"]

@dataclass(frozen=True, slots=True)
class ActionSlot:
    slot: int                          # 1..8
    has_action: bool
    cd_state: CdState | None           # None if unanswered/secret
    usable: bool | None
    lacking_resource: bool | None
    range_state: RangeState
    procced: bool
    is_current: bool
    is_interrupt: bool

    @property
    def ready(self) -> bool:
        return self.cd_state == "ready" and self.usable is True

@dataclass(frozen=True, slots=True)
class Plate:
    size: tuple[int, int] | None       # (w, h) px
    level: int | None                  # None for "??"
    reaction: Reaction | None
    attackable: bool
    dead: bool
    in_combat: bool
    player: bool
    guid: str | None                   # 6-char hex guid_hash
    box: tuple[int, int, int, int] | None = None  # (x, y, w, h) px on screen
    screen_x: float | None = None      # normalized -1 (left) .. 0 (center) .. +1 (right)
    screen_y: float | None = None      # normalized 0 (top) .. 1 (bottom)
    name: str | None = None            # hydrated from GUID->name cache
    tapped: bool = False
    classification: str | None = None
    targets_me: bool | None = None

@dataclass(frozen=True, slots=True)
class PlayerState:
    health_pct: float | None           # 0.0..1.0 from 500 px bar
    health_max: int | None
    power_pct: float | None            # 0.0..1.0 from 500 px bar
    power_max: int | None
    power_type: int                    # Enum.PowerType (0=Mana, 1=Rage, 2=Focus, 3=Energy)
    combo_points: int
    level: int
    xp: int
    xp_max: int
    money: int                         # copper
    bag_free: int
    in_combat: bool
    dead: bool
    ghost: bool
    casting: bool
    resting: bool
    mounted: bool
    merchant_open: bool
    gossip_open: bool
    loot_open: bool
    popup_shown: bool | None
    durability_pct: float | None       # 0.0..1.0
    shapeshift_form: int
    bonus_bar_offset: int
    map_id: int | None
    map_x: float | None
    map_y: float | None
    world_x: float | None              # yards north
    world_y: float | None              # yards west
    facing: float | None               # radians CCW from north (0..2pi)
    error: str | None                  # "facing" | "range" | "sight" | "too_close" | "other"
    error_seq: int

    @property
    def pos(self) -> Point | None:
        return None if (self.world_x is None or self.world_y is None) else (self.world_x, self.world_y)

@dataclass(frozen=True, slots=True)
class TargetState:
    exists: bool
    name: str | None
    guid: str | None                   # 6-char hex hash
    npc_id: int | None
    level: int | None
    health_pct: float | None           # 0.0..1.0 from 500 px bar
    dead: bool | None
    attackable: bool | None
    tapped: bool | None
    has_mana: bool | None
    casting: bool | None
    attacking_me: bool | None
    classification: str | None
    lootable: bool | None
    in_loot_range: bool | None
    skinnable: bool | None
    screen_x: float | None = None      # matched from plates by target.guid
    screen_y: float | None = None

@dataclass(frozen=True, slots=True)
class MotionState:
    swimming: bool | None
    falling: bool | None
    submerged: bool | None
    stealthed: bool | None
    falls_seq: int
    last_fall_s: float

@dataclass(frozen=True, slots=True)
class CombatEvents:
    kills_seq: int
    target_deaths_seq: int
    swinging: bool | None
    breath_s: float | None
    casts_ok_seq: int
    casts_failed_seq: int
    strikes_seq: int
    strike_outcome: str | None
    strike_crit: bool
    incoming_hits_seq: int
    incoming_nature_seq: int

@dataclass(frozen=True, slots=True)
class GameState:
    t_mono_ns: int                     # QPC capture/decode timestamp
    frame_id: int
    counter: int
    player: PlayerState
    target: TargetState
    motion: MotionState
    events: CombatEvents
    action_slots: tuple[ActionSlot, ...]  # length 8
    plates: tuple[Plate, ...]
    plates_total: int
    plate_name: tuple[str, str] | None

    def age_ms(self, now_ns: int) -> float:
        return (now_ns - self.t_mono_ns) / 1e6

    def is_fresh(self, now_ns: int, max_age_ms: float = 1500.0) -> bool:
        return self.age_ms(now_ns) <= max_age_ms

    def slot(self, index: int) -> ActionSlot:
        """1-indexed shortcut: state.slot(1) .. state.slot(8)."""
        return self.action_slots[index - 1]
```

### B. `WowSDK` Facade (`wow_sdk/bot.py`)

- **Constructor:**
  `WowSDK(navmesh_dir: Path | str | None = None, move_keys: MoveKeys | None = None, kill_hotkey: str = "ctrl+0", max_hz: float = 30.0, actuator: KeyActuator | None = None, clock: Clock | None = None, window_title: str | None = None)`
- **Lifecycle & Safety:**
  - `start()`, `stop()`, `__enter__` / `__exit__`
  - `arm()`, `disarm(reason: str = "manual")`, `@property armed -> bool`, `@property running -> bool`
- **Perception & Raw Frame Access:**
  - `state() -> GameState | None` (evaluates interlocks cleanly when acting; non-blocking read of `Latest[GameState]`)
  - `latest_frame() -> np.ndarray | None` (raw BGR frame for user `cv2` experiments in v0.2+)
- **NavMesh:**
  - `navmesh(map_id: int | None = None) -> NavMesh | None` (background-loads zone mesh if `map_id` known; never blocks `state()`)
  - `find_path(to: Point, *, extra_cost=None) -> Route | str`
- **Layer 1 Tick Primitives (For Your 20 Hz Bot Loop):**
  - `set_held_keys(keys: set[str]) -> bool` — evaluates `Interlocks`; if blocked/paused, releases held keys and returns `False`; otherwise diffs `actuator.held` vs `keys` and tracks key-rate limit.
  - `tap(key: str) -> bool` — sends a single key tap if interlocks hold.
  - `release_all() -> None`
  - `walker_to(to: Point, *, arrive_yd: float = 3.0, use_mesh: bool = True) -> MeshSteering | Steering`
  - `sleep_tick(hz: float = 20.0) -> float` — consistent 50 ms frame pacing returning monotonic seconds.
- **Layer 2 Blocking Wrappers (~15 lines each built directly on Layer 1):**
  - `walk_to(to: Point, *, arrive_yd: float = 3.0, use_mesh: bool = True, sidesteps: int = 3, stop_if: Callable[[GameState], bool] | None = None, timeout_s: float | None = None) -> Literal["arrived", "stuck", "interrupted", "timeout", "disarmed", "no_position"]`
  - `wait_until(predicate: Callable[[GameState], bool], *, timeout_s: float = 5.0, hz: float = 20.0) -> bool`

### C. Target Example Usage (How Clean User Bots Become)
```python
from wow_sdk import WowSDK

with WowSDK(navmesh_dir="runs/navmesh") as bot:
    bot.arm()
    patrol = [(-10500.0, 1020.0), (-10440.0, 1085.0)]
    wp = 0
    walker = bot.walker_to(patrol[wp])

    while bot.running:
        s = bot.state()
        if s is None or not s.is_fresh(bot.clock.mono_ns()):
            bot.release_all()
        elif s.player.in_combat:
            bot.set_held_keys(set())
            if s.slot(2).ready:
                bot.tap("2")
        else:
            if walker.arrived(s):
                wp = (wp + 1) % len(patrol)
                walker = bot.walker_to(patrol[wp])
            bot.set_held_keys(walker.keys(s, bot.now_s()))
        bot.sleep_tick(20.0)
```

---

## 6. Step-by-Step Build Order & Verification Gates (M0 → M7)

Execute strictly in order. Do **NOT** advance past a milestone until its verification command passes with zero errors.

### M0 — Project Skeleton & Core Types
- **Create:** `pyproject.toml`, `wow_sdk/__init__.py`, `wow_sdk/clock.py`, `wow_sdk/slot.py`, `wow_sdk/types.py`.
- **Check:**
  ```bash
  uv run ruff check wow_sdk tests
  uv run mypy wow_sdk
  ```

### M1 — StateBridge Addon (`StateBridgeSDK.lua`) & Decoder (`statebridge.py`)
- **Create:** `addon/StateBridgeSDK/StateBridgeSDK.toc`, `addon/StateBridgeSDK/StateBridgeSDK.lua`, `wow_sdk/statebridge.py`, `tests/test_statebridge.py`.
- **Requirements:**
  - Implement all `83` cells (`0..82`) + `3` bars + `10` plate markers from Section 4.
  - Include `render(img, state)` inside `wow_sdk/statebridge.py` (like `wow-bot`) so unit tests can paint synthetic frames and verify 100% round-trip fidelity.
  - Run `StateBridgeSDK.lua` inside `lupa.LuaRuntime` with a mock WoW API returning **secret objects** (`issecretvalue(secret) == true`) for `UnitHealth`, `UnitPower`, `UnitHealthMax("target")`, `C_ActionBar.GetActionCooldown().duration`, and `UnitCastingInfo("target")`, verifying zero Lua errors and exact decoded Python fields.
  - Test `PROTOCOL_MAGIC` mismatch (`read()` returns `None`), UTF-8 accented mob names, negative `world_x`/`world_y`, `bonus_bar_offset` slot resolution, and plate `screen_x`/`screen_y` matching `target.guid`.
- **Check:**
  ```bash
  uv run pytest tests/test_statebridge.py -v
  ```

### M2 — Capture (`capture.py`)
- **Create:** `wow_sdk/capture.py` (porting `gamewin.py`, `window.py`, `frames.py` with Snip 3 applied).
- **Requirements:**
  - Expose `Frame` (`frame_id`, `t_glass_ns`, `image`, `width`, `height`), `find_forever_window()`, `find_window_by_title()`, and `WindowCaptureSource(clock, slot, find, max_hz=30.0)`.
  - Ensure module imports cleanly on Linux (guard `ctypes.windll` / `windows_capture` calls behind `sys.platform == "win32"` or helper init).
  - Add unit test in `tests/test_bot.py` or `tests/test_capture.py` testing `FrameSourceBase.stalled()` watchdog logic with `ManualClock`.
- **Check:**
  ```bash
  uv run ruff check wow_sdk/capture.py
  uv run mypy wow_sdk/capture.py
  ```

### M3 — NavMesh & Clearance (`clearance.py`, `navmesh.py`)
- **Create:** `wow_sdk/clearance.py`, `wow_sdk/navmesh.py`, `tests/test_navmesh.py`.
- **Requirements:**
  - Apply **Snip 5** (lazy `import cv2` inside `_distance()` and `terrain_low()` only).
  - Parameterize `NavMeshStore(root: Path)` so users pass `navmesh_dir` cleanly without touching `sys.path` or env vars.
  - Test synthetic 2D walkable mesh routing (`route()`, `funnel()`, `clear_line()`, `back_on()`, `room()`), save/load `clearance.npz`, and **explicitly assert `"cv2" not in sys.modules`** during runtime load & route!
- **Check:**
  ```bash
  uv run pytest tests/test_navmesh.py -v
  ```

### M4 — Keys, Actuator, Hotkeys & Interlocks (`keys.py`, `actuator.py`, `interlocks.py`)
- **Create:** `wow_sdk/keys.py`, `wow_sdk/actuator.py`, `wow_sdk/interlocks.py`, `tests/test_interlocks.py`.
- **Requirements:**
  - Apply **Snip 4** (no Rogue `GAME_KEYS` in `keys.py`) and **Snip 1** (`Interlocks.evaluate(state: GameState | None, focused: bool, hands_off: bool)`).
  - Provide `FakeActuator` alongside `LiveActuator`.
  - Test arm/disarm, 30s perception grace, immediate soft pause when `focused=False` or `hands_off=False`, hard disarm on >20 keys/s rate limit, and `release_all()` callback on disarm.
- **Check:**
  ```bash
  uv run pytest tests/test_interlocks.py -v
  ```

### M5 — Walker & Rounder (`walker.py`)
- **Create:** `wow_sdk/walker.py`, `tests/test_walker.py`.
- **Requirements:**
  - Apply **Snip 1** (replace `Reader` with `GameState`).
  - Keep `Release` delay compensation, `Steering` hysteresis (`TURN_START = 0.35`, `TURN_STOP = 0.12`, `STUCK_S = 2.0`, `NO_GAIN_S = 4.0`), `MeshSteering` (`clear_line`, `Roads`, `back_on`), `Rounder` (`15 / -30 / 45 yd`), and `plate_bearing(facing, screen_x)`. Do **NOT** port `plate_way` or `Aim`.
  - Verify `Steering`, `Release.learn()`, `MeshSteering`, `Rounder`, and `plate_bearing` unit tests pass.
- **Check:**
  ```bash
  uv run pytest tests/test_walker.py -v
  ```

### M6 — Facade (`bot.py`), CLI (`cli.py`) & Full Quality Gate
- **Create:** `wow_sdk/bot.py`, `wow_sdk/cli.py`, `README.md`, `tests/test_bot.py`.
- **Requirements:**
  - `cli.py` subcommands:
    - `python -m wow_sdk install-addon [--wow-dir PATH]` (copies `addon/StateBridgeSDK` to `<wow_dir>/Interface/AddOns/StateBridgeSDK`)
    - `python -m wow_sdk inspect` (prints live `GameState` summary + 8 `action_slots` + FPS at 5 Hz in terminal)
    - `python -m wow_sdk test-walk <north> <west>` (arms on Enter, walks to target using `walk_to`, disarm via `Ctrl+0`)
  - Verify end-to-end headless bot loop (`FakeActuator` + `ManualClock` + `Latest[GameState]`), including `walk_to` preemption via `stop_if` and `latest_frame()` passthrough.
- **Final Automated Gate:**
  ```bash
  uv run pytest -v
  uv run ruff check wow_sdk tests
  uv run mypy wow_sdk tests
  ```
  *(Also verify total non-test LOC across `addon/` + `wow_sdk/` is cleanly around `2,500–3,500` LOC.)*

### M7 — Live Windows Smoke Test Checklist (Human-Run)
1. Run `python -m wow_sdk install-addon` and restart WoW: Forever (new `.toc` requires full restart; subsequent Lua edits only need `/reload`).
2. Enable `StateBridgeSDK` on the AddOns screen, log in, and confirm `/sbsdk` prints `frame > 0, 0 errors`.
3. Run `python -m wow_sdk inspect`: verify HP%, Power%, `world_x`/`world_y`, `facing`, nameplates, and slots `1..8` (`ready`, `usable`, `in_range`) update live in and out of combat.
4. Run `python -m wow_sdk test-walk <nearby_north> <nearby_west>`: verify smooth mesh walking and test **`Ctrl+0`** mid-walk to confirm instant key release.
5. Run any open `/run` checks from [GAMEDATA_FINDINGS.md](GAMEDATA_FINDINGS.md) Section 14 before drafting v0.2 extensions.

---

## 7. Critical Pitfalls & Escalation Rules (Read Before Coding!)

1. **Coordinate axes:** `UnitPosition("player")` returns **`north, west`** (`world_x = north`, `world_y = west`), **NOT** Cartesian `(east, north)`. Preserve `off_course = atan2(to[1] - here[1], to[0] - here[0]) - facing` from `walker.py` verbatim!
2. **`UnitPosition` Z height is always `0` on Forever:** Never read or rely on `z`.
3. **`GetUnitSpeed` turns secret in combat:** Never call it in `StateBridgeSDK.lua`.
4. **Melee `0–0 yd` spells lie on range checks:** Warn users in README that a `0–0 yd` ability always reports `in_range = true`; use a `5 yd` skill or ranged skill on slots `1..8`.
5. **SendInput uses scan codes (`KEYEVENTF_SCANCODE`), NOT `wVk`:** DirectX/WoW ignores virtual keys for movement; keep `MapVirtualKeyW(VK[key], MAPVK_VK_TO_VSC)` from `actuator.py` verbatim.
6. **Strip `UIErrorsFrame` check:** Do NOT copy line `1311` (`UIErrorsFrame:UnregisterEvent("UI_ERROR_MESSAGE")`) from `wow-bot` — only `onUiError` needs to listen.
7. **24-bit cell overflow:** Every cell stores `0..16,777,215`. Check max bit shifts carefully (all shifts in Section 4.B stay strictly inside bits `0..23`).
8. **Stop and report immediately if:** any Lua API in `StateBridgeSDK.lua` errors on Forever `16001` in live testing, or `lupa` tests fail because of a missing mock global.
