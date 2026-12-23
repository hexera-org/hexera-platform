# Responsibility: THE LIVE CARD'S RULES, as values (split out of application/card_rule.py, text unchanged): the kind words
#   every title starts with, a card's mark, its repair choice, the card as the page draws it, what Opus is told of it, and
#   what each step on the record (put up, withdraw, repair, claim, start, not start) makes of the card as read.
# Owns: the card's states (WAITING / STARTING / APPROVED / WITHDRAWN), what a press or a repair change found (OK, AGAIN,
#   OLD, BUSY, NONE, LOCKED), the repair choices, and the rules over one card record.
# Boundaries: pure - no store, no push, no clock (the caller passes `now`), no session. Reading and keeping the record,
#   the pushes, the studies it stops and whose turn it is stay in application/card_rule.py, which imports these back.
"""THE LIVE CARD'S RULES (see application/card_rule.py for the record and its one press)."""
from __future__ import annotations

import hashlib
import json
from typing import Any

#: every card's title starts with its kind's words
KIND_WORDS = {"plan": "Single mesh", "family": "Mesh family", "study": "Study", "version": "Version",
              "change": "Change"}
#: the object the card is kept in, beside the engineer's reply slot
FRONT = "front_card.json"
#: the words a turn nobody typed carries (study_lead.WAKE_TEXT / ENDED_TEXT): never the user's own
NOT_TYPED = "not typed by the user"
#: ...and the words the app's other turns nobody typed open with (engineer_chat.PART_READ_TEXT / PART_NOT_READ_TEXT,
#: engineer/ws_tools/route_set.FOLLOW_TEXT): never the user's own either
NOBODY_TYPED = "[Nobody typed this"
#: where a card stands: waits for its Proceed; a press is starting it; approved; taken back (the part check opened again)
WAITING, STARTING, APPROVED, WITHDRAWN = "waiting", "starting", "approved", "withdrawn"
#: how long a press may take to start its work before the card can be pressed again (its request died on the way)
STARTING_S = 120.0
#: a card's one button
BUTTON = "Proceed"
#: what Opus is told of a go said in words, on every tool and in its prompt
PRESS_ONLY = "only the Proceed button on the card starts it: say so in one short line"
#: THE CARD'S REPAIR CHOICE (Areen, 18 Dec): mesh the CAD as it is, or repair it first. Direct is always the default.
DIRECT, REPAIR = "direct", "repair"
REPAIR_CHOICES = (DIRECT, REPAIR)
#: what each choice is in the run (pipeline/repair_goal: "off" is Mesh only, "meshing" is Repair + mesh)
REPAIR_GOAL = {DIRECT: "off", REPAIR: "meshing"}
#: the kinds whose repair is shown as text only, and why
REPAIR_LOCKED = {
    "version": "A version saves a mesh that is already built.",
    "change": "A change re-meshes the delivered mesh's part as it was meshed.",
    # (a study's or family's builds read the uploaded file on the study workers: no repair runs there yet)
    "study": "Study builds mesh the file as uploaded.",
    "family": "The family's meshes are built from the file as uploaded.",
}

#: a plan card's data when the plan is a change to the delivered mesh (engineer_chat._plan_card): its press names the run
#: it changes (change_of), as a change card's does
OF_DELIVERED = "of_delivered"


def title(kind: str, rest: str = "") -> str:
    """A card's title: its kind first ("Study · Bracket base size"), then what it is about."""
    head = KIND_WORDS.get(kind, kind.title())
    rest = str(rest or "").strip()
    return f"{head} · {rest}" if rest else head


def finger(*what: Any) -> str:
    """A short mark of what a card says, so the same plan told twice is the same revision."""
    return hashlib.sha256(json.dumps(what, sort_keys=True, default=str).encode()).hexdigest()[:20]


def _same(row: Any, kind: str, ref: Any) -> bool:
    if not row:
        return False
    return row.get("kind") == kind and str(row.get("ref") or "") == str(ref or "")


