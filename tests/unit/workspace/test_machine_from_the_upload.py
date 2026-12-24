# Responsibility: Pin who asks for a conversation's mesh machine from the app (RUN-20; Areen, 22 Dec): the upload the moment it is accepted, and each change the user makes before a build (an edit or a Save on the card, its repair choice, a face, an opening, an attached file); never a page that is only opened, a refused change or an older intake's file; and never in the way of the request.
# Boundaries: the routes with the session and the part check stood in for; the live card's harness (workspace tests); no worker, no Compute Engine.
# Collaborates with: meshpipeline.contracts.mesh_execution, meshpipeline.api.v1 (upload, chat, chat_card, geometry), meshpipeline.runtime.composition.
# ruff: noqa: F811 - the fixtures `live` and `route` are imported from their harness
from __future__ import annotations

import asyncio
import threading
import uuid
from types import SimpleNamespace

import pytest
from fastapi import HTTPException

import meshpipeline.application.study_service  # noqa: F401 - the card and Opus suite needs it
from meshpipeline.api.v1 import chat_card
from meshpipeline.api.v1 import geometry as geo
from meshpipeline.api.v1 import upload as up
from meshpipeline.contracts import mesh_execution as ME

from .test_live_card_rule import _up, live  # noqa: F401
from .test_study_lead_proceed_route import SID, route  # noqa: F401

PART = uuid.uuid4()


@pytest.fixture
def asked(monkeypatch):
    """The sessions a machine was asked for (asked at once here, not on a thread)."""
    got: list[str] = []
    monkeypatch.setattr(ME, "_asker", got.append)
    monkeypatch.setattr(threading.Thread, "start", lambda self: self._target() if self.name.startswith("vm-ask-")
                        else _START(self))
    return got


_START = threading.Thread.start


@pytest.mark.parametrize(("name", "suffix", "owned"), [("fan.step", ".step", True), ("box.ecxml", ".ecxml", False)])
def test_an_accepted_upload_asks_before_its_part_is_read(asked, monkeypatch, name, suffix, owned):
    from meshpipeline.application import geometry_check as gc
    order: list = []
    monkeypatch.setattr(gc, "keep_opus_stage", lambda *a: None)
    monkeypatch.setattr(gc, "start_scout", lambda sid, *a, **k: order.append(list(asked)))
    up._enqueue_geometry_check(str(PART), "alice", source_payload={"suffix_hint": suffix, "original_filename": name},
                               interpretation_payload=None)
    assert asked == ([str(PART)] if owned else []) and order == [asked]


def test_both_ways_to_upload_go_through_it():
    import inspect

    from meshpipeline.api.v1 import upload_direct
    assert "_enqueue_geometry_check" in inspect.getsource(up.upload_step_file)
    assert "_enqueue_geometry_check" in inspect.getsource(upload_direct.finalize_direct_upload)


def test_asking_never_holds_up_or_fails_a_request(monkeypatch):
    hold, began = threading.Event(), threading.Event()

    def broken(_sid):
        began.set()
        hold.wait(5)
        raise RuntimeError("the broker is away")
    monkeypatch.setattr(ME, "_asker", broken)
    ME.user_at_work(PART)                                   # (comes back while the asking still waits)
    assert began.wait(5) and not hold.is_set()
    hold.set()
    monkeypatch.setattr(ME, "_asker", None)
    ME.user_at_work(PART)
    ME.user_at_work("")


async def test_a_save_and_a_repair_choice_ask_and_a_refused_or_read_card_does_not(live, asked):
    await _up(live, "plan")
    await chat_card.read_card(SID, owner_id="alice", organization_id="")
    with pytest.raises(HTTPException):
        await chat_card.choose_repair(SID, chat_card.RepairIn(id="c_0", revision=1, choice="repair"), owner_id="alice",
                                      organization_id="")
    assert asked == []
    now = await live.card()
    await chat_card.choose_repair(SID, chat_card.RepairIn(id=now["id"], revision=now["revision"], choice="repair"),
                                  owner_id="alice", organization_id="")
    assert asked == [str(SID)]


