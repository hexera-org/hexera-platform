# Responsibility: The directives a parked repair run's re-run is dispatched with, read off its park and its review items.
# Owns: the kept operations replayed, each answered item's directive (a group fill split per hole), the held repair a
#       change review names, and what an engineer settled on in a group's sample (apply-all's direction).
# Boundaries: PURE over the items' fields and the sample size setting: no storage, no database, no clock. Text moved
#             unchanged out of api/v1/repair_review.py, which imports it back; ported by rust/review-rerun-rs.
# Collaborates with: api/v1/repair_review.py (run_review, decide), application/repair_held.py (`reference`).
from __future__ import annotations

from types import SimpleNamespace
from typing import Any

from meshpipeline.settings import cad_repair as rcfg


def _replay_directives(kept: list) -> list[dict]:
    out = []
    for op in kept or []:
        if not isinstance(op, dict):
            continue
        name = op.get("name") or op.get("op")
        targets = [t for t in (op.get("targets") or []) if t]
        if not name or not targets:
            continue
        # AN ENGINEER-APPROVED OPERATION REPLAYS AS THE ENGINEER'S, with its item: re-labelled
        # "replay" it would meet the rim guard as corrupt state (an approved fill came back
        # fill_refused next cycle) and its outcome would never reach the item it answers.
        engineer = op.get("source") == "engineer" and bool(op.get("item_id"))
        out.append({"op": name, "targets": targets, "defect_code": op.get("defect_code", ""),
                    "defect_fingerprint": targets[0],
                    "source": "engineer" if engineer else "replay",
                    "item_id": str(op["item_id"]) if engineer else ""})
    return out


def _engineer_directives(item, items: list) -> list[dict]:
    """The directives an item's answer sends: one, except a GROUP FILL, which is one per hole.

    Every fill (`operations.FILL_OPS`: the planar and the non-planar one) patches exactly one
    hole, while the session's progress rule needs every target's defect gone - so one fill aimed
    at "all these holes" patched the first, left the rest, and rolled back whole (the non-planar
    fill declines a second loop outright). Each hole gets its own fill, owned by the member it
    answers (so the outcome writes back onto that member), and marked `group` so it still meets
    the rim guard: the engineer looked at one defect, not at each of these.
    """
    fill_ops = frozenset({"fill_planar_hole", "fill_nonplanar_hole"})

    directive = _engineer_directive(item)
    if directive is None:
        return []
    targets = [t for t in directive.get("targets") or () if t]
    # EVERY DIRECTIVE BORN FROM A GROUP-SCOPE DECISION IS `group`, even one that ended up naming
    # a single target (a group redirect whose members were all answered or paired): it is still
    # one decision over many, not a person's look at that hole, so it must meet the rim guard.
    grouped = item.state == "redirected" and (item.decision or {}).get("scope") == "group"
    if (item.state != "redirected" or directive.get("op") not in fill_ops
            or len(targets) < 2):
        return [{**directive, "group": True} if grouped else directive]
    owners = {m.fingerprint: m for m in items
              if m.fingerprint and (m.decision or {}).get("covered_by") == str(item.id)}
    if item.fingerprint:
        owners[item.fingerprint] = item
    out = []
    for fp in targets:
        owner = owners.get(fp, item)
        out.append({**directive, "targets": [fp], "defect_fingerprint": fp,
                    "defect_code": owner.defect_code or directive.get("defect_code", ""),
                    "item_id": str(owner.id), "group": True})
    return out


def _engineer_directive(item) -> dict | None:
    if item.state == "redirected":
        directive = (item.decision or {}).get("directive")
        return {**directive, "source": "engineer"} if isinstance(directive, dict) else None
    proposal = item.proposal if isinstance(item.proposal, dict) and item.proposal.get("op") \
        else (item.decision or {}).get("proposal")
    if item.state != "accepted" or not isinstance(proposal, dict) or not proposal.get("op"):
        return None
    own = item.proposal if isinstance(item.proposal, dict) else {}
    targets = list(own.get("targets") or ([item.fingerprint] if item.fingerprint else []))
    out = {"op": proposal["op"], "targets": targets, "defect_code": item.defect_code,
           "defect_fingerprint": item.fingerprint, "source": "engineer",
           "item_id": str(item.id)}
    # AN APPROVED CHANGE NAMES THE HELD REPAIR it approves (application/repair_held.py): the run
    # resumes with that repair, never a second one
    if isinstance(own.get("candidate"), dict):
        out["candidate"] = dict(own["candidate"])
    return out


def _held_ref(items: list) -> dict | None:
    """The held repair a change review's items name (application/repair_held.py), or None."""
    from meshpipeline.application.repair_held import reference
    from meshpipeline.pipeline.repair_result import REVIEW_ORIGIN
    for item in items:
        proposal = item.proposal if isinstance(item.proposal, dict) else {}
        if getattr(item, "origin", "") == REVIEW_ORIGIN and reference(proposal.get("candidate")):
            return reference(proposal.get("candidate"))
    return None


_DIRECTIONS = {"accepted": "accept", "redirected": "redirect", "left": "leave"}


def _settled_direction(members: list) -> tuple[str | None, Any]:
    """`(direction, the item it was read from)`: what the engineer settled on in the sample.

    The sample is the group's first SAMPLE_SIZE members (what _groups serves as sampled). Only
    the engineer's own answers there count - an `unreviewed` or a group-covered member is not an
    answer about the group. All of them "leave it" means leave the rest; otherwise the LATEST
    answer that was not a leave is the direction (an accept, or a redirect whose operation the
    rest receive). Nothing answered yet: (None, None).
    """
    size = max(int(rcfg.CAD_REPAIR_REVIEW_SAMPLE_SIZE), 0)
    answered = sorted(
        (m for m in members[:size] if m.state in _DIRECTIONS and m.decided_at is not None
         and not (m.decision or {}).get("covered_by")),
        key=lambda m: m.decided_at)
    if not answered:
        return None, None
    acted = [m for m in answered if m.state != "left"]
    if not acted:
        return "leave", answered[-1]
    return _DIRECTIONS[acted[-1].state], acted[-1]



def _rows(items: list) -> list:
    """Review items given as dicts (their columns), read as the route reads its rows: by attribute."""
    return [SimpleNamespace(**item) for item in items]


def engineer_directives_of(index: int, items: list) -> list[dict]:
    """`_engineer_directives(items[index], items)` over items given as dicts."""
    rows = _rows(items)
    return _engineer_directives(rows[index], rows)


def held_ref_of(items: list) -> dict | None:
    """`_held_ref(items)` over items given as dicts."""
    return _held_ref(_rows(items))


def settled_direction_of(items: list) -> list:
    """`_settled_direction(items)` over items given as dicts (their `state`, `decided_at` and `decision`): the
    direction and the index of the item it was read from, `[None, None]` when nothing was answered."""
    rows = _rows(items)
    direction, settled_on = _settled_direction(rows)
    return [direction, next((k for k, row in enumerate(rows) if row is settled_on), None)]


__all__ = ["_replay_directives", "engineer_directives_of", "held_ref_of", "settled_direction_of"]
