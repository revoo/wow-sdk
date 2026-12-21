"""Steering, Release coast-delay learning, MeshSteering over NavMesh, Rounder sidesteps, and plate_bearing."""

from __future__ import annotations

import math
from collections.abc import Callable

from . import navmesh
from .keys import MoveKeys
from .navmesh import NavMesh
from .types import GameState, Point

ARRIVE_YD, RUN_YD_S, TURN_START, TURN_STOP = 3.0, 7.0, 0.35, 0.12
TURN_RATE, DELAY_ALPHA, DELAY_MAX, SETTLE_S = math.radians(131), 0.3, 0.4, 0.6
RUN_WHILE_TURNING, STUCK_S, NO_GAIN_S, NO_GAIN_YD = 0.8, 2.0, 4.0, 2.0
STUCK_TEXT = "stuck: running without getting anywhere"
CORNER_YD, MUST_YD, BLIND_YD, CLIP_MIN_YD = 2.0, 0.75, (15.0, -30.0, 45.0), 4.0


def off_course(here: Point, facing: float, to: Point) -> float:
    """Calculate how far (in radians) your character needs to turn to face `to`.

    Useful for checking whether you are facing a target or waypoint before
    casting or walking.

    Args:
        here: Your current `(north_yards, west_yards)` position (`state.player.pos`).
        facing: Your current facing in radians CCW from north (`state.player.facing`).
        to: Destination `(north_yards, west_yards)` point.

    Returns:
        Signed angle in radians from `-pi` to `+pi`:
        - Positive (`> 0`) means `to` is to your **left** (turn left).
        - Negative (`< 0`) means `to` is to your **right** (turn right).
        - `0.0` means you are facing straight at `to`.

    Example:
        ```python
        import math

        if state.player.pos is not None and state.player.facing is not None:
            angle_rad = off_course(state.player.pos, state.player.facing, (120.0, -45.0))
            print(f"Off course by {math.degrees(angle_rad):.1f} degrees")
        ```
    """
    bearing = math.atan2(to[1] - here[1], to[0] - here[0])
    return (bearing - facing + math.pi) % (2 * math.pi) - math.pi


def plate_bearing(facing: float, screen_x: float) -> float:
    """Estimate the world compass bearing (radians CCW from north) of an on-screen nameplate.

    Args:
        facing: Your current facing in radians (`state.player.facing`).
        screen_x: Nameplate horizontal screen position (`-1.0` left .. `0.0` center .. `+1.0` right).

    Returns:
        Estimated world bearing in radians counter-clockwise from north.
    """
    return facing - math.atan(screen_x)


def _turned(a: float, b: float) -> float:
    return (b - a + math.pi) % (2 * math.pi) - math.pi


class Progress:
    """Detects holding forward for `STUCK_S` without moving at least 1 yard."""

    def __init__(self) -> None:
        self.since: tuple[float, Point] | None = None
        self.now_s = 0.0

    def update(self, running: bool, here: Point | None, now_s: float) -> None:
        """Record whether forward movement is active and reset the timer after moving >= 1.0 yd."""
        self.now_s = now_s
        if not running or here is None:
            self.since = None
        elif self.since is None or math.dist(self.since[1], here) >= 1.0:
            self.since = (now_s, here)

    def stuck(self, state: GameState | None = None) -> bool:
        """Return `True` if forward has been held for at least `STUCK_S` (2.0 s) without moving 1.0 yd."""
        del state
        if self.since is None:
            return False
        return self.now_s - self.since[0] >= STUCK_S