# --------------------------------------------------------------------------------------------------- a card goes up
def repair_of(row: dict[str, Any] | None) -> dict[str, Any]:
    """The card's repair choice as kept: {"choice": "direct" | "repair", "why", "by"}. Direct when none was made."""
    got = dict((row or {}).get("repair") or {})
    return {"choice": got.get("choice") if got.get("choice") in REPAIR_CHOICES else DIRECT,
            "why": str(got.get("why") or ""), "by": str(got.get("by") or "")}


# ------------------------------------------------------------------------------------------------------ the press
#: what claim() found
OK, AGAIN, OLD, BUSY, NONE = "ok", "again", "old", "busy", "none"
#: what set_repair() found besides those: the card's repair is shown as text only
LOCKED = "locked"


def shown(row: dict[str, Any] | None, *, missing: str = "", missing_row: str = "", note: str = "",
          changeable: bool = False, suggest: tuple[bool, str] = (False, "")) -> dict[str, Any] | None:
    """The card as the page draws it (contracts/workspace.LiveCard). None when there is none to show. `suggest`: whether
    the part check's findings suggest repairing first, and why. `note`: what the user should know before the press, which
    holds nothing back. `changeable`: its run is over, so it can come back for the next one (again). Its form (when it has one) carries the revision its
    `saved` values are at: the card's."""
    if row is None or row.get("state") == WITHDRAWN:
        return None
    from meshpipeline.application.card_form_edit import page_form
    approved = row.get("state") == APPROVED
    kept = repair_of(row)
    locked = REPAIR_LOCKED.get(str(row.get("kind")), "")
    suggested = bool(suggest[0]) and not locked
    repair = {"choice": DIRECT if locked else kept["choice"], "suggested": suggested,
              "why": locked or kept["why"] or (str(suggest[1]) if suggested else ""), "locked": bool(locked) or approved}
    return {"id": str(row.get("id")), "revision": int(row.get("revision") or 1), "kind": row.get("kind"),
            "ref": row.get("ref"), "title": str(row.get("title") or title(str(row.get("kind")))),
            "rows": list(row.get("rows") or []), "state": APPROVED if approved else WAITING,
            "can_approve": not approved and not missing, "missing": "" if approved else missing,
            **({"missing_row": missing_row} if missing_row and not approved else {}), "button": BUTTON,
            "note": "" if approved or missing else note, "can_change": approved and changeable,
            "started": {"job_id": (row.get("started") or {}).get("job_id"),
                        "study_id": (row.get("started") or {}).get("study_id")} if approved else None,
            "repair": repair,
            **({"form": {**page_form(row["form"]), "revision": int(row.get("revision") or 1)}} if row.get("form") else {})}


def _form_said(form: dict[str, Any]) -> str:
    """The card's form as saved, in one line for Opus: its settings, limits and the files ticked."""
    def val(v: Any, unit: str) -> str:
        return f"{v} {unit}".strip() if not isinstance(v, bool) else ("on" if v else "off")
    rows = [f"{r.get('label')}{' on ' + str(r['place']) if r.get('place') and r.get('place') != 'Whole part' else ''}: "
            f"{val(r.get('value'), str(r.get('unit') or ''))}" for r in form.get("settings") or []]
    rows += [f"{lim.get('label')} {lim.get('op')} {val(lim.get('value'), str(lim.get('unit') or ''))}"
             for lim in form.get("limits") or []]
    rows += [f"{d.get('label')}: {d.get('says')}" for d in form.get("details") or []]
    files = [str(o.get("label")) for o in form.get("outputs") or [] if o.get("ticked")]
    if files:
        rows.append("files: " + ", ".join(files))
    return (" On the card as saved: " + "; ".join(rows) + ".") if rows else ""


# --------------------------------------------------------------------------------------- the user's own words
def _norm(text: Any) -> str:
    """The words as typed, for the quote check only: lower case, curly quotes made straight, runs of spaces made one.
    No word list and no pattern: Opus reads the meaning (the engineer rules' audit of 16 Dec)."""
    t = str(text or "").lower().replace("’", "'").replace("‘", "'").replace("“", '"').replace("”", '"')
    return " ".join(t.split()).strip(".!?,;:\"' ")


