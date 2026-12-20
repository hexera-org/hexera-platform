# Responsibility: Verify that before the plan step (no intake approval yet) every word said on a part Opus owns
#       (engineer_chat.owns: an FEA solid, a flow round or through a CAD part or a triangle file) is Opus's to read: a unit word,
#       "actually it's CFD", a bare "yes" and "go" each reach Opus, the intake writes no fixed question or line, the
#       stage is not opened again by a word rule, and nothing starts; and that a kept route (an FEA shell, no Opus
#       path yet, once Opus said so) still has the intake's own rules answer.
# Boundaries: the real chat route and intake authority over the in-memory world of test_standard_questionnaire; Opus
#       scripted (OpusChat); no database, no model.
from __future__ import annotations

from types import SimpleNamespace

import pytest
from test_standard_questionnaire import SID, OpusChat, World, _Model

from meshpipeline.agents.intake import approval as ap
from meshpipeline.agents.intake import message as msg
from meshpipeline.application import engineer_chat as EC

#: what each Opus part is said to be first, the route Opus's set_route keeps from those words (no word pattern reads
#: them: decision 3), and the route Opus owns it on before the plan step - CAD and triangle files, round and through
OPUS_PARTS = [("stress analysis of this bracket", "bracket.step", "fea", EC.EARLY_FEA),
              ("external aero over this car", "car.step", "external_cfd", EC.EARLY_CFD),
              ("coolant flow through this manifold", "manifold.step", "internal_cfd", EC.EARLY_CFD),
              ("the water flowing through this pipe", "pipe.stl", "internal_cfd", EC.EARLY_CFD),
              ("air around this car body", "car.stl", "external_cfd", EC.EARLY_CFD)]
#: the words no rule may read on Opus's part: a unit, the other analysis, a bare yes, a go
WORDS = ("it's in inches", "actually it's CFD", "yes", "go")


async def _world(monkeypatch, first: str, name: str) -> World:
    world = World(monkeypatch, _Model())
    world.session.geometry_source = SimpleNamespace(id=world.session.geometry_source_id, owner_id="alice",
                                                    object_key=f"uploads/{name}", sha256="0" * 64, size_bytes=1000,
                                                    original_filename=name, suffix_hint="")
    from meshpipeline.application import shell_check
    monkeypatch.setattr(shell_check, "stage_choice", lambda sid: "solid")
    return world


def _opus_sets(world, analysis: str, *, opus: bool = True) -> None:
    """Opus's set_route on the user's latest message, as api/v1/chat._route_set applies it."""
    from meshpipeline.application import purpose_map as pm
    world.session.messages = pm.with_route_set(world.session.messages, analysis, opus=opus)


def _plan_step(world) -> bool:
    return ap.is_live((world.session.intake_gate or {}).get("approval")) \
        or bool(((world.session.intake_gate or {}).get("approval") or {}).get("payload"))


@pytest.mark.asyncio
@pytest.mark.parametrize("first,name,analysis,route", OPUS_PARTS)
async def test_every_word_before_the_plan_step_on_opus_part_is_opus_to_read(monkeypatch, first, name, analysis, route):
    world = await _world(monkeypatch, first, name)
    opus = OpusChat(world, monkeypatch, reply="Opus answers.")
    await world.say(first)
    assert EC.owns(world.session) and EC.early_route(world.session) == EC.EARLY_UNSAID   # (the words alone: open)
    _opus_sets(world, analysis)
    assert EC.owns(world.session) and EC.early_route(world.session) == route
    asked_unit: list = []
    monkeypatch.setattr(msg, "_settle_unit_change", lambda *a, **k: asked_unit.append(a))
    for words in WORDS:
        n, asked, restaged = len(world.session.messages), len(opus.asked), world.restaged
        out = await world.say(words)
        said = [m["content"] for m in world.session.messages[n:] if m.get("role") == "assistant"]
        assert said == [], (words, said)                         # no fixed question, no line of the intake's
        assert len(opus.asked) == asked + 1 and words in opus.asked[-1]["text"], words     # the turn is Opus's
        assert out is not None and not out.restage and world.restaged == restaged, words   # no stage change by rule
        assert not world.dispatched and not _plan_step(world), words                     # nothing starts
        assert (await opus.poll())["reply"] == "Opus answers."
    assert asked_unit == []                                       # the unit is Opus's set_unit, never a word rule


@pytest.mark.asyncio
@pytest.mark.parametrize("first,name,analysis,route", OPUS_PARTS)
async def test_the_authority_reads_no_word_on_opus_part_before_the_plan_step(monkeypatch, first, name, analysis,
                                                                             route):
    """The intake authority itself (message.accept): on Opus's part before the plan step it does only its bookkeeping -
    status opus_reads, nothing said, no gate written for a unit, a yes or a go."""
    world = await _world(monkeypatch, first, name)
    await world.say(first)
    _opus_sets(world, analysis)
    for words in WORDS:
        n = len(world.session.messages)
        out = await msg.accept(msg.InboundMessage(session_id=SID, owner_id="alice", content=words),
                               session_repo=world.repo, db_factory=world.db,
                               logger=__import__("logging").getLogger("t"))
        assert out.status is msg.MessageStatus.opus_reads and out.reply == "", words
        assert [m["role"] for m in world.session.messages[n:]] == ["user"], words
        assert not out.restage and "unit_question" not in (world.session.intake_gate or {}), words
        assert not _plan_step(world), words


@pytest.mark.asyncio
async def test_a_kept_route_shell_still_has_the_intake_rules_answer_before_the_plan_step(monkeypatch):
    """An FEA shell has no Opus path yet: once Opus read the ask and said so (set_route, opus_meshes false), Opus is
    never asked again, and the intake's own rules still answer a go."""
    first = "FEA shell mesh of this panel"
    world = await _world(monkeypatch, first, "panel.step")
    opus = OpusChat(world, monkeypatch, reply="Opus answers.")
    await world.say(first)
    assert EC.owns(world.session) and len(opus.asked) == 1               # (the shell ask is Opus's to read first)
    _opus_sets(world, "fea", opus=False)
    opus.asked.clear()
    assert not EC.owns(world.session)
    n = len(world.session.messages)
    out = await world.say("go")
    said = [m["content"] for m in world.session.messages[n:] if m.get("role") == "assistant"]
    assert opus.asked == [] and out is not None and out.reply and said, said
    assert not world.dispatched
