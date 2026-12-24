# Responsibility: The light stage views in the build graph and over HTTP (application/build_graph_detail.LIGHT_KINDS,
#   api/v1/workspace/builds.view_refs and GET /parts/{sid}/builds/{n}/stage-views/{build}/{name}): each round's views go
#   to that round's own steps in the order a step prefers them (a flow build's far field, cut and layers too), never
#   while the build runs or on a step not done; the route serves the stored file as gzip, refuses a running build, an
#   unknown name or build id, and says plainly when a round kept none.
from __future__ import annotations

import copy
import gzip
import json
import uuid
from pathlib import Path

import pytest
from tests.unit.workspace import build_graph_records as R

from meshpipeline.application import build_graph as BG
from meshpipeline.application import build_graph_detail as D


def _by(g):
    return {n["id"]: n for n in g["nodes"]}


def test_a_flow_build_pictures_its_far_field_cut_and_layers():
    by = _by(R.cfd_graph())
    kinds = {nid: [v["kind"] for v in n.get("views", [])] for nid, n in by.items()}
    assert kinds["far_field"] == ["far_field_box"] and kinds["layers"] == ["layer_cover"]
    assert kinds["volume"] == ["volume_cut"] and kinds["review"] == ["round_quality"]
    # the stored views come first; the light ones after (the Pipeline draws a step by its first view it knows)
    assert kinds["quality"] == ["quality_colours", "round_quality"]
    assert kinds["surface"] == ["surface_mesh", "round_surface"]


def test_a_light_view_only_on_a_finished_step_while_the_build_runs_too():
    g = BG.graph_of(R.build_row("building"), trace=R.trace(done=False), events=R.events(done=False),
                    check=R.CHECK, repair=R.REPAIR_OFF, now=R.NOW, views=R.VIEWS)
    lit = [n for n in g["nodes"] if {v["kind"] for v in n.get("views") or []} & set(D.LIGHT_KINDS)]
    assert lit and all(n["status"] == "done" for n in lit)
    assert not {v["kind"] for n in g["nodes"] for v in n.get("views") or []} & set(D.MESH_VIEWS)
    nodes = [{"id": "volume", "kind": "volume", "status": "failed", "build": "b1"},
             {"id": "quality", "kind": "quality", "status": "done", "build": "b9"}]
    D.views(nodes, {"volume_cut@b1": "/x", "round_quality@b1": "/y"}, live=False)
    assert all("views" not in n for n in nodes)                     # failed; another round's


def test_view_refs_name_each_rounds_files_as_they_are_kept():
    from meshpipeline.api.v1.workspace.builds import view_refs
    light = {"b1": {"surface": 9, "volume_cut": 9}, "b2": {"far_field": 9, "layers": 9}}
    refs = view_refs("s1", {"number": 4, "status": "passed", "job_id": ""}, check_views=set(), job_keys=set(),
                     outputs=[], light=light)
    assert refs == {"round_quality@b1": "/api/v1/parts/s1/builds/4/stage-views/b1/surface?v=9",
                    "round_surface@b1": "/api/v1/parts/s1/builds/4/stage-views/b1/surface?v=9",
                    "volume_cut@b1": "/api/v1/parts/s1/builds/4/stage-views/b1/volume_cut?v=9",
                    "far_field_box@b2": "/api/v1/parts/s1/builds/4/stage-views/b2/far_field?v=9",
                    "layer_cover@b2": "/api/v1/parts/s1/builds/4/stage-views/b2/layers?v=9"}
    assert view_refs("s1", {"number": 4, "status": "building"}, check_views=set(), job_keys=set(), outputs=[],
                     light=light) == refs


# --------------------------------------------------------------------------------------------------- the endpoint
SID = str(uuid.UUID(int=92))
JOB = "4f1c0e2a-0000-4000-8000-0000000000b7"


class Store:
    def __init__(self):
        self.objects: dict[str, bytes] = {}

    def upload_file(self, *, local_path, object_key, content_type=None, metadata=None):
        self.objects[object_key] = Path(local_path).read_bytes()

    def get_bytes(self, *, object_key):
        if object_key not in self.objects:
            raise KeyError(object_key)
        return self.objects[object_key]

    def open_pieces(self, *, object_key, start=0, size=None):
        return iter([self.get_bytes(object_key=object_key)])


