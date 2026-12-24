"""VER-mark7..mark12: a size on a face on the body-fitted engine (mark_sizing), and the asks met on the built
flow mesh at a mark (mark_rework): the cells at the mark only, kept only when better and still valid, one row per mark."""
from __future__ import annotations

import json
from pathlib import Path

import numpy as np

from meshpipeline.application import mark_results as MRS
from meshpipeline.contracts import user_notes as UN
from meshpipeline.engines import mark_rework as MRW
from meshpipeline.engines.bodyfit import mark_sizing as MKS


def _grid(x0):
    xs, ys = np.linspace(x0, x0 + 10, 11), np.linspace(0, 10, 11)
    P = np.array([[x, y, 0.0] for y in ys for x in xs])
    T = []
    for j in range(10):
        for i in range(10):
            a = j * 11 + i
            T += [[a, a + 1, a + 12], [a, a + 12, a + 11]]
    return P, np.array(T)


def _dense(x0):
    g = np.mgrid[x0:x0 + 10:0.1, 0:10:0.1].reshape(2, -1).T
    return np.c_[g, np.zeros(len(g))] / 1000.0


def _two_faces():
    P1, T1 = _grid(0)
    P2, T2 = _grid(10)
    X = np.vstack([np.zeros((1, 3)), P1, P2])
    return X, {1: T1 + 1, 2: T2 + 1 + len(P1)}


def test_the_picked_face_is_found_by_where_it_lies_and_its_neighbour_is_not():
    X, per = _two_faces()
    got = MKS.match([{"id": "r1", "what": "size", "mm": 0.5, "pts_m": _dense(0).tolist()}], per, X, 1.0)
    assert got[0]["surfaces"] == [1]
    assert got[0]["before_mm"] > 0.5 and got[0]["target_mm"] == 0.5
    assert got[0]["kind"] == "finer"


def test_a_place_with_no_size_holds_nothing():
    # the plan's marks carry Opus's sizes in mm (engineer/routes/hexcore._write_marks): a mark with none sizes nothing
    X, per = _two_faces()
    got = MKS.match([{"id": "r1", "what": "finer", "factor": 0.5, "pts_m": _dense(0).tolist()}], per, X, 1.0)
    assert got[0]["surfaces"] == [1] and "target_mm" not in got[0] and not MKS.Sizer(got, 0.3).active


def test_a_named_face_is_the_size_asked_finer_or_coarser_and_only_a_finer_one_beside_grows_into_it():
    X, per = _two_faces()
    got = MKS.match([{"id": "a", "what": "size", "mm": 0.5, "pts_m": _dense(0).tolist()},
                     {"id": "b", "what": "size", "mm": 2.0, "pts_m": _dense(10.05).tolist()}], per, X, 1.0)
    s = MKS.Sizer(got, 0.3)
    for m in got:
        s.hold(None, m["id"], m["target_mm"], surfaces=m["surfaces"])
    t_fine = got[0]["target_mm"]
    assert abs(s(2, 1, 5, 5, 0, 1.0) - t_fine) < 1e-9            # on the finer face: the target
    assert s(2, 3, 40, 5, 0, 1.0) == 1.0                         # far away: the engine's own size
    assert s(2, 3, 25, 5, 0, 1.0) == 1.0                         # a face beside the coarser one: untouched
    for own in (0.2, 1.0, 9.0):                                  # whatever the engine's own rules want there
        assert s(2, 2, 18, 5, 0, own) == got[1]["target_mm"]
    assert s(2, 2, 11.9, 5, 0, 1.0) < 1.3 and s(2, 2, 10.0, 5, 0, 1.0) < 1.0    # beside the finer face: grown from it
    s.beside([("curvature", 0.4, np.array([[19.0, 5.0, 0.0]])), ("curvature", 0.4, np.array([[90.0, 5.0, 0.0]]))])
    assert s(2, 2, 18, 5, 0, 1.0) == 0.4 + 0.3 and len(s.near) == 1     # a neighbour's own finer cells too, those in reach