class Release:
    """Learns the turn-key release coast delay (seconds) across walks."""

    def __init__(self) -> None:
        self.delay: float | None = None
        self.samples = 0

    def pending(self, turns: list[tuple[float, float]], now_s: float) -> float:
        """Radians of turning pressed during the last `delay` seconds not yet reflected in `facing`."""
        if not self.delay or not turns:
            return 0.0
        since, total = now_s - self.delay, 0.0
        for (t, way), (t_next, _) in zip(turns, [*turns[1:], (now_s, 0.0)], strict=True):
            total += way * max(0.0, min(t_next, now_s) - max(t, since))
        return TURN_RATE * total

    def learn(self, coast: float, held_s: float) -> None:
        """Update the smoothed turn-release delay estimate (seconds) from one observed coast."""
        d = coast / TURN_RATE
        if not 0.0 <= d <= DELAY_MAX:
            return
        if d > held_s - 0.05 and self.delay is not None and d <= self.delay:
            return
        self.delay = d if self.delay is None else self.delay + DELAY_ALPHA * (d - self.delay)
        self.samples += 1


class Steering(Progress):
    """Bang-bang steering toward a waypoint with hysteresis and coast-delay compensation."""

    def __init__(
        self, north: float, west: float, arrive_yd: float = ARRIVE_YD,
        *, move_keys: MoveKeys | None = None, release: Release | None = None,
    ) -> None:
        super().__init__()
        self.to: Point = (north, west)
        self.arrive_yd, self.turning, self.coast = arrive_yd, False, False
        self.move_keys = move_keys or MoveKeys()
        self.release = release if release is not None else Release()
        self.turns: list[tuple[float, float]] = []
        self.turn_from, self.still, self.stall_s = 0.0, 0, 0.0
        self.coasting: tuple[float, float, float, float, float] | None = None
        self.nearest: float | None = None
        self.left: float | None = None
        self.last_s: float | None = None

    def _stop_yd(self) -> float:
        return self.arrive_yd

    def keys(self, state: GameState, now_s: float) -> set[str]:
        """Compute which movement keys to hold on this tick (`w`, `a`, `d`, or `set()`).

        Does **not** press keys itself — pass the returned set to
        `bot.set_held_keys(...)`.

        Args:
            state: Current fresh `GameState` snapshot.
            now_s: Current monotonic stopwatch time in seconds (`bot.now_s()`).

        Returns:
            Set of key names to hold this tick (empty `set()` once arrived or
            if position/facing is unavailable).
        """
        here = state.player.pos
        facing = state.player.facing
        if here is None or facing is None or math.dist(here, self.to) <= self._stop_yd():
            self.update(False, here, now_s)
            self.last_s = None
            return {self.move_keys.forward} if self.coast and here is not None else set()
        self._coast(facing, now_s)
        d = off_course(here, facing, self.to) - self.release.pending(self.turns, now_s)
        was = self.turns[-1][1] if self.turns else 0.0
        self.turning = abs(d) > (TURN_STOP if self.turning else TURN_START)
        way = (1.0 if d > 0 else -1.0) if self.turning else 0.0
        if way != was:
            if was:
                self._coast(facing, now_s, done=True)
                self.coasting = (now_s, facing, was, 0.0, now_s - self.turn_from)
                self.still = 0
            if way:
                self.turn_from = now_s
                if self.coasting and self.coasting[2] == way:
                    self.coasting = None
            self.turns.append((now_s, way))
            self.turns = [t for t in self.turns if t[0] >= now_s - DELAY_MAX - 1.0] or self.turns[-1:]
        held: set[str] = {self.move_keys.turn_left if d > 0 else self.move_keys.turn_right} if self.turning else set()
        running = abs(d) < RUN_WHILE_TURNING
        if running:
            held.add(self.move_keys.forward)
        self.update(running, here, now_s)
        self._gain(math.dist(here, self.to), running, now_s)
        return held

    def _coast(self, facing: float, now_s: float, done: bool = False) -> None:
        if self.coasting is None:
            return
        since, at, way, most, held_s = self.coasting
        went = _turned(at, facing) * way
        if went > most + 1e-3:
            self.coasting = (since, at, way, went, held_s)
            self.still = 0
            if now_s - since < SETTLE_S and not done:
                return
        else:
            self.still += 1
            if self.still < 2 and now_s - since < SETTLE_S and not done:
                return
        self.release.learn(max(most, went), held_s)
        self.coasting = None

    def _gain(self, left: float, running: bool, now_s: float) -> None:
        if running and self.last_s is not None:
            self.stall_s += now_s - self.last_s
        self.last_s = now_s
        self.left = left
        if self.nearest is None or left <= self.nearest - NO_GAIN_YD:
            self.nearest, self.stall_s = left, 0.0

    def stuck(self, state: GameState | None = None) -> bool:
        """Check whether the character stopped making progress toward the waypoint.

        Returns:
            `True` if forward has been held for 2.0 s without moving 1.0 yd, or
            if progress toward the goal stalled (< 2.0 yd gained) for 4.0 s.
        """
        if super().stuck(state):
            return True
        return self.stall_s >= NO_GAIN_S and self.left is not None and self.left > NO_GAIN_YD + self.arrive_yd

    def arrived(self, state: GameState) -> bool:
        """Check whether your character has reached within `arrive_yd` yards of `self.to`.

        Returns:
            `True` if `state.player.pos` is known and within `arrive_yd` yards;
            `False` otherwise.
        """
        here = state.player.pos
        return here is not None and math.dist(here, self.to) <= self.arrive_yd


