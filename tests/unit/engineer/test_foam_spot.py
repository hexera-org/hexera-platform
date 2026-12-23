# Responsibility: Verify a snappyHexMesh build that fails or leaves invalid cells stops at its spot, keeps the stages it
#   made, and is gone on from the last good one with only what Opus asked for changed (engineer/foam_spot, engines/snappy/stages).
# Boundaries: no mesher runs here: the stages are small files and the case is a short settings text.
from __future__ import annotations

import json
import os
import struct

import numpy as np
import pytest

from meshpipeline.contracts import fix_spot as FX
from meshpipeline.engineer import foam_spot as FS
from meshpipeline.engines.snappy import stages as ST
from meshpipeline.engines.snappy.parallel_stages import REQUIRED_POLYMESH

DICT = """castellatedMesh true; snap true; addLayers true;
geometry { wall.stl { type triSurfaceMesh; name wall; } }
castellatedMeshControls { maxLocalCells 1000; maxGlobalCells 1000;
  refinementRegions { wall { mode distance; levels ((0.01 3)); } } }
snapControls { nSmoothPatch 3; tolerance 2.0; nSolveIter 50; nRelaxIter 8; nFeatureSnapIter 15; }
addLayersControls { relativeSizes true; layers { wall { nSurfaceLayers 3; } } }
meshQualityControls { minVol 8e-13; }
"""
GOT = {"divisions": [10, 10, 10], "domain_min": [0, 0, 0], "domain_max": [0.16, 0.16, 0.16], "surface_level": [3, 3]}
SIZE = [{"id": "C1", "op": "size", "where": ["all"], "size_mm": 2.0}]


def _stage(root, k, word):
    d = root / str(k) / "polyMesh"
    d.mkdir(parents=True)
    for n in REQUIRED_POLYMESH:
        (d / n).write_text(word)


def _run(tmp_path):
    """A run folder with a part of one face (a 100 mm square at z = 0) and a second beside it."""
    (tmp_path / "scene").mkdir()
    X = np.array([[0, 0, 0], [100, 0, 0], [100, 100, 0], [0, 100, 0], [200, 0, 0], [200, 100, 0]], float)
    np.savez(tmp_path / "scene" / "scene.npz", X=X, T=np.array([[0, 1, 2], [0, 2, 3], [1, 4, 5], [1, 5, 2]]),
             F=np.array([1, 1, 2, 2]))
    return tmp_path


def _build(run, name, controls, stages=()):
    case = run / "builds" / name / "case"
    (case / "system").mkdir(parents=True)
    (case / "constant" / "triSurface").mkdir(parents=True)
    (case / "system" / "snappyHexMeshDict").write_text(DICT)
    (case.parent / "plan.json").write_text(json.dumps({"controls": controls}))
    if stages:
        (case / "processor0" / "constant" / "polyMesh").mkdir(parents=True)
        for n in REQUIRED_POLYMESH:
            (case / "processor0" / "constant" / "polyMesh" / n).write_text("x")
        for s in stages:
            ST.hold_current(case, s)
        assert ST.pack(case, ranks=1) == list(stages)
    return case


def _spot(run, name, points):
    scene = {"faces": [{"id": "F1", "parts": ["P1"]}, {"id": "F2", "parts": ["P2"]}]}
    return FS.say(run / "builds" / name, why="w", kind="layered", scene=scene, scene_npz=run / "scene" / "scene.npz",
                  cell_mm=2.0, points_mm=points, count=len(points), stages=["snapped"])


def _fix(run, case, controls):
    rows, notes = [], []
    FS.write(case, run, controls, GOT, run / "scene" / "scene.npz", rows, notes)
    return (case / "system" / "snappyHexMeshDict").read_text(), json.loads((case / ST.PLAN).read_text()), rows


# ------------------------------------------------------------------------------------------------- the stages
def test_the_last_whole_stage_is_the_mesh_and_the_ones_before_are_held(tmp_path):
    for r in ("processor0", "processor1"):
        for k, w in enumerate(ST.STAGES, start=1):
            _stage(tmp_path / r, k, w)
    assert ST.collect(tmp_path, list(ST.STAGES), 3, done=True) == (list(ST.STAGES), "")
    assert (tmp_path / "processor1/constant/polyMesh/owner").read_text() == "layered"
    assert ST.pack(tmp_path, ranks=2) == ["castellated", "snapped"]
    assert ST.put_back(tmp_path, "snapped") == 2
    assert (tmp_path / "processor1/constant/polyMesh/owner").read_text() == "snapped"
    assert ST.put_back(tmp_path, "layered") == 0


