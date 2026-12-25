# Responsibility: Verify THE PROJECTS LIST (19 Dec): one row per part's conversation with its runs inside (a redo in
#   the same chat is a run, never a row), newest activity first, titled by the user's name, else the file; read so that a
#   run's two big records are opened only for the projects that are returned, whatever else the tenant has; page by page
#   and by a search over every project, neither losing nor repeating one; told "unchanged" without opening a record; and
#   a rename that persists, is the caller's own and keeps its place.
# Boundaries: the application module and the routes over a session double that answers as the tables would. The same
#   reads on a real Postgres are tests/integration/test_projects_list_postgres.py's.
from __future__ import annotations

import time
import uuid
from datetime import UTC, datetime, timedelta
from types import SimpleNamespace

import pytest
from fastapi import HTTPException

from meshpipeline.api.v1 import projects as route
from meshpipeline.api.v1.simulation import mesh_kind_of
from meshpipeline.application import projects as P
from meshpipeline.persistence.models import ChatSession, JobStatus, SimulationJob
from meshpipeline.persistence.repositories import project_repository

pytestmark = pytest.mark.asyncio

T0 = datetime(2026, 12, 19, 9, 0, tzinfo=UTC)
PASSED = {"status": "succeeded", "reviewer_verdict": "passed", "requirement_caveats": [], "purpose": "structural",
          "mesh_size": {"noun": "elements"}}


def part(sid, *, name=None, file="fea_bracket.step", label="bracket", at=T0):
    return SimpleNamespace(id=sid, name=name, domain=label, file=file, created_at=at, updated_at=at)


def run(sid, *, at, status="succeeded", final=PASSED, number=None, file="fea_bracket.step", rerun=False):
    return SimpleNamespace(id=uuid.uuid4(), status=status, created_at=at, ended_at=at + timedelta(minutes=4),
                           updated_at=at + timedelta(minutes=4), current_attempt=1, failed_reason=None, is_rerun=rerun,
                           session_id=str(sid) if sid else None, purpose="structural", final=final,
                           file=file, label="bracket", build_number=number)


def grouped(parts, runs):
    return P.group(parts, sorted(runs, key=lambda r: r.created_at, reverse=True), kind_of=mesh_kind_of)


async def test_a_redo_in_the_same_chat_is_a_run_of_the_project_not_a_row():
    a, b = uuid.uuid4(), uuid.uuid4()
    runs = [run(a, at=T0 + timedelta(hours=1), number=1), run(a, at=T0 + timedelta(hours=2), number=2),
            run(a, at=T0 + timedelta(hours=3), number=3), run(b, at=T0 + timedelta(minutes=30), file="wing_v3.step")]
    got = grouped([part(a), part(b, file="wing_v3.step")], runs)
    assert [p["id"] for p in got] == [str(a), str(b)], "one row per project, the newest activity first"
    first = got[0]
    assert first["run_count"] == 3 and [r["build_number"] for r in first["runs"]] == [3, 2, 1]
    assert first["latest_run_id"] == first["runs"][0]["id"], "the row opens the chat at its newest run"
    assert first["title"] == "Fea bracket" and got[1]["title"] == "Wing v3"
    assert first["review_outcome"] == "passed" and first["mesh_kind"] == "fea_solid"
    assert (first["tone"], first["status_words"], first["kind_words"]) == ("ok", "Ready", "FEA solid")


async def test_the_marks_read_as_the_run_list_reads_them():
    assert P.mark("succeeded", "passed_with_notes") == {"tone": "ok", "status_words": "Ready",
                                                          "verdict": "Delivered, with notes"}
    assert P.mark("failed", "wrong_problem")["verdict"] == "Failed: the mesh did not fit the request"
    assert P.mark("running", None)["tone"] == "live"
    assert P.mark("some_new_state", None)["status_words"] == "Some new state"


#: The runs of a project, newest first, as (job status, final record), and how the project is marked: its tone, its
#: word, and what its title says.
CONCERNS = {**PASSED, "reviewer_verdict": "failed"}
ENDED = [
    ([("succeeded", PASSED)], ("ok", "Ready", "Passed")),
    ([("succeeded", CONCERNS)], ("ok", "Ready", "Delivered with concerns")),
    ([("succeeded", {**PASSED, "reviewer_verdict": None})], ("ok", "Ready", "Delivered, not reviewed")),
    ([("failed", {"status": "failed"})], ("bad", "Failed", "Failed")),
    ([("cancelled", {"status": "cancelled"})], ("", "Cancelled", "Cancelled")),
    ([("running", None)], ("live", "Running", "Running")),
    ([("running", None), ("succeeded", PASSED)], ("live", "Running", "Running")),
    ([("cancelled", None), ("succeeded", CONCERNS)], ("ok", "Ready", "Cancelled; an earlier mesh is ready")),
    ([("failed", None), ("cancelled", None), ("succeeded", PASSED)], ("ok", "Ready", "Failed; an earlier mesh is ready")),
    ([("cancelled", None), ("failed", None)], ("", "Cancelled", "Cancelled")),
    ([], ("", "No run yet", "No run yet")),
]


