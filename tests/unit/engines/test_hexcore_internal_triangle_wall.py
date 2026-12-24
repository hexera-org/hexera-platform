"""INT-tmp1 / INT-tmp2: the hex core takes internal flow from a triangle file (its staged wall re-meshed, no CAD), and a
fluid wall of triangles holding several separate passages is meshed passage by passage - a passage no inlet opens into
told and left out while the inlet's passage has an outlet (INS-40), every other one meshed in a case of its own."""
from __future__ import annotations

import json
import math

import numpy as np
import pytest

from meshpipeline.cad.fluid_passages import PASSAGES_READ_FILE, _winding, openings_not_meshed
from meshpipeline.cad.stl_io import read_stl_solids, write_stl_binary
from meshpipeline.engines.bodyfit import triangle_wall as TW

_CORNERS = np.array([[0, 0, 0], [1, 0, 0], [1, 1, 0], [0, 1, 0], [0, 0, 1], [1, 0, 1], [1, 1, 1], [0, 1, 1]], float)
#: the box's six faces (two outward triangles each): -z, +z, -y, +x, +y, -x
_FACES = {"-z": [[0, 2, 1], [0, 3, 2]], "+z": [[4, 5, 6], [4, 6, 7]], "-y": [[0, 1, 5], [0, 5, 4]],
          "+x": [[1, 2, 6], [1, 6, 5]], "+y": [[2, 3, 7], [2, 7, 6]], "-x": [[3, 0, 4], [3, 4, 7]]}


def _box(lo, size, lids: dict[str, str]) -> dict[str, list]:
    """A closed box (metres) as staged patches: {patch: triangles}; `lids` maps a face to an opening's name."""
    V = np.asarray(lo, float) + _CORNERS * np.asarray(size, float)
    out: dict[str, list] = {}
    for face, tris in _FACES.items():
        name = lids.get(face, "wall")
        out.setdefault(name, []).extend(V[t].tolist() for t in tris)
    return out


def _tube(r: float, length: float, n: int = 24, x0: float = 0.0) -> np.ndarray:
    """A closed thin tube (metres) along x: its side and two end discs, outward."""
    a = np.linspace(0.0, 2.0 * math.pi, n, endpoint=False)
    ring = np.stack([np.zeros(n), r * np.cos(a), r * np.sin(a)], axis=1)
    lo, hi = ring + [x0, 0, 0], ring + [x0 + length, 0, 0]
    T = []
    for i in range(n):
        j = (i + 1) % n
        T += [[lo[i], lo[j], hi[j]], [lo[i], hi[j], hi[i]]]
        T += [[[x0, 0, 0], lo[j], lo[i]], [[x0 + length, 0, 0], hi[i], hi[j]]]
    return np.asarray(T, float)


def _staged(ws, *groups: dict[str, list]) -> dict:
    """A staging record (cad/internal_surface.write_staged's shape) of the given passages, patches merged by name."""
    d = ws / "_internal_stls"
    d.mkdir(parents=True, exist_ok=True)
    merged: dict[str, list] = {}
    for g in groups:
        for k, v in g.items():
            merged.setdefault(k, []).extend(v)
    stls = {}
    for k, v in merged.items():
        p = d / f"{k}.stl"
        write_stl_binary(p, [tuple(map(tuple, t)) for t in v])
        stls[k] = str(p)
    openings = {k: {"area": 1.0, "centroid": [0, 0, 0], "normal": [1, 0, 0], "kind": "lid"} for k in merged
                if k != "wall"}
    return {"stls": stls, "openings": openings, "roles": {k: ("inlet" if k == "inlet" else "outlet") for k in openings},
            "wall_name": "wall", "interior_point": [0.5, 0.5, 0.5], "source": "surface",
            "fluid_boundary": str(d / "fluid_boundary.stl")}


def _decl(*names: str) -> list[dict]:
    return [{"name": n, "type": "inlet" if n == "inlet" else "outlet"} for n in names] + [{"name": "wall",
                                                                                           "type": "wall"}]


def test_one_passage_is_meshed_as_staged(tmp_path):
    rec = _staged(tmp_path, _box([0, 0, 0], 1, {"-x": "inlet", "+x": "outlet"}))
    got = TW.split_passages(tmp_path, rec, _decl("inlet", "outlet"))
    assert got["rec"] is rec and not got.get("spaces") and not got.get("refusal")
    assert json.loads((tmp_path / PASSAGES_READ_FILE).read_text())["read"]


