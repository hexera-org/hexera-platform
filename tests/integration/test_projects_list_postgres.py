# Responsibility: Verify THE PROJECTS LIST on a real Postgres: what its lean reads answer over stored rows - several runs in
#   a project, a run the build ledger does not know, a run whose payload was purged, one still going - each caller's own
#   rows and no other's, page after page, by a search, and that an unchanged list says so.
# Boundaries: application/projects.py over ProjectRepository; the wording and the order of the marks are
#   tests/unit/api/test_projects_list.py's.
from __future__ import annotations

import os
import uuid
from datetime import UTC, datetime, timedelta

import pytest

pytestmark = pytest.mark.asyncio

if not os.getenv("DATABASE_URL"):
    pytest.skip("a real PostgreSQL is required", allow_module_level=True)

T0 = datetime(2026, 12, 19, 9, 0, tzinfo=UTC)
#: a record as long as a real one, so that it is stored out of its row as they are
LONG = [f"line {i} of a long record" for i in range(3000)]


def _final(noun="elements", **more):
    return {"status": "succeeded", "reviewer_verdict": "passed", "requirement_caveats": [], "purpose": "structural",
            "mesh_size": {"noun": noun}, "report": LONG, **more}


async def _project(db, owner, name, *, org=None, at=T0, runs=()):
    """A project of `owner` with `runs` of (status, final record, in the ledger, payload kept)."""
    from meshpipeline.persistence.models import ChatSession, JobStatus, PartBuild, SimulationJob
    sid, ids = uuid.uuid4(), []
    db.add(ChatSession(id=sid, owner_id=owner, organization_id=org, name=name, created_at=at, updated_at=at))
    await db.flush()
    for k, (status, final, ledger, payload) in enumerate(runs):
        when, job = at + timedelta(minutes=k + 1), uuid.uuid4()
        over = status not in ("running", "pending")
        db.add(SimulationJob(id=job, owner_id=owner, organization_id=org, status=JobStatus(status), created_at=when,
                             updated_at=when, ended_at=when + timedelta(minutes=5) if over else None, current_attempt=1,
                             dispatch_payload={"session_id": str(sid), "purpose": "structural", "notes": LONG}
                             if payload else None, final_result=final))
        await db.flush()
        if ledger:
            db.add(PartBuild(session_id=sid, owner_id=owner, organization_id=org, number=k + 1, job_id=job))
        ids.append(str(job))
    await db.flush()
    return str(sid), ids


async def _list(db, owner, org="", **asked):
    from meshpipeline.api.v1.simulation import mesh_kind_of
    from meshpipeline.application import projects as P
    return await P.list_projects(db, owner, organization_id=str(org or ""), kind_of=mesh_kind_of, **asked)


async def test_a_project_and_its_runs_read_as_they_were_stored():
    from meshpipeline.persistence.session import get_db
    owner = f"owner-{uuid.uuid4().hex}"
    async with get_db() as db:
        sid, ids = await _project(db, owner, "Bracket", runs=[
            ("succeeded", _final("shell elements"), True, True), ("failed", {"status": "failed"}, True, True),
            ("succeeded", _final(), False, True), ("running", None, True, True)])
        purged, lone = await _project(db, owner, "Duct", at=T0 - timedelta(days=1),
                                      runs=[("succeeded", _final(), True, False), ("succeeded", _final(), False, False)])
        got = await _list(db, owner)
    by_id = {p["id"]: p for p in got["items"]}
    assert set(by_id) == {sid, purged, f"run:{lone[1]}"}, "a run nothing ties to a chat is a project of its own"
    assert [p["id"] for p in got["items"]][0] == sid and got["more"] is False and got["next"] is None
    first = by_id[sid]
    assert [r["id"] for r in first["runs"]] == ids[::-1] and first["run_count"] == 4 and first["latest_run_id"] == ids[3]
    assert [r["tone"] for r in first["runs"]] == ["live", "ok", "bad", "ok"]
    assert [r["kind_words"] for r in first["runs"]] == ["FEA", "FEA solid", "FEA", "Shell"]
    assert [r["build_name"] for r in first["runs"]] == ["Build 3", None, "Build 2", "Build 1"]
    assert [r["verdict"] for r in first["runs"]] == ["Running", "Passed", "Failed", "Passed"]
    assert [r["id"] for r in by_id[purged]["runs"]] == [lone[0]] and by_id[purged]["kind_words"] == "FEA solid"


async def test_each_caller_reads_their_own_projects_and_no_others():
    from meshpipeline.persistence.models import Organization
    from meshpipeline.persistence.session import get_db
    tag = uuid.uuid4().hex
    a, b, colleague, org = f"a-{tag}", f"b-{tag}", f"c-{tag}", uuid.uuid4()
    one = [("succeeded", _final(), True, True)]
    async with get_db() as db:
        db.add(Organization(id=org, name="A team", slug=f"team-{tag}"))
        await db.flush()
        mine, _ = await _project(db, a, "Bracket of a", runs=one)
        theirs, _ = await _project(db, b, "Bracket of b", runs=one)
        ours, _ = await _project(db, a, "Bracket of the team", org=org, runs=one)
        shared, _ = await _project(db, colleague, "Bracket of a colleague", org=org, runs=one)
        _none, stray = await _project(db, b, "Purged", runs=[("succeeded", _final(), False, False)])
        for asked in ({}, {"q": "bracket"}, {"q": "bracket fea"}):
            seen = {who: {p["id"] for p in (await _list(db, *who, **asked))["items"]}
                    for who in ((a, ""), (b, ""), (a, org), (colleague, org), (a, uuid.uuid4()), ("nobody", ""))}
            assert seen[(a, org)] == seen[(colleague, org)] == {ours, shared}, "a team reads the team's projects"
            assert seen[(a, "")] == {mine, ours} and theirs in seen[(b, "")] and not seen[(b, "")] & {mine, ours, shared}
            assert not seen[("nobody", "")] and not next(v for (w, o), v in seen.items() if o and o != org)
        assert f"run:{stray[0]}" in {p["id"] for p in (await _list(db, b))["items"]}


async def test_page_after_page_and_unchanged():
    from meshpipeline.application import projects as P
    from meshpipeline.persistence.models import SimulationJob
    from meshpipeline.persistence.session import get_db
    owner = f"owner-{uuid.uuid4().hex}"
    async with get_db() as db:
        for i in range(9):
            await _project(db, owner, f"Bracket {i}", at=T0 + timedelta(hours=i // 2),
                           runs=[("succeeded", _final(), True, True)] * (i % 3))
        whole = (await _list(db, owner))["items"]
        seen, after = [], None
        while True:
            got = await _list(db, owner, limit=4, after=after)
            seen += got["items"]
            if not got["next"]:
                break
            after = P.cursor_of(got["next"])
        assert len(whole) == 9 and seen == whole
        first = await _list(db, owner, limit=4)
        assert (await _list(db, owner, limit=4, known=first["stamp"]))["items"] is None
        job = await db.get(SimulationJob, uuid.UUID(next(p["latest_run_id"] for p in first["items"] if p["latest_run_id"])))
        job.final_result = _final(reviewer_verdict="failed")
        await db.flush()
        assert (await _list(db, owner, limit=4, known=first["stamp"]))["items"], "a verdict written later is a change"
