# Responsibility: Verify the chat message request and the kept notes carry attachments and picked faces (NOTE-16, NOTE-17): empty words allowed with either, limits held, and both passed through to the intake.
from __future__ import annotations

import uuid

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


def test_an_inbound_message_carries_its_rows():
    m = msg.InboundMessage(session_id=SID, owner_id="o", content="", attachments=({"id": "a1"},), faces=(FACE,))
    assert m.carried() == {"attachments": [{"id": "a1"}], "faces": [FACE]}
    assert msg.InboundMessage(session_id=SID, owner_id="o", content="hi").carried() == {}


def test_every_picture_of_a_message_reaches_opus_and_the_page_has_the_same_number(tmp_path):
    """A message took five files and Opus was shown four; nobody was told."""
    import re
    from pathlib import Path
    from types import SimpleNamespace

    from meshpipeline.contracts.user_pictures import MAX_PICTURES
    from meshpipeline.engineer.session import EngineerSession
    page = Path(__file__).parents[3] / "apps/console/public/static/js/shell/attach.js"
    assert MAX_ATTACHMENTS == MAX_PICTURES == int(re.search(r"MAX_FILES = (\d+)", page.read_text(encoding="utf-8"))[1])
    sent = [{"name": f"{i}.png", "mime": "image/png", "data": b"PNG"} for i in range(MAX_ATTACHMENTS)]
    session = SimpleNamespace(s={"turns": []}, dir=tmp_path)
    names, urls = EngineerSession._keep_pictures(session, [], sent, None)
    assert len(names) == len(urls) == MAX_ATTACHMENTS
