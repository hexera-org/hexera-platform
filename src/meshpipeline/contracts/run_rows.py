# Responsibility: THE RUN BOX'S FIVE STEPS ON THE SERVER: which step a run is in now, since when, and what the page's live line
#   says of it - read from the run's own event log by the page's own rule, so Opus and the page name the same step.
# Owns: the steps' names, which backend stage feeds which step, and the fold of a run's log into the step it is in (step_of).
# Boundaries: pure. The page's table is apps/console/public/static/js/core/run_rows.js and its rule render/stage.js (node,
#   _activate, attempt); tests/unit/contracts/test_run_rows.py holds the two tables equal. A step nothing said is not guessed.
# Collaborates with: events (the vocabulary), contracts/narration.STAGES (the mesher's steps in the user's words),
#   application/run_state.py (what Opus is told of a run).
from __future__ import annotations

import json
from collections.abc import Iterable, Mapping
from typing import Any

#: the steps in the order a run goes through them: (key, the title the page shows)
ROWS = (("repair", "Reading your part"), ("engine", "Choosing the engine"), ("design", "Designing the mesh"),
        ("build", "Creating the mesh"), ("review", "Reviewing the mesh"))
#: what the first step is called once the CAD is checked for a repair, and once something is repaired
CHECKS, REPAIRS = "Checking your CAD", "Repairing your CAD"
#: which step each backend stage feeds
STAGE_ROW = {"intake": "repair", "repair": "repair", "geometry_admission": "repair", "engine_select": "engine",
             "builder": "build", "executor": "review", "classifier": "review", "reviewer": "review", "outcome": "review"}
#: the builder designs, then builds: what it says before its mesher starts is the design
DESIGNS_IN = "builder"
#: the step the product's checks, the review and the packing are
REVIEW = "review"
_ORDER = [k for k, _ in ROWS]
_TITLE = dict(ROWS)
#: the narration kinds that are no live line: a chat line, the mark that a mesh is ready, and the wait for Opus
_NOT_LIVE = ("say", "ready", "wait", "goes_on")


def moves(e: Mapping[str, Any]) -> bool:
    """The run moved to another machine: a line no step of the run said (application/maintenance/cleanup.publish_job_note).
    Nothing runs until that machine is up, and the run starts over there. The page's rule is core/run_rows.js moves."""
    return e.get("type") == "note" and not e.get("stage")


def _starts_build(e: Mapping[str, Any]) -> bool:
    return e.get("type") == "meshing" or (e.get("type") == "narrate" and e.get("kind") == "machine")


def _first_title(e: Mapping[str, Any], was: str) -> str:
    """What the first step is called from this event on: reading the part, until a check or a repair of the CAD speaks (the
    page's rule: render/stage._repairRow, _repairTitle)."""
    if e.get("type") == "repair_progress":
        got = e.get("progress")
        got = got if isinstance(got, Mapping) else {}
        mends = bool(got.get("problem_total")) or got.get("stage") not in ("checking", "done", None)
        return REPAIRS if mends or was == REPAIRS else CHECKS
    return CHECKS if e.get("type") == "note" and e.get("stage") == "repair" and not was else was


def _parsed(events: Iterable[Any]) -> list[Mapping[str, Any]]:
    out = []
    for r in events or []:
        try:
            e = json.loads(r) if isinstance(r, str | bytes) else r
        except (TypeError, ValueError):
            continue
        if isinstance(e, Mapping) and e.get("type") and e.get("ts"):
            out.append(e)
    return out


def _live_line(e: Mapping[str, Any]) -> str:
    """What the page's live line says of this event; "" for one that is no live line."""
    from meshpipeline.contracts.narration import STAGES, UNKNOWN_STAGE
    kind = e.get("type")
    if kind == "narrate" and e.get("kind") not in _NOT_LIVE:
        # (a line that opens with "Still " is a sign of life, no work of its own: the page's own rule, render/stage.narrate)
        said = str(e.get("text") or "")
        return "" if said.startswith("Still ") else said
    if kind == "mesh_stage":
        return STAGES.get(str(e.get("key") or ""), UNKNOWN_STAGE)[1]
    if kind == "repair_progress":
        got = e.get("progress")
        return str(got.get("text") or "") if isinstance(got, Mapping) else ""
    return ""


