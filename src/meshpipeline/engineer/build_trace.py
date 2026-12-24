# Responsibility: THE BUILD'S TRACE (UI brief item 4, the pipeline canvas): what one Opus run really did, kept small and
#   durable for the API - the part as the mesher read it, every build of the run in order (the mesher and its version,
#   its own steps with their times, the commands it took, what it made, the product's check and Opus's checklist on it,
#   Opus's review and why the next build was made) and which build was delivered.
# Owns: the trace's shape (trace_of, pure over the session's record) and where it is kept: build_trace.json in the
#   engineer's folder and jobs/<job>/build_trace.json in the object store (artifact_keys.build_trace_key), written after
#   every build and once more as the run ends (keep). A value the record does not hold is left out, never guessed.
# Boundaries: reads the session's record (s, t) and its scene file only; decides nothing and never costs a run anything
#   (keep never raises). The API's reader is application/build_graph.
# Collaborates with: engineer/session.py (the record), engines/fea_engineer.py (the run's end, the build's times),
#   engineer/ws_tools/build_trace_hook.py (before and after every build), engineer/ready_mesh.py (what is ready and what is
#   being built), application/build_graph.py and engineer/ws_tools/take_ready.py (the readers).
from __future__ import annotations

import functools
import json
import logging
import time
from collections.abc import Mapping
from pathlib import Path
from typing import Any

from meshpipeline.engineer import acceptance as ACC
from meshpipeline.engineer import asked_by as AB
from meshpipeline.engineer import ready_mesh as RM

logger = logging.getLogger(__name__)

#: the trace's file in the engineer's folder, and its name in the object store
TRACE_FILE = "build_trace.json"
#: bumped when the shape changes (the reader takes what it knows)
VERSION = 1
#: the measured numbers of a build the trace keeps (engineer/session._numbers' keys; worst elements are the spots)
NUMBERS = ("elements", "nodes", "kinds", "order", "size_mm", "parts", "quality", "growth", "volume", "gap_to_cad", "gap_to_cad_not_measured", "shape_faults", "air_without_cells",
           "under_floor", "floor", "worst_elements", "layer_groups")
#: the review's fields kept (engineer/session._run_checker's verdict)
REVIEW = ("summary", "broken", "notes", "by", "at")
#: the decision's fields kept (engineer/session._t_decide)
DECISION = ("action", "why", "after", "best", "build", "at", "status")
#: a measure whose name a user would not know -> what a row calls it (its own words stay in the check's name)
ROW_SAYS = {"min_quality": "worst shape"}
#: the measures whose bar is a name or a yes, not a size, a count or a share
NO_BAR = ("engine", "element_order")
#: the longest free text kept per field (an error's tail, a note)
TEXT_MAX = 600


def _text(v: Any) -> str:
    return str(v or "").strip()[:TEXT_MAX]


def _m(v: Any) -> Mapping[str, Any]:
    """A mapping, or an empty one in its place."""
    return v if isinstance(v, Mapping) else {}


def _present(d: Mapping[str, Any]) -> dict[str, Any]:
    """The mapping without empty values: absent is left out, never null."""
    return {k: v for k, v in d.items() if v not in (None, "", [], {})}


def held_to(line: Mapping[str, Any], got: Any, two: str = "") -> dict[str, Any]:
    """What a checklist line holds its number to and the number the mesh has, both as the user reads them ("asked 1.2 mm", "0.794 mm"),
    and what a row calls it (ROW_SAYS). `two`: its two numbers, where its place has two (acceptance.measured_two). A bar is "asked" only
    where the user gave it (engineer/asked_by); a line judged by eye, or by something that must not be there at all, holds none."""
    ln, what = dict(line), str(_m(line.get("measure")).get("what") or "")
    row = {"row": ROW_SAYS[what]} if what in ROW_SAYS else {}
    key = next((k for k in ("target", "at_most", "at_least", "equals") if ln.get(k)), "")
    bar = ln.get(key)
    if what in NO_BAR or any(isinstance(v, bool) or not isinstance(v, int | float) for v in (bar, got)):
        return row
    whose, number = str(ln.get("source") or ""), ACC.number_words(ln, bar)
    limit = key in ("at_most", "at_least")
    if not ACC.own_bar(ln) and (whose in AB.ASKED or (not whose and ln.get("kind") == "asked")):
        said = f"asked {ACC.bar_words(ln) if limit else number}"
    elif whose == AB.PLAN:
        said = f"planned {ACC.bar_words(ln) if limit else number}"
    else:
        said = f"limit {number}" if limit else f"aimed at {number}"
    return {**row, "bar": said, "built": ACC.number_words(ln, got, two)}


