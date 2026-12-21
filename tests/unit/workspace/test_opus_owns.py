# Responsibility: Verify ONE CHECK FOR "OPUS OWNS THIS PART" (19 Dec): every call site that chose between Opus and an
#   older route reads engineer_chat.owns - from the upload on, before the plan step (no intake approval yet) included,
#   where two checks let the older card sync take Opus's card back. Each call site is tested on the early route.
# Boundaries: unit-level with fakes; the routes' own tests cover what each path then does.
from __future__ import annotations

import time
import uuid
from types import SimpleNamespace

import pytest
from tests._geometry_support import source_ref, source_row

import meshpipeline.application.study_service  # noqa: F401 - the card and Opus suite needs it
from meshpipeline.agents.intake import approval as ap
from meshpipeline.agents.intake import message as msg
from meshpipeline.api.v1 import chat
from meshpipeline.application import card_press as CP
from meshpipeline.application import chat_attachments as CA
from meshpipeline.application import engineer_chat as EC
from meshpipeline.application import purpose_map as pm
from meshpipeline.application import shell_check

SID = uuid.UUID("33333333-3333-4333-8333-333333333333")
STEP = source_ref(owner_id="alice", filename="bracket.step", source_id="22222222-2222-4222-8222-222222222222")
ECXML = SimpleNamespace(suffix_hint=".ecxml", original_filename="board.ecxml")
#: the words, with the route Opus's set_route kept on them (no word pattern reads them: decision 3)
FEA_WORDS = pm.with_route_set([{"role": "user", "content": "Structural FEA of this bracket, a solid mesh"}], "fea")


def _session(**kw) -> SimpleNamespace:
    base = {"id": SID, "owner_id": "alice", "job_id": None, "purpose": "", "messages": FEA_WORDS,
            "geometry_source": source_row(STEP), "intake_gate": {}, "intake_patches": [], "dimensionality": "",
            "user_notes": [], "request_txt": None}
    return SimpleNamespace(**{**base, **kw})


@pytest.fixture
def solid(monkeypatch):
    """Opus set an FEA solid and the stage leaves the part a solid (`mesh_as`: the stage's settled choice): Opus's
    route from the upload on."""
    got = SimpleNamespace(mesh_as="solid")
    monkeypatch.setattr(shell_check, "stage_choice", lambda sid: got.mesh_as)
    return got


# --------------------------------------------------------------------------------------------------------- the check
def test_opus_owns_the_part_before_the_plan_step_with_no_approval(solid):
    s = _session()
    assert not EC.applies(s) and EC.early_route(s) == EC.EARLY_FEA
    assert EC.owns(s)


def test_the_routes_with_no_opus_path_are_not_owned(solid):
    solid.mesh_as = "shell"
    assert not EC.owns(_session())                                      # a shell the stage settled
    solid.mesh_as = "solid"
    assert not EC.owns(_session(geometry_source=ECXML))                 # a whole thermal model
    assert not EC.owns(_session(geometry_source=None))                  # no upload yet
    two_d = pm.with_route_set([{"role": "user", "content": "a 2D plane stress model of it"}], "fea", opus=False)
    assert not EC.owns(_session(messages=two_d))                        # 2D, as Opus read it
    kept = pm.with_route_set([{"role": "user", "content": "Schalenmodell"}], "fea", opus=False)
    assert not EC.owns(_session(messages=kept))                         # a route Opus said it does not mesh
    # (the words alone never take the part off Opus: a shell or 2D ask is Opus's to read and hand over)
    assert EC.owns(_session(messages=[{"role": "user", "content": "a 2D plane stress model of it"}]))


def test_cooling_words_on_an_uploaded_part_are_opus_s_flow(solid):
    # (19 Dec route wiring: the patterns call it electronics cooling; on CAD the stage checks it as a flow and the run
    # is CFD - so it is Opus's, with the purpose open until the words say through or around)
    cooling = [{"role": "user", "content": "cooling of this enclosure"}]
    assert EC.owns(_session(messages=cooling)) and EC.early_route(_session(messages=cooling)) == EC.EARLY_UNSAID
    assert not EC.owns(_session(geometry_source=ECXML))                 # (an ECXML model keeps its own pipeline)


def test_an_opus_kind_whose_part_check_was_opened_again_after_a_run_stays_opus_s(solid):
    gate = {"approval": {"payload": {"x": 1}, "status": ap.DISPATCHED, ap.PART_REOPENED: True}}
    s = _session(job_id=uuid.uuid4(), purpose="structural", dimensionality="3D", intake_gate=gate)
    assert not EC.applies(s) and EC.early_route(s) is None
    assert EC.owns(s)


