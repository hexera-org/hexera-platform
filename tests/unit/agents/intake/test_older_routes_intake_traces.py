# Responsibility: Prove, at the stage before the plan step (an upload, no intake approval, no job), that the intake's
#       word readers the re-audit 6 pointers named never run on a part engineer_chat.owns: the notes reader's bolt-hole
#       binding (brief_reader.bound_places / read, via model_spec.read_now), the parts checklist's worker reading
#       (part_matches.run_reading, celery read_part_words), and the asks_nothing paths (flow.route_answer_asks_more,
#       mesh_requirements.asks_nothing, mesh_lookup.typed_not_taken / plan_step_look / at_plan_step); and that the
#       early route never decides ownership from a purpose written before an upload (no session exists before one,
#       and every purpose Opus's own approval writes keeps the part Opus's).
# Boundaries: the real chat route and intake authority over the in-memory world of test_standard_questionnaire, with
#       Opus scripted (OpusChat); the worker reading and the model reading called directly with an in-memory store.
#       No database, no model.
from __future__ import annotations

import ast
import json
import pathlib
from types import SimpleNamespace

import pytest
from test_standard_questionnaire import SID, OpusChat, World, _Model
from tests.unit.agents.intake import kept_part

from meshpipeline.agents.intake import approval as ap
from meshpipeline.application import engineer_chat as EC

#: Opus's parts before the plan step: the first words, the file, the route Opus's set_route keeps
OPUS_PARTS = [("stress analysis of this bracket", "bracket.step", "fea"),
              ("coolant flow through this manifold", "manifold.step", "internal_cfd"),
              ("air around this car body", "car.stl", "external_cfd")]
#: words every reader named here would read on a kept route: a size at the bolt holes, a whole size, a question
WORDS = ("make it finer around the bolt holes, about 2 mm there", "use 3 mm elements on the whole part",
         "what element size will you use?")


def _tripwires(monkeypatch) -> list[str]:
    """Every reader the trace is about, and every gateway the chat reaches them through (the intake turn, the plan
    step's kept replies, the notes state), each recording its call and then running as it would (a raise could be
    swallowed by a never-raises wrapper and hide the call; running on keeps a kept route's turn unchanged)."""
    import asyncio

    from meshpipeline.agents.intake import agent, flow
    from meshpipeline.agents.intake import brief_reader as BR
    from meshpipeline.agents.intake import plan_reply as PR
    from meshpipeline.agents.intake import reply_writer as RW
    from meshpipeline.api.v1 import chat
    from meshpipeline.application import mesh_lookup
    from meshpipeline.application import part_matches as PM
    from meshpipeline.engines import mesh_requirements as MR
    hit: list[str] = []

    def wire(mod, name):
        real = getattr(mod, name)
        if asyncio.iscoroutinefunction(real):
            async def _called(*a, **k):
                hit.append(name)
                return await real(*a, **k)
        else:
            def _called(*a, **k):
                hit.append(name)
                return real(*a, **k)
        monkeypatch.setattr(mod, name, _called)
    for mod, name in ((BR, "bound_places"), (BR, "read"), (flow, "route_answer_asks_more"), (MR, "asks_nothing"),
                      (mesh_lookup, "typed_not_taken"), (mesh_lookup, "plan_step_look"), (mesh_lookup, "at_plan_step"),
                      (mesh_lookup, "notes_state"), (PM, "run_reading"), (PM, "enqueue_reading"),
                      (agent, "node_intake"), (PR, "say"), (PR, "answer_question"), (PR, "answer_owed"),
                      (PR, "count_owed"), (RW, "plan_lead"), (RW, "read_card"), (chat, "_after_the_check")):
        wire(mod, name)
    return hit


async def _world(monkeypatch, name: str) -> World:
    world = World(monkeypatch, _Model())
    world.session.geometry_source = SimpleNamespace(id=world.session.geometry_source_id, owner_id="alice",
                                                    object_key=f"uploads/{name}", sha256="0" * 64, size_bytes=1000,
                                                    original_filename=name, suffix_hint="")
    from meshpipeline.application import shell_check
    monkeypatch.setattr(shell_check, "stage_choice", lambda sid: "solid")
    return world


def _no_plan_step(world) -> bool:
    return not ((world.session.intake_gate or {}).get("approval") or {})


