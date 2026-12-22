# Responsibility: THE CARD AS A FORM (brief item 5; Areen's feedback 2, 21 Dec: "Save, then Proceed"): the part's one live
#   card as a structured form - goal, settings, limits, variables, outputs - derived from the plan as it really is, with
#   the values as saved; the user's edits are local to the page until Save, which checks every row (a value that can't
#   work is said on its own row), writes the same card at its next revision, and keeps what changed for Opus.
# Owns: the form's derivation (Opus's record, a study's record, a family's proposal), the edit ops and their per-row
#   checks, the saved-changes log beside the card, taking a saved change into Opus's record (commands whose source is the
#   card) and the words Opus reads of it on its NEXT turn.
# Boundaries: a Save adds nothing to the chat: no message is stored, no Opus turn is started, nothing is pushed into the
#   chat - only the card's own push (card_rule.push_changed). The card record and its revisions are card_rule's; the press
#   is card_press's (only Proceed starts a mesh, and it builds the latest saved revision). Nothing here invents a value:
#   a setting the plan does not have is not on the form; a route default is shown only where the route's constant says
#   it. A family's or study's range is shown, not edited here: only Opus can change those plans (they are measured and
#   sized when proposed), so Proceed could not build an edited range exactly.
# Collaborates with: application/card_rule.py (the record, put_up form=), application/card_press.py (save_card),
#   application/engineer_chat.py (_plan_card derives the form; _talk takes saved changes), engines/fea_engineer.py (the
#   build takes them before it builds), engineer/ws_tools/card_saved.py (the next turn's context), engineer/controls.py
#   (FROM_CARD), contracts/workspace.CardForm (the shape).
"""THE CARD AS A FORM.

The form (contracts/workspace.CardForm) is derived where the plan is: Opus's record (plan_form, at every turn's end, with
the card's own put_up), a study (study_form) or a family (family_form). Every row has an `id`, and `saved` maps each id to
its value as saved at the form's `revision`, so the page can tell what differs from the saved card. A Save is a list of
ops (the page's diff against the saved values):

    {"op": "set", "key": "size.base", "value": 2.0}                 a setting (key + where name it)
    {"op": "set", "key": "layers.count", "where": ["all"], "value": 5}
    {"op": "add_limit", "metric": "min_quality", "value": 0.2}       adds a limit, or changes the one there
    {"op": "remove_limit", "metric": "max_aspect_ratio"}
    {"op": "add_local_size", "where": ["F12", "F13"], "value": 0.5}  a size on faces / parts / edges
    {"op": "remove_local_size", "where": ["F12", "F13"]}
    {"op": "tick_output", "format": "unv", "ticked": true}

A saved change goes into Opus's record as commands (source from card) at the next turn or build that reads the record
(take); the next turn reads what was saved, as context.
"""
from __future__ import annotations

import copy
import logging
import time
import uuid
from typing import Any

from meshpipeline.application import card_details as DETAILS
from meshpipeline.application.card_form_edit import (  # noqa: F401 - moved there; every caller reads them here
    _FLOWS,
    _OP_WORDS,
    _PLACE_RE,
    _PLACED,
    ABOVE,
    ABOVE_AND_BELOW,
    BASE,
    COUNT,
    FILE_WORDS,
    KEPT,
    LIMITS,
    MAX_OPS,
    NOT_USED_NOW,
    ONE_SIZE,
    OPS,
    SETTINGS,
    WHOLE,
    EditError,
    RowErrors,
    _add_base,
    _add_limit,
    _add_local,
    _base,
    _changed,
    _check_op,
    _choice,
    _choice_label,
    _choices,
    _clean,
    _engines,
    _faces_sized,
    _fit,
    _gmsh_rows,
    _gone,
    _group_names,
    _impossible,
    _in_range,
    _kind_of,
    _last,
    _left_out,
    _length,
    _limit,
    _limit_choice,
    _limit_range,
    _limit_spec,
    _mesher,
    _not_used,
    _nth,
    _num,
    _op_row_id,
    _outputs,
    _places,
    _remove_detail,
    _remove_limit,
    _remove_local,
    _row_of,
    _said_value,
    _set,
    _set_detail,
    _set_numbers,
    _setting,
    _src,
    _stack_height,
    _take_off,
    _tick,
    _value,
    _where_key,
    _without_live,
    actions,
    edit_form,
    effective,
    family_form,
    finish,
    options,
    page_form,
    place_words,
    plan_form,
    plan_line,
    plan_line_off,
    setting_id,
    study_form,
    with_commands,
    with_live,
)
from meshpipeline.application.card_form_save import (  # noqa: F401 - LOG, MAX_LOG imported back for callers
    LOG,
    MAX_LOG,
    log_of,
    log_record,
    save_step,
)

logger = logging.getLogger(__name__)

#: the saved-changes log, beside the card record: LOG, MAX_LOG (card_form_save)
#: what Opus is told of the user's Saves, kept in its record until its next turn reads it
SAID = "card_saved"


