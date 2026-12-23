"""A QUADRANGLE HAS TWO SIZES: told as two where one number is true of neither (live thin parts, 22 Dec: 6 rows of 1.31 mm round a
bend, 2.86 mm along it, were told as "2.08 mm", read as "about 4 rows, not 5", and built seven more times)."""
from __future__ import annotations

import math
from types import SimpleNamespace

import numpy as np
import pytest

from meshpipeline.engineer import acceptance as ACC
from meshpipeline.engineer.asked_places import words
from meshpipeline.engineer.mesh_facts import MeshFacts
from meshpipeline.engineer.routes import sheet_fea as SF
from meshpipeline.engineer.size_rows import words_two
from meshpipeline.engines import cell_size as CS
from meshpipeline.engines import cell_ways as CW
from meshpipeline.engines import shell_places as SP

R = 5.0
ROUND, ALONG = 2 * R * math.sin(math.pi / 24), 40 / 14


def bend(rows: int = 6, along: int = 14, flat: float = 2.8, sides: int = 5):
    """A quarter bend of radius 5 mm, 40 mm long, between two flat sides: (points, quads, 0 the first side, 1 the bend, 2 the second)."""
    t = np.linspace(0, math.pi / 2, rows + 1)
    path = [(-flat * k, 0.0) for k in range(sides, 0, -1)] + [(R * math.sin(a), R - R * math.cos(a)) for a in t] \
        + [(R, R + flat * k) for k in range(1, sides + 1)]
    y = np.linspace(0, 40, along + 1)
    X = np.array([[x, v, z] for x, z in path for v in y])
    w = along + 1
    Q = np.array([[i * w + j, i * w + j + 1, (i + 1) * w + j + 1, (i + 1) * w + j] for i in range(len(path) - 1) for j in range(along)])
    of = np.repeat(np.r_[np.zeros(sides), np.ones(rows), np.full(sides, 2)], along).astype(int)
    return X, Q, of


def plate(a: float, b: float, n: int = 10):
    x, y = np.meshgrid(np.arange(n + 1) * a, np.arange(n + 1) * b, indexing="ij")
    X = np.column_stack([x.ravel(), y.ravel(), np.zeros(x.size)])
    return X, np.array([[i * (n + 1) + j, (i + 1) * (n + 1) + j, (i + 1) * (n + 1) + j + 1, i * (n + 1) + j + 1] for i in range(n) for j in range(n)])


def facts(X, Q, of, *, both_sides: bool = False) -> MeshFacts:
    """The mesh as a sheet's build keeps it: every quad two triangles, on the face of each side of the wall."""
    n = np.arange(len(Q))
    T, E, F = np.vstack([Q[:, [0, 1, 2]], Q[:, [0, 2, 3]]]), np.r_[n, n], np.r_[of, of] + 1
    if both_sides:
        T, E, F = np.vstack([T, T]), np.r_[E, E], np.r_[F, F + 10]
    H, W = CS.of_plane(X, Q), CS.plane_area(X, Q)
    return MeshFacts({"kinds": {"quads": len(Q)}, "elements": len(Q), "faces": {}, "parts": {"P1": CS.spread(H, W)}, "edges": {}},
                     {"C": X[Q].mean(axis=1), "H": H, "W": W, "O": np.ones(len(Q), int), "MX": X, "MT": T, "MF": F, "ME": E})


def test_round_a_bend_both_sizes_and_the_rows_counted_there():
    X, Q, of = bend()
    got = CW.of(X, Q[of == 1])
    assert got["round"] == pytest.approx(ROUND, rel=1e-6) and got["along"] == pytest.approx(ALONG, rel=1e-6) and got["rows"] == [6, 6]
    assert (CW.words(got), CW.rows_said(got)) == ("1.31 mm round it, 2.86 mm along it", "6 rows stand round it, counted on the mesh")
    # (its corners numbered from any of the four, either way about: it is the same bend)
    turned = np.array([np.roll(q[::-1] if i % 3 else q, i % 4) for i, q in enumerate(Q[of == 1])])
    assert CW.of(X, turned)["rows"] == [6, 6] and CW.of(X, turned)["round"] == pytest.approx(ROUND)


def test_one_number_where_it_is_true_of_both():
    for a, b in ((3.0, 3.0), (3.0, 3.5)):
        assert CW.of(*plate(a, b)) is None
    assert CW.words(CW.of(*plate(1.5, 3.0))) == "1.5 mm one way, 3 mm the other"          # (flat: no way of it is round it)
    X, Q = plate(1.5, 3.0)
    assert CW.of(X, Q[:0], np.vstack([Q[:, :3], Q[:, [0, 2, 3]]])) is None                 # (triangles as ever)