class MeshSteering(Steering):
    """Navmesh-corner steering with clear_line corner cutting, road preservation, and back_on recovery."""

    BACKS = 2

    def __init__(
        self, to: Point, arrive_yd: float, mesh: NavMesh, corners: list[Point],
        back: Point | None = None, *, move_keys: MoveKeys | None = None, release: Release | None = None,
    ) -> None:
        super().__init__(to[0], to[1], arrive_yd, move_keys=move_keys, release=release)
        self.goal, self.mesh = to, mesh
        self.via = list(corners[1:]) or [to]
        if math.dist(self.via[-1], to) > 0.5:
            self.via.append(to)
        else:
            self.via[-1] = to
        self.k, self.must, self.backs = 0, -1, 0
        if back is not None:
            self.via.insert(0, back)
            self.must = 0
        self.to = self.via[0]
        self.here: Point | None = None

    def _stop_yd(self) -> float:
        return MUST_YD if self.k == self.must else self.arrive_yd

    def route_left(self, here: Point) -> float:
        """Remaining path distance in yards from `here` through the active corner to the goal."""
        return math.dist(here, self.via[self.k]) + sum(
            math.dist(self.via[i], self.via[i + 1]) for i in range(self.k, len(self.via) - 1)
        )

    def _advance(self, here: Point) -> None:
        roads = self.mesh.roads
        while self.k < len(self.via) - 1:
            if self.k == self.must:
                if math.dist(here, self.via[self.k]) > MUST_YD:
                    break
            elif math.dist(here, self.via[self.k]) <= max(CORNER_YD, self.arrive_yd):
                pass
            elif not self.mesh.clear_line(here, self.via[self.k + 1]):
                break
            elif (roads is not None and roads.at(self.via[self.k]) >= navmesh.ROAD_ON
                  and not roads.on_line(here, self.via[self.k + 1])):
                break
            self.k += 1
        self.to = self.via[self.k]

    def keys(self, state: GameState, now_s: float) -> set[str]:
        """Advance past cleared corners and return the movement keys to hold this tick."""
        here = state.player.pos
        self.here = here
        if here is not None:
            self._advance(here)
        return super().keys(state, now_s)

    def _gain(self, left: float, running: bool, now_s: float) -> None:
        super()._gain(self.route_left(self.here) if self.here is not None else left, running, now_s)

    def stuck(self, state: GameState | None = None) -> bool:
        """Return `True` if stuck after exhausting up to `BACKS` (2) `back_on()` recovery detours."""
        if not super().stuck(state):
            return False
        here = state.player.pos if state is not None else self.here
        if here is None or self.k == self.must or self.backs >= self.BACKS:
            return True
        p = self.mesh.back_on(here)
        if p is None or math.dist(here, p) <= MUST_YD:
            return True
        self.backs += 1
        self.via.insert(self.k, p)
        self.must, self.to = self.k, p
        self.since, self.nearest, self.stall_s = None, None, 0.0
        return False

    def arrived(self, state: GameState) -> bool:
        """Return `True` when `state.player.pos` is within `arrive_yd` yards of the final `goal`."""
        here = state.player.pos
        return here is not None and math.dist(here, self.goal) <= self.arrive_yd


