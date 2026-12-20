"""Win32 virtual-key codes, hotkey parsing, and movement key configuration (class-agnostic)."""

from __future__ import annotations

from dataclasses import dataclass

VK: dict[str, int] = {
    **{chr(c): c for c in range(ord("0"), ord("9") + 1)},
    **{chr(c).lower(): c for c in range(ord("A"), ord("Z") + 1)},
    **{f"f{i}": 0x6F + i for i in range(1, 13)},
    "backspace": 0x08,
    "tab": 0x09,
    "enter": 0x0D,
    "pause": 0x13,
    "escape": 0x1B,
    "space": 0x20,
    "left": 0x25,
    "up": 0x26,
    "right": 0x27,
    "down": 0x28,
    "-": 0xBD,
    "=": 0xBB,
    "[": 0xDB,
    "]": 0xDD,
    "\\": 0xDC,
    ";": 0xBA,
    "'": 0xDE,
    ",": 0xBC,
    ".": 0xBE,
    "/": 0xBF,
    "`": 0xC0,
}

MODS: dict[str, int] = {"alt": 0x1, "ctrl": 0x2, "shift": 0x4}


@dataclass(frozen=True, slots=True)
class Hotkey:
    text: str
    mods: int
    vk: int


def parse_hotkey(text: str) -> Hotkey:
    *mods, key = text.lower().split("+")
    if key not in VK or any(m not in MODS for m in mods):
        raise ValueError(f"unknown key or modifier in hotkey: {text!r}")
    return Hotkey(text, sum(MODS[m] for m in mods), VK[key])


@dataclass(frozen=True, slots=True)
class MoveKeys:
    """Keys used by the steering/walker module."""

    forward: str = "w"
    turn_left: str = "a"
    turn_right: str = "d"

    def __post_init__(self) -> None:
        for field_name in ("forward", "turn_left", "turn_right"):
            key = getattr(self, field_name).lower()
            if key not in VK:
                raise ValueError(f"MoveKeys.{field_name} key {key!r} is not in VK")
            object.__setattr__(self, field_name, key)
