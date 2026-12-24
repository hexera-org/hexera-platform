# Responsibility: THE BUILD GRAPH (UI brief item 4, the pipeline canvas): what one build really did, as stages in the
#   order they ran - CAD in, check, repair, surface mesh, volume mesh, quality, Opus's review and each fix round, export -
#   each with its tool and version, status, times on the one server clock, inputs, checks with pass counts, outputs,
#   the mesher's own sub-steps with times, log lines and pictures; the wires between them; and, for a family or a study,
#   every stage's "N of M finished" over its meshes.
# Owns: the graph's shape (NODE_FIELDS), which record each part of it comes from, and the fold of a run's live events
#   into its running stage. A stage that did not run is not a node; a value no record holds is left out, never guessed.
# Boundaries: pure over the records it is handed (graph_of, family_of); the async readers (aload, afamily) only fetch
#   them: the build ledger's row, the run's trace (engineer/build_trace, in the object store), the run's event log (the
#   run box's own events: live while it runs), the part's geometry check (scout.json), the job's repair section and its
#   files. Nothing is measured here.
# Collaborates with: api/v1/workspace/builds.py and studies.py (the endpoints), engineer/build_trace.py (the trace),
#   contracts/narration.STAGES (which step a mesher stage is part of), application/build_ledger_record.STEP_NAMES.
from __future__ import annotations

import json
import logging
from collections.abc import Iterable, Mapping, Sequence
from datetime import UTC, datetime
from typing import Any

from meshpipeline.contracts import run_rows as RR

logger = logging.getLogger(__name__)

#: every field a node may carry; a field with no data is absent
NODE_FIELDS = ("id", "kind", "label", "status", "build", "tool", "started_at", "ended_at", "seconds", "skipped",
               "inputs", "checks", "outputs", "steps", "log", "pictures", "review", "decision", "delivered", "kept",
               "finished", "detail", "views", "went_through")
#: the node statuses (TRIED: a fix that did not work in a run that went on - it is told in its words, never in red)
DONE, RUNNING, FAILED, SKIPPED, WAITING, TRIED = "done", "running", "failed", "skipped", "waiting", "tried"
#: the stage labels, short and plain (the canvas's node titles)
LABELS = {"cad": "CAD in", "check": "Check", "repair": "Repair", "surface": "Surface mesh", "volume": "Volume mesh",
          "quality": "Quality", "review": "Opus review", "fix": "Fix", "change": "Change", "export": "Export", "far_field": "Far field",
          "layers": "Layers"}
#: a narration kind (contracts/narration.KINDS) whose mesher stages belong to the surface node; every other kind's
#: stages are the volume node's (filling, layers, improving, curving, writing the mesher's own file)
SURFACE_KINDS = ("machine", "read", "measure", "refine")
#: the ledger's step keys (application/build_ledger_record.STEP_NAMES) that belong to the surface node
SURFACE_STEPS = ("ready", "surface")
#: which node a mesher command (the engineer's control `op`) is an input of; an op not named is the volume node's
OP_STAGE = {"size": "surface", "graded_size": "surface", "expression_size": "surface", "auto_refinement": "surface",
            "small_features": "surface", "mesh_faces_as_one": "surface", "count_target": "surface",
            "growth": "surface", "exports": "export", "group": "export",
            # a flow mesh's far-field box and its boundary layers are nodes of their own when the build set them
            "domain": "far_field", "flow": "far_field", "ground": "far_field", "layers": "layers"}
#: the mesher steps (contracts/narration.STAGES keys) of those two nodes: the far-field box's starting cells (snappy's
#: background mesh) and the layer pass
FAR_FIELD_STEPS = ("background",)
LAYER_STEPS = ("layers",)
#: the event types the graph reads from a run's log (events/)
EVENT_TYPES = ("meshing", "meshed", "mesh_stage", "narrate", "repair_progress", "verdict")
#: a control's fields that are bookkeeping, not a value
_CONTROL_META = ("id", "op", "sources", "note", "warnings", "code")


# ------------------------------------------------------------------------------------------------------------ clock
def _m(v: Any) -> Mapping[str, Any]:
    """A mapping, or an empty one in its place."""
    return v if isinstance(v, Mapping) else {}


def _iso(v: Any) -> str | None:
    """A time on the server's clock as ISO 8601 UTC: from epoch seconds, a datetime or an ISO string; None when none."""
    if v is None or v == "":
        return None
    try:
        if isinstance(v, int | float) and not isinstance(v, bool):
            return datetime.fromtimestamp(float(v), tz=UTC).isoformat()
        if isinstance(v, datetime):
            return (v if v.tzinfo else v.replace(tzinfo=UTC)).astimezone(UTC).isoformat()
        return datetime.fromisoformat(str(v).replace("Z", "+00:00")).astimezone(UTC).isoformat()
    except (ValueError, OSError, OverflowError):
        return None


def _epoch(v: Any) -> float | None:
    iso = _iso(v)
    return datetime.fromisoformat(iso).timestamp() if iso else None


def _span(start: Any, end: Any) -> dict[str, Any]:
    """started_at, ended_at and seconds, each only when known."""
    a, b = _epoch(start), _epoch(end)
    out: dict[str, Any] = {}
    if a is not None:
        out["started_at"] = _iso(a)
    if b is not None:
        out["ended_at"] = _iso(b)
    if a is not None and b is not None and b >= a:
        out["seconds"] = round(b - a, 1)
    return out


def _node(**fields: Any) -> dict[str, Any]:
    return {k: fields[k] for k in NODE_FIELDS if k in fields and fields[k] not in (None, "", [], {})}


def _num(v: Any) -> bool:
    return isinstance(v, int | float) and not isinstance(v, bool)


# ------------------------------------------------------------------------------------------------------- the events
def parse_events(raw: Iterable[Any]) -> list[dict[str, Any]]:
    """A run's log (JSON strings or dicts) as the events the graph reads, in order, each with its `ts`."""
    out = []
    for r in raw or []:
        try:
            e = json.loads(r) if isinstance(r, str | bytes) else r
        except (TypeError, ValueError):
            continue
        if isinstance(e, Mapping) and (e.get("type") in EVENT_TYPES or RR.moves(e)) and _iso(e.get("ts")):
            out.append(dict(e))
    return out


