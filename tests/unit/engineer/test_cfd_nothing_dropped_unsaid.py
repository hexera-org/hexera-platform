# Responsibility: Verify that what the flow meshers could not measure, held back or lost is told with the build, and that an
#   opening the mesh has no face of, or a boundary that can not be read, is a stop.
# Boundaries: small files written here; no OpenFOAM.
# Collaborates with: engineer/routes/foam_cfd.py, engines/snappy/{snappy_runner,count_case}.py, engines/thin_body.py.
from __future__ import annotations

import json
from pathlib import Path

import pytest

from meshpipeline.engineer.routes import foam_cfd as FC


def test_an_opening_the_mesh_has_no_face_of_is_a_fault_of_the_mesh_at_its_place(tmp_path):
    from meshpipeline.engines.bodyfit.internal import STAGING_FACT
    (tmp_path / STAGING_FACT).parent.mkdir(parents=True, exist_ok=True)
    (tmp_path / STAGING_FACT).write_text(json.dumps({"openings": {
        "side port": {"centroid": [0.1, 0.0, 0.2]}, "in": {"centroid": [0, 0, 0]}, "out": {"centroid": [1, 0, 0]}}}))
    plan = {"ports": [{"name": n, "role": "outlet"} for n in ("in", "out", "side_port")]}
    q = {"mesh_ok": True, "fatal": []}
    assert FC._closed_openings(tmp_path, plan, q, [{"name": "in", "n_faces": 9}, {"name": "out", "n_faces": 4}, {"name": "side_port", "n_faces": 0}]) == ["side_port"]
    assert q["fatal"] == ["no face of the opening side_port"] and q["mesh_ok"] is False
    assert q["fatal_points"] == [[0.1, 0.0, 0.2]] and q["fatal_count"] == 1
    # (a patch snappyHexMesh dropped altogether is the same thing; a whole mesh has nothing added)
    q = {"mesh_ok": True}
    assert FC._closed_openings(tmp_path, plan, q, [{"name": "in", "n_faces": 9}]) == ["out", "side_port"]
    q = {"mesh_ok": True}
    assert not FC._closed_openings(tmp_path, plan, q, [{"name": n, "n_faces": 1} for n in ("in", "out", "side_port")]) and q == {"mesh_ok": True}


def test_a_boundary_that_can_not_be_read_stops_the_build(tmp_path, monkeypatch):
    from meshpipeline.cad import stl_io
    from meshpipeline.engines.bodyfit.internal import FLUID_BOUNDARY
    (tmp_path / FLUID_BOUNDARY).parent.mkdir(parents=True, exist_ok=True)
    (tmp_path / FLUID_BOUNDARY).write_text("solid wall")

    def broken(_p):
        raise ValueError("the file ends in a facet")
    monkeypatch.setattr(stl_io, "read_stl_solids", broken)
    with pytest.raises(RuntimeError, match="could not be read: ValueError: the file ends in a facet"):
        FC._Inside._patch_files(object.__new__(FC._Inside), tmp_path, {"stls": {"wall": "wall.stl"}})


def test_an_opening_too_small_for_its_cells_is_told_by_name():
    from meshpipeline.engines.snappy.snappy_runner import _port_levels
    told: list[str] = []
    lv = _port_levels(base_cell=0.032, default_level=2, smin=2, port_sizes={"p1": 0.0005, "p2": 0.1}, names={"p1": "bleed"}, told=told)
    assert lv["p1"] == 6 and len(told) == 1, "only the one held back"
    assert told[0].startswith("The opening bleed is 0.5 mm wide and has cells of 0.5 mm, about 1 across it")


def test_thin_parts_that_could_not_be_measured_are_told(tmp_path):
    from meshpipeline.engines import thin_body as TB
    said: list[str] = []
    assert TB.for_stl(tmp_path / "none.stl", wall_cell=1.0, budget_cells=1e6, said=said) is None
    assert len(said) == 1 and said[0].startswith("how thin the part is could not be measured (")


@pytest.mark.parametrize("log, why", [("", "it did not finish; it wrote nothing"),
                                      ("Reading\nFOAM FATAL ERROR: no\n\n", "it did not finish; the last it wrote: FOAM FATAL ERROR: no")])
def test_a_first_look_that_gave_no_count_is_told_with_the_size(tmp_path, monkeypatch, log, why):
    from meshpipeline.engines.snappy import count_case as CC
    rec = {"flow": "external", "asked": 1000, "quote": "", "ratio": 1.0, "known": False, "tries": [], "wall_m": 0.004, "estimated": 900.0}
    monkeypatch.setattr(CC, "case_at", lambda ws, r, h: {"wall_cell_m": h, "estimated_cells": 1000.0})
    (tmp_path / "firstLook.log").write_text(log)
    drive = CC.Drive(tmp_path, rec)
    drive.looked(tmp_path / "firstLook.log")
    assert rec["not_looked"] == why
    assert why in CC.words(CC.outcome(tmp_path))


@pytest.mark.parametrize("line, told", [
    ("No cells marked for refinement since reached limit 1500000.", "at the limit of its case, 1,500,000 cells: some places are coarser"),
    ("Reached refinement limit.", "at the limit of its case: some places are coarser"),
    ("Refined mesh in = 2 s", "")])
def test_a_mesh_cut_short_at_its_cell_limit_is_told(tmp_path: Path, line, told):
    from meshpipeline.engines.snappy.snappy_runner import cut_short
    assert cut_short(tmp_path) == ""
    (tmp_path / "snappyHexMesh.log").write_text(f"Surface refinement iteration 3\n{line}\n")
    assert told in cut_short(tmp_path) and bool(cut_short(tmp_path)) is bool(told)
