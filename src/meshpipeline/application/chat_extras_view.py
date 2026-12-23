# Responsibility: What the chat history shows beside each stored message (workspace-v1 8.3, 8.7, 8.8), as plain data
#   (moved out of chat_extras.py, which imports these names back): a message's context, a card and a "show it" view as
#   the contract keeps them, a tool's status line said done, a turn's question and its answer, a reply's extras, the
#   turns a Stop names, and the stored conversation decorated with all of it.
# Owns: nothing stored - every function here takes the values chat_extras.py read and decides.
# Boundaries: no store, no clock, no thread, no model call.
# Collaborates with: application/chat_extras.py (reads the objects and calls these), application/engineer_state.py.
from __future__ import annotations

import logging
from typing import Any

from meshpipeline.application.engineer_state import RUNNING

logger = logging.getLogger(__name__)

#: the most step lines one turn keeps (a turn of 60 rounds says much the same thing many times)
MAX_STEPS = 40
#: the context fields a message may carry (8.3), and the longest text one holds
CONTEXT_FIELDS = ("build", "step", "input", "version", "study")
CONTEXT_CHARS = 120
#: the card fields kept (8.7); anything else a package sends is dropped
#: a card's fields the history always carries; "pictures" (a compare card's) and "round" (a swarm card's) only when set
CARD_FIELDS = ("kind", "ref", "title", "rows", "more", "buttons")
CARD_KINDS = ("build", "step", "compare", "version", "study", "plot", "family", "picture")
#: the status words of tools that ARE the answer (the reply, the question): not a step the user needs to read
NOT_STEPS = frozenset({"reply", "ask_user", "report"})

#: the status line of each engineer tool, said once it is done (engineer/session.DOING says it while it runs)
PAST = {"look_parts": "Looked at the part", "look_faces_edges": "Looked at the faces and edges",
        "look_picture": "Looked at a picture", "look_record": "Read what was built so far",
        "look_plan": "Read the plan", "look_engines": "Weighed the engines",
        "look_views": "Looked at the mesh", "look_y_plus": "Worked out the first layer",
        "look_mesh_sizes": "Measured the element sizes", "look_bad_elements": "Looked at the worst elements",
        "state_plan": "Wrote the plan", "decide": "Checked the mesh against your request"}
#: status lines that are not one tool's (engineer/session.doing_words), said done
SAID_DONE = {"Setting up the mesh…": "Set up the mesh"}


# ------------------------------------------------------------------------------------------------------- shapes
def clean_context(raw: Any) -> dict[str, Any] | None:
    """The context a message carries (8.3), as kept: only its own fields, plain values; None when it carries none."""
    if not isinstance(raw, dict):
        return None
    out: dict[str, Any] = {}
    b = raw.get("build")
    if isinstance(b, int) and not isinstance(b, bool) and b > 0:
        out["build"] = b
    for f in CONTEXT_FIELDS[1:]:
        v = raw.get(f)
        if isinstance(v, str) and v.strip():
            out[f] = " ".join(v.split())[:CONTEXT_CHARS]
    return out or None


def context_text(ctx: dict[str, Any] | None) -> str | None:
    """The context said to Opus as a fact at the start of its turn (the turn_context hook), None with none."""
    ctx = clean_context(ctx)
    if not ctx:
        return None
    bits = []
    if "build" in ctx:
        bits.append(f"build #{ctx['build']}")
    if "step" in ctx:
        bits.append(f"its step \"{ctx['step']}\"")
    if "input" in ctx:
        bits.append(f"the input \"{ctx['input']}\"")
    if "version" in ctx:
        bits.append(f"the version \"{ctx['version']}\"")
    if "study" in ctx:
        bits.append(f"the study \"{ctx['study']}\"")
    return ("The user sent this message from the workspace about " + ", ".join(bits)
            + ". Read their words with that in mind.")