def mesher_runs(events: Sequence[Mapping[str, Any]]) -> list[dict[str, Any]]:
    """Each mesher run in the log (a `meshing` event to its `meshed`), in order: its start and end, its count, and the
    stages it reported with their times (a stage ends where the next begins; the last where the run ended). A run
    with no `meshed` yet is running; one that was lost with its machine is no build, and is left out. The n-th run is the
    run's n-th build."""
    from meshpipeline.contracts.narration import STAGES
    runs: list[dict[str, Any]] = []
    cur: dict[str, Any] | None = None
    for e in events:
        t = e.get("type")
        if t == "meshing":
            cur = {"start": e["ts"], "steps": [], "running": True}
            runs.append(cur)
        elif RR.moves(e):
            if cur is not None:
                runs.remove(cur)
            cur = None
        elif cur is None:
            continue
        elif t == "mesh_stage" and e.get("key"):
            if cur["steps"] and cur["steps"][-1]["key"] == e["key"]:
                continue
            if cur["steps"]:
                cur["steps"][-1].setdefault("end", e["ts"])
            cur["steps"].append({"key": str(e["key"]), "start": e["ts"]})
        elif t == "narrate" and _num(e.get("n")) and cur["steps"]:
            kind = STAGES.get(cur["steps"][-1]["key"], ("", ""))[0]
            if e.get("kind") == kind:
                cur["steps"][-1]["n"] = int(e["n"])
                if e.get("unit"):
                    cur["steps"][-1]["unit"] = str(e["unit"])
        elif t == "meshed":
            cur.update(end=e["ts"], running=False)
            if _num(e.get("cells")):
                cur["elements"] = int(e["cells"])
            if cur["steps"]:
                cur["steps"][-1].setdefault("end", e["ts"])
            cur = None
    return runs


def after_mesh(events: Sequence[Mapping[str, Any]]) -> list[dict[str, Any]]:
    """What the run does with the mesh it finished last, before the user has it - writing its files, its measures, its 3D
    view, packing (the stages contracts/narration.STAGES calls `export`, said after the newest `meshed`): each with its
    times and its count, as mesher_runs keeps a mesher's. A mesher that starts again drops them: that mesh is not the
    one the user gets."""
    from meshpipeline.contracts.narration import STAGES
    rows: list[dict[str, Any]] = []
    after = False
    for e in events:
        t = e.get("type")
        if t in ("meshing", "meshed") or RR.moves(e):
            rows, after = [], t == "meshed"
        elif after and t == "mesh_stage" and STAGES.get(str(e.get("key") or ""), ("",))[0] == "export":
            if rows:
                rows[-1].setdefault("end", e["ts"])
            rows.append({"key": str(e["key"]), "start": e["ts"]})
        elif rows and t == "narrate" and e.get("kind") == "export" and _num(e.get("n")):
            rows[-1].update({"n": int(e["n"]), **({"of": int(e["of"])} if _num(e.get("of")) else {}),
                             **({"unit": str(e["unit"])} if e.get("unit") else {})})
    return rows


def _log(events: Sequence[Mapping[str, Any]], start: Any, end: Any) -> list[dict[str, Any]]:
    """The run box's own lines (narrate) said between start and end (end None: to now)."""
    a, b = _epoch(start), _epoch(end)
    if a is None:
        return []
    out = []
    for e in events:
        if e.get("type") != "narrate" or not e.get("text"):
            continue
        at = _epoch(e.get("ts"))
        if at is None or at < a or (b is not None and at > b):
            continue
        out.append({"at": _iso(at), "text": str(e["text"])})
    return out


# -------------------------------------------------------------------------------------------------------- the stages
def _steps(rows: Iterable[Mapping[str, Any]], *, running: bool = False) -> list[dict[str, Any]]:
    """Mesher steps as the graph says them: key, its plain words (contracts/narration.STAGES), times, the count."""
    from meshpipeline.contracts.narration import STAGES
    rows = [r for r in rows or [] if isinstance(r, Mapping) and r.get("key")]
    out = []
    for i, r in enumerate(rows):
        key = str(r["key"])
        last = i == len(rows) - 1
        s: dict[str, Any] = {"key": key}
        if key in STAGES:
            s["label"] = STAGES[key][1]
        s.update(_span(r.get("start"), r.get("end")))
        s["status"] = RUNNING if running and last and not r.get("end") else DONE
        if _num(r.get("n")):
            s["n"] = int(r["n"])
            if r.get("unit"):
                s["unit"] = str(r["unit"])
            if _num(r.get("of")):
                s["of"] = int(r["of"])
        if _num(r.get("mesher_s")):
            s["mesher_seconds"] = float(r["mesher_s"])      # the mesher's own measured time for it
        out.append(s)
    return out


def _split_steps(steps: list[dict[str, Any]]) -> tuple[list[dict[str, Any]], list[dict[str, Any]]]:
    """(the surface node's steps, the volume node's), by each stage's narration kind."""
    from meshpipeline.contracts.narration import STAGES
    surf = [s for s in steps if STAGES.get(s["key"], ("",))[0] in SURFACE_KINDS]
    vol = [s for s in steps if s not in surf]
    return surf, vol


def _ledger_steps(build: Mapping[str, Any]) -> tuple[list[dict[str, Any]], list[dict[str, Any]]]:
    """The ledger's step rows ({name, seconds, reused}) split as the surface's and the volume's: what an older run or a
    study build kept when it has no trace and no log."""
    from meshpipeline.application.build_ledger_record import STEP_NAMES
    key_of = {name: key for key, name in STEP_NAMES}
    surf: list[dict[str, Any]] = []
    vol: list[dict[str, Any]] = []
    for s in build.get("steps") or []:
        if not isinstance(s, Mapping) or not s.get("name"):
            continue
        row: dict[str, Any] = {"key": key_of.get(str(s["name"]), ""), "label": str(s["name"]), "status": DONE}
        if not row["key"]:
            del row["key"]
        if _num(s.get("seconds")):
            row["seconds"] = round(float(s["seconds"]), 1)
        if s.get("reused"):
            row["reused"] = True
        (surf if key_of.get(str(s["name"])) in SURFACE_STEPS else vol).append(row)
    return surf, vol


