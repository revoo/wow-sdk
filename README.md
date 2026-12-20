# wow-sdk (v0.1)

A class-agnostic, synchronous hardware abstraction layer (HAL) for **WoW: Forever** (`1.60.1`, Interface `16001`).

- **Perception:** `StateBridgeSDK` addon renders an 83-cell pixel strip (`664 × 50 px`), 3 `StatusBar` widgets (`player.health_pct`, `player.power_pct`, `target.health_pct`), an 8-slot `C_ActionBar` watcher (`slots 1..8` across stances/bonus bars), and up to 10 screen nameplate markers.
- **Actuation & Safety:** Win32 `SendInput` scan codes, focus/modifier guards, 30s perception grace, 20 keys/s rate limit, and a dedicated global **`Ctrl+0`** kill-key thread.
- **Navigation:** Pure-numpy `NavMesh` A* + funnel + cliff/wall clearance (zero `cv2` at runtime), `Steering`, `MeshSteering`, and `Rounder` sidesteps.

## Install & Addon Setup

```bash
git clone https://github.com/revoo/wow-sdk.git
cd wow-sdk
uv sync
uv run python -m wow_sdk install-addon --wow-dir "C:\Program Files (x86)\World of Warcraft\_forever_"
```

1. Fully restart WoW: Forever after first-time addon install (a new `.toc` requires a client restart; later Lua edits only need `/reload`).
2. Enable **StateBridgeSDK** on the AddOns screen, log in, and confirm `/sbsdk` prints `frame > 0, 0 errors`.
3. Inspect live state at 5 Hz:
   ```bash
   uv run python -m wow_sdk inspect
   ```
4. Test walking to a nearby point (focus WoW, press Enter, press **`Ctrl+0`** to abort anytime):
   ```bash
   uv run python -m wow_sdk test-walk <north> <west>
   ```

## Important In-Game Notes

- **World coordinates are `(north, west)`:** `player.world_x` is yards north, `player.world_y` is yards west, and `facing` is radians counter-clockwise from north (`0..2π`). `UnitPosition` Z is always `0` on Forever.
- **Melee `0–0 yd` spells lie on range checks:** WoW reports `in_range = True` at *any* distance for `0–0 yd` abilities. Place a true `5 yd` melee skill or ranged spell on slots `1..8` for accurate `ActionSlot.range_state`.

## Quickstart Example Bot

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

## Examples (`examples/`)

- **[`examples/bot_skeleton.py`](examples/bot_skeleton.py):** Verbose copy-and-build starter template with `# ADD ... HERE` placeholders and exhaustive per-section field/primitive cheat-sheets (combat, targeting mobs/NPCs, UI/vendors, looting/skinning, resting/buffs, death, patrol).
- **[`examples/patrol_and_fight.py`](examples/patrol_and_fight.py):** Complete, heavily commented Patrol → Pull/Fight → Loot → Rest FSM showing nameplate filtering, sequence counters, and navmesh recovery.

```bash
# Headless dry-run of the full study-aid example (no WoW needed):
uv run python examples/patrol_and_fight.py --demo

# Live on Windows:
uv run python examples/patrol_and_fight.py --navmesh-dir runs/navmesh
uv run python examples/bot_skeleton.py --navmesh-dir runs/navmesh
```

## Documentation

- **[`docs/WOW_SDK_MANUAL.html`](docs/WOW_SDK_MANUAL.html):** Interactive API manual and reference.
- **[`docs/IMPLEMENTATION_PLAN.md`](docs/IMPLEMENTATION_PLAN.md):** Architecture, StateBridge v1.0 wire protocol, and milestone specs.
- **[`docs/GAMEDATA_FINDINGS.md`](docs/GAMEDATA_FINDINGS.md):** WoW: Forever (`16001`) API and secret-value notes.

## Repository Layout

- `wow_sdk/` — Core Python HAL package (`WowSDK`, `StateBridgeWorker`, `WindowCaptureSource`, `NavMesh`, `Clearance`, `LiveActuator`/`FakeActuator`, `Interlocks`, `Steering`/`Rounder`, CLI).
- `addon/StateBridgeSDK/` — In-game Lua addon (`StateBridgeSDK.toc`, `StateBridgeSDK.lua`).
- `examples/` — Starter template (`bot_skeleton.py`) and study-aid FSM (`patrol_and_fight.py`).
- `tests/` — Automated unit, Lua VM (`lupa`), navmesh, interlock, walker, and example-bot tests.
- `docs/` — Manual, implementation plan, and WoW: Forever API notes.

## Development & Tests

```bash
uv run pytest -v
uv run ruff check wow_sdk examples tests
uv run mypy wow_sdk examples tests
```
