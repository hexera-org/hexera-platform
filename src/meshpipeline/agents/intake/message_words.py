# Responsibility: THE USER'S WORDS AS ONE CHAT MESSAGE READS THEM (split out of agents/intake/message.py, text
#   unchanged): whether words are owed an answer while the part is drawn, the plan step's line, the route and analysis
#   the conversation holds, a typed answer to the purpose question, a turn that is ours, the asks since the last run.
# Owns: nothing durable - every function reads values it is given.
# Boundaries: pure - no store, no session row, no lock, no clock, no model call. agents/intake/message.py imports
#   these names back and decides what the message does.
"""THE WORDS OF ONE CHAT MESSAGE, read as values (see agents/intake/message.py for what the message does)."""
from __future__ import annotations


def words_owed_an_answer(text: str) -> bool:
    """CHAT-llm5: a message with words of its own - not a button's text, not a bare "ok" - gets the model's answer
    while the part is drawn."""
    from meshpipeline.agents.intake import plan_talk as PT
    from meshpipeline.application.geometry_hold import CONTINUE_TEXT
    t = str(text or "").strip()
    words = PT.words_of(t).split()
    return bool(words) and t != CONTINUE_TEXT and not (len(words) <= 2 and set(words) <= _ACKS)


_ACKS = frozenset({"ok", "okay", "k", "yes", "yep", "sure", "fine", "cool", "go", "proceed", "continue", "next"})


def plan_line(messages, approval=None) -> str:
    """The plan step's line for this plan (flow.plan_line: a repair-only one asks for no mesh requirements)."""
    from meshpipeline.agents.intake import flow as _flow
    return _flow.plan_line(messages or (), (approval or {}).get("payload") if isinstance(approval, dict) else None)


def fea_words(messages: list) -> bool:
    """Whether the user's words so far take the job to the FEA path (application/purpose_map)."""
    from meshpipeline.application import purpose_map as pm

    return pm.reading_for(messages).route == pm.ROUTE_FEA


def typed_purpose_answer(content: str, messages: list) -> bool:
    """CFDREQ-37: the message is a typed answer to the purpose question - the upload's "What are you meshing this
    for?" or the one two-button question - never a click on its buttons, the stage's own turn, or a question."""
    from meshpipeline.agents.intake import flow
    from meshpipeline.application import purpose_map as pm
    from meshpipeline.application.geometry_hold import CONTINUE_TEXT

    t = str(content or "").strip()
    if not t or t == CONTINUE_TEXT or flow.asks_something(t):
        return False
    asked = next((str(m.get("content") or "").strip() for m in reversed(messages[:-1])
                  if isinstance(m, dict) and m.get("role") == "assistant"), "")
    return asked.endswith("What are you meshing this for?") or flow.is_upload_greeting(asked) or any(
        asked == q or asked.endswith("\n\n" + q) for q in pm.QUESTIONS.values())


def declared_analysis(messages: list) -> str:
    """The analysis the part was confirmed for (a purpose_map.SET_ANALYSES key), from the stage's own declaration."""
    from meshpipeline.agents.intake import flow
    from meshpipeline.application.geometry_confirmation import fea_declared
    if fea_declared(messages):
        return "fea"
    said = flow.latest_declaration(messages)
    return ("external_cfd" if "the fluid flows around it" in said else
            "internal_cfd" if "the fluid flows through it" in said else "cfd")


def route_said(messages: list) -> str:
    """The route Opus's part is on before the plan step, as engineer_chat.early_route reads it (purpose_map.opus_route:
    what Opus set with set_route / reopen_part_check wins): pm.ROUTE_FEA, pm.ROUTE_FLOW, or "" while nothing says."""
    from meshpipeline.application import purpose_map as pm

    route = pm.opus_route(messages)[1].route
    return route if route in (pm.ROUTE_FEA, pm.ROUTE_FLOW) else ""


def ours(content: str, messages: list) -> bool:
    """A turn the application wrote in the user's name (the stage's Proceed), or a click on a button we offered under
    our last message: never a requirement of the user's (contracts/user_notes.capture leaves both out too)."""
    from meshpipeline.application.purpose_map import choices_for
    from meshpipeline.contracts.user_notes import clicked, system_written
    if system_written(content):
        return True
    asked = next((str(m.get("content") or "") for m in reversed(messages[:-1])
                  if isinstance(m, dict) and m.get("role") == "assistant"), "")
    return clicked(content, asked, choices_for)


def asks_since_run(messages: list) -> list[tuple[int, dict]]:
    """NOTE-53: the user's messages after the last run started (the message that carries its job id: since the press
    writes no user turn, an approved run's id rides on the message before it, often the plan's reply), less a turn the
    application wrote, a click on a button we offered and a plain go - as (the note's turn, the message). Read at the
    card's press, which is no turn of its own, so the last message counts too. [] when no run started in this
    conversation."""
    from meshpipeline.agents.intake import plan_go as PG
    from meshpipeline.agents.intake import plan_talk as PT
    from meshpipeline.contracts.user_notes import system_written
    own = [m for m in messages if isinstance(m, dict) and not m.get("_synthetic")]
    marks = [i for i, m in enumerate(own) if m.get("job_id")]
    if not marks:
        return []
    out, turn = [], 0
    for i, m in enumerate(own):
        if m.get("role") != "user" or system_written(m.get("content")):
            continue
        turn += 1
        text = str(m.get("content") or "")
        if i <= marks[-1] or not (text.strip() or m.get("faces") or m.get("attachments")):
            continue
        if ours(text, own[:i + 1]) or PG._PLAIN_GO.match(PT.words_of(text)):
            continue
        out.append((turn, m))
    return out


__all__ = ["asks_since_run", "declared_analysis", "fea_words", "ours", "plan_line", "route_said",
           "typed_purpose_answer", "words_owed_an_answer"]