def _inputs(controls: Iterable[Mapping[str, Any]], stage: str) -> list[dict[str, Any]]:
    """A build's commands that are inputs of `stage` (OP_STAGE), each {key: its op, id, value: its own fields}."""
    out = []
    for c in controls or []:
        if not isinstance(c, Mapping) or not c.get("op"):
            continue
        if OP_STAGE.get(str(c["op"]), "volume") != stage:
            continue
        value = {k: v for k, v in c.items() if k not in _CONTROL_META}
        out.append({k: v for k, v in (("key", str(c["op"])), ("id", c.get("id")), ("value", value)) if v})
    return out


def _changed(prev: list[Mapping[str, Any]], now: list[Mapping[str, Any]]) -> list[dict[str, Any]]:
    """The commands of a fix round that the build before it did not have (a new or changed command), as inputs."""
    def sig(c: Mapping[str, Any]) -> str:
        return json.dumps({k: v for k, v in c.items() if k not in ("id", "sources", "note", "warnings")},
                          sort_keys=True, default=str)
    before = {sig(c) for c in prev or [] if isinstance(c, Mapping)}
    out = []
    for c in now or []:
        if isinstance(c, Mapping) and c.get("op") and sig(c) not in before:
            out.append({k: v for k, v in (("key", str(c["op"])), ("id", c.get("id")),
                                          ("value", {k: v for k, v in c.items() if k not in _CONTROL_META})) if v})
    return out


def _check(name: str, passed: bool | None, **extra: Any) -> dict[str, Any]:
    """One check with its pass count (a single build: 1 or 0 of 1; never counted when not judged)."""
    out: dict[str, Any] = {"name": name}
    out.update({k: v for k, v in extra.items() if v is not None and v != ""})
    if isinstance(passed, bool):
        out.update(result="passed" if passed else "failed", passed=1 if passed else 0, of=1)
    else:
        out["result"] = "not_judged"
    return out


def _mesh_checks(row: Mapping[str, Any]) -> list[dict[str, Any]]:
    """A build's checks from its trace row: Opus's checklist (measured, and the review's verdict) and the product's
    final check (each miss a failed check)."""
    out = [_check(str(c.get("says") or c.get("id")), c.get("passed"), id=c.get("id"), value=c.get("measured"),
                  by="opus") for c in row.get("checklist") or [] if isinstance(c, Mapping)]
    for m in row.get("final_check") or []:
        if isinstance(m, Mapping) and m.get("what"):
            out.append(_check(str(m["what"]), None if m.get("not_judged") else False, value=m.get("measured"),
                              by="product"))
    if row.get("ok") and not row.get("final_check") and not row.get("ledger_only"):
        # (the trace keeps a build's final check only when it caught something: none on a built mesh is a pass)
        out.append(_check("Product check", True, by="product"))
    return out


def _mesh_outputs(row: Mapping[str, Any], *, surface: bool) -> list[dict[str, Any]]:
    numbers = _m(row.get("numbers"))
    out: list[dict[str, Any]] = []
    if surface:
        for k, v in (row.get("surface") or {}).items():
            if _num(v):
                out.append({"key": f"surface_{k}", "value": v})
        return out
    if _num(row.get("elements")):
        out.append({"key": "elements", "value": int(row["elements"])})
    for k in ("nodes", "order"):
        if _num(numbers.get(k)):
            out.append({"key": k, "value": numbers[k]})
    if isinstance(numbers.get("kinds"), Mapping):
        out.append({"key": "kinds", "value": dict(numbers["kinds"])})
    if isinstance(numbers.get("size_mm"), Mapping) and numbers["size_mm"]:
        out.append({"key": "size_mm", "value": dict(numbers["size_mm"])})
    return out


def _quality_outputs(row: Mapping[str, Any]) -> list[dict[str, Any]]:
    numbers = _m(row.get("numbers"))
    out: list[dict[str, Any]] = []
    for k in ("quality", "growth", "gap_to_cad"):
        if isinstance(numbers.get(k), Mapping) and numbers[k]:
            out.append({"key": k, "value": dict(numbers[k])})
    for k in ("under_floor", "floor"):
        if _num(numbers.get(k)):
            out.append({"key": k, "value": numbers[k]})
    spots = [dict(w) for w in numbers.get("worst_elements") or [] if isinstance(w, Mapping)]
    if spots:
        out.append({"key": "worst_elements", "value": spots})
    return out


def _steps_status(steps: Sequence[Mapping[str, Any]], status: str | None, running: bool) -> str | None:
    """A node cut from the mesher's run: its own steps' state while the build runs (a step not reached yet: waiting),
    the build's when it ended."""
    if not running:
        return status
    if not steps:
        return WAITING
    return RUNNING if any(st.get("status") == RUNNING for st in steps) else DONE


def _status_of(row: Mapping[str, Any], running: bool) -> str | None:
    if running:
        return RUNNING
    if "ok" in row and row["ok"] is None:
        return None                 # not recorded: no status, never a guess
    return DONE if row.get("ok", True) else FAILED


def _stage_of(key: str) -> str:
    """The node a mesher step belongs to."""
    from meshpipeline.contracts.narration import STAGES
    if key in FAR_FIELD_STEPS:
        return "far_field"
    if key in LAYER_STEPS:
        return "layers"
    return "surface" if STAGES.get(key, ("",))[0] in SURFACE_KINDS else "volume"


def _reached(b: Mapping[str, Any]) -> tuple[set[str], str | None]:
    """(the stages a build that stopped had finished, the one it stopped in), from its own steps in the order they ran:
    a stage with no step was not reached. Its steps not kept: nothing is known but that it stopped, told at the volume."""
    raw = b["row"].get("steps") or (b["run"] or {}).get("steps") or []
    at = [_stage_of(str(r["key"])) for r in raw if isinstance(r, Mapping) and r.get("key")]
    return (set(at) - {at[-1]}, at[-1]) if at else (set(), None)