# --------------------------------------------------------------------------------------------- the saved log
def _log(session_id: str) -> list[dict[str, Any]]:
    from meshpipeline.application import card_rule as CR
    return log_of(CR._read(str(session_id), LOG))


def changes(session_id: str) -> list[dict[str, Any]]:
    """Every Save kept for this part, oldest first."""
    return _log(session_id)


def untaken(session_id: str, s: dict[str, Any]) -> bool:
    """Whether a Save is kept that this record has not taken yet (saved after the turn began): the card shows it, and
    the record's plan must not be put over it - the next turn or build takes it."""
    have = s.get("card_changes") or {}
    return any(c["id"] not in have for c in _log(session_id))


def save(session_id: str, card_id: str, revision: int, ops: Any, *,
         live: list[dict[str, Any]] | None = None, part: dict[str, Any] | None = None,
         holds: dict[str, Any] | None = None) -> tuple[str, dict | None, dict | None, Any]:
    """THE USER SAVED THE CARD, on the revision they saw (the caller holds the session's row lock): every row checked,
    the form taken at the card's next revision (the same card), what changed kept for Opus's next turn, the page told
    by the card's own push. (card_rule's OK / OLD / NONE / BUSY, or "refused", the card as it stands, the Save, the
    plain reason - a string, or the rows' list). Starts nothing, stores no chat message and asks Opus nothing. `live`:
    the rows drawn beside the plan's own (application/card_part.live_rows); the part's are kept on its record, so only
    what was changed is logged of them here, and the new revision holds the part as it is now (`holds`: card_part.part_of)."""
    from meshpipeline.application import card_rule as CR
    sid = str(session_id)
    row = CR.front(sid)
    got = save_step(row, card_id, revision, ops, log=CR._read(sid, LOG), now=time.time(), change_id=uuid.uuid4().hex[:12],
                    live=live, part=part, holds=holds)
    if got["got"] != CR.OK:
        return got["got"], got["row"], None, got["why"]
    new, change = got["new"], got["change"]
    if not CR._write(sid, got["log"], LOG):
        return CR.BUSY, row, None, ""
    if not CR._write(sid, new):
        return CR.BUSY, row, None, ""
    CR.push_changed(sid)
    logger.info("card form: card %s saved by the user as revision %s (%s) - session=%s", new["id"], new["revision"],
                change["id"], sid)
    return CR.OK, new, change, ""


# ----------------------------------------------------------------------------------------- what Opus is told
SAVED_TOLD = ("THE USER SAVED THE CARD (nobody typed this: they changed “{title}” on the card and pressed Save; it is "
              "revision {revision} now). What changed: {said}. It is set in your commands (source from card), and what is "
              "about the part itself on the part check's stage: keep it "
              "and build on it unless the user takes it back; do not answer it unless it matters to what they ask now.")


def _told(change: dict[str, Any], title: str, got: dict[str, Any]) -> str:
    line = SAVED_TOLD.format(title=title or "the card", revision=change.get("revision"),
                             said="; ".join(change.get("said") or []) or "nothing")
    if got.get("refused"):
        line += (" Your commands refused some of it, so the card goes back to the plan for those (say why in one line "
                 "when you answer): " + "; ".join(got["refused"]))
    return line


def next_turn_words(session: Any) -> str:
    """WHAT OPUS READS OF THE USER'S SAVES, on its next turn only (the turn_context hook, engineer/ws_tools/card_saved):
    the lines kept since its last turn, then cleared. "" with none."""
    s = getattr(session, "s", None)
    if not isinstance(s, dict):
        return ""
    lines = [str(x) for x in s.pop(SAID, None) or [] if str(x).strip()]
    return "\n".join(lines)


def _remove(s: dict[str, Any], op: str, where: Any) -> None:
    s["controls"] = [c for c in s.get("controls") or [] if not (
        c.get("op") == op and (where is None or _where_key(c.get("where")) == _where_key(where)))]


def mesher_now(session_id: str, s: dict[str, Any]) -> str:
    """THE MESHER ON THE CARD: the last one saved on it that this record has not taken yet, else the record's own. A run
    picks its route by it, before its session can take the Saves (engines/cfd_engineer.card_engine)."""
    have = s.get("card_changes") or {}
    saved = [op.get("value") for c in (_log(str(session_id)) if session_id else []) if c["id"] not in have
             for op in c.get("ops") or [] if op.get("op") == "set" and op.get("key") == "mesher"]
    return str((saved[-1] if saved else s.get("engine")) or "")


def _engine(session: Any, name: str) -> str:
    """The mesher set on the card: "" when taken, else why not."""
    from meshpipeline.engineer import catalog as CAT
    ok, why = CAT.check_choice(name, str(session.purpose), CAT.connected(session.routes))
    if not ok:
        return why
    session.s["engine"], session.s["engine_as_asked"], session.s["proposed_engine"] = name, True, None
    return ""