def test_no_place_on_the_wall_sizes_nothing():
    X, per = _two_faces()
    got = MKS.match([{"id": "x", "what": "size", "mm": 0.5, "pts_m": (_dense(0) + 1.0).tolist()}], per, X, 1.0)
    assert got[0]["surfaces"] == [] and not MKS.Sizer(got, 0.3).active


def _box(case: Path, n=4):
    from tests.unit.engines.test_cfd_requirements import _box_mesh
    _box_mesh(case, n=n)
    internal, outer = 3 * n * n * (n - 1), 6 * n * n
    (case / "constant" / "polyMesh" / "boundary").write_text(
        "FoamFile\n{ version 2.0; format ascii; class polyBoundaryMesh; object boundary; }\n"
        f"1\n(\n    walls\n    {{\n        type wall;\n        nFaces {outer};\n        startFace {internal};\n    }}\n)\n")


def _note(kind, centre, radius, **ask):
    return UN.make("words", source=UN.SOURCE_CONSOLE, change_of="p",
                   mark={"ordinal": 1, "center_m": centre, "radius_m": radius, "ask": {"kind": kind, **ask}})


def test_the_asks_are_kept_for_the_step_after_the_mesher(tmp_path):
    got = MRW.write_asks(tmp_path, [_note("quality", [0, 0, 0], 0.5, metric="skewness"),
                                    UN.make("no mark", source=UN.SOURCE_CHAT)])
    assert len(got) == 1 and MRW.read_asks(tmp_path)[0]["ask"]["metric"] == "skewness"
    assert MRW.write_asks(tmp_path, []) == [] and not (tmp_path / MRW.FILE).exists()


def test_the_cells_at_a_mark_are_its_ring(tmp_path):
    _box(tmp_path)
    from meshpipeline.engines import cfd_cell_measures as CM
    m = CM.read(tmp_path)
    vol, cc = CM.volumes_and_centres(m)
    sel = MRW.region(tmp_path, {"center_m": [0.5, 0.5, 0.5], "radius_m": 0.8}, m, cc, np.cbrt(np.abs(vol)))
    assert sel.sum() == 1 and sel[0]


def test_a_look_within_every_limit_changes_nothing_and_says_the_numbers(tmp_path):
    _box(tmp_path)
    MRW.write_asks(tmp_path, [_note("look", [1.5, 1.5, 1.5], 1.2)])
    rows = MRW.rework(tmp_path, bashrc=str(tmp_path / "no-openfoam-here"))
    assert rows[0]["status"] == "done" and "within every limit" in rows[0]["said"]   # measuring needs no OpenFOAM
    assert rows[0]["measured"]
    assert MRW.rework(tmp_path, bashrc=str(tmp_path / "x")) == rows      # once: a second call reads the record


def test_a_quality_ask_with_no_openfoam_is_not_done_but_measured(tmp_path):
    _box(tmp_path)
    MRW.write_asks(tmp_path, [_note("quality", [1.5, 1.5, 1.5], 1.2, metric="skewness")])
    rows = MRW.rework(tmp_path, bashrc=str(tmp_path / "no-openfoam-here"))
    assert rows[0]["status"] == "not_done" and "kept as it was" in rows[0]["said"]
    assert rows[0]["measured"] and rows[0]["measured"][0]["before"] == rows[0]["measured"][0]["after"]


def test_one_marks_failure_leaves_the_others_running(tmp_path, monkeypatch):
    _box(tmp_path)
    MRW.write_asks(tmp_path, [_note("quality", [1.5, 1.5, 1.5], 1.2, metric="skewness"),
                              {**_note("look", [1.5, 1.5, 1.5], 1.2)}])
    real = tmp_path / "bashrc"
    real.write_text("")

    def boom(*_a, **_k):
        raise RuntimeError("stub")
    monkeypatch.setattr(MRW, "_improve", boom)
    rows = MRW.rework(tmp_path, bashrc=str(real))
    assert [r["status"] for r in rows] == ["not_done", "done"]
    assert all(r["said"] for r in rows) and "RuntimeError" not in rows[0]["said"]
    assert rows[0]["error"] == "RuntimeError"


