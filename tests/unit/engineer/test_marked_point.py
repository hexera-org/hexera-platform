# Responsibility: Follow one click on the finished mesh from the request body to the text Opus reads: the point in the
#   part's own millimetres and how wide the view was there go with the picked face, with a place on no face, on a part
#   with no face map, and with a mark of the send-back route - as measured facts, never as the user's words. An older
#   message with no point reads as before.
# Boundaries: a real gmsh scene and face map of a synthetic plate; recorded model replies; the session store, the database
#   and the worker's queue are stood in for (engineer_chat.ask is where a message leaves the API for the worker).
from __future__ import annotations

import asyncio
import importlib.util
import json
import uuid
from types import SimpleNamespace
from unittest.mock import AsyncMock, patch

import pytest
from fastapi import FastAPI
from httpx import ASGITransport, AsyncClient
from tests.unit.api.test_older_routes_sendback_opus import _send, opus  # noqa: F401
from tests.unit.engineer import synthetic_parts as SP
from tests.unit.engineer.recorded import Recorded, checker_passes, reply, session

import meshpipeline.agents.intake.message as msg
from meshpipeline.api.v1 import chat
from meshpipeline.application import engineer_chat as EC
from meshpipeline.application import face_pick
from meshpipeline.persistence.repositories.session_repository import SessionRepository

pytestmark = pytest.mark.skipif(not importlib.util.find_spec("gmsh"), reason="gmsh")

SID = uuid.UUID("eeee1111-2222-4222-b222-eeeeeeeeeee3")
WORDS = "finer here"
#: on the plate's flat side (y = 4 mm), and in the middle of its 4 mm: metres, as the page sends them
ON, IN = [0.012, 0.004, 0.0333], [0.012, 0.002, 0.0333]
VIEW = 0.01423


@pytest.fixture
def plate(tmp_path, monkeypatch):
    """The plate's CAD file, and the face map its check kept of it."""
    from OCP.BRep import BRep_Builder
    from OCP.BRepTools import BRepTools
    from OCP.TopoDS import TopoDS_Shape

    from meshpipeline.cad import face_map as FM
    cad, shape = SP.plate_with_holes(tmp_path), TopoDS_Shape()
    assert BRepTools.Read_s(shape, str(cad), BRep_Builder())
    fm = FM.from_cad(shape, mm_per_unit=1.0, scale_to_m=0.001)
    monkeypatch.setattr(face_pick, "current", lambda sid: (fm, 1.0))
    monkeypatch.setattr(face_pick, "part_names", lambda sid: {})
    return SimpleNamespace(cad=cad, fm=fm, dir=tmp_path)


def _opus_reads(plate, words: str, faces: list, **kw) -> tuple[str, object]:
    """The text of the turn as the model gets it, and the session it was asked in."""
    seen = {}

    def answer(messages):
        got = [m for m in messages if m.get("role") == "user"][-1]["content"]
        seen["text"] = got if isinstance(got, str) else got[0]["text"]
        return reply(("reply", {"message": "I'll look there."}))
    s = session(plate.dir, plate.cad, Recorded([answer]), checker_passes())
    asyncio.run(s.talk(words, picks=EC._picks(faces, words), **kw))
    return seen["text"], s


