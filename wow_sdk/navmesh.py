"""Pure-Python / numpy triangle-mesh A*, funnel, clearance margins, road preferences, and async loading."""

from __future__ import annotations

import heapq
import itertools
import math
from collections import defaultdict
from collections.abc import Callable
from dataclasses import dataclass
from pathlib import Path
from threading import Lock, Thread

import numpy as np

from .clearance import Clearance, load_geom
from .types import Point

ROOT = Path("runs/navmesh")
QUANT, CELL_YD, SNAP_YD, GOAL_REACH_YD = 20.0, 8.0, 5.0, 40.0
STOREY_YD, ON_YD, DENSE_YD = 2.0, 0.5, 10.0
DROP_MARGIN_YD, WALL_MARGIN_YD = 5.0, 1.5
DROP_COST_YD, DROP_W, WALL_COST_YD, WALL_W = 12.0, 3.0, 2.0, 0.3
OFF_ROAD_W, ROAD_ON, MERGE_YD = 0.8, 0.25, 1.5
LINE_WALL_YD, SLACK_YD, BACK_YD, BACK_IN_YD = 1.0, 1.5, 4.0, 1.0


@dataclass(frozen=True)
class Route:
    """Walkable navmesh path returned by `bot.find_path()` and `NavMesh.route()`.

    Inspect `.length_yd` to see how far the walk is, or `.corners` to see the
    turning points around obstacles.
    """

    points: list[Point]
    """Closely spaced `(north_yards, west_yards)` waypoints along the path (~10 yd apart)."""
    corners: list[Point]
    """Minimal smoothed turning corners `(north_yards, west_yards)` from start to goal."""
    length_yd: float
    """Total walking distance along the route, in **yards**."""
    snapped_yd: float
    """How far (in yards) the requested goal was nudged onto the nearest walkable mesh triangle."""
    drop_yd: float = math.inf
    """Closest distance (in yards) to any cliff or drop edge along this route (`math.inf` if none)."""


@dataclass(frozen=True)
class Roads:
    """Painted road raster loaded from `roads.npz`."""

    mask: np.ndarray
    """2D `float32` array `(H, W)` with values `0.0` (off-road) to `1.0` (on-road)."""
    n_max: float
    """Northernmost world Y coordinate covered by row `0` (yards)."""
    w_max: float
    """Westernmost world coordinate covered by column `0` (yards)."""
    step: float
    """Grid cell size in yards per pixel."""

    @classmethod
    def load(cls, path: Path) -> Roads | None:
        """Load `roads.npz` from `path`, or return `None` if the file does not exist."""
        if not path.exists():
            return None
        with np.load(path) as z:
            return cls(z["mask"].astype(np.float32) / 255.0, float(z["n_max"]), float(z["w_max"]), float(z["step"]))

    def at(self, p: Point) -> float:
        """Return road value (`0.0`..`1.0`) at world point `p` (`(north, west)`), or `0.0` outside bounds."""
        r, c = int((self.n_max - p[0]) / self.step), int((self.w_max - p[1]) / self.step)
        h, w = self.mask.shape
        return float(self.mask[r, c]) if 0 <= r < h and 0 <= c < w else 0.0

    def on_line(self, a: Point, b: Point) -> bool:
        """Return `True` if the straight line segment from `a` to `b` stays on road pixels."""
        d = math.dist(a, b)
        n = max(2, math.ceil(d / self.step) + 1)
        for i in range(1, n):
            t = i / n
            if self.at((a[0] + (b[0] - a[0]) * t, a[1] + (b[1] - a[1]) * t)) < ROAD_ON:
                return False
        return True


def _cross(a: Point, b: Point) -> float:
    return a[0] * b[1] - a[1] * b[0]


def _sub(a: Point, b: Point) -> Point:
    return (a[0] - b[0], a[1] - b[1])