def clean_card(card: Any) -> dict[str, Any] | None:
    """A card as the history keeps it: the contract's shape (contracts/workspace.Card, 8.7), every field it sets kept.
    None when it is not a card."""
    if not isinstance(card, dict) or card.get("kind") not in CARD_KINDS or not str(card.get("title") or "").strip():
        return None
    from meshpipeline.contracts.workspace import Card
    try:
        # a field the contract does not have is dropped, not a reason to lose the card
        shaped = Card.model_validate({k: v for k, v in card.items() if k in Card.model_fields}).model_dump(mode="json")
    except Exception:  # noqa: BLE001 - not the contract's card: not kept
        logger.warning("chat history: a card that is not the contract's shape was not kept")
        return None
    out = {k: shaped[k] for k in CARD_FIELDS}
    out["ref"] = shaped.get("ref")
    if shaped.get("pictures"):
        out["pictures"] = shaped["pictures"]
    if shaped.get("round") is not None:
        out["round"] = shaped["round"]
    return out


def step_words(doing: str, tool: str = "") -> str:
    """A status line as a kept step: the tool's own words said done ("Looking at the part…" -> "Looked at the part");
    a line the table does not know keeps its words, without the running dots."""
    if tool in NOT_STEPS:
        return ""
    if tool in PAST:
        return PAST[tool]
    if doing in SAID_DONE:
        return SAID_DONE[doing]
    try:
        from meshpipeline.engineer.session import DOING
        for name, words in DOING.items():
            if words == doing:
                return "" if name in NOT_STEPS else PAST.get(name, "")
    except Exception:  # noqa: BLE001 - the words as they came
        pass
    return str(doing or "").strip().rstrip("…").rstrip(".").strip()


# ------------------------------------------------------------------------------------------------------- views
def clean_view(view: Any) -> dict[str, Any] | None:
    """A "show it" command as the history keeps it: the contract's ViewShow (8.7), only the fields it sets. None when it
    is not one."""
    if not isinstance(view, dict):
        return None
    from meshpipeline.contracts.workspace import ViewShow
    try:
        shaped = ViewShow.model_validate({k: v for k, v in view.items() if k in ViewShow.model_fields})
    except Exception:  # noqa: BLE001 - not the contract's view: not kept
        logger.warning("chat history: a view that is not the contract's shape was not kept")
        return None
    return shaped.model_dump(mode="json", exclude_none=True)


# ------------------------------------------------------------------------------------------------ the turn's words
def step_to_add(steps: list[str], doing: str, tool: str = "") -> str:
    """add_step as data: the step line a turn whose steps are `steps` takes for this status line ('' when none: no
    words, the same as the last, or the turn has its MAX_STEPS)."""
    words = step_words(doing, tool)
    if not words or (steps and steps[-1] == words) or len(steps) >= MAX_STEPS:
        return ""
    return words


def asked_of(question: str, choices: Any = None) -> dict[str, Any] | None:
    """set_asked as data: the question a turn ended on and the readings it offered, as kept; None with no question."""
    q = " ".join(str(question or "").split())
    if not q:
        return None
    return {"question": q, "choices": [str(c) for c in choices or [] if str(c).strip()][:6]}


# ----------------------------------------------------------------------------------------- contexts and answers
def answered_of(rec: dict[str, Any], ans: Any) -> dict[str, Any] | None:
    """answered as data: the turn's record (`rec`) and its answer object as read (`ans`, None when none)."""
    asked = rec.get("asked")
    if not isinstance(asked, dict) or not asked.get("question"):
        return None
    return {"question": str(asked["question"]), "choices": list(asked.get("choices") or []),
            "answer": str(ans["answer"]) if isinstance(ans, dict) and ans.get("answer") else None}


def reply_extras(rec: dict[str, Any], ans: Any) -> dict[str, Any]:
    """for_reply as data: the turn's record (`rec`, {} when none) and its answer object as read (`ans`)."""
    about = clean_context(rec.get("context"))
    views = [v for v in (clean_view(v) for v in rec.get("views") or []) if v]
    return {"steps": [str(s) for s in rec.get("steps") or []],
            "cards": [c for c in (clean_card(c) for c in rec.get("cards") or []) if c],
            "answered": answered_of(rec, ans),
            # (what Opus showed in a window during the turn: its viewer card, only when there is one)
            **({"views": views} if views else {}),
            # (what the message it answers was about: the page marks that message with it)
            **({"about": about} if about else {})}


