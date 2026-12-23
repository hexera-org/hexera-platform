# Responsibility: Verify the inside of a flow mesh too large for its worker, made on a mesh machine: from the case its build
#   stored to the file beside the build, the same as a worker's; on the conversation's machine once the mesh is handed over,
#   on another when the page asks; what the page is told meanwhile, after a Proceed took the machine, and after a failure.
# Boundaries: the machine is this process, reached as the runner reaches the store: over HTTP, by the two addresses. Whose
#   machine it is and how it is taken back is tests/unit/engines/test_run_aside.py's.
from __future__ import annotations

import http.server
import json
import threading
import time
import types

import pytest
from tests.unit.workspace.test_build_inside import JOB, URL, _said, asked  # noqa: F401
from tests.unit.workspace.test_family_builds_load import store  # noqa: F401
from tests.unit.workspace.test_flow_inside import BUILD, KEY, _stored, _through, _wait, case, disk  # noqa: F401

from meshpipeline.application import build_inside as BI
from meshpipeline.application import build_mesh as BM
from meshpipeline.application import flow_inside as FI
from meshpipeline.application import inside_on_machine as IM
from meshpipeline.application.build_mesh import BuildMesh
from meshpipeline.contracts import mesh_execution as ME
from meshpipeline.contracts import mesh_machine as MM
from meshpipeline.engines import flow_section, inside_job

CASE = f"jobs/{JOB}/bodyfit_case.tar.gz"


@pytest.fixture
def web(store):  # noqa: F811
    """The store's own addresses, each good for one object and one way."""
    class Handler(http.server.BaseHTTPRequestHandler):
        def do_GET(self):  # noqa: N802
            blob = store.objects.get(self.path[len("/get/"):]) if self.path.startswith("/get/") else None
            self.send_response(200 if blob is not None else 404)
            self.end_headers()
            self.wfile.write(blob or b"")

        def do_PUT(self):  # noqa: N802
            assert self.path.startswith("/put/")
            store.objects[self.path[len("/put/"):]] = self.rfile.read(int(self.headers["Content-Length"]))
            self.send_response(200)
            self.end_headers()

        def log_message(self, *a):
            pass
    srv = http.server.ThreadingHTTPServer(("127.0.0.1", 0), Handler)
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    at = f"http://127.0.0.1:{srv.server_port}"
    store.create_download_url = lambda *, object_key, expires_in: f"{at}/get/{object_key}"
    store.create_upload_url = lambda *, object_key, expires_in: f"{at}/put/{object_key}"
    yield store
    srv.shutdown()


@pytest.fixture
def machine(web, case, monkeypatch):  # noqa: F811
    """The mesh machines: `ways` says how the next runs end (none left: the run is made); a worker too small for the mesh."""
    box = types.SimpleNamespace(calls=[], ways=[], hold=None, need=flow_section.need_bytes(case), up=True)

    class Executor:
        has_machines = staticmethod(lambda: box.up)

        def run_aside(self, ws, *, engine, timeout, session_id, only_there):
            box.calls.append((session_id, only_there))
            box.decision = MM.read(ws)
            if box.hold is not None:
                box.hold.wait(20)
            way = box.ways.pop(0) if box.ways else None
            if way == "refused":
                raise ConnectionError("no answer")
            if way is not None:
                return {"rc": -3, "log_tail": "x", "given_way": way == "proceed"}
            assert inside_job.is_job(ws)
            return {**inside_job.run_job(ws), "given_way": False}
    was = ME._executor
    ME.set_mesh_executor(Executor())
    monkeypatch.setattr(IM, "_session_of", lambda m: "s1" if m.job_id else "")
    monkeypatch.setattr(FI, "too_large", lambda ws: True)
    monkeypatch.setattr(FI, "made", lambda ws, out: pytest.fail("made on the worker"))
    yield box
    ME.set_mesh_executor(was)


