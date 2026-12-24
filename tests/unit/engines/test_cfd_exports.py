# Responsibility: Verify a flow mesh's solver files (engines/cfd_exports.py): the three downloads and their labels, that they are written once, for the mesh delivered, where it is delivered, that a file is offered only with the very mesh it was written from, what is said of one that is not written, and that each becomes its own download in the order the menu shows.
# Boundaries: how each format is laid out is test_flow_files'; the files are compared with OpenFOAM's own on real meshes in the lab.
from __future__ import annotations

import json
import os
import shutil
import threading
import uuid
import zipfile
from pathlib import Path

import pytest
from tests.unit.engines import flow_mesh

from meshpipeline.engines import cfd_exports as CE


def _case(root: Path, **kw) -> Path:
    return flow_mesh.write(root, **kw)


def test_three_downloads_openfoam_first_and_the_converted_ones_say_they_are_untested():
    assert [k for k, _f, _l in CE.EXPORT_ARTIFACTS] == ["export_openfoam_case", "export_fluent", "export_ensight"]
    labels = {k: lab for k, _f, lab in CE.EXPORT_ARTIFACTS}
    assert labels["export_openfoam_case"] == "OpenFOAM case (.zip)"
    # the result screen shows the part after " - " as an "untested" tag (apps/console/public/static/js/viewer/result_panel.fileLabel)
    assert labels["export_fluent"] == "Ansys Fluent mesh (.msh) - not yet tested in the real solver"
    assert labels["export_ensight"].startswith("EnSight case (.case) - not yet tested")


def test_a_zone_name_fluent_cannot_read_is_made_safe_and_stays_unique():
    # the OpenFOAM motorBike's snappy regions ("motorBike_frame:016%16") stopped fluent3DMeshToFoam at
    # the "%" on a 3.2 M-cell mesh (lab, 2026-11-14)
    patches = [{"name": n, "type": t} for n, t in (("frame:016%16", "wall"), ("frame:016_16", "wall"),
                                                   ("front", "symmetry"), ("fluid 1", "patch"))]
    zones, renamed = CE.fluent_zones(patches, {})
    # the name that was already safe keeps it; the unsafe one takes the next free spelling
    assert renamed == {"frame:016%16": "frame:016_16_2", "fluid 1": "fluid_1"}
    assert zones == {"frame:016%16": ("frame:016_16_2", "wall", 3), "frame:016_16": ("frame:016_16", "wall", 3),
                     "front": ("front", "symmetry", 7), "fluid 1": ("fluid_1", "pressure-outlet", 4)}
    assert CE.fluent_zone_name("a b/c") == "a_b_c" and CE.fluent_zone_name("wall:001-x.y") == "wall:001-x.y"


@pytest.mark.parametrize("note", [True, False])          # (cfMesh writes no counts in its owner file's header)
def test_a_single_region_mesh_gets_all_three_files(tmp_path, note):
    ws = _case(tmp_path / "ws", note=note)
    before = {p: p.read_bytes() for p in ws.rglob("*") if p.is_file()}
    rec = CE.write_exports(ws)
    assert sorted(rec["files"]) == sorted(CE.FILES) and rec["left_out"] == {}
    with zipfile.ZipFile(ws / CE.OPENFOAM_ZIP) as zf:
        inside = {n: zf.read(n) for n in zf.namelist()}
    # the case as it is, whole
    assert inside == {f"openfoam_case/{p.relative_to(ws).as_posix()}": b for p, b in before.items()}
    with zipfile.ZipFile(ws / CE.FLUENT_ZIP) as zf:
        assert zf.namelist() == ["mesh.msh"]
        assert b"(12 (0 1 1e 0 0))" in zf.read("mesh.msh")               # its 30 cells
    with zipfile.ZipFile(ws / CE.ENSIGHT_ZIP) as zf:
        assert "ensight/mesh.case" in zf.namelist()
    assert rec["files"][CE.FLUENT_ZIP]["renamed_zones"] == {"frame:016%16": "frame:016_16"}
    # the mesh is not touched, and nothing else is left beside it
    assert {p: p.read_bytes() for p in before} == before
    assert {p.name for p in ws.iterdir()} == {"constant", "system", *CE.FILES, CE.EXPORTS_FILE}
    assert json.loads((ws / CE.EXPORTS_FILE).read_text())["files"].keys() == rec["files"].keys()
    assert [k for k, _f, _l in CE.offered(ws)] == ["export_openfoam_case", "export_fluent", "export_ensight"]


