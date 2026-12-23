# Responsibility: THE BUILD LEDGER'S RULES FROM THE RECORD (workspace A1, spec F3): a build's status from its job, the job it
#   was made from, the study it belongs to, the flat facts (every setting Opus used plus every measured number), the five
#   steps with their seconds, Opus's own tries inside it and the one-line summary - all made by code from the record.
# Owns: the status words, the facts keys (application/build_ledger_data.FIELDS lists them for plots), the step names.
# Boundaries: pure functions of the rows and files they are handed. A key that was not measured is absent, never null or
#   0; a step the run did not time has seconds None. No word reading; nothing is decided here.
# Collaborates with: application/build_ledger_db.py (writes rows with these), engines/fea_engineer.keep_for_ledger (writes
#   ENGINEER_FILE), contracts/narration.STAGES and engines/fea_times (the run's step keys).
from __future__ import annotations

import math
from collections.abc import Iterable, Mapping, Sequence
from typing import Any

from meshpipeline.contracts.display_names import MESH_ENGINE_ALIASES, MESH_ENGINE_BUILDS
from meshpipeline.contracts.workspace import ENGINEER_FILE

#: the contract's status words (contracts/workspace.BuildStatus)
STATUS_WORDS = {"building": "Building", "passed": "Passed", "notes": "Delivered with notes",
                "concerns": "Delivered with concerns", "not_reviewed": "Delivered, not reviewed",
                "not_delivered": "Not delivered", "stopped": "Stopped"}
#: the review outcomes (final_result.review_outcome_of) of a mesh delivered that nobody reviewed, or whose review did not
#: finish: never "passed", with notes or without (the console's core/run_format.notReviewed reads the same two)
NOT_REVIEWED_OUTCOMES = ("delivered_not_reviewed", "review_inconclusive")
#: the review outcomes of a mesh delivered with something open - a check refused it or the review said FAIL, or a typed
#: ask was missed: never "passed", with notes or without (status "concerns", and its summary says which is open)
CONCERN_OUTCOMES = {"delivered_with_concerns": "a check or the review left points open",
                    "asks_not_met": "not everything asked for was met"}
#: the five steps of "Creating the mesh" (apps/console/public/static/js/core/run_format.BUILD_STEPS), in order; "Boundary layers" only on flow
STEP_NAMES = (("ready", "Getting the machine ready"), ("surface", "Meshing the surface"),
              ("volume", "Filling the volume"), ("layers", "Boundary layers"), ("improve", "Improving the elements"))
#: which step a narration kind is part of (the same table as apps/console/public/static/js/core/run_format.KIND_STEP)
KIND_STEP = {"machine": "ready", "read": "surface", "measure": "surface", "refine": "surface", "fill": "volume",
             "layer": "layers", "check": "improve", "export": "improve"}
#: the FEA run's own step keys (engines/fea_times.NAMES) that narration.STAGES does not name, by their step
_FEA_STEP = {"measuring": "surface", "planning": "surface", "quality_pass": "improve", "comparison": "volume",
             "refill": "volume", "delivering": "improve"}


# ------------------------------------------------------------------------------------------------------------ engine
def engine_words(engine: Any) -> str:
    """A build's engine as the user reads it - what it builds (contracts/display_names.MESH_ENGINE_BUILDS, the run box's
    own words) - from its key or a name a record kept for it ("hexcore", "snappyHexMesh"); "" for anything else, so an
    id never reaches a user. The console maps no key itself: it shows these words (wave 13 decision 9)."""
    k = str(engine or "").strip()
    if k in MESH_ENGINE_BUILDS:
        return MESH_ENGINE_BUILDS[k]
    low = k.lower()
    key = next((e for e, names in MESH_ENGINE_ALIASES.items() if low in (n.lower() for n in names)), "") if low else ""
    return MESH_ENGINE_BUILDS.get(key, "")


