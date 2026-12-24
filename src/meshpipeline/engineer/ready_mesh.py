# Responsibility: THE MESHES THAT ARE READY WHILE A RUN GOES ON: which builds of this run the user could be given now, what
#   the running build is trying, and the one mark that says the user takes a ready one.
# Owns: what "ready" means (ready), the run as Opus and the page are told it (state_of, words), the take mark in the object
#   store (ask, taken: written once, the first wins), and where it is kept (artifact_keys.take_ready_key).
# Boundaries: it decides nothing. Opus reads the user's words and calls the tool (engineer/ws_tools/take_ready); Opus also
#   decides which mesh goes out and writes the report (engineer/session). Nothing here starts a run.
# Collaborates with: engineer/build_trace.py (the run's trace carries `ready` and `building`), engineer/session.py,
#   contracts/build_stop.py (stops the running build), application/engineer_chat.py (the talk during a run).
from __future__ import annotations

import json
import tempfile
import time
from collections.abc import Mapping
from pathlib import Path
from typing import Any

#: the mark a final check's row carries when it is said, never a reason to hold the mesh back (engines/fea_engineer)
SAID_ONLY = "said_only"
#: ... and the mark of one that says the mesh is not joined as the CAD is (engines/shell_loose): it is told before anything else of
#: the mesh, and a mesh of the run without it goes out first
NOT_JOINED = "not_joined"
#: the run box's one line while a mesh is ready and the run goes on; "improving" is followed by Opus's own reason
LINES = {"checking": "A mesh is ready to use. Opus is checking it",
         "improving": "A mesh is ready to use. Opus is improving it",
         "chosen": "Opus chose the mesh it hands over",
         "taken": "Finishing the mesh you chose",
         "taken_away": "You took the mesh that was ready",
         "stopped": "You stopped the run. The mesh that was ready is being handed over"}
#: the take mark's `why` when the user pressed Stop (application/job_cancel.stop_job)
BY_STOP = "stop"
#: ... and when they pressed "Use this mesh" on the page (application/take_mesh)
BY_BUTTON = "button"


def _m(v: Any) -> Mapping[str, Any]:
    return v if isinstance(v, Mapping) else {}


def ready(rec: Mapping[str, Any] | None) -> bool:
    """Whether a build's mesh could go to the user now: it made a mesh, the product's final check ran on it, and nothing
    that check holds a mesh back for was found (an inverted element, a fatal fault). What it only says - elements past the
    shape limit - and a checklist line off its bar do not count: they are told with the mesh."""
    rec = _m(rec)
    if not rec.get("ok") or not rec.get("mesh_path") or "final_check" not in rec:
        return False
    return not any(not _m(m).get(SAID_ONLY) for m in rec.get("final_check") or [])


def ready_ids(s: Mapping[str, Any], t: Mapping[str, Any]) -> list[str]:
    """This turn's ready builds, in the order they were made."""
    builds = _m(s.get("builds"))
    return [str(b) for b in t.get("builds") or [] if ready(builds.get(b))]


def not_joined(rec: Mapping[str, Any] | None) -> str:
    """What of a build's mesh is not joined as the CAD is, in the sentences the user reads; "" for a joined one."""
    return " ".join(str(_m(m).get("words")) for m in _m(rec).get("final_check") or [] if _m(m).get(NOT_JOINED))


def goes_out(s: Mapping[str, Any], t: Mapping[str, Any]) -> str | None:
    """Of this turn's ready builds the one to hand over: the newest that is joined as the CAD is, else the newest; None without one."""
    ids, builds = ready_ids(s, t), _m(s.get("builds"))
    return next((b for b in reversed(ids) if not not_joined(builds.get(b))), ids[-1] if ids else None)


def not_measured(rec: Mapping[str, Any], lines: list[Mapping[str, Any]]) -> list[str]:
    """The checklist lines nothing measured or judged on this build: neither met nor missed."""
    met, missed = lines_of(rec, lines)
    known = {*met, *(m["says"] for m in missed)}
    return [w for w in (str(ln.get("says") or ln.get("id") or "") for ln in lines) if w and w not in known]


def lines_of(rec: Mapping[str, Any], lines: list[Mapping[str, Any]]) -> tuple[list[str], list[dict[str, Any]]]:
    """(the checklist lines the build meets, those it does not with what was measured), by the review's verdict when there
    is one, else by the numbers. A line nothing measured or judged is in neither."""
    from meshpipeline.engineer import acceptance as ACC
    from meshpipeline.engineer import asked_by as AB
    met: list[str] = []
    missed: list[dict[str, Any]] = []
    measured, verdicts = _m(rec.get("measured")), _m(rec.get("verdicts"))
    for ln in lines:
        lid, got = str(ln.get("id") or ""), measured.get(str(ln.get("id") or ""))
        ok = verdicts.get(lid)
        if not isinstance(ok, bool):
            ok = ACC.within(dict(ln), got) if got is not None else None
        if ok is True:
            met.append(str(ln.get("says") or lid))
        elif ok is False:
            by = ln.get("source")
            told = AB.row(by if by in AB.SOURCES else AB.PRODUCT, what=str(ln.get("says") or lid).rstrip(". "),
                          asked="" if ACC.own_bar(dict(ln)) else ACC.bar_words(dict(ln)),
                          built=ACC.number_words(dict(ln), got, str(_m(rec.get("measured_two")).get(lid) or "")))
            missed.append({"says": str(ln.get("says") or lid), "measured": got, "said": AB.miss_words(told),
                           **({"your_own_target": "nobody asked for it"} if ACC.own_target(dict(ln)) else
                              {"chosen_by_you": "in your plan, not something the user asked for"} if ln.get("source") == AB.PLAN else {}),
                           **{k: ln[k] for k in ("target", "at_most", "at_least", "equals") if ln.get(k) is not None}})
    return met, missed


