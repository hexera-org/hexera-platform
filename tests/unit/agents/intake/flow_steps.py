"""The tests' reading of a conversation back into the standard questionnaire's steps (agents/intake/flow's step ids).

Moved out of agents/intake/flow.py (clean-out dead_modules D23, 20 Dec): nothing in the product read a conversation
back as steps; only the tests that pin the kept routes' questionnaire order do.
"""
from __future__ import annotations

from collections.abc import Iterable
from typing import Any

from meshpipeline.agents.intake import flow

#: THE STEP IDS - what a test reads a conversation as, whatever prose the model wrote (moved here from
#: agents/intake/flow.py, re-audit 4 intake D5: no product code read them)
PURPOSE = "purpose"
FLOW_KIND = "flow_kind"
STAGE = "stage"
CONFIRMED = "confirmed"
ANALYSIS = "analysis"
FLOW_QUESTION = "flow_conditions"
PLAN = "plan"
STARTED = "started"

#: the purpose question asked again in other words
PURPOSE_CLARIFY = "purpose_clarify"
#: the model's own words: a brief answer to an off-script message
ANSWER = "answer"


def _plan_lead(head: str) -> bool:
    from meshpipeline.agents.intake import approval as ap
    from meshpipeline.application import purpose_map as pm

    h = head.strip()
    return (not h or h.startswith("Changed from the ") or h.startswith(ap.NOTHING_CHANGED)
            or any(h == pm.coming_soon_note(k) for k in pm.ANALYSIS_KEYS if pm.coming_soon_note(k)))


def step_of(text: Any) -> tuple[str, ...]:
    """The step(s) one assistant message is: one id, or (ANSWER, step) for a brief answer the
    application closed with a step's own words. Any other message is the model's answer."""
    from meshpipeline.agents.intake import plan_talk as PT
    from meshpipeline.agents.intake.approval import REPAIR_PROCEED_ASK
    from meshpipeline.agents.intake.message import PRESS_PROCEED
    from meshpipeline.application import purpose_map as pm
    from meshpipeline.application.geometry_confirmation import CONFIRMED_MARK
    from meshpipeline.application.geometry_hold import DRAWING_MARK

    t = str(text or "").strip()
    if not t:
        return ()
    if flow.is_upload_greeting(t):
        return (PURPOSE,)
    if t.startswith(DRAWING_MARK):
        return (STAGE,)
    if t.startswith(CONFIRMED_MARK):
        return (CONFIRMED,)
    if t in (PT.ASK_LINE, PT.ASKED_BEFORE, PT.HOLD_LINE, PT.KEPT_LINE, PRESS_PROCEED):
        return (PLAN,)
    if flow.is_conditions_question(t):
        return (FLOW_QUESTION,) if any(t.startswith(lead) for lead in flow._LEADS) \
            else (ANSWER, FLOW_QUESTION)
    lines = [(q, PURPOSE_CLARIFY) for q in pm.QUESTIONS.values()]
    lines += [(q, FLOW_KIND) for q in flow.FLOW_KIND_ASKED]
    lines += [(pm.ANALYSIS_QUESTION, ANALYSIS), (flow.plan_line(), PLAN), (REPAIR_PROCEED_ASK, PLAN)]
    for line, step in lines:
        if t == line:
            return (step,)
        if flow._ends_with(t, line):
            head = t[: -len(line)].strip()
            # the plan's own lead lines (what changed, a coming-soon note) are part of the step
            return (step,) if step == PLAN and _plan_lead(head) else (ANSWER, step)
    return (ANSWER,)


def read_messages(messages: Iterable[Any]) -> list[tuple[dict, tuple[str, ...]]]:
    """Each message with the step(s) it is: () for a user's."""
    out: list[tuple[dict, tuple[str, ...]]] = []
    said = ""
    for m in messages or ():
        if not isinstance(m, dict):
            continue
        if m.get("role") != "assistant":
            said = str(m.get("content") or "") if m.get("role") == "user" else said
            out.append((m, ()))
            continue
        got = step_of(m.get("content"))
        if got == (ANSWER, PLAN) and not flow.asks_something(said) and "?" not in str(m.get("content") or ""):
            # CFDREQ-37: the conditions said back before the plan line, after words that asked nothing, are the
            # plan step's own lead (agents/intake/conditions_reply) - never an answer to a question
            got = (PLAN,)
        out.append((m, got))
    return out


def steps(messages: Iterable[Any]) -> list[str]:
    """The conversation read back as steps, in order - the assistant's messages only."""
    return [s for _m, got in read_messages(messages) for s in got]
