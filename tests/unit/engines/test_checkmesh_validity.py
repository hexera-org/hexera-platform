# Responsibility: Verify that what checkMesh v2412 calls invalid is invalid in every OpenFOAM-family engine (VER-1, SW-1):
# zero-area faces and non-orthogonality errors (the two the engines missed on delivered board meshes) and the rest of
# checkMesh's validity failures land in quality["fatal"]; skewness and other quality failures do not; "... OK." lines never do.
# No OpenFOAM runs: checkMesh's own text from the delivered manifold mesh (board batch 3) is fed to each engine's reader.
from __future__ import annotations

import importlib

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
_SKEW_ONLY = "\n".join(ln for ln in _INVALID.splitlines()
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
