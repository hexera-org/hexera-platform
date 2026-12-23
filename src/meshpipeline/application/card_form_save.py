# Responsibility: A SAVE OF THE CARD AS A RULE (card_form.save's pure part): the card as read against the card id and
#   revision the user saw, the Save checked row by row (card_form_edit), the change kept for Opus and the card at its next
#   revision, and the saved-changes log with it - as plain data, with the clock and the change's id given.
# Owns: save_step (what a Save gets and what to write), log_of (the log as kept), log_record (the log as written).
# Boundaries: reads and writes nothing, pushes nothing: card_form.save reads the card and the log, writes the log then
#   the card, and pushes. The edit itself is card_form_edit's; the card's states and answers are card_rules'.
# Collaborates with: application/card_form.py (save, _log), application/card_form_edit.py (edit_result),
#   application/card_rules.py (OK / OLD / NONE / BUSY, the states).
"""A SAVE OF THE CARD AS A RULE: what card_form.save gets and writes, from the card and the log as read."""
from __future__ import annotations

from typing import Any

from meshpipeline.application.card_form_edit import _without_live, edit_result, with_live
from meshpipeline.application.card_part_rows import up_of
from meshpipeline.application.card_rules import BUSY, NONE, OK, OLD, STARTING, WAITING, WITHDRAWN

#: the saved-changes log, beside the card record
LOG = "card_changes.json"
MAX_LOG = 60


def log_of(got: dict[str, Any] | None) -> list[dict[str, Any]]:
    """The saved-changes log as kept (its record as read, or None): every change with an id, oldest first."""
    return [c for c in (got or {}).get("changes") or [] if isinstance(c, dict) and c.get("id")]


def log_record(changes: list[dict[str, Any]]) -> dict[str, Any]:
    """The saved-changes log as written: the last MAX_LOG changes."""
    return {"changes": changes[-MAX_LOG:]}


def save_step(row: dict[str, Any] | None, card_id: Any, revision: Any, ops: Any, *, log: dict[str, Any] | None,
              now: Any, change_id: str, live: list[dict[str, Any]] | None = None, part: dict[str, Any] | None = None,
              holds: dict[str, Any] | None = None) -> dict[str, Any]:
    """THE USER SAVED THE CARD, on the revision they saw: {"got": NONE / OLD / BUSY, "row": the card as it stands,
    "why": ""}, {"got": "refused", "row", "why": the plain reason - a string, or the rows' list}, or {"got": OK, "new":
    the card to write, "change": the Save, "log": the log record to write}. `log`: the log's record as read (or None),
    read as the log (log_of) only once the Save is taken, `now`: the clock, `change_id`: the change's own 12 hex
    digits. `live`: the rows drawn beside the plan's own (application/card_part.live_rows); the part's are kept on its
    record, so only what was changed is logged of them here, and the new revision holds the part as it is now (`holds`:
    card_part.part_of). `part`: the part's own size (card_form_edit.edit_form)."""
    if row is None or row.get("state") == WITHDRAWN:
        return {"got": NONE, "row": None, "why": ""}
    if str(row.get("id")) != str(card_id) or int(row.get("revision") or 0) != int(revision or 0):
        return {"got": OLD, "row": row, "why": ""}
    if row.get("state") == STARTING:
        return {"got": BUSY, "row": row, "why": ""}
    if row.get("state") != WAITING:
        return {"got": OLD, "row": row, "why": ""}
    got = edit_result(with_live(row.get("form") or {}, live or []), ops, kind=str(row.get("kind")), part=part)
    if "refused" in got:
        return {"got": "refused", "row": row, "why": got["refused"]}
    form, said, ops = _without_live(got["form"], live or []), got["said"], got["ops"]
    # (the ground lies under the body: which way is up goes with it)
    up = up_of(form, ((holds or row.get("part")) or {}).get("stage") or {}) or "+z"
    ops = [{**op, "up": up} if op.get("key") == "ground" else op for op in ops]
    change = {"id": f"cs_{change_id}", "card_id": str(row["id"]), "kind": row.get("kind"),
              "from_revision": int(row.get("revision") or 1), "revision": int(row.get("revision") or 1) + 1,
              "title": str(row.get("title") or ""), "at": now, "ops": ops, "said": said}
    # (the record has not taken it yet: the next plan Opus's turn puts up is always written - card_rule.put_up)
    new = {**row, "revision": change["revision"], "at": now, "form": form, "finger": f"saved:{change['id']}",
           **({"part": holds} if holds else {})}
    return {"got": OK, "new": new, "change": change, "log": log_record([*log_of(log), change])}


__all__ = ["LOG", "MAX_LOG", "log_of", "log_record", "save_step"]