# ----------------------------------------------------------------------------------------- turns nobody typed
def ended_in_order(rows: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """unasked_done as data: of the turns nobody typed (their slots, each with its key), those that ended, in the
    order they ended."""
    return sorted((r for r in rows if r.get("reply")), key=lambda r: float(r.get("ended") or 0))


# -------------------------------------------------------------------------------------------------------- stop
def stop_keys(owed_row: dict[str, Any] | None, rows: list[dict[str, Any]]) -> list[str]:
    """The turns a Stop names when the worker's line names none running: the newest message's turn when it is being
    answered (the latest view, `owed_row`), and any turn nobody typed that has not ended (their slots, `rows`)."""
    o = owed_row or {}
    keys = [str(o["key"])] if str(o.get("status") or "") == RUNNING and o.get("key") else []
    keys += [r["key"] for r in rows[-10:] if not r.get("reply")]
    return keys


# ------------------------------------------------------------------------------------------------------ history
def reply_keys(messages: list[Any]) -> list[str]:
    """The reply keys the stored messages carry, each once, sorted: the turns whose extras the history reads."""
    return sorted({str(m.get("reply_key")) for m in messages if isinstance(m, dict) and m.get("reply_key")})


def decorated(messages: list[Any], contexts: Any, loose: Any, extras_of: dict[str, dict]) -> list[Any]:
    """decorate as data: the stored conversation, the contexts and loose cards as read (anything else: none), and each
    reply key's extras (for_reply). Each Opus message with its steps, cards and answered; each user message with the
    context it was sent with; the loose cards placed where they began. Same order, nothing dropped."""
    msgs = list(messages or [])
    contexts = contexts if isinstance(contexts, dict) else {}
    loose = loose if isinstance(loose, list) else []
    by_key: dict[str, list[dict]] = {}
    tail: list[dict] = []
    for row in loose:
        card = clean_card((row or {}).get("card"))
        if card is None:
            continue
        a = (row or {}).get("anchor") or {}
        k = str(a.get("key") or "")
        (by_key.setdefault(f"{'before' if a.get('running') else 'after'}:{k}", []) if k else tail).append(card)
    keys = {str(m.get("reply_key")) for m in msgs if isinstance(m, dict) and m.get("reply_key")}
    for slot in list(by_key):             # an anchor whose reply never came: the cards go last, in their order
        if slot.split(":", 1)[1] not in keys:
            tail += by_key.pop(slot)

    def loose_msg(card: dict) -> dict:
        return {"role": "assistant", "content": "", "by": "card", "steps": [], "cards": [card], "answered": None}

    out: list[Any] = []
    users = 0
    about: dict | None = None
    for m in msgs:
        if not isinstance(m, dict):
            out.append(m)
            continue
        role = m.get("role")
        if role == "user":
            users += 1
            ctx = contexts.get(str(users))
            about = ctx or None
            out.append({**m, "context": ctx} if ctx else m)
            continue
        if role != "assistant":
            out.append(m)
            continue
        k = str(m.get("reply_key") or "")
        out += [loose_msg(c) for c in by_key.get(f"before:{k}", [])] if k else []
        extra = extras_of.get(k) or {"steps": [], "cards": [], "answered": None}
        if about and "about" not in extra:
            extra = {**extra, "about": about}
        about = None
        out.append({**m, **extra})
        out += [loose_msg(c) for c in by_key.get(f"after:{k}", [])] if k else []
    return out + [loose_msg(c) for c in tail]


__all__ = ["CARD_FIELDS", "CARD_KINDS", "CONTEXT_CHARS", "CONTEXT_FIELDS", "MAX_STEPS", "NOT_STEPS", "PAST", "SAID_DONE",
           "answered_of", "asked_of", "clean_card", "clean_context", "clean_view", "context_text", "decorated",
           "ended_in_order", "reply_extras", "reply_keys", "step_to_add", "step_words", "stop_keys"]