def test_a_mesh_cut_off_while_it_was_written_is_never_kept(tmp_path):
    for k, w in enumerate(("castellated", "snapped"), start=1):
        _stage(tmp_path / "processor0", k, w)
    assert ST.collect(tmp_path, list(ST.STAGES), 1, done=False) == (["castellated"], "")
    assert not (tmp_path / "processor0" / "2").exists()
    assert ST.pack(tmp_path, ranks=1, fault="snapped") == ["castellated"]
    assert ST.record_of(tmp_path)["fault"] == "snapped"


def test_the_file_that_makes_a_stage_no_whole_one_is_named_from_the_same_reading(tmp_path, monkeypatch):
    """A file that goes while the stages are read: the words once ended with nothing after "no whole mesh of this step:"."""
    for k in (1, 2, 3):
        _stage(tmp_path / "processor0", k, "x")
    whole = ST.broken

    def goes(ws, folder):
        if folder == "2":                                                # (the last stage's file is emptied after it was first asked)
            (tmp_path / "processor0" / "3" / "polyMesh" / "points").write_text("")
        return whole(ws, folder)
    monkeypatch.setattr(ST, "broken", goes)
    assert ST.collect(tmp_path, list(ST.STAGES), 3, done=True) == (["castellated", "snapped"], "processor0/3/polyMesh/points is empty")


def test_wall_faces_are_read_from_a_binary_mesh_and_told_by_area(tmp_path):
    head = b"FoamFile { version 2.0; format binary; class x; }\n"
    pts = np.array([[0, 0, 0], [1, 0, 0], [1, 1, 0], [0, 1, 0], [3, 0, 0], [3, 1, 0]], "<f8")
    (tmp_path / "points").write_bytes(head + b"6(" + pts.tobytes() + b")\n")
    (tmp_path / "faces").write_bytes(head + b"3\n(" + struct.pack("<3i", 0, 4, 8) + b")\n8\n("
                                     + struct.pack("<8i", 0, 1, 2, 3, 1, 4, 5, 2) + b")\n")
    C = ST.wall_centres(tmp_path, 0, 2)
    assert np.allclose(C, [[0.5, 0.5, 0], [2, 0.5, 0]])
    assert np.allclose(ST.wall_centres(tmp_path, 1, 1), [[2, 0.5, 0]])
    assert ST.inside(C, {"spheres": [[2, 0.5, 0, 0.1]]}, None).tolist() == [False, True]
    # (face 7's one triangle is a long one: the first place lies on it, and nearer the middle of the small one beside it)
    tri = {"X": np.array([[[0, 0, 0], [30, 0, 0], [0, 1, 0]], [[0.9, 0.99, 0], [1.4, 0.99, 0], [0.9, 1.2, 0]], [[2, 0, -0.1], [2, 1, -0.1], [2, 0, 5.0]]]),
           "F": np.array([7, 8, 9])}
    assert ST.inside(C, {"faces": [7]}, tri).tolist() == [True, True] and ST.inside(C, {"faces": [8]}, tri).tolist() == [False, False]


# ------------------------------------------------------------------------------------------------- the spot
def test_the_spot_names_the_faces_the_parts_and_the_place(tmp_path):
    run = _run(tmp_path)
    _build(run, "b1", SIZE)
    got = _spot(run, "b1", [[99, 50, 1], [101, 50, 1], [20, 20, 0]])
    # (a place is one of its own bad cells, never a middle that may lie on nothing)
    assert got["at_mm"][0] in ([99, 50, 1], [101, 50, 1]) and [p["how_many"] for p in got["places"]] == [2, 1]
    assert set(got["faces"]) == {"F1", "F2"} and got["parts"] == ["P1", "P2"] and got["surface_kept"]
    assert FS.read(run / "builds" / "b1") == got