def _missed(row: Mapping[str, Any]) -> bool:
    """Something of this build's was found wrong: it stopped, or a line of its checks was missed (its checklist, the final
    check, what the review calls broken)."""
    return (row.get("ok", True) is False or bool(_m(row.get("review")).get("broken"))
            or any(isinstance(c, Mapping) and c.get("passed") is False for c in row.get("checklist") or [])
            or any(isinstance(c, Mapping) and c.get("what") and not c.get("not_judged") for c in row.get("final_check") or []))


#: what the run's first build is called where the builds are listed by name
FIRST = "First mesh"


def _later_names(builds: Sequence[Mapping[str, Any]]) -> list[str]:
    """What each build is called: "" for the first, "Fix n" for one made after a build with something wrong (_missed), and
    "Change n" for one made after a mesh with nothing wrong: the user, or Opus, wanted something else of it."""
    names, n = [""], {"fix": 0, "change": 0}
    for before in builds[:-1]:
        kind = "fix" if _missed(before["row"]) else "change"
        n[kind] += 1
        names.append(f"{LABELS[kind]} {n[kind]}")
    return names


def names_of(rows: Sequence[Mapping[str, Any]]) -> list[str]:
    """The same names for a run's builds in the order they were made (their trace rows), the first one's said too."""
    return [name or FIRST for name in _later_names([{"row": r} for r in rows])] if rows else []


def _follow_the_run(nodes: list[dict[str, Any]], builds: Sequence[Mapping[str, Any]], *, live: bool, handed_over: bool) -> None:
    """THE MARK OF A STEP FOLLOWS THE BUILD THAT GOT THROUGH IT (in place). The step nodes are the first build's; when that
    one stopped and a later one made its mesh, the step is done (`went_through` names the first that did, and the step says
    so: a build after that one changed a mesh that was there, and got through nothing). A step is failed only where the run
    itself ended. While the run goes on, a step no build has got through yet waits. For its picture (build_graph_detail.
    views, which takes both off again): `seen_in`, the builds that finished the step, and `stopped_in`, the one that stopped in it."""
    through = next((b for b in builds if b["row"].get("ok") and not b["running"]), None)
    first = builds[0]
    if first["row"].get("ok", True) is False and not first["running"]:
        stages = [n for n in nodes if n["id"] in ("surface", "far_field", "volume", "layers", "quality")]
        done, at = _reached(first)
        at = at or "volume"
        broke = next((n for n in stages if n["id"] == at), None)
        if first["row"].get("error") and broke is not None:
            broke.setdefault("log", []).append({"text": str(first["row"]["error"])})
        if through is not None:
            fix = _later_names(builds)[builds.index(through)]
            for n in stages:
                n["status"] = DONE
                n["went_through"] = through["row"].get("id")
                n["seen_in"] = [*([first["row"].get("id")] if n["id"] in done else []), through["row"].get("id")]
            if broke is not None:
                broke.setdefault("log", []).append({"text": f"The first try stopped here. {fix} went through it."})
        else:
            last = builds[-1]
            stopped = last["row"].get("ok", True) is False and not last["running"]
            if stopped:
                done, at = _reached(last)
                known = at is not None
                at = at or "volume"
            else:
                known, last = True, first
            for n in stages:
                n["seen_in"] = [last["row"].get("id")] if n["id"] in done else []
                if n["id"] == at:
                    n["stopped_in"] = last["row"].get("id")
                if n["id"] in done:
                    n["status"] = DONE
                elif live or n["id"] != at:
                    n["status"] = WAITING if known or live else None
                else:
                    n["status"] = FAILED if stopped else None
                if n["status"] is None:
                    del n["status"]
    fixes = [n for n in nodes if n["kind"] == "fix"]
    for n in fixes:
        if n.get("status") == FAILED and (live or handed_over or n is not fixes[-1]):
            n["status"] = TRIED


# ------------------------------------------------------------------------------------------------------- the nodes
def _cad_node(trace: Mapping[str, Any], check: Mapping[str, Any]) -> dict[str, Any] | None:
    cad = _m(trace.get("cad"))
    facts = _m(check.get("facts"))
    if not cad and not facts:
        return None
    inputs = []
    name = facts.get("upload_name") or facts.get("file_name")
    if name:
        inputs.append({"key": "file", "value": str(name)})
    outputs = [{"key": k, "value": cad[k]} for k in ("bodies", "faces", "edges", "box_mm", "diag_mm", "unit_to_mm",
                                                       "bonded", "surface", "triangles", "faces_from") if k in cad]
    if _num(facts.get("scale_to_m")):
        outputs.append({"key": "scale_to_m", "value": float(facts["scale_to_m"])})
    if isinstance(facts.get("unit_assumed"), bool):
        outputs.append({"key": "unit_assumed", "value": facts["unit_assumed"]})
    tool = dict(cad["reader"]) if isinstance(cad.get("reader"), Mapping) else None
    return _node(id="cad", kind="cad", label=LABELS["cad"], status=DONE, tool=tool, inputs=inputs, outputs=outputs)


def _check_node(check: Mapping[str, Any]) -> dict[str, Any] | None:
    facts = _m(check.get("facts"))
    v = _m(facts.get("validity"))
    if not v:
        return None
    from meshpipeline.application.fea_check import check_said
    own, clean, said = check_said(facts)
    checks = []
    for sev in ("reasons", "warnings", "notes"):
        for f in v.get(sev) or []:
            if isinstance(f, Mapping) and f.get("code") and f["code"] not in own:
                checks.append({"name": str(f.get("message") or f["code"]), "code": str(f["code"]),
                               "severity": {"reasons": "error", "warnings": "warning", "notes": "info"}[sev],
                               **({"count": int(f["count"])} if _num(f.get("count")) else {}),
                               **({"places": list(f["places"])} if f.get("places") else {})})
    outputs = []
    if clean is not None:
        outputs.append({"key": "clean", "value": clean})
    if isinstance(v.get("complete"), bool):
        outputs.append({"key": "complete", "value": v["complete"]})
    if isinstance(v.get("measured"), Mapping) and v["measured"]:
        outputs.append({"key": "measured", "value": dict(v["measured"])})
    log = [{"text": said}] if said else []
    tool = {"name": "clean check", **({"version": str(v["version"])} if v.get("version") else {})}
    seconds = round(float(v["seconds"]), 1) if _num(v.get("seconds")) else None
    status = FAILED if v.get("kind") == "check_failed" else DONE
    return _node(id="check", kind="check", label=LABELS["check"], status=status, tool=tool, seconds=seconds,
                 checks=checks, outputs=outputs, log=log)