def funnel(start: Point, goal: Point, portals: list[tuple[Point, Point]]) -> list[Point]:
    """String-pull through (left, right) portals in right-handed (north, west) coordinates."""
    ps = [(start, start), *portals, (goal, goal)]
    path, apex, left, right = [start], start, start, start
    ai = li = ri = 0
    i = 1
    while i < len(ps):
        lft, rgt = ps[i]
        if _cross(_sub(right, apex), _sub(rgt, apex)) >= 0:
            if apex == right or _cross(_sub(left, apex), _sub(rgt, apex)) < 0:
                right, ri = rgt, i
            else:
                path.append(left)
                apex, ai = left, li
                left = right = apex
                li = ri = ai
                i = ai + 1
                continue
        if _cross(_sub(left, apex), _sub(lft, apex)) <= 0:
            if apex == left or _cross(_sub(right, apex), _sub(lft, apex)) > 0:
                left, li = lft, i
            else:
                path.append(right)
                apex, ai = right, ri
                left = right = apex
                li = ri = ai
                i = ai + 1
                continue
        i += 1
    if path[-1] != goal:
        path.append(goal)
    return _tidy(path)


def _tidy(path: list[Point]) -> list[Point]:
    out = [(float(path[0][0]), float(path[0][1]))]
    for k in range(1, len(path)):
        p = (float(path[k][0]), float(path[k][1]))
        if math.dist(p, out[-1]) < 1e-6:
            continue
        if len(out) >= 2:
            a, b = out[-2], out[-1]
            if abs(_cross(_sub(b, a), _sub(p, a))) < 1e-6 * max(1.0, math.dist(a, p)) ** 2:
                out[-1] = p
                continue
        out.append(p)
    return out


def merge(path: list[Point], yd: float) -> list[Point]:
    """Merge consecutive interior waypoints closer than `yd` yards and re-tidy collinear points."""
    if len(path) <= 2:
        return path
    out = [path[0]]
    for p in path[1:-1]:
        if len(out) > 1 and math.dist(p, out[-1]) < yd:
            q = out[-1]
            out[-1] = ((q[0] + p[0]) / 2, (q[1] + p[1]) / 2)
        else:
            out.append(p)
    if len(out) > 1 and math.dist(path[-1], out[-1]) < yd:
        out.pop()
    out.append(path[-1])
    return _tidy(out)


def densify(corners: list[Point], step: float = DENSE_YD) -> list[Point]:
    """Insert evenly spaced points along each segment so spacing is at most `step` yards."""
    out = [corners[0]]
    for a, b in itertools.pairwise(corners):
        k = max(1, math.ceil(math.dist(a, b) / step))
        out += [(a[0] + (b[0] - a[0]) * j / k, a[1] + (b[1] - a[1]) * j / k) for j in range(1, k + 1)]
    return out


def length(points: list[Point]) -> float:
    """Return total polyline length in yards across `points`."""
    return sum(math.dist(a, b) for a, b in itertools.pairwise(points))


