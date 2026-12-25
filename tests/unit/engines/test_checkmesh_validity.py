# Responsibility: Verify that what checkMesh v2412 calls invalid is invalid in every OpenFOAM-family engine (VER-1, SW-1):
# zero-area faces and non-orthogonality errors (the two the engines missed on delivered board meshes) and the rest of
# checkMesh's validity failures land in quality["fatal"]; skewness and other quality failures do not; "... OK." lines never do.
# No OpenFOAM runs: checkMesh's own text from the delivered manifold mesh (board batch 3) is fed to each engine's reader.
from __future__ import annotations

import importlib
import json

import pytest

from meshpipeline.engines.checkmesh_validity import failed_lines, fatal_defects

#: checkMesh v2412 on the cfMesh manifold the board's batch 3 got delivered (1,059,052 cells), its own lines
_INVALID = """Check mesh...
Mesh stats
    points:           1170376
    faces:            3287547
    internal faces:   3088767
    cells:            1059052
    faces per cell:   6.02078
Checking topology...
    Boundary definition OK.
    Cell to face addressing OK.
    Point usage OK.
    Upper triangular ordering OK.
    Face vertices OK.
    Number of regions: 1 (OK).
Checking geometry...
    Overall domain bounding box (-0.018023 -0.018032 -0.0030048) (0.0180366 0.0180327 0.126504)
    Boundary openness (2.31398e-16 4.64219e-16 -2.38329e-16) OK.
    Max cell openness = 1.23229e-14 OK.
    Max aspect ratio = 47.6714 OK.
 ***Zero or negative face area detected.  Minimum area: 0
  <<Writing 2 zero area faces to set zeroAreaFaces
    Min volume = 1.19852e-19. Max volume = 1.42593e-10.  Total volume = 3.77688e-05.  Cell volumes OK.
    Mesh non-orthogonality Max: 118.682 average: 8.2824
   *Number of severely non-orthogonal (> 70 degrees) faces: 109.
 ***Number of non-orthogonality errors: 2.
  <<Writing 111 non-orthogonal faces to set nonOrthoFaces
    Face pyramids OK.
 ***Max skewness = 6.08027, 2 highly skew faces detected which may impair the quality of the results
  <<Writing 2 skew faces to set skewFaces
    Coupled point location match (average 0) OK.

Failed 3 mesh checks.

End
"""

#: the same mesh with only the quality failure left: skewness is quality, never validity
_SKEW_ONLY = "\n".join(ln for ln in _INVALID.replace("Failed 3 mesh checks.", "Failed 1 mesh checks.").splitlines()
                       if "Zero or negative face area" not in ln and "non-orthogonality errors" not in ln)


def test_the_delivered_manifold_is_invalid_by_checkmesh_s_own_lines():
    assert fatal_defects(_INVALID) == ["zero-area faces", "faces 90 degrees or more out of square"]
    assert len(failed_lines(_INVALID)) == 3


def test_skewness_alone_is_quality_and_ok_lines_are_never_defects():
    # "Upper triangular ordering OK.", "Point usage OK.", "Face pyramids OK." name checks that passed
    assert fatal_defects(_SKEW_ONLY) == []


@pytest.mark.parametrize("line, label", [
    (" ***Zero or negative cell volume detected.  Minimum negative volume: -1e-15, Number of negative volume "
     "cells: 3", "negative-volume cells"),
    (" ***Error in face pyramids: 4 faces are incorrectly oriented.", "incorrectly oriented faces"),
    (" ***Open cells found, max cell openness: 1, number of open cells 2", "open cells"),
    (" ***Faces not in upper triangular order.", "faces out of upper-triangular order"),
    (" ***Unused points found in the mesh, number unused by faces: 6 number unused by cells: 6",
     "unused points"),
    (" ***Zero or negative face area detected.  Minimum area: 0", "zero-area faces"),
    (" ***Number of non-orthogonality errors: 5.", "faces 90 degrees or more out of square"),
])
def test_every_checkmesh_validity_failure_is_fatal(line, label):
    assert label in fatal_defects("Checking geometry...\n" + line + "\nFailed 1 mesh checks.\n")


@pytest.mark.parametrize("line", [
    " ***Max skewness = 51.1603, 6 highly skew faces detected which may impair the quality of the results",
    " ***High aspect ratio cells found, Max aspect ratio: 1520, number of cells 4",
    " ***Cells with small determinant (< 0.001) found, number of cells: 12",
    " ***Faces with small interpolation weight (< 0.05) found, number of faces: 3",
])
def test_checkmesh_quality_failures_are_not_validity(line):
    assert fatal_defects("Checking geometry...\n" + line + "\nFailed 1 mesh checks.\n") == []


