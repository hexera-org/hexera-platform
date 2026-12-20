# Responsibility: Verify an FEA part uploaded as a surface mesh (STL, OBJ, PLY, 3MF, GLB) takes the same
# path as a STEP one - its unit is settled on the FEA stage, never by a chat question; the engine is
# never asked; the file is never called a STEP - and that a file which is not one closed solid is told so
# on the stage, with the way on, instead of failing later.
# Boundaries: the message flow's settle step with the store, the naming queue and the repositories stood
# in for; the FEA stage's view and the confirmation's refusal over the stored check facts of Areen's
# Camaro STL (dev-areen session e167cf45, 2026-10-23); the wording guard; the intake prompt text.
# The chat turns stand on kept routes' parts by the real ownership check (re-audit 3 tests ROUTE 4; wave 3 decision 10):
# the FEA part is one Opus's set_route said it does not mesh (OPUS_OFF: a shell), the flow part a 2D section whose
# flow is written (cfd_engineer.applies is False on 2D). On a part Opus owns the unit is Opus's set_unit
# (application/unit_change.engineer_unit_change) and no unit question or rule runs here (the last test of the turns).
from __future__ import annotations

import uuid
from types import SimpleNamespace
from unittest.mock import AsyncMock, MagicMock

import pytest
from tests.unit.agents.intake import kept_part as KP

from meshpipeline.agents.intake import message as msg
from meshpipeline.agents.intake import unit_clarification as uc
from meshpipeline.agents.intake.executor import fea_path
from meshpipeline.application import fea_check
from meshpipeline.application import geometry_hold as gh
from meshpipeline.application import purpose_map as pm
from meshpipeline.application.fea_wording import settled_asks

SID = uuid.UUID("cccc1111-2222-4222-b222-cccccccccccc")

# what the check stored for the Camaro STL (trimmed to what the FEA stage reads)
CAMARO = {
    "solids": 395, "geometry_kind": "surface", "source_format": "stl", "body_kind": "scene",
    "validity": {"clean": False, "kind": "triangles", "summary": "The geometry is not clean: 20 edge(s) are "
                 "shared by more than two faces (3 more reasons)",
                 "reasons": [{"code": "non_manifold_edges", "severity": "error"},
                             {"code": "non_manifold_vertices", "severity": "error"},
                             {"code": "self_intersection", "severity": "error"},
                             {"code": "bodies_overlap", "severity": "error"}]},
}


async def _settle(monkeypatch, said: str, *, unit_known: bool = False, kept: str = "fea"):
    """One user message on a fresh upload whose unit is not read yet (no interpretation): `kept` "fea" a triangle file
    of a part Opus said it does not mesh, "flow" a 2D section's STEP with its flow written, "" a part Opus owns."""
    monkeypatch.setattr(gh, "hold_applies", lambda sid: "queue")
    queued: list = []
    monkeypatch.setattr(gh, "queue_naming", lambda *a: queued.append(a[2]) or True)
    monkeypatch.setattr(gh, "stored_thermal", lambda sid: (False, ""))
    monkeypatch.setattr(gh, "measured_size_mm", lambda sid: [67.1, 28.25, 19.53])
    monkeypatch.setattr(gh, "measured_unit_inference", lambda sid, words="": None)

    async def _none(*a, **k):
        return None
    monkeypatch.setattr(gh, "ensure_fixed_unit", _none)
    monkeypatch.setattr(gh, "interpretation_payload", _none)

    async def _mode(*a):
        return ""
    monkeypatch.setattr(gh, "upload_check_mode", _mode)
    repo = MagicMock(); repo.append_message = AsyncMock(); repo.set_intake_gate = AsyncMock()
    repo.bind_geometry_interpretation = AsyncMock()
    messages = [{"role": "assistant", "content": "Geometry received. What are you meshing this for?"},
                {"role": "user", "content": said}]
    if kept == "fea":
        messages = KP.opus_off(messages, "fea")
    row = {"purpose": "external_cfd", "dimensionality": "2D"} if kept == "flow" else {}
    locked = KP.session(sid=SID, messages=messages, geometry_interpretation_id="i1" if unit_known else None,
                        geometry_source=KP.step_upload("section.step" if kept == "flow" else "camaro.stl"), **row)
    inbound = msg.InboundMessage(session_id=SID, owner_id="alice", content=said, organization_id="o")
    opus = await msg.opus_reads(inbound, locked, gate={}, messages=messages)
    assert (opus == "") is bool(kept), opus
    out = await msg._settle(inbound, AsyncMock(), gate={}, locked=locked, messages=messages,
                            revision="r1", session_repo=repo, logger=MagicMock(), opus=opus)
    return out, queued, repo