class NavMesh:
    """Triangle navmesh in world (north, west) coordinates with A*, funnel, and clearance queries."""

    def __init__(
        self, xy: np.ndarray, h: np.ndarray, tris: np.ndarray,
        geom: tuple[np.ndarray, np.ndarray] | None = None,
        clear: Clearance | None = None, roads: Roads | None = None,
    ) -> None:
        self.xy, self.h, self.tris = xy.astype(np.float64), h.astype(np.float64), tris.astype(np.int64)
        t = self.tris
        self.cent, self.height = self.xy[t].mean(axis=1), self.h[t].mean(axis=1)
        nv = len(self.xy)
        e = np.concatenate([t[:, [0, 1]], t[:, [1, 2]], t[:, [2, 0]]])
        owner = np.tile(np.arange(len(t)), 3)
        lo, hi = e.min(1), e.max(1)
        order = np.argsort(lo * nv + hi, kind="stable")
        ks, os_, los, his = (lo * nv + hi)[order], owner[order], lo[order], hi[order]
        self.nbr: list[list[tuple[int, int, int]]] = [[] for _ in range(len(t))]
        for k in np.flatnonzero(ks[1:] == ks[:-1]):
            a, b = int(os_[k]), int(os_[k + 1])
            if a != b:
                va, vb = int(los[k]), int(his[k])
                self.nbr[a].append((b, va, vb))
                self.nbr[b].append((a, va, vb))

        self.island = np.full(len(t), -1, np.int64)
        sizes: list[int] = []
        for s in range(len(t)):
            if self.island[s] >= 0:
                continue
            c, stack, n = len(sizes), [s], 0
            self.island[s] = c
            while stack:
                u = stack.pop()
                n += 1
                for v, _, _ in self.nbr[u]:
                    if self.island[v] < 0:
                        self.island[v] = c
                        stack.append(v)
            sizes.append(n)
        self.island_size = np.asarray(sizes, np.int64)

        mn, mx = self.xy[t].min(axis=1), self.xy[t].max(axis=1)
        self.grid: dict[tuple[int, int], list[int]] = defaultdict(list)
        c0, c1 = np.floor(mn / CELL_YD).astype(np.int64), np.floor(mx / CELL_YD).astype(np.int64)
        for tri in range(len(t)):
            for a in range(int(c0[tri, 0]), int(c1[tri, 0]) + 1):
                for b in range(int(c0[tri, 1]), int(c1[tri, 1]) + 1):
                    self.grid[(a, b)].append(tri)
        self.box = (
            float(self.xy[:, 0].min()), float(self.xy[:, 0].max()),
            float(self.xy[:, 1].min()), float(self.xy[:, 1].max()),
        )
        self.clear = clear if clear is not None else Clearance(self.xy, self.h, self.tris, self.nbr, geom)
        self.roads = roads
        self._pen: dict[tuple[int, int], float] = {}

    @classmethod
    def from_soup(
        cls, pos: np.ndarray, idx: np.ndarray, geom: tuple[np.ndarray, np.ndarray] | None = None,
        clear: Clearance | None = None, roads: Roads | None = None,
    ) -> NavMesh:
        """Construct a `NavMesh` from raw vertex positions `(N, 3)` and triangle indices `(M, 3)`."""
        q = np.round(pos.astype(np.float64) * QUANT).astype(np.int64)
        _uq, first, inv = np.unique(q, axis=0, return_index=True, return_inverse=True)
        p = pos[first].astype(np.float64)
        tris = inv.reshape(-1)[idx.astype(np.int64)]
        good = (tris[:, 0] != tris[:, 1]) & (tris[:, 1] != tris[:, 2]) & (tris[:, 0] != tris[:, 2])
        return cls(np.stack([p[:, 2], p[:, 0]], 1), p[:, 1], tris[good], geom, clear, roads)

    @classmethod
    def load(cls, work: Path) -> NavMesh:
        """Load a prebuilt zone navmesh folder (`mesh.pos.f32`, `mesh.idx.u32`, optional caches)."""
        pos = np.fromfile(work / "mesh.pos.f32", "<f4").reshape(-1, 3)
        idx = np.fromfile(work / "mesh.idx.u32", "<u4").reshape(-1, 3)
        cache, roads = work / "clearance.npz", Roads.load(work / "roads.npz")
        src_files = (work / "mesh.pos.f32", work / "mesh.idx.u32", work / "geom.pos.f32")
        newest = max(f.stat().st_mtime for f in src_files if f.exists())
        clear = Clearance.restore(cache) if cache.exists() and cache.stat().st_mtime >= newest else None
        if clear is not None:
            return cls.from_soup(pos, idx, None, clear, roads)
        mesh = cls.from_soup(pos, idx, load_geom(work), roads=roads)
        try:
            mesh.clear.save(cache)
        except OSError:
            pass
        return mesh

    def _dist(self, k: int, p: Point) -> float:
        va, vb, vc = (int(i) for i in self.tris[k])
        a: Point = (float(self.xy[va, 0]), float(self.xy[va, 1]))
        b: Point = (float(self.xy[vb, 0]), float(self.xy[vb, 1]))
        c: Point = (float(self.xy[vc, 0]), float(self.xy[vc, 1]))
        s1, s2, s3 = _cross(_sub(b, a), _sub(p, a)), _cross(_sub(c, b), _sub(p, b)), _cross(_sub(a, c), _sub(p, c))
        if (s1 >= 0 and s2 >= 0 and s3 >= 0) or (s1 <= 0 and s2 <= 0 and s3 <= 0):
            return 0.0
        best = math.inf
        for u, v in ((a, b), (b, c), (c, a)):
            d = _sub(v, u)
            ll = d[0] * d[0] + d[1] * d[1]
            t = 0.0 if ll == 0 else max(0.0, min(1.0, ((p[0] - u[0]) * d[0] + (p[1] - u[1]) * d[1]) / ll))
            best = min(best, math.dist(p, (u[0] + t * d[0], u[1] + t * d[1])))
        return best

    def snap(
        self, p: Point, island: int | None = None, within: float = SNAP_YD, only: bool = False,
    ) -> tuple[int, float] | None:
        """Return `(triangle_index, distance_yd)` for the nearest triangle within `within` yards, or `None`."""
        cx, cy, r = math.floor(p[0] / CELL_YD), math.floor(p[1] / CELL_YD), math.ceil(within / CELL_YD)
        cand: set[int] = set()
        for a in range(cx - r, cx + r + 1):
            for b in range(cy - r, cy + r + 1):
                cand.update(self.grid.get((a, b), ()))
        best: tuple[tuple[float, int, int, float], int, float] | None = None
        for k in cand:
            d = self._dist(k, p)
            if d > within:
                continue
            isl = int(self.island[k])
            if only and isl != island:
                continue
            rank = (
                round(d, 1), 0 if island is not None and isl == island else 1,
                -int(self.island_size[isl]), float(self.height[k]),
            )
            if best is None or rank < best[0]:
                best = (rank, k, d)
        return None if best is None else (best[1], best[2])

    def floors(self, p: Point) -> list[float]:
        """Return sorted mesh floor heights (yards) directly at `(north, west)` point `p`."""
        cx, cy = math.floor(p[0] / CELL_YD), math.floor(p[1] / CELL_YD)
        out: list[float] = []
        for k in self.grid.get((cx, cy), ()):
            if self._dist(k, p) > 0:
                continue
            (ax, ay), (bx, by), (qx, qy) = (self.xy[v] for v in self.tris[k])
            det = (by - qy) * (ax - qx) + (qx - bx) * (ay - qy)
            if det == 0:
                continue
            u = ((by - qy) * (p[0] - qx) + (qx - bx) * (p[1] - qy)) / det
            v = ((qy - ay) * (p[0] - qx) + (ax - qx) * (p[1] - qy)) / det
            ha, hb, hc = (float(self.h[i]) for i in self.tris[k])
            out.append(u * ha + v * hb + (1 - u - v) * hc)
        out.sort()
        merged: list[float] = []
        for h in out:
            if not merged or h - merged[-1] > 0.5:
                merged.append(h)
        return merged

    def route(self, a: Point, b: Point, extra: Callable[[Point], float] | None = None) -> Route | str:
        """Find a walkable path from `a` to `b` on this zone's navigation mesh.

        Args:
            a: Starting `(north_yards, west_yards)` world coordinates.
            b: Goal `(north_yards, west_yards)` world coordinates.
            extra: Optional callback `fn(point) -> float` adding extra traversal
                cost (`>= 0.0`) to discourage routes near custom hazards.

        Returns:
            A `Route` on success, or a plain-English error `str` explaining why
            no path could be built (for example, start or goal off the mesh or
            on disconnected islands).
        """
        sa = self.snap(a)
        if sa is None:
            return f"the start ({a[0]:.0f}, {a[1]:.0f}) isn't on the navmesh (within {SNAP_YD:g} yd)"
        s, isl = sa[0], int(self.island[sa[0]])
        sb = self.snap(b, island=isl)
        if sb is None or self.island[sb[0]] != isl:
            reach = self.snap(b, island=isl, within=GOAL_REACH_YD, only=True)
            if reach is None and sb is None:
                return f"the goal ({b[0]:.0f}, {b[1]:.0f}) isn't on the navmesh (nothing within {GOAL_REACH_YD:g} yd)"
            if reach is None:
                return f"no way there on the navmesh: goal cut off and nothing reachable within {GOAL_REACH_YD:g} yd"
            sb = reach
        g, moved = sb
        starts = self._storeys(a, s, isl) if sa[1] <= ON_YD else [s]
        goals = self._storeys(b, g, isl) if moved <= ON_YD else [g]
        best: Route | None = None
        for s_k in starts:
            for g_k in goals:
                got = self._build(s_k, g_k, a, b, moved, extra)
                if got is not None and (best is None or got.length_yd < best.length_yd):
                    best = got
        return best if best is not None else "no way there on the navmesh"

    def _storeys(self, p: Point, k: int, island: int) -> list[int]:
        out, cx, cy, near = [k], math.floor(p[0] / CELL_YD), math.floor(p[1] / CELL_YD), set[int]()
        for da in (-1, 0, 1):
            for db in (-1, 0, 1):
                near.update(self.grid.get((cx + da, cy + db), ()))
        for j in sorted(near):
            if int(self.island[j]) == island and self._dist(j, p) <= ON_YD:
                if all(abs(float(self.height[j]) - float(self.height[o])) > STOREY_YD for o in out):
                    out.append(j)
        return out

    def _build(
        self, s: int, g: int, a: Point, b: Point, moved: float, extra: Callable[[Point], float] | None,
    ) -> Route | None:
        start, goal = self._onto(s, a), self._onto(g, b)
        tri_path = self._astar(s, g, start, goal, extra)
        if tri_path is None:
            return None
        portals: list[tuple[Point, Point]] = []
        for u, v in itertools.pairwise(tri_path):
            va, vb = next((x, y) for (t, x, y) in self.nbr[u] if t == v)
            pa: Point = (float(self.xy[va, 0]), float(self.xy[va, 1]))
            pb: Point = (float(self.xy[vb, 0]), float(self.xy[vb, 1]))
            mid: Point = ((pa[0] + pb[0]) / 2, (pa[1] + pb[1]) / 2)
            d = _sub(mid, (float(self.cent[u, 0]), float(self.cent[u, 1])))
            portals.append((pa, pb) if _cross(d, _sub(pa, pb)) > 0 else (pb, pa))
        corners = merge(funnel(start, goal, self._narrow(portals)), MERGE_YD)
        near = self.clear.drop_at(np.asarray(densify(corners, 1.0)))
        return Route(densify(corners), corners, length(corners), moved, float(near.min()))

    def penalty(self, p: Point) -> float:
        """Return edge traversal cost penalty at `p` combining cliff, wall, and off-road weights."""
        dd, dw = self.clear.at(p)
        off = OFF_ROAD_W * (1.0 - self.roads.at(p)) if self.roads is not None else 0.0
        return DROP_W * max(0.0, 1.0 - dd / DROP_COST_YD) ** 2 + WALL_W * max(0.0, 1.0 - dw / WALL_COST_YD) ** 2 + off

    def _need(self, p: Point) -> float:
        dd, dw = self.clear.at(p)
        return max(0.0, DROP_MARGIN_YD - dd, WALL_MARGIN_YD - dw)

    def _narrow(self, portals: list[tuple[Point, Point]]) -> list[tuple[Point, Point]]:
        out: list[tuple[Point, Point]] = []
        for lf, rt in portals:
            w, sl, sr = math.dist(lf, rt), self._need(lf), self._need(rt)
            if w < 1e-9 or sl + sr == 0.0:
                out.append((lf, rt))
            elif sl + sr >= w:
                f = np.linspace(0.0, 1.0, max(3, int(w / 0.25) + 1))
                pts = np.column_stack([lf[0] + (rt[0] - lf[0]) * f, lf[1] + (rt[1] - lf[1]) * f])
                dd, dw = self.clear.drop_at(pts), self.clear.wall_at(pts)
                k = int(np.argmax(np.minimum(dd - DROP_MARGIN_YD, (dw - WALL_MARGIN_YD) * 4.0)))
                q = (float(pts[k, 0]), float(pts[k, 1]))
                out.append((q, q))
            else:
                u = ((rt[0] - lf[0]) / w, (rt[1] - lf[1]) / w)
                out.append(((lf[0] + u[0] * sl, lf[1] + u[1] * sl), (rt[0] - u[0] * sr, rt[1] - u[1] * sr)))
        return out

    def room(self, p: Point, way: Point, most: float) -> float:
        """Distance in yards from `p` along unit vector `way` (up to `most`) that stays drop-clear."""
        return self.clear.room(p, way, most, DROP_MARGIN_YD, slack=SLACK_YD)

    def clear_line(self, a: Point, b: Point) -> bool:
        """Return `True` if walking straight from `a` to `b` maintains drop and wall clearance."""
        d = math.dist(a, b)
        if d < 1e-6:
            return True
        d_vec = ((b[0] - a[0]) / d, (b[1] - a[1]) / d)
        return self.clear.room(a, d_vec, d, DROP_MARGIN_YD, wall=LINE_WALL_YD, slack=SLACK_YD) >= d - 0.26

    def back_on(self, p: Point) -> Point | None:
        """Return a safe point slightly inside the nearest mesh edge when `p` is off-mesh, else `None`."""
        got = self.snap(p, within=BACK_YD)
        if got is None or got[1] < 0.05:
            return None
        k, d = got
        va, vb, vc = (int(i) for i in self.tris[k])
        a: Point = (float(self.xy[va, 0]), float(self.xy[va, 1]))
        b: Point = (float(self.xy[vb, 0]), float(self.xy[vb, 1]))
        c: Point = (float(self.xy[vc, 0]), float(self.xy[vc, 1]))
        best: Point = a
        for u, v in ((a, b), (b, c), (c, a)):
            e = _sub(v, u)
            ll = e[0] * e[0] + e[1] * e[1]
            t = 0.0 if ll == 0 else max(0.0, min(1.0, ((p[0] - u[0]) * e[0] + (p[1] - u[1]) * e[1]) / ll))
            q = (u[0] + t * e[0], u[1] + t * e[1])
            if math.dist(p, q) <= math.dist(p, best) + 1e-9:
                best = q
        n = ((best[0] - p[0]) / d, (best[1] - p[1]) / d) if d > 1e-9 else (0.0, 0.0)
        inside = (best[0] + n[0] * BACK_IN_YD, best[1] + n[1] * BACK_IN_YD)
        fallback = (float(self.cent[k, 0]), float(self.cent[k, 1]))
        return inside if self.snap(inside, within=0.01) is not None else fallback

    def _onto(self, k: int, p: Point) -> Point:
        return p if self._dist(k, p) == 0.0 else (float(self.cent[k, 0]), float(self.cent[k, 1]))

    def _astar(
        self, s: int, g: int, start: Point, goal: Point, extra: Callable[[Point], float] | None = None,
    ) -> list[int] | None:
        xy, (gx, gy) = self.xy, goal
        best, at, came = {s: 0.0}, {s: start}, dict[int, int]()
        heap, done = [(math.hypot(start[0] - gx, start[1] - gy), s)], set[int]()
        while heap:
            _, u = heapq.heappop(heap)
            if u == g:
                out = [u]
                while u in came:
                    u = came[u]
                    out.append(u)
                return out[::-1]
            if u in done:
                continue
            done.add(u)
            cu, pu = best[u], at[u]
            for v, va, vb in self.nbr[u]:
                if v in done:
                    continue
                m = ((float(xy[va, 0]) + float(xy[vb, 0])) / 2, (float(xy[va, 1]) + float(xy[vb, 1])) / 2)
                togo = math.hypot(m[0] - gx, m[1] - gy)
                key = (va, vb) if va < vb else (vb, va)
                pen = self._pen.get(key)
                if pen is None:
                    pen = self._pen[key] = self.penalty(m)
                if extra is not None:
                    pen += max(0.0, extra(m))
                c = cu + math.hypot(m[0] - pu[0], m[1] - pu[1]) * (1.0 + pen) + (togo if v == g else 0.0)
                if c < best.get(v, math.inf):
                    best[v], at[v], came[v] = c, m, u
                    heapq.heappush(heap, (c + (0.0 if v == g else togo), v))
        return None


