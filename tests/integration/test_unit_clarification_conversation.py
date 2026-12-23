# Responsibility: Verify that a unit the file's format fixes is never asked for and never changed by words, that the
# user's own naming of it is recorded, and that any other reply is an ordinary turn the intake answers.
# The session is a kept route's (re-audit 3 tests ROUTE 17; wave 3 decision 10), as
# test_intake_message_concurrency_postgres.py's is: the upload of a whole thermal model, the one file no Opus path owns
# (engineer_chat.owns is False on it). On every CAD and triangle file the part is Opus's from the upload on: no unit
# question is asked by code, the unit is Opus's set_unit (application/unit_change.engineer_unit_change) and
# chat._opus_turn answers.
from __future__ import annotations

import os
import uuid

import pytest

from meshpipeline.agents.intake import unit_clarification as uc

if not os.getenv("DATABASE_URL"):
    pytest.skip("a real PostgreSQL endpoint is required", allow_module_level=True)

pytestmark = pytest.mark.asyncio

_OWNER = "tenant-unit-chat"

_MODEL_REPLY = "Understood. What inlet velocity should I use?"


@pytest.fixture(autouse=True)
def _no_model(monkeypatch):
    import meshpipeline.agents.intake.agent as agent

    async def _canned(_state):
        return {"messages": [{"role": "assistant", "content": _MODEL_REPLY}]}

    monkeypatch.setattr(agent, "node_intake", _canned)


async def _session_with_unresolved_geometry(db, tmp_path, store):
    """A real upload's session whose file states no unit, on the kept thermal route."""
    from tests._geometry_support import persisted_source

    from meshpipeline.application.job_service import JobService
    from meshpipeline.persistence.repositories.session_repository import SessionRepository

    session_id = await JobService().create_session(db, _OWNER)
    _row, ref = await persisted_source(db, owner_id=_OWNER, tmp_path=tmp_path, filename="board.ecxml")
    await db.commit()                       # the source must exist before anything references it
    session = await SessionRepository().get_internal(db, session_id)
    session.geometry_source_id = uuid.UUID(ref.source_id)
    session.purpose, session.dimensionality = "conjugate_heat_transfer", "3D"
    await db.commit()
    from meshpipeline.application import engineer_chat as EC
    assert not EC.owns(await _session(session_id)), "the fixture is a part Opus owns: no unit question is asked there"
    return session_id, ref


async def _say(session_id, text):
    from meshpipeline.api.schemas.chat import ChatMessageIn
    from meshpipeline.api.v1.chat import chat_message
    return await chat_message(ChatMessageIn(session_id=session_id, content=text), owner_id=_OWNER)


async def _session(session_id):
    from meshpipeline.persistence.repositories.session_repository import SessionRepository
    from meshpipeline.persistence.session import get_db
    async with get_db() as db:
        return await SessionRepository().get_for_owner(db, session_id, _OWNER)


async def _unit_of(session):
    from meshpipeline.persistence.repositories.geometry_interpretation_repository import (
        GeometryInterpretationRepository,
    )
    from meshpipeline.persistence.session import get_db
    async with get_db() as db:
        return await GeometryInterpretationRepository().get_for_owner(db, session.geometry_interpretation_id, _OWNER)


# through the real conversation

async def test_a_thermal_models_unit_is_the_files_own_and_is_never_asked(db, store, tmp_path):
    # (every other file is Opus's part, and Opus asks for its unit: the one file the older intake still answers has its
    # unit fixed by its format, geometry_hold.ensure_fixed_unit)
    session_id, _ = await _session_with_unresolved_geometry(db, tmp_path, store)

    reply = await _say(session_id, "Mesh this board and the air round it.")

    assert reply.reply == _MODEL_REPLY
    # (awaiting_confirmation is the plan's card waiting for its Proceed - api/v1/chat, 18 Dec: no plan is up yet)
    assert reply.card is None and not reply.awaiting_confirmation

    session = await _session(session_id)
    unit = await _unit_of(session)
    assert (unit.unit.value, unit.basis.value) == ("mm", "file_declared")
    roles = [(m.get("role"), m.get("content")) for m in (session.messages or [])]
    # the user's own message and the answer are both ordinary history, in order
    assert roles[-2][0] == "user"
    assert roles[-1] == ("assistant", _MODEL_REPLY)