def cad_of(scene: Mapping[str, Any] | None) -> dict[str, Any]:
    """The part as the mesher read it (the engineer's scene.json): bodies, faces, edges, its box and diagonal in mm,
    the factor its file's unit took to mm, and how it was read. {} when there is no scene."""
    if not isinstance(scene, Mapping):
        return {}
    loaded = _m(scene.get("loaded"))
    out: dict[str, Any] = {}
    for key, src in (("bodies", "parts"), ("faces", "faces"), ("edges", "edges")):
        if isinstance(scene.get(src), list | dict):
            out[key] = len(scene[src])
    for key in ("box_mm", "diag_mm"):
        if scene.get(key) is not None:
            out[key] = scene[key]
    if isinstance(loaded.get("unit_to_mm"), int | float):
        out["unit_to_mm"] = float(loaded["unit_to_mm"])
    for key in ("bonded", "surface", "closed", "triangles", "faces_from", "solid_from_faces"):
        if loaded.get(key) not in (None, ""):
            out[key] = loaded[key]
    if isinstance(loaded.get("reader"), Mapping) and loaded["reader"].get("name"):
        out["reader"] = dict(loaded["reader"])
    return out


#: a flow mesh's own facts the trace keeps from the build's facts file (the routes' facts["cfd"]: the engine, the
#: patches it named, the far-field box, the wall's layer cover, an internal flow's openings and fluid)
CFD_FACTS = ("engine", "patches", "box_mm", "layer_coverage_pct", "layer_shares", "flow", "openings", "fluid", "layer_top_jump")