def test_a_ball_turns_both_ways_and_neither_is_round_it():
    a, b = np.meshgrid(np.linspace(-0.3, 0.3, 9), np.linspace(-0.3, 0.3, 19), indexing="ij")
    X = np.column_stack([np.cos(b.ravel()) * np.sin(a.ravel()), np.sin(b.ravel()), np.cos(b.ravel()) * np.cos(a.ravel())]) * 50
    Q = np.array([[i * 19 + j, (i + 1) * 19 + j, (i + 1) * 19 + j + 1, i * 19 + j + 1] for i in range(8) for j in range(18)])
    assert set(CW.of(X, Q)) == {"one", "other"}


def test_no_rows_are_told_where_something_stands_in_their_way():
    X, Q, of = bend()
    on = Q[of == 1]
    mid = np.arange(len(on)).reshape(6, 14)[3]
    left = np.delete(on, mid[:7], axis=0)
    tris = np.vstack([on[mid[:7]][:, [0, 1, 2]], on[mid[:7]][:, [0, 2, 3]]])
    assert "rows" not in CW.of(X, left, tris)
    # a whole tube: counted once round
    t = np.linspace(0, 2 * math.pi, 27)[:-1]
    X = np.array([[4 * math.cos(a), 4 * math.sin(a), 3.0 * z] for z in range(4) for a in t])
    Q = np.array([[z * 26 + i, z * 26 + (i + 1) % 26, (z + 1) * 26 + (i + 1) % 26, (z + 1) * 26 + i] for z in range(3) for i in range(26)])
    assert CW.of(X, Q)["rows"] == [26, 26]


def test_a_checklist_line_says_both_and_is_held_to_the_size_round_the_bend():
    X, Q, of = bend()
    m = facts(X, Q, of, both_sides=True)
    line = {"id": "A2", "says": "about 1.5 mm round the bend", "kind": "asked", "target": 1.5, "tolerance_pct": 25,
            "measure": {"what": "element_size", "where": ["F2", "F12"], "stat": "median"}}
    v = ACC.measure(line, m, "gmsh")
    assert v == pytest.approx(ROUND, abs=1e-3) and ACC.within(line, v)
    assert ACC.number_words(line, v, ACC.measured_two(line, m)) == "1.31 mm round it, 2.86 mm along it"
    assert ACC.measured_where(line, m) == "1.31 mm round it, 2.86 mm along it; 6 rows stand round it, counted on the mesh"
    # by a box, and at a point of it, as on the face
    box = m.size_where_asked([{"box": [0.01, -1, -1, 6, 41, 4.99]}], 1.5)
    assert box["two_ways"]["rows"] == [6, 6] and words(box).startswith("1.31 mm round it, 2.86 mm along it")
    at = {**line, "measure": {"what": "size_at", "point": [R * math.sin(0.8), 20, R - R * math.cos(0.8)]}}
    assert ACC.measure(at, m, "gmsh") == pytest.approx(ROUND, abs=1e-3)
    flat = {**line, "measure": {"what": "element_size", "where": ["F1"]}, "target": 2.8}
    assert ACC.measured_two(flat, m) == "" and ACC.measured_where(flat, m) == ""


def _mesh(X, Q, mid):
    return SimpleNamespace(xyz=X, quads=Q, trias=np.zeros((0, 3), int), mid=np.asarray(mid, dtype=object), n_elements=len(Q))


def _asked(names=("F6", "F10"), mm: float = 1.5):
    local = [{"id": f"C4:{k}", "quote": f"C4:{k}"} for k in range(len(names))]
    entries = [{"quote": f"C4:{k}", "ask": "size", "min_mm": mm, "max_mm": mm,
                "targets": [{"id": n, "name": n, "area": True, "kind": "picked", "faces": [n]}]} for k, n in enumerate(names)]
    return local, {"status": "used", "entries": entries}


def _planned(local, places):
    rows = [{"size_mm": 3.0, "wall_mm": 2.0, "rule": "x"} for _ in range(3)]
    record = {"mids": [{"id": "m0", "faces": ["F3"], "body": "P"}, {"id": "m1", "faces": ["F6", "F10"], "body": "P"},
                       {"id": "m2", "faces": ["F7"], "body": "P"}]}
    return SP.plan(rows, ["m0", "m1", "m2"], record, places, local, areas_mm2=[560.0, 314.0, 560.0],
                   curved=[(None, 0.0), (R, 7.85), (None, 0.0)])


