# Responsibility: Verify the chat message request and the kept notes carry attachments and picked faces (NOTE-16, NOTE-17): empty words allowed with either, limits held, and both passed through to the intake.
from __future__ import annotations

import uuid
from types import SimpleNamespace

import pytest
from pydantic import ValidationError

import meshpipeline.agents.intake.message as msg
from meshpipeline.api.schemas.chat import MAX_ATTACHMENTS, ChatMessageIn

SID = uuid.UUID("eeee1111-2222-4222-b222-eeeeeeeeeeee")
FACE = {"id": "Face_12", "label": "Face 12 · round Ø20 mm"}


def test_plain_requests_are_as_before():
    assert ChatMessageIn(session_id=SID, content="hello").attachments == []
    assert ChatMessageIn(session_id=SID, content="2 mm").faces == []


def test_empty_words_need_a_file_or_a_face():
    with pytest.raises(ValidationError):
        ChatMessageIn(session_id=SID, content="  ")
    assert ChatMessageIn(session_id=SID, content="", attachments=["a1"]).attachments == ["a1"]
    assert ChatMessageIn(session_id=SID, faces=[FACE]).faces[0].id == "Face_12"


def test_limits():
    with pytest.raises(ValidationError):
        ChatMessageIn(session_id=SID, content="x", attachments=[f"a{i}" for i in range(MAX_ATTACHMENTS + 1)])
    with pytest.raises(ValidationError):
        ChatMessageIn(session_id=SID, content="x", faces=[{"id": "<script>", "label": ""}])
    assert ChatMessageIn(session_id=SID, content="x", faces=[{"id": "Part_2_Face_7"}, {"id": "Region_3"}]).faces


class _Repo:
    def __init__(self, session):
        self.session, self.notes = session, None

    async def get_for_owner(self, db, sid, owner, organization_id=""):
        return self.session

    async def set_user_notes(self, db, sid, notes):
        self.notes = notes


class _Db:
    async def __aenter__(self):
        return self

    async def __aexit__(self, *a):
        return False

    async def commit(self):
        pass


AID = "0123456789abcdef"
INDEX = {AID: {"kind": "image", "name": "bore.png", "mime": "image/png", "bytes": 10,
               "object_key": f"sessions/{SID}/attachments/{AID}/file", "sha256": "x"}}


async def test_add_console_note_keeps_a_picture_only_note_as_its_kept_row():
    repo = _Repo(SimpleNamespace(job_id=None, attachments=INDEX))
    status, _ = await msg.add_console_note(SID, "o", "", session_repo=repo, db_factory=_Db,
                                           attachments=[{"id": AID}])
    assert status is msg.NoteStatus.added
    (note,) = repo.notes
    assert note["text"] == ""
    assert note["attachments"] == [{"id": AID, "kind": "image", "name": "bore.png", "mime": "image/png", "bytes": 10}]
    status, _ = await msg.add_console_note(SID, "o", "", session_repo=repo, db_factory=_Db,
                                           attachments=[{"id": "fedcba9876543210"}])
    assert status is msg.NoteStatus.empty, "an id this session does not hold is no attachment"
    status, _ = await msg.add_console_note(SID, "o", " ", session_repo=repo, db_factory=_Db)
    assert status is msg.NoteStatus.empty


def test_an_inbound_message_carries_its_rows():
    m = msg.InboundMessage(session_id=SID, owner_id="o", content="", attachments=({"id": "a1"},), faces=(FACE,))
    assert m.carried() == {"attachments": [{"id": "a1"}], "faces": [FACE]}
    assert msg.InboundMessage(session_id=SID, owner_id="o", content="hi").carried() == {}
