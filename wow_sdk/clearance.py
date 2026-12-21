"""Edge classification (wall vs drop) and distance rasters for navmeshes.

Loading cached `clearance.npz` requires only numpy; `cv2` is imported lazily only inside
`_distance()` and `terrain_low()` when building clearance rasters from raw mesh/geometry.
"""

from __future__ import annotations

import math
from collections.abc import Iterator
from pathlib import Path
from typing import Any

import numpy as np

from .types import Point

CELL_YD, DROP_YD, PROBE_FROM_YD, PROBE_YD = 0.5, 3.0, 2.0, 30.0
PROBE_STEP_YD, FAR_YD, STEP_YD = 1.0, 60.0, 2.0

CACHE_KEY = f"1 cell={CELL_YD} drop={DROP_YD} probe={PROBE_FROM_YD}-{PROBE_YD}/{PROBE_STEP_YD} far={FAR_YD}"
CHUNK_PTS = 1_000_000


class Clearance:
    """Classified boundary edges and drop/wall distance rasters for one navmesh."""

    FIELDS = ("a", "b", "h", "out", "origin", "top", "drop", "depth", "d_drop", "d_wall")

    a: np.ndarray
    b: np.ndarray
    h: np.ndarray
    out: np.ndarray
    origin: np.ndarray
    top: np.ndarray
    drop: np.ndarray
    depth: np.ndarray
    d_drop: np.ndarray
    d_wall: np.ndarray
    shape: tuple[int, int]

    def __init__(
        self, xy: np.ndarray, h: np.ndarray, tris: np.ndarray,
        nbr: list[list[tuple[int, int, int]]], geom: tuple[np.ndarray, np.ndarray] | None = None,
    ) -> None:
        ea, eb, eo = boundary_edges(tris, nbr)
        self.a, self.b = xy[ea], xy[eb]
        self.h = (h[ea] + h[eb]) / 2
        mid = (self.a + self.b) / 2
        cen = xy[tris[eo]].mean(axis=1)
        d = self.b - self.a
        nrm = np.stack([-d[:, 1], d[:, 0]], 1)
        nrm /= np.maximum(np.linalg.norm(nrm, axis=1, keepdims=True), 1e-9)
        flip = ((mid - cen) * nrm).sum(1) < 0
        nrm[flip] *= -1
        self.out = nrm
        lo = xy.min(0) - PROBE_YD - 2
        hi = xy.max(0) + PROBE_YD + 2
        self.origin = lo
        self.shape = (math.ceil((hi[0] - lo[0]) / CELL_YD), math.ceil((hi[1] - lo[1]) / CELL_YD))
        top = mesh_top(xy, h, tris, self.origin, self.shape)
        self.top = top
        ground = None if geom is None else terrain_low(geom[0], geom[1], self.origin, self.shape)
        self.drop, self.depth = self._classify(mid, top, ground)
        self.d_drop = self._distance(self.drop)
        self.d_wall = self._distance(~self.drop)

    def save(self, f: Path) -> None:
        """Save clearance arrays and metadata to a compressed `.npz` file at `f`."""
        payload: dict[str, Any] = {k: getattr(self, k) for k in self.FIELDS}
        np.savez_compressed(f, version=np.array(CACHE_KEY), shape=np.array(self.shape), **payload)

    @classmethod
    def restore(cls, f: Path) -> Clearance | None:
        """Load cached Clearance from `f`, or None when missing/incompatible."""
        try:
            with np.load(f) as z:
                if str(z["version"]) != CACHE_KEY:
                    return None
                c = cls.__new__(cls)
                for k in cls.FIELDS:
                    setattr(c, k, z[k])
                c.shape = (int(z["shape"][0]), int(z["shape"][1]))
                return c
        except (OSError, KeyError, ValueError):
            return None

    def _cell(self, p: np.ndarray) -> tuple[np.ndarray, np.ndarray, np.ndarray]:
        i = np.floor((p[..., 0] - self.origin[0]) / CELL_YD).astype(np.int64)
        j = np.floor((p[..., 1] - self.origin[1]) / CELL_YD).astype(np.int64)
        ok = (i >= 0) & (i < self.shape[0]) & (j >= 0) & (j < self.shape[1])
        return np.clip(i, 0, self.shape[0] - 1), np.clip(j, 0, self.shape[1] - 1), ok

    def _classify(
        self, mid: np.ndarray, top: np.ndarray, ground: np.ndarray | None,
    ) -> tuple[np.ndarray, np.ndarray]:
        ts = np.arange(PROBE_FROM_YD, PROBE_YD + 1e-9, PROBE_STEP_YD)
        probes = mid[:, None, :] + self.out[:, None, :] * ts[None, :, None]
        i, j, ok = self._cell(probes)
        hs = np.where(ok, top[i, j], np.nan)
        found = np.isfinite(hs)
        anyf = found.any(1)
        first = np.argmax(found, axis=1)
        h_first = hs[np.arange(len(mid)), first]
        depth = np.where(anyf, self.h - h_first, np.inf)
        drop = depth >= DROP_YD
        if ground is not None:
            near = mid + self.out * (PROBE_FROM_YD + 1.0)
            gi, gj, gok = self._cell(near)
            g = np.where(gok, ground[gi, gj], np.nan)
            rising = np.isfinite(g) & (g > self.h + 1.0)
            drop = np.where(anyf, drop, ~rising)
        return drop, depth

    def _distance(self, which: np.ndarray) -> np.ndarray:
        """Yards from every cell to the nearest selected edge (capped at FAR_YD)."""
        import cv2

        img = np.full(self.shape, 255, np.uint8)
        a = (self.a[which] - self.origin) / CELL_YD
        b = (self.b[which] - self.origin) / CELL_YD
        for (ai, aj), (bi, bj) in zip(a, b, strict=True):
            cv2.line(img, (int(aj), int(ai)), (int(bj), int(bi)), (0,), 1)
        d = cv2.distanceTransform(img, cv2.DIST_L2, 5) * CELL_YD
        return np.minimum(d, FAR_YD).astype(np.float32)

    def at(self, p: Point) -> tuple[float, float]:
        """Return (yards to nearest drop edge, yards to nearest wall edge) at `p`."""
        i = int((p[0] - self.origin[0]) // CELL_YD)
        j = int((p[1] - self.origin[1]) // CELL_YD)
        if not (0 <= i < self.shape[0] and 0 <= j < self.shape[1]):
            return 0.0, 0.0
        return float(self.d_drop[i, j]), float(self.d_wall[i, j])

    def room(
        self, p: Point, way: Point, most: float, margin: float, wall: float = 0.0, slack: float = 0.0,
    ) -> float:
        """How far along unit direction `way` from `p` (up to `most` yd) stays clear on the mesh."""
        ts = np.arange(0.0, most + 1e-9, CELL_YD / 2)
        pts = np.asarray(p)[None, :] + np.asarray(way)[None, :] * ts[:, None]
        i, j, ok = self._cell(pts)
        hs = np.where(ok, self.top[i, j], np.nan)
        on = ok & np.isfinite(hs)
        s = 0
        if not on[0]:
            near = np.flatnonzero(on & (ts <= slack))
            if not len(near):
                return 0.0
            s = int(near[0])
        d0 = float(self.d_drop[i[s], j[s]])
        need = margin if d0 >= margin else max(CELL_YD, d0 - CELL_YD)
        good = on & (self.d_drop[i, j] >= need)
        if wall > 0.0:
            w0 = float(self.d_wall[i[s], j[s]])
            good &= self.d_wall[i, j] >= (wall if w0 >= wall else max(0.0, w0 - CELL_YD))
        steps = np.abs(np.diff(hs, prepend=hs[s]))
        good &= ~(steps > STEP_YD)
        good[:s] = True
        bad = np.flatnonzero(~good)
        if len(bad) == 0:
            return float(most)
        return float(ts[bad[0] - 1]) if bad[0] > 0 else 0.0

    def drop_at(self, pts: np.ndarray) -> np.ndarray:
        """Vectorized distance in yards to nearest drop edge for `(..., 2)` world points (`0.0` out of bounds)."""
        i, j, ok = self._cell(pts)
        return np.where(ok, self.d_drop[i, j], 0.0)

    def wall_at(self, pts: np.ndarray) -> np.ndarray:
        """Vectorized distance in yards to nearest wall edge for `(..., 2)` world points (`0.0` out of bounds)."""
        i, j, ok = self._cell(pts)
        return np.where(ok, self.d_wall[i, j], 0.0)


def boundary_edges(tris: np.ndarray, nbr: list[list[tuple[int, int, int]]]) -> tuple[np.ndarray, ...]:
    ea, eb, eo = [], [], []
    for k, (v0, v1, v2) in enumerate(tris.tolist()):
        shared = {(min(x, y), max(x, y)) for _, x, y in nbr[k]}
        for x, y in ((v0, v1), (v1, v2), (v2, v0)):
            if (min(x, y), max(x, y)) not in shared:
                ea.append(x)
                eb.append(y)
                eo.append(k)
    return np.asarray(ea, np.int64), np.asarray(eb, np.int64), np.asarray(eo, np.int64)


def _samples(p: np.ndarray, tris: np.ndarray, step: float) -> Iterator[np.ndarray]:
    t = p[tris]
    longest = np.max(np.linalg.norm(t[:, [1, 2, 0], :2] - t[:, :, :2], axis=2), axis=1)
    k = np.clip(np.ceil(longest / step), 1, 64).astype(np.int64)
    for kk in np.unique(k):
        sel = np.flatnonzero(k == kk)
        u, v = np.meshgrid(np.arange(kk + 1), np.arange(kk + 1), indexing="ij")
        keep = (u + v) <= kk
        u, v = u[keep] / kk, v[keep] / kk
        w0 = 1 - u - v
        per = max(1, CHUNK_PTS // len(u))
        for s0 in range(0, len(sel), per):
            ts = t[sel[s0 : s0 + per]]
            pts = (w0[None, :, None] * ts[:, None, 0] + u[None, :, None] * ts[:, None, 1]
                   + v[None, :, None] * ts[:, None, 2])
            yield pts.reshape(-1, 3)


def _rasterise(
    chunks: Iterator[np.ndarray], origin: np.ndarray, shape: tuple[int, int], fill: float, ufunc: np.ufunc,
) -> np.ndarray:
    out = np.full(shape, fill, np.float32)
    for pts in chunks:
        i = np.floor((pts[:, 0] - origin[0]) / CELL_YD).astype(np.int64)
        j = np.floor((pts[:, 1] - origin[1]) / CELL_YD).astype(np.int64)
        ok = (i >= 0) & (i < shape[0]) & (j >= 0) & (j < shape[1])
        ufunc.at(out, (i[ok], j[ok]), pts[ok, 2].astype(np.float32))
    return out


def mesh_top(
    xy: np.ndarray, h: np.ndarray, tris: np.ndarray, origin: np.ndarray, shape: tuple[int, int],
) -> np.ndarray:
    top = _rasterise(_samples(np.column_stack([xy, h]), tris, CELL_YD), origin, shape, -np.inf, np.maximum)
    top[np.isneginf(top)] = np.nan
    return top


def terrain_low(pos: np.ndarray, tris: np.ndarray, origin: np.ndarray, shape: tuple[int, int]) -> np.ndarray:
    import cv2

    low = _rasterise(_samples(pos, tris, 2.0), origin, shape, np.inf, np.minimum)
    low = np.asarray(cv2.erode(low, np.ones((5, 5), np.uint8)), np.float32)
    low[np.isposinf(low)] = np.nan
    return low


def load_geom(work: Path) -> tuple[np.ndarray, np.ndarray] | None:
    pos_f, idx_f = work / "geom.pos.f32", work / "geom.idx.u32"
    if not (pos_f.exists() and idx_f.exists()):
        return None
    pos = np.fromfile(pos_f, "<f4").reshape(-1, 3)
    idx = np.fromfile(idx_f, "<u4").reshape(-1, 3).astype(np.int64)
    return np.column_stack([pos[:, 2], pos[:, 0], pos[:, 1]]).astype(np.float64), idx