@pytest.mark.asyncio
@pytest.mark.parametrize("said", ["chevorlet camaro, a shell for FEA", "stress testing of the shell",
                                  "will this sheet bracket break?"])
async def test_an_fea_part_with_no_unit_is_held_for_its_stage_not_asked_the_unit(monkeypatch, said):
    out, queued, repo = await _settle(monkeypatch, said)
    assert out.status is msg.MessageStatus.geometry_hold, out.reply
    # the naming runs: the stage gets a name and a size check (the words, with the route Opus read in them)
    assert queued == [f"{said}\n{pm.SET_ANALYSES['fea'][2]}"]
    replies = [c.args[2] for c in repo.append_message.call_args_list]
    assert uc.QUESTION not in replies and not any("unit" in r.lower() for r in replies)


@pytest.mark.asyncio
async def test_a_cfd_part_with_no_stage_is_still_asked_the_unit_first(monkeypatch):
    monkeypatch.setattr(gh, "stage_settles_unit", lambda sid: False)
    out, queued, _ = await _settle(monkeypatch, "2D external aero around this car's section, 30 m/s", kept="flow")
    assert out.status is msg.MessageStatus.unit_question and queued == []


@pytest.mark.asyncio
async def test_a_cfd_part_with_a_stage_is_held_for_it_not_asked_the_unit(monkeypatch):
    # Areen, 2026-11-13: the chat asked "I'll take inches - say ok, or name the unit" while the stage stood
    # beside it with its own unit box. While a stage will show the part, its unit box settles the unit.
    monkeypatch.setattr(gh, "stage_settles_unit", lambda sid: True)
    said = "2D external aero around this car's section, 30 m/s"
    out, queued, repo = await _settle(monkeypatch, said, kept="flow")
    assert out.status is msg.MessageStatus.geometry_hold, out.reply
    assert queued == [said]
    replies = [c.args[2] for c in repo.append_message.call_args_list]
    assert uc.QUESTION not in replies and not any("unit" in r.lower() for r in replies)


@pytest.mark.asyncio
async def test_a_unit_the_cfd_user_names_is_still_recorded_with_a_stage(monkeypatch):
    monkeypatch.setattr(gh, "stage_settles_unit", lambda sid: True)
    recorded = SimpleNamespace(interpretation_id=str(uuid.uuid4()))

    async def _record(*a, **k):
        return recorded
    monkeypatch.setattr(uc, "record", _record)
    out, queued, repo = await _settle(monkeypatch, "2D external aero around this section, the file is in millimetres",
                                      kept="flow")
    assert repo.bind_geometry_interpretation.await_count == 1


def test_the_stage_settles_the_unit_only_while_a_check_is_open(monkeypatch):
    from meshpipeline.application import geometry_check as gc
    from meshpipeline.contracts import object_storage as osto

    class _Store:
        def __init__(self, confirmed):
            self.confirmed = confirmed

        def get_bytes(self, object_key):
            if self.confirmed:
                return b"{}"
            raise osto.ObjectNotFound(object_key)

    monkeypatch.setattr(gc, "naming_requested", lambda sid: None)
    monkeypatch.setattr(gc, "time_boxed", lambda stored, requested, progress=None: stored)
    from meshpipeline.application import geometry_progress as gp
    monkeypatch.setattr(gp, "read_progress", lambda sid: {})
    for status, confirmed, want in (("scouted", False, True), ("ready", False, True), ("pending", False, True),
                                    ("failed", False, False), ("unsupported", False, False),
                                    ("ready", True, False)):
        monkeypatch.setattr(osto, "get_object_store", lambda c=confirmed: _Store(c))
        monkeypatch.setattr(gc, "read_check", lambda sid, s=status: {"status": s})
        assert gh.stage_settles_unit("s") is want, (status, confirmed)


@pytest.mark.asyncio
async def test_a_unit_the_fea_user_names_is_still_recorded(monkeypatch):
    recorded = SimpleNamespace(interpretation_id=str(uuid.uuid4()))

    async def _record(*a, **k):
        return recorded
    monkeypatch.setattr(uc, "record", _record)
    out, queued, repo = await _settle(monkeypatch, "for FEA as a shell, the file is in millimetres")
    assert repo.bind_geometry_interpretation.await_count == 1
    assert out.status is msg.MessageStatus.geometry_hold and queued


