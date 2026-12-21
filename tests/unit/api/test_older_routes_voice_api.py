# Responsibility: Verify the api half of wave 4 group A at the stage BEFORE THE PLAN STEP (no intake approval yet) on a
#   part Opus owns: the page's confirm of the part check sends nothing in the user's name and says nothing (chat flow,
#   20 Dec: silent bookkeeping - no declaration, no CONTINUE_TEXT turn, no turn asked of Opus), a kept route still picks
#   up with its CONTINUE_TEXT turn, the restage flag after Opus's set_route compares Opus's stage with the route it set
#   (no word rule), the history says who owns the part (so a reloaded page keeps it), and a retried naming on Opus's
#   part gets no user words.
# Boundaries: the routes with the session, the store, the chat turn and the engineer queue stood in for; fea_check,
#   card_rule and purpose_map are the real ones, and so is the ownership check (engineer_chat.owns) wherever a test
#   reads it: Opus's part is an upload with Opus's set_route (opus_meshes true), a kept one the same upload with
#   opus_meshes false (re-audit 8 tests ROUTE 26/27). No database, no model, no worker.
from __future__ import annotations

import uuid
from contextlib import asynccontextmanager
from types import SimpleNamespace

import pytest
from tests.unit.agents.intake import kept_part
from tests.unit.api.test_geometry_fea_confirm import SID, stage  # noqa: F401 - the fixture

from meshpipeline.api.v1 import chat as chatmod
from meshpipeline.api.v1 import geometry as route
from meshpipeline.application import engineer_chat as EC
from meshpipeline.application import fea_check
from meshpipeline.application import geometry_hold as gh
from meshpipeline.application import purpose_map as pm


def _opus(monkeypatch, session, analysis: str = "internal_cfd", stage_route: str = fea_check.STAGE_FLOW) -> list:
    """The part (an upload) is Opus's: Opus set `analysis` with set_route and meshes it itself, so the real check owns
    it on `stage_route`; the turns asked of Opus, kept."""
    session.messages = pm.with_route_set(session.messages, analysis)
    assert EC.owns(session) and fea_check.opus_stage(session) == stage_route
    asked: list = []
    monkeypatch.setattr(EC, "ask", lambda session, **kw: asked.append(kw) or "k-confirmed")
    return asked


def _no_user_turn(monkeypatch) -> list:
    sent: list = []

    async def _turn(body, owner_id, organization_id):
        sent.append(body.content)
        return SimpleNamespace(model_dump=lambda mode="json": {"reply": "What will you analyze?"})
    monkeypatch.setattr(chatmod, "chat_message", _turn)
    return sent


# --------------------------------------------------------------- the page's confirm (application R1, decision 1) ----
@pytest.mark.asyncio
async def test_on_opus_s_part_the_page_s_confirm_sends_nothing_and_says_nothing(stage, monkeypatch):  # noqa: F811
    session, _ = stage(["water flows through it"], kept=None)
    asked = _opus(monkeypatch, session)
    sent = _no_user_turn(monkeypatch)
    before = list(session.messages)
    out = await route.confirm_check(SID, route.ConfirmIn(unit="mm", input_kind="solid-body", flow="internal",
                                                         openings=[]), "alice", "org-1")
    assert not getattr(session, "intake_gate", None)                     # before the plan step
    assert sent == [] and "continued_with" not in out                    # no CONTINUE_TEXT turn
    assert asked == [] and out["next"] is None and out["message"] == ""  # no turn asked of Opus, nothing said
    assert session.messages == before                                    # no declaration joins the conversation


@pytest.mark.asyncio
async def test_a_kept_route_still_picks_up_with_its_continue_turn(stage, monkeypatch):  # noqa: F811
    session, _ = stage(["FEA, shell meshing"])                    # Opus said it does not mesh this shell
    assert not EC.owns(session)                                   # the real check: the kept route's
    monkeypatch.setattr(EC, "ask", lambda *a, **k: pytest.fail("a kept route's confirm asked Opus"))
    sent = _no_user_turn(monkeypatch)
    out = await route.confirm_check(SID, route.ConfirmIn(unit="mm"), "alice", "org-1")
    assert sent == [gh.CONTINUE_TEXT] and out["continued_with"] == gh.CONTINUE_TEXT


# ---------------------------------------------------------------------- the restage flag (api R1) ----
@pytest.fixture
def route_set(monkeypatch):
    """_route_set's collaborators: Opus's set_route row `analysis`, the conversation before and after the keep."""
    from meshpipeline.agents.intake import message as msg
    from meshpipeline.engineer.ws_tools import route_set as RS

    def _with(analysis: str, before_stage: str):
        row = {"key": "k1", "analysis": analysis, "opus": True}
        session = SimpleNamespace(id=uuid.uuid4(), job_id=None, messages=[{"role": "user", "content": "stress it"}])
        monkeypatch.setattr(RS, "pending", lambda sid, key: row)
        monkeypatch.setattr(RS, "settled", lambda *a, **k: None)
        monkeypatch.setattr(RS, "follow_text", lambda row: "")
        monkeypatch.setattr(EC, "owed", lambda sid: {"key": "k1"})
        monkeypatch.setattr(fea_check, "opus_stage", lambda s: before_stage)

        async def _keep(session_id, row, **kw):
            return list(session.messages), pm.with_route_set(session.messages, row["analysis"])
        monkeypatch.setattr(msg, "keep_route_set", _keep)

        @asynccontextmanager
        async def _db():
            yield SimpleNamespace()
        monkeypatch.setattr(chatmod, "get_db", _db)

        class _Repo:
            async def get_for_owner(self, db, session_id, owner_id, organization_id=""):
                return session
        return session, _Repo()
    return _with


