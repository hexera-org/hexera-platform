"""Each wall of a flow mesh by its layers: three shares that add up to all of it, with the places (engines/layer_walls)."""
from __future__ import annotations

import json
from pathlib import Path

import numpy as np

from meshpipeline.engineer.routes import built_sizes as BS
from meshpipeline.engines import layer_walls as LW


def _wall(area, full, fewer, none, fewer_at=(), none_at=()):
    return {"area_m2": area, "area_with_full_layers": full, "area_with_fewer_layers": fewer, "area_without_layers": none,
            "fewer_at": list(fewer_at), "none_at": list(none_at)}


def _place(share, at, layers):
    return {"faces": 9, "area_share": share, "at_m": list(at), "layers": layers}


#: a bracket on the ground, as counted live on 22 Dec (job ea283d43)
PER = {"body": _wall(0.02, 0.9761, 0.0, 0.0239, none_at=[_place(0.022, (0.0393, 0.05, 0.0007), [0, 0]), _place(0.0019, (0.046, 0.0353, 0.0002), [0, 0])]),
       "ground": _wall(1.5, 0.0, 0.0, 1.0, none_at=[_place(1.0, (0.4, 0.0, 0.0), [0, 0])])}


def test_opus_reads_where_the_wall_has_no_layer_and_that_the_ground_has_none():
    """It was told "100% of the wall has a layer" beside "97.61% has every layer", and nothing of the ground; it told the user
    that every part of the wall has at least one layer."""
    q = {LW.KEY: LW.of(PER), "layer_first_layer_m": 2.9e-5}
    got = BS.layers(q, {"wall_name": "body", "first_m": 2.9e-5, "layers": 12}, None)
    assert "wall_with_a_layer_pct" not in got
    shares = [got[f"wall_with_{k}_pct"] for k in ("every_layer", "fewer_layers", "no_layer")]
    assert shares == [97.61, 0.0, 2.39] and round(sum(shares), 2) == 100.0
    assert [p["at_mm"] for p in got["no_layer_at"]] == [[39.3, 50.0, 0.7], [46.0, 35.3, 0.2]] and "fewer_layers_at" not in got
    assert got["other_walls"] == {"ground": {"wall_with_every_layer_pct": 0.0, "wall_with_fewer_layers_pct": 0.0, "wall_with_no_layer_pct": 100.0}}
    said = BS.layer_words(got, 12)
    assert "all 12 layers on 97.61% of the wall; none on 2.39% (near (39.3, 50, 0.7) mm" in said and "no layers on the ground" in said


def test_a_stack_that_comes_down_to_nothing_is_told_once(tmp_path):
    rec = {"first_short": {"asked_mm": 0.029, "wall_share": 0.0339, "by": [
        {"why": "bare", "wall_share": 0.0239, "first_mm": 0.018, "least_mm": 0.009, "at_mm": [0, 9.5, 0.45]},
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
    got = LW.measure(tmp_path, ["body"], 3, 0.1, 1.2)
    assert got[LW.KEY]["body"]["every_pct"] == 100.0 and got[LW.KEY]["ground"]["none_pct"] == 100.0
    assert got["layer_coverage_pct"] == 100.0 and got["layer_built"]["median_built"] == 3
    assert np.isclose(got["layer_first_layer_m"], 0.1, rtol=1e-3)
    assert LW.measure(tmp_path, ["body"], 0) == {}