@pytest.mark.parametrize("runs, says", ENDED)
async def test_a_project_that_ended_is_green_with_a_mesh_and_red_without_one(runs, says):
    a = uuid.uuid4()
    rows = [run(a, at=T0 - timedelta(hours=k), status=status, final=final) for k, (status, final) in enumerate(runs)]
    got = grouped([part(a, at=T0 - timedelta(days=1))], rows)[0]
    assert (got["tone"], got["status_words"], got["verdict"]) == says
    # each run in the menu keeps its own mark: a failed one stays red over an earlier mesh
    own = {"succeeded": "ok", "failed": "bad", "cancelled": "", "running": "live"}
    assert [r["tone"] for r in got["runs"]] == [own[status] for status, _final in runs]


@pytest.mark.parametrize("status", [s.value for s in JobStatus])
async def test_no_run_is_ever_marked_yellow(status):
    for outcome in ("passed", "passed_with_notes", "delivered_with_concerns", "review_inconclusive", "asks_not_met",
                    "delivered_not_reviewed", "wrong_problem", None):
        assert P.mark(status, outcome)["tone"] in ("ok", "bad", "live", ""), (status, outcome)


async def test_a_part_with_no_run_yet_is_a_project_and_a_run_with_no_chat_is_its_own():
    a = uuid.uuid4()
    lone = run(None, at=T0 + timedelta(hours=5), file="duct.stp")
    got = grouped([part(a, at=T0)], [lone])
    by_id = {p["id"]: p for p in got}
    assert by_id[str(a)]["run_count"] == 0 and by_id[str(a)]["latest_run_id"] is None
    solo = by_id[f"run:{lone.id}"]
    assert solo["session_id"] is None and solo["run_count"] == 1 and solo["title"] == "Duct"


async def test_the_users_name_wins_over_the_file_and_a_rename_is_cleaned():
    a = uuid.uuid4()
    assert grouped([part(a, name="Left bracket, rev B")], [])[0]["title"] == "Left bracket, rev B"
    assert P.clean_name("  Left \n bracket  ") == "Left bracket"
    assert P.clean_name("   ") is None, "nothing typed puts the file's name back"
    assert len(P.clean_name("x" * 500)) == P.NAME_MAX
    assert P.project_title(name=None, file=None, label=None) == "Untitled project"


class _Result:
    def __init__(self, rows):
        self._rows = rows

    def all(self):
        return self._rows

    def first(self):
        return self._rows[0] if self._rows else None


class _Recorder:
    """An AsyncSession double that records every statement and answers with the rows it was given: the parts, every run's
    place, or the runs a statement asks for by their ids."""

    def __init__(self, parts=(), runs=()):
        self.statements, self.opened = [], []
        self.parts, self.runs = list(parts), list(runs)

    async def execute(self, statement):
        self.statements.append(statement)
        if statement.selected_columns[0].table.name != "simulation_jobs":
            return _Result(self.parts)
        ids = statement.compile().params.get("ids")
        if ids is None:
            return _Result(self.runs)
        self.opened += ids
        wanted = set(ids)
        return _Result([r for r in self.runs if r.id in wanted])


def _big_columns(statement):
    """The whole JSON columns a statement selects (a key read inside jsonb_build_object is not one)."""
    whole = {SimulationJob.__table__.c.dispatch_payload, SimulationJob.__table__.c.final_result,
             ChatSession.__table__.c.messages}
    return [c for c in statement.selected_columns if any(c is w for w in whole)]


def _many(projects=60, runs_each=8):
    parts, runs = [], []
    for i in range(projects):
        sid = uuid.uuid4()
        parts.append(part(sid, file=f"part_{i}.step", at=T0 + timedelta(minutes=i)))
        for n in range(runs_each):
            runs.append(run(sid, at=T0 + timedelta(minutes=i, seconds=n), number=n + 1))
    runs.sort(key=lambda r: r.created_at, reverse=True)
    return parts, runs