# --------------------------------------------------------------------------------------- the part check opened again
#: the object Opus's "open the part check again" waits in until the API does it, after the turn's record is saved
PART_AGAIN = "part_again.json"
ASKED, DONE, FAILED = "asked", "done", "failed"


# ------------------------------------------------------------------- the record's rules, as values (card_rule keeps it)
def finger_of(what: list[Any]) -> str:
    """finger(*what), for a caller holding the parts as one list."""
    return finger(*what)


def as_front(session_id: Any, got: dict[str, Any] | None) -> dict[str, Any] | None:
    """The part's card record as read (card_rule.front): None with no kind; a card put up before cards had an id gets
    this part's first one."""
    if not got or not isinstance(got.get("kind"), str):
        return None
    if not got.get("id"):
        # (a card put up before cards had an id, 18 Dec: it is this part's first one)
        got = {"id": "c_" + finger(session_id, got.get("kind"), got.get("ref"), got.get("at"))[:12], "revision": 1,
               "rows": [], **got}
    return got


def waits(row: dict[str, Any] | None, kind: str | None = None, ref: Any = None) -> bool:
    """Whether this card waits for its Proceed (this one, when `kind` is given)."""
    return row is not None and row.get("state") in (WAITING, STARTING) and (kind is None or _same(row, kind, ref))


def put_rows(rows: Any = ()) -> list[list[str]]:
    """A card's rows as kept: the pairs, each as text."""
    return [[str(x) for x in r] for r in rows or () if isinstance(r, list | tuple) and len(r) == 2]


def put_same(prev: dict[str, Any] | None, mark: str, repair: dict[str, Any] | None = None) -> bool:
    """Whether the card that waits already says this (its mark) with this repair choice: put_up changes nothing."""
    same_repair = repair is None or prev is None or repair_of(prev)["choice"] == repair_of({"repair": repair})["choice"]
    return prev is not None and prev.get("state") == WAITING and prev.get("finger") == mark and same_repair \
        and not prev.get("unread")


def put_refresh(prev: Any, turn: str = "", data: dict[str, Any] | None = None) -> dict[str, Any] | None:
    """The same card with the reply that put it up again and what its press needs, None when neither changed."""
    if turn and prev.get("turn") != turn or data is not None and prev.get("data") != data:
        return {**prev, "turn": turn or prev.get("turn"), **({"data": data} if data is not None else {})}
    return None


def put_replaced(prev: dict[str, Any] | None, kind: str, ref: Any) -> list[dict[str, Any]]:
    """The waiting card a new one replaces (a study, family, version or change; a plan is changed in place)."""
    return [prev] if prev is not None and prev.get("state") == WAITING and not _same(prev, kind, ref) \
        and prev.get("kind") != "plan" else []


def put_row(prev: Any, kind: str, ref: Any, card_title: str, rows: list[list[str]], mark: str, *,
            turn: str = "", data: dict[str, Any] | None = None, form: dict[str, Any] | None = None,
            repair: dict[str, Any] | None = None, what: str = "", now: float, new_id: str,
            part: dict[str, Any] | None = None) -> dict[str, Any]:
    """The card put_up keeps: the one that waits (or was taken back) at its next revision, else a new card (`new_id`).
    `part`: the part its plan is for, as this revision holds it (application/card_part.part_of)."""
    live = prev is not None and prev.get("state") in (WAITING, WITHDRAWN)
    kept = prev if live else None                   # (live: prev is not None)
    return {"id": kept["id"] if kept is not None else new_id,
            "revision": int(kept.get("revision") or 1) + 1 if kept is not None else 1,
            "kind": kind, "ref": ref, "title": card_title, "rows": rows, "finger": mark, "state": WAITING, "at": now,
            "turn": turn, "data": dict(data or {}), "form": dict(form) if form else None,
            "part": dict(part) if part else None,
            "repair": repair_of({"repair": repair}) if repair is not None else repair_of(prev if live else None),
            # (the last plan of Opus's that was on the card: the same plan still kept in its record is not a new one)
            "last_plan": what if kind == "plan" else (prev or {}).get("last_plan") or ""}