def _repair_node(repair: Mapping[str, Any] | None, events: Sequence[Mapping[str, Any]],
                 check_node: Mapping[str, Any] | None) -> dict[str, Any] | None:
    prog = [e for e in events if e.get("type") == "repair_progress" and isinstance(e.get("progress"), Mapping)]
    if not repair and not prog:
        return None
    r = dict(repair or {})
    found = sum(int(c.get("count") or 1) for c in (check_node or {}).get("checks") or [] if c.get("severity") == "error")
    if r.get("skipped_by_request") or r.get("choice") == "off":
        skipped: dict[str, Any] = {"why": str(r.get("summary") or "repair off"), "by": "request"}
        if check_node is not None:
            skipped["check_errors"] = found
        return _node(id="repair", kind="repair", label=LABELS["repair"], status=SKIPPED, skipped=skipped)
    steps, last = [], None
    for e in prog:
        stage = str(e["progress"].get("stage") or "")
        if not stage or (last is not None and last["key"] == stage):
            continue
        if last is not None:
            last["end"] = e["ts"]
        last = {"key": stage, "start": e["ts"]}
        steps.append(last)
    done = bool(r.get("ran")) or (last is not None and last["key"] == "done")
    if last is not None and done:
        last.setdefault("end", last["start"])
    status = WAITING if r.get("waiting_for_review") else DONE if done else RUNNING
    outputs = []
    for k in ("outcome", "counts", "max_change_mm", "allowed_change_mm", "volume_ratio", "size_ratio", "applied",
              "meshes_with_hexera", "changes"):
        if r.get(k) not in (None, "", [], {}):
            outputs.append({"key": k, "value": r[k]})
    checks = []
    for p in r.get("problems") or []:
        if isinstance(p, Mapping):
            checks.append({"name": str(p.get("type_text") or p.get("type") or "problem"),
                           **({"result": str(p["status"])} if p.get("status") else {})})
    if r.get("check"):
        checks.append({"name": str(r["check"])})
    tool = {"name": "CAD repair", "version": str(r["engine"])} if r.get("engine") else None
    seconds = round(float(r["seconds"]), 1) if _num(r.get("seconds")) else None
    log = [{"at": _iso(e["ts"]), "text": str(e["progress"]["text"])} for e in prog if e["progress"].get("text")]
    if r.get("summary"):
        log.append({"text": str(r["summary"])})
    # (its times from its own progress events, on the run's clock; its own measured seconds when it said none)
    span = {**({"seconds": seconds} if seconds is not None else {}),
            **(_span(steps[0]["start"], steps[-1].get("end")) if steps else {})}
    return _node(id="repair", kind="repair", label=LABELS["repair"], status=status, tool=tool, **span,
                 steps=_steps(steps, running=not done),
                 outputs=outputs, checks=checks, log=log)


def _build_rows(trace: Mapping[str, Any], runs: list[dict[str, Any]], *, live: bool) -> list[dict[str, Any]]:
    """The run's builds, each its trace row (when kept) beside its mesher run from the log (when there), in order: a
    build the log has and the trace not yet is the one running now - only while the build is live. A finished run's
    complete trace is the whole list (a mesher run past it in the log is an earlier attempt's, not a build of this
    one)."""
    rows = [dict(r) for r in trace.get("builds") or [] if isinstance(r, Mapping)]
    n = len(rows) if trace.get("done") else max(len(rows), len(runs))
    out = []
    for i in range(n):
        row = rows[i] if i < len(rows) else {}
        run = runs[i] if i < len(runs) else None
        running = live and row.get("ok") is None and run is not None and run.get("running", False)
        if not row and run is not None and not running:
            # (no trace row: the log's own word - `meshed` with a count is a mesh, with none no mesh; a run the log
            # never closed has no status)
            row = {"ok": None if run.get("running") else _num(run.get("elements"))}
        out.append({"row": row, "run": run, "running": running})
    return out