class _Proc:
    def __init__(self, out: str):
        self.stdout, self.stderr, self.returncode = out, "", 0


@pytest.mark.parametrize("engine", ["snappy", "cfmesh", "netgen", "snappy_multiregion"])
def test_each_openfoam_engine_reads_the_delivered_manifold_as_invalid(engine, tmp_path, monkeypatch):
    fx = importlib.import_module(f"meshpipeline.engines.{engine}.foam_exec")
    monkeypatch.setattr(fx, "scan_case_dicts", lambda ws: "")
    monkeypatch.setattr(fx, "run_guarded", lambda *a, **k: _Proc(_INVALID))
    q = fx.check_mesh(tmp_path)
    assert q["cells"] == 1059052 and q["max_non_ortho"] == 118.682
    assert q["fatal"] == ["zero-area faces", "faces 90 degrees or more out of square"]


def test_snapgrid_reads_the_delivered_manifold_as_invalid():
    from meshpipeline.engines.snapgrid.native import parse_check_mesh
    assert parse_check_mesh(_INVALID)["fatal"] == ["zero-area faces", "faces 90 degrees or more out of square"]


def test_the_long_cells_of_a_thin_wall_layer_are_no_missed_check():
    from meshpipeline.engines.checkmesh_validity import missed
    thin = {"mesh_ok": False, "failed_checks": 1, "failed_check_names": ["High aspect ratio cells found"]}
    assert missed(thin) == 0 == missed({"mesh_ok": True, "failed_checks": 0}) == missed({})
    assert missed({**thin, "failed_checks": 2, "failed_check_names": [*thin["failed_check_names"], "Max skewness"]}) == 1
    # a check with no name, and one that did not finish, are never let through
    assert missed({"mesh_ok": False}) == 1 == missed({"mesh_ok": False, "failed_checks": 1})
    assert missed({"mesh_ok": False, "failed_checks": 1, "failed_check_names": ["the mesh check did not finish"]}) == 1


def test_the_hex_core_stops_at_what_a_mesh_misses_and_never_at_its_thin_layers(tmp_path, monkeypatch):
    from meshpipeline.engines.bodyfit import spot_fill as SF
    said = "***High aspect ratio cells found, Max aspect ratio: 2358.1, number of cells 40\n"
    more = "***Max skewness = 7.2, 3 highly skew faces detected\n"
    got = {}
    monkeypatch.setattr(SF, "_stop", lambda ws, spec, record, kind, why, at, log, **k: got.update(kind=kind, why=why))
    from meshpipeline.engines.bodyfit import bad_cells as BC
    monkeypatch.setattr(BC, "missed", lambda ws, names, *a: got.update(names=names) or [])
    (tmp_path / "log.checkMesh").write_text(said + more)
    SF._bad_cells(tmp_path, {}, {}, {"mesh_ok": False, "route": "P"}, [])
    assert got["kind"] == "cells" and "aspect" not in got["why"].lower() and "skewness" in got["why"]


def test_the_worst_aspect_ratio_is_read_past_checkmeshs_own_bar_too():
    """Over 1,000 checkMesh writes the number in its failure line alone; it was lost there, where it says most. With open cells in the
    mesh it writes none, and none is made up."""
    from meshpipeline.engines.bodyfit.spot_rework import aspect_in
    from meshpipeline.engines.snapgrid.native import parse_check_mesh
    for line, worst in ((" ***High aspect ratio cells found, Max aspect ratio: 1520.25, number of cells 4", 1520.25),
                        ("    Max aspect ratio = 47.6714 OK.", 47.6714)):
        assert aspect_in(line) == parse_check_mesh(line)["max_aspect_ratio"] == worst
    open_cells = (" ***Open cells found, max cell openness: 1, number of open cells 136\n"
                  "  <<Writing 5 cells with high aspect ratio to set highAspectRatioCells\n")
    assert aspect_in(open_cells) is None and "max_aspect_ratio" not in parse_check_mesh(open_cells)