# ------------------------------------------------------------------------------------------------------------ status
def status_of(job_status: Any, final_result: Mapping | None) -> str:
    """The contract's status of a build from its job: building while it runs (or waits on a person), passed, passed
    with notes (reviewed, with non-deciding limits past their mark or held under the cells it needs), concerns (delivered with a check or the review left open, or a typed
    ask missed - never "passed with notes"), not reviewed (delivered, but nobody reviewed it or the review did not
    finish - nothing is shown as reviewed when it was not), not delivered, or stopped (the owner cancelled it)."""
    s = str(getattr(job_status, "value", job_status) or "")
    if s == "succeeded":
        fr = final_result if isinstance(final_result, Mapping) else {}
        from meshpipeline.application.final_result import review_outcome_of
        outcome = review_outcome_of(fr)
        if outcome in CONCERN_OUTCOMES:
            return "concerns"
        if outcome in NOT_REVIEWED_OUTCOMES or outcome not in ("passed", "passed_with_notes"):
            # no review outcome on record is no review: never "passed" (wave 6 decision 1)
            return "not_reviewed"
        # "notes" ONLY for a reviewed mesh whose non-deciding limits went past their mark (review_outcome_of says
        # passed_with_notes) or one held under the cells the part needs - never for a plain measured pass's caveat or a
        # lead line from Opus (wave 7 decision 1); summary_of names what is open
        return "notes" if outcome == "passed_with_notes" or _held(fr) else "passed"
    if s == "failed":
        return "not_delivered"
    if s == "cancelled":
        return "stopped"
    return "building"


def _held(fr: Mapping) -> bool:
    size = fr.get("mesh_size") if isinstance(fr.get("mesh_size"), Mapping) else {}
    return bool(size.get("held"))


def notes_of(final_result: Mapping | None) -> list[str]:
    """What a "Delivered with notes" build has open, plainly: each measured limit past its mark (the measured verdict's
    missed rows, by label), a surface that was wrapped, a mesh held under the cells the part needs."""
    fr = final_result if isinstance(final_result, Mapping) else {}
    from meshpipeline.application.final_result import MEASURED_VERDICT, OPUS_UNMET, WRAPPED_SURFACE
    out: list[str] = []
    for c in fr.get("requirement_caveats") or []:
        if not isinstance(c, Mapping):
            continue
        if c.get("kind") == MEASURED_VERDICT:
            out += [str(r["label"]).strip() for r in c.get("missed") or []
                    if isinstance(r, Mapping) and str(r.get("label") or "").strip()]
            out += [" ".join(str(x).split()).rstrip(".") for x in c.get(OPUS_UNMET) or []]
        elif c.get("kind") == WRAPPED_SURFACE:
            out.append("built on a wrapped surface")
    if _held(fr):
        size = fr["mesh_size"]
        need = count_words(size.get("needs_cells"))
        out.append(f"held under the {need} cells the part needs" if need else "held under the cells the part needs")
    return list(dict.fromkeys(out))


def parent_job_of(payload: Mapping | None, own_id: str = "") -> str | None:
    """The job this build was made from: a second look's rebuild (its dispute's of_job_id, mode "rebuild") or a change
    (application/change_request.changed_from) - the result screen's "changed from" rule. None for a first mesh."""
    p = payload if isinstance(payload, Mapping) else {}
    d = p.get("user_dispute")
    if isinstance(d, Mapping):
        if d.get("mode", "rebuild") != "rebuild":
            return None
        of = d.get("of_job_id")
        return str(of) if isinstance(of, str) and of and of != str(own_id) else None
    from meshpipeline.application.change_request import changed_from
    of = changed_from(dict(p), str(own_id))
    return str(of) if of else None


def study_of(payload: Mapping | None) -> dict[str, Any]:
    """The study a build is a point of, from its dispatch payload's `study` stamp ({id, round, worker_mode, build}; {}
    for none). Package 04 stamps it; `build` is the number it reserved (reserve_build) for this job."""
    p = payload if isinstance(payload, Mapping) else {}
    st = p.get("study")
    if not isinstance(st, Mapping) or not st.get("id"):
        return {}
    out: dict[str, Any] = {"id": str(st["id"])[:64]}
    for k in ("round", "build"):
        if isinstance(st.get(k), int) and not isinstance(st.get(k), bool):
            out[k] = int(st[k])
    if st.get("worker_mode") in ("as_set", "fix", "free"):
        out["worker_mode"] = str(st["worker_mode"])
    return out


