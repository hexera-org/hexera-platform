"""Each wall of a flow mesh by its layers: three shares that add up to all of it, with the places (engines/layer_walls)."""
from __future__ import annotations

import json
from pathlib import Path

import numpy as np

from meshpipeline.engineer.routes import built_sizes as BS
from meshpipeline.engines import layer_walls as LW


def _wall(area, full, fewer, none, fewer_at=(), none_at=(), run_out=0.0):
    return {"area_m2": area, "area_with_full_layers": full, "area_with_fewer_layers": fewer, "area_without_layers": none,
            "area_run_out": run_out, "fewer_at": list(fewer_at), "none_at": list(none_at)}


def _place(share, at, layers):
    return {"faces": 9, "area_share": share, "at_m": list(at), "layers": layers}


#: a made-up part on the ground
PER = {"body": _wall(0.02, 0.964, 0.0, 0.036, none_at=[_place(0.03, (0.03, 0.02, 0.001), [0, 0]), _place(0.006, (0.041, 0.025, 0.0005), [0, 0])]),
       "ground": _wall(1.5, 0.0, 0.0, 1.0, none_at=[_place(1.0, (0.4, 0.0, 0.0), [0, 0])])}


def test_opus_reads_where_the_wall_has_no_layer_and_that_the_ground_has_none():
    """It was told "100% of the wall has a layer" beside "96.4% has every layer", and nothing of the ground; it told the user
    that every part of the wall has at least one layer."""
    q = {LW.KEY: LW.of(PER), "layer_first_layer_m": 4e-5}
    got = BS.layers(q, {"wall_name": "body", "first_m": 4e-5, "layers": 12}, None)
    assert "wall_with_a_layer_pct" not in got
    shares = [got[f"wall_with_{k}_pct"] for k in ("every_layer", "fewer_layers", "no_layer")]
    assert shares == [96.4, 0.0, 3.6] and round(sum(shares), 2) == 100.0
    assert [p["at_mm"] for p in got["no_layer_at"]] == [[30.0, 20.0, 1.0], [41.0, 25.0, 0.5]] and "fewer_layers_at" not in got
    assert got["other_walls"] == {"ground": {"wall_with_every_layer_pct": 0.0, "wall_with_fewer_layers_pct": 0.0, "wall_with_no_layer_pct": 100.0}}
    said = BS.layer_words(got, 12)
    assert "all 12 layers on 96.4% of the wall; none on 3.6% (near (30, 20, 1) mm" in said and "no layers on the ground" in said


def test_the_wall_where_a_stack_runs_out_is_told_apart_from_bare_wall():
    # a propeller, 22 Dec: the same report said "at least one layer on 99.68%" and "4% of the wall has none"
    walls = LW.of({"hub": _wall(1.0, 1.0, 0.0, 0.0), "blade": _wall(3.0, 0.95, 0.0, 0.05, run_out=0.046)})
    both = LW.together(walls.values())
    assert (both["none_pct"], both["runs_out_pct"]) == (3.75, 3.45)
    got = BS.layers({LW.KEY: {"part": both}}, {"wall_name": "part", "layers": 15}, None)
    assert got["no_layer_where_a_stack_runs_out_pct"] == 3.45
    assert "none on 3.75%, on 3.45% of the wall because the stack beside it runs out to nothing there" in BS.layer_words(got, 15)
    assert "runs out" not in BS.layer_words(BS.layers({LW.KEY: walls}, {"wall_name": "hub", "layers": 15}, None), 15)


def test_every_hex_core_run_counts_its_layers_with_the_one_call(tmp_path):
    # the inside runs and the rework called it the way it was called before, and nothing but a real build came by there
    import ast
    import inspect

    from meshpipeline.engines.bodyfit import internal_run, local_rework, runner
    args = len(inspect.signature(runner._census).parameters)
    for mod in (runner, internal_run, local_rework):
        calls = [c for c in ast.walk(ast.parse(Path(mod.__file__).read_text())) if isinstance(c, ast.Call)
                 and getattr(c.func, "attr", getattr(c.func, "id", "")) == "_census"]
        assert calls and all(len(c.args) + len(c.keywords) == args for c in calls), mod.__name__