def test_the_triangles_near_a_place_and_across_from_it():
    from meshpipeline.cad.nearest_triangle import ahead, nearest, within
    t = np.array([[[0., 0, 0], [1, 0, 0], [0, 1, 0]], [[0, 0, 3], [1, 0, 3], [0, 1, 3]]])
    for p, d in (([.2, .2, -2], 2), ([2, 0, 0], 1), ([-1, 0, 0], 1), ([.5, -1, 0], 1), ([0, 3, 0], 2),
                 ([1, 1, 0], 0.5 ** .5), ([-1, .5, 0], 1)):
        assert nearest(np.array([p], float), t)[0][0] == pytest.approx(d), p
    assert [x.tolist() for x in within(np.array([[.2, .2, 1.], [.2, .2, 1.], [9, 9, 9]]), t, 2.5)] == [[0, 1], [0, 1], []]
    far = ahead(np.array([[.2, .2, 1.], [.2, .2, 1.], [5, 5, 1.]]), np.array([[0, 0, 1.], [0, 0, -1], [0, 0, 1]]), t, 10.0)
    assert far[:2].tolist() == pytest.approx([2.0, 1.0]) and np.isinf(far[2])


# ------------------------------------------------------------------------------------------------- the fixes
def test_layers_at_a_spot_go_on_from_the_snapped_mesh(tmp_path):
    run = _run(tmp_path)
    _build(run, "b1", SIZE, ["castellated", "snapped"])
    _spot(run, "b1", [[100, 50, 0]])
    ctl = [*SIZE, {"id": "C2", "op": "fix_spot", "base": "b1", "how": "layers", "count": 1}]
    text, plan, rows = _fix(run, _build(run, "b2", ctl), ctl)
    assert text == DICT and plan["from"] == "snapped"
    assert plan["areas"][0]["layers"] == 1 and plan["areas"][0]["spheres"] == [[0.1, 0.05, 0, 0.01]]
    assert "1 layers round 1 place(s), 10 mm" in rows[0]["note"]
    assert (run / "builds/b2/case/snappy_stages/snapped.tgz").is_file()


def test_the_mesh_kept_as_it_is_is_the_one_of_the_stop_not_one_whose_faces_were_closed_since(tmp_path):
    """A can's stop, 22 Dec: "the mesh kept as it is, its flagged faces with it" handed over the mesh of a try to close them."""
    run, close, keep = _run(tmp_path), {"id": "C2", "op": "fix_spot", "how": "close"}, {"id": "C3", "op": "fix_spot", "how": "as_is"}
    done = {"b1": SIZE, "b2": [*SIZE, {**close, "base": "b1"}]}
    for k, (name, ctl) in enumerate(done.items()):
        case = _build(run, name, ctl)
        (case / "constant" / "polyMesh").mkdir()
        (case / "constant" / "polyMesh" / "owner").write_text(name)
        np.savez(case.parent / "mesh_facts.npz", C=np.zeros((1, 3)))
        os.utime(case.parent / "plan.json", (k, k))
    for asked, base in (([{**keep, "base": "b1"}], "b1"), ([{**close, "base": "b1"}, {**keep, "base": "b2"}], "b2"),
                        ([{**close, "base": "b1"}, {**close, "base": "b2"}], "b2")):
        assert FS.start_of(run, [*SIZE, *asked]) == ("finished", run / "builds" / base / "case")


def test_finer_cells_at_a_spot_change_only_that_region(tmp_path):
    run = _run(tmp_path)
    _build(run, "b1", SIZE, ["castellated", "snapped"])
    ctl = [*SIZE, {"id": "C2", "op": "fix_spot", "base": "b1", "how": "cells", "size_mm": 0.5,
                   "where": [{"point": [100, 50, 0], "radius_mm": 5}]}]
    text, plan, _rows = _fix(run, _build(run, "b2", ctl), ctl)
    assert "fix0s0 { mode inside; levels ((1e15 5)); }" in text and "radius 0.005" in text      # 2 mm halved twice
    assert "minVol 1.25e-14" in text and int(text.split("maxGlobalCells ")[1].split(";")[0]) > 1000
    assert plan["from"] in ("", "castellated")


def test_a_stage_that_crashed_says_its_own_words_not_the_launchers():
    bar = "-" * 74
    end = f"{bar}\nPrimary job  terminated normally, but 1 process returned\na non-zero exit code.\n{bar}\n{bar}\n" \
          f"mpirun noticed that process rank 3 with PID 0 on node x exited on signal 11 (Segmentation fault).\n{bar}\n"
    assert ST.last_words("Edge intersection testing:\n  Handling points ...\n" + end) == \
        "the last it did: Handling points ...; it ended on signal 11 (Segmentation fault)"
    fatal = "[2] \n[2] --> FOAM FATAL ERROR: (openfoam-2412)\n[2] cell 7 has no anchor\n[2] \n[2]     From hexRef8\n[2] \nFOAM parallel run aborting\n"
    assert ST.last_words("Refining\n" + fatal + end) == "--> FOAM FATAL ERROR: (openfoam-2412) cell 7 has no anchor From hexRef8"


