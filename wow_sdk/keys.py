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
    """Parsed global hotkey combination returned by `parse_hotkey()`."""

    text: str
    """Original hotkey text (e.g. `"ctrl+0"`)."""
    mods: int
    """Bitmask of Win32 modifier flags (`alt=0x1`, `ctrl=0x2`, `shift=0x4`)."""
    vk: int
    """Win32 virtual-key code for the base key."""


def parse_hotkey(text: str) -> Hotkey:
    """Turn a readable hotkey string like `"ctrl+0"` or `"ctrl+shift+p"` into a `Hotkey`.

    Used by `WowSDK(kill_hotkey=...)` to register the global Windows kill switch.

    Args:
        text: Case-insensitive modifier names (`alt`, `ctrl`, `shift`) joined
            with `+`, ending in a key name from `VK`.

    Returns:
        A frozen `Hotkey` with the Win32 modifier bitmask and virtual-key code.

    Raises:
        ValueError: If any modifier or the final key name is not recognized.

    Example:
        ```python
        hk = parse_hotkey("ctrl+0")
        ```
    """
    *mods, key = text.lower().split("+")
    if key not in VK or any(m not in MODS for m in mods):
        raise ValueError(f"unknown key or modifier in hotkey: {text!r}")
    return Hotkey(text, sum(MODS[m] for m in mods), VK[key])


@dataclass(frozen=True, slots=True)
class MoveKeys:
    """Which keyboard keys the steering helpers hold to move forward and turn.

    Pass a custom `MoveKeys` into `WowSDK(move_keys=...)` if you rebind movement
    keys away from WASD (for example, ESDF). Key names are normalized to
    lowercase and validated against `VK` immediately.

    Example:
        ```python
        from wow_sdk import MoveKeys, WowSDK

        esdf = MoveKeys(forward="e", turn_left="s", turn_right="f")
        with WowSDK(move_keys=esdf) as bot:
            ...
        ```
    """

    forward: str = "w"
    """Key held to run forward (default `"w"`)."""
    turn_left: str = "a"
    """Key held to turn left (default `"a"`)."""
    turn_right: str = "d"
    """Key held to turn right (default `"d"`)."""

    def __post_init__(self) -> None:
        for field_name in ("forward", "turn_left", "turn_right"):
            key = getattr(self, field_name).lower()
            if key not in VK:
                raise ValueError(f"MoveKeys.{field_name} key {key!r} is not in VK")
            object.__setattr__(self, field_name, key)
