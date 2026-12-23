# Responsibility: Verify each engine's deliverable comes from its manifest, and a bundle is byte-identical on rebuild.
from __future__ import annotations

import io
import tarfile
import uuid

import pytest
from tests.engine_workspaces import build_workspace, engine_names

import meshpipeline.application.artifact_uploader as au
from meshpipeline.engines.registry import ENGINE_CATALOG

ENGINES = engine_names()


# engine identity (F8)

def test_the_marker_collision_is_real_so_guessing_could_not_have_worked():
    by_marker: dict[str, list[str]] = {}
    for name, spec in ENGINE_CATALOG.items():
        if spec.implemented and spec.deliverable:
            by_marker.setdefault(spec.deliverable.marker, []).append(name)
    shared = {m: e for m, e in by_marker.items() if len(e) > 1}
    # the two multi-region engines both deliver a case marked by its regionProperties
    # (Netgen delivers an OpenFOAM polyMesh too, so it shares the cfMesh/snappy marker)
    assert shared == {"constant/polyMesh/owner": ["bodyfit", "cfmesh", "netgen", "snappy"],
                      "constant/regionProperties": ["snapgrid", "snappy_multiregion"]}, shared


def test_a_snappy_workspace_is_never_classified_as_cfmesh(tmp_path, caplog):
    ws = build_workspace(tmp_path, "snappy")
    assert au.resolve_engine(ws, "snappy").name == "snappy"
    # dispatched as another mesher: it goes out as what it says it is, and the disagreement is in the log
    assert au.resolve_engine(ws, "cfmesh").name == "snappy" and "dispatched as 'cfmesh'" in caplog.text


@pytest.mark.parametrize("engine", ENGINES)
def test_every_engine_selects_its_own_deliverable(tmp_path, engine):
    ws = build_workspace(tmp_path, engine)
    assert au.resolve_engine(ws, engine).name == engine


def test_a_missing_manifest_fails_rather_than_falling_back(tmp_path):
    ws = build_workspace(tmp_path, "gmsh", omit=("mesh_manifest.json",))
    (ws / "mesh_manifest.json").unlink(missing_ok=True)
    with pytest.raises(au.BundleContractError, match="missing"):
        au.resolve_engine(ws, "gmsh")


def test_a_malformed_manifest_fails(tmp_path):
    ws = build_workspace(tmp_path, "gmsh", manifest="malformed")
    with pytest.raises(au.BundleContractError, match="unreadable"):
        au.resolve_engine(ws, "gmsh")


def test_a_manifest_that_names_another_mesher_without_its_mesh_fails(tmp_path):
    ws = build_workspace(tmp_path, "gmsh", manifest={"mesh_mode": "vmtk"})
    with pytest.raises(au.BundleContractError, match="marker mesh.vtu is absent"):
        au.resolve_engine(ws, "gmsh")


def test_an_unknown_or_absent_engine_is_a_contract_failure(tmp_path):
    ws = build_workspace(tmp_path, "gmsh")
    with pytest.raises(au.BundleContractError, match="unknown engine"):
        au.resolve_engine(ws, "not-an-engine")
    with pytest.raises(au.BundleContractError, match="no engine"):
        au.resolve_engine(ws, "")


def test_the_uploader_no_longer_iterates_the_catalog():
    src = (au.__file__ and open(au.__file__).read()) or ""
    assert "ENGINE_CATALOG" not in src


# bundle completeness (F9)

@pytest.mark.parametrize("engine", ENGINES)
def test_a_complete_workspace_produces_a_valid_bundle(tmp_path, engine):
    ws = build_workspace(tmp_path, engine)
    plan = au._build_plan(uuid.uuid4(), ws, [], engine)
    bundle = [p for p in plan if p.logical_key == "mesh_bundle"]
    assert len(bundle) == 1
    spec = ENGINE_CATALOG[engine]
    names = _names(bundle[0])
    for rel in spec.deliverable.required:
        assert f"{spec.deliverable.prefix}/{rel}" in names, rel
    # the Everything bundle carries the Mesh report, the same page the result screen downloads
    from meshpipeline.render.mesh_report import REPORT_FILE
    assert f"{spec.deliverable.prefix}/{REPORT_FILE}" in names
    page = (ws / REPORT_FILE).read_text(encoding="utf-8")
    assert page.startswith("<!DOCTYPE html>") and "Mesh report" in page


def _names(p):
    """What a planned archive holds, read as a downloaded one is: a stream reader, its gzip trailer checked."""
    with tarfile.open(fileobj=io.BytesIO(b"".join(p.chunks())), mode="r|gz") as tf:
        return set(tf.getnames())


def _beside(spec):
    return [m.path for m in spec.deliverable.members if m.required and not au.is_the_mesh(spec, m)]


def _bundle(ws, engine, short=None):
    plan = au._build_plan(uuid.uuid4(), ws, [], engine, short)
    return _names(next(p for p in plan if p.logical_key == "mesh_bundle"))