def test_a_stage_that_crashed_says_no_place_it_does_not_know_and_goes_on_from_the_stage_before(tmp_path, monkeypatch):
    from meshpipeline.engineer import surface_fix
    from meshpipeline.engineer.routes import foam_cfd as FC
    from meshpipeline.engineer.routes.base import BuildResult
    run = _run(tmp_path)
    (run / "scene" / "scene.json").write_text(json.dumps({"faces": [{"id": "F1", "parts": ["P1"]}]}))
    monkeypatch.setattr(surface_fix, "on_surface", lambda s, n, **k: ([[1.0, 1, 0]], 7, ". The surface has crossings"))

    def build(self, run_dir, build_id, controls, *, stall_s=0):
        case = _build(run, build_id, controls, ["castellated", "snapped"])
        (case.parent / "plan.json").write_text(json.dumps({"controls": controls, "configured": GOT, "strategy": {}}))
        (case.parent / "native.json").write_text(json.dumps({"rc": 137, "fault_stage": "layered", "said": "killed",
                                                             "stages_kept": ["castellated", "snapped"]}))
        return BuildResult(build_id=build_id, ok=False, seconds=1.0, error="mpirun noticed")

    monkeypatch.setattr(FC.FoamCfd, "build", build)
    route = FC.SnappyCfd("x.step")
    assert not route.build(run, "b1", SIZE).ok
    spot = FS.read(run / "builds" / "b1")
    assert spot["why"] == "snappyHexMesh stopped while adding the wall layers: killed"
    assert spot["at_mm"] == [] and spot["faces"] == [] and spot["stages_kept"] == ["castellated", "snapped"]
    assert spot["faults_of_that_surface"] == [{"at_mm": [1, 1, 0], "how_many": 1}]
    ways = FS.ways(spot)
    assert not any(ways[h].cannot for h in ("go_on", "layers", "layer_check", "snap", "script"))
    assert "no finished mesh" in ways["as_is"].cannot and "no finished mesh" in ways["close"].cannot
    ctl = [*SIZE, {"id": "C2", **FS.own({"how": "go_on", "why": "x"}, spot), "base": "b1"}]
    text, plan, _rows = _fix(run, _build(run, "b2", ctl), ctl)
    assert text == DICT and plan == {"from": "snapped", "areas": [], "close": False}


def test_the_wall_cell_is_measured_at_the_spot_and_the_fix_is_sized_by_it(tmp_path):
    run = _run(tmp_path)
    case = _build(run, "b1", SIZE, ["castellated", "snapped"])
    C = np.array([[10.0 + 0.5 * k, 10, 0] for k in range(5)] + [[90.0 + 2 * k, 50, 0] for k in range(5)])
    np.savez(case.parent / "mesh_facts.npz", C=C, H=np.array([0.5] * 5 + [2.0] * 5))
    spot = _spot(run, "b1", [[11, 10, 0]])
    assert spot["wall_cell_there_mm"] == 0.5 and spot["wall_cell_asked_mm"] == 2.0
    fix = {"id": "C2", "op": "fix_spot", "base": "b1", "how": "cells"}
    ctl = [*SIZE, {**fix, "size_mm": 1.0}]
    with pytest.raises(RuntimeError, match="0.5 mm as built"):      # (coarser than what is there changes nothing)
        _fix(run, _build(run, "b2", ctl), ctl)
    ctl = [*SIZE, {**fix, "size_mm": 0.25}]
    text, _plan, rows = _fix(run, _build(run, "b3", ctl), ctl)
    assert "levels ((1e15 6))" in text and "radius 0.0025" in text and "were 0.5 mm as built" in rows[0]["note"]


def test_the_cells_there_are_the_ones_at_the_place_asked_not_at_the_stop(tmp_path):
    """b001_015 (22 Dec): told 5.98 mm, the stop's own place, for a box whose wall cells were 1.4 mm."""
    C = np.array([[10.0 + k, 10, 0] for k in range(5)] + [[90.0 + k, 10, 0] for k in range(5)])
    np.savez(tmp_path / "mesh_facts.npz", C=C, H=np.array([0.5] * 5 + [2.0] * 5), O=np.array([1] * 5 + [2] * 5))
    def there(**a):
        return FS.wall_there(tmp_path, {"spheres": [], "boxes": [], "faces": [], **a})
    assert there(spheres=[[0.012, 0.01, 0, 0.005]]) == [0.5] and there(boxes=[[0.095, 0.02, 0.001, 0.089, 0, -0.001]]) == [2.0]
    assert there(faces=[2]) == [2.0] and there(spheres=[[0.5, 0.5, 0, 0.001]]) == []


