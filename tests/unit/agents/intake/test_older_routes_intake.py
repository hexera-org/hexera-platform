# Responsibility: Verify the intake clean-out of 20 Dec on parts Opus owns, at the stage before the plan step and at the
#   press: the press with no plan says a plain fact (intake R3), Opus's set_unit is handed facts, never the older intake's
#   sentence in the assistant's voice (R4), Proceed on Opus's part never dispatches the older intake's submission (R5),
#   and the file facts before a route read no shell / gap words on Opus's part (group B note).
# Boundaries: unit-level; the session row, its repository and the database are fakes; engineer_chat.owns is the real
#   check over a real stage-settled session (no ownership patched).
from __future__ import annotations

import asyncio
import uuid
from contextlib import asynccontextmanager
from types import SimpleNamespace

import pytest
from tests._geometry_support import source_ref, source_row

from meshpipeline.agents.intake import approval as ap
from meshpipeline.agents.intake import message as msg
from meshpipeline.application import engineer_chat as EC
from meshpipeline.application.unit_change import UnitChange, UnitFixed
from meshpipeline.contracts.geometry_units import LengthUnit

SID = uuid.UUID("5eed0000-1111-4222-8333-444455556677")
STEP = source_ref(owner_id="alice", filename="bracket.step", source_id="22222222-2222-4222-8222-222222222223")
#: the older intake's own submission, as persist_turn kept it on the turn the part became Opus's
INTAKE_PAYLOAD = {"domain": "bracket", "request_txt": "Static stress FEA of the bracket, 2 mm elements, quadratic",
                  "review_brief_txt": "a valid quadratic tet mesh", "purpose": "structural",
                  "input_kind": "solid-body", "dimensionality": "3D", "mesh_engine": "gmsh",
                  "engine_params": {"element_order": "2"}, "patches": [], "mesh_fidelity": "standard"}
#: the older-route voice: a first-person sentence, or a word action nothing acts on
_OLD_VOICE = ("I'll", "I've", "I couldn't", "I changed", "Tell me", "tell me", "summarised", "as soon as you answer")


def _session(**kw) -> SimpleNamespace:
    base = {"id": SID, "owner_id": "alice", "job_id": None, "purpose": "", "messages": [],
            "geometry_source": source_row(STEP), "intake_gate": {}, "intake_patches": [], "dimensionality": "",
            "input_kind": ""}
    return SimpleNamespace(**{**base, **kw})


class _Repo:
    def __init__(self, row):
        self.row, self.calls = row, []

    async def get_for_update(self, db, sid):
        return self.row

    async def get_for_owner(self, db, sid, owner, organization_id=None):
        return self.row

    async def append_message(self, db, sid, role, text, extra=None):
        self.row.messages.append({"role": role, "content": text})

    async def set_intake_gate(self, db, sid, gate):
        self.row.intake_gate = gate

    async def release_job(self, db, sid):
        return None

    async def set_purpose(self, db, sid, v):
        self.calls.append(("purpose", v))

    async def set_dimensionality(self, db, sid, v):
        self.calls.append(("dimensionality", v))

    async def set_input_kind(self, db, sid, v):
        self.calls.append(("input_kind", v))


@asynccontextmanager
async def _db():
    class _D:
        async def commit(self):
            return None
    yield _D()


@pytest.fixture()
def press(monkeypatch):
    from meshpipeline.application import geometry_materializer as GM

    async def no_run(db, **kw):
        return None

    async def ref(db, session, owner):
        return STEP

    async def nothing(*a, **k):
        raise AssertionError("no word rule sorts Opus's words into run notes")
    monkeypatch.setattr(msg, "_last_run", no_run)
    monkeypatch.setattr(GM, "source_ref_for_session", ref)
    monkeypatch.setattr(msg, "keep_asks_since_run", nothing)

    def go(row):
        return asyncio.run(msg.arm_for_press(SID, "alice", session_repo=_Repo(row), db_factory=_db))
    return go


# ------------------------------------------------------------------------------------------------ R3: no plan
def test_the_press_with_no_plan_before_the_plan_step_says_a_plain_fact(press):
    row = _session(messages=[{"role": "user", "content": "what is this part?"}])
    assert EC.owns(row)                                     # Opus's part, nothing set yet: no plan to start
    why, held = press(row)
    assert held is None and why == msg.NO_PLAN_AT_PRESS
    assert not any(w in why for w in _OLD_VOICE) and "?" not in why and "Tell me what you are meshing" not in why
    assert row.intake_gate == {} and row.messages[-1]["role"] == "user"   # nothing written in the assistant's voice


# -------------------------------------------------------------------------------- R5: the older intake's submission
def test_proceed_on_opus_s_part_never_dispatches_the_older_intake_s_submission(press):
    """Opus said "not mine" (a shell), the older intake made its plan, then the stage settled a solid: the part is
    Opus's FEA solid at the plan step, and the record Proceed dispatches is the engineer's, not the intake's."""
    old = {"status": ap.AWAITING, "payload": dict(INTAKE_PAYLOAD), "selection_id": "sel-old"}
    row = _session(purpose="structural", dimensionality="3D", intake_gate={"approval": old},
                   messages=[{"role": "user", "content": "static stress, 2 mm, quadratic"}])
    assert EC.owns(row) and EC.applies(row) and EC.early_route(row) is None
    why, held = press(row)
    assert why == "" and held is row
    got = row.intake_gate["approval"]
    assert got["payload"]["request_txt"] == ap.ENGINEER_REQUEST
    assert got["payload"]["engine_params"] == {} and got["payload"]["purpose"] == "structural"
    assert row.intake_gate["selection"]["id"] == got["selection_id"] != "sel-old"
    users = sum(1 for m in row.messages if m["role"] == "user")
    ok, why = ap.verify(got, owner_id="alice", session_id=str(SID), selection=row.intake_gate["selection"],
                        user_msg_count=users)
    assert ok, why