def work_for(map_id: int, root: Path | None = None) -> Path:
    """Return the expected navmesh directory `<root>/<map_id>`."""
    return (root or ROOT) / str(map_id)


def built(root: Path | None = None) -> list[int]:
    """Return sorted `map_id` integers that have a `mesh.pos.f32` file under `root`."""
    r = root or ROOT
    if not r.is_dir():
        return []
    return sorted(int(d.name) for d in r.iterdir() if d.name.isdigit() and (d / "mesh.pos.f32").exists())


class NavMeshStore:
    """Parameterized per-zone navmesh cache and non-blocking background loader."""

    def __init__(self, root: Path | str = ROOT, *, enabled: bool = True) -> None:
        self.root, self.enabled = Path(root), enabled
        self._loaded: dict[int, NavMesh] = {}
        self._loading: set[int] = set()
        self._absent: set[int] = set()
        self._lock = Lock()

    def work_for(self, map_id: int) -> Path:
        """Return the expected navmesh directory for `map_id` inside `self.root`."""
        return work_for(map_id, self.root)

    def built(self) -> list[int]:
        """Return sorted `map_id` integers available under `self.root`."""
        return built(self.root)

    def shared(self, map_id: int | None) -> NavMesh | str:
        """Load (blocking if needed) and cache the `NavMesh` for `map_id`, or return an error string."""
        if map_id is None:
            return "which zone we're in isn't known yet (no map_id)"
        with self._lock:
            got = self._loaded.get(map_id)
            if got is not None:
                return got
            work = self.work_for(map_id)
            if not (work / "mesh.pos.f32").exists():
                have = self.built()
                suffix = f"; built: maps {', '.join(map(str, have))}" if have else ""
                return f"no navmesh for map {map_id} under {self.root}{suffix}"
            self._loaded.clear()
            self._loaded[map_id] = NavMesh.load(work)
            return self._loaded[map_id]

    def loading(self, map_id: int | None) -> bool:
        """Return `True` while a background load thread is currently loading `map_id`."""
        return self.enabled and map_id is not None and map_id in self._loading

    def walking(self, map_id: int | None) -> NavMesh | None:
        """Return loaded NavMesh for `map_id` immediately, or trigger background load and return None."""
        if not self.enabled or map_id is None:
            return None
        got = self._loaded.get(map_id)
        if got is not None or map_id in self._loading or map_id in self._absent:
            return got
        if not (self.work_for(map_id) / "mesh.pos.f32").exists():
            self._absent.add(map_id)
            return None
        self._loading.add(map_id)

        def load() -> None:
            try:
                self.shared(map_id)
            finally:
                self._loading.discard(map_id)

        Thread(target=load, daemon=True, name=f"navmesh-{map_id}").start()
        return None


NavMeshManager = NavMeshStore
