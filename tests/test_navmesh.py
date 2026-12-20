"""Tests for wow_sdk.clearance and wow_sdk.navmesh (M3), asserting zero runtime cv2."""

from __future__ import annotations

import math
import sys
import time
from pathlib import Path

import numpy as np

from wow_sdk.clearance import CACHE_KEY, CELL_YD, FAR_YD, PROBE_YD, Clearance, boundary_edges, mesh_top
from wow_sdk.navmesh import NavMesh, NavMeshStore, Roads, Route, densify, funnel, length, merge


def _build_u_corridor_files(work: Path, *, with_roads: bool = True) -> NavMesh:
    """Create a synthetic U-shaped corridor mesh + pure-numpy clearance.npz on disk (no cv2)."""
    work.mkdir(parents=True, exist_ok=True)
    # Build a 3x3 grid of 20x20 yd squares (60x60 yd), omitting bottom-center & center squares:
    # Walkable cells (row r in 0..2 for n=[0,20,40,60], col c in 0..2 for w=[0,20,40,60]):
    # (0,0), (1,0), (2,0), (2,1), (2,2), (1,2), (0,2)
    walkable = {(0, 0), (1, 0), (2, 0), (2, 1), (2, 2), (1, 2), (0, 2)}
    pts_nw: list[tuple[float, float]] = []
    idx_map: dict[tuple[int, int], int] = {}
    for r in range(4):
        for c in range(4):
            idx_map[(r, c)] = len(pts_nw)
            pts_nw.append((r * 20.0, c * 20.0))
    tris_list: list[tuple[int, int, int]] = []
    for r, c in sorted(walkable):
        v00 = idx_map[(r, c)]
        v10 = idx_map[(r + 1, c)]
        v11 = idx_map[(r + 1, c + 1)]
        v01 = idx_map[(r, c + 1)]
        tris_list.append((v00, v10, v11))
        tris_list.append((v00, v11, v01))

    xy = np.asarray(pts_nw, dtype=np.float64)
    h = np.zeros(len(xy), dtype=np.float64)
    tris = np.asarray(tris_list, dtype=np.int64)

    # Export Recast-frame mesh.pos.f32 (w, height, n) and mesh.idx.u32
    recast_pos = np.column_stack([xy[:, 1], h, xy[:, 0]]).astype("<f4")
    recast_pos.tofile(work / "mesh.pos.f32")
    tris.astype("<u4").tofile(work / "mesh.idx.u32")

    # Compute adjacency & pure-numpy Clearance cache (zero cv2!)
    tmp_clear = Clearance.__new__(Clearance)
    lo = xy.min(0) - PROBE_YD - 2.0
    hi = xy.max(0) + PROBE_YD + 2.0
    shape = (math.ceil((hi[0] - lo[0]) / CELL_YD), math.ceil((hi[1] - lo[1]) / CELL_YD))

    # Build neighbour table via NavMesh.__init__ after supplying a prebuilt Clearance
    nv = len(xy)
    e = np.concatenate([tris[:, [0, 1]], tris[:, [1, 2]], tris[:, [2, 0]]])
    owner = np.tile(np.arange(len(tris)), 3)
    lo_e, hi_e = e.min(1), e.max(1)
    key = lo_e * nv + hi_e
    order = np.argsort(key, kind="stable")
    ks, os_, los, his = key[order], owner[order], lo_e[order], hi_e[order]
    nbr: list[list[tuple[int, int, int]]] = [[] for _ in range(len(tris))]
    for k in np.flatnonzero(ks[1:] == ks[:-1]):
        a, b = int(os_[k]), int(os_[k + 1])
        if a != b:
            va, vb = int(los[k]), int(his[k])
            nbr[a].append((b, va, vb))
            nbr[b].append((a, va, vb))

    ea, eb, eo = boundary_edges(tris, nbr)
    ea_xy, eb_xy = xy[ea], xy[eb]
    mid = (ea_xy + eb_xy) / 2
    cen = xy[tris[eo]].mean(axis=1)
    d = eb_xy - ea_xy
    nrm = np.stack([-d[:, 1], d[:, 0]], 1)
    nrm /= np.maximum(np.linalg.norm(nrm, axis=1, keepdims=True), 1e-9)
    nrm[((mid - cen) * nrm).sum(1) < 0] *= -1

    top = mesh_top(xy, h, tris, lo, shape)
    drop = np.ones(len(ea), dtype=bool)  # treat all outer edges as drops
    depth = np.full(len(ea), np.inf, dtype=np.float64)

    # Pure-numpy exact distance raster to drop segments
    ii = np.arange(shape[0], dtype=np.float32) * CELL_YD + lo[0] + CELL_YD * 0.5
    jj = np.arange(shape[1], dtype=np.float32) * CELL_YD + lo[1] + CELL_YD * 0.5
    gn, gw = np.meshgrid(ii, jj, indexing="ij")
    d_drop = np.full(shape, FAR_YD, dtype=np.float32)
    for (an, aw), (bn, bw) in zip(ea_xy, eb_xy, strict=True):
        en, ew = bn - an, bw - aw
        ll = en * en + ew * ew
        t = np.clip(((gn - an) * en + (gw - aw) * ew) / max(ll, 1e-9), 0.0, 1.0)
        dist = np.hypot(gn - (an + t * en), gw - (aw + t * ew))
        d_drop = np.minimum(d_drop, dist.astype(np.float32))
    d_wall = np.full(shape, FAR_YD, dtype=np.float32)

    tmp_clear.a = ea_xy
    tmp_clear.b = eb_xy
    tmp_clear.h = np.zeros(len(ea), dtype=np.float64)
    tmp_clear.out = nrm
    tmp_clear.origin = lo
    tmp_clear.top = top
    tmp_clear.drop = drop
    tmp_clear.depth = depth
    tmp_clear.d_drop = d_drop
    tmp_clear.d_wall = d_wall
    tmp_clear.shape = shape
    tmp_clear.save(work / "clearance.npz")

    if with_roads:
        # Road along the U-corridor centerlines (w=10, n=50, w=50)
        road_mask = np.zeros((60, 60), dtype=np.uint8)
        road_mask[0:55, 45:55] = 255
        road_mask[0:55, 5:15] = 255
        road_mask[5:15, 5:55] = 255
        np.savez_compressed(
            work / "roads.npz",
            mask=road_mask,
            n_max=np.array(60.0),
            w_max=np.array(60.0),
            step=np.array(1.0),
        )

    return NavMesh.load(work)