@functools.lru_cache(maxsize=64)
def _facts_file(path: str, mtime: float) -> dict[str, Any]:
    try:
        got = json.loads(Path(path).read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {}
    return got if isinstance(got, dict) else {}


def _flow_facts(rec: Mapping[str, Any]) -> dict[str, Any]:
    """{cfd, layers_built} from the build's facts file when it is a flow mesh's (read once per file); {} otherwise."""
    path = str(rec.get("facts_path") or "")
    try:
        facts = _facts_file(path, Path(path).stat().st_mtime) if path else {}
    except OSError:
        return {}
    cfd = _m(facts.get("cfd"))
    layers = _m(facts.get("layers"))
    return _present({"cfd": _present({k: cfd.get(k) for k in CFD_FACTS}) or None,
                     "layers_built": layers.get("all")})


def _build(bid: str, rec: Mapping[str, Any], lines: list[Mapping[str, Any]],
           review: Mapping[str, Any] | None) -> dict[str, Any]:
    numbers = _m(rec.get("numbers"))
    measured = _m(rec.get("measured"))
    verdicts, twos = _m(rec.get("verdicts")), _m(rec.get("measured_two"))
    checklist = []
    for ln in lines:
        lid = str(ln.get("id") or "")
        if not lid or (lid not in measured and lid not in verdicts):
            continue
        checklist.append(_present({"id": lid, "says": _text(ln.get("says")), "measured": measured.get(lid),
                                   **held_to(ln, measured.get(lid), str(twos.get(lid) or "")),
                                   "passed": verdicts.get(lid) if isinstance(verdicts.get(lid), bool) else None}))
    out = {
        "id": bid, "engine": _text(rec.get("engine")), "ok": bool(rec.get("ok")),
        "error": _text(rec.get("error")), "seconds": rec.get("seconds"),
        "started_at": rec.get("started_at"), "ended_at": rec.get("ended_at"),
        "tool": dict(rec["tool"]) if isinstance(rec.get("tool"), Mapping) else None,
        "steps": [dict(s) for s in rec.get("steps") or [] if isinstance(s, Mapping)],
        "elements": rec.get("elements") or None,
        "surface": dict(rec["surface"]) if isinstance(rec.get("surface"), Mapping) else None,
        # the mesher, its threads and the kept mesh's own seconds (engineer/mesher_speed's sample)
        "speed": dict(rec["speed"]) if isinstance(rec.get("speed"), Mapping) else None,
        "controls": [dict(c) for c in rec.get("controls") or [] if isinstance(c, Mapping)],
        "applied": [_present({"id": a.get("id"), "op": a.get("op"), "done": a.get("done"), "note": _text(a.get("note"))})
                    for a in rec.get("applied") or [] if isinstance(a, Mapping)],
        "notes": [_text(n) for n in rec.get("notes") or [] if _text(n)],
        "note": _text(rec.get("note")),
        "numbers": _present({k: numbers.get(k) for k in NUMBERS}),
        "final_check": [dict(m) for m in rec.get("final_check") or [] if isinstance(m, Mapping)],
        "checklist": checklist,
        "review": _present({k: (review or {}).get(k) for k in REVIEW}) if review else None,
        # what the user reads of a fix (contracts/fix_words), and where the build stopped (engineer/stopped)
        "fix": _m(rec.get("fix")), "stop": _m(rec.get("stop")), "inside": [dict(x) for x in rec.get("inside") or [] if isinstance(x, Mapping)],
        "not_kept": dict(rec["not_kept"]) if isinstance(rec.get("not_kept"), Mapping) else None,
        **_flow_facts(rec),
    }
    return _present(out)


def trace_of(s: Mapping[str, Any], t: Mapping[str, Any], *, job_id: str = "",
             scene: Mapping[str, Any] | None = None, done: bool = False) -> dict[str, Any]:
    """The trace of the run whose turn is `t` (the session's record `s`): its builds in the order they were made, the
    review of each, the decisions between them, and `delivered`: the build Opus chose in this run, never one an earlier run
    did. `done`: Opus's turn has ended. Neither says the run handed the mesh over: its job does (application/run_state). Pure."""
    builds = _m(s.get("builds"))
    lines = [ln for ln in t.get("lines") or [] if isinstance(ln, Mapping)]
    reviews = {str(c.get("build")): c for c in t.get("checks") or [] if isinstance(c, Mapping) and c.get("build")}
    rows = [_build(str(bid), builds[bid], lines, reviews.get(str(bid)))
            for bid in t.get("builds") or [] if isinstance(builds.get(bid), Mapping)]
    unreviewed = _m(t.get("unreviewed"))
    out = {
        "version": VERSION, "job_id": str(job_id or ""), "written_at": round(time.time(), 3), "done": bool(done),
        "cad": cad_of(scene), "builds": rows,
        "decisions": [_present({k: d.get(k) for k in DECISION}) for d in t.get("decisions") or []
                      if isinstance(d, Mapping)],
        "best": t.get("best"), "delivered": t.get("delivered"),
        "sendbacks": t.get("sendbacks") or None,
        "unreviewed": _present({k: _text(v) for k, v in unreviewed.items()}) if unreviewed else None,
        # while the run goes on: the meshes the user could have now, and the build running (engineer/ready_mesh)
        **({} if done else RM.state_of(s, t)), "taken": t.get("taken"),
        "choice_failed": t.get("choice_failed"),
        # (the mesh that goes out is chosen and only its report is still written: no other can be taken any more)
        "reporting": True if not done and t.get("phase") == "must_report" else None,
    }
    return _present(out)


def _scene(folder: Path) -> dict[str, Any] | None:
    try:
        got = json.loads((Path(folder) / "scene" / "scene.json").read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return None
    return got if isinstance(got, dict) else None


def write(folder: Path, trace: Mapping[str, Any], *, store: Any = None) -> bool:
    """The trace beside the engineer's record (folder/TRACE_FILE) and, with a job, in the object store. True when it
    reached the store. Never raises."""
    path = Path(folder) / TRACE_FILE
    try:
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(json.dumps(trace, default=str), encoding="utf-8")
    except OSError:
        logger.info("build trace: not written beside the record", exc_info=True)
        return False
    job = str(trace.get("job_id") or "")
    if not job:
        return False
    try:
        from meshpipeline.artifact_keys import build_trace_key
        if store is None:
            from meshpipeline.contracts.object_storage import get_object_store
            store = get_object_store()
        store.upload_file(local_path=path, object_key=build_trace_key(job), content_type="application/json")
        return True
    except Exception:  # noqa: BLE001 - the canvas shows less; the run goes on
        logger.info("build trace: not stored for job %s", job, exc_info=True)
        return False


def keep(session: Any, *, done: bool = False, store: Any = None) -> bool:
    """The session's run as a trace, written (write). Only for a run with a job, or a study worker's (`run_key`,
    artifact_keys.study_run). Never raises."""
    try:
        job = str(getattr(session, "job_id", "") or getattr(session, "run_key", "") or "")
        if not job:
            return False
        folder = Path(session.dir)
        trace = trace_of(session.s, session.t, job_id=job, scene=_scene(folder), done=done)
        return write(folder, trace, store=store)
    except Exception:  # noqa: BLE001
        logger.info("build trace: not kept", exc_info=True)
        return False


__all__ = ["DECISION", "NUMBERS", "REVIEW", "TRACE_FILE", "VERSION", "cad_of", "keep", "trace_of", "write"]