def away_of(events: Iterable[Any]) -> dict[str, str]:
    """THE RUN WAITS FOR OPUS: {words, since}, from the line that says so until the one that says it goes on; {} when it does
    not. A new attempt, another machine and the run's end leave no wait behind."""
    away: dict[str, str] = {}
    for e in _parsed(events):
        kind = e.get("kind") if e["type"] == "narrate" else ""
        if kind == "wait":
            away = {"words": str(e.get("text") or ""), "since": away.get("since") or str(e["ts"])}
        elif kind == "goes_on" or e["type"] in ("attempt", "closing", "verdict") or moves(e):
            away = {}
    return away


def step_of(events: Iterable[Any]) -> dict[str, Any]:
    """The step a run is in by its log: {key, name, since (the event's own time), doing (the page's live line), attempt,
    begun_again_at, sent_back (the checks the last attempt did not pass), moved and moved_at (what was said as the run, already
    begun, moved to another machine), up_at (when that machine first spoke), waits (the same line while nothing runs yet)}, each
    only when the log says it. {} for a run that has said nothing. A new attempt, and a run picked up by another machine, start
    the later steps again; nothing else goes back."""
    now, since, doing, lane, waits = "", "", "", "", ""
    building = asked = named = opened = begun = False
    attempt: int | None = None
    again_at = moved = moved_at = up_at = first = ""
    failed: list[str] = []
    sent_back: list[str] = []

    def to(key: str, at: str) -> None:
        nonlocal now, since, doing, begun
        begun = True
        if key != now and (not now or _ORDER.index(key) > _ORDER.index(now)):
            now, since, doing = key, at, ""

    for e in _parsed(events):
        typ, at = str(e["type"]), str(e["ts"])
        said_by = str(e.get("stage") or "")
        if typ == "closing":
            continue
        first = _first_title(e, first)
        if waits and not moves(e):
            up_at, waits = at, ""
        if typ == "attempt":
            n = e.get("n")
            if isinstance(n, int) and not isinstance(n, bool):
                before = attempt if attempt is not None else (1 if building else None)
                if before is not None and n > before:
                    now = since = doing = ""
                    building, sent_back, failed = False, failed, []
                    again_at = at
                attempt = n
            lane = said_by or lane
            if now == "repair":
                # (the builder starts: the CAD check is over, and where no engine was named yet the choice of one begins)
                now = since = doing = ""
                if asked and not named:
                    to("engine", at)
            continue
        if moves(e):
            waits = str(e.get("text") or "")
            if begun:      # (a job no machine had begun yet only waits: there is nothing to start over)
                moved, moved_at = waits, at
            now = since = doing = lane = ""
            building = asked = named = opened = begun = False
            attempt, again_at, failed, sent_back = None, at, [], []
            continue
        lane = said_by or lane
        if typ == "check" and e.get("ok") is False:
            failed.append(str(e.get("detail") or e.get("statement") or ""))
        row = STAGE_ROW.get(lane) or now or "engine"
        if lane == DESIGNS_IN:
            opened = True
            building = building or _starts_build(e)
            named = named or typ == "meshing"
            row = "design" if typ == "receipt" or not building else "build"
        if row == "engine":
            asked = asked or not building
            named = named or typ == "note"
            if now in ("", "repair"):
                # (the CAD check comes first: an engine named before it is over is kept until its turn)
                row = "repair"
            elif now == "engine" and named and opened:
                row = "design"
        elif row == "design" and asked and not named:
            row = "engine"
        to(row, at)
        if (line := _live_line(e)) and row == now:
            doing = line
    out = {"key": now, "name": (first if now == "repair" else "") or _TITLE.get(now, ""), "since": since, "doing": doing, "attempt": attempt,
           "begun_again_at": again_at, "moved": moved, "moved_at": moved_at, "up_at": up_at, "waits": waits,
           "sent_back": [x for x in dict.fromkeys(sent_back) if x]}
    return {k: v for k, v in out.items() if v not in ("", None, [])}


__all__ = ["DESIGNS_IN", "REVIEW", "ROWS", "STAGE_ROW", "away_of", "moves", "step_of"]