def test_cells_no_finer_than_the_ones_a_pulled_wall_was_cut_from_are_refused(tmp_path):
    run = _run(tmp_path)
    case = _build(run, "b1", SIZE, ["castellated", "snapped"])
    np.savez(case.parent / "mesh_facts.npz", C=np.array([[10.0 + k, 10, 0] for k in range(5)]), H=np.full(5, 4.1))
    assert _spot(run, "b1", [[11, 10, 0]])["wall_cell_there_mm"] == 4.1      # (2 mm asked: the snap pulled the faces there)
    ctl = [*SIZE, {"id": "C2", "op": "fix_spot", "base": "b1", "how": "cells", "size_mm": 1.9}]
    with pytest.raises(RuntimeError, match=r"2 mm as built \(their faces were pulled to 4.1 mm\).*finer means 1 mm"):
        _fix(run, _build(run, "b2", ctl), ctl)


@pytest.mark.parametrize("now, done", [(0.5, True), (2.0, False)])
def test_finer_cells_are_done_only_when_the_wall_there_came_out_finer(tmp_path, now, done):
    run = _run(tmp_path)
    case = _build(run, "b1", SIZE, ["castellated", "snapped"])
    C = np.array([[100.0 + k, 50, 0] for k in range(5)] + [[10.0 + k, 10, 0] for k in range(5)])
    np.savez(case.parent / "mesh_facts.npz", C=C, H=np.full(10, 2.0), O=np.ones(10, int))
    ctl = [*SIZE, {"id": "C2", "op": "fix_spot", "base": "b1", "how": "cells", "size_mm": 0.5,
                   "where": [{"point": [102, 50, 0], "radius_mm": 5}]}]
    case = _build(run, "b2", ctl)
    _text, _plan, rows = _fix(run, case, ctl)
    np.savez(case.parent / "mesh_facts.npz", C=C, H=np.array([now] * 5 + [2.0] * 5), O=np.ones(10, int))
    assert FS.cells_built(run, case.parent, ctl, rows)
    assert rows[0]["done"] is done and rows[0]["built"] == {"wall_cell_mm": now, "before_mm": 2.0}


def test_closing_flagged_faces_goes_on_from_the_finished_mesh(tmp_path):
    run = _run(tmp_path)
    case = _build(run, "b1", SIZE, ["castellated", "snapped"])
    poly = case / "constant" / "polyMesh"
    poly.mkdir(parents=True)
    (poly / "owner").write_text("the mesh")
    (case.parent / "mesh_facts.npz").write_bytes(b"x")
    (case / "snappyHexMesh.log").write_text("its log")
    ctl = [*SIZE, {"id": "C2", "op": "fix_spot", "base": "b1", "how": "close"}]
    new = _build(run, "b2", ctl)
    text, plan, _rows = _fix(run, new, ctl)
    assert text == DICT and plan == {"from": "finished", "areas": [], "close": True}
    assert (new / "snappyHexMesh.log").read_text() == "its log"
    assert ST.finished_back(new) and (new / "constant" / "polyMesh" / "owner").read_text() == "the mesh"
    # a layers fix after it makes the layers again from the snapped mesh, and the closing comes last
    ctl = [*ctl, {"id": "C3", "op": "fix_spot", "base": "b1", "how": "layers", "count": 0, "faces": ["F1"]}]
    _text, plan, _rows = _fix(run, _build(run, "b3", ctl), ctl)
    assert plan["from"] == "snapped" and plan["close"] and plan["areas"][0]["layers"] == 0


def test_a_fix_goes_on_only_from_a_mesh_made_from_the_same_commands(tmp_path):
    run = _run(tmp_path)
    _build(run, "b1", SIZE, ["castellated", "snapped"])
    fix = {"id": "C2", "op": "fix_spot", "base": "b1", "how": "layer_check"}
    assert FS.start_of(run, [*SIZE, fix])[0] == "snapped"
    assert FS.start_of(run, [{**SIZE[0], "size_mm": 3.0}, fix]) == ("", None)
    assert FS.start_of(run, [*SIZE, {**fix, "how": "snap", "tolerance": 3}])[0] == "castellated"
    assert FS.start_of(run, SIZE) == ("", None)