def _mesh_nodes(trace: Mapping[str, Any], events: Sequence[Mapping[str, Any]], build: Mapping[str, Any],
                outputs: list[Mapping[str, Any]] | None) -> list[dict[str, Any]]:
    """Surface, volume and quality of the run's first build, Opus's review of it, each later build as a fix round, and
    the export of the delivered one."""
    from meshpipeline.application.build_mesh import WITH_MESH
    handed_over = str(build.get("status") or "") in WITH_MESH
    runs = mesher_runs(events)
    builds = _build_rows(trace, runs, live=str(build.get("status") or "") == "building")
    if not builds and build.get("steps"):
        # an older run or a study build: no trace and no log, only the ledger's timed steps (one build, as it ended)
        # (a delivered build's stages all finished; which stage an undelivered one stopped at is not recorded, so its
        # nodes carry no status)
        builds = [{"row": {"ok": True if handed_over else None, "ledger_only": True},
                   "run": None, "running": False}]
    delivered = trace.get("delivered")
    decisions = [d for d in trace.get("decisions") or [] if isinstance(d, Mapping)]
    nodes: list[dict[str, Any]] = []
    prev_controls: list[Mapping[str, Any]] = []
    names = _later_names(builds)
    for i, b in enumerate(builds):
        row, run, running = b["row"], b["run"], b["running"]
        bid = row.get("id")
        start = row.get("started_at") or (run or {}).get("start")
        end = row.get("ended_at") or (run or {}).get("end")
        raw = row.get("steps") or (run or {}).get("steps") or []
        steps = _steps(raw, running=running)
        status = _status_of(row, running)
        tool = dict(row["tool"]) if isinstance(row.get("tool"), Mapping) else None
        decision = next((d for d in decisions if d.get("after") == bid), None)
        review = row.get("review") if isinstance(row.get("review"), Mapping) else None
        checks = _mesh_checks(row)
        # (the mesh Opus chose is the delivered one only once the job has handed it over: not while it is checked, nor
        # when the run ended without it)
        is_delivered = bool(bid) and bid == delivered and handed_over
        if is_delivered:
            checks = _ledger_checks(build) + [c for c in checks if c["name"] not in
                                              {x["name"] for x in _ledger_checks(build)}]
        elements: Any = row.get("elements") or (run or {}).get("elements")
        kept = None if not row.get("not_kept") else False
        log = _log(events, start, end)
        # what the run said between this build's end and the next build's start is Opus's review and decision of it
        nxt = builds[i + 1] if i + 1 < len(builds) else None
        nxt_start = ((nxt["row"].get("started_at") or (nxt["run"] or {}).get("start")) if nxt else None)
        # (after the last build: up to Opus's decision on it, never the delivery's own lines)
        stop = nxt_start or (decision or {}).get("at")
        after = _log(events, end, stop) if end and stop and not running else []
        if i == 0:
            if not steps and len(builds) == 1:
                # (no steps of its own: the ledger's timed steps are this job's, and with one build they are its)
                surf, vol = _ledger_steps(build)
            else:
                surf, vol = _split_steps(steps)
            controls = row.get("controls") or []
            # (the surface node runs from the build's start - the machine and the part read come first - to its last
            # surface step; the volume node from its first step to the build's end)
            s_end = surf[-1].get("ended_at") if surf else None
            v_start = vol[0].get("started_at") if vol else None
            s_stop = s_end or (end if not vol else v_start)
            nodes.append(_node(id="surface", kind="surface", label=LABELS["surface"], build=bid,
                               status=status if not vol or not running else DONE, tool=tool,
                               **_span(start, s_stop), inputs=_inputs(controls, "surface"),
                               steps=surf, outputs=_mesh_outputs(row, surface=True), log=_log(events, start, s_stop)))
            vol_outputs = _mesh_outputs(row, surface=False) or (
                [{"key": "elements", "value": int(elements)}] if _num(elements) else [])
            far = [st for st in vol if st["key"] in FAR_FIELD_STEPS]
            lay = [st for st in vol if st["key"] in LAYER_STEPS]
            vol = [st for st in vol if st["key"] not in FAR_FIELD_STEPS + LAYER_STEPS]
            far_in = _inputs(controls, "far_field")
            if far or far_in:
                nodes.append(_node(id="far_field", kind="far_field", label=LABELS["far_field"], build=bid,
                                   status=_steps_status(far, status, running), tool=tool,
                                   **(_span(far[0].get("started_at"), far[-1].get("ended_at")) if far else {}),
                                   inputs=far_in, steps=far))
                v_start = v_start if not far else (vol[0].get("started_at") if vol else v_start)
            if vol or not running:
                # (the layer pass runs after the fill: while it runs the fill is done)
                v_status = DONE if running and lay and _steps_status(lay, status, running) != WAITING else status
                nodes.append(_node(id="volume", kind="volume", label=LABELS["volume"], build=bid, status=v_status,
                                   tool=tool, **_span(v_start, end), inputs=_inputs(controls, "volume"),
                                   steps=vol, outputs=vol_outputs, log=_log(events, v_start or s_stop, end)))
            lay_in = _inputs(controls, "layers")
            if lay or lay_in:
                groups = (row.get("numbers") or {}).get("layer_groups")
                nodes.append(_node(id="layers", kind="layers", label=LABELS["layers"], build=bid,
                                   status=_steps_status(lay, status, running), tool=tool,
                                   **(_span(lay[0].get("started_at"), lay[-1].get("ended_at")) if lay else {}),
                                   inputs=lay_in, steps=lay,
                                   outputs=[{"key": "layer_groups", "value": groups}] if groups and not running
                                   else []))
            if not running and (checks or _quality_outputs(row)):
                pics = _pictures(build) if is_delivered else []
                nodes.append(_node(id="quality", kind="quality", label=LABELS["quality"], build=bid,
                                   status=DONE if status != FAILED else FAILED, checks=checks,
                                   outputs=_quality_outputs(row), pictures=pics, delivered=is_delivered or None))
            if review or decision:
                nodes.append(_node(id="review", kind="review", label=LABELS["review"], build=bid, status=DONE,
                                   tool={"name": "Opus"}, review=_review(review, row),
                                   decision=_decision(decision), log=after,
                                   ended_at=_iso((review or {}).get("at") or (decision or {}).get("at"))))
            prev_controls = list(controls)
        else:
            controls = row.get("controls") or []
            fix_out = _mesh_outputs(row, surface=False) or (
                [{"key": "elements", "value": int(elements)}] if _num(elements) else [])
            nodes.append(_node(id=f"fix:{bid or i + 1}", kind="fix", label=names[i], build=bid,
                               status=status, tool=tool, **_span(start, end), inputs=_changed(prev_controls, controls),
                               steps=steps, checks=[] if running else checks,
                               outputs=fix_out + ([] if running else _quality_outputs(row)),
                               review=_review(review, row), decision=_decision(decision), log=log + after,
                               pictures=_pictures(build) if is_delivered else [],
                               delivered=is_delivered or None, kept=kept))
            prev_controls = list(controls)
            if row.get("error") and status == FAILED:
                nodes[-1].setdefault("log", []).append({"text": str(row["error"])})
    live = str(build.get("status") or "") == "building"
    if builds:
        _follow_the_run(nodes, builds, live=live, handed_over=handed_over)
    handing = after_mesh(events)
    if handing and not live:
        handing[-1].setdefault("end", build.get("ended_at"))
    spent = {"steps": _steps(handing, running=live),
             **_span(handing[0]["start"], handing[-1].get("end"))} if handing else {}
    if not outputs and handing and live:
        # the mesh is made and on its way to the user: the step at work, minutes long on a large mesh
        nodes.append(_node(id="export", kind="export", label=LABELS["export"], status=RUNNING, **spent))
    if outputs:
        rows = [{"key": str(o.get("kind") or ""), "label": str(o.get("label") or ""),
                 **({"bytes": int(o["bytes"])} if _num(o.get("bytes")) else {}),
                 **({"url": str(o["url"])} if o.get("url") else {})} for o in outputs]
        controls = next((b["row"].get("controls") for b in builds if b["row"].get("id") == delivered), None) or []
        nodes.append(_node(id="export", kind="export", label=LABELS["export"], status=DONE, build=delivered,
                           inputs=_inputs(controls, "export"), outputs=rows, **spent))
    return nodes


