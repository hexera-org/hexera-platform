# Responsibility: THE LIVE CARD AS THE PAGE AND THE CHAT SAY IT, as values (split out of application/card_press.py, text
#   unchanged): what a card still lacks and why a press, a repair choice or a Save was refused, in the page's words; the
#   card the page draws from the card as read; where the part's reading stands; the rows the user gave; what a press
#   that started says.
# Owns: those words (RUN_GOING ... CHANGE_NOT_ASKED), `_is` (the card the user saw is the card in front), and the rules
#   over values that card_press applies after it read the session, the store and the services.
# Boundaries: pure - no store, no session, no DB, no lock, no clock (the caller passes `now`), no service call. The
#   reads, the press and its starts stay in application/card_press.py, which imports these back.
"""THE LIVE CARD'S WORDS AND VIEW (see application/card_press.py for the press)."""
from __future__ import annotations

from typing import Any

from meshpipeline.application import card_rules as CR
from meshpipeline.application.card_rules import APPROVED

#: WHAT A CARD STILL LACKS, in the page's words (one at a time)
RUN_GOING = "This part's mesh is still being made. Proceed opens when it ends."
STUDY_GOING = "The study “{name}” is still building. Proceed opens when it ends."
OPUS_ANSWERING = "Opus is still reading your last message. The card may change."
#: its turn failed: the card is older than what the user last said, so it starts nothing
OPUS_MISSED = "Opus did not get to your last message, so the card doesn't have it. Send it again."
#: the plan on it is from an older version that can't be read now (application/card_older)
OLDER_PLAN = "This plan is from an older version. Ask Opus in the chat to plan it again."
#: the user stopped Opus on it: the card may be older than what they last said. Said beside Proceed, which still starts it
OPUS_STOPPED = "You stopped Opus on your last message, so this card may not have it."
#: why a Save was not taken, in plain words
SAVE_WHILE_OPUS = "Opus is still answering. Save when it has, so its plan does not go over your changes."
SAVE_ROWS = "Some values can't work. They are said on their rows."
#: a Save that changed the flow or the unit, when Opus could not be asked for the new plan
NOT_REPLANNED = "It is saved, but Opus could not be asked for the new plan just now. Say anything in the chat to get it."
PART_NOT_KEPT = "The part's settings could not be saved just now. Nothing changed. Save again."
#: the kept routes: the chat sets it (the part has no unit box)
UNIT_FIRST = "The file's unit is not settled yet (mm, cm, m or inches). Tell Hexera in the chat which it is."
#: on Opus's part there is no unit box to use: Opus sets the unit from the chat (its set_unit)
UNIT_TO_OPUS = "The file's unit is not settled yet (mm, cm, m or inches): tell Opus in the chat which it is."
#: why a press was refused, in plain words; the card as it is now goes with each
OLD_CARD = "The card has changed since. This is the plan now: check it, then press Proceed."
NO_CARD = "There is no plan to start yet."
STILL_STARTING = "It is starting. Give it a moment."
NOT_STARTED = "It did not start: {why}. Nothing is running. Press Proceed to try again."
#: Proceed is off while the part is still being read
READING_FIRST = "The part is still being read. Proceed opens when it is done."
#: why the repair choice was not changed, in plain words
REPAIR_FIXED = "This card's repair can't be changed: {why}"
#: THE PART CHECK'S FINDINGS THAT SUGGEST REPAIRING FIRST (the clean check's error codes, cad/edge_health), in words
_REPAIR_HINTS = (({"open_shell", "open_boundary"}, "open edges"), ({"loose_tolerance"}, "gaps"),
                 ({"bodies_overlap", "self_intersection"}, "overlapping bodies"))
#: how long a second press waits for the first one's start
BUSY_WAIT_S = 30.0
#: how long a press waits for a requirement typed at the plan step to be read before it starts (the run reads them too)
NOTES_WAIT_S = 12.0

#: the reading marker's states (application/engineer_part, preread.json) as the page is told them
_READING_STATE = {"queued": "running", "reading": "running", "waits_check": "running", "lost": "running",
                  "done": "done", "failed": "failed"}

#: how long after the reading ended the page waits for the turn it woke before it is told there is none
WAKE_WAIT_S = 30.0

#: the part's unit, in words
_UNIT_WORDS = {"mm": "millimetres", "cm": "centimetres", "m": "metres", "in": "inches"}


def _norm(text: Any) -> str:
    return " ".join(str(text or "").lower().split())


# ------------------------------------------------------------------------------------------------------ the press
def _is(row: dict[str, Any] | None, card_id: str, revision: int) -> bool:
    return row is not None and str(row.get("id")) == str(card_id) and int(row.get("revision") or 0) == int(revision)