def replaced_push(card: dict[str, Any]) -> dict[str, Any]:
    """What the page is pushed of a card that was replaced."""
    return {"kind": card.get("kind"), "ref": card.get("ref"),
            "title": str(card.get("title") or title(str(card.get("kind")))),
            "rows": [], "more": 0, "buttons": [], "state": "replaced"}


def changed_push(row: dict[str, Any]) -> dict[str, Any]:
    """What the page watching the part is pushed when its card changed."""
    return {"live_card": {"id": row.get("id"), "revision": row.get("revision"), "state": row.get("state")}}


def withdrawn(row: dict[str, Any] | None) -> dict[str, Any] | None:
    """The card taken back, None when there is none waiting."""
    if row is not None and row.get("state") in (WAITING, STARTING):
        return {**row, "state": WITHDRAWN}
    return None


def repair_set(row: dict[str, Any] | None, card_id: Any, revision: Any, choice: str, *, why: str = "",
               by: str = "page", now: float) -> tuple[str, Any, bool]:
    """set_repair's rule on the card as read: OK, OLD, NONE, BUSY or LOCKED, the card as it stands (or as it is to be
    kept), and whether it is to be kept."""
    if row is None or row.get("state") == WITHDRAWN:
        return NONE, None, False
    if card_id is not None and (str(row.get("id")) != str(card_id) or int(row.get("revision") or 0) != int(revision or 0)):
        return OLD, row, False
    if row.get("state") == STARTING:
        return BUSY, row, False
    if row.get("state") != WAITING:
        return OLD, row, False
    if row.get("kind") in REPAIR_LOCKED:
        return LOCKED, row, False
    if repair_of(row)["choice"] == choice:
        return OK, row, False
    row = {**row, "revision": int(row.get("revision") or 1) + 1, "at": now,
           "repair": {"choice": choice, "why": str(why or ""), "by": str(by or "")}}
    return OK, row, True


def again_row(row: dict[str, Any] | None, why: str, *, job_id: str = "", now: float) -> dict[str, Any] | None:
    """repair_again's rule: the approved direct card of that run back waiting with repair chosen, else None."""
    if row is None or row.get("state") != APPROVED or row.get("kind") in REPAIR_LOCKED \
            or repair_of(row)["choice"] != DIRECT \
            or (job_id and str((row.get("started") or {}).get("job_id") or "") != str(job_id)):
        return None
    return {**{k: v for k, v in row.items() if k not in ("started", "approved_at", "pressed_at", "repair_next")},
            "state": WAITING,
            "revision": int(row.get("revision") or 1) + 1, "at": now,
            "repair": {"choice": REPAIR, "why": str(why or ""), "by": "run"}}


def hold_part_row(row: dict[str, Any] | None, card_id: Any, revision: Any, part: dict[str, Any]) -> dict[str, Any] | None:
    """hold_part's rule on the card as read: the waiting card holding `part`, at its next revision - or at the same one
    when it held none yet (a card from before the part was kept on it: nothing it showed changed). None when the card is
    not the one read."""
    if row is None or row.get("state") != WAITING or row.get("id") != card_id \
            or int(row.get("revision") or 0) != int(revision):
        return None
    return {**row, "part": part, "revision": int(revision) + (1 if (row.get("part") or {}).get("analysis") else 0)}


def hold_form_row(row: dict[str, Any] | None, card_id: Any, revision: Any, form: dict[str, Any]) -> dict[str, Any] | None:
    """hold_form's rule on the card as read: the waiting card holding `form` at its next revision. None when the card is
    not the one read."""
    if row is None or row.get("state") != WAITING or row.get("id") != card_id \
            or int(row.get("revision") or 0) != int(revision):
        return None
    return {**row, "form": form, "revision": int(revision) + 1}