async def test_an_edit_not_saved_yet_asks_for_the_cards_owner_only(live, asked):
    assert (await chat_card.working_on_card(SID, owner_id="alice", organization_id="")).status_code == 204
    assert asked == [str(SID)]


async def test_somebody_elses_card_asks_for_nothing(asked, monkeypatch):
    from contextlib import asynccontextmanager

    from meshpipeline.persistence.repositories.session_repository import SessionRepository

    @asynccontextmanager
    async def db():
        yield None

    async def none(*_a, **_k):
        return None
    monkeypatch.setattr(chat_card, "get_db", db)
    monkeypatch.setattr(SessionRepository, "get_for_owner", none)
    with pytest.raises(HTTPException) as e:
        await chat_card.working_on_card(PART, owner_id="mallory", organization_id="")
    assert e.value.status_code == 404 and asked == []


@pytest.fixture
def check(monkeypatch):
    state = {"job_id": None}

    async def owned(session_id, owner_id, organization_id):
        return SimpleNamespace(id=session_id, job_id=state["job_id"])

    async def opus(_session):
        raise _Past
    monkeypatch.setattr(geo, "_owned_session", owned)
    monkeypatch.setattr(geo, "_opus_reads", opus)
    from meshpipeline.application import face_pick
    monkeypatch.setattr(face_pick, "face_at", lambda *a: {"id": "Face_3"})
    return state


class _Past(Exception):
    """The confirm went on past the asking."""


def test_a_picked_face_asks_and_none_once_the_run_started(check, asked):
    body = geo.FaceAtIn(point_m=[0, 0, 0], normal=[0, 0, 1])
    asyncio.run(geo.check_face_at(PART, body, owner_id="alice", organization_id=""))
    assert asked == [str(PART)]
    check["job_id"] = "j"
    with pytest.raises(HTTPException):
        asyncio.run(geo.check_face_at(PART, body, owner_id="alice", organization_id=""))
    assert asked == [str(PART)]


@pytest.mark.parametrize(("more", "n"), [({"amend": True}, 1), ({}, 0)])
def test_a_change_on_the_part_asks_and_the_answer_a_page_sends_by_itself_does_not(check, asked, more, n):
    """An unanswered part opened again answers its check by itself: that is nobody's work."""
    with pytest.raises(_Past):
        asyncio.run(geo.confirm_check(PART, geo.ConfirmIn(**more), owner_id="alice", organization_id=""))
    assert len(asked) == n


def test_the_app_hands_it_to_the_chats_worker_which_starts_it(monkeypatch):
    from meshpipeline.adapters.pipeline_execution import celery as C
    from meshpipeline.runtime import composition as K
    sent, warmed = [], []
    # (unit tests may run with Celery stood in for: a task is then the bare function)
    monkeypatch.setattr(C.keep_machine, "apply_async", lambda **kw: sent.append(kw), raising=False)
    K._ask_for_machine("s1")
    assert sent == [{"kwargs": {"session_id": "s1"}, "expires": K._KEEP_MACHINE_EXPIRES_S}]
    monkeypatch.setattr(ME, "warm_for_session", warmed.append)
    C.keep_machine(**sent[0]["kwargs"])
    assert warmed == ["s1"]


@pytest.mark.parametrize("running", [True, False])
def test_none_is_asked_for_while_a_run_of_the_conversation_goes_on(monkeypatch, running):
    from meshpipeline.application.native_submission import ClaimingMeshExecutor
    from meshpipeline.persistence.repositories import native_submission_repository as R
    did: list[str] = []
    monkeypatch.setattr(R, "session_running", lambda sid: running)
    said = ClaimingMeshExecutor(SimpleNamespace(warm_session=lambda sid: did.append(sid) or "started")).warm_session("s1")
    assert (said, did) == (("running", []) if running else ("started", ["s1"]))