#: AN OLDER CHANGE CARD PRESSED ON A PART THAT IS OPUS'S NOW (re-audit #2 application R8): the turn nobody typed that
#: hands its messages to Opus - nothing is started by the press; Opus's own card does it
CHANGE_PRESSED_KIND = "change card pressed"
CHANGE_PRESSED_TEXT = ("[Nobody typed this. The user pressed Proceed on a change card put up before this part was yours. "
                       "It held these messages they sent: {said}. Read them now. Where they ask for a change, plan it on "
                       "the mesh last delivered, set it and state the plan: your plan is the part's card, and only its "
                       "Proceed builds it - never say it has started. One or two short sentences.]")
#: what the user reads at that press (a plain notice: Opus's own reply follows in the chat)
CHANGE_TO_OPUS = "Sent to Opus: {said}. Its plan for the change goes on the card; nothing has started yet."
#: ... when Opus could not be asked, even twice: nothing started, and the card waits again
CHANGE_NOT_ASKED = ("Opus isn't answering right now, so the change you sent was not read and nothing has started. "
                    "Press Proceed again to send it.")


# ------------------------------------------------------------------- the card as it is, from what was read (card_press)
def live_card(row: dict[str, Any] | None, extra: list[list[str]], missing: str = "",
              hint: tuple[bool, str] = (False, ""), live: list[dict[str, Any]] | None = None,
              due: tuple[str, str] = ("", ""), note: str = "", changeable: bool = False) -> dict[str, Any] | None:
    """THE PART'S LIVE CARD as the page draws it (card_press.current), from the card as read, the rows the user gave
    (said_rows, a kept route's plan card's only), what it lacks and the part check's hint. `live`: the part's rows and
    the flow's defaults beside the plan's own (card_part.live_rows, on Opus's plan card), and `due`: card_part.lacks of
    the form with them - WHAT IS MISSING IS SET ON THE CARD ITSELF when it has the row for it (`missing_row`). `note`
    and `changeable`: card_rule.shown's."""
    from meshpipeline.application.card_form_edit import with_live
    from meshpipeline.application.card_part import SET_UNIT, UNIT
    there = ""
    if row is not None and row.get("kind") == "plan":
        row = {**row, "rows": [*(row.get("rows") or []), *extra]}
        if live:
            row["form"] = with_live(row["form"], live)
            for lack, key, words in ((*due, missing), (UNIT_TO_OPUS, UNIT, SET_UNIT)):
                if lack and missing == lack and any(r["key"] == key and r.get("editable") for r in live):
                    missing, there = words, key
    return CR.shown(row, missing=missing, missing_row=there, note=note, changeable=changeable, suggest=hint)


def plan_step(a: dict[str, Any], row: dict[str, Any] | None, user_notes: Any, now: float) -> tuple[str, str]:
    """What the older routes' plan card does with the submission `a` (sync_plan): ("put", its mark), ("withdraw", "")
    or ("", "") - nothing."""
    from meshpipeline.agents.intake import approval as ap
    if row is not None and row.get("state") == CR.STARTING \
            and now - float(row.get("pressed_at") or 0.0) < CR.STARTING_S:
        return "", ""
    if not a.get("payload") or a.get("status") != ap.AWAITING or a.get(ap.PART_REOPENED):
        if row is not None and row.get("kind") == "plan" and row.get("state") in (CR.WAITING, CR.STARTING):
            return "withdraw", ""
        return "", ""
    notes = [str(n.get("text") or "") for n in user_notes or [] if isinstance(n, dict)]
    what = CR.finger(a.get("payload"), notes)
    if row is not None and row.get("last_plan") == what and (row.get("kind") != "plan"
                                                              or row.get("state") == CR.APPROVED):
        return "", ""           # (that plan was replaced by the card in front, or its Proceed started it already)
    return "put", what


def brief_rows(brief: dict[str, Any]) -> list[list[str]]:
    """The older routes' plan in a few rows (the shell route): the brief's own fields."""
    from meshpipeline.contracts.engine_text import without_tool_names
    rows: list[list[Any]] = [["Mesh", brief.get("mesh_as") or brief.get("label")], ["For", brief.get("purpose")],
            ["Mesher", brief.get("engine")], ["Detail", brief.get("mesh_fidelity")]]
    return [[k, without_tool_names(str(v)).replace("_", " ")] for k, v in rows if v]


def hint_of(codes: set[str]) -> tuple[bool, str]:
    """Whether the part check's problem codes suggest repairing first, and the words of it."""
    found = [words for keys, words in _REPAIR_HINTS if codes & keys]
    if not found:
        return False, ""
    said = found[0] if len(found) == 1 else ", ".join(found[:-1]) + " and " + found[-1]
    return True, f"The part check found {said}."