def test_only_points_inside_the_mark_may_move_and_written_points_read_back_exactly(tmp_path):
    _box(tmp_path)
    from meshpipeline.engines import cfd_cell_measures as CM
    m = CM.read(tmp_path)
    _vol, cc = CM.volumes_and_centres(m)
    sel = np.all((cc > 1.0) & (cc < 3.0), axis=1)            # the middle 2 x 2 x 2 cells
    held = MRW.held_points(m, sel)
    free = np.flatnonzero(~held)
    assert len(free) == 1 and np.allclose(m["points"][free[0]], [2, 2, 2])
    pts = np.asarray(m["points"], float) + 1e-3 / 3
    MRW._write_points(tmp_path, pts)
    assert np.array_equal(CM.read(tmp_path)["points"], pts)


def test_the_smoothing_runs_on_a_small_mesh_of_the_mark_and_its_ring(tmp_path):
    _box(tmp_path / "whole", n=5)
    from meshpipeline.engines import cfd_cell_measures as CM
    m = CM.read(tmp_path / "whole")
    vol, cc = CM.volumes_and_centres(m)
    sel = np.all(np.abs(cc - 2.5) < 0.6, axis=1)                 # the centre cell
    ring = MRW._ring(m, sel)
    assert sel.sum() == 1 and ring.sum() == 26                     # every cell touching it, corners included
    keep = sel | ring
    pmap, held = MRW._submesh(m, keep, ring[keep], tmp_path / "sub")
    s = CM.read(tmp_path / "sub")
    assert s["n_cells"] == 27 and len(pmap) == len(s["points"]) == 64
    v2, _c2 = CM.volumes_and_centres(s)
    assert np.all(v2 > 0) and np.isclose(v2.sum(), vol[keep].sum())   # every cell the right way out
    assert np.array_equal(s["points"], m["points"][pmap]) and held.sum() == 26
    nei = s["neighbour"]
    assert np.all(s["owner"][: len(nei)] < nei)                    # upper-triangular, as OpenFOAM reads it


def test_the_smoothing_betters_a_bent_spot_and_moves_only_its_free_points(tmp_path):
    _box(tmp_path, n=4)
    from meshpipeline.engines import cfd_cell_measures as CM
    m = CM.read(tmp_path)
    P = np.asarray(m["points"], float).copy()
    mid = int(np.flatnonzero(np.all(np.isclose(P, [2, 2, 2]), axis=1))[0])
    P[mid] = [2.6, 2.45, 2.3]                                     # one inner point pulled off: skewed cells round it
    m = {**m, "points": P}
    _v, cc = CM.volumes_and_centres(m)
    sel = np.all((cc > 1.0) & (cc < 3.0), axis=1)
    held = MRW.held_points(m, sel)
    before = MRW._stats(CM._measure(m), sel)
    got = MRW.smooth(m, sel, ~held, "skewness")
    assert got is not None and np.array_equal(got[held], P[held])  # every held point exactly where it was
    after = MRW._stats(CM._measure({**m, "points": got}), sel)
    assert after["skewness"]["worst"] < 0.5 * before["skewness"]["worst"]
    assert MRW.smooth(m, sel, ~held, "skewness") is not None and np.array_equal(
        MRW.smooth(m, sel, ~held, "skewness"), got)               # the same mesh gives the same points
    assert MRW.smooth({**m, "points": got}, sel, np.zeros(len(P), bool), "skewness") is None   # nothing free


def test_limits_and_better_are_judged_both_ways():
    st = {"skewness": {"worst": 5.0, "p95": 1.0}, "determinant": {"worst": 0.0001, "p95": 0.5}}
    assert set(MRW._past(st)) == {"skewness", "determinant"}
    assert MRW._better({"skewness": {"worst": 5.0, "p95": 1.0}}, {"skewness": {"worst": 3.0, "p95": 1.0}}, "skewness")
    assert not MRW._better({"skewness": {"worst": 3.0, "p95": 1.0}}, {"skewness": {"worst": 3.5, "p95": 0.5}},
                           "skewness")
    assert MRW._better({"determinant": {"worst": 0.1, "p95": 0.5}}, {"determinant": {"worst": 0.2, "p95": 0.5}},
                       "determinant")