def test_a_fix_with_no_place_or_nothing_to_change_is_refused(tmp_path):
    run = _run(tmp_path)
    _build(run, "b1", SIZE)
    ctl = [*SIZE, {"id": "C2", "op": "fix_spot", "base": "b1", "how": "layers", "count": 0}]
    with pytest.raises(ValueError, match="say where"):
        _fix(run, _build(run, "b2", ctl), ctl)
    assert FS.problems({"how": "cells"}) and FS.problems({"how": "x"}) and FS.problems({"how": "snap"})
    assert not FS.problems({"how": "layers", "count": 0}) and not FS.problems({"how": "layer_check"})


def test_a_build_with_invalid_cells_stops_for_opus_instead_of_being_built_again(tmp_path, monkeypatch):
    from meshpipeline.engineer.routes import foam_cfd as FC
    from meshpipeline.engineer.routes.base import BuildResult
    run, calls = _run(tmp_path), []
    (run / "scene" / "scene.json").write_text(json.dumps({"faces": [{"id": "F1", "parts": ["P1"]}]}))

    def build(self, run_dir, build_id, controls, *, stall_s=0):
        calls.append(self.layer_check)
        case = run_dir / "builds" / build_id / "case"
        case.mkdir(parents=True, exist_ok=True)
        (case.parent / "plan.json").write_text(json.dumps({"controls": controls, "configured": GOT, "strategy": {}}))
        (case.parent / "native.json").write_text(json.dumps({"fault_stage": "layered", "stages_kept": ["snapped"]}))
        (case / "mesh_quality.json").write_text(json.dumps({"fatal": ["incorrectly oriented faces"],
                                                            "fatal_points": [[0.02, 0.02, 0]]}))
        np.savez(case.parent / "mesh_facts.npz", C=np.array([[20.0, 20, 0]]), H=np.array([0.25]))
        return BuildResult(build_id=build_id, ok=True, seconds=1.0)

    monkeypatch.setattr(FC.FoamCfd, "build", build)
    route = FC.SnappyCfd("x.step")
    looked = []
    monkeypatch.setattr("meshpipeline.engineer.surface_fix.at_places", lambda _f, at, cell: looked.append((at, cell)) or "")
    r = route.build(run, "b1", SIZE)
    spot = FS.read(run / "builds" / "b1")
    assert calls == [False] and not r.ok and "stopped at one spot" in r.error        # (one build: never a second one by itself)
    assert looked == [([[20, 20, 0]], 0.25)]         # (what is wrong on the surface: as near as the cells built there, not 2 mm)
    assert spot["faces"] == ["F1"] and spot["kind"] == "layered" and spot["at_mm"] == [[20, 20, 0]]
    route.build(run, "b2", [*SIZE, {"op": "fix_spot", "base": "b1", "how": "layer_check"}])
    assert calls == [False, True]


@pytest.mark.parametrize(("how", "ok"), [(None, False), ("as_is", True)])
def test_faces_openfoam_calls_too_skewed_stop_the_build_unless_opus_keeps_them(tmp_path, monkeypatch, how, ok):
    from meshpipeline.engineer.routes import foam_cfd as FC
    from meshpipeline.engineer.routes.base import BuildResult
    run = _run(tmp_path)
    (run / "scene" / "scene.json").write_text(json.dumps({"faces": [{"id": "F1", "parts": ["P1"]}]}))

    def build(self, run_dir, build_id, controls, *, stall_s=0):
        case = run_dir / "builds" / build_id / "case"
        (case / "constant" / "polyMesh").mkdir(parents=True)
        (case / "constant" / "polyMesh" / "owner").write_text("")
        (case.parent / "plan.json").write_text(json.dumps({"controls": controls, "configured": GOT, "strategy": {}}))
        (case.parent / "native.json").write_text(json.dumps({"fault_stage": "layered", "stages_kept": ["snapped"],
                                                             "skewed_before_layers": 1}))
        (case / "mesh_quality.json").write_text(json.dumps({"fatal": [], "skew_faces": 2, "max_skewness": 17.5,
                                                            "skew_points": [[0.02, 0.02, 0], [0.021, 0.02, 0]]}))
        return BuildResult(build_id=build_id, ok=True, seconds=1.0)

    monkeypatch.setattr(FC.FoamCfd, "build", build)
    route = FC.SnappyCfd("x.step")
    r = route.build(run, "b1", [*SIZE, *([{"op": "fix_spot", "base": "b0", "how": how}] if how else [])])
    assert r.ok is ok
    if ok:
        assert "2 faces stay more skewed" in r.notes[-1] and FS.read(run / "builds" / "b1") is None
        return
    spot = FS.read(run / "builds" / "b1")
    assert "2 faces more skewed than it allows (the worst 17.5)" in spot["why"] and "1 of the skewed ones" in spot["why"]
    assert spot["at_mm"] == [[20, 20, 0]] and spot["count"] == 2
    assert not any(FS.ways(spot)[h].cannot for h in ("as_is", "close", "layers", "layer_check", "snap", "size", "script"))