def reading_state(m: dict[str, Any] | None) -> str | None:
    """The reading marker's state as the page is told it, None when no reading was begun."""
    return _READING_STATE.get(str((m or {}).get("state") or ""))


def wake_key(wake: dict[str, Any], since: float) -> tuple[bool, str | None] | None:
    """The turn the reading's end woke, when the wake kept is of this reading; None when it is not."""
    if wake and float(wake.get("at") or 0.0) >= since:
        return True, (str(wake["key"]) if wake.get("key") else None)
    return None


def asked_wait(asked: dict[str, Any], m: dict[str, Any], now: float) -> tuple[bool, None]:
    """With no wake kept: known (no turn) unless the part was asked about during this reading and it ended at most
    WAKE_WAIT_S ago."""
    if not asked or asked.get("sha") != m.get("sha"):
        return True, None
    ended = float(m.get("since") or 0.0) + float(m.get("seconds") or 0.0)
    return now - ended > WAKE_WAIT_S, None


def reading_view(m: Any, state: str, now: float, *, known: bool = True, key: str | None = None) -> dict[
        str, Any]:
    """WHERE THE PART'S READING STANDS, for the page (part_reading), from its marker and whether the turn its end woke
    is known."""
    if not known:
        state = "running"
    since = float(m.get("since") or 0.0)
    if state == "running":
        seconds = round(max(0.0, now - since), 1) if since else None
    else:
        seconds = round(float(m["seconds"]), 1) if isinstance(m.get("seconds"), (int, float)) else None
    return {"state": state, "why": str(m.get("why") or "") if state == "failed" else "", "seconds": seconds,
            "reply_key": key}


def note_rows(notes: list[dict[str, Any]], rows: Any) -> list[list[str]]:
    """Each note the user typed (cleaned), under the faces it was picked with - the ones the card does not have already
    (a row of Opus's that quotes a note's words is that note)."""
    from meshpipeline.contracts import user_notes as un
    out: list[list[str]] = []
    have = [_norm(v) for _k, v in rows or [] if v]
    for n in notes:
        text = str(n.get("text") or "").strip()
        if not text or n.get("source") not in (un.SOURCE_CHAT, un.SOURCE_CONSOLE) or un.system_written(text):
            continue
        if any(h and (h in _norm(text) or _norm(text) in h) for h in have):
            continue
        faces = [str(f.get("label") or f.get("name") or "") for f in n.get("faces") or [] if isinstance(f, dict)]
        label = ", ".join(dict.fromkeys(f for f in faces if f)) or "Your note"
        out.append([label[:1].upper() + label[1:], text[:200]])
    return out


def unit_rows(unit: Any, rows: Any) -> list[list[str]]:
    """The part's unit as a row, when the card has none."""
    if unit and not any(str(k).lower() == "unit" for k, _v in rows or []):
        return [["Unit", _UNIT_WORDS.get(str(unit), str(unit))]]
    return []


# ------------------------------------------------------------------------------------------- the press, in words
def repair_refusal(got: str, row: dict[str, Any] | None) -> str:
    """Why the repair choice was not taken, in plain words."""
    return {CR.NONE: NO_CARD, CR.OLD: OLD_CARD, CR.BUSY: STILL_STARTING}.get(
        got, REPAIR_FIXED.format(why=CR.REPAIR_LOCKED.get(str((row or {}).get("kind")), "").rstrip(".").lower()))


def save_refusal(got: str, why: str = "") -> str:
    """Why a Save was not taken, in plain words."""
    return why or {CR.NONE: NO_CARD, CR.OLD: OLD_CARD, CR.BUSY: STILL_STARTING}.get(got, OLD_CARD)


def press_refusal(got: str) -> str:
    """Why a press started nothing, in plain words."""
    return {CR.NONE: NO_CARD, CR.OLD: OLD_CARD}.get(got, STILL_STARTING)


def busy_after(row: dict[str, Any] | None, card_id: str, revision: int) -> str:
    """What a second press finds once it looked again: BUSY while the first one is still starting it."""
    if row is None or row.get("state") != CR.STARTING:
        return CR.AGAIN if _is(row, card_id, revision) and (row or {}).get("state") == CR.APPROVED else CR.OLD
    return CR.BUSY


def answer_of(row: dict[str, Any], what: dict[str, Any]) -> dict[str, Any]:
    """A press's answer (Pressed, ok): the card as it is and what it started."""
    return {"card": CR.shown(row), "reply": str(what.get("reply") or ""), "job_id": what.get("job_id"),
            "study_id": what.get("study_id"), "change_of": what.get("change_of")}


def failed_words(detail: Any) -> str:
    """A press that failed, in plain words: a service's own refusal carries its words."""
    why = str(detail or "") or "something went wrong on our side"
    return NOT_STARTED.format(why=why.rstrip("."))