def test_a_mesh_that_cannot_be_read_costs_only_the_files_made_from_it(tmp_path):
    ws = _case(tmp_path / "ws")
    (ws / "constant" / "polyMesh" / "faces").write_text("3\n(\n4(0 1 2\n")
    rec = CE.write_exports(ws)
    assert list(rec["files"]) == [CE.OPENFOAM_ZIP]
    assert set(rec["left_out"]) == {CE.FLUENT_ZIP, CE.ENSIGHT_ZIP}
    assert [k for k, _f, _l in CE.offered(ws)] == ["export_openfoam_case"]


def test_a_mesh_there_is_no_memory_for_is_said_and_never_read(tmp_path, monkeypatch):
    from meshpipeline.engines import cfd_cell_measures as CM
    ws = _case(tmp_path / "ws")
    monkeypatch.setattr(CE, "free_bytes", lambda: 1e6)
    monkeypatch.setattr(CM, "read_polymesh", lambda pm: pytest.fail("read past the memory there is"))
    rec = CE.write_exports(ws)
    assert list(rec["files"]) == [CE.OPENFOAM_ZIP] and "GB is free" in rec["left_out"][CE.FLUENT_ZIP]


def test_a_download_the_user_unticked_is_not_written(tmp_path):
    ws = _case(tmp_path / "ws")
    CE.ask(ws, [{"op": "exports", "leave_out": ["export_ensight"]}])
    rec = CE.write_exports(ws)
    assert sorted(rec["files"]) == sorted([CE.OPENFOAM_ZIP, CE.FLUENT_ZIP]) and rec["not_asked"] == [CE.ENSIGHT_ZIP]
    assert not (ws / CE.ENSIGHT_ZIP).exists()


def test_vmtk_s_case_is_found_under_openfoam_case(tmp_path):
    ws = tmp_path / "ws"
    _case(ws / "openfoam_case")
    (ws / "mesh.vtu").write_text("vtu")
    assert CE.case_root(ws) == ws / "openfoam_case"
    assert sorted(CE.write_exports(ws)["files"]) == sorted(CE.FILES)


def test_a_multi_region_mesh_is_offered_as_its_openfoam_case_only(tmp_path):
    ws = _case(tmp_path / "ws")
    for region in ("fluid", "chip"):
        shutil.copytree(ws / "constant" / "polyMesh", ws / "constant" / region / "polyMesh")
    shutil.rmtree(ws / "constant" / "polyMesh")
    (ws / "constant" / "regionProperties").write_text("regions (fluid (fluid) solid (chip));\n")
    rec = CE.write_exports(ws)
    assert list(rec["files"]) == [CE.OPENFOAM_ZIP]
    assert "multi-region" in rec["left_out"][CE.FLUENT_ZIP]
    with zipfile.ZipFile(ws / CE.OPENFOAM_ZIP) as zf:
        names = set(zf.namelist())
    assert {"openfoam_case/constant/regionProperties", "openfoam_case/constant/fluid/polyMesh/owner",
            "openfoam_case/constant/chip/polyMesh/owner"} <= names
    assert [k for k, _f, _l in CE.offered(ws)] == ["export_openfoam_case"]


def test_files_written_for_another_mesh_are_never_offered(tmp_path):
    ws = _case(tmp_path / "ws")
    CE.write_exports(ws)
    # points moved in place: every size stays as it was
    p = ws / "constant" / "polyMesh" / "points"
    st = p.stat()
    p.write_text(p.read_text().replace("0.0137", "0.0138", 1))
    os.utime(p, ns=(st.st_atime_ns, st.st_mtime_ns + 1))
    assert CE.offered(ws) == []
    CE.written(ws)                                                       # (the delivery writes them for this mesh)
    assert len(CE.offered(ws)) == 3


def test_a_file_is_offered_only_as_the_size_it_was_written(tmp_path):
    ws = _case(tmp_path / "ws")
    CE.write_exports(ws)
    (ws / CE.ENSIGHT_ZIP).write_bytes(b"changed")
    (ws / CE.FLUENT_ZIP).unlink()
    assert [k for k, _f, _l in CE.offered(ws)] == ["export_openfoam_case"]