def test_a_section_changed_in_place_is_counted_again(tmp_path, monkeypatch):
    # (its layers were counted behind a guard that only writes a log line: a name taken away there would lose them unseen)
    from tests.unit.engines.test_layer_census import CAPPED, _cfmesh

    from meshpipeline.engines.cfmesh import native as N
    _cfmesh(tmp_path, [*CAPPED, 0.29, 0.75, 0.8], 5)
    monkeypatch.setattr(N.FLAT, "run", lambda ws, **_k: (["changed"], {"cells": 63}))
    monkeypatch.setattr(N, "export_volume_vtk", lambda ws, **_k: None)
    q = N._places_changed(tmp_path, "")["quality"]
    assert (q["cells"], q["layers_requested"], q["layer_area_full_pct"]) == (63, 5, 100.0) and q[LW.KEY]["wall"]["every_pct"] == 100.0


def test_a_stack_that_comes_down_to_nothing_is_told_once(tmp_path):
    rec = {"first_short": {"asked_mm": 0.04, "wall_share": 0.034, "by": [
        {"why": "bare", "wall_share": 0.024, "first_mm": 0.018, "least_mm": 0.009, "at_mm": [0, 9.5, 0.45]},
        {"why": "facing", "wall_share": 0.01, "first_mm": 0.02, "least_mm": 0.01, "at_mm": [1, 2, 3]}]}}
    (tmp_path / "bodyfit_P.json").write_text(json.dumps(rec))
    q = {"bodyfit": {"route": "P"}}
    got = BS.thinner_first(tmp_path, q, None)
    assert got["wall_pct"] == 1.0 and len(got["by"]) == 1
    rec["first_short"]["by"].pop()
    (tmp_path / "bodyfit_P.json").write_text(json.dumps(rec))
    assert BS.thinner_first(tmp_path, q, None) is None


def test_a_stack_built_short_is_said_with_what_is_there_and_faces_given_layers_as_themselves(tmp_path):
    """Snappy leaves layers out where they do not fit: its row is not done, and says what stands on the wall."""
    q = {LW.KEY: LW.of({"body": _wall(1.0, 0.889, 0.0543, 0.0567, fewer_at=[_place(0.0172, (5e-3, 0, 0), [1, 2])])}), "layer_first_layer_m": 2e-4}
    row = {"id": "L", "op": "layers", "done": False, "built": {"layers": 2.7}, "note": "3 layers on the wall"}
    refused = {"id": "M", "op": "layers", "done": False, "note": "not applied"}
    BS.onto({}, [row, refused], case=tmp_path, q=q, plan={"wall_name": "body", "layers": 3}, controls=[], scene_npz=None)
    assert "all 3 layers on 88.9% of the wall; fewer on 5.43% (near (5, 0, 0) mm); none on 5.67%" in row["note"] and refused["note"] == "not applied"
    q["layer_group_walls"] = LW.of({"on": _wall(0.1, 1.0, 0.0, 0.0)})["on"]
    got = BS.cover(q, "body", None)
    assert got["shares_of"] == "the faces that were given layers" and got["wall_with_every_layer_pct"] == 100.0


def test_several_patches_are_one_wall_by_their_areas():
    a, b = LW.of({"a": _wall(3.0, 1.0, 0.0, 0.0), "b": _wall(1.0, 0.0, 0.6, 0.4, fewer_at=[_place(0.6, (1, 0, 0), [2, 4])],
                                                             none_at=[_place(0.4, (2, 0, 0), [0, 0])])}).values()
    got = LW.together([a, b])
    assert (got["every_pct"], got["fewer_pct"], got["none_pct"]) == (75.0, 15.0, 10.0)
    assert got["fewer_at"] == [{"at_m": [1, 0, 0], "wall_pct": 15.0, "layers": [2, 4]}]
    assert LW.together([]) == {} and LW.together([a]) == a