@pytest.mark.parametrize("engine", ENGINES)
def test_a_good_mesh_is_delivered_without_the_files_beside_it_that_are_missing(tmp_path, engine, caplog):
    """Job a74716fc (22 Dec): three good builds were thrown away for one file of a list. Every declared file but the mesh
    itself may be missing: the download goes out with what is there, and the missing ones are named."""
    spec = ENGINE_CATALOG[engine]
    gone = _beside(spec)
    assert gone, "every engine declares files beside its mesh"
    short: dict = {}
    names = _bundle(build_workspace(tmp_path, engine, omit=tuple(gone)), engine, short)
    assert f"{spec.deliverable.prefix}/{spec.deliverable.marker}" in names
    assert set(short) == set(gone) and all(g in caplog.text for g in gone)
    assert not any(f"{spec.deliverable.prefix}/{g}" in names for g in gone)


@pytest.mark.parametrize("engine", ENGINES)
def test_a_missing_mesh_is_a_failure(tmp_path, engine):
    import shutil
    spec = ENGINE_CATALOG[engine]
    ws = build_workspace(tmp_path, engine)
    for m in spec.deliverable.members:
        if m.required and au.is_the_mesh(spec, m):
            shutil.rmtree(ws / m.path) if (ws / m.path).is_dir() else (ws / m.path).unlink()
    with pytest.raises(au.BundleContractError, match="absent"):
        au._build_plan(uuid.uuid4(), ws, [], engine)


@pytest.mark.parametrize("engine", ENGINES)
def test_missing_optional_members_still_deliver(tmp_path, engine):
    ws = build_workspace(tmp_path, engine, include_optional=False)
    plan = au._build_plan(uuid.uuid4(), ws, [], engine)
    assert any(p.logical_key == "mesh_bundle" for p in plan)


def test_an_empty_mesh_is_not_a_deliverable(tmp_path):
    ws = build_workspace(tmp_path, "gmsh", empty=("mesh.inp",))
    with pytest.raises(au.BundleContractError, match="empty"):
        au._build_plan(uuid.uuid4(), ws, [], "gmsh")


def test_an_empty_file_or_folder_beside_the_mesh_is_left_out_and_named(tmp_path):
    short: dict = {}
    _bundle(build_workspace(tmp_path / "a", "gmsh", empty=("gmsh_spec.json",)), "gmsh", short)
    assert short == {"gmsh_spec.json": "gmsh_spec.json: required file is empty"}
    short.clear()
    _bundle(build_workspace(tmp_path / "b", "snappy", empty=("constant/triSurface",)), "snappy", short)
    assert list(short) == ["constant/triSurface"]


def test_a_symlink_escaping_the_workspace_is_never_sent(tmp_path):
    outside = tmp_path / "outside.txt"
    outside.write_text("not yours")
    ws = build_workspace(tmp_path, "gmsh")
    (ws / "gmsh_spec.json").unlink()
    (ws / "gmsh_spec.json").symlink_to(outside)
    short: dict = {}
    names = _bundle(ws, "gmsh", short)
    assert "outside the workspace" in short["gmsh_spec.json"] and not any(n.endswith("gmsh_spec.json") for n in names)
    (ws / "mesh.inp").unlink()
    (ws / "mesh.inp").symlink_to(outside)
    with pytest.raises(au.BundleContractError, match="outside the workspace"):
        au._build_plan(uuid.uuid4(), ws, [], "gmsh")


@pytest.mark.parametrize("engine", ENGINES)
def test_the_bundle_is_byte_identical_across_rebuilds(tmp_path, engine):
    import hashlib
    ws = build_workspace(tmp_path, engine)
    digests = []
    for _ in range(2):
        plan = au._build_plan(uuid.uuid4(), ws, [], engine)
        bundle = next(p for p in plan if p.logical_key == "mesh_bundle")
        digests.append(hashlib.sha256(b"".join(bundle.chunks())).hexdigest())
    assert digests[0] == digests[1]


def test_a_link_inside_a_folder_of_the_mesh_stops_the_bundle_before_a_byte_is_sent(tmp_path):
    outside = tmp_path / "outside.txt"
    outside.write_text("not yours")
    ws = build_workspace(tmp_path, "snappy")
    (ws / "constant" / "polyMesh" / "stolen").symlink_to(outside)
    with pytest.raises(au.BundleContractError, match="contains a link: openfoam_case/constant/polyMesh/stolen"):
        au._build_plan(uuid.uuid4(), ws, [], "snappy")


def test_a_worker_with_no_reader_of_the_exchange_bucket_still_makes_the_bundle(tmp_path, monkeypatch):
    def none():
        raise AssertionError("nothing of this mesh is in the bucket")
    monkeypatch.setattr(au, "_opener", none)
    assert "gmsh_case/mesh.inp" in _bundle(build_workspace(tmp_path, "gmsh"), "gmsh")


def test_two_names_of_one_file_are_two_files_in_the_bundle(tmp_path):
    import os
    ws = build_workspace(tmp_path, "gmsh")
    (ws / "gmsh_spec.json").unlink()
    os.link(ws / "mesh.inp", ws / "gmsh_spec.json")
    bundle = next(p for p in au._build_plan(uuid.uuid4(), ws, [], "gmsh") if p.logical_key == "mesh_bundle")
    with tarfile.open(fileobj=io.BytesIO(b"".join(bundle.chunks())), mode="r:gz") as tf:
        assert all(ti.isreg() or ti.isdir() for ti in tf.getmembers())
        assert tf.extractfile("gmsh_case/gmsh_spec.json").read() == (ws / "mesh.inp").read_bytes()
