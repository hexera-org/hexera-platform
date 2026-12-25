# Responsibility: Verify the workspace's surface routes (api/v1/workspace/surface): a build's payload with its measures
#   and regions, the grid's light payload, and a plain sentence (never a stack trace or an id) for every failure.
from __future__ import annotations

import json
import types

import pytest
from fastapi import FastAPI, HTTPException
from fastapi.testclient import TestClient

from meshpipeline.application.held_payload import Held


class _Ledger:
    """The seam's in-memory ledger (conftest.fake_ledger) as these tests write it: builds by number, the part's check
    list, and each build's checks as they were written."""

    def __init__(self, ledger, sid="s1"):
        self.l, self.sid, self.written = ledger, sid, {}
        put = ledger.set_checks

        def record(session_id, number, checks):
            put(session_id, number, checks)
            self.written[int(number)] = ledger.rows[session_id][int(number)]["checks"]
        ledger.set_checks = record

    @property
    def builds(self):
        return _Rows(self)

    @builds.setter
    def builds(self, rows):
        self.l.rows.pop(self.sid, None)
        self.l.top.pop(self.sid, None)
        _Rows(self).update(rows)

    @property
    def part(self):
        return self.l.part_checks(self.sid)

    @part.setter
    def part(self, checks):
        self.l.set_part_checks(self.sid, checks)

    def put(self, n, row):
        while self.l.top.get(self.sid, 0) < n:       # the numbers between are reserved and left building
            self.l.reserve_build(self.sid, parent=None, study_id=None, round=None, started_by="user",
                                 worker_mode=None, engine=None)
        self.l.finish_build(self.sid, n, **{k: ("" if k == "job_id" and v is None else v)
                                            for k, v in row.items() if k != "number"})


class _Rows(dict):
    def __init__(self, view):
        super().__init__(view.l.rows.get(view.sid) or {})
        self.v = view

    def __setitem__(self, n, row):
        self.v.put(int(n), row)
        super().__setitem__(n, self.v.l.rows[self.v.sid][int(n)])

    def update(self, rows):
        for n, row in dict(rows).items():
            self[n] = row


@pytest.fixture
def client(fake_ledger, monkeypatch):
    led = _Ledger(fake_ledger)
    from meshpipeline.api.v1.workspace import deps
    from meshpipeline.api.v1.workspace import surface as mod

    async def part_session(sid: str):                          # the caller owns s1 only
        if sid != "s1":
            raise HTTPException(404, deps.NOT_FOUND)
        return deps.Part(session_id=sid, session=None, owner_id="u", organization_id="o")
    import meshpipeline.render.grid_payload as G
    store = {"j3": {"surface": {"kind": "polymesh", "mesh_units": "m", "place_index": {"secret": 1},
                                "patches": [{"name": "inlet", "type": "inlet", "face_count": 1},
                                            {"name": "wall", "type": "wall", "face_count": 1}],
                                "quality_fields": {"metrics": {}, "patches": {}}}},
             "j8": {"surface": _coloured()}}

    async def payload(job, db=None):
        if job == "broken":
            raise OSError("store down at 10.0.0.3")
        return store.get(job)

    async def stored(job, db=None):
        data = await payload(job)
        return json.dumps(data).encode() if data else None

    async def grid(_prefix, load, *, label=""):
        surface = await load()
        return Held(json.dumps({**surface, "grid": {"thinned": False, "faces": 2}}).encode()) if surface else None
    monkeypatch.setattr(G, "viewer_payload", payload)
    monkeypatch.setattr(G, "viewer_bytes", stored)
    monkeypatch.setattr(G, "grid_held_at", grid)
    monkeypatch.setattr(mod, "_up_axis", lambda sid: _none())
    api = FastAPI()
    api.include_router(mod.router, prefix="/api/v1")
    api.dependency_overrides[deps.part_session] = part_session
    yield types.SimpleNamespace(c=TestClient(api), led=led)


async def _none():
    return None


def test_a_builds_surface_is_todays_payload_with_regions(client):
    client.led.builds[3] = {"number": 3, "status": "passed", "job_id": "j3"}
    r = client.c.get("/api/v1/parts/s1/builds/3/surface")
    assert r.status_code == 200
    body = r.json()
    assert body["job_id"] == "j3" and body["build"] == 3 and body["kind"] == "polymesh"
    assert "place_index" not in body
    assert body["regions"] == [{"name": "inlet", "kind": "opening", "patches": ["inlet"]},
                               {"name": "wall", "kind": "part", "patches": ["wall"]}]


def test_the_grid_surface_has_the_same_shape(client):
    client.led.builds[3] = {"number": 3, "status": "passed", "job_id": "j3"}
    r = client.c.get("/api/v1/parts/s1/builds/3/grid-surface")
    assert r.status_code == 200
    body = r.json()
    assert body["grid"] == {"thinned": False, "faces": 2}
    assert [p["name"] for p in body["patches"]] == ["inlet", "wall"] and body["regions"]


@pytest.mark.parametrize("path", ["surface", "grid-surface"])
def test_every_failure_is_a_plain_sentence(client, path):
    client.led.builds.update({4: {"number": 4, "status": "building", "job_id": None},
                              5: {"number": 5, "status": "not_delivered", "job_id": None},
                              6: {"number": 6, "status": "passed", "job_id": "broken"},
                              7: {"number": 7, "status": "passed", "job_id": "gone"}})
    cases = {9: (404, "There is no such build on this part."),
             4: (404, "This build is still building: its mesh is shown when it ends."),
             5: (404, "This build delivered no mesh to show."),
             6: (503, "The mesh view is not reachable right now. Try again in a moment."),
             7: (404, "This build delivered no mesh to show.")}
    for n, (code, words) in cases.items():
        r = client.c.get(f"/api/v1/parts/s1/builds/{n}/{path}")
        assert (r.status_code, r.json()["detail"]) == (code, words), n
    r = client.c.get(f"/api/v1/parts/other/builds/3/{path}")
    assert r.status_code == 404