def _review(review: Mapping[str, Any] | None, row: Mapping[str, Any]) -> dict[str, Any] | None:
    if not review and not row.get("checklist"):
        return None
    lines = [c for c in row.get("checklist") or [] if isinstance(c.get("passed"), bool)]
    out = {k: review[k] for k in ("summary", "broken", "notes", "by") if review and review.get(k)}
    if lines:
        out["passed"] = sum(1 for c in lines if c["passed"])
        out["of"] = len(lines)
    if review and review.get("at"):
        out["at"] = _iso(review["at"])
    return out or None


def _decision(d: Mapping[str, Any] | None) -> dict[str, Any] | None:
    if not d:
        return None
    out = {k: d[k] for k in ("action", "why", "build", "status") if d.get(k)}
    if d.get("at"):
        out["at"] = _iso(d["at"])
    return out or None


def _ledger_checks(build: Mapping[str, Any]) -> list[dict[str, Any]]:
    """The part's own limits on this build (the ledger's checks): each with its pass count."""
    out = []
    for c in build.get("checks") or []:
        if not isinstance(c, Mapping) or not c.get("name"):
            continue
        res = c.get("result")
        out.append(_check(str(c["name"]), True if res == "passed" else False if res == "failed" else None,
                          field=c.get("field"), op=c.get("op"), limit=c.get("limit"), value=c.get("value"),
                          by="limits"))
    return out


def _pictures(build: Mapping[str, Any]) -> list[dict[str, Any]]:
    return [{k: p[k] for k in ("url", "caption") if p.get(k)} for p in build.get("pictures") or []
            if isinstance(p, Mapping) and p.get("url")]


def edges_of(nodes: Sequence[Mapping[str, Any]]) -> list[dict[str, Any]]:
    """The wires: which node's output feeds which node's input, from the nodes that are there (a skipped repair passes
    the part on as it was; each fix round takes the round before it; the delivered build feeds the export)."""
    ids = [str(n["id"]) for n in nodes]
    by = {str(n["id"]): n for n in nodes}
    out: list[dict[str, Any]] = []

    def wire(a: str, out_key: str, b: str, in_key: str, kind: str = "") -> None:
        if a in by and b in by:
            out.append({"from": a, "out": out_key, "to": b, "in": in_key, **({"kind": kind} if kind else {})})
    part_from = "cad"
    wire("cad", "part", "check", "part")
    if "repair" in by:
        wire("check", "findings", "repair", "findings")
        if by["repair"].get("status") != SKIPPED:
            wire("cad", "part", "repair", "part")
            part_from = "repair"
    wire(part_from, "part", "surface", "part")
    wire("surface", "surface", "volume", "surface")
    wire("far_field", "domain", "volume", "domain")
    if "layers" in by:
        wire("volume", "mesh", "layers", "mesh")
        wire("layers", "mesh", "quality", "mesh")
    else:
        wire("volume", "mesh", "quality", "mesh")
    wire("quality", "checks", "review", "checks")
    fixes = [i for i in ids if i == "fix" or i.startswith("fix:")]
    prev = "review" if "review" in by else "volume"
    for f in fixes:
        wire(prev, "decision" if prev == "review" else "mesh", f, "commands", kind="loop")
        prev = f
    if "export" in by:
        # (one build: the fix round delivered, else its first build; a family: its meshes' last round)
        src = next((n["id"] for n in nodes if n.get("delivered") and str(n["id"]).startswith("fix:")), None)
        wire(src or ("fix" if "fix" in by else "volume"), "mesh", "export", "mesh")
    return out


def graph_of(build: Mapping[str, Any], *, trace: Mapping[str, Any] | None = None,
             events: Iterable[Any] = (), check: Mapping[str, Any] | None = None,
             repair: Mapping[str, Any] | None = None, outputs: list[Mapping[str, Any]] | None = None,
             now: Any = None, views: Mapping[str, str] | None = None,
             looks: Mapping[str, Mapping[str, Any]] | None = None) -> dict[str, Any]:
    """THE GRAPH OF ONE BUILD from its records (each optional): `build` the ledger's row, `trace` the run's trace,
    `events` the run's log, `check` the part's geometry check (scout.json), `repair` the job's repair section, `outputs`
    the delivered files ({kind, label, bytes, url}), `views` the stored views of the part (view kind -> url,
    application/build_graph_detail.VIEW_KINDS). Each node carries its step detail (build_graph_detail). Pure."""
    from meshpipeline.application import build_graph_detail as D
    trace = dict(trace or {})
    events = list(events or ())
    ev = parse_events(events)
    check = dict(check or {})
    nodes: list[dict[str, Any]] = []
    cad = _cad_node(trace, check)
    if cad:
        nodes.append(cad)
    chk = _check_node(check)
    if chk:
        nodes.append(chk)
    rep = _repair_node(repair, ev, chk)
    if rep:
        nodes.append(rep)
    nodes += _mesh_nodes(trace, ev, build, outputs)
    live = str(build.get("status") or "") == "building"
    if live:
        # the build at work has no row in the trace yet, so no id: the one the stored views name and no row does
        rows = {str(r.get("id")) for r in trace.get("builds") or [] if isinstance(r, Mapping)}
        new = sorted({k.split("@", 1)[1] for k in views or {} if "@" in k} - rows)
        for n in nodes:
            if len(new) == 1 and n["kind"] in ("surface", "far_field", "volume", "layers", "fix") and not n.get("build"):
                n["build"] = new[0]
    D.attach(nodes, trace=trace, check=check, repair=repair, outputs=outputs)
    D.views(nodes, views, live=live, delivered=trace.get("delivered"))
    from meshpipeline.render import stage_looks as SL
    SL.attach(nodes, looks)
    out = {"build": build.get("number"), "status": build.get("status"), "live": live,
           **_span(build.get("started_at"), build.get("ended_at")), "nodes": nodes, "edges": edges_of(nodes)}
    if live and now is not None:
        out["now"] = _iso(now)
    if live and (away := RR.away_of(events)):
        out["waiting"] = away           # (the run waits for Opus: its words, and since when)
    return {k: v for k, v in out.items() if v is not None}