@pytest.mark.parametrize(("native", "error", "kind", "says", "kept"), [
    ({"rc": -1, "stalled": True, "fault_stage": "layered", "said": "no sign of life for 15 minutes, so it was stopped; the last it did: x",
      "stages_kept": ["castellated", "snapped"]}, "", "layered",
     "snappyHexMesh stopped while adding the wall layers: no sign of life for 15 minutes", ["castellated", "snapped"]),
    ({"rc": -1, "out_of_memory": True, "fault_stage": "castellated", "said": "the machine's memory was used up (120 of 128 GiB), so it was stopped"},
     "", "castellated", "memory was used up (120 of 128 GiB)", []),
    ({"rc": 139, "fault_stage": "surfaceFeatureExtract", "said": "it was killed by signal 11 (SIGSEGV)"}, "", "surfaceFeatureExtract",
     "surfaceFeatureExtract stopped while reading the part's sharp edges: it was killed", []),
    ({"rc": 1, "fault_stage": "reconstructParMesh", "said": "cannot open file", "stages_kept": ["castellated", "snapped", "layered"]}, "",
     "reconstructParMesh", "reconstructParMesh stopped while putting the cores' parts", ["castellated", "snapped", "layered"]),
    ({"rc": 0, "not_checked": "checkMesh did not finish: it was killed", "stages_kept": ["castellated", "snapped"]},
     "the mesh was made and is not judged: checkMesh did not finish: it was killed", "checkMesh", "is not judged: checkMesh did not finish",
     ["castellated", "snapped"])])
def test_every_way_a_run_can_end_is_a_stop_that_names_its_step_and_why(tmp_path, monkeypatch, native, error, kind, says, kept):
    from meshpipeline.engineer import surface_fix
    from meshpipeline.engineer.routes import foam_cfd as FC
    from meshpipeline.engineer.routes.base import BuildResult
    run = _run(tmp_path)
    (run / "scene" / "scene.json").write_text(json.dumps({"faces": [{"id": "F1", "parts": ["P1"]}]}))
    monkeypatch.setattr(surface_fix, "on_surface", lambda s, n, **k: ([[1.0, 1, 0]], 7, ". The surface has crossings"))

    def build(self, run_dir, build_id, controls, *, stall_s=0):
        case = _build(run, build_id, controls, kept)
        if native["rc"] == 0:
            (case / "constant" / "polyMesh").mkdir(parents=True)
            (case / "constant" / "polyMesh" / "owner").write_text("the mesh")
        (case.parent / "plan.json").write_text(json.dumps({"controls": controls, "configured": GOT, "strategy": {}}))
        (case.parent / "native.json").write_text(json.dumps(native))
        return BuildResult(build_id=build_id, ok=False, seconds=1.0, error=error or "mpirun noticed")

    monkeypatch.setattr(FC.FoamCfd, "build", build)
    r = FC.SnappyCfd("x.step").build(run, "b1", SIZE)
    spot = FS.read(run / "builds" / "b1")
    assert not r.ok and spot["kind"] == kind and says in spot["why"] and spot["stages_kept"] == kept
    assert spot["at_mm"] == []                               # (a program that stopped names no place)
    assert ("the_surface_it_was_given" in spot) == (kind not in FS.AFTER)
    ways = FS.ways(spot)
    assert set(ways) == {"as_is", "go_on", "close", "layers", "layer_check", "snap", "size", "script", "repair"}
    assert not ways["go_on"].cannot and not ways["script"].cannot
    # made again as it is, it goes on from the last good step, and a mesh that was made is not made again
    ctl = [*SIZE, {"id": "C2", **FS.own({"how": "go_on", "why": "x"}, spot), "base": "b1"}]
    _text, plan, _rows = _fix(run, _build(run, "b2", ctl), ctl)
    assert plan["from"] == ("finished" if native["rc"] == 0 else kept[-1] if kept else "")