def test_a_compare_picture_is_served_from_its_builds_job(client, monkeypatch):
    import meshpipeline.render.grid_payload as G
    pics = {("j3", "n3_4-size-iso"): b"\x89PNG-bytes"}
    monkeypatch.setattr(G, "get_compare_picture", lambda job, name: pics.get((job, name)))
    client.led.builds[3] = {"number": 3, "status": "passed", "job_id": "j3"}
    r = client.c.get("/api/v1/parts/s1/builds/3/compare/n3_4-size-iso.png")
    assert r.status_code == 200 and r.content == b"\x89PNG-bytes" and r.headers["content-type"] == "image/png"
    r = client.c.get("/api/v1/parts/s1/builds/3/compare/n3_4-gap-iso.png")
    assert r.status_code == 404 and r.json()["detail"].startswith("That comparison picture is not there")
    assert client.c.get("/api/v1/parts/other/builds/3/compare/n3_4-size-iso.png").status_code == 404


def test_a_bad_picture_name_reads_as_no_picture():
    from meshpipeline.render.grid_payload import get_compare_picture
    assert get_compare_picture("j3", "../../secrets") is None


# ------------------------------------------------------------------------------- colour by (UI brief item 2) ----

def _f32b64(values) -> str:
    import base64

    import numpy as np
    return base64.b64encode(np.asarray(values, dtype="<f4").tobytes()).decode("ascii")


def _coloured() -> dict:
    """An FEA build's stored payload: the element shape in the viewer's own fields, one further measure beside it."""
    import numpy as np

    from meshpipeline.render.quality_metrics import put_more
    qf = {"noun": "element",
          "metrics": {"scaled_jacobian": {"label": "scaled Jacobian", "unit": "", "limit": 0.1, "low": True,
                                          "best": 1.0, "min": 0.2, "n_over": 0}},
          "patches": {"Face_1": {"scaled_jacobian_b64": _f32b64([0.9, 0.2]), "count": 2}},
          "hotspots": []}
    put_more(qf, "edge_ratio", {"label": "edge ratio", "unit": "", "family": "shape", "low": False,
                                "min": 1.1, "max": 3.0}, {"Face_1": np.array([1.5, 3.0], dtype=np.float32)})
    return {"kind": "stl", "mesh_units": "m", "patches": [{"name": "Face_1", "tri_count": 2}], "quality_fields": qf}


def test_the_quality_route_lists_every_measure_the_build_can_be_coloured_by(client):
    client.led.builds[8] = {"number": 8, "status": "passed", "job_id": "j8"}
    r = client.c.get("/api/v1/parts/s1/builds/8/quality")
    assert r.status_code == 200
    body = r.json()
    assert body["build"] == 8 and body["job_id"] == "j8" and "field" not in body
    assert [(m["key"], m["label"], m["better"]) for m in body["metrics"]] == [
        ("scaled_jacobian", "Element shape", "high"), ("edge_ratio", "Edge ratio", None)]
    assert body["metrics"][0]["limit"] == 0.1 and body["metrics"][0]["range"] == {"min": 0.2, "max": 0.8999999761581421}


def test_the_quality_route_serves_one_measures_values_in_the_heatmaps_layout(client):
    client.led.builds[8] = {"number": 8, "status": "passed", "job_id": "j8"}
    body = client.c.get("/api/v1/parts/s1/builds/8/quality?metric=edge_ratio").json()
    f = body["field"]
    assert f["key"] == "edge_ratio" and f["patches"] == {"Face_1": {"edge_ratio_b64": _f32b64([1.5, 3.0]), "count": 2}}
    shape = client.c.get("/api/v1/parts/s1/builds/8/quality?metric=scaled_jacobian").json()["field"]
    assert shape["patches"]["Face_1"]["scaled_jacobian_b64"] == _f32b64([0.9, 0.2])
    r = client.c.get("/api/v1/parts/s1/builds/8/quality?metric=warp")
    assert r.status_code == 404 and r.json()["detail"] == "This build has no per-element warp to colour its mesh by."
    assert client.c.get("/api/v1/parts/other/builds/8/quality").status_code == 404
    r = client.c.get("/api/v1/parts/s1/builds/9/quality")
    assert (r.status_code, r.json()["detail"]) == (404, "There is no such build on this part.")


def test_the_surface_the_viewer_loads_is_unchanged_by_the_further_measures(client):
    client.led.builds[8] = {"number": 8, "status": "passed", "job_id": "j8"}
    for path in ("surface", "grid-surface"):
        qf = client.c.get(f"/api/v1/parts/s1/builds/8/{path}").json()["quality_fields"]
        assert "more_fields" not in qf and set(qf["metrics"]) == {"scaled_jacobian"}


def test_the_compare_panel_reads_the_same_measures(client):
    """api/v1/workspace/builds._metrics_of swallows a failed read, so a broken call there would only show as a panel
    with no worst values."""
    import asyncio
    from types import SimpleNamespace

    from meshpipeline.api.v1.workspace import builds as B
    client.led.builds[8] = {"number": 8, "status": "passed", "job_id": "j8"}
    got = asyncio.run(B._metrics_of(SimpleNamespace(session_id="s1"), 8))
    assert [m["key"] for m in got] == ["scaled_jacobian", "edge_ratio"]