def test_the_result_has_one_row_per_mark_of_this_change(tmp_path):
    old = UN.make("finer", source=UN.SOURCE_CONSOLE, change_of="first",
                  mark={"ordinal": 1, "center_m": [0, 0, 0], "radius_m": 0.1, "ask": {"kind": "finer"}})
    now = [UN.make("coarser here", source=UN.SOURCE_CONSOLE, change_of="second", faces=[{"id": "Face_2",
                                                                                         "label": "Face 2"}],
                   mark={"ordinal": 1, "center_m": [0, 0, 0], "radius_m": 0.1, "ask": {"kind": "coarser"}}),
           UN.make("fix the skewness here", source=UN.SOURCE_CONSOLE, change_of="second",
                   mark={"ordinal": 2, "center_m": [1, 0, 0], "radius_m": 0.1,
                         "ask": {"kind": "quality", "metric": "skewness"}})]
    (tmp_path / MRW.RESULTS).write_text(json.dumps([
        {"ordinal": 2, "kind": "quality", "status": "done", "said": "skewness at the mark: worst 5 -> 3",
         "measured": [{"what": "worst skewness", "before": 5, "after": 3, "unit": ""}]}]))
    rows = MRS.rows({"user_notes": UN.clean([old, *now]), "openfoam_workspace": str(tmp_path)},
                    remarks=["You asked for coarser elements at Face 2: the last mesh had about 2 mm there; this one "
                             "has about 4 mm."])
    assert [r["ordinal"] for r in rows] == [1, 2]
    assert rows[0]["status"] == "done" and "coarser elements at Face 2" in rows[0]["said"]
    assert rows[1]["status"] == "done" and rows[1]["measured"][0]["after"] == 3
    assert rows[1]["asked"]["metric"] == "skewness"


def test_the_size_near_a_marked_place_is_its_true_distance_times_the_rate():
    # the mesher asks a point at a time, a million times: the short way must give the full search's answer
    from scipy.spatial import cKDTree

    from meshpipeline.engines.bodyfit import mark_sizing as MKS
    rng = np.random.default_rng(3)
    a = rng.uniform(0, 2 * np.pi, 3000)
    pts = np.c_[40 * np.cos(a), 40 * np.sin(a), rng.uniform(0, 60, 3000)]
    q = np.concatenate([rng.uniform(-90, 120, (1500, 3)), pts[:500] + rng.normal(0, 0.5, (500, 3)), pts[:20]])
    d = cKDTree(pts).query(q)[0]
    finer = MKS.Sizer([{"id": "C1", "target_mm": 1.5, "pts_mm": pts, "surfaces": [4]}], 0.2)
    assert np.allclose([finer(2, 9, *p, 3.0) for p in q], np.minimum(3.0, 1.5 + 0.2 * d), rtol=0, atol=1e-12)
    assert finer(2, 9, *pts[0], 1.0) == 1.0                                       # never coarser than what is there
    # a face held at a coarser size: finer only beside a place the rules keep finer, growing back over the same true distance
    coarser = MKS.Sizer([{"id": "C2", "target_mm": 5.0, "pts_mm": q, "surfaces": [4]}], 0.2)
    coarser.hold(None, "C2", 5.0, surfaces=[4])
    coarser.beside([("a hole's edge", 3.0, pts)])
    assert np.allclose([coarser(2, 4, *p, 1.0) for p in q], np.minimum(5.0, 3.0 + 0.2 * d), rtol=0, atol=1e-12)
    assert coarser(2, 9, *q[0], 3.0) == 3.0 == coarser(1, 4, *q[0], 3.0)          # only on its own faces