def test_opus_s_own_record_is_kept_at_the_press(press):
    snap, sel = ap.create_for_engineer(owner_id="alice", session_id=str(SID), payload=ap.engineer_payload("fea"),
                                       source_ref=STEP, revision="r1", proposal_msg_count=1)
    row = _session(purpose="structural", dimensionality="3D", intake_gate={"approval": snap, "selection": sel},
                   messages=[{"role": "user", "content": "FEA please"}])
    why, held = press(row)
    assert why == "" and row.intake_gate["selection"]["id"] == sel["id"]          # (not made again)
    assert row.intake_gate["approval"]["selection_id"] == snap["selection_id"]


# ------------------------------------------------------------------------------------------------ R4: set_unit
def test_opus_s_set_unit_is_told_facts_not_the_older_intake_s_sentence(monkeypatch):
    from meshpipeline.agents.intake import message as M
    from meshpipeline.application import engineer_part as EP
    change = UnitChange(old_unit="mm", new_unit="m", longest_old_m=0.117, longest_new_m=117.0, reread=True,
                        reference_length_m=2.0, approval_withdrawn=True)

    async def unit_change(*a, **k):
        return {"change": change}
    monkeypatch.setattr(M, "engineer_unit_change", unit_change)
    got = asyncio.run(EP._change_unit(str(SID), LengthUnit("m")))
    says = got["says"]
    assert got["changed"] and got["proposed_run_withdrawn"] and got["longest_now_mm"] == 117000.0
    assert "metres" in says and "withdrawn" in says
    assert not any(w in says for w in _OLD_VOICE), says
    assert says == change.facts()
    dropped = UnitChange(old_unit="mm", new_unit="in", sizes_dropped=True).facts()
    assert "taken out" in dropped and not any(w in dropped for w in _OLD_VOICE)


def test_a_fixed_unit_is_told_to_opus_as_facts():
    fixed = UnitFixed(LengthUnit("mm"), "the thermal model's converter wrote millimetres", longest_m=0.18)
    said = fixed.facts()
    assert said.startswith("Nothing changed") and "180" in said
    assert not any(w in said for w in _OLD_VOICE)


# ------------------------------------------------- the file facts before a route: no shell / gap words on Opus's part
@pytest.mark.parametrize("opus", [True, False], ids=["Opus's part", "an older route"])
def test_the_file_facts_before_the_plan_step_read_no_words_on_opus_s_part(monkeypatch, opus):
    """Group B note (20 Dec): surface_check.chat_fact / routes_for_chat read the user's words for a shell, a gap or a
    thickness. Their intake callers run on the older routes only; on a part Opus owns (its OPUS_STAGE marker) they are
    handed no words even so."""
    from meshpipeline.agents.intake import reply_writer as RW
    from meshpipeline.application import geometry_check as GC
    from meshpipeline.application import surface_check as SC
    sid = str(uuid.uuid4())
    GC.write_status(sid, GC.STATUS_READY, facts={"source_format": "step", "scale_to_m": 0.001})
    if opus:
        assert GC.keep_opus_stage(sid, {})
    seen: list = []
    monkeypatch.setattr(SC, "chat_fact", lambda facts, messages=None, live=True: seen.append(messages) or {"x": 1})
    monkeypatch.setattr(SC, "routes_for_chat", lambda facts, messages=None, live=True: seen.append(messages) or {"y": 1})
    words = [{"role": "user", "content": "it is a shell, 1.2 mm thick"}]
    assert msg._file_fact(sid, words) == {"x": 1}
    assert RW.route_facts(sid, words) == {"y": 1}
    assert seen == ([None, None] if opus else [words, words])


# ------------------------------------------- the older intake's engine ranking on the kept 2D flow route (lead note)
def test_a_2d_flow_case_never_ranks_a_3d_only_engine():
    """The kept 2D flow route (Opus's set_route with opus_meshes false on a flow, before the plan step): the older
    intake's measured ranking is read at the case's dimensionality - a 3D-only engine (snappy, bodyfit, Netgen, VMTK)
    is never its pick."""
    from meshpipeline.agents.intake import agent as intake
    from meshpipeline.agents.intake import measured_choice as mc
    from meshpipeline.application import purpose_map as pm
    from meshpipeline.engines.registry import get_spec
    words = pm.with_route_set([{"role": "user", "content": "2D CFD of this airfoil section"}], "external_cfd",
                              opus=False)
    row = _session(messages=words, purpose="external_cfd", dimensionality="2D")
    assert not EC.owns(row)                                   # the kept route answers
    both = mc.rank(path="", purpose="external_cfd", input_kind="body-surface", form="",
                   engines=intake._IMPLEMENTED_ENGINES, measure=False)
    flat = mc.rank(path="", purpose="external_cfd", input_kind="body-surface", form="",
                   engines=intake._IMPLEMENTED_ENGINES, measure=False, dimensionality="2D")
    assert flat is not None and flat.ranking
    assert all("2D" in get_spec(e).input_contract.dimensionalities for e in flat.ranking), flat.ranking
    assert set(flat.ranking) < set(both.ranking)