def steer_to(
    state: GameState | None, to: Point, arrive_yd: float = ARRIVE_YD,
    *, mesh: NavMesh | None = None, use_mesh: bool = True,
    move_keys: MoveKeys | None = None, release: Release | None = None,
) -> tuple[Steering, float, str]:
    """Build MeshSteering when a multi-corner route exists on `mesh`, else straight Steering."""
    here = state.player.pos if state is not None else None
    straight = math.dist(here, to) if here is not None else 50.0
    if not use_mesh or mesh is None or here is None or straight <= arrive_yd:
        return Steering(to[0], to[1], arrive_yd, move_keys=move_keys, release=release), straight, ""
    got = mesh.route(here, to)
    if isinstance(got, str):
        return Steering(to[0], to[1], arrive_yd, move_keys=move_keys, release=release), straight, ""
    back = mesh.back_on(here)
    off = back is not None and math.dist(here, back) > MUST_YD
    if len(got.corners) <= 2 and not off:
        return Steering(to[0], to[1], arrive_yd, move_keys=move_keys, release=release), straight, ""
    steer = MeshSteering(to, arrive_yd, mesh, got.corners, back if off else None, move_keys=move_keys, release=release)
    yd = steer.route_left(here)
    turns = len(steer.via) - 1
    return steer, yd, f" (over the navmesh: {turns} turn{'s' * (turns != 1)}, {yd:.0f} yd)"


class Rounder:
    """Blind alternating sidesteps (15 yd right, 30 yd left, 45 yd right) for stuck recovery."""

    def __init__(self, say: Callable[[str], None] | None = None) -> None:
        self.say = say or (lambda _note: None)
        self.tries, self.label, self.clip_what = 0, "", "the area"
        self.step_to: Point | None = None
        self.clip: Callable[[Point, Point], Point] | None = None

    def unround(self) -> None:
        """Clear the active sidestep target without resetting the attempt counter."""
        self.step_to = None
        self.label = ""

    def stuck(
        self, here: Point | None, going: Point | None, now_s: float, where: str, toward: Point | None = None,
    ) -> bool:
        """Choose the next blind sidestep waypoint and store it in `self.step_to`.

        Returns `False` when `here`/`going` is `None`, attempts are exhausted (3 max),
        or a `clip` function rejects the destination.
        """
        del now_s, toward
        if here is None or going is None or self.tries >= len(BLIND_YD):
            return False
        dn, dw = going[0] - here[0], going[1] - here[1]
        d = math.hypot(dn, dw) or 1.0
        off = BLIND_YD[self.tries]
        self.tries += 1
        to: Point = (here[0] + dw / d * off, here[1] - dn / d * off)
        if self.clip is not None:
            to = self.clip(here, to)
            if math.dist(here, to) < CLIP_MIN_YD:
                self.say(f"stuck {where}: the way round leaves {self.clip_what}, so there's no way round here")
                self.tries = len(BLIND_YD)
                return False
        self.step_to = to
        self.label = ""
        return True

    def stepped(self) -> None:
        """Clear `self.step_to` after finishing a sidestep (keeps attempt count until `arrived()`)."""
        self.step_to = None

    def arrived(self) -> None:
        """Reset the sidestep attempt counter to `0` after reaching a waypoint."""
        self.tries = 0
