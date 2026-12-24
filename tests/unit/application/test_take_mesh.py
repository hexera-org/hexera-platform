# Responsibility: Verify what the page's "Use this mesh" is given and what a press does (application/take_mesh): the ready meshes
#   of a run with the run's own best first, each with its count, its worst value and what it misses in plain words; the press
#   written once as the mark the run reads; a second press, and one after the run chose or ended, changing nothing; and the
#   same through the API, for a single run and for one worker of a study, only on the caller's own part.
# Boundaries: a run's trace as engineer/build_trace writes it, the mark in an object store in memory; how the run then stops
#   and delivers is tests/unit/engineer/test_take_ready.
# Collaborates with: application/take_mesh.py, api/v1/workspace/ready_meshes.py, engineer/ready_mesh.py, study_service.py.
from __future__ import annotations

import json
import uuid
from types import SimpleNamespace

import pytest
from fastapi import FastAPI, HTTPException
from fastapi.testclient import TestClient
from tests.unit.engineer.test_engineer_review_3 import _Store

from meshpipeline.application import run_state as RS
from meshpipeline.application import study_service as SS
from meshpipeline.application import take_mesh as TM
from meshpipeline.artifact_keys import build_trace_key, study_run, take_ready_key
from meshpipeline.engineer import ready_mesh as RM
from meshpipeline.engineer.session import EngineerSession

JOB = str(uuid.UUID(int=5))
SID = str(uuid.UUID(int=77))


def solid(bid, count, worst, **kw):
    return {"build": bid, "elements": count, "quality": {"min": worst}, "meets": ["blocks about 6 mm"], **kw}


def trace(**kw):
    return {"builds": [{"id": "b1", "ok": True, "ended_at": 100.0}, {"id": "b2", "ok": False}, {"id": "b3", "ok": True, "ended_at": 300.0},
                       {"id": "b4", "ok": True, "ended_at": 400.0}],
            "best": "b3", "ready": [solid("b1", 81100, 0.234), solid("b3", 1204500, 0.31), solid("b4", 90000, 0.05)], **kw}


# ------------------------------------------------------------------------------------------------------- the list
def test_the_runs_own_best_stands_first_then_the_newest():
    got = TM.rows(trace())
    assert [r["build"] for r in got] == ["b3", "b4", "b1"] and [r["best"] for r in got] == [True, False, False]
    # each by its name in the Pipeline, where the one that made nothing has its place too
    assert [r["name"] for r in got] == ["Fix 1", "Change 2", "First mesh"]
    assert got[0]["count"] == "1,204,500 elements" and got[0]["worst"] == "worst shape 0.31"
    # the run's best may not be ready yet: then the newest ready one is what the run would take
    assert TM.rows(trace(best="b2"))[0]["build"] == "b4" and TM.rows(trace(best="b2"))[0]["best"] is True


def test_nothing_ready_is_nothing_at_all():
    assert TM.rows({}) == [] and TM.rows({"builds": [{"id": "b1"}], "best": None}) == []


def test_a_flow_mesh_counts_cells_and_says_its_own_worst_value():
    ready = {"build": "b1", "elements": 2100000, "quality": {"min": None, "max_non_ortho": 68.42, "max_skewness": 2.1}}
    got = TM.rows({"builds": [{"id": "b1", "cfd": {"engine": "snappy"}}], "ready": [ready]})
    assert got[0]["count"] == "2,100,000 cells" and got[0]["worst"] == "worst non-orthogonality 68.4°"
    del ready["quality"]
    assert "worst" not in TM.rows({"builds": [], "ready": [ready]})[0]


def test_what_it_misses_is_said_as_the_checks_say_it_and_never_what_nobody_asked_for():
    row = solid("b1", 10, 0.05, misses=[{"says": "holes about 2 mm.", "said": "holes about 2 mm (measured 3.14 mm)"},
                                        {"says": "fillets look round", "said": "fillets look round"},
                                        {"says": "gap under 0.1 mm", "said": "gap under 0.1 mm (measured 0.2 mm)", "your_own_target": "nobody asked for it"}],
                said_with_it=[{"what": "elements past the shape limit", "said_only": True},
                              {"what": "the parts are joined", "holds": True}, {"what": "the gap", "not_judged": True}])
    assert TM.misses_of(row) == ["holes about 2 mm (measured 3.14 mm)", "fillets look round", "elements past the shape limit"]
    assert TM.rows({"ready": [solid("b1", 10, 0.3, meets_everything_asked=True)]})[0]["meets_all"] is True