def _read(engine: str, out: str, ws, monkeypatch) -> dict:
    from meshpipeline.engines import watched_step
    fx = importlib.import_module(f"meshpipeline.engines.{engine}.foam_exec")
    monkeypatch.setattr(fx, "scan_case_dicts", lambda _ws: "")
    monkeypatch.setattr(watched_step, "run_captured", lambda *_a, **_k: _Proc(out))
    monkeypatch.setattr(fx, "run_guarded", lambda *_a, **_k: _Proc(out), raising=False)
    return fx.check_mesh(ws)


def test_the_faces_past_90_degrees_are_counted_with_those_past_70(tmp_path, monkeypatch):
    """checkMesh counts them in a line of their own: 109 past 70 and 2 past 90 are 111, as it writes to its set."""
    assert _read("bodyfit", _INVALID, tmp_path, monkeypatch)["severe_non_ortho_faces"] == 111


@pytest.mark.parametrize("engine", ["bodyfit", "snappy", "snappy_multiregion"])
def test_an_angle_of_a_millionth_of_a_degree_is_not_read_as_one_degree(engine, tmp_path, monkeypatch):
    square = _INVALID.replace("Max: 118.682", "Max: 1.20741829727e-06")
    assert _read(engine, square, tmp_path, monkeypatch)["max_non_ortho"] == 1.20741829727e-06


# --------------------------------------------------------------------------------- every line, by one reading, everywhere
#: EVERY FAILED LINE CHECKMESH v2412 CAN WRITE, as it begins in its own programs, and what it makes of the mesh: "said" is about shape
#: alone, "holds" keeps the mesh back
LINES = {
    "Max skewness ": "said", "High aspect ratio cells found": "said", "Cells with small determinant ": "said", "Concave cells ": "said",
    "Faces with small interpolation weight ": "said", "Faces with small volume ratio ": "said",
    # no mesh a solver reads: cells, faces and points that are wrong in themselves
    "Open cells found": "holds", "Zero or negative cell volume detected": "holds", "Zero or negative face area detected": "holds",
    "Error in face pyramids": "holds", "Error in face tets": "holds", "Number of non-orthogonality errors": "holds",
    "Faces not in upper triangular order": "holds", "Unused points found in the mesh": "holds", "Cells with invalid face labels found": "holds",
    # its outside is not closed, or its patches and zones do not fit it
    "Boundary openness ": "holds", "Boundary definition is in error": "holds", "Problem with boundary patch ": "holds",
    "Duplicate boundary patch ": "holds", "Problem with faceZone ": "holds", "Problem with pointZone ": "holds",
    "Inconsistent patches across processors": "holds", "Inconsistent zones across processors": "holds",
    # a flat or a wedge case that is none
    "Total number of faces on empty patches": "holds", "Number of edges not aligned with or perpendicular to ": "holds",
    "Wedge patch ": "holds", "Wedges do not have the same axis": "holds", "Cannot find opposite wedge for wedge ": "holds"}
#: ... and one nobody has read before
NEVER_SEEN = "Cells with something new about them found, number of cells: 3"


def _records(line: str) -> list[dict]:
    """A record of a mesh that failed on this line alone, in every form one is kept in: nothing in its fatal list."""
    bare = {"mesh_ok": False, "cells": 10, "fatal": [], "failed_checks": 1}
    return [{**bare, "failed": [{"said": line, "invalid": False, "count": 3}]}, {**bare, "checkmesh_failed": [line]},
            {**bare, "failed_check_names": [line.split(":")[0]]}]


@pytest.mark.parametrize("line, verdict", [*LINES.items(), (NEVER_SEEN, "holds")])
def test_a_failed_line_holds_the_mesh_back_unless_it_is_known_to_be_about_shape_alone(line, verdict):
    from meshpipeline.engineer import ready_mesh as RM
    from meshpipeline.engines import cfd_engineer as CE
    from meshpipeline.engines import check_stops as CS
    from meshpipeline.engines import checkmesh_validity as CV
    told, holds = line.strip(), verdict == "holds"
    assert len(LINES) == 28 and sum(v == "said" for v in LINES.values()) == len(CV.SHAPE_ONLY)
    for shown in (line, f"{line} 0.5, number of faces: 3"):
        assert bool(fatal_defects(f"Checking geometry...\n ***{shown}\nFailed 1 mesh checks.\n")) is holds
    for q in _records(line):
        assert bool(CV.faults(q)) is holds and bool(CV.with_faults(q)["fatal"]) is holds, q
    stop = CS.stops(_records(line)[0])
    assert stop is not None and stop.valid is not holds and stop.checks[0]["invalid"] is holds
    # the product's own check: held back with checkMesh's words, or told with them (a skewness and an aspect ratio by their figure)
    rows = CE.final_check({}, {"quality": {"mesh_ok": False, "inverted": 0, "checkmesh_failed": [line]}})
    assert RM.ready({"ok": True, "mesh_path": "m", "final_check": rows}) is not holds
    assert told.startswith(("Max skewness", "High aspect")) or told in rows[0]["words"], rows
    assert bool(rows and not rows[0].get(RM.SAID_ONLY)) is holds


