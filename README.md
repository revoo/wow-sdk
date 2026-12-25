# wow-sdk 0.2 · StateBridgeSDK wire 2

A synchronous hardware abstraction layer for WoW: Forever (Interface 16001).
Windows capture and decoding work while disarmed. The matching StateBridgeSDK
addon paints 131 cells in a 664 × 86 px strip, five health and power bars, and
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
        if state is not None:  # state() already checks the 1,500 ms freshness limit.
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

Optional wire 2 cells 131-132 (zero based) report `state.follow_party1_key` from a companion
addon's `StateBridgeSDKFollowKey()` function. It returns a verified function key
number (1-12) only for a two-person party. Missing, stale or malformed reports
decode as `None`. The SDK alone never binds keys or initiates follow.

To opt in, copy `addon/BuddyFollow` beside StateBridgeSDK and enable both.
Outside combat in a duo, it binds the first free key from F12 down to F1
to the fixed macro `/follow party1`. No saved key or macro is changed.
Leaving the duo releases the override once out of combat. An override may
remain during lockdown, but the report stops immediately when the duo ends.
Disable BuddyFollow and reload to remove the override. Interrupt native
follow with normal movement. Disarming the SDK alone cannot cancel it.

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

## One party message

Start in a party with chat closed, Enter bound to open chat and Ctrl+V enabled.
Run this standalone, switch to WoW within five seconds and leave the keyboard alone.

```python
import time
from wow_sdk import WowSDK

with WowSDK(live=True) as bot:
    time.sleep(5)
    bot.arm()
    if bot.armed:
        print(bot.send_party("Hello from Buddy!"))
    print(bot.status())
```

`send_party(text)` makes one attempt. Use a single printable line of up to
180 UTF-8 bytes without a leading slash. The SDK opens chat, waits for the
edit box, pastes `/p ` plus your text, and submits once. It checks focus,
session, clipboard changes and advancing observations. The edit signal cannot
verify the actual text, recipient or party membership. True reports submit key
delivery only. Check WoW before retrying. If interrupted, inspect any open
draft and clear it manually. Ctrl+0 remains available.

Use an empty or plain-text Windows clipboard. Images, rich text and other
formats cause refusal. The SDK attempts to restore earlier text unless someone
copied something new. Avoid copying during the call. Clipboard history or sync
may retain the message. Diagnostics omit the text.

## Quest observations and QuestieDB

The optional Q1 extension uses cells 103–130 on the upper row. The 103 core cells, bars and dimensions stay unchanged. The matching addon reads the active log every half second. It samples completed IDs every 30 seconds outside combat, expiring after 60 seconds. A visible QuestFrame and its readable ID describe the current dialog. Offer, progress and reward stages are unavailable.

```python
from wow_sdk import QuestieDB, WowSDK

db = QuestieDB()  # Open once. An explicit QuestieDB_Forever.toc path also works.
print(db.quest(7))
print(db.npc(197))

with WowSDK() as bot:
    bot.wait_until(lambda s: s.quests is not None and s.quests.log is not None, timeout_s=8)
    state = bot.state()
    if state and state.quests and state.quests.log is not None:
        for progress in state.quests.log:
            quest = db.quest(progress.id)
            print(quest.title if quest else progress.id, progress.complete, progress.objectives)
```

Use the live SDK without constructing QuestieDB when no database is installed.
No Q1 sample means `state.quests is None`. Within it, log and completed are independent.
None means unreadable or still assembling, () means a confirmed empty list.
Pages rotate at 12 Hz, one active quest and eight completed IDs at a time.
Missing pages can take another pass. Log entries expose up to eight objectives.
More than eight returns None for the objective list. Counts above 4094 are unknown.
Use `bot.state()` for assembled streams. A single raw frame cannot recover multiple pages.

The local reader supports QuestieDB Forever baked contract 6, tested with 1.1.12.
It reads data only, without executing addon code or applying runtime corrections.
The description contains objective instructions. Use `db.item(id)` for source IDs
and `db.object(id)` for world objects. Spawn coordinates are percentages by AreaTable
ID. Objective relations group by kind and may differ from in-game order. Never zip
these links with progress or assume a database association proves eligibility.
Missing records return None. Raw masks and NPC faction IDs are hints only.