def miss(source, got=2.4, **line):
    """(the miss as the list of ready meshes has it, as the run's end tells it) for one line of the plan."""
    ln = {"id": "A1", "kind": "asked", "source": source, "measure": {"what": "element_size"}, **line}
    rec = {"measured": {"A1": got}, "verdicts": {"A1": False}, "numbers": {}}
    run = SimpleNamespace(t={"lines": [ln]}, s={"builds": {"b1": rec}})
    for name in ("_not_met", "unmet_of", "_row_said"):
        setattr(run, name, getattr(EngineerSession, name).__get__(run))
    return TM.misses_of({"misses": RM.lines_of(rec, [ln])[1]}), run.unmet_of("b1")["lines"]


@pytest.mark.parametrize(("line", "said"), [
    # what was asked and what it is; the number asked is said beside it only where the line's own words leave it out
    ({"says": "holes in the flange", "target": 2.0}, "holes in the flange (measured 2.4 mm, asked for about 2 mm)"),
    ({"says": "about 2 mm at the holes in the flange", "target": 2.0}, "about 2 mm at the holes in the flange (measured 2.4 mm)"),
    ({"says": "mostly quads", "measure": {"what": "kind_share"}, "at_least": 80}, "mostly quads (measured 2.4%, asked for at least 80%)"),
    ({"says": "hexahedra inside", "measure": {"what": "kind_share"}, "at_least": 50, "bar_is": "yours"}, "hexahedra inside (measured 2.4%)"),
    ({"says": "fillets look round", "measure": {"what": "by_eye"}, "got": None}, "fillets look round")])
def test_a_miss_is_said_in_the_same_words_as_at_the_runs_end(line, said):
    for source in ("words", "card"):
        assert miss(source, **line) == ([said], [f"Not met: {said}"])


def test_only_what_the_user_asked_for_is_said_to_be_asked():
    assert miss("plan", says="the web", target=2.0)[0] == ["the web (it came out at 2.4 mm, planned about 2 mm)"]
    assert miss("product", says="the web", target=2.0)[0] == ["the web (measured 2.4 mm)"]


# ------------------------------------------------------------------------------------------------------- the press
@pytest.fixture
def store(monkeypatch):
    from meshpipeline.contracts import object_storage as OS

    class Store(_Store):
        def get_bytes(self, *, object_key):
            with self._lock:
                return self.objects[object_key]
    held = Store()
    monkeypatch.setattr(OS, "get_object_store", lambda: held)
    return held


def keep(store, run, got):
    store.objects[build_trace_key(run)] = json.dumps(got).encode()


@pytest.fixture
def run(monkeypatch, store):
    """A single run as its records tell it: `state` is how it stands, `trace` what it wrote."""
    held = {"state": {"going": True}, "trace": trace()}

    async def read(_sid, _job):
        return held["state"], held["trace"], []
    monkeypatch.setattr(RS, "read", read)
    held["run"] = TM.Run(JOB, SID, job=JOB)
    return held


def mark(store, key=JOB):
    raw = store.objects.get(take_ready_key(key))
    return json.loads(raw) if raw else None


async def test_a_press_takes_the_runs_best_and_a_named_one_that_one(run, store):
    assert [m["build"] for m in (await TM.offered(run["run"]))["meshes"]] == ["b3", "b4", "b1"] and mark(store) is None
    got = await TM.take(run["run"])
    assert got == {"meshes": [], "over": True, "build": "b3", "says": "Finishing the mesh you chose"}
    # the mark is the one the run reads, whoever wrote it (engineer/session._ready_taken)
    assert RM.taken(JOB)["build"] == "b3" and mark(store)["why"] == RM.BY_BUTTON and mark(store)["words"]
    store.objects.pop(take_ready_key(JOB))
    assert (await TM.take(run["run"], "b1"))["build"] == "b1" and mark(store)["build"] == "b1"


async def test_a_second_press_answers_the_first_and_changes_nothing(run, store):
    await TM.take(run["run"], "b1")
    first = mark(store)
    assert (await TM.take(run["run"], "b4"))["build"] == "b1" and mark(store) == first
    # the page loaded again meanwhile hears the same, with nothing left to press
    assert await TM.offered(run["run"]) == {"meshes": [], "over": True, "build": "b1", "says": RM.LINES["taken"]}
    # ... also while Opus writes the report of it
    run["trace"] = trace(reporting=True)
    assert (await TM.offered(run["run"]))["over"] is True