# ------------------------------------------------------------------ the chat: no named reader runs on Opus's part
@pytest.mark.asyncio
@pytest.mark.parametrize("first,name,analysis", OPUS_PARTS)
async def test_no_intake_word_reader_runs_on_opus_part_before_the_plan_step(monkeypatch, first, name, analysis):
    from meshpipeline.application import purpose_map as pm
    world = await _world(monkeypatch, name)
    opus = OpusChat(world, monkeypatch, reply="Opus answers.")
    await world.say(first)
    world.session.messages = pm.with_route_set(world.session.messages, analysis, opus=True)
    hit = _tripwires(monkeypatch)
    for words in WORDS:
        assert EC.owns(world.session) and _no_plan_step(world), words
        asked = len(opus.asked)
        await world.say(words)
        assert len(opus.asked) == asked + 1, words                    # the turn is Opus's
    assert hit == [], hit                                             # and no word reader of the intake ran
    assert not world.dispatched


@pytest.mark.asyncio
async def test_the_same_words_on_a_kept_shell_reach_the_kept_replies(monkeypatch):
    """The control: on a kept FEA shell (Opus said so; the stage settled the shell) the same words reach the kept
    replies the tripwires watch - so their silence on Opus's part above is the guard, not a harness that never gets
    there."""
    from test_standard_questionnaire import SHELL, SHELL_DECL, _run
    world = await _run(monkeypatch, [("say", SHELL), ("stage", SHELL_DECL)], kept="shell")
    assert not EC.owns(world.session)
    hit = _tripwires(monkeypatch)
    for words in WORDS:
        await world.say(words)
    assert hit, "no kept reply was reached"


# --------------------------------------------------------------- the model reading: its own guard (model_spec)
def test_the_notes_reader_never_reads_on_opus_part_whoever_asks(monkeypatch):
    """brief_reader (bound_places with its "the holes a bolt would use" binding) is reached only through
    model_spec.read_now; on a part Opus owns read_now answers "none" with no reading, so no caller - the stage's
    /check/model/read, the kept replies' shared card read - can run it there."""
    from meshpipeline.application import geometry_check as gc
    from meshpipeline.application import model_spec as SPEC
    hit = _tripwires(monkeypatch)
    monkeypatch.setattr(gc, "read_check", lambda sid: hit.append("read_check") or {})
    from meshpipeline.application import purpose_map as pm
    from meshpipeline.application import shell_check
    monkeypatch.setattr(shell_check, "stage_choice", lambda sid: "solid")
    # a part with its upload whose route Opus set to an FEA solid (set_route, opus_meshes true): the real check owns it
    session = kept_part.session(sid=SID, messages=pm.with_route_set([{"role": "user", "content": WORDS[0]}], "fea"))
    assert EC.owns(session) and EC.early_route(session) == EC.EARLY_FEA
    assert SPEC.read_now(session) == {"status": "none"}
    assert hit == []


def test_a_part_off_opus_still_has_its_reading_asked(monkeypatch):
    """The kept route keeps its reader: off Opus's part read_now goes on to the check (and on to the reading)."""
    from meshpipeline.application import geometry_check as gc
    from meshpipeline.application import model_spec as SPEC
    seen: list = []
    monkeypatch.setattr(gc, "read_check", lambda sid: seen.append(sid) or {})
    # a part with its upload that Opus routed to a kept route (set_route, opus_meshes false), read through the real check
    session = kept_part.session(sid=SID, messages=kept_part.opus_off([{"role": "user", "content": WORDS[0]}]))
    kept_part.assert_kept(session)
    # the words settle the FEA route, so the reader waits on the part's facts (none are stored here)
    assert SPEC.read_now(session) == {"status": "waiting"}
    assert seen and set(seen) == {str(SID)}   # (the ownership check reads the same check)


# --------------------------------------------------------------- the worker's reading (celery read_part_words)
class _Store:
    def __init__(self, objects: dict):
        self.objects = objects

    def get_bytes(self, *, object_key):
        from meshpipeline.contracts import object_storage
        if object_key not in self.objects:
            raise object_storage.ObjectNotFound(object_key)
        return self.objects[object_key]


