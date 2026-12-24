"""Every CFD mesher's run is read from the CAD the user uploaded, and a read that failed once is not tried again (live,
22 Dec: a pipe with Snappy on its card was read from its triangle copy; gmsh's split of it ran into its two-minute limit
at every look at the mesh, and the page said nothing meanwhile)."""
from __future__ import annotations

import asyncio
import json
from pathlib import Path

import numpy as np
import pytest
from tests._geometry_support import interpretation_ref, source_ref

from meshpipeline.contracts.geometry_source import MaterializedGeometry
from meshpipeline.contracts.geometry_units import LengthUnit
from meshpipeline.engineer import cad_gap as GAP
from meshpipeline.engineer import gmsh_facts as GF
from meshpipeline.engines import cfd_engineer as CE


def _box_step(path: Path) -> Path:
    from OCP.BRepPrimAPI import BRepPrimAPI_MakeBox
    from OCP.STEPControl import STEPControl_AsIs, STEPControl_Writer
    w = STEPControl_Writer()
    w.Transfer(BRepPrimAPI_MakeBox(10.0, 20.0, 30.0).Shape(), STEPControl_AsIs)
    w.Write(str(path))
    return path


def _state(path: Path, engine: str, flow: str) -> dict:
    ref = source_ref(local_file=path, filename=path.name)
    geometry = MaterializedGeometry(ref=ref, interpretation=interpretation_ref(geometry_source_id=ref.source_id,
                                                                               unit=LengthUnit.millimetre),
                                    local_path=path)
    return {"job_id": "job-1", "engine": engine, "geometry": geometry.to_state(), "purpose": flow,
            "dimensionality": "3d"}


@pytest.mark.parametrize("flow", ["external_cfd", "internal_cfd"])
@pytest.mark.parametrize("engine", sorted(CE.ROUTE_OF))
def test_every_mesher_s_run_reads_the_cad(tmp_path, monkeypatch, engine, flow):
    cad = _box_step(tmp_path / "part.step")
    ws = tmp_path / "ws"
    ws.mkdir()
    (ws / "input.stl").write_bytes(b"the triangle copy")
    got = {}

    async def run_with(workspace, state, *, kind, **kw):
        got.update(read=kind.staged(Path(workspace)), to_metres=kind.to_metres(Path(workspace)))
    monkeypatch.setattr(CE, "drive_with", run_with)
    asyncio.run(CE.drive(ws, _state(cad, engine, flow), job_id="job-1", publish=None, run=None, source_path=str(cad)))
    assert got["read"].suffix == ".step" and got["read"].read_bytes() == cad.read_bytes()
    assert got["to_metres"] == pytest.approx(1e-3)


def test_a_reading_of_another_copy_is_never_taken_for_the_staged_files(tmp_path):
    """A part in millimetres was meshed as one in metres: the record did not say which file its
    reading was of (the user wrote while the part was still being read), and it was taken for the staged one, in metres."""
    from meshpipeline.engines import fea_engineer as FE
    (tmp_path / "scene").mkdir()

    def record(unit, diag, **said):
        (tmp_path / "scene" / "scene.json").write_text(json.dumps({"diag_mm": diag, "loaded": {"unit_to_mm": unit}}))
        (tmp_path / "session.json").write_text(json.dumps(said))
        return FE._read_of(tmp_path, "abc", 0.12)
    assert record(1000.0, 120.0, scene_from={"file": "staged", "sha256": "abc"}) == 1000.0
    assert record(1.0, 120.0) is None                                                   # nobody wrote down which file
    assert record(1.0, 120.0, scene_from={"file": "upload", "sha256": "other"}) is None
    assert record(1.0, 0.12, scene_from={"file": "staged", "sha256": "abc"}) is None    # this file, at another size


def test_a_triangle_file_is_read_as_its_surface(tmp_path):
    stl = tmp_path / "part.stl"
    GF._write_stl(stl, np.array([[[0, 0, 0], [1, 0, 0], [0, 1, 0]]], float))
    ws = tmp_path / "ws"
    ws.mkdir()
    (ws / "input.stl").write_bytes(stl.read_bytes())
    assert CE.lay_out_cad(ws, _state(stl, "snappy", "external_cfd")) is None
    assert CE.staged_body(ws) == ws / "input.stl"


def test_a_split_that_failed_is_not_tried_again_for_the_same_file(tmp_path, monkeypatch):
    stl = tmp_path / "input.stl"
    stl.write_bytes(b"one")
    tries = []
    monkeypatch.setattr(GF, "split_reason", lambda mm, limit: tries.append(mm) or "not within 120 s")
    assert GF._split_once(stl, stl, 120.0) == GF._split_once(stl, stl, 120.0) == "not within 120 s"
    assert len(tries) == 1
    stl.write_bytes(b"another file")
    GF._split_once(stl, stl, 120.0)
    assert len(tries) == 2
    # (one that works leaves no note: the file is split by its reader, as before)
    monkeypatch.setattr(GF, "split_reason", lambda mm, limit: tries.append(mm))
    stl.write_bytes(b"a third")
    assert GF._split_once(stl, stl, 120.0) is None and len(tries) == 3


def test_the_fine_surface_is_tried_once_and_triangles_are_their_own(tmp_path, monkeypatch):
    from meshpipeline.engineer.routes import base
    tries = []
    monkeypatch.setattr(base, "run_child", lambda *a, **kw: tries.append(a))
    (tmp_path / "job.json").write_text(json.dumps({"cad": "part.step"}))
    (tmp_path / "scene.json").write_text(json.dumps({"loaded": {}}))
    scene = tmp_path / "scene.npz"
    np.savez_compressed(scene, X=np.eye(3), T=np.array([[0, 1, 2]]))
    assert GAP.fine_cad(scene) is None and GAP.fine_cad(scene) is None and len(tries) == 1
    (tmp_path / "scene.json").write_text(json.dumps({"loaded": {"surface": True}}))
    (tmp_path / GAP.FINE_TRIED).unlink()
    X, T = GAP.fine_cad(scene)
    assert len(tries) == 1 and X.shape == (3, 3) and T.tolist() == [[0, 1, 2]]


def test_the_page_says_that_the_mesh_is_looked_at():
    from meshpipeline.engineer.session import DOING
    assert DOING["look_views"] == "Looking at the mesh…"