def test_the_row_of_a_bend_asked_on_both_its_sides_is_met_and_says_both_sizes():
    X, Q, of = bend()
    local, places = _asked()
    plan = _planned(local, places)
    for ask, name in zip(local, ("F6", "F10"), strict=True):
        got = SP.row(ask["id"], plan, _mesh(X, Q, [f"m{k}" for k in of]))
        assert got["applied"] is True and got["met"] is True, got
        assert got["delivered"].startswith(f"{name}: elements are about 1.31 mm round it, 2.86 mm along it (84 elements, 6 rows stand round it")
    # twice as many rows as the size asked needs is a miss, and says them
    X, Q, of = bend(rows=12)
    got = SP.row(local[0]["id"], plan, _mesh(X, Q, [f"m{k}" for k in of]))
    assert got["met"] is False and "12 rows stand round it, counted on the mesh), where 1.5 mm was asked" in got["delivered"]
    # another size on the other side is not this command's: said as it was
    local, places = _asked()
    places["entries"][1].update(min_mm=2.5, max_mm=2.5)
    assert SP.row(local[1]["id"], _planned(local, places), _mesh(X, Q, [f"m{k}" for k in of]))["applied"] is False


def test_a_length_holds_a_whole_number_of_rows():
    six = {"round": 7.85 / 6, "along": 2.86, "rows": [6, 6]}
    assert CW.fits(six, 1.5) and CW.fits({**six, "round": 7.85 / 5, "rows": [5, 5]}, 1.5)
    assert not CW.fits({**six, "round": 7.85 / 4, "rows": [4, 4]}, 1.5) and not CW.fits({**six, "round": 7.85 / 12, "rows": [12, 12]}, 1.5)


def test_a_size_that_stands_is_never_told_as_not_applied():
    have = {"faces": {"F13": {"count": 32, "median": 1.031, "note": "the sheet ends here: the elements along it"},
                      "F6": {"count": 84, "median": 2.081, "two_ways": {"round": 1.305, "along": 2.857, "rows": [6, 6]}}}}
    assert SF.there(have, "F13", 1.0) == ("F13: on a shell it is an edge; the elements along it are about 1.03 mm (32 elements)", True)
    assert SF.there(have, "F6", 1.5)[1] is True and SF.there(have, "F6", 3.0)[1] is False and SF.there(have, "F99", 1.0) == ("", False)
    plan = object.__new__(SF.Plan)
    plan.base_facts = {"faces": {"F13": {"count": 16, "median": 2.543, "note": "the sheet ends here"}, "F6": have["faces"]["F6"]}}
    c = {"id": "C4", "op": "size", "where": ["F11", "F13"], "size_mm": 1}
    was = {"id": "C4", "op": "size", "done": False, "note": "F11: on a shell it is an edge; the elements along it are about 1.01 mm (26 elements); "
                                                            "not applied - F13: it is not on the shell's mid-surface"}
    now = plan._since(c, was, have)
    assert now["done"] is True and "not applied" not in now["note"] and now["note"].endswith("F13: on a shell it is an edge; the elements along it are "
                                                                                         "about 1.03 mm (32 elements)")
    assert plan._since(c, was, plan.base_facts) == was                                      # (nothing changed there: as it was)


def test_points_all_over_a_face_of_two_long_triangles():
    t = np.array([[[0, 0, 0], [40, 0, 0], [40, 8, 0]], [[0, 0, 0], [40, 8, 0], [0, 8, 0]]], float)
    from scipy.spatial import cKDTree
    p = SF.spread_on(t, 0.5, 100_000)
    x, y = np.meshgrid(np.linspace(0, 40, 81), np.linspace(0, 8, 17))
    assert cKDTree(p).query(np.column_stack([x.ravel(), y.ravel(), 0 * x.ravel()]))[0].max() < 0.5
    assert len(SF.spread_on(t, 1e-6, 1000)) < 5000 and not len(SF.spread_on(t[:0], 1.0, 10))


def test_a_solids_or_plates_row_says_both():
    two = {"one": 1.5, "other": 3.0}
    assert words_two("F7", two, 1.5) == ("F7 measured 1.5 mm one way, 3 mm the other, where 1.5 mm was asked (the middle sizes by area)", False)
    assert words_two("F7", two, 3.0)[1] is True