def _worker(monkeypatch, *, opus_stage) -> list:
    from meshpipeline.application import geometry_check as gc
    from meshpipeline.application import part_matches as PM
    from meshpipeline.contracts import object_storage
    objects: dict = {}
    if opus_stage is not None:
        objects[gc.check_object_key(str(SID), gc.OPUS_STAGE)] = json.dumps(opus_stage).encode()
    monkeypatch.setattr(object_storage, "get_object_store", lambda: _Store(objects))
    seen: list = []
    monkeypatch.setattr(gc, "read_check", lambda sid: seen.append("read_check") or {})
    monkeypatch.setattr(PM, "parts_seen", lambda check: seen.append("parts_seen"))
    monkeypatch.setattr(PM, "_read", lambda sid, name: None)
    monkeypatch.setattr(PM, "_write", lambda *a, **k: seen.append("stored"))
    from meshpipeline.application import plan_cost
    monkeypatch.setattr(plan_cost, "stand", lambda *a, **k: seen.append("stand") or {})
    return seen


@pytest.mark.parametrize("stand", [False, True])
def test_a_reading_queued_before_the_part_became_opus_is_dropped_by_the_worker(monkeypatch, stand):
    """A reading (or the card's count) queued while the part was on an older route, then the part became Opus's (its
    OPUS_STAGE marker kept): the worker reads nothing, costs nothing and stores nothing."""
    from meshpipeline.application import part_matches as PM
    seen = _worker(monkeypatch, opus_stage={})
    got = PM.run_reading(session_id=str(SID), key="k1", user_notes=[{"text": WORDS[0]}], stand=stand)
    assert got == {"status": "none"} and seen == []


def test_the_worker_still_reads_a_kept_part(monkeypatch):
    from meshpipeline.application import part_matches as PM
    seen = _worker(monkeypatch, opus_stage=None)
    PM.run_reading(session_id=str(SID), key="k1", user_notes=[{"text": WORDS[0]}])
    assert seen[:2] == ["read_check", "parts_seen"]


# ------------------------------------------------------- the early route never decides from a pre-upload purpose
def test_a_fresh_upload_with_nothing_set_is_opus_part():
    session = SimpleNamespace(id=SID, owner_id="alice", job_id=None, purpose="", dimensionality="", messages=[],
                              geometry_source=SimpleNamespace(suffix_hint=".step", original_filename="part.step"),
                              intake_gate={}, intake_patches=[], user_notes=[])
    assert EC.early_route(session) == EC.EARLY_UNSAID and EC.owns(session)


@pytest.mark.parametrize("route,through,ref", [("fea", False, "bracket.step"), ("cfd", False, "car.stl"),
                                               ("cfd", True, "manifold.step")])
def test_every_purpose_opus_approval_writes_keeps_the_part_opus(monkeypatch, route, through, ref):
    """session.purpose is written by a completed submission only: Opus's own approval (message._engineer_approval,
    approval.engineer_payload) or the older intake's, which runs only off Opus. Every purpose Opus's writes reads as
    an Opus kind in early_route's purpose branch (no route set), so the branch never takes Opus's part away."""
    from meshpipeline.application import shell_check
    monkeypatch.setattr(shell_check, "stage_choice", lambda sid: "solid")
    payload = ap.engineer_payload(route, through=through, input_kind="fluid-domain" if through else "",
                                  patches=[{"name": "in", "type": "inlet"}, {"name": "out", "type": "outlet"}])
    session = SimpleNamespace(id=SID, owner_id="alice", job_id=None, purpose=payload["purpose"],
                              dimensionality=payload["dimensionality"], messages=[], intake_gate={},
                              geometry_source=SimpleNamespace(suffix_hint=pathlib.PurePath(ref).suffix,
                                                              original_filename=ref),
                              intake_patches=list(payload.get("patches") or []), user_notes=[])
    assert EC.early_route(session) in (EC.EARLY_FEA, EC.EARLY_CFD) and EC.owns(session)


def test_no_chat_session_exists_before_an_upload():
    """A chat session is made only by an upload (api/v1/upload, api/v1/upload_direct), in the same request that stores
    the file: so the older intake never answers - and never writes a purpose - before there is an upload, and
    early_route's purpose branch cannot be fed by a pre-upload reading."""
    src = pathlib.Path(__file__).resolve().parents[4] / "src"
    makers = set()
    for path in src.rglob("*.py"):
        tree = ast.parse(path.read_text(encoding="utf-8"))
        for node in ast.walk(tree):
            if isinstance(node, ast.Call) and isinstance(node.func, ast.Attribute) \
                    and node.func.attr == "create_session" and not path.name == "auth.py":
                makers.add(path.relative_to(src).as_posix())
    assert makers == {"meshpipeline/api/v1/upload.py", "meshpipeline/api/v1/upload_direct.py"}, makers