# --------------------------------------------------------------------------------------------------- family / study
def family_of(study: Mapping[str, Any], members: list[tuple[Mapping[str, Any], Mapping[str, Any]]]) -> dict[str, Any]:
    """ONE CANVAS FOR A FAMILY OR A STUDY: every stage any of its meshes ran, with how many of its meshes finished it
    ("N of M finished": M is the study's own budget when it has one, else the meshes it has), how many are on it now
    or failed it, each check's pass count over the meshes that ran it, and the run strip (each mesh's state). Only the
    newest try of each mesh counts. `members`: (ledger row, its graph) per build. Pure."""
    newest: dict[Any, tuple[Mapping[str, Any], Mapping[str, Any]]] = {}
    for row, g in members:
        slot = row.get("slot") if row.get("slot") is not None else f"#{row.get('number')}"
        held = newest.get(slot)
        if held is None or int(row.get("number") or 0) > int(held[0].get("number") or 0):
            newest[slot] = (row, g)
    meshes = sorted(newest.values(), key=lambda m: (m[0].get("slot") if m[0].get("slot") is not None else 1e9,
                                                    int(m[0].get("number") or 0)))
    budget = (study.get("budget") or {}).get("builds") if isinstance(study.get("budget"), Mapping) else None
    of = int(budget) if _num(budget) and budget else len(meshes)
    order: list[str] = []
    seen: dict[str, list[Mapping[str, Any]]] = {}
    for _row, g in meshes:
        for n in g.get("nodes") or []:
            nid = "fix" if str(n.get("id", "")).startswith("fix:") else str(n.get("id"))
            if nid not in seen:
                order.append(nid)
                seen[nid] = []
            seen[nid].append(n)
    nodes = []
    for nid in order:
        ns = seen[nid]
        finished = sum(1 for n in ns if n.get("status") in (DONE, SKIPPED))
        label = LABELS.get(nid, ns[0].get("label"))
        if nid == "fix" and (changes := [str(n.get("label") or "").startswith(LABELS["change"]) for n in ns]) and any(changes):
            label = LABELS["change"] if all(changes) else f"{label} or {LABELS['change'].lower()}"
        node: dict[str, Any] = {"id": nid, "kind": ns[0].get("kind"), "label": label,
                                "finished": {"n": finished, "of": of}}
        for st in (RUNNING, FAILED):
            k = sum(1 for n in ns if n.get("status") == st)
            if k:
                node[st] = k
        tools = {json.dumps(n.get("tool"), sort_keys=True) for n in ns if n.get("tool")}
        if len(tools) == 1:
            node["tool"] = json.loads(tools.pop())
        checks: dict[tuple, dict[str, Any]] = {}
        for n in ns:
            for c in n.get("checks") or []:
                if "passed" not in c:
                    continue
                agg = checks.setdefault((c["name"], c.get("by")), {"name": c["name"], "passed": 0, "of": 0,
                                                                   **({"by": c["by"]} if c.get("by") else {})})
                agg["passed"] += int(c["passed"])
                agg["of"] += int(c.get("of") or 1)
        if checks:
            node["checks"] = list(checks.values())
        nodes.append(node)
    runs = []
    for row, g in meshes:
        r = {k: row.get(k) for k in ("number", "status", "slot", "slot_name", "try") if row.get(k) is not None}
        cur = next((n["id"] for n in g.get("nodes") or [] if n.get("status") == RUNNING), None)
        if cur:
            r["at"] = cur
        runs.append(r)
    out = {"study": study.get("id"), "kind": study.get("kind"), "of": of, "nodes": nodes, "runs": runs,
           "edges": edges_of([{"id": n["id"], "status": n.get("status")} for n in nodes])}
    return {k: v for k, v in out.items() if v is not None}


# ------------------------------------------------------------------------------------------------------ the readers
def read_trace(job_id: str, *, store: Any = None) -> dict[str, Any] | None:
    """The run's trace from the object store, None when it kept none."""
    from meshpipeline.artifact_keys import build_trace_key
    try:
        if store is None:
            from meshpipeline.contracts.object_storage import get_object_store
            store = get_object_store()
        got = json.loads(store.get_bytes(object_key=build_trace_key(str(job_id))))
    except Exception:  # noqa: BLE001 - not kept (an older run, a study worker): the graph has less
        return None
    return got if isinstance(got, dict) else None


async def aevents(job_id: str) -> list[str]:
    """The run's event log as the run box replays it ([] when it is gone or unreachable)."""
    from meshpipeline.contracts.event_stream import subscription
    try:
        sub = subscription(str(job_id))
    except Exception:  # noqa: BLE001 - no stream configured here
        return []
    try:
        return list(await sub.backlog())
    except Exception:  # noqa: BLE001 - the log is a courtesy; the trace and the ledger still stand
        logger.info("build graph: the run's log was not read", exc_info=True)
        return []
    finally:
        try:
            await sub.close()
        except Exception:  # noqa: BLE001
            pass


def read_check(session_id: str) -> dict[str, Any] | None:
    try:
        from meshpipeline.application.geometry_check import read_check as _read
        got = _read(str(session_id))
    except Exception:  # noqa: BLE001 - no check stored: the graph has no check node
        return None
    return got if isinstance(got, dict) else None


__all__ = ["DONE", "EVENT_TYPES", "FAILED", "LABELS", "NODE_FIELDS", "OP_STAGE", "RUNNING", "SKIPPED", "WAITING",
           "aevents", "after_mesh", "edges_of", "family_of", "graph_of", "mesher_runs", "parse_events", "read_check", "read_trace"]
