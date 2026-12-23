# Responsibility: Verify the card / approval items of wave 3 (re-audit #2 application R7, R8, side notes) at the stage
#   before the plan step (an upload, the user's words, no approval, no job) where that stage applies, on the REAL
#   ownership check (engineer_chat.owns over purpose_map.opus_route): the older routes' rule card is never built for
#   Opus's part; an older change card pressed on a part that is Opus's now goes to Opus and starts nothing; a typed
#   gmsh CFD build is a flow build for the default limits, which read the cell setting; a thinking turn is not lost
#   inside its own clock.
# Boundaries: unit-level, with an in-memory object store; nothing is queued (EC.ask is replaced) and no database is
#   touched (the chat line is caught).
from __future__ import annotations

import time
import uuid
from types import SimpleNamespace

import pytest
from tests.unit.said_route import said_route

from meshpipeline.agents.intake import approval as ap
from meshpipeline.application import build_checks as BC
from meshpipeline.application import card_press as CP
from meshpipeline.application import engineer_chat as EC
from meshpipeline.application import engineer_followup as FU
from meshpipeline.application import intake_brief
from meshpipeline.contracts import object_storage

SID = uuid.UUID("bbbb1111-2222-4222-b222-cccccccccccc")
STEP = SimpleNamespace(suffix_hint=".step", original_filename="bracket.step")
THERMAL = SimpleNamespace(suffix_hint=".ecxml", original_filename="board.ecxml")        # the kept route's
NOTES = [{"id": "m1", "words": "make the wall layers finer near the inlet"}]


class _Store:
    def __init__(self):
        self.objects: dict[str, bytes] = {}

    def get_bytes(self, *, object_key):
        if object_key not in self.objects:
            raise object_storage.ObjectNotFound(object_key)
        return self.objects[object_key]

    def upload_file(self, *, local_path, object_key, **_):
        self.objects[object_key] = open(local_path, "rb").read()

    def delete_object(self, *, object_key):
        self.objects.pop(object_key, None)

    def exists(self, *, object_key):
        return object_key in self.objects


@pytest.fixture
def store(monkeypatch):
    s = _Store()
    monkeypatch.setattr(object_storage, "get_object_store", lambda: s)
    return s


def _session(words=("here is my part, please mesh it",), *, analysis: str | None = None, upload=STEP):
    """A session before its plan step: an upload, the user's words, no approval, no job; Opus's set_route when given."""
    messages = [{"role": "user", "content": w} for w in words]
    if analysis:
        messages = said_route(messages, analysis)
    return SimpleNamespace(id=SID, owner_id="alice", job_id=None, purpose="", dimensionality="", messages=messages,
                           geometry_source=upload, intake_gate={}, intake_patches=[], user_notes=[])


# ----------------------------------------------------------------------------- R7: no rule card for Opus's part
@pytest.mark.parametrize("analysis", [None, "fea", "external_cfd"])
def test_the_older_rule_card_is_never_built_on_opus_s_part(store, monkeypatch, analysis):
    built = []     # (approved_card swallows a failure, so the call itself is what is counted)
    monkeypatch.setattr(intake_brief, "build_brief", lambda s: built.append(s) or {"label": "Mesh plan"})
    row = _session(analysis=analysis)
    assert EC.owns(row) is True
    assert ap.approved_card(row) is None and built == []


def test_a_kept_route_still_keeps_its_approved_card(store, monkeypatch):
    monkeypatch.setattr(intake_brief, "build_brief", lambda _s: {"label": "Thermal mesh", "requirements_text": "x",
                                                                 "repair_goal": ""})
    row = _session(["how hot does this board get"], upload=THERMAL)
    assert EC.owns(row) is False
    card = ap.approved_card(row)
    assert card is not None and card["label"] == "Thermal mesh" and "requirements_text" not in card


# ------------------------------------------------------- R8: an older change card pressed on a part Opus owns now
def _ask() -> CP._Ask:
    return CP._Ask(SID, "alice", "", "", session_repo=None, db_factory=None, send_change=None)


def _no_change_run(monkeypatch):
    async def start_change(*_a, **_k):
        raise AssertionError("a change run was started by the press on Opus's part")
    monkeypatch.setattr(FU, "start_change", start_change)


async def test_an_older_change_card_on_opus_s_part_goes_to_opus_and_starts_nothing(store, monkeypatch):
    _no_change_run(monkeypatch)
    asked, said = [], []
    monkeypatch.setattr(EC, "ask", lambda session, **kw: asked.append(kw) or "k9")

    async def say(_ask, line, **kw):
        said.append((line, kw))
    monkeypatch.setattr(CP, "_say", say)
    row = _session()
    assert EC.owns(row)
    got = await CP._start_change(_ask(), row, {"data": {"of_job": "job1", "notes": NOTES}})
    assert len(asked) == 1 and asked[0]["kind"] == CP.CHANGE_PRESSED_KIND
    assert "make the wall layers finer near the inlet" in asked[0]["text"]
    assert "job_id" not in got and "change_of" not in got                  # nothing started
    assert got["reply"].startswith("Sent to Opus") and FU.CHANGING not in got["reply"]
    assert said == [(got["reply"], {})]


