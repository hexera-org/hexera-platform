# Responsibility: NO REPLY IS TOO LONG TO ARRIVE (22 Dec: a 1.5 M-element solid's section came back as an empty 500): the
#   application itself, on a real socket, behind a front door that refuses a reply stating more than Cloud Run takes -
#   a build's view, its light grid, its section, a step's view and a colour, each well over that size, arrive whole and
#   as they were stored; and a mesh payload is served from the stored bytes, not from copies of them.
# Boundaries: the store is the product's own adapter over a loopback S3 stand-in; the job and part rows are stood in for.
from __future__ import annotations

import base64
import gzip
import http.client
import json
import socket
import threading
import tracemalloc
import uuid
from contextlib import asynccontextmanager
from types import SimpleNamespace

import pytest

pytest.importorskip("minio")

import uvicorn  # noqa: E402
from tests.unit.infra._s3_stand_in import S3Stub  # noqa: E402

from meshpipeline.adapters.object_storage.minio import MinioStore  # noqa: E402
from meshpipeline.api.middleware import pieces  # noqa: E402
from meshpipeline.application.held_payload import LONG, Held  # noqa: E402

#: the longest reply Cloud Run passes on when it states its length (its documented HTTP/1 limit)
FRONT_DOOR = 32 * 1024 * 1024
JOB, SID = str(uuid.uuid4()), "part-1"
BUCKET = "hexera-test"