def _two_walls(case: Path, layered: float) -> None:
    """A box of cells over a floor: `body` for x < layered with three thin cells standing on it, `ground` beside it with
    one thick cell."""
    nx, ny = 10, 4
    z = [0.0, 0.1, 0.22, 0.364, 2.0]
    P, faces, owner, neigh, bnd = [], [], [], [], {}
    split = int(nx * layered)
    num: dict = {}

    def node(i, j, k):
        return num.setdefault((i, j, k), len(num))
    cells = [(i, j, k) for i in range(nx) for j in range(ny) for k in range(4) if i < split or k == 3]
    cid = {c: n for n, c in enumerate(cells)}
    low = lambda i, k: 0 if i >= split else k          # noqa: E731
    inner, body, ground, rest = [], [], [], []
    for (i, j, k), c in cid.items():
        k0, k1 = low(i, k), k + 1
        floor = [node(i, j, k0), node(i, j + 1, k0), node(i + 1, j + 1, k0), node(i + 1, j, k0)]
        top = [node(i, j, k1), node(i + 1, j, k1), node(i + 1, j + 1, k1), node(i, j + 1, k1)]
        (inner.append((top, c, cid[(i, j, k + 1)])) if (i, j, k + 1) in cid else rest.append((top, c)))
        if (i, j, k - 1) not in cid:
            (body if i < split else ground).append((floor, c))
        for di, dj, a, b in ((1, 0, (i + 1, j), (i + 1, j + 1)), (0, 1, (i + 1, j + 1), (i, j + 1)), (-1, 0, (i, j + 1), (i, j)),
                             (0, -1, (i, j), (i + 1, j))):
            side = [node(*a, k0), node(*b, k0), node(*b, k1), node(*a, k1)]
            o = (i + di, j + dj, k)
            if o in cid and low(o[0], k) == k0:
                if cid[o] > c:
                    inner.append((side, c, cid[o]))
            else:
                rest.append((side, c))
    inner.sort(key=lambda f: (f[1], f[2]))
    for f, o, n in inner:
        faces.append(f), owner.append(o), neigh.append(n)
    for name, rows in (("body", body), ("ground", ground), ("far", rest)):
        bnd[name] = (len(rows), len(faces))
        for f, o in rows:
            faces.append(f), owner.append(o)
    P = [None] * len(num)
    for (i, j, k), n in num.items():
        P[n] = (float(i), float(j), z[k])
    pm = case / "constant" / "polyMesh"
    pm.mkdir(parents=True)
    head = "FoamFile { version 2.0; format ascii; class x; object y; }\n"
    (pm / "points").write_text(head + f"{len(P)}\n(\n" + "\n".join("({} {} {})".format(*p) for p in P) + "\n)\n")
    (pm / "faces").write_text(head + f"{len(faces)}\n(\n" + "\n".join(f"{len(f)}({' '.join(map(str, f))})" for f in faces) + "\n)\n")
    (pm / "owner").write_text(head + f"{len(owner)}\n(\n" + "\n".join(map(str, owner)) + "\n)\n")
    (pm / "neighbour").write_text(head + f"{len(neigh)}\n(\n" + "\n".join(map(str, neigh)) + "\n)\n")
    (pm / "boundary").write_text(head + f"{len(bnd)}\n(\n" + "\n".join(
        f"{n} {{ type {'patch' if n == 'far' else 'wall'}; nFaces {c}; startFace {s}; }}" for n, (c, s) in bnd.items()) + "\n)\n")