@pytest.mark.asyncio
async def test_on_a_part_opus_owns_no_unit_is_asked_or_recorded_here(monkeypatch):
    # a fresh triangle file with nothing set (engineer_chat.early_route: EARLY_UNSAID): Opus reads the words and the
    # unit (its set_unit); only the part check's bookkeeping runs, and nothing is said or recorded by rule
    async def books(*a, **k):
        return False
    monkeypatch.setattr(msg, "_part_check_bookkeeping", books)
    recorded: list = []

    async def _record(*a, **k):
        recorded.append(a)
    monkeypatch.setattr(uc, "record", _record)
    for said in ("stress testing", "external aero around this car, 30 m/s", "for FEA, the file is in millimetres"):
        out, queued, repo = await _settle(monkeypatch, said, kept="")
        assert out.status is msg.MessageStatus.opus_reads and not out.reply and queued == []
        assert repo.append_message.await_count == 0 and repo.bind_geometry_interpretation.await_count == 0
    assert recorded == []


def test_the_fea_path_holds_from_the_words_before_any_stage():
    assert fea_path(SimpleNamespace(declared_case=None, user_texts=("chevorlet camaro, for FEA",)))
    assert not fea_path(SimpleNamespace(declared_case=None, user_texts=("air flow around the car",)))
    assert not fea_path(SimpleNamespace(declared_case=None, user_texts=()))


@pytest.mark.parametrize("reply", [
    "Before meshing I need to know what one unit in your geometry means. Are the coordinates in "
    "millimetres, centimetres, metres, or inches?",
    "For a full-size Chevrolet Camaro, should I treat the STEP coordinates as **millimetres**?",
])
def test_a_chat_unit_question_on_the_fea_path_is_caught(reply):
    assert "the unit" in settled_asks(reply)


def test_the_intake_never_calls_an_upload_a_step():
    from meshpipeline.settings import policy as polcfg

    text = polcfg.prompts.intake_system
    assert "A STEP geometry file" not in text and "STEP filename" not in text
    assert "surface mesh" in text and "STL" in text


# ------------------------------------------------------------- not a closed solid ----
def test_a_car_body_surface_is_told_it_is_not_a_solid_with_the_way_on():
    view = fea_check.fea_view(CAMARO)
    assert view["can_proceed"] is False and view["blocked_kind"] == "surface"
    said = view["single_part_only"]
    assert said.startswith("This is a surface, not a closed solid: it is made of 395 separate surface pieces")
    assert "no solid can be meshed from it as it is" in said and "coming" not in said   # NODE-6: no stale promise
    assert "395 separate bodies" not in said                 # not the multi-part message
    assert view["way_out"] == fea_check.WAY_OUT_SOLID and "closed solid" in view["way_out"]


@pytest.mark.parametrize("facts, kind", [
    # an open STL skin
    ({"solids": 1, "source_format": "stl",
      "validity": {"clean": False, "kind": "triangles", "reasons": [{"code": "open_boundary", "severity": "error"}]}},
     "surface"),
    # a STEP of faces with no solid entity, whose faces close (the clean check says so): read as the solid
    # they bound (MESH-1; the FEA staging makes the closed shells solids) - no stop
    ({"solids": 0, "source_format": "step", "validity": {"clean": True, "kind": "brep", "reasons": []}}, ""),
    # a STEP of open shells, before its surface reading is made: it waits for it, with no way out (SURF-18)
    ({"solids": 0, "source_format": "step",
      "validity": {"clean": False, "kind": "brep", "reasons": [{"code": "open_shell", "severity": "error"}]}},
     "surface_reading"),
    # three clean solids: an assembly, meshed - no stop (design 14)
    ({"solids": 3, "source_format": "step", "validity": {"clean": True, "kind": "brep", "reasons": []}}, ""),
    # three solids that pass into each other: interference between parts is a meshing choice - no stop
    ({"solids": 3, "source_format": "step",
      "validity": {"clean": False, "kind": "brep", "reasons": [{"code": "bodies_overlap", "severity": "error"}]}},
     ""),
    # a closed part whose surface passes through itself, from any format: a WARNING, never a stop -
    # the mesh is tried, and only a mesh that fails there says it needs CAD repair (MESH-1/2)
    ({"solids": 1, "source_format": "stl",
      "validity": {"clean": False, "kind": "triangles",
                   "reasons": [{"code": "self_intersection", "severity": "error"}]}}, ""),
    # one clean closed solid, from any format: nothing stops it
    ({"solids": 1, "source_format": "step", "validity": {"clean": True, "kind": "brep", "reasons": []}}, ""),
    ({"solids": 1, "source_format": "obj", "validity": {"clean": True, "kind": "triangles", "reasons": []}}, ""),
    # a warning is not a reason to stop
    ({"solids": 1, "source_format": "stl", "validity": {"clean": True, "kind": "triangles",
                                                        "reasons": [{"code": "self_intersection",
                                                                     "severity": "warning"}]}}, ""),
])
def test_what_stops_version_1_is_read_the_same_for_every_format(facts, kind):
    blocked, got, way_out = fea_check.blocker(facts)
    assert got == kind and bool(blocked) == bool(kind) and bool(way_out) == bool(kind and kind != "surface_reading")