def can_change(row: dict[str, Any] | None) -> bool:
    """Whether a started card can come back for the next run (again): a plan with its form. A study, a family, a version
    or a change is started from words again."""
    if not row:
        return False
    return row.get("state") == APPROVED and row.get("kind") == "plan" and bool(row.get("form"))


def again_step(row: dict[str, Any] | None, card_id: Any, revision: Any, part: dict[str, Any],
               new_id: str) -> tuple[str, Any, bool]:
    """again's rule on the card as read: what it found (OK, also when it is back already; OLD, NONE or LOCKED), the card
    as it stands (or the new one, `new_id`, waiting for the next run with `part`), and whether that is to be kept."""
    if row is None or row.get("state") == WITHDRAWN:
        return NONE, None, False
    if row.get("state") != APPROVED:
        return (OK if str(row.get("again_of") or "") == str(card_id) else OLD), row, False
    if str(row.get("id")) != str(card_id) or int(row.get("revision") or 0) != int(revision or 0):
        return OLD, row, False
    if not can_change(row):
        return LOCKED, row, False
    # (`at` stays the plan's own: a message since then that Opus never read is still not on it. The next run is a mesh of
    # its own, never the change to a delivered mesh the last one may have been)
    gone = ("started", "approved_at", "pressed_at", "repair_next")
    return OK, {**{k: v for k, v in row.items() if k not in gone}, "id": new_id, "revision": 1,
                "state": WAITING, "again_of": str(card_id), "part": dict(part),
                "data": {k: v for k, v in (row.get("data") or {}).items() if k != OF_DELIVERED}}, True


def over_row(row: dict[str, Any] | None, why: str) -> dict[str, Any] | None:
    """repair_when_over's rule: the started card keeping the repair Opus sent the CAD to (fix_wall), carried out when its
    run ends; None when the card in front is not a started one whose repair can be chosen."""
    if row is None or row.get("state") != APPROVED or row.get("kind") in REPAIR_LOCKED:
        return None
    return {**row, "repair_next": str(why or "")}


def claim_step(row: dict[str, Any] | None, card_id: Any, revision: Any, now: float) -> tuple[str, Any, bool]:
    """claim's rule on the card as read: what it found, the card as it stands (or marked starting), and whether that
    is to be kept."""
    if row is None or row.get("state") == WITHDRAWN:
        return NONE, None, False
    mine = str(row.get("id")) == str(card_id) and int(row.get("revision") or 0) == int(revision or 0)
    if row.get("state") == APPROVED:
        return (AGAIN if mine else OLD), row, False
    if not mine:
        return OLD, row, False
    if row.get("state") == STARTING and now - float(row.get("pressed_at") or 0.0) < STARTING_S:
        return BUSY, row, False
    return OK, {**row, "state": STARTING, "pressed_at": now}, True


def started_row(row: dict[str, Any] | None, card_id: Any, what: dict[str, Any] | None, now: float) -> tuple[Any, bool]:
    """started's rule: the pressed card approved with what it started, and whether that is to be kept."""
    if row is None or str(row.get("id")) != str(card_id):
        return row, False
    return {**row, "state": APPROVED, "approved_at": now, "started": dict(what or {})}, True


def unstarted(row: dict[str, Any] | None, card_id: Any) -> dict[str, Any] | None:
    """not_started's rule: the card waiting again, as it was; None when it is not that card starting."""
    if row is not None and str(row.get("id")) == str(card_id) and row.get("state") == STARTING:
        return {**{k: v for k, v in row.items() if k != "pressed_at"}, "state": WAITING}
    return None