def test_any_mesher_s_mesh_is_counted_and_the_ground_stays_out_of_the_part(tmp_path):
    """Snappy, cfMesh and Netgen say nothing of what stands on the wall: it is counted on the mesh."""
    _two_walls(tmp_path, 0.6)
    assert LW.others(tmp_path / "constant" / "polyMesh", ["body"]) == ["ground"]
    mesh = tmp_path / LW.POLYMESH
    got = LW.record({mesh: ["body"]}, 3, first_m=0.1, growth=1.2)
    assert got[LW.KEY]["body"]["every_pct"] == 100.0 and got[LW.KEY]["ground"]["none_pct"] == 100.0
    assert got["layer_coverage_pct"] == 100.0 and got["layer_built"]["median_built"] == 3
    assert np.isclose(got["layer_first_layer_m"], 0.1, rtol=1e-3) and np.isclose(got["layer_growth"], 1.2, rtol=1e-3)
    assert LW.record({mesh: ["body"]}, 0) == {} and set(got["per_patch_layers"]) == {"body"}
    assert LW.told(got) == {"layer_coverage_pct": 100.0, "layer_shares": {"asked": 3, "every_pct": 100.0, "fewer_pct": 0.0, "none_pct": 0.0}}


def _asked(case: Path, n: int, request: str = "") -> None:
    (case / "system").mkdir(parents=True, exist_ok=True)
    (case / "system" / "meshDict").write_text(f"wall {{ nLayers {n}; thicknessRatio 1.2; maxFirstLayerThickness 0.1; }}")
    (case / "request.txt").write_text(request)


def test_a_count_stands_until_another_number_of_layers_is_asked_and_an_old_one_never_stays(tmp_path):
    _two_walls(tmp_path, 1.0)
    _asked(tmp_path, 3)
    q: dict = {"cells": 5, "layer_coverage_pct": 47.0, "layer_coverage_source": "overall", "layer_area_full_pct": 12.0}
    LW.onto(q, tmp_path, [])
    assert q["cells"] == 5 and q["layer_coverage_pct"] == q["layer_area_full_pct"] == 100.0 and q["layer_coverage_source"] == "census"
    q["layers_mean"] = "as counted"
    LW.onto(q, tmp_path, [])
    assert q["layers_mean"] == "as counted"                                          # (the mesh is walked once)
    _asked(tmp_path, 3, "6 prism layers on the walls")
    LW.onto(q, tmp_path, [])
    assert q["layers_requested"] == 6 and q["layer_coverage_pct"] == 50.0 and q["layer_area_full_pct"] == 0.0


def test_an_uncounted_mesh_is_delivered_and_says_nothing_of_its_layers(tmp_path, monkeypatch):
    _two_walls(tmp_path, 1.0)
    _asked(tmp_path, 3)
    monkeypatch.setattr(LW, "of_case", lambda *a, **k: 1 / 0)
    q: dict = {"cells": 5}
    LW.onto(q, tmp_path, [])
    assert q == {"cells": 5}


def test_the_walls_of_several_regions_are_one_count(tmp_path):
    for name, whole in (("air", 1.0), ("water", 0.5)):
        _two_walls(tmp_path / name, whole)
        (tmp_path / "constant" / name).mkdir(parents=True)
        (tmp_path / name / "constant" / "polyMesh").rename(tmp_path / "constant" / name / "polyMesh")
    meshes = {tmp_path / "constant" / n / "polyMesh": walls for n, walls in (("air", ["body"]), ("water", ["body", "ground"]))}
    got = LW.record(meshes, 3)
    assert set(got["per_patch_layers"]) == {"body", "water/body", "ground"} and got["layer_area_full_pct"] == 75.0
    assert set(got[LW.KEY]) == {LW.PART} and got[LW.KEY][LW.PART]["none_pct"] == 25.0