def _swap(session: Any, gone: list[Any], come: list[dict[str, Any]]) -> str:
    """The commands of one line changed in the record: "" when taken, else why not, with the record as it was."""
    s, was = session.s, list(session.s.get("controls") or [])
    s["controls"] = [c for c in was if not any(c is g for g in gone)]
    for c in come:
        got = session._add(c)
        if isinstance(got, dict) and got.get("refused"):
            s["controls"] = was
            why = got["refused"]
            return "; ".join(why) if isinstance(why, list) else str(why)
    return ""


def _renamed(op: dict[str, Any], renamed: dict[str, str] | None) -> dict[str, Any]:
    """The op with the places the part's new reading renamed (engines/fea_engineer: REC.match_ids)."""
    if not renamed:
        return op

    def now(v: Any) -> Any:
        return renamed.get(v, v) if isinstance(v, str) else [now(x) for x in v] if isinstance(v, list) else v
    of = op.get("of")
    return {**op, **({"where": now(op["where"])} if isinstance(op.get("where"), list) else {}), **({"of": {
        k: now(v) if k in DETAILS.PLACES else v for k, v in of.items()}} if isinstance(of, dict) else {})}


def take(session: Any, session_id: str, *, renamed: dict[str, str] | None = None, for_next_turn: bool = True) -> list[str]:
    """THE CARD'S SAVES INTO OPUS'S RECORD: every Save not taken yet, in order, as commands whose source is
    the card (each checked as Opus's own are: places exist, values a mesher takes). Run before a talk turn and before a
    build, so Proceed builds what the card shows. Each change is taken once (s["card_changes"]); a command the record
    refuses is said. What Opus is told of them, as lines ([] with nothing new) - kept in the record for its next turn's
    context (`for_next_turn`; a build tells them in its own facts). Never raises: a Save that could not be taken is
    taken by the next turn. `renamed`: face / edge ids the build's own reading of the part renamed."""
    out: list[str] = []
    try:
        log = _log(str(session_id))
    except Exception:  # noqa: BLE001
        logger.warning("card form: the card's changes were not read - session=%s", session_id, exc_info=True)
        return out
    s = session.s
    have = s.setdefault("card_changes", {})
    todo = [c for c in log if c["id"] not in have]
    if not todo:
        return out
    t_before = getattr(session, "t", None)
    session.t = {"warnings": []}
    try:
        for ch in todo:
            before = copy.deepcopy(s.get("controls") or [])
            have[ch["id"]] = {"at": time.time(), "set": [], "refused": []}
            try:
                for op in ch.get("ops") or []:
                    for act, arg in actions(s, _renamed(op, renamed), ch["id"]):
                        if act == "engine":
                            why = _engine(session, arg)
                            have[ch["id"]]["set" if not why else "refused"].append(f"mesher {arg}" + (
                                f": {why}" if why else ""))
                        elif act == "remove":
                            _remove(s, *arg)
                            have[ch["id"]]["set"].append(f"removed {arg[0]}")
                        elif act == "change":
                            why = _swap(session, *arg)
                            have[ch["id"]]["refused" if why else "set"].append(f"{(op.get('of') or {}).get('op')}{why and ': ' + why}")
                        else:
                            got = session._add(arg)
                            if isinstance(got, dict) and got.get("refused"):
                                why = got["refused"]
                                have[ch["id"]]["refused"].append(
                                    f"{arg.get('op')}: " + ("; ".join(why) if isinstance(why, list) else str(why)))
                            else:
                                have[ch["id"]]["set"].append(f"{(got or {}).get('set', '')} {arg.get('op')}".strip())
            except Exception:  # noqa: BLE001 - not taken: the next turn takes it
                s["controls"] = before
                have.pop(ch["id"], None)
                logger.warning("card form: change %s was not taken - session=%s", ch["id"], session_id, exc_info=True)
                continue
            got = have[ch["id"]]
            if any(map(DETAILS.in_words, ch.get("ops") or [])):
                s["card_plan_since"] = [*(s.get("card_plan_since") or []), *map(str, ch.get("said") or [])]
            out.append(_told(ch, str(ch.get("title") or ""), got))
            logger.info("card form: change %s taken into the record (%s) - session=%s", ch["id"], got, session_id)
    finally:
        session.t = t_before if t_before is not None else {}
    if out and for_next_turn:
        s[SAID] = [*(s.get(SAID) or []), *out]
    return out


__all__ = ["ABOVE", "ABOVE_AND_BELOW", "BASE", "COUNT", "EditError", "LIMITS", "LOG", "OPS", "RowErrors", "SAID", "SETTINGS", "actions", "changes",
           "edit_form", "effective", "family_form", "finish", "mesher_now", "next_turn_words", "options", "page_form", "place_words", "plan_form", "plan_line",
           "plan_line_off", "save", "setting_id", "study_form", "take", "untaken", "with_commands", "with_live"]