async def listed(db, **asked):
    return await P.list_projects(db, "engineer@example.com", kind_of=mesh_kind_of, **asked)


async def test_only_the_runs_of_the_projects_returned_are_opened():
    """24 Dec: 8 rows took as long as 500, for every run of the tenant was opened for them."""
    parts, runs = _many()
    db = _Recorder(parts, runs)
    got = await listed(db, limit=8)
    assert len(db.statements) == 3, "the parts, the runs' places and the runs shown: never a read per row"
    for st in db.statements:
        assert not _big_columns(st), f"the list selects a whole JSON column: {_big_columns(st)}"
    assert [p["file"] for p in got["items"]] == [f"part_{i}.step" for i in range(59, 51, -1)] and got["more"] is True
    assert sorted(db.opened) == sorted(uuid.UUID(r["id"]) for p in got["items"] for r in p["runs"])
    assert len(db.opened) == 8 * 8


async def test_the_light_reads_open_no_record_the_ledger_can_answer_for():
    """The runs' places are read for the tenant's whole history: the only key they take from a payload is the session of
    a run the build ledger does not know."""
    from sqlalchemy.dialects import postgresql
    db = _Recorder()
    await listed(db)
    parts_sql, places_sql = (str(st.compile(dialect=postgresql.dialect())) for st in db.statements)
    assert "final_result" not in places_sql and places_sql.count("dispatch_payload ->") == 1, places_sql
    assert "coalesce(CAST(part_builds.session_id AS TEXT), simulation_jobs.dispatch_payload" in places_sql, places_sql
    assert "simulation_jobs" not in parts_sql and "messages" not in parts_sql, parts_sql


async def test_a_run_opens_each_of_its_records_for_all_its_keys_together():
    """Each `->` on a stored record unpacks the whole of it: nine keys, nine times (0.3 ms each on 60 KB)."""
    from sqlalchemy.dialects import postgresql
    a = uuid.uuid4()
    db = _Recorder([part(a)], [run(a, at=T0)])
    await listed(db)
    sql = str(db.statements[-1].compile(dialect=postgresql.dialect()))
    assert "->" not in sql, sql
    assert sql.count("jsonb_to_record") == 2, sql
    for key in project_repository.FINAL_KEYS:
        assert f"{key} JSONB" in sql, key


async def test_hundreds_of_runs_group_in_well_under_a_second():
    parts, runs = _many(projects=150, runs_each=12)        # 1,800 runs
    db = _Recorder(parts, runs)
    t = time.perf_counter()
    got = await listed(db)
    took = time.perf_counter() - t
    assert len(got["items"]) == 150 and got["more"] is False
    assert took < 0.5, f"grouping 1,800 runs took {took:.2f} s"


async def test_page_after_page_every_project_comes_once_in_the_lists_order():
    parts, runs = _many(projects=23, runs_each=2)
    same = [part(uuid.uuid4(), file=f"tie_{i}.step", at=T0 + timedelta(minutes=5)) for i in range(6)]   # (one moment for all)
    lone = [run(None, at=T0 + timedelta(minutes=k, seconds=30), file=f"lone_{k}.stp") for k in range(3)]
    db = _Recorder([*parts, *same], sorted([*runs, *lone], key=lambda r: r.created_at, reverse=True))
    whole = (await listed(db))["items"]
    assert len(whole) == 23 + 6 + 3
    seen, place, pages = [], "", 0
    while True:
        got = await listed(db, limit=7, after=P.cursor_of(place) if place else None)
        seen, pages = seen + got["items"], pages + 1
        assert got["more"] is (got["next"] is not None)
        if not got["next"]:
            break
        place = got["next"]
    assert pages == 5 and seen == whole


async def test_a_page_no_list_ever_ended_at_is_refused():
    for words in ("yesterday", "2026-12-19T09:00:00+00:00", "~", "nothing~x"):
        with pytest.raises(HTTPException) as e:
            await route.list_projects(SimpleNamespace(headers={}), before=words, owner_id="o", organization_id="")
        assert e.value.status_code == 422, words