def test_no_text_beside_a_tool_says_when_to_pick_it():
    spot = {"kind": "layered", "crashed": True, "at_mm": [[0, 0, 0]], "finished_mesh_kept": True}
    for how, way in FS.ways(spot).items():
        words = way.words(how).lower()
        assert not any(w in words for w in ("for a run", "try ", "best", "should", "prefer", "same way again", "when the", "use this")), how


def test_one_tool_serves_both_meshers_and_each_is_held_to_its_own_fixes():
    from meshpipeline.engineer import cfd_wall, spot, surface_fix
    from meshpipeline.engineer import controls as C
    from meshpipeline.engineer.routes import hexcore_spot as HCS
    from meshpipeline.engineer.routes.foam_cfd import CfMeshCfd, SnappyCfd
    from meshpipeline.engineer.routes.gmsh_fea import GmshFea
    from meshpipeline.engineer.routes.hexcore import HexCore
    assert SnappyCfd.fixer is FS and CfMeshCfd.fixer is surface_fix.CFMESH
    assert GmshFea.fixer is spot and HexCore.fixer is HCS
    assert {m.FILE for m in C.spot_modules()} == {cfd_wall.FILE}
    for m in C.spot_modules():
        assert {"OP", "HOWS", "problems", "read", "ways", "own", "step"} <= set(dir(m)) and m.OP == "fix_spot"
    assert FS.problems({"how": "finer_cells", "size_mm": 1}) and HCS.problems({"how": "snap", "tolerance": 2})
    assert not FS.problems({"how": "layers", "count": 0})
    assert spot.problems({"how": "layers", "count": 0}) and spot.problems({"how": "remesh", "faces": ["F1"]})
    assert not spot.problems({"how": "fill_with", "volume_mesher": "hxt"})
    # everything any of them does can be asked for with the one tool
    from meshpipeline.engineer.tools import ACT
    tool = next(t["function"] for t in ACT if t["function"]["name"] == "fix_spot")
    assert tool["description"].startswith(FX.SAYS) and "enum" not in tool["parameters"]["properties"]["how"]      # (a stop says its ways)


def test_fixes_that_get_nowhere_are_counted():
    a = {"kind": "layered", "faces": ["F1"], "count": 5}
    assert FX.same_stop(a, a)
    assert not FX.same_stop(a, {**a, "count": 3}) and not FX.same_stop(a, {**a, "kind": "snapped"})


@pytest.mark.parametrize("cell", [2.0, 1.9916, 0.4043, 7.77])
def test_the_size_told_as_finer_works_when_it_is_typed_back(cell):
    got = {**GOT, "domain_max": [0.08 * cell] * 3}
    assert FS.wall_cell_mm(got) == pytest.approx(cell)
    for built in (cell, 0.8 * cell, 1.3 * cell, 0.52 * cell):
        why = FS.halved({"size_mm": 3 * cell}, [built], got)[2]
        told = float(why.split("finer means ")[1].split(" mm")[0])
        _level, size, no = FS.halved({"size_mm": told}, [built], got)
        assert not no and size == pytest.approx(told, rel=1e-3)


def test_a_surface_that_only_sizes_cells_is_never_taken_for_a_patch(tmp_path):
    from meshpipeline.engines.snappy.snappy_runner import review_geometry_stls
    run = _run(tmp_path)
    _build(run, "b1", SIZE)
    fix = {"id": "C2", "op": "fix_spot", "base": "b1", "how": "cells", "size_mm": 1.0, "faces": ["F1"]}
    case = _build(run, "b2", [*SIZE, fix])
    tri = case / "constant" / "triSurface"
    (tri / "wall.stl").write_text("solid wall\nendsolid wall\n")
    d = case / "system" / "snappyHexMeshDict"
    d.write_text(DICT.replace("  refinementRegions", "  refinementSurfaces { wall { level (3 3); } }\n  refinementRegions"))
    text, _plan, _rows = _fix(run, case, [*SIZE, fix])
    assert 'file "refine/fix0.stl"' in text and (tri / "refine" / "fix0.stl").is_file()
    assert [f.name for f in tri.glob("*.stl")] == ["wall.stl"]
    (tri / "another.stl").write_text("x")                        # (whatever else lies there: the case names its patches)
    assert [f.name for f in review_geometry_stls(case, True)] == ["wall.stl"] == [f.name for f in review_geometry_stls(case)]
