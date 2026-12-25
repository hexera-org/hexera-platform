# Responsibility: Verify every solver file names the file the user uploaded, whatever the copy it was made from is called: a solid, a thin
#   part and a flat section, by the build's own job.
# Boundaries: real gmsh builds and the real write_delivery; the run's own maker of a route is test_plane_2d's whole run.
from __future__ import annotations

from pathlib import Path

import pytest

from meshpipeline.application import engineer_part as EP
from meshpipeline.cad.part_name import in_a_deck
from meshpipeline.engineer import mesh_as as MA
from meshpipeline.engineer.part_input import PartInput
from meshpipeline.engines import fea_engineer as FE

pytest.importorskip("gmsh")


@pytest.mark.parametrize("upload, said", [
    ("bracket_v2-final.STEP", "bracket_v2-final.STEP"), ("C:\\parts\\Träger 2.step", "Trager 2.step"),
    ("支架.step", "__.step"), ("a\nb.step", "a_b.step"), ("", "")])
def test_a_name_is_one_plain_line(upload, said):
    assert in_a_deck(upload) == said


@pytest.mark.parametrize("as_, files", [
    ("solid", ("mesh.inp", "mesh.bdf", "mesh.cdb")), (MA.SHEET, ("shell.inp", "shell.bdf", "shell.cdb")),
    (MA.PLANE_STRESS, ("mesh.inp",))])
def test_every_solver_file_names_the_upload(tmp_path, as_, files):
    from tests.unit.engineer.test_plane_2d import _part
    make, _name, _check = EP._route_for(tmp_path, "s1", "o", {"original_filename": "Träger 2.step"}, "fea")
    route = make(PartInput(str(_part(tmp_path, "intake_copy")), "cad", 1.0))
    run, ws = tmp_path / "run", tmp_path / "ws"
    ws.mkdir()
    route.scene(run)
    controls = [{"id": "C1", "op": "size", "where": ["all"], "size_mm": 6.0},
                *([] if as_ == "solid" else [{"id": "C2", "op": "mesh_as", "where": ["all"], "as": as_}])]
    got = route.build(run, "b1", controls)
    assert got.ok, got.error
    FE.write_delivery(ws, Path(got.mesh_path), controls=controls, report="")
    texts = {f.name: f.read_text(encoding="utf-8", errors="replace") for f in ws.rglob("*") if f.suffix in (".inp", ".bdf", ".cdb")}
    assert set(files) <= set(texts), sorted(texts)
    for name, text in texts.items():
        assert "Source: Trager 2.step\n" in text and "intake_copy" not in text, name
