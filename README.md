# wow-sdk 0.2 · StateBridgeSDK wire 2

A synchronous hardware abstraction layer for WoW: Forever (Interface 16001).
Windows capture and decoding work while disarmed. The matching StateBridgeSDK
addon paints 103 cells in a 664 × 86 px strip, five health and power bars, and
optional nameplate markers. The package keeps its NumPy navigation and steering
tools.

## Read observations

Use Python 3.13+ and a matched Python package and addon from the same revision.
Enable only that addon, restart the client for a new TOC, and check `/sbsdk`.
The nominal minimum capture size is 668 × 90 px with margins. Verify actual
scale and visibility in the game. The wire 1 SDK and legacy Spectre addon use
different formats.

```powershell
uv sync --locked
uv run python -m wow_sdk inspect
```

```python
from wow_sdk import WowSDK

with WowSDK() as bot:
    if bot.wait_until(lambda state: True):
        state = bot.state()
        if state is not None and state.is_fresh(bot.clock.mono_ns()):
            print(state.target.name, state.slot(1).ready, state.leader)
    print(bot.party_messages())
```

`party_messages()` drains immutable records once for one consumer.
`recent_party_messages()` provides bounded copies for observers. Party lead and
first-member fallback are observations. Full GUIDs are compared in Lua, with
nullable results for the paired member and own echo. A six-character hash is
only a display hint. Chat can drop messages, and truncated text carries a flag.
`status()` reports protocol progress, age, input refusals, and losses.

## Input and cleanup

A standalone consumer must opt into `WowSDK(live=True)`, focus a uniquely
verified WoW: Forever window, and explicitly call `arm()`. Check `armed` after it.
The first advancing observation pair, known-closed edit boxes, released
modifiers, and healthy Ctrl+0 registration are required. Compatibility change
from 0.1: focus loss, stale or missing state, and chat faults disarm. Recovery
requires a new arm. A title override is for capture only.

`tap("1")` returns true when down and up are delivered at the OS boundary.
A later cast counter is a separate observation. `set_held_keys()` replaces the
requested holds. The budget is 20 new downs per sliding second, including taps.
Release remains available across faults. Ctrl+0 disarms and attempts to release
every key, even during blocked application work. Cleanup cannot cancel native
follow or recover from forced termination.

Bindings and key-to-action mappings live with the caller. Wire 2 reports
`action_page`, `bonus_offset_known` and `action_bar_valid`. A slot's `ready`
covers cooldown and resource usability. Treat unavailable mapping separately
from an empty slot. Position is (north, west); facing is radians CCW from north.

## Examples and tests

`examples/bot_skeleton.py` and `examples/patrol_and_fight.py` retain the SDK's
study examples. Their normal entry point inspects state. The patrol example's
`--demo` records key transitions in memory. A separate public, offline read
example is available with `uv run python -m examples.read_observation`.

```powershell
uv run pytest
uv run ruff check wow_sdk examples tests
uv run mypy wow_sdk examples
```

See the [interactive manual](docs/WOW_SDK_MANUAL.html) and
[original implementation plan](docs/IMPLEMENTATION_PLAN.md). Wire 2 has been
checked with rendered Lua fixtures. Actual Windows capture, registration and
game visibility need commissioning. To roll back, stop capture and release
keys, restore both the previous Python package and its matching addon, then
verify version and counter progress with input disabled.