# ------------------------------------------------------------------------------------------------------------- facts
def num(v: Any) -> float | int | None:
    """A measured number, or None for anything that is not one (a bool, NaN, infinity, a word)."""
    if isinstance(v, bool) or not isinstance(v, (int, float)):
        return None
    if isinstance(v, float) and not math.isfinite(v):
        return None
    return v


def _put(out: dict, key: str, v: Any) -> None:
    n = num(v)
    if n is not None:
        out[key] = n


def _all_place(where: Any) -> bool:
    places = where if isinstance(where, list) else [where]
    return any(isinstance(w, str) and w.strip().lower() == "all" for w in places)


def settings_of(controls: Sequence[Mapping] | None) -> dict[str, Any]:
    """Every setting Opus used, flat, for plots: the base size (a size on 'all'), growth, layers (count, first layer,
    their growth and total height), the count aimed at, the element kind and order, the volume mesher, and how many
    local sizes there were. A later command on the same thing wins, as in the mesher."""
    out: dict[str, Any] = {}
    local = 0
    for c in controls or ():
        if not isinstance(c, Mapping):
            continue
        op = str(c.get("op") or "")
        if op == "size":
            if _all_place(c.get("where")):
                _put(out, "base_size_mm", c.get("size_mm"))
            else:
                local += 1
        elif op in ("graded_size", "expression_size"):
            local += 1
        elif op == "growth":
            _put(out, "growth", c.get("rate"))
        elif op == "layers":
            _put(out, "layers", c.get("count"))
            _put(out, "first_layer_mm", c.get("first_mm"))
            _put(out, "layer_growth", c.get("growth"))
            _put(out, "layer_total_mm", c.get("total_mm"))
        elif op == "count_target":
            _put(out, "count_target", c.get("count") if c.get("count") is not None else c.get("elements"))
        elif op == "elements":
            if isinstance(c.get("kind"), str) and c["kind"]:
                out["element_kind"] = str(c["kind"])
            _put(out, "element_order", c.get("order"))
        elif op == "volume_mesher" and isinstance(c.get("algorithm"), str):
            out["volume_mesher"] = str(c["algorithm"])
    if local:
        out["local_sizes"] = local
    return out


def measured_of(numbers: Mapping | None, summary: Mapping | None = None) -> dict[str, Any]:
    """The measured numbers of the delivered build, flat: cells, nodes, worst shape and how many are under the floor,
    the inverted ones, the sizes everywhere (min / median / max), the largest growth, the layers built and their cover,
    the y+ estimate's range, the fewest elements across a wall. Absent when not measured."""
    n = numbers if isinstance(numbers, Mapping) else {}
    s = summary if isinstance(summary, Mapping) else {}
    out: dict[str, Any] = {}
    _put(out, "cells", n.get("elements") if n.get("elements") is not None else s.get("elements"))
    _put(out, "nodes", n.get("nodes") if n.get("nodes") is not None else s.get("nodes"))
    q = n.get("quality") if isinstance(n.get("quality"), Mapping) else (
        s.get("quality") if isinstance(s.get("quality"), Mapping) else {})
    _put(out, "worst_shape", q.get("min"))
    _put(out, "inverted", q.get("inverted"))
    _put(out, "under_floor", n.get("under_floor") if n.get("under_floor") is not None else q.get("under_limit"))
    size = n.get("size_mm") if isinstance(n.get("size_mm"), Mapping) else (
        s.get("size_everywhere_mm") if isinstance(s.get("size_everywhere_mm"), Mapping) else {})
    _put(out, "size_min_mm", size.get("min"))
    _put(out, "size_median_mm", size.get("median"))
    _put(out, "size_max_mm", size.get("max"))
    g = n.get("growth") if isinstance(n.get("growth"), Mapping) else {}
    _put(out, "growth_max", g.get("max"))
    gap = n.get("gap_to_cad") if isinstance(n.get("gap_to_cad"), Mapping) else {}
    _put(out, "cad_gap_max_mm", gap.get("max_mm"))
    lay = s.get("layers") if isinstance(s.get("layers"), Mapping) else {}
    _put(out, "layers_built", lay.get("all"))
    cfd = s.get("cfd") if isinstance(s.get("cfd"), Mapping) else {}
    for src, key in (("coverage_pct", "layer_cover_pct"), ("layer_cover_pct", "layer_cover_pct"),
                     ("y_plus_max", "y_plus_est_max"), ("y_plus_min", "y_plus_est_min"),
                     ("first_layer_mm", "first_layer_built_mm")):
        if key not in out:
            _put(out, key, cfd.get(src))
    walls = s.get("through_wall")
    if isinstance(walls, list):
        across = [num(w.get("min") if w.get("min") is not None else w.get("cells")) for w in walls
                  if isinstance(w, Mapping)]
        across = [a for a in across if a is not None]
        if across:
            out["cells_across_min"] = min(across)
    elif isinstance(walls, Mapping):
        # {"min": ...}, or a tetrahedral FEA mesh's own form: each thin face's count (engineer/gmsh_facts.through_wall)
        across = [num(walls["min"])] if "min" in walls else [num(v) for v in walls.values()]
        across = [a for a in across if a is not None]
        if across:
            out["cells_across_min"] = min(across)
    return out