def test_a_row_is_done_only_when_the_mesh_has_what_it_asked(tmp_path):
    def q(full, stack):
        return {LW.KEY: LW.of({"body": _wall(1.0, full, 1.0 - full, 0.0)}), "layer_first_layer_m": 2e-4, "layer_growth": 1.2,
                "layer_stack_m": stack, "layers_mean": 4.0 * full, "layer_area_full_pct": 100.0 * full}
    for full, stack, done in ((1.0, 2e-3, True), (0.999, 2e-3, False), (1.0, 0.7e-3, False)):
        row = {"id": "L", "op": "layers", "done": True, "asked": {"layers": 4, "height_mm": 2.0}, "note": "4 layers"}
        BS.onto({}, [row], case=tmp_path, q=q(full, stack), plan={"wall_name": "body", "layers": 4}, controls=[], scene_npz=None)
        assert row["done"] is done and row["built"] == {"layers": 4.0 * full, "height_mm": stack * 1e3}
        assert "each layer 1.2 times the one below" in row["note"]
    row = {"id": "L", "op": "layers", "done": True, "asked": {"layers": 4}, "note": "4 layers"}
    BS.onto({}, [row], case=tmp_path, q={"layer_census_note": "not walked: too big"}, plan={"wall_name": "body", "layers": 4},
            controls=[], scene_npz=None)
    assert row["note"].endswith("not counted on the finished mesh: not walked: too big")


def _tets(case: Path, layers: int, bare: int) -> None:
    """A slab of vmtk's own kind: every wall triangle's `layers` prisms cut in three tetrahedra each, under a fill of
    tetrahedra; over the first `bare` columns of squares no layer was made."""
    from meshpipeline.engines.bodyfit.prism_layers import write_polymesh
    nx, ny = 6, 4
    z = [0.0, *np.cumsum([0.1 * 1.2 ** k for k in range(layers)]).tolist()]
    z += [z[-1] + 0.9, z[-1] + 1.8]
    at = lambda i, j, k: i + (nx + 1) * (j + (ny + 1) * k)           # noqa: E731
    P = np.array([(float(i), float(j), z[k]) for k in range(len(z)) for j in range(ny + 1) for i in range(nx + 1)])
    tets = []
    for i in range(nx):
        for j in range(ny):
            levels = [0, *range(layers + 1, len(z))] if i < bare else list(range(len(z)))
            for lo, hi in zip(levels, levels[1:], strict=False):
                for tri in (((i, j), (i + 1, j), (i + 1, j + 1)), ((i, j), (i + 1, j + 1), (i, j + 1))):
                    a, b, c = sorted(tri)                              # (the same corner order on both sides of a face)
                    low, up = [at(*p, lo) for p in (a, b, c)], [at(*p, hi) for p in (a, b, c)]
                    tets += [[*low, up[0]], [low[1], low[2], up[0], up[1]], [low[2], *up]]
    write_polymesh(case / LW.POLYMESH, P, np.array(tets), np.zeros((0, 6)), np.zeros((0, 3)),
                   lambda f: np.where(P[f[:, :3]][:, :, 2].max(axis=1) < 1e-9, 0, 1), ["wall", "side"], ["wall", "patch"])


def test_layers_cut_into_tetrahedra_are_counted_as_the_prisms_they_were_cut_from(tmp_path):
    """VMTK: every tetrahedron at the wall used to make its triangle covered, whatever stood on it."""
    from meshpipeline.engines import cfd_cell_measures as CM
    from meshpipeline.engines.layer_census import _boundary, layer_cells
    _tets(tmp_path, 3, 2)
    got = LW.record({tmp_path / LW.POLYMESH: ["wall"]}, 3)
    wall = got["per_patch_layers"]["wall"]
    assert np.isclose(got["layer_area_full_pct"], 66.67, atol=0.01) and got["layer_area_any_pct"] == got["layer_area_full_pct"]
    assert np.isclose(wall["first_layer_m"], 1e-4) and np.isclose(wall["growth"], 1.2) and np.isclose(wall["stack_m"], 3.64e-4)
    pm = tmp_path / LW.POLYMESH
    start, n = _boundary(pm / "boundary")["wall"]
    mark = layer_cells(CM.read_polymesh(pm), np.arange(start, start + n), 3, pm)
    assert mark.sum() == 4 * 4 * 2 * 3 * 3                                           # (squares, triangles, layers, tetrahedra)
    short = LW.record({pm: ["wall"]}, 4)
    assert short["layer_area_full_pct"] == 0.0 and np.isclose(short["layer_coverage_pct"], 50.0, atol=0.01)