def row_of(bid: str, rec: Mapping[str, Any], lines: list[Mapping[str, Any]]) -> dict[str, Any]:
    """One ready build as Opus weighs it."""
    from meshpipeline.engineer import acceptance as ACC
    from meshpipeline.engineer import asked_by as AB
    met, missed = lines_of(rec, lines)
    # (what the user is told of: all but Opus's own targets. What the plan alone set is told too when nobody measured it, and
    # never counted as asked)
    told = [ln for ln in lines if not ACC.own_target(dict(ln))]
    due = [ln for ln in told if ln.get("source") != AB.PLAN]
    n = _m(rec.get("numbers"))
    said = [m for m in rec.get("final_check") or [] if _m(m).get(SAID_ONLY)]
    review = _m(rec.get("review"))
    return {k: v for k, v in {
        "build": bid, "elements": rec.get("elements"), "engine": rec.get("engine"), "seconds": rec.get("seconds"),
        # (a place the product's check found is no line of the list, and "everything" is never said over it)
        "meets": met, "misses": missed, "meets_everything_asked": bool(lines) and len(lines_of(rec, due)[0]) == len(due) \
            and all(m.get("holds") or m.get("not_judged") for m in said),
        "not_measured": not_measured(rec, told), "said_with_it": said, "quality": n.get("quality"), "size_mm": n.get("size_mm"),
        "worst_elements": list(n.get("worst_elements") or [])[:2],
        "gap_to_cad": n.get("gap_to_cad"), "review": review.get("summary"), "review_found_broken": review.get("broken"),
    }.items() if v not in (None, "", [], {})}


def building_of(s: Mapping[str, Any], t: Mapping[str, Any], bid: str) -> dict[str, Any]:
    """The build starting now: what it tries, why, and what Opus expects of it - Opus's own words from its decision."""
    builds = _m(s.get("builds"))
    before = next((_m(builds.get(b)) for b in reversed(t.get("builds") or [])), {})
    had = {json.dumps({k: v for k, v in c.items() if k != "id"}, sort_keys=True, default=str)
           for c in before.get("controls") or []}
    new = [c for c in s.get("controls") or []
           if json.dumps({k: v for k, v in c.items() if k != "id"}, sort_keys=True, default=str) not in had]
    decided: dict[str, Any] = next((d for d in reversed(t.get("decisions") or []) if d.get("action") == "rebuild"), {}) if before else {}
    return {k: v for k, v in {
        "build": bid, "started_at": round(time.time(), 3), "engine": s.get("engine"), "why": t.get("rebuild_why"),
        "what_is_off_now": decided.get("how_far_off"), "expected_gain": decided.get("likely_gain"),
        "expected_time": decided.get("build_time"),
        "changed_commands": [{k: v for k, v in c.items() if k not in ("id", "sources", "code")} for c in new] if before
        else [], "last_build_took_s": before.get("seconds")}.items() if v not in (None, "", [], {})}


def state_of(s: Mapping[str, Any], t: Mapping[str, Any]) -> dict[str, Any]:
    """{ready: [row_of ...], building: building_of} of a run going on (`building` only while one is)."""
    lines = [ln for ln in t.get("lines") or [] if isinstance(ln, Mapping)]
    builds = _m(s.get("builds"))
    return {"ready": [row_of(b, builds[b], lines) for b in ready_ids(s, t)],
            **({"building": dict(t["building"])} if t.get("building") else {})}


# ------------------------------------------------------------------------------------------------------ the take mark
def _store(store: Any) -> Any:
    from meshpipeline.engineer import record as REC
    return REC._store(store)


def _key(job_id: str) -> str:
    from meshpipeline.artifact_keys import take_ready_key
    return take_ready_key(str(job_id))


def ask(job_id: str, *, build: str = "", words: str = "", why: str = "", store: Any = None) -> dict[str, Any]:
    """THE USER TAKES A READY MESH of the run `job_id`: written once, and the mark in force handed back (an earlier one when
    it was already asked). Raises when it cannot be stored: nothing was asked then."""
    from meshpipeline.engineer import record as REC
    store, key = _store(store), _key(job_id)
    with tempfile.TemporaryDirectory() as tmp:
        body = Path(tmp) / "take.json"
        body.write_text(json.dumps({"job": str(job_id), "build": str(build or ""), "words": str(words or ""),
                                    "why": str(why or ""), "at": round(time.time(), 3)}), encoding="utf-8")
        first = REC._create(store, body, key)
    return {**dict(REC._get_json(store, key) or {}), "first": first}


def taken(job_id: str, *, store: Any = None) -> dict[str, Any] | None:
    """The mark on this run, None when the user has taken nothing. Raises when the store cannot be read."""
    from meshpipeline.engineer import record as REC
    store, key = _store(store), _key(job_id)
    if not job_id or not store.exists(object_key=key):
        return None
    got = REC._get_json(store, key)
    return got if isinstance(got, dict) else None


def take_back(job_id: str, *, store: Any = None) -> None:
    """The mark is gone: the mesh they took failed the last check, and the next ready one can be taken (session._choice_failed)."""
    _store(store).delete_object(object_key=_key(job_id))


__all__ = ["BY_BUTTON", "BY_STOP", "LINES", "NOT_JOINED", "SAID_ONLY", "ask", "building_of", "goes_out", "lines_of", "not_joined", "ready", "ready_ids", "row_of", "state_of",
           "take_back", "taken"]