def facts_of(*, engineer: Mapping | None = None, final_result: Mapping | None = None,
             quality: Mapping | None = None, seconds: float | None = None) -> dict[str, Any]:
    """THE FLAT RECORD FOR PLOTS (F3): every setting Opus used (the engineer's commands) plus the measured numbers -
    the engineer's own numbers of the delivered build first, then the run's record (the delivered cells, the mesh's
    declared quality, the distance to the CAD), then the build time. A key that was not measured is absent."""
    e = engineer if isinstance(engineer, Mapping) else {}
    fr = final_result if isinstance(final_result, Mapping) else {}
    q = quality if isinstance(quality, Mapping) else {}
    out: dict[str, Any] = {}
    out.update(settings_of(e.get("controls")))
    out.update(measured_of(e.get("numbers"), e.get("summary")))
    out.update(speed_of(e.get("speed")))
    size = fr.get("mesh_size") if isinstance(fr.get("mesh_size"), Mapping) else {}
    if "cells" not in out:
        _put(out, "cells", size.get("cells"))
    for src in ("max_non_ortho", "max_skewness"):
        _put(out, src, q.get(src))
    if "cells" not in out:
        _put(out, "cells", q.get("cells"))
    cf = fr.get("cad_fidelity") if isinstance(fr.get("cad_fidelity"), Mapping) else {}
    for src in ("mesh_to_cad_max_mm", "max_mm", "distance_max_mm"):
        if "cad_gap_max_mm" not in out:
            _put(out, "cad_gap_max_mm", cf.get(src))
    if num(seconds) is not None and seconds >= 0:
        out["seconds"] = round(float(seconds), 1)
    return out


def speed_of(speed: Mapping | None) -> dict[str, Any]:
    """THE BUILD'S SPEED SAMPLE, flat, for the ledger: the volume mesher that really
    ran, the threads it ran on, the mesh's seconds and the whole build's. Absent when the build logged none."""
    sp = speed if isinstance(speed, Mapping) else {}
    out: dict[str, Any] = {}
    if isinstance(sp.get("mesher"), str) and sp["mesher"]:
        out["volume_mesher"] = str(sp["mesher"])
    _put(out, "mesh_threads", sp.get("threads"))
    _put(out, "mesh_seconds", sp.get("mesh_seconds"))
    _put(out, "build_seconds", sp.get("build_seconds"))
    return out


def clean_facts(facts: Mapping | None) -> dict[str, Any]:
    """Facts as the ledger keeps them: a number or a word per key; None, NaN and the like left out (never null)."""
    out: dict[str, Any] = {}
    for k, v in (facts or {}).items():
        if isinstance(v, str) and v:
            out[str(k)] = v
        elif num(v) is not None:
            out[str(k)] = v
    return out


# ------------------------------------------------------------------------------------------------------------- steps
def _step_of(key: str) -> str:
    from meshpipeline.contracts.narration import STAGES
    if key in _FEA_STEP:
        return _FEA_STEP[key]
    kind = (STAGES.get(key) or ("", ""))[0]
    return KIND_STEP.get(kind, "")