def said_of(row: dict[str, Any] | None) -> str:
    """THE CARD AS OPUS IS TOLD OF IT (said_to_opus), from the card as read. "" with no card."""
    if row is None or row.get("state") == WITHDRAWN:
        return ""
    name = f"“{row.get('title')}” (revision {row.get('revision')})"
    if row.get("state") == APPROVED:
        return f"THE CARD: {name} was approved with its Proceed button and has started. The next plan is a new card."
    rows = "; ".join(f"{a}: {b}" for a, b in row.get("rows") or [])
    if row.get("unread"):
        return (f"THE CARD IN FRONT, not started: {name}{'. ' + rows if rows else ''}. It is from an older version and can't "
                "start as it is: make the plan again, as the user asked for it.")
    kept = repair_of(row)
    repair = "" if row.get("kind") in REPAIR_LOCKED else (
        " Repair: " + ("the CAD is repaired first" if kept["choice"] == REPAIR else "direct, the CAD is meshed as it is")
        + (f" ({kept['why']})" if kept["why"] else "") + "; the user changes it on the card, or in words through "
        "set_repair.")
    form = (" The user can change its settings, limits and files on the card and Save them: what they saved is set in "
            "your commands (source from card) and told to you as THE USER SAVED THE CARD - keep it unless they take it "
            "back." + _form_said(row["form"])) if row.get("form") and row.get("kind") == "plan" else ""
    return (f"THE CARD IN FRONT, not started: {name}{'. ' + rows if rows else ''}.{repair}{form} It starts only when the user "
            "presses Proceed on it. If this message says go in words, change nothing and answer in one short line that "
            "Proceed on the card starts it. If it changes what should be built, change the card, and keep in the new "
            "plan everything on it that the user has not taken back.")


def gaps_fact(found: bool, said: str, row: dict[str, Any] | None) -> str:
    """THE GAPS FACT (repair_fact) from the part check's hint and the card as read. "" when nothing is to be said."""
    if not found:
        return ""
    if row is not None and row.get("state") in (WAITING, STARTING):
        if row.get("kind") in REPAIR_LOCKED or repair_of(row)["choice"] != DIRECT:
            return ""
        picked = "the card's repair choice is Mesh directly"
    else:
        picked = "a new card starts on Mesh directly"
    return (f"GAPS IN THE CAD: {said} Now {picked} (the CAD meshed as it is). The mesher prepares tiny "
            "edges, faces lying on each other and bodies that overlap by itself: for those alone say nothing of repair. "
            "Gaps and open edges it cannot close: a build may be slow or fail because of them, and Repair CAD first is "
            "the safer choice; if you have not said so in this chat yet, say it once, plainly, in one line of your "
            "reply. It blocks nothing: the user decides on the card.")


def typed_out(text: Any) -> bool:
    """Whether the turn's words are the app's (a turn nobody typed carries them) or none."""
    return NOT_TYPED in str(text) or NOBODY_TYPED in str(text) or not _norm(text)


def said_refusal(text: Any, said: Any) -> str:
    """"" when `said` is in the user's own message `text`, else the refusal in words for Opus."""
    s = _norm(said)
    if not s or s not in _norm(text):
        return "`said` must be the user's own words from this message"
    return ""


def again_asked(row: dict[str, Any] | None, key: Any = None) -> dict[str, Any] | None:
    """The part's last "open the part check again" as read (of turn `key` when given), None when there is none."""
    if not row or not row.get("key") or (key is not None and str(row.get("key")) != str(key)):
        return None
    return row


__all__ = ["AGAIN", "APPROVED", "ASKED", "BUSY", "BUTTON", "DIRECT", "DONE", "FAILED", "FRONT", "KIND_WORDS",
           "LOCKED", "NOBODY_TYPED", "NONE", "NOT_TYPED", "OF_DELIVERED", "OK", "OLD", "PART_AGAIN", "PRESS_ONLY",
           "REPAIR", "REPAIR_CHOICES", "REPAIR_GOAL", "REPAIR_LOCKED", "STARTING", "STARTING_S", "WAITING",
           "WITHDRAWN", "again_asked", "again_row", "again_step", "as_front", "can_change", "changed_push", "claim_step", "finger", "finger_of",
           "gaps_fact", "hold_form_row", "hold_part_row", "over_row", "put_refresh", "put_replaced", "put_row", "put_rows", "put_same", "repair_of", "repair_set",
           "replaced_push", "said_of", "said_refusal", "shown", "started_row", "title", "typed_out", "unstarted",
           "waits", "withdrawn"]