# ---------------------------------------------------------------------------------------------- each call site, early
def test_the_card_sync_leaves_opus_s_early_card_alone(solid):
    assert CP._opus(_session())


async def test_proceed_waits_while_opus_reads_the_last_message_before_the_plan_step(solid, monkeypatch):
    monkeypatch.setattr(EC, "owed", lambda sid: {"status": "thinking", "since": time.time()})
    monkeypatch.setattr(CP, "part_reading", lambda sid: None)
    row = {"kind": "plan", "state": "waiting"}
    assert await CP.missing(_session(), row, db_factory=None) == CP.OPUS_ANSWERING


def test_before_the_plan_step_the_authority_keeps_its_bookkeeping_and_the_early_route_asks_opus(solid):
    # (the naming queued, a unit recorded, the stage's flow: then chat._opus_turn hands Opus the message)
    s = _session()
    assert EC.owns(s) and not msg._engineer_session(s)


async def test_no_card_yet_is_read_on_the_early_route(solid, monkeypatch):
    monkeypatch.setattr(EC, "no_card_yet", lambda sid: True)
    assert await chat._no_card_yet(_session())
    # ...and never once the older authority's plan moved past waiting
    assert not await chat._no_card_yet(_session(intake_gate={"approval": {"status": ap.DISPATCHED}}))


async def test_the_history_never_draws_the_older_card_on_an_opus_part(solid):
    gate = {"approval": {"payload": {"label": "OLD"}, "status": ap.DISPATCHED, ap.PART_REOPENED: True}}
    s = _session(job_id=uuid.uuid4(), purpose="structural", dimensionality="3D", intake_gate=gate)
    assert await chat._history_brief(s, "alice") is None


async def test_a_file_goes_in_while_an_opus_part_s_run_goes(solid):
    gate = {"approval": {"payload": {"x": 1}, "status": ap.DISPATCHED, ap.PART_REOPENED: True}}
    s = _session(job_id=uuid.uuid4(), purpose="structural", dimensionality="3D", intake_gate=gate)
    assert await CA.run_takes_files(s, db_factory=None)


async def test_the_older_routes_keep_their_own_paths(solid, monkeypatch):
    solid.mesh_as = "shell"
    s = _session()
    assert not CP._opus(s) and not msg._engineer_session(s)
    monkeypatch.setattr(EC, "no_card_yet", lambda sid: True)
    assert not await chat._no_card_yet(s)


async def test_the_history_readings_are_wired_on_the_kept_route_and_never_reached_on_opus_s(solid, monkeypatch):
    """api R1 (wave 11, decision 11): chat._brief, _last_choices and _history_brief carry the kept wire after their
    owns check, as api/v1/geometry does. The real tripwire is watched (not stubbed): on Opus's part none of them reaches
    it; on the kept shell route each one passes it, and it does not trip."""
    from meshpipeline.pipeline import opus_run as OR
    seen: list[str] = []
    real = OR.never_on_opus

    def watched(what, subject):
        seen.append(what)
        return real(what, subject)
    monkeypatch.setattr(OR, "never_on_opus", watched)
    asked = [*FEA_WORDS, {"role": "assistant", "content": "What is the mesh for?"}]
    opus = _session(messages=asked)
    assert EC.owns(opus)
    assert await chat._brief(opus, "alice") == chat.opus_brief()
    assert await chat._last_choices(opus) == []
    gate = {"approval": {"payload": {"label": "OLD"}, "status": ap.DISPATCHED, ap.PART_REOPENED: True}}
    ran = _session(job_id=uuid.uuid4(), purpose="structural", dimensionality="3D", intake_gate=gate)
    assert EC.owns(ran)
    assert await chat._history_brief(ran, "alice") is None
    assert seen == []
    solid.mesh_as = "shell"                              # the stage settled a shell: the kept FEA shell route
    kept = _session(messages=asked, job_id=uuid.uuid4())
    assert not EC.owns(kept)
    fired = len(OR.FIRED)
    await chat._last_choices(kept)
    await chat._history_brief(kept, "alice")
    await chat._brief(kept, "alice")
    assert seen == ["the fixed question's buttons (api/v1/chat._last_choices)",
                    "the older approved card (api/v1/chat._history_brief)",
                    "the older request card's readings (api/v1/chat._brief)"]
    assert len(OR.FIRED) == fired                        # (the kept route does not trip it)