@pytest.mark.asyncio
@pytest.mark.parametrize(("analysis", "before", "restage"), [
    ("external_cfd", fea_check.STAGE_FEA, True),       # Opus moved the part from FEA to a flow: the stage opens again
    ("fea", fea_check.STAGE_FEA, False),               # the same route: nothing opens again
    ("internal_cfd", "", False),                       # no stage stood yet: nothing to open again
])
async def test_the_restage_flag_compares_opus_s_stage_with_the_route_it_set(route_set, monkeypatch, analysis, before,
                                                                           restage):
    session, repo = route_set(analysis, before)

    def _no(*a, **k):
        raise AssertionError("a word rule read the user's words on a part Opus owns")
    monkeypatch.setattr(pm, "reading_for", _no)
    got = await chatmod._route_set(session.id, "k1", repo, "alice", "org-1")
    assert got == ({"restage": True} if restage else {})


# ------------------------------------------------------------------- the history's owner (console R1) ----
@pytest.mark.asyncio
@pytest.mark.parametrize("owned", [True, False])
async def test_the_history_says_whether_opus_owns_the_part(monkeypatch, owned):
    from meshpipeline.persistence.repositories import session_repository as srmod

    # the real check decides (re-audit 8 tests ROUTE 26): after a run on the part's upload, Opus's 3D external flow
    # round it (set_route, opus_meshes true), or the sheet-metal shell Opus handed to the kept shell route (opus_meshes
    # false), which a structural purpose the run wrote afterwards does not take back (engineer_chat.handed_off)
    if owned:
        said = pm.with_route_set([{"role": "user", "content": "air flows round the car at 30 m/s"}], "external_cfd")
        session = kept_part.session(messages=said, purpose="external_cfd", dimensionality="3D", job_id=uuid.uuid4())
    else:
        said = kept_part.opus_off([{"role": "user", "content": "stresses in this sheet-metal bracket"}], "fea")
        session = kept_part.session(messages=said, purpose="structural", dimensionality="3D", job_id=uuid.uuid4())
    assert EC.owns(session) is owned

    class _Repo:
        async def get_for_owner(self, db, session_id, owner_id, organization_id=""):
            return session
    monkeypatch.setattr(srmod, "SessionRepository", _Repo)

    @asynccontextmanager
    async def _db():
        yield SimpleNamespace()
    monkeypatch.setattr(chatmod, "get_db", _db)

    async def _zero(*a, **k):
        return 0

    async def _none(*a, **k):
        return None

    async def _owed(*a, **k):
        return None, False

    async def _same(sid, messages):
        return messages

    async def _empty(*a, **k):
        return []
    monkeypatch.setattr(chatmod, "_keep_unasked", _zero)
    monkeypatch.setattr(chatmod, "_keep_owed", _owed)
    monkeypatch.setattr(chatmod, "_live_card", _none)
    monkeypatch.setattr(chatmod, "_decorated", _same)
    monkeypatch.setattr(chatmod, "_last_choices", _empty)
    monkeypatch.setattr(chatmod, "_history_brief", _none)
    monkeypatch.setattr(chatmod, "_stage_open_again", _none)
    got = await chatmod.get_chat_history(session.id, owner_id="alice", organization_id="org-1")
    assert got["opus"] is owned and got["brief"] is None


# ------------------------------------------------------------------- a retried naming (decision 3) ----
@pytest.mark.asyncio
@pytest.mark.parametrize("owned", [True, False])
async def test_a_retried_naming_on_opus_s_part_gets_no_user_words(monkeypatch, owned):
    from meshpipeline.application import geometry_check as gc
    from meshpipeline.persistence import session as dbmod

    # the real check decides: Opus's external flow round the car's STEP upload, or the 2D section of it Opus handed to
    # the kept 2D route (set_route two_d, opus_meshes false)
    words = [{"role": "user", "content": "a 2D section through the intake of a car, air at 30 m/s"}]
    words = pm.with_route_set(words, "external_cfd") if owned else kept_part.opus_off_2d(words, "cfd")
    session = kept_part.session(sid=SID, messages=words)
    assert EC.owns(session) is owned

    async def _owned_session(session_id, owner_id, organization_id):
        return session
    monkeypatch.setattr(route, "_owned_session", _owned_session)
    monkeypatch.setattr(gc, "read_check", lambda sid: {"status": "failed"})
    monkeypatch.setattr(gc, "naming_requested", lambda sid: None)
    monkeypatch.setattr(gc, "time_boxed", lambda stored, requested, progress=None: stored)
    monkeypatch.setattr(gc, "retry_step", lambda reported: gc.RETRY_NAMING)
    from meshpipeline.application import geometry_progress as gp
    monkeypatch.setattr(gp, "read_progress", lambda sid: None)

    async def _interp(*a, **k):
        return None
    monkeypatch.setattr(gh, "interpretation_payload", _interp)
    monkeypatch.setattr(route, "_source_payload", _interp)

    @asynccontextmanager
    async def _db():
        yield SimpleNamespace()
    monkeypatch.setattr(dbmod, "get_db", _db)
    seen: list = []
    monkeypatch.setattr(gc, "restart_naming", lambda sid, owner, *, purpose_text, interpretation:
                        seen.append(purpose_text) or True)

    async def _check(*a, **k):
        return {}
    monkeypatch.setattr(route, "get_check", _check)
    await route.retry_check(SID, None, owner_id="alice", organization_id="org-1")
    if owned:
        assert seen == [pm.SET_ANALYSES["external_cfd"][2]]          # Opus's route line alone, for the route
    else:
        assert "30 m/s" in seen[0]
