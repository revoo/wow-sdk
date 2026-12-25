"""CLI tools for wow-sdk: install-addon, inspect, and test-walk."""

from __future__ import annotations

import argparse
import shutil
import sys
import time
from pathlib import Path
from tempfile import TemporaryDirectory

from .bot import WowSDK
from .capture import DEFAULT_WOW_DIR

ADDON_NAME = "StateBridgeSDK"
ADDON_SOURCE = Path(__file__).resolve().parent / ADDON_NAME
if not ADDON_SOURCE.exists() and (ADDON_SOURCE.parents[1] / "pyproject.toml").is_file():
    ADDON_SOURCE = ADDON_SOURCE.parents[1] / "addon" / ADDON_NAME


def install_addon(wow_dir: Path) -> int:
    """Stage and install the bundled `StateBridgeSDK` addon into `<wow_dir>/Interface/AddOns/`.

    Moves any existing installation to a timestamped sibling backup folder first.
    Returns `0` on success, `1` if `wow_dir` or addon source files are missing.
    """
    if not wow_dir.is_dir():
        print(f"Game folder not found: {wow_dir}")
        return 1
    files = ("StateBridgeSDK.toc", "StateBridgeSDK.lua", "Chat.lua", "Companion.lua", "Bindings.lua")
    if not all((ADDON_SOURCE / name).is_file() for name in files):
        print(f"Incomplete addon source: {ADDON_SOURCE}")
        return 1
    dest = wow_dir / "Interface" / "AddOns" / ADDON_NAME
    dest.parent.mkdir(parents=True, exist_ok=True)
    with TemporaryDirectory(dir=dest.parent) as tmp:
        staged = Path(tmp) / ADDON_NAME
        shutil.copytree(ADDON_SOURCE, staged)
        backup = dest.with_name(f"{ADDON_NAME}.backup-{time.time_ns()}")
        if dest.exists():
            dest.rename(backup)
            print(f"Previous addon saved at {backup}")
        try:
            staged.rename(dest)
        except OSError:
            if backup.exists() and not dest.exists():
                backup.rename(dest)
            raise
    print(f"Installed {ADDON_NAME} -> {dest}")
    print("Restart WoW: Forever if adding for the first time, then enable StateBridgeSDK on AddOns and check /sbsdk.")
    return 0


def cmd_inspect(window_title: str | None, hz: float) -> int:
    """Stream live decoded `GameState` fields and 8 action slots to stdout at `hz` (read-only)."""
    with WowSDK(window_title=window_title) as bot:
        last_counter: int | None = None
        last_t = time.monotonic()
        fps = 0.0
        try:
            while True:
                s = bot.state()
                now = time.monotonic()
                if s is None:
                    print("waiting for StateBridgeSDK strip...")
                else:
                    if last_counter is not None and now > last_t and s.counter != last_counter:
                        fps = (s.counter - last_counter) % (1 << 24) / (now - last_t)
                    last_counter, last_t = s.counter, now
                    hp = "--" if s.player.health_pct is None else f"{s.player.health_pct * 100:.1f}%"
                    pwr = "--" if s.player.power_pct is None else f"{s.player.power_pct * 100:.1f}%"
                    pos = "none" if s.player.pos is None else f"({s.player.pos[0]:.1f}, {s.player.pos[1]:.1f})"
                    fac = "--" if s.player.facing is None else f"{s.player.facing:.2f}"
                    tgt = s.target.name or ("(exists)" if s.target.exists else "none")
                    slots = " ".join(
                        f"{sl.slot}:{'R' if sl.ready else (sl.cd_state or '-')}/{sl.range_state[:3]}"
                        for sl in s.action_slots
                    )
                    print(
                        f"#{s.counter} fps={fps:.1f} HP={hp} PWR={pwr} pos={pos} fac={fac} "
                        f"tgt={tgt} plates={s.plates_total} | {slots}"
                    )
                bot.sleep_tick(hz)
        except KeyboardInterrupt:
            return 0


def cmd_test_walk(
    north: float,
    west: float,
    *,
    arrive_yd: float,
    navmesh_dir: Path | None,
    use_mesh: bool,
    kill_hotkey: str,
    window_title: str | None,
) -> int:
    """Prompt to arm live input and walk to `(north, west)` yards using `WowSDK.walk_to()`."""
    if window_title is not None:
        print("Custom window titles are available in inspect mode.")
        return 1
    with WowSDK(navmesh_dir=navmesh_dir, kill_hotkey=kill_hotkey, live=True) as bot:
        print("Waiting for StateBridgeSDK state...")
        if not bot.wait_until(lambda s: s.player.pos is not None, timeout_s=15.0):
            print("No position received from StateBridgeSDK within 15s.")
            return 1
        s = bot.state()
        if use_mesh and s is not None and s.player.map_id is not None:
            bot.navmesh(s.player.map_id)
        print(f"Current pos={s.player.pos if s else None}. Arm requires WoW to be focused at the call.")
        input("Enter to request arm: ")
        bot.arm()
        if not bot.armed:
            print(f"Arm refused ({bot.arm_blocker() or 'cancelled'}).")
            return 1
        result = bot.walk_to((north, west), arrive_yd=arrive_yd, use_mesh=use_mesh, timeout_s=120.0)
        print(f"walk_to finished: {result} (disarm reason: {bot.status().disarm_reason})")
        return 0 if result == "arrived" else 1


def main(argv: list[str] | None = None) -> int:
    """Entry point for `python -m wow_sdk` (`install-addon`, `inspect`, `test-walk`)."""
    ap = argparse.ArgumentParser(prog="wow_sdk", description="wow-sdk CLI utilities")
    sub = ap.add_subparsers(dest="command", required=True)

    p_inst = sub.add_parser("install-addon", help="Copy StateBridgeSDK into WoW Interface\\AddOns")
    p_inst.add_argument("--wow-dir", type=Path, default=DEFAULT_WOW_DIR)

    p_insp = sub.add_parser("inspect", help="Print live GameState and 8 action slots at 5 Hz")
    p_insp.add_argument("--window-title", default=None)
    p_insp.add_argument("--hz", type=float, default=5.0)

    p_walk = sub.add_parser("test-walk", help="Walk to world (north, west) coordinates")
    p_walk.add_argument("north", type=float)
    p_walk.add_argument("west", type=float)
    p_walk.add_argument("--arrive-yd", type=float, default=3.0)
    p_walk.add_argument("--navmesh-dir", type=Path, default=None)
    p_walk.add_argument("--no-mesh", action="store_true")
    p_walk.add_argument("--kill-hotkey", default="ctrl+0")
    p_walk.add_argument("--window-title", default=None)

    args = ap.parse_args(argv)
    if args.command == "install-addon":
        return install_addon(args.wow_dir)
    if args.command == "inspect":
        return cmd_inspect(args.window_title, args.hz)
    return cmd_test_walk(
        args.north,
        args.west,
        arrive_yd=args.arrive_yd,
        navmesh_dir=args.navmesh_dir,
        use_mesh=not args.no_mesh,
        kill_hotkey=args.kill_hotkey,
        window_title=args.window_title,
    )


if __name__ == "__main__":
    sys.exit(main())
