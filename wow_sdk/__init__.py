"""wow-sdk: Class-agnostic hardware abstraction layer for WoW: Forever.

Start with `with WowSDK() as bot:` to observe live game state and party chat
safely with keyboard input turned off. When you are ready for live input, pass
`WowSDK(live=True)` and call `bot.arm()` while WoW is focused.

Example:
    ```python
    from wow_sdk import WowSDK

    with WowSDK() as bot:
        if bot.wait_until(lambda s: True, timeout_s=5.0):
            state = bot.state()
            if state is not None:  # Python's None is like JavaScript's null.
                print("Target:", state.target.name, "HP:", state.player.health_pct)
    ```
"""

from __future__ import annotations

from .actuator import FakeActuator, Hotkeys, KeyActuator
from .bot import EMOTES, CastUnit, InputResult, SDKStatus, WalkResult, WowSDK
from .capture import Frame, FrameSourceBase, GameWindow, WindowCaptureSource, find_forever_window, find_window_by_title
from .chatlink import PartyMessage
from .clearance import Clearance
from .clock import Clock, ManualClock, SystemClock
from .companion import Auras, CastEvent, Companion, Dialog, Partner, QuestOffer, Reward, Spell
from .interlocks import Interlocks
from .keys import VK, Hotkey, MoveKeys, parse_hotkey
from .navmesh import NavMesh, NavMeshManager, NavMeshStore, Roads, Route
from .questie import QuestieDB
from .quests import Objective, QuestProgress, Quests
from .slot import Latest
from .statebridge import StateBridgeDecoder, StateBridgeWorker
from .types import (
    ActionSlot,
    CdState,
    CombatEvents,
    GameState,
    LeaderState,
    LeaderTarget,
    MotionState,
    Plate,
    PlayerState,
    Point,
    RangeState,
    Reaction,
    TargetState,
)
from .walker import MeshSteering, Progress, Release, Rounder, Steering, off_course, plate_bearing, steer_to

__all__ = [
    "EMOTES",
    "VK",
    "ActionSlot",
    "Auras",
    "CastEvent",
    "CastUnit",
    "CdState",
    "Clearance",
    "Clock",
    "CombatEvents",
    "Companion",
    "Dialog",
    "FakeActuator",
    "Frame",
    "FrameSourceBase",
    "GameState",
    "GameWindow",
    "Hotkey",
    "Hotkeys",
    "InputResult",
    "Interlocks",
    "KeyActuator",
    "Latest",
    "LeaderState",
    "LeaderTarget",
    "ManualClock",
    "MeshSteering",
    "MotionState",
    "MoveKeys",
    "NavMesh",
    "NavMeshManager",
    "NavMeshStore",
    "Objective",
    "Partner",
    "PartyMessage",
    "Plate",
    "PlayerState",
    "Point",
    "Progress",
    "QuestOffer",
    "QuestProgress",
    "QuestieDB",
    "Quests",
    "RangeState",
    "Reaction",
    "Release",
    "Reward",
    "Roads",
    "Rounder",
    "Route",
    "SDKStatus",
    "Spell",
    "StateBridgeDecoder",
    "StateBridgeWorker",
    "Steering",
    "SystemClock",
    "TargetState",
    "WalkResult",
    "WindowCaptureSource",
    "WowSDK",
    "find_forever_window",
    "find_window_by_title",
    "off_course",
    "parse_hotkey",
    "plate_bearing",
    "steer_to",
]