async def test_a_search_finds_every_project_by_title_file_and_kind_of_mesh():
    parts, runs = _many(projects=60, runs_each=2)
    a, b = uuid.uuid4(), uuid.uuid4()
    old = T0 - timedelta(days=30)
    parts += [part(a, name="Left Wing, rev B", file="body_7.step", at=old), part(b, file="old_door.stp", at=old)]
    runs += [SimpleNamespace(**{**vars(run(b, at=old, file="old_door.stp")),
                                "final": {**PASSED, "mesh_size": {"noun": "shell elements"}}})]
    db = _Recorder(parts, runs)

    async def found(q, **asked):
        db.opened.clear()
        return [p["session_id"] for p in (await listed(db, limit=8, q=q, **asked))["items"]]

    assert await found("WING left") == [str(a)], "every word, in any order, whatever its case"
    assert await found("body_7.step") == [str(a)], "a renamed project is still found by its file"
    assert await found("old door") == [str(b)], "the oldest one too, far beyond the rows of one page"
    assert len(db.opened) == 1, "a word in the title opens no run but the shown one's"
    assert await found("shell") == [str(b)] and await found("door shell") == [str(b)]
    assert await found("wing shell") == [] and await found("zzz") == []
    assert db.opened == [], "a word no kind of mesh has opens nothing"
    # a search is paged as the list is
    first = await listed(db, limit=40, q="part_")
    rest = await listed(db, limit=40, q="part_", after=P.cursor_of(first["next"]))
    assert len(first["items"]) == 40 and len(rest["items"]) == 20 and rest["next"] is None
    assert not {p["id"] for p in first["items"]} & {p["id"] for p in rest["items"]}


async def test_an_unchanged_list_is_told_so_without_opening_a_record():
    parts, runs = _many(projects=12, runs_each=3)
    db = _Recorder(parts, runs)
    first = await listed(db, limit=8)
    db.opened.clear()
    again = await listed(db, limit=8, known=first["stamp"])
    assert again["items"] is None and again["stamp"] == first["stamp"] and db.opened == []
    newest, live = runs[0], runs[1]
    for change, back in (
            (lambda: setattr(newest, "status", "failed"), lambda: setattr(newest, "status", "succeeded")),
            (lambda: setattr(newest, "updated_at", T0 + timedelta(days=1)), lambda: setattr(newest, "updated_at", first_write)),
            (lambda: setattr(parts[-1], "name", "Another name"), lambda: setattr(parts[-1], "name", None)),
            (lambda: db.runs.remove(newest), lambda: db.runs.insert(0, newest))):
        first_write = newest.updated_at
        change()
        assert (await listed(db, limit=8, known=first["stamp"]))["items"], "what a row says has changed"
        back()
        assert (await listed(db, limit=8, known=first["stamp"]))["items"] is None
    # a run that goes on is written every few seconds, which is no change; a change the page does not show is none either
    live.status, live.ended_at = "running", None
    running = (await listed(db, limit=8))["stamp"]
    live.updated_at += timedelta(seconds=9)
    parts[0].name = "The oldest one"
    assert (await listed(db, limit=8, known=running))["items"] is None


async def test_the_route_answers_304_to_the_etag_it_gave(monkeypatch):
    from fastapi import FastAPI
    from fastapi.testclient import TestClient
    parts, runs = _many(projects=5, runs_each=1)

    class _Db(_Recorder):
        async def __aenter__(self):
            return self

        async def __aexit__(self, *exc):
            return False

    monkeypatch.setattr(route, "get_db", lambda: _Db(parts, runs))
    app = FastAPI()
    app.include_router(route.router, prefix="/projects")
    app.dependency_overrides[route.owner_dep] = lambda: "o"
    app.dependency_overrides[route.org_dep] = lambda: ""
    client = TestClient(app)
    first = client.get("/projects?limit=3")
    assert first.status_code == 200 and set(first.json()) == {"items", "more", "next"} and len(first.json()["items"]) == 3
    again = client.get("/projects?limit=3", headers={"If-None-Match": first.headers["etag"]})
    assert again.status_code == 304 and again.content == b"" and again.headers["etag"] == first.headers["etag"]
    assert client.get("/projects?limit=4", headers={"If-None-Match": first.headers["etag"]}).status_code == 200
    rest = client.get("/projects", params={"before": first.json()["next"]}).json()
    assert len(rest["items"]) == 2 and rest["next"] is None
    # the page of the release before asks without a word more, and gets its whole list
    assert len(client.get("/projects").json()["items"]) == 5


async def test_nobody_gets_more_than_the_most_rows_of_one_read(monkeypatch):
    monkeypatch.setattr(P, "PROJECTS_MAX", 4)
    parts, runs = _many(projects=9, runs_each=1)
    got = await listed(_Recorder(parts, runs), limit=100000)
    assert len(got["items"]) == 4 and got["more"] is True


