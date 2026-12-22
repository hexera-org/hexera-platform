# Responsibility: Verify the one ownership check at the stage before the plan step (no intake approval, no job):
#   engineer_chat.owns / early_route on the REAL purpose_map.opus_route - no word table decides whose part it is, what it
#   is meshed as, or its flow kind; only Opus's set_route and the file do. change_spec.opus_reads agrees with
#   pipeline/opus_run.owns on a run.
# Boundaries: unit-level; no model is asked.
from __future__ import annotations

import uuid
from types import SimpleNamespace

import pytest
from tests.unit.said_route import said_route

from meshpipeline.application import change_spec as CS
from meshpipeline.application import engineer_chat as EC
from meshpipeline.pipeline import opus_run

SID = uuid.UUID("aaaa1111-2222-4222-b222-cccccccccccc")
STEP = SimpleNamespace(suffix_hint=".step", original_filename="bracket.step")
STL = SimpleNamespace(suffix_hint=".stl", original_filename="duct.stl")
ECXML = SimpleNamespace(suffix_hint=".ecxml", original_filename="board.ecxml")


def _session(words=(), *, ref=STEP, notes=(), **kw) -> SimpleNamespace:
    """A session before its plan step: an upload, the user's words, no approval, no job."""
    messages = [{"role": "user", "content": w} for w in words]
    base = {"id": SID, "owner_id": "alice", "job_id": None, "purpose": "", "dimensionality": "", "messages": messages,
            "geometry_source": ref, "intake_gate": {}, "intake_patches": [], "user_notes": list(notes)}
    return SimpleNamespace(**{**base, **kw})


def _set(session, analysis: str, *, opus: bool = True):
    """Opus's set_route kept on the user's latest message (as api/v1/chat._route_set applies it)."""
    session.messages = said_route(session.messages, analysis)
    return session


# ------------------------------------------------------------------------------- no word table decides the owner
@pytest.mark.parametrize("ref", [STEP, STL])
@pytest.mark.parametrize("words", [
    "a shell model with CQUAD4 for Femap",
    "2D plane stress model of this bracket",
    "mid-surface mesh, keep the thick regions solid",
    "coolant flow through this manifold",
    "CFD, air flowing around this car",
    "static stress analysis of this bracket",
    "what is this part?",
])
def test_with_nothing_set_by_opus_every_upload_is_opus_s_with_the_route_open(words, ref):
    row = _session([words], ref=ref)
    assert EC.owns(row) is True
    assert EC.early_route(row) == EC.EARLY_UNSAID           # (Opus reads the words and sets the route itself)
    assert EC.flow_through(row) is False                   # (no word pattern reads through or around)
    assert EC.purpose_of(row) == "fea" and EC.flow_of(row) == {}


def test_a_shell_word_in_a_note_never_takes_the_part_off_opus():
    row = _set(_session(["FEA of this bracket"], notes=[{"text": "mesh it as a shell"}]), "fea")
    assert EC.owns(row) and EC.early_route(row) == EC.EARLY_FEA
    # ...nor after Proceed: the structural solid with its plan, a shell asked in a note (Opus reads it: a setting of its plan)
    row.purpose, row.intake_gate = "structural", {"approval": {"payload": {"purpose": "structural"}}}
    assert EC.solid_path(row) and EC.applies(row) and EC.owns(row)


@pytest.mark.parametrize(("analysis", "ref", "want", "through"), [
    ("fea", STEP, EC.EARLY_FEA, False),
    ("external_cfd", STEP, EC.EARLY_CFD, False),
    ("internal_cfd", STEP, EC.EARLY_CFD, True),       # internal CFD from CAD
    ("internal_cfd", STL, EC.EARLY_CFD, True),        # ...and from a triangle file
    ("external_cfd", STL, EC.EARLY_CFD, False),
    ("cfd", STL, EC.EARLY_UNSAID, False),             # a flow, through or around not set yet: Opus asks
])
def test_the_route_opus_set_is_the_route(analysis, ref, want, through):
    row = _set(_session(["here is my part, please mesh it"], ref=ref), analysis)
    assert EC.owns(row) and EC.early_route(row) == want and EC.flow_through(row) is through
    assert EC.purpose_of(row) == ("fea" if analysis == "fea" else "cfd" if want == EC.EARLY_CFD else "fea")
    if through:
        assert EC.flow_of(row)["flow_topology"] == "internal"


def test_words_after_opus_set_the_route_never_change_it_by_rule():
    row = _set(_session(["FEA of this bracket"]), "fea")
    row.messages.append({"role": "user", "content": "use shell elements, CQUAD4, plane stress"})
    assert EC.early_route(row) == EC.EARLY_FEA and EC.owns(row)
    row = _set(_session(["the water flowing through this pipe"], ref=STL), "internal_cfd")
    row.messages.append({"role": "user", "content": "actually the air flows around it"})
    assert EC.flow_through(row) is True                    # (until Opus sets it again: it reads that message)


def test_the_file_still_decides_a_thermal_model_and_no_upload():
    assert EC.owns(_session(["cool this board"], ref=ECXML)) is False
    assert EC.owns(_session(["FEA please"], ref=None)) is False


# -------------------------------------------------------------------------------------------------- the run
SOLID = {"purpose": "structural", "dimensionality": "3D"}


@pytest.mark.parametrize("state", [
    SOLID, {**SOLID, "fea_mesh_as": "shell"}, {**SOLID, "fea_mesh_as": "mixed"},
    {"purpose": "external_cfd"}, {"purpose": "internal_cfd"}, {"purpose": "thermal"}, None,
])
def test_change_spec_reads_agree_with_the_run_s_owner(state):
    assert CS.opus_reads(state) is opus_run.owns(state)