@pytest.mark.parametrize("state, wrote", [
    ({"going": False}, {}),                                              # the run is over
    ({"going": True, "in_review": {"build": "b3"}}, {"done": True, "ready": None}),      # its mesh is in the checks
    ({"going": True}, {"reporting": True}),                              # Opus chose, and only writes its report
    ({"going": True}, {"ready": []})])                                   # nothing is ready (the run moved to a new machine)
async def test_a_press_too_late_or_with_nothing_ready_changes_nothing(run, store, state, wrote):
    run["state"], run["trace"] = state, trace(**wrote)
    # (the page hears that no build runs any more, and the line for it where Opus chose)
    over = {"meshes": [], "over": "ready" not in wrote or "done" in wrote, **({"says": "Opus chose the mesh it hands over"} if "reporting" in wrote else {})}
    assert await TM.offered(run["run"]) == await TM.take(run["run"], "b1") == over and mark(store) is None


async def test_a_build_that_is_not_ready_is_refused(run, store):
    with pytest.raises(TM.NotReady):
        await TM.take(run["run"], "b2")
    assert mark(store) is None


async def test_a_mark_that_cannot_be_read_still_offers_the_meshes(run, monkeypatch):
    def down(*_a, **_k):
        raise OSError("the store is away")
    monkeypatch.setattr(RM, "taken", down)
    assert len((await TM.offered(run["run"]))["meshes"]) == 3


# ------------------------------------------------------------------------------------------------------- the API
@pytest.fixture
def client(monkeypatch, run):
    from meshpipeline.api.v1.workspace import builds as B
    from meshpipeline.api.v1.workspace import ready_meshes as RMS
    from meshpipeline.api.v1.workspace.deps import NOT_FOUND, Part, part_session

    async def rows(_part):
        return [{"number": 1, "job_id": str(uuid.UUID(int=4))}, {"number": 2, "job_id": JOB},
                {"number": 3, "job_id": "", "study_id": "st_1"}, {"number": 4, "job_id": "", "study_id": "st_1"}, {"number": 5}]
    monkeypatch.setattr(B, "_builds", rows)

    async def mine(sid: uuid.UUID) -> Part:
        if str(sid) != SID:
            raise HTTPException(status_code=404, detail=NOT_FOUND)
        return Part(session_id=sid, session=None, owner_id="u1", organization_id="")
    app = FastAPI()
    app.include_router(RMS.router, prefix="/api/v1")
    app.dependency_overrides[part_session] = mine
    return TestClient(app)


def at(which, sid=SID):
    return f"/api/v1/parts/{sid}/builds/{which}/ready"


@pytest.mark.parametrize("which", ["2", JOB])
def test_a_run_is_named_by_its_build_or_its_job(client, store, which):
    assert client.get(at(which)).json()["meshes"][0]["build"] == "b3"
    assert client.post(at(which), json={"build": "b4"}).json()["build"] == "b4" and mark(store)["build"] == "b4"
    assert client.post(at(which)).json()["build"] == "b4"


def test_only_the_owners_part_only_its_builds_and_only_a_ready_one(client, store):
    other = str(uuid.UUID(int=78))
    assert client.get(at("2", other)).status_code == 404 and client.post(at("2", other)).status_code == 404
    assert client.get(at("9")).status_code == 404 and client.post(at(str(uuid.UUID(int=6)))).status_code == 404
    got = client.post(at("2"), json={"build": "b2"})
    assert got.status_code == 409 and got.json()["detail"] == "That mesh is not ready to use." and mark(store) is None


def test_the_route_is_served_with_the_workspace():
    from meshpipeline.api.v1.workspace import collect
    app = FastAPI()
    app.include_router(collect(), prefix="/api/v1")
    assert set(app.openapi()["paths"]["/api/v1/parts/{sid}/builds/{which}/ready"]) == {"get", "post"}


def test_one_worker_of_a_study_is_taken_from_as_a_run_is(client, store, monkeypatch):
    rows = {3: {"state": "working", "attempt": 2}, 4: {"state": "waiting", "attempt": 1}}
    monkeypatch.setattr(SS, "worker_brief", lambda _study, build: rows[build])
    keep(store, study_run("st_1", 3, 1), trace())                        # (the machine it was lost with had these)
    assert client.get(at("3")).json() == {"meshes": [], "over": False}
    keep(store, study_run("st_1", 3, 2), trace(best="b1"))
    assert client.get(at("3")).json()["meshes"][0]["build"] == "b1"
    assert client.post(at("3")).json()["over"] is True and mark(store, study_run("st_1", 3, 2))["build"] == "b1"
    # one that waits for a machine has nothing, nor has a build nothing makes
    for which in ("4", "5"):
        assert client.post(at(which)).json() == {"meshes": [], "over": False}