def test_a_passage_no_inlet_opens_into_is_a_stop_that_names_its_openings(tmp_path):
    # the inlet's passage holds an outlet too: the other passage (two outlets) is no flow's (INS-40)
    rec = _staged(tmp_path, _box([0, 0, 0], 1, {"-x": "inlet", "+x": "outlet_1"}),
                  _box([3, 0, 0], 1, {"-x": "outlet_2", "+x": "outlet_3"}))
    got = TW.split_passages(tmp_path, rec, _decl("inlet", "outlet_1", "outlet_2", "outlet_3"))
    assert got["openings"] == ["outlet_2", "outlet_3"] and "no inlet opens into" in got["refusal"]
    assert got["rec"] is rec and not (tmp_path / TW.CHECKED_PASSAGES_DIR).exists()


def test_separate_spaces_with_no_way_through_are_each_meshed(tmp_path):
    # the inlet alone in one space, the outlet alone in another: no passage has both, so both are meshed (nothing is
    # thrown away) - each in a case of its own, with a point inside it
    rec = _staged(tmp_path, _box([0, 0, 0], 1, {"-x": "inlet"}), _box([0, 3, 0], [2, 1, 1], {"+x": "outlet"}))
    got = TW.split_passages(tmp_path, rec, _decl("inlet", "outlet"))
    spaces = got["spaces"]
    assert [sorted(s["openings"]) for s in spaces] == [["inlet"], ["outlet"]]
    assert spaces[0]["volume_m3"] == pytest.approx(1.0) and spaces[1]["volume_m3"] == pytest.approx(2.0)
    for s in spaces:
        solids = read_stl_solids(tmp_path / s["stl"])
        T = np.concatenate([np.asarray(v, float).reshape(-1, 3, 3) for v in solids.values()])
        assert set(solids) == {"wall", *s["openings"]}
        assert abs(_winding(T, np.asarray(s["point"]))) == pytest.approx(1.0, abs=1e-6)
    assert set(got["rec"]["openings"]) == {"inlet", "outlet"} and not openings_not_meshed(tmp_path)


def test_an_opening_into_a_pocket_is_a_stop_that_names_it(tmp_path):
    # outlet_2 sits on a closed cup 0.1% the passage's size (a mouth the wrap sealed off)
    rec = _staged(tmp_path, _box([0, 0, 0], 1, {"-x": "inlet", "+x": "outlet_1"}),
                  _box([3, 0, 0], 0.1, {"+x": "outlet_2"}))
    got = TW.split_passages(tmp_path, rec, _decl("inlet", "outlet_1", "outlet_2"))
    assert got["openings"] == ["outlet_2"] and "a closed pocket 0.1% the size of the passage" in got["refusal"]


def test_an_opening_into_a_pocket_still_stops_a_wall_with_no_flow_left(tmp_path):
    # the inlet itself opens into the pocket: no meshed passage holds an inlet and an outlet - the shared words stand
    rec = _staged(tmp_path, _box([0, 0, 0], 1, {"-x": "outlet_1", "+x": "outlet_2"}),
                  _box([3, 0, 0], 0.1, {"+x": "inlet"}))
    got = TW.split_passages(tmp_path, rec, _decl("inlet", "outlet_1", "outlet_2"))
    assert "inlet" in got["refusal"] and "pocket" in got["refusal"]
    assert not openings_not_meshed(tmp_path)


def test_a_mouth_sealed_into_a_thin_pocket_inside_the_passage_is_a_stop_that_names_it(tmp_path):
    # INT-tmp4: outlet_2 lies on a thin closed slab nested in the passage, wound as fluid (the wrap sealed that mouth off)
    rec = _staged(tmp_path, _box([0, 0, 0], 1, {"-x": "inlet", "+x": "outlet_1"}),
                  _box([0.2, 0.2, 0.2], [0.5, 0.5, 0.005], {"+z": "outlet_2"}))
    got = TW.split_passages(tmp_path, rec, _decl("inlet", "outlet_1", "outlet_2"))
    assert got["openings"] == ["outlet_2"] and "closed off from the passage behind it" in got["refusal"]