async def test_the_reads_are_scoped_to_the_caller():
    a, org = uuid.uuid4(), uuid.uuid4()
    for asked, column, value in (({}, "owner_id", "engineer@example.com"),
                                 ({"organization_id": str(org)}, "organization_id", org)):
        db = _Recorder([part(a)], [run(a, at=T0)])
        await listed(db, q="shell bracket", **asked)       # (the reads of a search are among them)
        assert len(db.statements) >= 3
        for st in db.statements:
            compiled = st.compile()
            table = st.selected_columns[0].table.name
            assert f"{table}.{column} = " in str(compiled) and value in compiled.params.values(), str(compiled)


class _NullDb:
    async def __aenter__(self):
        return object()

    async def __aexit__(self, *exc):
        return False


async def test_a_rename_of_someone_elses_project_is_not_found(monkeypatch):
    async def none(*a, **k):
        return None

    monkeypatch.setattr(route, "get_db", lambda: _NullDb())
    monkeypatch.setattr(route.P, "rename_project", none)
    with pytest.raises(HTTPException) as e:
        await route.rename_project(uuid.uuid4(), route.RenameIn(name="Mine now"), owner_id="o", organization_id="")
    assert e.value.status_code == 404


async def test_a_rename_persists_through_the_repository_and_answers_the_new_title(monkeypatch):
    sid, stored = uuid.uuid4(), {}

    async def rename(db, session_id, owner_id, *, organization_id="", name):
        stored[session_id] = name
        return True

    async def one(db, session_id, owner_id, *, organization_id=""):
        return part(session_id, name=stored.get(session_id))

    monkeypatch.setattr(P.repo, "rename", rename)
    monkeypatch.setattr(P.repo, "part", one)
    got = await P.rename_project(object(), sid, "o", "  Left  bracket ")
    assert stored[sid] == "Left bracket" and got["title"] == "Left bracket" and got["name"] == "Left bracket"
    got = await P.rename_project(object(), sid, "o", "")
    assert stored[sid] is None and got["title"] == "Fea bracket", "an empty name puts the file's name back"


async def test_the_rename_keeps_the_projects_place_in_the_list():
    from meshpipeline.persistence.repositories.project_repository import ProjectRepository

    class _Db:
        async def execute(self, statement):
            self.statement = statement
            return SimpleNamespace(rowcount=1)

    db = _Db()
    assert await ProjectRepository().rename(db, uuid.uuid4(), "o", name="New") is True
    sql = str(db.statement.compile())
    assert "updated_at=chat_sessions.updated_at" in sql.replace(" ", ""), "a rename is not activity"


async def test_a_run_is_named_by_its_build_the_pickers_way_never_its_ledger_number():
    """Wave 10: the projects menu says "Build 3" (the build picker's name, sent as build_name), never "Build #14"."""
    a = uuid.uuid4()
    named = run(a, at=T0, number=14)
    named.build_k = 3
    got = grouped([part(a)], [named, run(a, at=T0 + timedelta(hours=1))])
    assert [r["build_name"] for r in got[0]["runs"]] == [None, "Build 3"]
    db = _Recorder([part(a)], [named])
    await listed(db)
    from sqlalchemy.dialects import postgresql
    runs_sql = str(db.statements[-1].compile(dialect=postgresql.dialect()))
    assert "AS build_k" in runs_sql and "count(distinct(part_builds_1.study_id))" in runs_sql
    assert "part_builds_1.session_id = part_builds.session_id" in runs_sql      # (counted within the run's own part)


def test_the_menus_build_k_rule_is_the_pickers_for_a_single_build():
    """project_repository._build_k counts the single builds up to the run's build and the families and studies started
    before it: the same "Build k" the picker (application/build_slots.picker_names) gives every single build."""
    import json
    from pathlib import Path

    from meshpipeline.application.build_slots import picker_names
    cases = json.loads((Path(__file__).resolve().parents[2] / "fixtures" / "build_picker" / "picker_names.json")
                       .read_text(encoding="utf-8"))
    checked = 0
    for c in cases.values():
        rows = c["rows"]
        names = picker_names(rows, c["studies"])
        for r in rows:
            if r["study_id"]:
                continue
            n = r["number"]
            k = (sum(1 for x in rows if not x["study_id"] and x["number"] <= n)
                 + len({x["study_id"] for x in rows if x["study_id"] and x["number"] < n}))
            assert names[n] == f"Build {k}"
            checked += 1
    assert checked >= 5