def _by_a_worker(ws, tmp_path) -> bytes:
    flow_section.write(ws, out=tmp_path / "whole.bin")
    return (tmp_path / "whole.bin").read_bytes()


def _machines_done() -> None:
    for t in threading.enumerate():
        if t.name.startswith("flow-inside-machine-"):
            t.join(30)
            assert not t.is_alive()


# ================================================================================================ after the hand-over
def test_it_is_made_on_the_conversation_s_machine_once_the_mesh_is_handed_over(case, asked, machine, tmp_path):  # noqa: F811
    whole, size = _by_a_worker(case, tmp_path), FI.size_of(case)
    _stored(asked, case, CASE)
    gone: list[str] = []
    FI.begin(case, BUILD)
    FI.after(case, lambda: gone.append("folder"))
    _wait(lambda: gone)
    time.sleep(0.2)
    assert not machine.calls, "never before the user has the mesh"
    assert asked.c.get(URL).status_code == 202 and not asked.calls
    _through()
    assert machine.calls == [("s1", True)] and asked.store.objects[KEY] == whole
    assert machine.decision["process_gib"] == pytest.approx(size["bytes"] / 2 ** 30, abs=0.1) and size["cells"] == 512
    assert asked.c.get(URL).status_code == 200


@pytest.mark.parametrize("way", ["proceed", "no machine up", "refused"])
def test_what_it_could_not_have_then_the_page_asks_for(case, asked, machine, tmp_path, monkeypatch, way):  # noqa: F811
    whole = _by_a_worker(case, tmp_path)
    _stored(asked, case, CASE)
    machine.ways = [way]
    FI.begin(case, BUILD)
    _through()
    said = BM.mark_of(BUILD, FI.MARK)
    assert said["lost"] and said["large"] == {"bytes": machine.need, "cells": 512} and KEY not in asked.store.objects
    monkeypatch.setattr(BI, "_unpacked", lambda *a: pytest.fail("its size is known"))
    asked.then = lambda kw: BI.make_inside(**kw)
    assert asked.c.get(URL).status_code == 202
    _machines_done()
    assert machine.calls == [("s1", True), ("s1", False)] and asked.store.objects[KEY] == whole
    assert asked.c.get(URL).status_code == 200 and len(asked.calls) == 1


def test_a_study_s_builds_are_made_as_they_are_looked_at(case, asked, machine, tmp_path):  # noqa: F811
    m, whole = BuildMesh(number=4, study_id="st_1"), _by_a_worker(case, tmp_path)
    _stored(asked, case, m.key("outputs/bodyfit_case.tar.gz"))
    FI.begin(case, m)
    _through()
    assert not machine.calls and BM.mark_of(m, FI.MARK)["lost"]
    assert BI.make_inside(study_id="st_1", build=4) == {"status": "asked of a machine"}
    _machines_done()
    assert machine.calls == [("", False)] and asked.store.objects[m.key(BI.INSIDE_FILE)] == whole


# ================================================================================================= the page's request
def test_the_worker_does_not_wait_and_a_proceed_only_moves_it(case, asked, machine, tmp_path):  # noqa: F811
    whole = _by_a_worker(case, tmp_path)
    _stored(asked, case, CASE)
    asked.store.put_json(BUILD.key(FI.MARK), {"at": 1.0})       # (its worker went before it had looked)
    machine.hold, machine.ways = threading.Event(), ["proceed"]
    asked.then = lambda kw: BI.make_inside(**kw)
    assert asked.c.get(URL).status_code == 202 and KEY not in asked.store.objects
    assert asked.c.get(URL).status_code == 202 and len(asked.calls) == 1
    machine.hold.set()
    _machines_done()
    assert machine.calls == [("s1", False), ("", False)] and asked.store.objects[KEY] == whole