@pytest.fixture
def client(fake_ledger, monkeypatch):
    from fastapi import FastAPI
    from fastapi.testclient import TestClient

    from meshpipeline.api.security import owner_dep
    from meshpipeline.api.v1.workspace import builds as B
    from meshpipeline.api.v1.workspace.deps import Part, part_session
    from meshpipeline.contracts import object_storage as OS

    app = FastAPI()
    app.include_router(B.router, prefix="/api/v1")

    async def mine(sid: uuid.UUID) -> Part:
        return Part(session_id=sid, session=None, owner_id="u1", organization_id="")
    app.dependency_overrides[part_session] = mine
    app.dependency_overrides[owner_dep] = lambda: "u1"
    store = Store()
    monkeypatch.setattr(OS, "_store", store)
    monkeypatch.setattr(BG, "read_trace", lambda job, **kw: R.trace())

    async def events(job):
        return R.events()
    monkeypatch.setattr(BG, "aevents", events)
    monkeypatch.setattr(BG, "read_check", lambda sid: R.CHECK)

    async def job(part, build, links=True):
        return R.REPAIR_OFF, R.OUTPUTS, {"viewer_section"}
    monkeypatch.setattr(B, "_job_records", job)
    monkeypatch.setattr(B, "_stored_check_views", lambda sid: {"cad_skin"})
    c = TestClient(app)
    c.store = store
    return c


def _build():
    from meshpipeline.application import build_ledger as BL
    n = BL.reserve_build(SID, parent=None, study_id=None, round=None, started_by="user", worker_mode=None,
                         engine="gmsh")
    return n


def test_the_route_serves_a_rounds_view_and_the_graph_offers_it(client, fake_ledger, tmp_path):
    from meshpipeline.application import build_ledger as BL
    from meshpipeline.render import stage_views as SV
    n = _build()
    fake_ledger.attach_job(SID, n, JOB)
    payload = {"version": 1, "kind": "volume_cut", "surfaces": []}
    for made in ("b1", "b2"):
        SV.store_views(JOB, made, {"volume_cut": payload}, tmp_path, store=client.store)
    # stored as its step ended: served while the build's later steps still run
    assert client.get(f"/api/v1/parts/{SID}/builds/{n}/stage-views/b1/volume_cut").status_code == 200
    BL.finish_build(SID, n, status="passed", facts={"cells": 1}, steps=[], summary="Passed.")
    g = client.get(f"/api/v1/parts/{SID}/builds/{n}/graph").json()
    vol = {v["kind"]: v["url"] for v in _by(g)["volume"]["views"]}
    size = len(client.store.objects[f"jobs/{JOB}/stage_views/b2/volume_cut.json.gz"])
    # (of the mesh handed over, whose numbers stand beside it)
    assert vol == {"section": f"/api/v1/simulation/{JOB}/section.bin",
                   "volume_cut": f"/api/v1/parts/{SID}/builds/{n}/stage-views/b2/volume_cut?v={size}"}
    got = client.get(vol["volume_cut"], headers={"Accept-Encoding": "identity"})
    assert got.status_code == 200 and got.json() == payload            # (the test client unzips it, as a browser)
    raw = client.store.objects[f"jobs/{JOB}/stage_views/b2/volume_cut.json.gz"]
    assert json.loads(gzip.decompress(raw)) == payload
    for bad in ("b1/evil", "..%2Fb1/surface", "b7/surface"):
        assert client.get(f"/api/v1/parts/{SID}/builds/{n}/stage-views/{bad}").status_code == 404, bad
    assert "kept no surface view" in client.get(
        f"/api/v1/parts/{SID}/builds/{n}/stage-views/b7/surface").json()["detail"]


def test_a_graph_with_no_views_kept_is_as_before(client, fake_ledger):
    from meshpipeline.application import build_ledger as BL
    n = _build()
    fake_ledger.attach_job(SID, n, JOB)
    BL.finish_build(SID, n, status="passed", facts={"cells": 1}, steps=[], summary="Passed.")
    g = client.get(f"/api/v1/parts/{SID}/builds/{n}/graph").json()
    assert not [v for x in g["nodes"] for v in x.get("views", []) if v["kind"] in D.LIGHT_KINDS]
    assert copy.deepcopy(g)["nodes"][0]["views"][0]["kind"] == "cad_skin"