def steps_of(stages: Sequence[Mapping] | None, *, flow: bool = False, reused: Iterable[str] = ()) -> list[dict]:
    """The five steps of "Creating the mesh" with their seconds, summed from the run's own step times ([{key, seconds}],
    engines/fea_times). A step the run did not time has seconds None (never 0); "Boundary layers" is listed only on a
    flow mesh; a step a build took from an earlier one is "reused"."""
    total: dict[str, float] = {}
    for st in stages or ():
        if not isinstance(st, Mapping):
            continue
        step = _step_of(str(st.get("key") or ""))
        sec = num(st.get("seconds"))
        if step and sec is not None and sec >= 0:
            total[step] = total.get(step, 0.0) + float(sec)
    again = set(reused)
    out = []
    for key, name in STEP_NAMES:
        if key == "layers" and not flow:
            continue
        out.append({"name": name, "seconds": round(total[key], 1) if key in total else None,
                    "reused": key in again})
    return out


def tries_of(engineer: Mapping | None) -> list[dict]:
    """Opus's own tries inside this build ("Opus tried 3, kept the 2nd"): each try's id, whether it is the one kept,
    and why it was not kept when the record says."""
    e = engineer if isinstance(engineer, Mapping) else {}
    kept = str(e.get("delivered") or "")
    out = []
    for t in e.get("tries") or ():
        if not isinstance(t, Mapping) or not t.get("id"):
            continue
        tid = str(t["id"])
        why = str(t.get("why") or "")
        if not why and tid == kept:
            why = "kept"
        out.append({"id": tid, "kept": tid == kept, "why": why[:200]})
    return out


# ----------------------------------------------------------------------------------------------------------- summary
def count_words(n: Any) -> str:
    """A count as the cards say it: 3.4 M, 820 k, 9,412."""
    v = num(n)
    if v is None:
        return ""
    if v >= 1_000_000:
        return f"{v / 1_000_000:.1f} M"
    if v >= 10_000:
        return f"{v / 1000:.0f} k"
    return f"{int(round(v)):,}"


def summary_of(status: str, facts: Mapping, final_result: Mapping | None = None) -> str:
    """One line from the record, written by code: "Passed at 3.4 M cells; worst shape 0.23." / "Not delivered: <the
    run's own reason>." Never a number that is not in the record."""
    fr = final_result if isinstance(final_result, Mapping) else {}
    if status == "not_delivered":
        # (Opus's own words, where it said why there is no mesh)
        said = " ".join(str(x) for x in fr.get("lead") or []) if fr.get("lead_by") == "mesh_engineer" else ""
        why = " ".join(str(fr.get("failure_detail") or said).split())
        return ("Not delivered: " + why[:240]) if why else "Not delivered."
    if status == "stopped":
        return "Stopped before it finished."
    if status == "building":
        return ""
    line = "Delivered" if status in ("not_reviewed", "concerns") else STATUS_WORDS.get(status, status)
    cells = count_words(facts.get("cells"))
    if cells:
        line += f" at {cells} cells"
    if num(facts.get("worst_shape")) is not None:
        line += f"; worst shape {float(facts['worst_shape']):.2f}"
    if status == "concerns":
        from meshpipeline.application.final_result import review_outcome_of
        open_ = CONCERN_OUTCOMES.get(str(review_outcome_of(fr) or ""), "")
        return line + (f"; {open_}." if open_ else "; with concerns.")
    if status == "notes":
        open_ = notes_of(fr)
        return line + (f"; open: {', '.join(open_)}." if open_ else ".")
    return line + ("; not reviewed." if status == "not_reviewed" else ".")


__all__ = ["CONCERN_OUTCOMES", "ENGINEER_FILE", "NOT_REVIEWED_OUTCOMES", "STATUS_WORDS", "STEP_NAMES", "clean_facts", "count_words", "engine_words", "facts_of", "speed_of",
           "measured_of", "notes_of", "num", "parent_job_of", "settings_of", "status_of", "steps_of", "study_of",
           "summary_of", "tries_of"]