def test_clearance_cache_round_trip_no_cv2(tmp_path: Path) -> None:
    assert "cv2" not in sys.modules
    work = tmp_path / "1433"
    mesh = _build_u_corridor_files(work)
    assert "cv2" not in sys.modules

    restored = Clearance.restore(work / "clearance.npz")
    assert restored is not None
    assert restored.shape == mesh.clear.shape
    dd, dw = restored.at((10.0, 10.0))
    assert dd >= 9.0
    assert dw == FAR_YD

    # Incompatible cache key returns None
    bad_cache = work / "bad_clearance.npz"
    payload = {k: getattr(restored, k) for k in Clearance.FIELDS}
    np.savez_compressed(bad_cache, version=np.array("stale-version"), shape=np.array(restored.shape), **payload)
    assert Clearance.restore(bad_cache) is None
    assert CACHE_KEY.startswith("1 ")
    assert "cv2" not in sys.modules


def test_navmesh_route_funnel_clear_line_and_back_on(tmp_path: Path) -> None:
    work = tmp_path / "1433"
    mesh = _build_u_corridor_files(work)

    # Route around U-corridor from left leg (10, 10) to right leg (10, 50)
    got = mesh.route((10.0, 10.0), (10.0, 50.0))
    assert isinstance(got, Route)
    assert got.snapped_yd == 0.0
    assert got.length_yd > 80.0  # straight line would be 40 yd across canyon
    assert len(got.corners) >= 4
    assert got.drop_yd >= 3.0
    assert len(got.points) >= len(got.corners)

    # clear_line: straight across canyon is False; along left leg is True
    assert mesh.clear_line((10.0, 10.0), (10.0, 50.0)) is False
    assert mesh.clear_line((10.0, 10.0), (50.0, 10.0)) is True

    # room along open corridor
    assert mesh.room((10.0, 10.0), (1.0, 0.0), 35.0) >= 34.5

    # back_on: on-mesh returns None; 2 yd outside left edge (w=-2) steps 1 yd inside (w=1)
    assert mesh.back_on((10.0, 10.0)) is None
    back = mesh.back_on((10.0, -2.0))
    assert back is not None
    assert abs(back[0] - 10.0) < 0.1
    assert abs(back[1] - 1.0) < 0.1

    # floors & snap
    assert mesh.floors((10.0, 10.0)) == [0.0]
    snapped = mesh.snap((10.0, 10.0))
    assert snapped is not None and snapped[1] == 0.0

    # Roads check
    assert isinstance(mesh.roads, Roads)
    assert mesh.roads.on_line((10.0, 10.0), (50.0, 10.0)) is True
    assert mesh.roads.on_line((10.0, 10.0), (10.0, 50.0)) is False

    # Pure geometry helpers
    pulled = funnel((0.0, 0.0), (10.0, 10.0), [((0.0, 6.0), (6.0, 0.0))])
    assert pulled[0] == (0.0, 0.0) and pulled[-1] == (10.0, 10.0)
    merged = merge([(0.0, 0.0), (5.0, 0.0), (5.5, 0.0), (10.0, 0.0)], 1.5)
    assert len(merged) == 2
    dense = densify([(0.0, 0.0), (25.0, 0.0)], step=10.0)
    assert len(dense) == 4
    assert length(dense) == 25.0
    assert "cv2" not in sys.modules


def test_navmesh_store_parameterized_and_async(tmp_path: Path) -> None:
    _build_u_corridor_files(tmp_path / "1433", with_roads=False)
    store = NavMeshStore(tmp_path)
    assert store.built() == [1433]
    assert isinstance(store.shared(9999), str)

    # Non-blocking background load via walking()
    assert store.walking(9999) is None
    assert store.walking(1433) is None or isinstance(store.walking(1433), NavMesh)
    deadline = time.monotonic() + 2.0
    loaded = None
    while time.monotonic() < deadline:
        loaded = store.walking(1433)
        if loaded is not None:
            break
        time.sleep(0.01)
    assert isinstance(loaded, NavMesh)
    assert store.loading(1433) is False
    assert isinstance(store.shared(1433), NavMesh)
    assert "cv2" not in sys.modules