def test_a_solid_island_inside_the_passage_is_kept(tmp_path):
    # a closed piece wound the other way is a solid inside the fluid (a baffle), not a pocket: nothing is left out
    island = {"wall": [t[::-1] for t in _box([0.2, 0.2, 0.2], [0.5, 0.5, 0.005], {})["wall"]]}
    rec = _staged(tmp_path, _box([0, 0, 0], 1, {"-x": "inlet", "+x": "outlet_1"}), island)
    got = TW.split_passages(tmp_path, rec, _decl("inlet", "outlet_1"))
    assert got["rec"] is rec and not got.get("refusal")


def test_a_point_inside_a_thin_tube():
    T = _tube(0.001, 0.2)
    p = TW.point_inside(T)
    assert p is not None and abs(_winding(T, np.asarray(p))) == pytest.approx(1.0, abs=1e-6)
    assert math.hypot(p[1], p[2]) < 0.001


def test_the_staged_fluid_of_a_triangle_file_has_its_volume(tmp_path):
    from meshpipeline.cad.stl_io import _write_solid
    g = _box([0, 0, 0], [0.1, 0.2, 0.3], {"-x": "inlet", "+x": "outlet"})
    fb = tmp_path / "fluid_boundary.stl"
    with open(fb, "w", encoding="utf-8") as fh:
        for k, v in g.items():
            _write_solid(fh, k, [tuple(map(tuple, t)) for t in v])
    fl = TW.staged_fluid(tmp_path)
    assert fl["ok"] and fl["triangle_wall"] and fl["volume_m3"] == pytest.approx(0.006, rel=1e-6)


def test_hex_core_takes_a_triangle_file_for_internal_flow():
    from meshpipeline.engines.bodyfit.spec import SPEC
    assert SPEC.input_contract.internal_from_surface is True
    assert "surface" in (SPEC.forms_for("internal") or ())


def _cube_skin(s: float, n: int) -> np.ndarray:
    """A cube of side `s` (mm) as n x n squares a face, two triangles each, outward: (k, 3, 3)."""
    g = np.linspace(0.0, s, n + 1)
    T = []
    for k in range(3):
        a, b = (k + 1) % 3, (k + 2) % 3
        for side in (0.0, s):
            for i in range(n):
                for j in range(n):
                    q = []
                    for u, v in ((g[i], g[j]), (g[i + 1], g[j]), (g[i + 1], g[j + 1]), (g[i], g[j + 1])):
                        p = [0.0, 0.0, 0.0]
                        p[k], p[a], p[b] = side, u, v
                        q.append(p)
                    t1, t2 = [q[0], q[1], q[2]], [q[0], q[2], q[3]]
                    if side == 0.0:
                        t1, t2 = t1[::-1], t2[::-1]
                    T += [t1, t2]
    return np.asarray(T, float)


def test_a_remeshed_wall_is_put_back_on_the_staged_triangles():
    # INT-tmp40: mmgs lays its points on a smooth surface through the staged points and bends big flat facets between
    # their corners (a part of drafted flat faces: 17% of the wall more than a quarter cell off the CAD, all of it in
    # the middle of flat faces). The remeshed wall is put back on the staged triangles, its triangles untouched
    from meshpipeline.cad.alpha_wrap.mesh_ops import weld
    from meshpipeline.engines.bodyfit import internal_mesh as IM
    s, n = 10.0, 10
    V, F = weld(_cube_skin(s, 1), tol=1e-9)                 # the staged wall: two triangles a face
    W, WF = weld(_cube_skin(s, n), tol=1e-9)                # the remeshed wall, one cell = s / n
    # bent outward by up to a fifth of a cell between the cube's edges (nothing moves on an edge)
    out = W.copy()
    for k in range(3):
        on = np.isclose(W[:, k], 0.0) | np.isclose(W[:, k], s)
        u, v = W[:, (k + 1) % 3], W[:, (k + 2) % 3]
        bump = 0.2 * (s / n) * np.sin(math.pi * u / s) * np.sin(math.pi * v / s)
        out[on, k] += np.where(np.isclose(W[on, k], s), 1.0, -1.0) * bump[on]
    off = np.abs(out - np.clip(out, 0.0, s)).max(axis=1)
    assert off.max() > 0.15 * s / n
    got, rec = IM.put_back(out, WF, V, F, IM.PUT_BACK_REACH_CELLS * s / n)
    assert rec["rule"] == IM.PUT_BACK_RULE
    assert rec["moved_share"] > 0.6 and rec["crossing_rounds"][-1] == 0
    back = np.abs(got - np.clip(got, 0.0, s)).max(axis=1)
    assert back.max() < 1e-9                                 # every point on the cube again
    assert got.shape == out.shape
