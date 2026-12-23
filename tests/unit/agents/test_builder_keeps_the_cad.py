"""The CAD a flow run was given stays beside its case, whichever mesher and whichever try (agents/builder/attempt)."""
from __future__ import annotations

import shutil
from pathlib import Path

import pytest
from tests._geometry_support import interpretation_ref, source_ref

from meshpipeline.agents.builder import attempt as A
from meshpipeline.contracts.geometry_source import MaterializedGeometry
from meshpipeline.contracts.geometry_units import LengthUnit
from meshpipeline.engines.cfd_engineer import staged_body, staged_to_metres


@pytest.fixture
def part(tmp_path):
    gmsh = pytest.importorskip("gmsh")
    file = tmp_path / "block.step"
    gmsh.initialize()
    try:
        gmsh.option.setNumber("General.Terminal", 0)
        gmsh.model.occ.addBox(0, 0, 0, 40, 20, 10)
        gmsh.model.occ.synchronize()
        gmsh.write(str(file))
    finally:
        gmsh.finalize()
    return file


def _state(file: Path, engine: str, **more):
    ref = source_ref(filename=file.name, local_file=file)
    geo = MaterializedGeometry(ref=ref, local_path=file, interpretation=interpretation_ref(
        geometry_source_id=ref.source_id, unit=LengthUnit.millimetre))
    return geo, {"purpose": "external_cfd", "flow_topology": "external", "engine": engine, "geometry": geo.to_state(), **more}


@pytest.mark.parametrize("engine", ["bodyfit", "snappy", "cfmesh"])
def test_a_try_after_the_first_reads_the_cad_again_and_not_its_triangles(part, engine, tmp_path, monkeypatch):
    def folder(job_id, attempt_num, engine, generation):
        ws = tmp_path / f"try_{attempt_num}"
        ws.mkdir(exist_ok=True)
        return ws
    monkeypatch.setattr(A, "_setup_workspace", folder)
    monkeypatch.setattr(A, "takes_model_loop", lambda state, engine: False)
    monkeypatch.setattr(A, "_context_files", lambda *a: ("", ""))
    _geo, state = _state(part, engine)
    first = A.prepare(state, job_id="j", mode="initial").workspace
    second = A.prepare({**state, "retry_count": 1, "openfoam_workspace": str(first)}, job_id="j", mode="retry").workspace
    assert second != first
    for ws in (first, second):
        assert staged_body(ws).read_bytes() == part.read_bytes()
        assert staged_to_metres(ws) == pytest.approx(1e-3)


def test_a_triangle_file_and_a_run_that_is_no_flow_keep_no_cad(part, tmp_path):
    geo, state = _state(part, "bodyfit")
    ws = tmp_path / "ws"
    ws.mkdir()
    A._keep_cad(ws, geo, {**state, "purpose": "fea", "flow_topology": ""})
    assert not list(ws.iterdir())
    stl = Path(shutil.copy(part, tmp_path / "block.stl"))
    geo, state = _state(stl, "bodyfit")
    A._keep_cad(ws, geo, state)
    assert staged_body(ws) is None