def test_a_machine_that_was_not_to_be_had_is_said_and_can_be_asked_for_again(case, asked, machine, monkeypatch):  # noqa: F811
    _stored(asked, case, CASE)
    asked.store.put_json(BUILD.key(FI.MARK), {"at": 1.0, "large": {"bytes": machine.need, "cells": 512}})
    machine.ways = ["refused"]
    asked.then = lambda kw: BI.make_inside(**kw)
    assert asked.c.get(URL).status_code == 202
    _machines_done()
    r = asked.c.get(URL)
    assert (r.status_code, _said(r)) == (503, IM.NOT_HAD)
    monkeypatch.setattr(BI, "FAILED_AGAIN_S", 0)
    assert asked.c.get(URL).status_code == 202
    _machines_done()
    assert KEY in asked.store.objects


def test_memory_that_is_never_free_here_sends_it_to_a_machine(case, asked, machine, monkeypatch, tmp_path):  # noqa: F811
    whole = _by_a_worker(case, tmp_path)
    _stored(asked, case, CASE)
    monkeypatch.setattr(FI, "too_large", lambda ws: False)
    monkeypatch.setattr(FI, "room_for", lambda ws, here: False)
    asked.store.put_json(BUILD.key(FI.MARK), {"at": 1.0})
    assert BI.make_inside(job_id=JOB) == {"status": "asked of a machine"}
    _machines_done()
    assert asked.store.objects[KEY] == whole


# ==================================================================================================== on the machine
def test_the_run_leaves_nothing_to_carry_home_and_never_the_addresses(case, web, tmp_path, caplog):  # noqa: F811
    _stored(types.SimpleNamespace(store=web), case, CASE)
    (ws := tmp_path / "sent").mkdir()
    inside_job.pack(ws, case=web.create_download_url(object_key=CASE, expires_in=None),
                    to=web.create_upload_url(object_key=KEY, expires_in=None))
    with caplog.at_level("INFO"):
        said = inside_job.run_job(ws)
    assert not any(ws.iterdir()) and said["inside"]["cells"] == 512 and "127.0.0.1" not in caplog.text + json.dumps(said)
    assert len(web.objects[KEY]) == said["inside"]["bytes"]


def test_a_store_that_does_not_answer_is_asked_again_then_said(case, web, tmp_path, monkeypatch, caplog):  # noqa: F811
    _stored(types.SimpleNamespace(store=web), case, CASE)
    monkeypatch.setattr(inside_job.time, "sleep", lambda s: None)
    real, fails = inside_job._fetched, [2]

    def fetched(url, here):
        if fails[0]:
            fails[0] -= 1
            raise ConnectionError(url)
        return real(url, here)
    monkeypatch.setattr(inside_job, "_fetched", fetched)
    for left, rc in ((2, 0), (3, 1)):
        fails[0] = left
        (ws := tmp_path / f"sent{left}").mkdir()
        inside_job.pack(ws, case=web.create_download_url(object_key=CASE, expires_in=None),
                        to=web.create_upload_url(object_key=KEY, expires_in=None))
        assert inside_job.run_job(ws)["rc"] == rc
    assert "127.0.0.1" not in caplog.text


def test_the_runner_takes_it_for_what_it_is(tmp_path, monkeypatch):
    from meshpipeline.adapters.mesh_execution import gcs_exchange
    from meshpipeline.runtime import mesh_runner
    inside_job.pack(tmp_path, case="c", to="t")
    sent = []
    monkeypatch.setattr(gcs_exchange, "download_workspace", lambda uri: tmp_path)
    monkeypatch.setattr(gcs_exchange, "upload_result", lambda uri, ws, result: sent.append(result))
    monkeypatch.setattr(mesh_runner, "_beacon", lambda *a, **k: None)
    monkeypatch.setattr(inside_job, "run_job", lambda ws: {"rc": 0, "inside": {"bytes": 1}})
    assert mesh_runner.run("gs://b/i", "gs://b/o", inside_job.NAME, 60)["inside"] == {"bytes": 1} and len(sent) == 1
