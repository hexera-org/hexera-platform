# Responsibility: Verify a study round (a study's first round on its card's Proceed, its later rounds, and a mesh
#   family's builds, which are study rounds) passes the same credit gate a single run does: a tenant that cannot pay
#   starts no build, and the gate is asked for every build the round would start.
from __future__ import annotations

import uuid
from types import SimpleNamespace
from typing import Any

import pytest
from tests import _press as press

import meshpipeline.contracts.workspace  # noqa: F401
import meshpipeline.settings.policy as polcfg
from meshpipeline.application import credit_service, spend_gate
from meshpipeline.application import study_service as SS

SID = "33333333-3333-4333-8333-333333333333"
ORG = str(uuid.uuid4())


class _Ledger:
    def __init__(self) -> None:
        self.rows: dict[int, dict[str, Any]] = {}

    def reserve_build(self, session_id, *, parent, study_id, round, started_by, worker_mode, engine):
        n = len(self.rows) + 1
        self.rows[n] = {"number": n, "id": f"b_{n}", "job_id": "", "parent": parent, "study_id": study_id,
                        "round": round, "status": "building", "status_words": "Building", "engine": engine or "",
                        "started_by": started_by, "worker_mode": worker_mode, "facts": {}, "summary": ""}
        return n

    def list_builds(self, session_id, *, study_id=None):
        return [r for _n, r in sorted(self.rows.items()) if study_id is None or r["study_id"] == study_id]

    def finish_build(self, session_id, number, **fields):
        self.rows.setdefault(int(number), {}).update(fields)

    def get_build(self, session_id, number):
        return self.rows.get(int(number))


@pytest.fixture
def eng():
    SS.reset()
    SS.use_memory()
    ledger, started, asked = _Ledger(), [], []
    state = {"refuse": ""}

    def admit(owner, org, builds):
        asked.append((owner, org, builds))
        if state["refuse"]:
            raise SS.StudyError(state["refuse"])
    SS.configure(ledger=ledger, pusher=lambda *a: None, hooks=lambda *a: None,
                 starter=lambda study_id, build: started.append(build), owner=lambda sid: ("u1", ORG),
                 admit=admit, pool=16)
    yield SimpleNamespace(ledger=ledger, started=started, asked=asked, state=state)
    SS.reset()


def _study(budget: int = 6):
    return SS.create_study(SID, kind="study", name="s", aim=None, limits=[], vary=[], worker_mode="fix",
                           plan="p", budget_builds=budget, card_numbers=["cells"])


def _briefs(n: int) -> list[dict]:
    return [{"commands": [], "mode": "fix", "report": ["cells"]} for _ in range(n)]


def test_a_tenant_that_cannot_pay_starts_no_build_of_the_first_round(eng):
    st = _study()
    eng.state["refuse"] = "You are out of credits, so this run was not started."
    with press.study(st.id), pytest.raises(SS.StudyError, match="out of credits"):
        SS.start_round(st.id, why="map", briefs=_briefs(3))
    assert eng.ledger.rows == {} and eng.started == []
    got = SS.get_study(st.id)
    assert got.status == "waiting_proceed" and got.budget.used == 0
    assert eng.asked == [("u1", ORG, 3)]


def test_the_gate_is_asked_for_every_build_the_round_starts_within_the_budget(eng):
    st = _study(budget=4)
    with press.study(st.id):
        SS.start_round(st.id, why="map", briefs=_briefs(3))
    SS.start_round(st.id, why="more", briefs=_briefs(5))     # only one build is left in the budget
    assert eng.asked == [("u1", ORG, 3), ("u1", ORG, 1)]
    assert len(eng.started) == 4


def test_a_later_round_is_refused_once_the_credits_are_gone(eng):
    st = _study()
    with press.study(st.id):
        SS.start_round(st.id, why="map", briefs=_briefs(2))
    eng.state["refuse"] = "You are out of credits, so this run was not started."
    with pytest.raises(SS.StudyError, match="out of credits"):
        SS.start_round(st.id, why="near the best", briefs=_briefs(2))
    assert len(eng.started) == 2 and SS.get_study(st.id).budget.used == 2


# --------------------------------------------------------------------------------- the real gate behind the port
@pytest.fixture
def broke(monkeypatch):
    from contextlib import asynccontextmanager

    from meshpipeline.application import engineer_followup
    seen: dict[str, Any] = {}

    @asynccontextmanager
    async def _db():
        yield None

    async def _get_by_id(db, organization_id):
        return SimpleNamespace(id=organization_id, plan="", subscription_status="")

    async def _balance(db, *, organization_id):
        return seen.setdefault("balance", 0)

    async def _running(db, organization_id):
        return 0
    monkeypatch.setattr(engineer_followup, "_own_db", _db)
    monkeypatch.setattr(spend_gate.organization_repo, "get_by_id", _get_by_id)
    monkeypatch.setattr(spend_gate.job_repo, "count_active_for_organization", _running)
    monkeypatch.setattr(credit_service, "balance", _balance)
    monkeypatch.setattr(polcfg, "JOB_BASE_CREDITS", 10)
    monkeypatch.setattr(polcfg, "CREDIT_GATE_ENABLED", True)
    return seen


@pytest.mark.asyncio
async def test_out_of_credits_is_said_as_the_studys_refusal(broke):
    broke["balance"] = 0
    with pytest.raises(SS.StudyError, match="out of credits"):
        await SS.credit_check("a@example.com", ORG, 1)


@pytest.mark.asyncio
async def test_a_balance_must_cover_every_build_of_the_round(broke):
    broke["balance"] = 25                              # two runs' base charge, not three
    await SS.credit_check("a@example.com", ORG, 2)
    with pytest.raises(SS.StudyError):
        await SS.credit_check("a@example.com", ORG, 3)