def test_the_mesh_machine_writes_none_and_leaves_no_earlier_mesh_s(tmp_path, monkeypatch):
    import meshpipeline.engines.dispatch as D
    ws = _case(tmp_path / "ws")
    CE.write_exports(ws)
    monkeypatch.setattr(D, "engine_runners", lambda: {"netgen": lambda workspace, *, bashrc, timeout: {"rc": 0, "timed_out": False}})
    out = D.run_engine_local(ws, engine="netgen", timeout=600)
    assert "cfd_exports" not in out and not any((ws / f).exists() for f in (*CE.FILES, CE.EXPORTS_FILE))
    # the steps after the mesher are timed and ride home with the result (12.8 unlogged minutes on
    # the CFD board's tube bank, 20 Nov)
    assert set(out["post_mesh_s"]) == {"mesher_s", "return_scope_s"}


def test_they_are_written_beside_the_view_once_and_after_it_where_the_memory_is_short(tmp_path, monkeypatch):
    ws = _case(tmp_path / "ws")
    began, writers = threading.Event(), []
    real = CE.write_exports

    def write(workspace):
        writers.append(threading.current_thread())
        began.set()
        return real(workspace)
    monkeypatch.setattr(CE, "write_exports", write)
    with CE.beside(ws) as done:
        assert began.wait(10)                    # (already being written while the block works)
        done()
        assert len(CE.offered(ws)) == 3
    with CE.beside(ws) as done:
        done()
    assert len(writers) == 1 and writers[0] is not threading.current_thread()
    CE.clear(ws)
    monkeypatch.setattr(CE, "free_bytes", lambda: 1.5 * CE.need_bytes(ws))
    with CE.beside(ws) as done:
        assert not CE.offered(ws) and len(writers) == 1
        done()
        assert writers[1] is threading.current_thread() and len(CE.offered(ws)) == 3


def test_files_held_in_memory_are_room_to_take(monkeypatch):
    from meshpipeline.cad import fork_map
    from meshpipeline.sandbox import liveness
    monkeypatch.setattr(fork_map, "limits", lambda: {"free_mb": 1.0})
    monkeypatch.setattr(liveness, "memory_in_use", lambda: (3 << 30, 16 << 30))
    assert CE.free_bytes() == 13 << 30
    monkeypatch.setattr(liveness, "memory_in_use", lambda: None)
    assert CE.free_bytes() == 1 << 20, "a machine that does not say: the pool's own figure"


def test_each_file_is_its_own_download_and_the_viewer_s_surface_is_not_one(tmp_path):
    from meshpipeline.application.artifact_uploader import cfd_export_plan
    ws = _case(tmp_path / "ws")
    CE.write_exports(ws)
    job = uuid.uuid4()
    plan = cfd_export_plan(job, ws)
    assert [p.logical_key for p in plan] == ["export_openfoam_case", "export_fluent", "export_ensight"]
    assert all(not p.required and p.content_type == "application/zip"
               and p.object_key.startswith(f"jobs/{job}/exports/") for p in plan)
    (ws / "fea_plan.json").write_text("{}")
    assert cfd_export_plan(job, ws) == []


def test_the_delivery_writes_and_offers_the_solver_files_of_the_mesh_delivered_and_no_surface_preview(tmp_path):
    import io
    import tarfile

    from tests.engine_workspaces import build_workspace

    import meshpipeline.application.artifact_uploader as au
    from meshpipeline.engines.surface_deliverable import SURFACE_MSH
    from meshpipeline.persistence.models import ArtifactType

    ws = build_workspace(tmp_path, "snappy", include_optional=False)
    made = _case(tmp_path / "made")
    shutil.copytree(made / "constant" / "polyMesh", ws / "constant" / "polyMesh", dirs_exist_ok=True)
    (ws / SURFACE_MSH).write_text("the boundary the viewer draws")

    def bundle_names(plan):
        b = next(p for p in plan if p.artifact_type is ArtifactType.mesh_bundle)
        with tarfile.open(fileobj=io.BytesIO(b"".join(b.chunks())), mode="r:gz") as tf:
            return {n.split("/", 1)[1] for n in tf.getnames()}

    plan = au._build_plan(uuid.uuid4(), ws, [], "snappy")
    assert [p.logical_key for p in plan if p.artifact_type is ArtifactType.mesh] == [
        "export_openfoam_case", "export_fluent", "export_ensight"], "no Surface preview row for a flow mesh"
    # Everything carries the solver files too, as an FEA mesh's does (not the case zip: the case is in it)
    names = bundle_names(plan)
    assert {CE.FLUENT_ZIP, CE.ENSIGHT_ZIP} <= names and CE.OPENFOAM_ZIP not in names
    with zipfile.ZipFile(ws / CE.FLUENT_ZIP) as zf:
        assert b"(12 (0 1 1e 0 0))" in zf.read("mesh.msh")