async def test_opus_not_reached_is_asked_twice_then_said_plainly(store, monkeypatch):
    _no_change_run(monkeypatch)
    tries = []
    monkeypatch.setattr(EC, "ask", lambda session, **kw: tries.append(kw) and "")

    async def say(*_a, **_k):
        raise AssertionError("nothing is said as sent when Opus was not asked")
    monkeypatch.setattr(CP, "_say", say)
    with pytest.raises(CP.Refused) as exc:
        await CP._start_change(_ask(), _session(), {"data": {"of_job": "job1", "notes": NOTES}})
    assert len(tries) == 2 and str(exc.value) == CP.CHANGE_NOT_ASKED


async def test_on_a_kept_route_the_change_card_s_press_starts_its_change_run(store, monkeypatch):
    from contextlib import asynccontextmanager
    started, said = [], []

    async def job(_db, job_id):
        return SimpleNamespace(id=job_id, owner_id="alice")

    async def start_change(_db, parent, notes):
        started.append([n["words"] for n in notes])
        return "job2"

    async def say(_ask, line, **kw):
        said.append((line, kw))

    @asynccontextmanager
    async def db():
        yield None
    monkeypatch.setattr(FU, "_job", job)
    monkeypatch.setattr(FU, "start_change", start_change)
    monkeypatch.setattr(CP, "_say", say)
    monkeypatch.setattr(EC, "ask", lambda *a, **k: (_ for _ in ()).throw(AssertionError("Opus asked off its part")))
    row = _session(["how hot does this board get"], upload=THERMAL)
    assert EC.owns(row) is False
    ask = CP._Ask(SID, "alice", "", "", session_repo=None, db_factory=db, send_change=None)
    got = await CP._start_change(ask, row, {"data": {"of_job": "job1", "notes": NOTES}})
    assert started == [["make the wall layers finer near the inlet"]]
    assert got["job_id"] == "job2" and got["change_of"] == "job1" and got["reply"].startswith(FU.CHANGING)


# ------------------------------------------------------------------------------------- side notes (build checks, clock)
def test_a_typed_gmsh_cfd_build_is_a_flow_build():
    # a typed gmsh CFD run records engine "gmsh" (no "<x>_cfd" engine exists): the build's own record says it is a flow
    # build - the ledger lists "Boundary layers" on a flow build only - so it gets the cell-limit check (end_to_end D1)
    from meshpipeline.application.build_ledger_record import steps_of
    flow_build = {"engine": "gmsh", "steps": steps_of([], flow=True)}
    fea_build = {"engine": "gmsh", "steps": steps_of([], flow=False)}
    assert BC.is_flow_build(flow_build) and not BC.is_flow_build(fea_build) and not BC.is_flow_build({"engine": "gmsh"})
    assert BC.route_of("gmsh", flow=True) == "cfd" and BC.route_of("gmsh") == "fea" and BC.route_of("netgen_fea") == "fea"
    assert [d["field"] for d in BC.defaults_for("gmsh", flow=True)] == ["cells"] and BC.defaults_for("gmsh") == []
    assert not hasattr(BC, "CFD_SUFFIX")


def test_check_build_gives_a_typed_gmsh_cfd_build_the_cell_limit(monkeypatch):
    from meshpipeline.application import build_ledger as L
    from meshpipeline.application.build_ledger_record import steps_of
    build = {"number": 1, "engine": "gmsh", "facts": {"cells": 9_000_000_000}, "steps": steps_of([], flow=True)}
    written: list = []
    monkeypatch.setattr(L, "get_build", lambda sid, n: build)
    monkeypatch.setattr(L, "part_checks", lambda sid: [])
    monkeypatch.setattr(L, "set_checks", lambda sid, n, checks: written.append(checks))
    rows = BC.check_build("sid", 1)
    assert [r["field"] for r in rows] == ["cells"] and rows[0]["result"] == "failed" and written


def test_the_default_cell_limit_reads_the_setting(monkeypatch):
    import meshpipeline.settings.policy as polcfg
    monkeypatch.setattr(polcfg, "CELL_BUILD_WITHOUT_ASKING", 7_000_000)
    assert BC.defaults_for("bodyfit")[0]["limit"] == 7_000_000
    assert BC.default_facts()[0]["limit"] == 7_000_000 and "7,000,000" in BC.default_facts()[0]["why"]


def test_a_thinking_turn_is_not_lost_inside_its_own_clock():
    assert not EC.overdue({"status": "thinking", "since": time.time() - (EC.TURN_STOP_S + 60)})
    assert EC.overdue({"status": "thinking", "since": time.time() - (EC.TURN_STOP_S + 200)})