async def test_a_confirmed_unit_is_recorded_and_bound_to_the_session(db, store, tmp_path):
    from meshpipeline.persistence.repositories.geometry_interpretation_repository import (
        GeometryInterpretationRepository,
    )
    from meshpipeline.persistence.session import get_db

    session_id, ref = await _session_with_unresolved_geometry(db, tmp_path, store)
    await _say(session_id, "mesh it")                       # provokes the question
    after = await _say(session_id, "millimetres")           # answers it

    # answering hands the conversation back to intake rather than ending it
    assert after.reply == _MODEL_REPLY

    session = await _session(session_id)
    assert session.geometry_interpretation_id is not None

    async with get_db() as fresh:
        recorded = await GeometryInterpretationRepository().get_for_owner(
            fresh, session.geometry_interpretation_id, _OWNER)
    assert recorded.unit.value == "mm"
    assert recorded.basis.value == "user_confirmed"      # a person answered; the file did not
    assert recorded.scale_to_metres == 1e-3
    assert recorded.geometry_source_id == ref.source_id


async def test_an_unusable_answer_is_an_ordinary_turn_and_records_nothing(db, store, tmp_path):
    session_id, _ = await _session_with_unresolved_geometry(db, tmp_path, store)
    await _say(session_id, "mesh it")
    before = (await _session(session_id)).geometry_interpretation_id

    again = await _say(session_id, "furlongs")

    assert again.reply == _MODEL_REPLY
    assert (await _session(session_id)).geometry_interpretation_id == before, "an unusable answer must record nothing"


async def test_no_words_later_in_the_conversation_change_a_unit_the_format_fixes(db, store, tmp_path):
    session_id, _ = await _session_with_unresolved_geometry(db, tmp_path, store)
    await _say(session_id, "mesh it")

    for words in ("just use whatever", "the normal one", "you decide"):
        assert (await _say(session_id, words)).reply == _MODEL_REPLY
        assert (await _unit_of(await _session(session_id))).unit.value == "mm", words

    told = await _say(session_id, "ah, the coordinates are in inches")

    assert told.reply.startswith("This file's unit is fixed, so nothing changed")
    assert (await _unit_of(await _session(session_id))).unit.value == "mm"


async def test_once_answered_the_question_is_not_asked_again(db, store, tmp_path):
    session_id, _ = await _session_with_unresolved_geometry(db, tmp_path, store)
    await _say(session_id, "mesh it")
    await _say(session_id, "inches")

    session = await _session(session_id)
    assert session.geometry_interpretation_id is not None
    assert not uc.needs_confirmation(session)


async def test_a_session_whose_file_declared_its_unit_is_never_asked(db, store, tmp_path):
    from tests._geometry_support import persisted_geometry

    from meshpipeline.contracts.geometry_units import LengthUnit, ResolutionBasis

    geom = await persisted_geometry(db, store=store, tmp_path=tmp_path, owner_id=_OWNER,
                                    unit=LengthUnit.millimetre,
                                    basis=ResolutionBasis.file_declared)

    from meshpipeline.application.job_service import JobService
    from meshpipeline.persistence.repositories.session_repository import SessionRepository
    session_id = await JobService().create_session(db, _OWNER)
    await db.commit()
    row = await SessionRepository().get_internal(db, session_id)
    row.geometry_source_id = uuid.UUID(geom.source_id)
    row.geometry_interpretation_id = uuid.UUID(geom.interpretation_id)
    await db.commit()

    assert not uc.needs_confirmation(await _session(session_id))


async def test_a_session_with_no_upload_is_never_asked(db, store, tmp_path):
    from meshpipeline.application.job_service import JobService
    session_id = await JobService().create_session(db, _OWNER)
    await db.commit()

    assert not uc.needs_confirmation(await _session(session_id))