def _sent(body: dict) -> dict:
    """POST /chat/message with this body on a part Opus owns: what the API hands to the worker (engineer_chat.ask)."""
    app = FastAPI()
    app.include_router(chat.router, prefix="/api/v1/chat")
    app.dependency_overrides = {}
    outcome = SimpleNamespace(status=msg.MessageStatus.plan_question, reply="", restage=False, session=None, job_id=None)
    row = SimpleNamespace(id=SID, job_id=None, messages=[], intake_gate={}, owner_id="")
    asked = {}

    class _Db:
        async def __aenter__(self):
            return AsyncMock()

        async def __aexit__(self, *a):
            return False

    def _ask(_session, **kw):
        asked.update(kw)
        return "k1"

    async def post():
        async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as c:
            return await c.post("/api/v1/chat/message", json={"session_id": str(SID), **body})
    with patch.object(chat, "get_db", _Db), patch.object(SessionRepository, "get_for_owner", AsyncMock(return_value=row)), \
            patch.object(msg, "accept", AsyncMock(return_value=outcome)) as accept, patch.object(EC, "owns", lambda s: True), \
            patch.object(EC, "ask", _ask), patch.object(chat, "_no_card_yet", AsyncMock(return_value=False)), \
            patch.object(chat, "_keep_unasked_before", AsyncMock()), patch.object(chat, "_brief", AsyncMock(return_value=None)):
        resp = asyncio.run(post())
    assert resp.status_code == 200, resp.text
    assert resp.json()["engineer_reply"] == "k1"
    return {**asked, "kept": msg._carried_here(None, (), accept.await_args.args[0].faces)}


def _flat_side(plate) -> tuple[str, str]:
    """(the console's name of the plate's side at y = 4 mm, its label)."""
    got = face_pick.face_at("s", ON, [0, 1, 0])
    return got["id"], got["label"]


def _line(text: str) -> str:
    return next((ln for ln in text.splitlines() if ln.startswith("Where they clicked")), "")


def test_a_click_on_a_face_reaches_opus_with_its_point_and_the_width_of_the_view(plate):
    fid, label = _flat_side(plate)
    asked = _sent({"content": WORDS, "faces": [{"id": fid, "label": label, "point_m": ON, "view_m": VIEW}]})
    text, s = _opus_reads(plate, asked["text"], asked["faces"])
    pick = json.loads(text.split("They picked: ", 1)[1].split("\n", 1)[0])[0]
    face = next(f for f in s._ensure_scene().facts["faces"] if f["id"] == pick["face"])
    assert face["centre_mm"][1] == pytest.approx(4.0) and pick["point_mm"] == [12.0, 4.0, 33.3]
    assert _line(text) == (f"Where they clicked, measured by the app (not their words): at 12, 4, 33.3 mm on face {pick['face']}, "
                           "view about 14 mm wide.")
    # a fact of the message, never a word of the user's; kept with their message for the record and a reload
    assert s.s["said"] == [WORDS]
    assert [c for c in s.s["chat"] if c["role"] == "user"][-1]["picks"][0]["point_mm"] == [12.0, 4.0, 33.3]
    assert asked["kept"]["faces"][0]["point_m"] == ON and "places" not in asked["kept"]


@pytest.mark.parametrize("map_kept", [True, False])
def test_a_place_on_no_face_reaches_opus_by_its_point_with_or_without_a_face_map(plate, monkeypatch, map_kept):
    if not map_kept:
        monkeypatch.setattr(face_pick, "current", lambda sid: (None, 1.0))
    asked = _sent({"content": WORDS, "faces": [{"id": "", "label": "A place in the mesh", "point_m": IN, "view_m": VIEW,
                                                "patch": "outlet"}]})
    text, s = _opus_reads(plate, asked["text"], asked["faces"])
    pick = json.loads(text.split("They picked: ", 1)[1].split("\n", 1)[0])[0]
    assert "face" not in pick and pick["face_gap_mm"] == pytest.approx(2.0, abs=1e-3)
    assert _line(text) == ("Where they clicked, measured by the app (not their words): at 12, 2, 33.3 mm on the mesh's patch "
                           f"'outlet', 2 mm from face {pick['nearest_face']}, view about 14 mm wide.")
    # nothing is lit in a picture as a face they picked, and it is kept beside the message's faces, not among them
    assert "highlighted" not in text and s.s["said"] == [WORDS]
    assert "faces" not in asked["kept"] and asked["kept"]["places"][0]["point_m"] == IN