def test_a_check_with_no_line_of_its_own_holds_the_mesh_back():
    from meshpipeline.engines.checkmesh_validity import UNNAMED, faults
    skewed = {"mesh_ok": False, "max_skewness": 7.0}
    for q in ({"mesh_ok": False}, {"mesh_ok": False, "failed_checks": 1}, {"mesh_ok": False, "failed_checks": 1, "max_non_ortho": 80.0},
              {"mesh_ok": False, "failed_checks": 2, "failed_check_names": ["Max skewness"]}, {**skewed, "failed_checks": 2}):
        assert faults(q) == [UNNAMED], q
    for q in ({}, {"mesh_ok": True, "failed_checks": 0}, skewed, {**skewed, "failed_checks": 1}, {"mesh_ok": False, "max_non_ortho": 80.0},
              {"mesh_ok": False, "failed_checks": 2, "failed_check_names": ["Max skewness", "High aspect ratio cells found"]}):
        assert faults(q) == [], q
    assert fatal_defects("Checking geometry...\n ***Max skewness = 7, 3 highly skew faces detected\nFailed 2 mesh checks.\n") == [UNNAMED]
    # a check that did not finish is that alone, and a fault that is named already is not told a second time by its line
    died = {"mesh_ok": False, "fatal": ["checkMesh did not finish"], "check_unmeasured": True, "failed_check_names": ["the mesh check did not finish"]}
    assert faults(died) == ["checkMesh did not finish"]
    assert faults({"mesh_ok": False, "fatal": [NEVER_SEEN], "failed_checks": 1, "failed_check_names": [NEVER_SEEN.split(":")[0]]}) == [NEVER_SEEN]


@pytest.mark.parametrize("engine", ["snappy", "cfmesh", "netgen", "bodyfit"])
def test_a_record_written_before_a_line_was_known_is_read_as_one_written_now(engine, tmp_path):
    """A run taken up again: the mesh and its record lie there from another version."""
    fx = importlib.import_module(f"meshpipeline.engines.{engine}.foam_exec")
    for q in _records(NEVER_SEEN):
        (tmp_path / "mesh_quality.json").write_text(json.dumps(q))
        assert fx.check_mesh(tmp_path)["fatal"][0].startswith("Cells with something new about them found")
    said = {**_records("Max skewness = 7")[0], "regions": 1}
    (tmp_path / "mesh_quality.json").write_text(json.dumps(said))
    assert fx.check_mesh(tmp_path) == said


@pytest.mark.parametrize("engine", ["snappy", "cfmesh", "netgen"])
def test_every_failed_line_is_told_with_its_number_and_its_places(engine, tmp_path, monkeypatch):
    from meshpipeline.engines import check_stops as CS
    from meshpipeline.engines import fatal_places as FP
    fx, flat = importlib.import_module(f"meshpipeline.engines.{engine}.foam_exec"), "Cells with small determinant (< 0.001) found, number of cells: 2"
    monkeypatch.setattr(fx, "scan_case_dicts", lambda ws: "")
    monkeypatch.setattr(FP, "places_of", lambda ws, named, bashrc: ([[0.1, 0.2, 0.3]] if named[0][1] == "newCells" else [[0.4, 0.5, 0.6]], ""))
    for line, name, at in ((NEVER_SEEN, "newCells", [0.1, 0.2, 0.3]), (flat, "underdeterminedCells", [0.4, 0.5, 0.6])):
        out = f"Checking geometry...\n ***{line}\n  <<Writing 3 cells to set {name}\n\nFailed 1 mesh checks.\n\nEnd\n"
        monkeypatch.setattr(fx, "run_guarded", lambda *a, _out=out, **k: _Proc(_out))
        q = fx.check_mesh(tmp_path)
        stop = CS.stops(q)
        assert stop is not None and stop.at == [at] and line in stop.words and stop.count == (2 if line == flat else 3), stop
        assert q["fatal"] == ([] if line == flat else [line]) and stop.valid is (line == flat) and "fatal_unplaced" not in q