def not_started_why(why: str) -> str:
    """A study or family a service refused to start, in plain words."""
    return NOT_STARTED.format(why=str(why).rstrip("."))


def not_saved(why: str) -> str:
    """A version a service refused to save, in plain words."""
    return f"It was not saved: {str(why).rstrip('.')}. Press Proceed to try again."


def plan_started(row: dict[str, Any], reply: str, job_id: Any, of: str) -> dict[str, Any]:
    """What a plan's press started: its run, and the delivered run it changes when the plan is a change of it."""
    changes = bool((row.get("data") or {}).get(CR.OF_DELIVERED)) and of and of != str(job_id)
    return {"reply": reply, "job_id": str(job_id), **({"change_of": of} if changes else {})}


def study_line(n: int) -> str:
    """A study's first round started (a plain notice, no first person)."""
    return (f"The study has started: {n} build{'' if n == 1 else 's'} at once. Opus reports on "
            f"{'it' if n == 1 else 'them'} in the chat when this round is done.")


def family_line(n: int, added: Any = None) -> str:
    """A family's meshes started, or more of them."""
    return (f"The mesh family has started: {n} meshes at once. They are shown side by side when they are done."
            if not added else
            f"Building {n} more mesh{'es' if n > 1 else ''} in the family. {'They are' if n > 1 else 'It is'} "
            "shown with the others when done.")


def saved_line(v: dict[str, Any]) -> str:
    """A version saved."""
    return f"Saved {v['name']} v{v['number']}. It is in the Versions window."


def missing_of(row: dict | None, facts: dict) -> dict:
    """card_press.missing's decision, in its order, over the facts read so far: {"say": the one thing the card still
    lacks, "" when nothing} once it is decided, else {"read": the next fact it needs (a FACTS name)}. Given every fact,
    it always decides. A fact that cannot be read holds nothing back: the caller says "" (the press checks again)."""
    if row is None or row.get("state") == APPROVED:
        return {"say": ""}
    if row.get("unread"):
        return {"say": OLDER_PLAN}
    kind = row.get("kind")
    if "opus" not in facts:
        return {"read": "opus"}
    if facts["opus"]:
        # (a message of the user's that Opus has not read yet, or never got to: no run starts from a card older than
        # the last message)
        if "answering" not in facts:
            return {"read": "answering"}
        if facts["answering"]:
            return {"say": OPUS_ANSWERING}       # (what he typed last may change what is on the card, whatever its kind)
        if "missed" not in facts:
            return {"read": "missed"}
        if facts["missed"] > float(row.get("at") or 0.0):
            return {"say": OPUS_MISSED}
    if kind in ("plan", "study", "family"):
        # (the part is read from the upload on: what the card builds needs it read - 18 Dec)
        if "reading" not in facts:
            return {"read": "reading"}
        reading = facts["reading"]
        if reading is not None and reading["state"] == "running":
            return {"say": READING_FIRST}
        if "lacks" not in facts:
            return {"read": "lacks"}
        if facts["lacks"]:
            return {"say": facts["lacks"]}
    if kind not in ("plan", "change"):
        return {"say": ""}
    if "run" not in facts:
        return {"read": "run"}
    if facts["run"]:
        return {"say": RUN_GOING}
    if "study" not in facts:
        return {"read": "study"}
    going = facts["study"]
    if going:
        return {"say": STUDY_GOING.format(name=going)}
    if kind == "plan":
        if "unit" not in facts:
            return {"read": "unit"}
        if facts["unit"]:
            return {"say": UNIT_TO_OPUS if facts["opus"] else UNIT_FIRST}
    return {"say": ""}



__all__ = ["_is", "BUSY_WAIT_S", "CHANGE_NOT_ASKED", "CHANGE_PRESSED_KIND", "CHANGE_PRESSED_TEXT", "CHANGE_TO_OPUS",
           "NOTES_WAIT_S", "NOT_REPLANNED", "NOT_STARTED", "NO_CARD", "OLDER_PLAN", "OLD_CARD", "OPUS_ANSWERING", "OPUS_MISSED", "OPUS_STOPPED",
           "PART_NOT_KEPT", "READING_FIRST", "REPAIR_FIXED", "RUN_GOING", "SAVE_ROWS", "SAVE_WHILE_OPUS", "STILL_STARTING", "STUDY_GOING",
           "UNIT_FIRST", "UNIT_TO_OPUS", "WAKE_WAIT_S", "answer_of", "asked_wait", "brief_rows", "busy_after",
           "failed_words", "family_line", "hint_of", "live_card", "missing_of", "not_saved", "not_started_why", "note_rows",
           "plan_started", "plan_step", "press_refusal", "reading_state", "reading_view", "repair_refusal",
           "save_refusal", "saved_line", "study_line", "unit_rows", "wake_key"]
