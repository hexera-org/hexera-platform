# Responsibility: WHEN A MESH IS THE USER'S (own run, 22 Dec: twenty-seven minutes in, while the checks and the review went over
#   the mesh Opus had chosen, the chat said it was "delivered" and the user had nothing to download): Opus choosing a mesh is
#   not the run handing it over. The checks, the review and the upload come after, and a run can still refuse the mesh, fail, be
#   stopped or lose its machine.
# Owns: s["handover"] in the record - the mesh a run chose, that run's job, and the mesh the user had before - and the one
#   rule that turns it into "delivered" or takes it back (settle), by how the job stands in the build ledger.
# Boundaries: pure over the record it is handed; it reads no job (application/run_state does) and says nothing to anyone.
#   A turn no job of the part's builds follows (a study's worker, a lab run) hands its mesh over itself: nothing is kept here.
# Collaborates with: engineer/session.py (marks and settles), application/run_state.py, application/build_mesh.WITH_MESH.
from __future__ import annotations

from collections.abc import Mapping
from typing import Any

KEY = "handover"
#: how a chosen mesh stands (settle)
HANDED_OVER, WAITING, NOT_HANDED_OVER, UNKNOWN = "handed_over", "waiting", "not_handed_over", "unknown"
#: the ledger's status of a build whose job has not ended (application/build_ledger_record.status_of)
GOING = "building"


def pending(s: Mapping[str, Any]) -> dict[str, Any]:
    """The mesh a run chose and has not handed over, as far as this record knows: {job, build, before}; {} for none."""
    got = s.get(KEY)
    return dict(got) if isinstance(got, Mapping) and got.get("job") and got.get("build") else {}


def chose(s: dict[str, Any], build: str, job: str) -> None:
    """This run chose `build`. What the user had before is kept: a run that chooses twice (a check refused the first)
    still has the same mesh before it."""
    was = pending(s)
    before = was.get("before") if was.get("job") == job else had(s)
    s[KEY] = {"job": str(job), "build": str(build), "before": before}


def had(s: Mapping[str, Any]) -> str | None:
    """The mesh the user really has: the last one handed over; None for none."""
    was = pending(s)
    got = was.get("before") if was else s.get("delivered")
    return str(got) if got else None


def given(s: Mapping[str, Any]) -> list[str]:
    """Every mesh the user was handed, in order, each once: never one a run only chose."""
    was = pending(s)
    out = [t.get("delivered") for t in s.get("turns") or []
           if isinstance(t, Mapping) and not (was and t.get("job") == was["job"])]
    return list(dict.fromkeys(str(b) for b in [*out, had(s)] if b))


def _choice(t: Mapping[str, Any]) -> str:
    return str(t.get("delivered") or t.get("chose") or "")


def settle(s: dict[str, Any], status: str, *, cells: Any = None, number: Any = None) -> str:
    """The record made true by how the run's job stands: `status`, the build ledger's word for it ("" when it could not be
    read). Handed over: the chosen mesh is the delivered one (of two the run chose, the one with the delivered count
    `cells`), kept with its `number` in the Builds list. Still going: the delivered mesh is the one before. Ended with nothing: so for good, and the build says so.
    Not read: the record stays as it is. May run any number of times."""
    from meshpipeline.application.build_mesh import WITH_MESH
    was = pending(s)
    if not was:
        return ""
    if not status:
        return UNKNOWN
    mine = [t for t in s.get("turns") or [] if isinstance(t, dict) and t.get("job") == was["job"] and _choice(t)]
    if status in WITH_MESH:
        builds = s.get("builds") or {}
        chosen = [str(was["build"]), *(_choice(t) for t in reversed(mine))]
        bid = next((b for b in chosen if cells and (builds.get(b) or {}).get("elements") == cells), chosen[0])
        for t in mine:
            took = _choice(t)
            t["chose"], t["delivered"] = took, took if took == bid else None
        s["delivered"] = bid
        if number is not None and isinstance(builds.get(bid), dict):
            builds[bid]["number"] = int(number)
        s.pop(KEY)
        return HANDED_OVER
    s["delivered"] = was.get("before")
    for t in mine:
        t["chose"], t["delivered"] = _choice(t), None
    if status == GOING:
        return WAITING
    if isinstance((s.get("builds") or {}).get(was["build"]), dict):
        s["builds"][was["build"]]["not_handed_over"] = status
    s.pop(KEY)
    return NOT_HANDED_OVER


__all__ = ["GOING", "HANDED_OVER", "KEY", "NOT_HANDED_OVER", "UNKNOWN", "WAITING", "chose", "given", "had", "pending",
           "settle"]
