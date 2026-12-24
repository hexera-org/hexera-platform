# Responsibility: Verify CFDREQ-45 on the engineer's route (wave 11, lead decision 3): a commanded cfMesh wall cell far
#   coarser than the product's rule (more than EXTERNAL_SIZE_FLOOR_MULTIPLE times it) is built as commanded and the
#   rule's floor comes back to the engineer as a fact; nothing is coarsened silently; the applied row says the wall
#   cell the case was written with.
# Boundaries: cfmesh_runner.external_size_floor on plain numbers; configure_mesh on a staged cube (no mesher runs);
#   engineer/routes/foam_cfd.CfMeshCfd's rows.
from __future__ import annotations

from pathlib import Path

import pytest

from meshpipeline.engines.cfmesh import cfmesh_runner as R


def test_a_commanded_wall_far_coarser_than_the_rule_stands_and_the_floor_is_said_as_a_fact():
    # the site's aircraft: 35 mm wall cells commanded where the rule gives about 1.6 mm
    s = {"wall_cell": 0.035, "max_cell_factor": 4}
    said = R.external_size_floor(s, rule_wall=0.0016)
    assert s == {"wall_cell": 0.035, "max_cell_factor": 4}
    assert said == ("The sizing rule's floor for this body's wall cell is 6.4 mm (4 x the rule's 1.6 mm); the "
                    "commanded 35 mm is coarser by 5.47 x and is built as commanded")


def test_a_wall_at_or_finer_than_the_floor_says_nothing():
    for w in (0.0005, 0.0016, 0.006, 0.0064):
        assert R.external_size_floor({"wall_cell": w}, rule_wall=0.0016) == ""
    assert R.external_size_floor({"n_layers": 3}, rule_wall=0.0016) == ""
    assert R.external_size_floor({"wall_cell": 0.5}, rule_wall=0.0) == ""


def test_configure_builds_the_commanded_wall_and_returns_the_floor_as_a_fact(tmp_path, monkeypatch):
    pytest.importorskip("OCP.STEPControl")
    from tests._geometry_support import materialized
    from tests.unit.cad.test_surface_family_metres import _cube_stl

    from meshpipeline.cad.staging import prepare_surface
    from meshpipeline.contracts.geometry_units import LengthUnit

    monkeypatch.setattr(R, "_to_fms", lambda ws, angle, bashrc: "geom.fms")
    geom = materialized(tmp_path / "stl", unit=LengthUnit.metre, filename="body.stl")
    _cube_stl(Path(geom.local_path), 1.0)
    ws = tmp_path / "cf"
    surface = prepare_surface(geom, ws / "input.stl", engine="cfmesh")
    from tests.engine_workspaces import engineer_box
    out = R.configure_mesh(ws, geometry_file="input.stl", surface=surface, strategy={"wall_cell": 0.2},
                           wall_patch="body", contract_patches=[{"name": "body", "type": "wall"}],
                           args=engineer_box(ws, surface), cell_budget=8_000_000)
    assert out.get("success"), out
    rule = R.external_wall_cell(6.0, 8_000_000, 0, 1.0)
    # the command is not held to the floor
    assert out["wall_cell_size"] > R.EXTERNAL_SIZE_FLOOR_MULTIPLE * rule * 1.0001
    assert out["size_floor_note"].startswith("The sizing rule's floor for this body's wall cell is ")
    assert out["size_floor_note"].endswith("and is built as commanded")
    assert "next" not in out


def _cfmesh_route():
    from meshpipeline.engineer.routes import foam_cfd as FC
    return FC.CfMeshCfd.__new__(FC.CfMeshCfd)


def test_the_applied_row_says_the_wall_cell_the_case_was_written_with():
    route = _cfmesh_route()
    applied: list = []
    route.strategy([{"id": "C1", "op": "size", "size_mm": 20.0, "where": ["all"]}], {"parts": [{"id": "P1"}]}, {},
                   applied, [])
    assert applied[0]["done"] and applied[0]["note"].startswith("cells of 20 mm on the body")
    route.configured_rows({"wall_cell_size": 0.02}, applied)
    assert applied[0]["note"].startswith("cells of 20 mm on the body, ")
    route.configured_rows({"wall_cell_size": 0.025}, applied)
    assert applied[0]["note"].startswith("wall cells of 25 mm written, not the 20 mm commanded")