def _noise(n: int) -> str:
    """Base64 text no gzip makes short, `n` characters."""
    import random
    return base64.b64encode(random.Random(n).randbytes(n * 3 // 4)).decode()


@pytest.fixture(scope="module")
def big():
    """Payloads that are over the front door's limit even packed."""
    n = 44 * 1024 * 1024
    surface = {"kind": "stl", "is_mesh": True, "place_index": {"rows": [1, 2]},
               "patches": [{"name": "Face_1", "type": "", "tri_count": 9, "positions_b64": _noise(n)}],
               "quality_fields": {"metrics": {}, "noun": "element", "more_fields": {"metrics": {}, "patches": {
                   "Face_1": {"count": 1, "x_b64": _noise(2 * LONG)}}}, "patches": {}}}
    return SimpleNamespace(surface=surface, raw=json.dumps({"engine": "gmsh", "surface": surface}).encode(),
                           packed=gzip.compress(_noise(n + 4).encode(), 1))


@pytest.fixture
def app(big, monkeypatch):
    """The application with one finished build, its files in a store the product's adapter reads over HTTP."""
    import meshpipeline.api.v1.simulation as sim
    import meshpipeline.application.build_ledger as ledger
    import meshpipeline.contracts.object_storage as osmod
    import meshpipeline.persistence.repositories.artifact_repository as arepo
    import meshpipeline.persistence.session as dbs
    import meshpipeline.settings.providers as provcfg
    from meshpipeline.api.app import app as real
    from meshpipeline.api.v1.workspace import deps
    from meshpipeline.artifact_keys import stage_view_key
    from meshpipeline.contracts.workspace import Build
    from meshpipeline.render.grid_payload import GRID_NAME
    from meshpipeline.render.stage_views import FILES
    stub = S3Stub()
    for k, v in (("MINIO_ENDPOINT", stub.endpoint), ("MINIO_SECURE", False), ("MINIO_ACCESS_KEY", "k"),
                 ("MINIO_SECRET_KEY", "s"), ("MINIO_REGION", "us-east-1"), ("MINIO_BUCKET", BUCKET)):
        monkeypatch.setattr(provcfg, k, v)
    store = MinioStore()
    monkeypatch.setattr(osmod, "get_object_store", lambda: store)
    view = next(iter(FILES))
    stub.objects.update({
        f"jobs/{JOB}/viewer_data.json": big.raw, f"jobs/{JOB}/viewer_section": big.packed,
        f"jobs/{JOB}/{GRID_NAME}": json.dumps({**big.surface, "grid": {"thinned": False}}).encode(),
        stage_view_key(JOB, "b1", view): big.packed})

    @asynccontextmanager
    async def db():
        yield SimpleNamespace()
    monkeypatch.setattr(sim, "get_db", db)
    monkeypatch.setattr(dbs, "get_db", db)

    async def job(_db, job_id, _owner, **_kw):
        return SimpleNamespace(id=job_id, dispatch_payload=None, status="completed")
    monkeypatch.setattr(sim.svc, "get_job", job)

    class Rows:
        async def get_by_logical_key(self, _db, _job, key):
            return SimpleNamespace(storage_key=f"jobs/{JOB}/{key}" + (".json" if key == "viewer_data" else ""))
    monkeypatch.setattr(arepo, "ArtifactRepository", Rows)

    async def build(_sid, n):
        return Build(number=n, id="b1", job_id=JOB, status="passed", status_words="Passed")

    async def builds(_sid, **_kw):
        return [await build(_sid, 1)]
    monkeypatch.setattr(ledger, "aget_build", build)
    monkeypatch.setattr(ledger, "alist_builds", builds)
    monkeypatch.setattr("meshpipeline.api.v1.workspace.surface._up_axis", _nothing)
    monkeypatch.setattr(real, "dependency_overrides", {
        deps.part_session: lambda: deps.Part(session_id=SID, session=None, owner_id="u", organization_id="o"),
        sim.owner_dep: lambda: "u", sim.org_dep: lambda: "o"})
    yield SimpleNamespace(app=real, view=view, stub=stub)
    stub.close()


async def _nothing(_sid):
    return None


def _serve(asgi):
    server = uvicorn.Server(uvicorn.Config(asgi, host="127.0.0.1", port=0, log_level="error", access_log=False,
                                           lifespan="off"))
    threading.Thread(target=server.run, daemon=True).start()
    while not server.started:
        pass
    return server, server.servers[0].sockets[0].getsockname()[1]


def _through_the_front_door(port: int, path: str, headers: dict) -> tuple[int, dict, bytes]:
    """What a browser gets: a reply that states more than the front door takes comes back as an empty 500."""
    c = http.client.HTTPConnection("127.0.0.1", port, timeout=120)
    c.request("GET", path, headers=headers)
    r = c.getresponse()
    if int(r.getheader("content-length") or 0) > FRONT_DOOR:
        c.close()
        return 500, {}, b""
    body = r.read()
    c.close()
    return r.status, {k.lower(): v for k, v in r.getheaders()}, body


ROUTES = {
    "the job's view": f"/api/v1/simulation/{JOB}/surface",
    "the build's view": f"/api/v1/parts/{SID}/builds/1/surface",
    "the light grid": f"/api/v1/parts/{SID}/builds/1/grid-surface",
    "the section": f"/api/v1/simulation/{JOB}/section.bin",
    "a step's view": f"/api/v1/parts/{SID}/builds/1/stage-views/b1/" + "{view}",
}


@pytest.mark.parametrize("relay", [False, True], ids=["browser", "console relay"])
@pytest.mark.parametrize("what", ["the job's view", "the build's view", "the light grid", "the section", "a step's view"])
def test_a_reply_over_the_front_doors_limit_arrives_whole(app, big, what, relay):
    server, port = _serve(app.app)
    try:
        code, head, body = _through_the_front_door(
            port, ROUTES[what].format(view=app.view),
            {"Accept-Encoding": "gzip", "X-User-Id": "u", **({pieces.ASK: "1"} if relay else {})})
    finally:
        server.should_exit = True
    assert code == 200 and len(body) > FRONT_DOOR, (code, len(body), body[:200])
    assert "content-length" not in head
    # packed once, and named where the caller reads it: the relay's own header, so its fetch passes the bytes on
    assert (head.get(pieces.TOLD), head.get("content-encoding")) == (("gzip", None) if relay else (None, "gzip"))
    if what in ("the section", "a step's view"):
        assert body == big.packed                                         # the stored bytes, not packed again
        return
    got = json.loads(gzip.decompress(body))
    assert got["patches"] == big.surface["patches"] and "place_index" not in got
    assert "more_fields" not in got["quality_fields"]


def test_the_front_door_does_refuse_a_reply_sent_whole(big):
    """The check above can fail: the same body with its length stated does not get through; in pieces it does."""
    from fastapi import FastAPI, Response
    for whole in (True, False):
        api = FastAPI()
        api.get("/x")(lambda: Response(big.packed, media_type="application/octet-stream"))
        if not whole:
            api.add_middleware(pieces.InPieces)
        server, port = _serve(api)
        try:
            code, _head, body = _through_the_front_door(port, "/x", {})
        finally:
            server.should_exit = True
        assert (code, body == big.packed) == ((500, False) if whole else (200, True))


def test_a_caller_that_takes_no_gzip_gets_the_plain_mesh(app, big):
    server, port = _serve(app.app)
    try:
        code, head, body = _through_the_front_door(port, ROUTES["the build's view"], {"X-User-Id": "u"})
    finally:
        server.should_exit = True
    assert code == 200 and "content-encoding" not in head
    assert json.loads(body)["patches"] == big.surface["patches"]


def test_a_short_reply_still_states_its_length():
    from fastapi import FastAPI
    from fastapi.testclient import TestClient
    api = FastAPI()
    api.get("/x")(lambda: {"a": 1})
    api.add_middleware(pieces.InPieces)
    r = TestClient(api).get("/x")
    assert r.json() == {"a": 1} and r.headers["content-length"] == str(len(r.content))


def test_a_section_that_is_not_in_the_store_is_said_before_a_reply_begins(app):
    app.stub.objects.pop(f"jobs/{JOB}/viewer_section")
    server, port = _serve(app.app)
    try:
        code, _h, body = _through_the_front_door(port, ROUTES["the section"], {"X-User-Id": "u"})
    finally:
        server.should_exit = True
    assert (code, json.loads(body)["detail"]) == (503, "The server could not read it just now.")


def test_a_store_that_drops_part_way_ends_the_reply_unfinished(app, monkeypatch):
    """The browser must see a broken load, never a short mesh taken for a whole one."""
    def half(self, *, object_key):
        yield b"\x1f\x8b" + b"0" * pieces.PIECE
        raise OSError("the store went away")
    monkeypatch.setattr(MinioStore, "open_pieces", half)
    server, port = _serve(app.app)
    try:
        with pytest.raises((http.client.IncompleteRead, ConnectionError, socket.error)):
            _through_the_front_door(port, ROUTES["the section"], {"X-User-Id": "u"})
    finally:
        server.should_exit = True


# ------------------------------------------------------------------------------------------- the payload, held once ----

@pytest.mark.parametrize("data", [
    {"a": "x" * LONG * 3, "b": [1, 2.5, None, True], "c": {"d": "y" * (LONG + 1)}},
    {"quote \" and \\": "é\u2028 \\\" " * LONG, "short": "\\", "n": "\\" * (LONG + 1), "z": ["\"" * LONG, "\"", ""]},
    {"k" * (LONG + 5): 1, "same": ["v" * LONG * 2] * 3},
    [], "", 0,
])
def test_a_held_payload_reads_back_as_it_was_stored(data):
    for raw in (json.dumps(data).encode(), json.dumps(data, ensure_ascii=False, indent=1).encode()):
        held = Held(raw)
        assert json.loads(b"".join(held.pieces(held.data))) == data


def test_a_long_text_may_be_moved_dropped_or_used_twice():
    held = Held(json.dumps({"keep": "k" * 9000, "drop": "d" * 9000, "n": 1}).encode())
    body = b"".join(held.pieces({"first": held.data["keep"], "again": [held.data["keep"]], "new": "é"}))
    assert json.loads(body) == {"first": "k" * 9000, "again": ["k" * 9000], "new": "é"} and b"d" * 9000 not in body


def test_text_that_is_not_json_is_refused():
    for raw in (b"", b'{"a": "x', b'{"a": ' + b'"' + b"x" * LONG * 2, b"\x1f\x8b\x00"):
        with pytest.raises(ValueError):
            Held(raw)


def test_serving_a_payload_does_not_copy_it(big):
    raw = big.raw
    tracemalloc.start()
    try:
        held = Held(raw)
        n = sum(len(c) for c in held.pieces(held.data["surface"]))
        _now, most = tracemalloc.get_traced_memory()
    finally:
        tracemalloc.stop()
    assert n > FRONT_DOOR and most < len(raw) / 8, (most, len(raw))