def test_a_message_from_an_older_page_reads_as_before(plate):
    fid, label = _flat_side(plate)
    asked = _sent({"content": WORDS, "faces": [{"id": fid, "label": label}]})
    text, _s = _opus_reads(plate, asked["text"], asked["faces"])
    assert '"face": "F' in text and not _line(text) and "point_mm" not in text


def test_a_face_or_a_point_is_needed():
    from pydantic import ValidationError

    from meshpipeline.api.schemas.chat import FaceRef
    for bad in ({"label": "x"}, {"id": "", "point_m": [1.0, 2.0]}, {"point_m": [1.0, 2.0, float("nan")]},
                {"id": "F1", "point_m": ON}, {"point_m": ON, "view_m": 0}):
        with pytest.raises(ValidationError):
            FaceRef.model_validate(bad)


def test_the_marks_of_a_send_back_say_where_they_are(plate, monkeypatch, opus):  # noqa: F811
    monkeypatch.setattr(face_pick, "current", lambda sid: (plate.fm, 1.0))
    asyncio.run(_send({"comment": WORDS, "flags": [dict(zip("xyz", ON, strict=True), span=0.004, ask="finer"),
                                                   dict(zip("xyz", IN, strict=True), span=0.002, note="and in here")]}))
    kw = opus.asked.await_args.kwargs
    text, s = _opus_reads(plate, kw["text"], kw["faces"], pressed=kw["told"])
    assert "Mark 1 on the flat face" in text
    assert ", at 12, 4, 33.3 mm, view about 4 mm wide; button: finer" in text
    assert ("Mark 2 on no face of the part (off it, or on a cut through it), at 12, 2, 33.3 mm, view about 2 mm wide; "
            'their words there: "and in here"') in text
    assert s.s["said"] == [WORDS]


def test_the_point_goes_the_other_ways_a_pick_reaches_opus(plate):
    from meshpipeline.engines import fea_engineer as FE
    fid, label = _flat_side(plate)
    faces = [{"id": fid, "label": label, "sig": face_pick.face_at("s", ON, [0, 1, 0])["sig"], "point_m": ON, "view_m": VIEW},
             {"id": "", "label": "A place in the mesh", "point_m": IN}]
    _text, s = _opus_reads(plate, "", faces, pressed=EC.unworded([], EC._picks(faces, "")))
    # sent with no words: both are said to be there
    assert "[The user sent faces they picked and places they clicked with no words." in _text
    # sent while a run goes: told with the message when the run takes it in
    note = {"words": WORDS, "picks": [s._ensure_scene().describe_pick(p) for p in EC._picks(faces, WORDS)]}
    said, _urls, _told = s._notes_said([note])
    assert "(where they clicked, measured by the app: at 12, 4, 33.3 mm on face F" in said and "; at 12, 2, 33.3 mm, 2 mm" in said
    # ... also before the part is read, from the message's own metres
    said, _urls, _told = s._notes_said([{"words": WORDS, "picks": EC._picks(faces, WORDS)}])
    assert "at 12, 4, 33.3 mm, view about 14 mm wide; at 12, 2, 33.3 mm)" in said
    # a run nobody talked to reads it from its notes
    _words, picks = FE.turn_input({"user_notes": [{"text": WORDS, "faces": [{"id": "Face_3", "point_m": ON}]}]}, [])
    assert picks[0]["point_m"] == ON


def test_a_map_in_the_parts_own_unit_carries_the_point_in_it_too(plate):
    s = session(plate.dir, plate.cad, Recorded([]), checker_passes())
    f = next(f for f in s._ensure_scene().facts["faces"] if f["centre_mm"][1] == pytest.approx(4.0))
    got = s._ensure_scene().describe_pick({"sig": {"area_m2": f["area_mm2"], "centroid_m": f["centre_mm"]},
                                           "point_m": [12.0, 4.0, 33.3], "view_m": 14.0})
    assert got["face"] == f["id"] and got["point_mm"] == [12.0, 4.0, 33.3] and got["view_mm"] == 14.0
