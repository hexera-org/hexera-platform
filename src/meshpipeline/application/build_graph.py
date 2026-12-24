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
import re
from collections.abc import Iterable, Mapping, Sequence
from datetime import UTC, datetime
from typing import Any

from meshpipeline.application import build_graph_fixes as FIX
from meshpipeline.contracts import run_rows as RR
from meshpipeline.contracts.repair_plain import STAGE_WORDS

logger = logging.getLogger(__name__)

#: every field a node may carry; a field with no data is absent
NODE_FIELDS = ("id", "kind", "label", "status", "build", "tool", "started_at", "ended_at", "seconds",
               "inputs", "checks", "outputs", "steps", "log", "pictures", "review", "decision", "delivered", "kept",
               "finished", "detail", "views", "went_through", "stopped", "fixes", "fix", "result", "mesh", "handed", "open")
#: the node statuses (TRIED: a fix that did not work in a run that went on - it is told in its words, never in red; STOPPED: the
#: step a build stopped at while the run goes on, `stopped` its one line)
DONE, RUNNING, FAILED, WAITING, TRIED, STOPPED = "done", "running", "failed", "waiting", "tried", "stopped"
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
    """Steps as the graph says them: key, its plain words (its own `label`, else the mesher's: contracts/narration.STAGES),
    times, the count."""
    from meshpipeline.contracts.narration import STAGES
    rows = [r for r in rows or [] if isinstance(r, Mapping) and r.get("key")]
    out = []
    for i, r in enumerate(rows):
        key = str(r["key"])
        last = i == len(rows) - 1
        s: dict[str, Any] = {"key": key}
        if label := r.get("label") or STAGES.get(key, ("", ""))[1]:
            s["label"] = str(label)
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
    # (`row`: what a row calls it, where its own name holds a measure's; `bar`, `built`: what it is held to and the number, in words)
    out = [_check(str(c.get("says") or c.get("id")), c.get("passed"), id=c.get("id"), value=c.get("measured"),
                  row=c.get("row"), bar=c.get("bar"), built=c.get("built"), by="opus") for c in row.get("checklist") or [] if isinstance(c, Mapping)]
    for m in row.get("final_check") or []:
        if isinstance(m, Mapping) and m.get("what"):
            said = FIX.in_a_row(m)
            out.append(_check(str(m["what"]), None if m.get("not_judged") else False, value=m.get("measured"),
                              row=said if said != m["what"] else None, by="product"))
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


def _missed(row: Mapping[str, Any]) -> bool:
    """Something of this build's was found wrong: it stopped, or a line of its checks was missed (its checklist, the final
    check, what the review calls broken)."""
    return row.get("ok", True) is False or bool(_m(row.get("review")).get("broken")) or bool(FIX.missed(row))


#: what the run's first build is called where the builds are listed by name
FIRST = "First mesh"


def _all_names(builds: Sequence[Mapping[str, Any]]) -> tuple[list[str], list[list[str]]]:
    """(what each build is called, what the fixes made inside each are called): "" for the first build, "Fix n" for one made
    after a build with something wrong (_missed), and "Change n" for one made after a mesh with nothing wrong: the user, or Opus,
    wanted something else of it. One count for every fix, in the order they were made."""
    names, inside, n = [], [], {"fix": 0, "change": 0}
    for i, b in enumerate(builds):
        if i:
            kind = "fix" if _missed(builds[i - 1]["row"]) else "change"
            n[kind] += 1
        names.append(f"{LABELS[kind]} {n[kind]}" if i else "")
        held = len(b["row"].get("inside") or [])
        inside.append([f"{LABELS['fix']} {n['fix'] + k + 1}" for k in range(held)])
        n["fix"] += held
    return names, inside


def _later_names(builds: Sequence[Mapping[str, Any]]) -> list[str]:
    return _all_names(builds)[0]


def names_of(rows: Sequence[Mapping[str, Any]]) -> list[str]:
    """The same names for a run's builds in the order they were made (their trace rows), the first one's said too."""
    return [name or FIRST for name in _later_names([{"row": r} for r in rows])] if rows else []


def _raw_steps(b: Mapping[str, Any]) -> list[Any]:
    """A build's own mesher steps, as its record or the run's log has them."""
    return b["row"].get("steps") or (b["run"] or {}).get("steps") or []


def _place_the_unsaid(builds: Sequence[dict[str, Any]]) -> None:
    """A build whose record does not say where it stopped (its row, in place): it was made for the step the one before it had stopped
    at, so it stands there, as not known, and no later step is called the one that failed."""
    for one, b in zip(builds, builds[1:], strict=False):
        if all(x["row"].get("ok", True) is False for x in (one, b)) and not FIX.at_of(b["row"], _raw_steps(b))[1]:
            b["row"] = {**b["row"], "stop": {**_m(b["row"].get("stop")), "at": FIX.at_of(one["row"], _raw_steps(one))[0], "unsure": True}}


def _follow_the_run(nodes: list[dict[str, Any]], builds: Sequence[Mapping[str, Any]], *, shown: Mapping[str, Any] | None,
                    live: bool, handed_over: bool) -> None:
    """THE MARK OF A STEP FOLLOWS THE BUILDS THAT CAME TO IT (in place). A step is done once a build got through it
    (`went_through` names the first that did, when an earlier one stopped there). The step the newest build stopped at is STOPPED
    with its one line for as long as the run goes on, a fix at work on it or not, and failed where the run ended. One no build
    came to waits. For its picture (build_graph_detail.views, which takes both off again): `seen_in`, the builds that finished
    the step, and `stopped_in`, the one that stopped in it."""
    ended = [b for b in builds if not b["running"]]
    through = {id(b): FIX.got_through(b["row"], _raw_steps(b)) for b in ended}
    made = next((b for b in ended if b["row"].get("ok")), None)
    now = next((b for b in builds if b["running"]), None)
    passed = set(now.get("passed") or ()) if now else set()
    names = _later_names(builds)
    fails = [b for b in ended if b["row"].get("ok", True) is False]
    last = ended[-1] if ended and ended[-1] in fails else None
    known = not fails or any(FIX.at_of(b["row"], _raw_steps(b))[1] for b in fails)
    for n in nodes if fails else ():
        if n["id"] not in FIX.STEPS or n.get("status") == RUNNING:
            continue
        sid = n["id"]
        stuck = [b for b in fails if FIX.at_of(b["row"], _raw_steps(b))[0] == sid]
        by = [b for b in ended if sid in through[id(b)]]
        for b in stuck:
            if b["row"].get("error"):
                n.setdefault("log", []).append({"text": str(b["row"]["error"])})
        n["seen_in"] = [b["row"].get("id") for b in by]
        if stuck:
            n["stopped_in"] = stuck[-1]["row"].get("id")
        first = next((b for b in by if stuck and builds.index(b) > builds.index(stuck[0])), None)
        if made is None and last is not None and last in stuck and sid not in passed:
            n["status"] = STOPPED if live else FAILED
            n["stopped"] = FIX.stop_line(next((b for b in reversed(stuck) if _m(b["row"].get("stop")).get("step")), last)["row"])
        elif by or sid in passed:
            n["status"] = DONE
            then = first or (made if made is not None and made["row"].get("id") != n.get("build") else None)
            if then is not None:
                n["went_through"] = then["row"].get("id")
            if first is not None:
                n.setdefault("log", []).append({"text": f"{'The first' if stuck[0] is builds[0] else 'A'} try stopped here. "
                                                        f"{names[builds.index(first)]} went through it."})
        elif stuck:
            n["status"], n["stopped"] = STOPPED, FIX.stop_line(stuck[-1]["row"])
        else:
            n["status"] = WAITING if known or live else None
        if n["status"] is None:
            del n["status"]
    if live and shown is not None and shown is not builds[-1] and (wrong := FIX.missed(shown["row"])):
        # (a mesh with something wrong is being mended: that step is not grey, and not green yet)
        for n in nodes:
            if n["id"] == "quality":
                said = FIX.missing_line(wrong[0])
                n["status"], n["stopped"] = STOPPED, f"{said[:1].upper()}{said[1:]}"
    fixes = [n for n in nodes if n["kind"] == "fix"]
    for n in fixes:
        state = _m(n.get("result")).get("state")
        if n.get("status") == DONE and state in (FIX.NOT_SOLVED, FIX.UNDONE):
            n["status"], n["seen_in"] = TRIED, [n.get("build")]         # (its mesh was made, and it did not help)
        elif n.get("status") != FAILED:
            continue
        elif state == FIX.SOLVED:
            n["status"] = DONE              # (it got through the step it was for; its build stopped at a later one)
        elif live or handed_over or n is not fixes[-1]:
            n["status"] = TRIED


#: the fields of a run's record that hold Opus's own sentences
SENTENCES = ("why", "wrong", "note", "notes", "summary", "status")


def _in_names(v: Any, names: Mapping[str, str], key: str = "") -> Any:
    """The run's record with every build named in Opus's sentences as the page names it: "Fix 1", never its id."""
    if isinstance(v, str):
        return re.sub(r"\bb\d+\b", lambda m: names.get(m[0], m[0]), v) if key in SENTENCES else v
    if isinstance(v, Mapping):
        return {k: _in_names(x, names, str(k)) for k, x in v.items()}
    return [_in_names(x, names, key) for x in v] if isinstance(v, list | tuple) else v


#: Opus's word on the mesh a run ends with, where it reviewed an earlier one too
LAST_REVIEW = "review:last"


def _shown(builds: Sequence[dict[str, Any]], delivered: Any) -> dict[str, Any] | None:
    """THE MESH THE STEPS SPEAK OF: the one handed over (`delivered`, its id), else the newest one kept whose checks were judged."""
    kept = [b for b in builds if not b["running"] and b["row"].get("ok") and not b["row"].get("not_kept")]
    judged = [b for b in kept if b["row"].get("final_check") or any(
        isinstance(c, Mapping) and isinstance(c.get("passed"), bool) for c in b["row"].get("checklist") or [])]
    newest = judged or kept
    return next((b for b in kept if delivered and b["row"].get("id") == delivered), newest[-1] if newest else None)


def _show_the_mesh(nodes: Sequence[dict[str, Any]], shown: Mapping[str, Any] | None, *, name: str, build: Mapping[str, Any],
                   delivered: bool, several: bool) -> None:
    """What came out of each step is said of one mesh, `shown` (in place): its sizes, its counts, its checks. `mesh`: which one,
    where it is not the build the step ran in first. The steps' times stay the times they took there."""
    row = shown["row"] if shown else {}
    for n in nodes if row.get("id") else ():
        if n["id"] not in FIX.STEPS or n.get("status") in (RUNNING, WAITING) or n.get("build") == row["id"]:
            continue
        controls, was = row.get("controls") or [], (n.get("outputs"), n.get("checks"))
        got: dict[str, Any] = {"build": row["id"], "tool": dict(_m(row.get("tool")))}
        if n["id"] == "quality":
            got.update(checks=_checks_of(row, build if delivered else None), outputs=_quality_outputs(row),
                       pictures=_pictures(build) if delivered else [], delivered=delivered or None, tool=None)
        else:
            groups = _m(row.get("numbers")).get("layer_groups")
            got.update(inputs=_inputs(controls, n["id"]), outputs=_mesh_outputs(row, surface=n["id"] == "surface")
                       if n["id"] in ("surface", "volume") else [{"key": "layer_groups", "value": groups}] if n["id"] == "layers" and groups else [])
        for k in got:                   # (what that mesh has no record of is not said, and never another mesh's)
            n.pop(k, None)
        n.update(_node(**got))
        n["seen_in"] = [row["id"], *(b for b in n.get("seen_in") or [] if b != row["id"])]
        if (n.get("outputs"), n.get("checks")) != was and name:
            n["mesh"] = name
    for n in nodes if several and row.get("id") else ():
        if n["id"] == "quality" and n.get("status") not in (RUNNING, WAITING):
            n["mesh"] = name or FIRST               # (of more than one finished mesh: whose checks these are)


def _checks_of(row: Mapping[str, Any], build: Mapping[str, Any] | None) -> list[dict[str, Any]]:
    """A mesh's checks; `build`, the ledger's row, for the mesh handed over: the part's own limits first."""
    checks, limits = _mesh_checks(row), _ledger_checks(build) if build else []
    return limits + [c for c in checks if c["name"] not in {x["name"] for x in limits}]


def _decided(decisions: Sequence[Any], bid: Any) -> Mapping[str, Any] | None:
    """What Opus decided after a build: its last word there (one it took back on the review is not what it did)."""
    return next((d for d in reversed(decisions) if isinstance(d, Mapping) and d.get("after") == bid), None)


def _reviews(builds: Sequence[Mapping[str, Any]], decisions: Sequence[Any], *, live: bool, handed: Any,
             log: Any) -> tuple[list[dict[str, Any]], int]:
    """(OPUS'S REVIEWS WHERE THEY CAME, the number of the build the first of them came after): the first one that a later build
    followed, and the last word of the run. What was reviewed in between stands with its own fix; a review said only at the end,
    of whichever mesh, is the last word and not one before the fixes. While the run goes on, the last one waits. `handed`: the id
    of the mesh handed over, which the last word is on."""
    starts = [_epoch(b["row"].get("started_at") or (b["run"] or {}).get("start")) for b in builds]
    names, said, end = _all_names(builds)[0], {}, len(builds) - 1
    for j, b in enumerate(builds):
        if isinstance(b["row"].get("review"), Mapping) and b["row"]["review"]:
            at = _epoch(b["row"]["review"].get("at"))
            said[max([j, *(i for i, s in enumerate(starts) if i > j and at and s and s <= at)])] = b["row"]
    several = sum(1 for b in builds if b["row"].get("ok")) > 1
    first = next((i for i in range(end) if builds[i]["row"].get("ok") and (i in said or _decided(decisions, builds[i]["row"].get("id")))), end)

    def node(i: int, sid: str, since: int) -> dict[str, Any] | None:
        row, decision = said.get(i) or {}, _decided(decisions, builds[i]["row"].get("id"))
        if not row and not decision and i == end and not live:
            # (a run that ended with no mesh, and said why before its last try)
            decision = next((d for d in reversed(decisions) if isinstance(d, Mapping)), None)
        if not row and not decision:
            return None
        on = (handed if i == end else None) or _m(decision).get("build")
        of = next((b["row"] for b in builds if on and b["row"].get("id") == on), row or builds[i]["row"])
        read = _m(of.get("review")) if any(r is of for k, r in said.items() if k <= i) else {}
        # (what Opus looked at, the mesh this one speaks of last, with what was decided here; a review said later is not here yet)
        rounds = [(j, any(r is builds[j]["row"] for k, r in said.items() if k <= i),
                   builds[i if builds[j]["row"] is of else j]["row"].get("id") if j < i or builds[j]["row"] is of else None)
                  for j in sorted((j for j, b in enumerate(builds) if since <= j <= i or b["row"] is of), key=lambda j: (builds[j]["row"] is of, j))]
        which = next((n or FIRST for n, b in zip(names, builds, strict=True) if b["row"] is of), "") if several and of.get("ok") else None
        said_of = _node(id=sid, kind="review", label=LABELS["review"], build=of.get("id"), status=DONE, tool={"name": "Opus"},
                        review=_review(read, of) if read else None, decision=_decision(decision), log=log(i), mesh=which,
                        open=_open(of, _checks_of(of, None)) if i < end else None,
                        ended_at=_iso(_m(row.get("review")).get("at") or _m(decision).get("at")))
        return {**said_of, "rounds": rounds}
    out = [node(first, "review", 0)] if first < end else []
    last = LAST_REVIEW if out else "review"
    over = not live or not (builds[end]["running"] or builds[end]["row"].get("ok", True) is False)
    word = node(end, last, first + 1 if out else 0) if over else None
    if word is None and live and any(b["row"].get("ok") for b in builds):
        # (it judges a finished mesh: the next one is not there yet, or Opus is looking at it)
        word = _node(id=last, kind="review", label=LABELS["review"], status=WAITING)
    return [n for n in (*out, word) if n], first


def _open(row: Mapping[str, Any], checks: Sequence[Mapping[str, Any]]) -> list[dict[str, Any]]:
    """What a mesh has open, each {says, value, much, name}: its checks that did not pass, else what its review found broken.
    `much`: how far off, in words; `name`: the check's own, where a row calls it otherwise."""
    counted = {m["name"]: m for m in reversed(FIX.missed(row))}         # (the number a fix's own row says of the same check)
    off: list[dict[str, Any]] = []
    for c in checks:
        if not _num(c.get("passed")) or c["passed"] >= c["of"] or any(c["name"] in (o["says"], o.get("name")) for o in off):
            continue
        m = _m(counted.get(str(c["name"])))
        v, says = m.get("value", c.get("value")), str(m.get("says") or c["name"])
        off.append({"says": says, **({"value": v} if _num(v) else {}), **({"much": much} if m and (much := FIX.off_by(m)) else {}),
                    **({"name": str(c["name"])} if says != c["name"] else {})})
    broken = _m(row.get("review")).get("broken")
    if off or not isinstance(broken, Sequence) or isinstance(broken, str):
        return off
    return [{"says": str(b["what"])} for b in broken if isinstance(b, Mapping) and b.get("what")]


def _say_handed_over(nodes: Sequence[dict[str, Any]], shown: Mapping[str, Any] | None, build: Mapping[str, Any]) -> None:
    """The last word of a run that handed a mesh over (in place): how many of its checks pass, the count Quality has, and what is
    still open there (`open`; of one delivered with concerns that no check names, the build's own line)."""
    quality = next((n for n in nodes if n["id"] == "quality"), {})
    last = next((n for n in reversed(nodes) if n["kind"] == "review" and n.get("status") == DONE), None)
    if last is None or shown is None or last.get("build") != shown["row"].get("id"):
        return                          # (its user took another mesh than the one it speaks of)
    judged = [c for c in quality.get("checks") or [] if _num(c.get("passed"))]
    if judged:
        last["handed"] = {"passed": sum(c["passed"] for c in judged), "of": sum(c["of"] for c in judged)}
    said = str(build.get("summary") or "").strip().rstrip(".")
    last.update(_node(open=_open(shown["row"], judged) or ([{"says": said}] if said and build.get("status") == "concerns" else None)))


def _staged(b: Mapping[str, Any], steps: Sequence[dict[str, Any]]) -> list[tuple[str, dict[str, Any]]]:
    """Each of a build's steps with the Pipeline's step it belongs to. What a build that stopped did after the step it stopped at
    was the same try of that step (a volume filled from a surface that crosses itself), and its time is that step's."""
    from meshpipeline.contracts.narration import STAGES
    from meshpipeline.engineer.stopped import of_step
    row, rank = b["row"], {sid: i for i, sid in enumerate(FIX.STEPS)}
    failed = row.get("ok", True) is False and not b["running"]
    at = FIX.at_of(row, steps)[0] if failed else FIX.STEPS[-1]
    out = []
    for st in steps:
        sid = of_step(st["key"]) or ("surface" if STAGES.get(st["key"], ("",))[0] == "machine" else "volume")
        out.append(("surface" if FIX.surface_only(row) else at if rank[sid] > rank[at] else sid, st))
    return out


def _new_from(staged: Sequence[tuple[str, dict[str, Any]]], been: set[str], target: str) -> int:
    """The first step of a later build that is past what it was made for and that no build came to before: from there on it is
    the run going on, in the steps' own rows. len(staged) when there is none."""
    from meshpipeline.engineer.stopped import of_step
    rank = {sid: i for i, sid in enumerate(FIX.STEPS)}
    return next((i for i, (sid, st) in enumerate(staged) if of_step(st["key"]) and sid not in been and rank[sid] > rank[target]),
                len(staged))


def _made_for(before: Mapping[str, Any], own: Mapping[str, Any]) -> str:
    """The step a build was made for: where the one before it stopped, else the checks of the mesh it made."""
    if before["row"].get("ok", True) is False:
        return FIX.at_of(before["row"], _raw_steps(before))[0]
    return _checks_step(own)


def _checks_step(own: Mapping[str, Any]) -> str:
    """The step a finished mesh's checks stand on."""
    return next((sid for sid in ("quality", "volume") if sid in own), "surface")


def _in_order(nodes: Sequence[dict[str, Any]]) -> list[dict[str, Any]]:
    """Each fix directly under the step it is for (`fixes`), the mesh's steps in the order they stand."""
    rank = {sid: i for i, sid in enumerate((*FIX.STEPS, "review", LAST_REVIEW, "export"))}
    steps = sorted((n for n in nodes if n["kind"] != "fix"), key=lambda n: rank.get(n["id"], -1))
    fixes = [n for n in nodes if n["kind"] == "fix"]
    there = {n["id"] for n in steps}
    out: list[dict[str, Any]] = [n for n in fixes if n.get("fixes") not in there]
    for n in steps:
        out += [n, *(f for f in fixes if f.get("fixes") == n["id"])]
    return out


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


def _met(builds: Sequence[Any]) -> str:
    """What a build of this part met that a check of the CAD can miss: faces that cross or do not close (engineer/stopped's
    kinds), in Opus's words where the fix after it has them, else with how many there were. "" when none did."""
    rows = [r for r in builds if isinstance(r, Mapping)]
    for i, r in enumerate(rows):
        if _m(r.get("stop")).get("kind") in FIX.FACES_OFF:
            said = next((str(w) for x in rows[i + 1:i + 2] if (w := _m(x.get("fix")).get("wrong"))), "")
            return said or FIX.stop_line(r).replace("Stopped at", "A build stopped at", 1)
    return ""


def _check_node(check: Mapping[str, Any], builds: Sequence[Any] = ()) -> dict[str, Any] | None:
    """The CAD check of a run that repairs: what the repair's own inspection found (application/intake_cad_check), else what the
    clean check says, and never less than a build of this part has met."""
    facts = _m(check.get("facts"))
    v = _m(facts.get("validity"))
    if not v:
        return None
    from meshpipeline.application.fea_check import check_said
    from meshpipeline.application.intake_cad_check import FACT_KEY
    from meshpipeline.cad.validity import as_said
    own, clean, said = check_said(facts)
    checks = []
    looked = _m(facts.get(FACT_KEY))
    for p in looked.get("problems") or []:
        if isinstance(p, Mapping) and p.get("words"):
            name = f"{str(p['words'])[:1].upper()}{str(p['words'])[1:]}{f' at {place}' if (place := p.get('where')) else ''}"
            checks.append({"name": name, "code": str(p.get("code") or "problem"), "severity": "error",
                           **({"count": int(p["count"])} if _num(p.get("count")) else {})})
    if checks:
        clean, said = False, as_said(str(looked.get("summary") or ""))
    if clean is not False and (met := _met(builds)):
        clean, said = False, met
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


def _repair_node(repair: Mapping[str, Any] | None, events: Sequence[Mapping[str, Any]]) -> dict[str, Any] | None:
    """The repair of a run that asked for one: None where it was not chosen, or there was none to do."""
    prog = [e for e in events if e.get("type") == "repair_progress" and isinstance(e.get("progress"), Mapping)]
    r = dict(repair or {})
    if r.get("skipped_by_request") or r.get("choice") == "off":
        return None
    if not prog and not (r.get("ran") or r.get("waiting_for_review") or r.get("candidate_lost")):
        return None
    steps, last = [], None
    for e in prog:
        stage = str(e["progress"].get("stage") or "")
        if not stage:
            continue
        if last is None or last["key"] != stage:
            if last is not None:
                last.update(end=e["ts"], label=STAGE_WORDS.get(last["key"]))
            last = {"key": stage, "start": e["ts"]}
            steps.append(last)
        # (the stage at work says what it is at; one that is over goes by its name)
        last["label"] = str(e["progress"].get("text") or "") or STAGE_WORDS.get(stage)
    done = bool(r.get("ran")) or (last is not None and last["key"] == "done")
    if last is not None and done:
        last.setdefault("end", last["start"])
        last["label"] = STAGE_WORDS.get(last["key"]) or last["label"]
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
                 steps=_steps([s for s in steps if s["key"] != "done"], running=not done),
                 outputs=outputs, checks=checks, log=log)


def _build_rows(trace: Mapping[str, Any], runs: Sequence[dict[str, Any] | None], *, live: bool) -> list[dict[str, Any]]:
    """The run's builds, each its trace row (when kept) beside its mesher run from the log (when there), in order: a
    build the log has and the trace not yet is the one running now - only while the build is live. A finished run's
    complete trace is the whole list (a mesher run past it in the log is an earlier attempt's, not a build of this
    one)."""
    rows = [dict(r) for r in trace.get("builds") or [] if isinstance(r, Mapping)]
    n = len(rows) if trace.get("done") else max(len(rows), len(runs))
    now = _m(trace.get("building")) if live and not trace.get("done") else {}
    if now and now.get("build") not in {r.get("id") for r in rows}:
        if n == len(rows):              # (set going, and its mesher has not said a word yet)
            said: list[dict[str, Any] | None] = [*runs[:n], *[None] * (n - len(runs)), {"start": now.get("started_at"), "steps": [], "running": True}]
            runs, n = said, n + 1
        rows.append({"id": now.get("build"), "engine": now.get("engine"), "fix": now.get("fix"), "ok": None,
                     "controls": now.get("controls") or []})
    out = []
    for i in range(n):
        row = rows[i] if i < len(rows) else {}
        run = runs[i] if i < len(runs) else None
        running = live and row.get("ok") is None and run is not None and run.get("running", False)
        if not row and run is not None and not running:
            # (no trace row: the log's own word - `meshed` with a count is a mesh, with none no mesh; a run the log
            # never closed has no status)
            row = {"ok": None if run.get("running") else _num(run.get("elements"))}
        elif row.get("ok") is None and row.get("id") == now.get("build") and run is not None and not run.get("running"):
            row = {**row, "ok": _num(run.get("elements"))}      # (its log is a moment ahead of its record)
        out.append({"row": row, "run": run, "running": running})
    return out


def _mesh_nodes(trace: Mapping[str, Any], events: Sequence[Mapping[str, Any]], build: Mapping[str, Any],
                outputs: list[Mapping[str, Any]] | None) -> list[dict[str, Any]]:
    """Surface, volume and quality of the run's first build, Opus's review of it, each later build as a fix round, and
    the export of the delivered one."""
    from meshpipeline.application.build_mesh import WITH_MESH
    from meshpipeline.engineer.stopped import of_step
    handed_over = str(build.get("status") or "") in WITH_MESH
    runs = mesher_runs(events)
    builds = _build_rows(trace, runs, live=str(build.get("status") or "") == "building")
    if not builds and build.get("steps"):
        # an older run or a study build: no trace and no log, only the ledger's timed steps (one build, as it ended)
        # (a delivered build's stages all finished; which stage an undelivered one stopped at is not recorded, so its
        # nodes carry no status)
        builds = [{"row": {"ok": True if handed_over else None, "ledger_only": True},
                   "run": None, "running": False}]
    _place_the_unsaid(builds)
    delivered = trace.get("delivered")
    decisions = [d for d in trace.get("decisions") or [] if isinstance(d, Mapping)]
    own: dict[str, dict[str, Any]] = {}         # the mesh's steps, each from the first build that came to it
    fixes: list[dict[str, Any]] = []
    been: set[str] = set()
    names, inside = _all_names(builds)
    live = str(build.get("status") or "") == "building"

    def said_after(i: int) -> list[dict[str, Any]]:
        """What the run said between a build's end and the next one's start (after the last: up to Opus's decision on it, never the
        delivery's own lines)."""
        one, nxt = builds[i], builds[i + 1] if i + 1 < len(builds) else None
        since = one["row"].get("ended_at") or (one["run"] or {}).get("end")
        stop = ((nxt["row"].get("started_at") or (nxt["run"] or {}).get("start")) if nxt else None) \
            or _m(_decided(decisions, one["row"].get("id"))).get("at")
        return _log(events, since, stop) if since and stop and not one["running"] else []
    reviews, reviewed = _reviews(builds, decisions, live=live, handed=delivered if handed_over else None, log=said_after) if builds else ([], 0)
    for i, b in enumerate(builds):
        row, run, running = b["row"], b["run"], b["running"]
        bid = row.get("id")
        start = row.get("started_at") or (run or {}).get("start")
        end = row.get("ended_at") or (run or {}).get("end")
        staged = _staged(b, _steps(_raw_steps(b), running=running))
        if not staged and len(builds) == 1:
            # (no steps of its own: the ledger's timed steps are this job's, and with one build they are its)
            staged = [(sid, st) for sid, rows in zip(("surface", "volume"), _ledger_steps(build), strict=True) for st in rows]
        status = _status_of(row, running)
        tool = dict(row["tool"]) if isinstance(row.get("tool"), Mapping) else None
        decision = _decided(decisions, bid)
        review = row.get("review") if isinstance(row.get("review"), Mapping) else None
        # (the mesh Opus chose is the delivered one only once the job has handed it over: not while it is checked, nor
        # when the run ended without it)
        is_delivered = bool(bid) and bid == delivered and handed_over
        checks = _checks_of(row, build if is_delivered else None)
        elements: Any = row.get("elements") or (run or {}).get("elements")
        made = _mesh_outputs(row, surface=False) or ([{"key": "elements", "value": int(elements)}] if _num(elements) else [])
        controls = row.get("controls") or []
        if i == 0:
            surf = [st for sid, st in staged if sid == "surface"]
            rest = [(sid, st) for sid, st in staged if sid != "surface"]
            # (the surface node runs from the build's start - the machine and the part read come first - to its last
            # surface step; the volume node from its first step to the build's end)
            s_stop = (surf[-1].get("ended_at") if surf else None) or (rest[0][1].get("started_at") if rest else end)
            own["surface"] = _node(id="surface", kind="surface", label=LABELS["surface"], build=bid,
                                   status=status if not rest or not running else DONE, tool=tool,
                                   **_span(start, s_stop), inputs=_inputs(controls, "surface"),
                                   steps=surf, outputs=_mesh_outputs(row, surface=True), log=_log(events, start, s_stop))
        else:
            was, target = builds[i - 1]["row"], _made_for(builds[i - 1], own)
            # (ONCE THERE IS A FINISHED MESH, every later build stands after it in the order they were made: after its checks, and
            # after Opus's review of it once there is one. Before that, a fix stands under the step it gets the build through.)
            under = target if not any(b["row"].get("ok") for b in builds[:i]) else "review" if i > reviewed else _checks_step(own)
            h = _new_from(staged, been, target)
            rest = []
            for sid, st in staged[h:]:      # (a step it comes back to is part of the new one it is in: the fill after the layers)
                rest.append((rest[-1][0] if sid in been and rest else sid, st))
            till = rest[0][1].get("started_at") if rest else end
            if running and rest:
                b["passed"] = {target, *(sid for sid, _st in rest)} - {rest[-1][0]}
            changed = _changed(was.get("controls") or [], controls)
            set_now = {c.get("id") for c in changed}
            log = _log(events, start, till) + ([] if rest else said_after(i))
            if row.get("error") and status == FAILED:
                log.append({"text": str(row["error"])})
            seen = {**row, "ok": True} if running and rest else row         # (it is past the step it was made for)
            fixes.append(_node(
                id=f"fix:{bid or i + 1}", kind="fix", label=names[i], build=bid, status=DONE if running and rest else status, tool=tool,
                **_span(start, till), inputs=changed, steps=[st for _sid, st in staged[:h]], checks=[] if running else checks,
                outputs=made + ([] if running else _quality_outputs(row)), review=_review(review, row), decision=_decision(decision),
                log=log, pictures=_pictures(build) if is_delivered else [], delivered=is_delivered or None,
                kept=None if not row.get("not_kept") else False, fixes=under,
                fix=FIX.words_of(row, _decided(decisions, was.get("id")), [c for c in controls if c.get("id") in set_now]),
                result=FIX.result_of(seen, _raw_steps(b), was, target, left=handed_over and delivered in {
                    x["row"].get("id") for x in builds[:i]} and bool(delivered))))
        for k, x in enumerate(FIX.inside_of(row)):
            fixes.append(_node(id=f"fix:{bid}:{k + 1}", kind="fix", label=inside[i][k], fixes="surface", **x,
                               status=DONE if x["result"]["state"] == FIX.SOLVED else FAILED))
        for n in _later_steps(b, rest, status=status, tool=tool, end=end, made=made, events=events, first=i == 0):
            own[n["id"]] = n
        been |= {sid for sid, _st in staged if of_step(_st.get("key") or "")} | ({FIX.at_of(row, _raw_steps(b))[0]} if status == FAILED else set())
        if status == DONE:
            been |= set(FIX.STEPS)
        held = own.get("quality")
        judged = (status == FAILED and FIX.at_of(row, _raw_steps(b))[0] == "quality") or (
            bool(checks or _quality_outputs(row)) and (i == 0 or status != FAILED))
        if judged and not running and (held is None or held.get("status") == FAILED):
            own["quality"] = _node(id="quality", kind="quality", label=LABELS["quality"], build=bid,
                                   status=DONE if status != FAILED else FAILED, checks=checks, outputs=_quality_outputs(row),
                                   pictures=_pictures(build) if is_delivered else [], delivered=is_delivered or None)
    nodes = [*own.values(), *reviews, *fixes]
    if builds:
        shown = _shown(builds, delivered if handed_over else None)
        _follow_the_run(nodes, builds, shown=shown, live=live, handed_over=handed_over)
        _show_the_mesh(nodes, shown, name=names[builds.index(shown)] if shown else "", build=build,
                       delivered=handed_over and bool(delivered) and shown is not None and shown["row"].get("id") == delivered,
                       several=sum(1 for b in builds if b["row"].get("ok")) > 1)
        if handed_over:
            _say_handed_over(nodes, shown, build)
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
    return _in_order(nodes)


def _later_steps(b: Mapping[str, Any], rest: Sequence[tuple[str, dict[str, Any]]], *, status: str | None, tool: Any, end: Any,
                 made: list[dict[str, Any]], events: Sequence[Mapping[str, Any]], first: bool) -> list[dict[str, Any]]:
    """The far field, the volume and the layers of one build, from its steps `rest` past the surface. The run's first build shows
    the ones it was asked for too, reached or not; a later one only what no build came to before it."""
    row, running = b["row"], b["running"]
    controls = row.get("controls") or []
    far, vol, lay = ([st for sid, st in rest if sid == one] for one in ("far_field", "volume", "layers"))
    out = []
    far_in, lay_in = _inputs(controls, "far_field"), _inputs(controls, "layers")
    if far or (first and far_in):
        out.append(_node(id="far_field", kind="far_field", label=LABELS["far_field"], build=row.get("id"),
                         status=_steps_status(far, status, running), tool=tool,
                         **(_span(far[0].get("started_at"), far[-1].get("ended_at")) if far else {}), inputs=far_in, steps=far))
    if (vol or (first and not running)) and not FIX.surface_only(row):
        v_start = (vol or [st for _sid, st in rest] or [{}])[0].get("started_at")
        out.append(_node(id="volume", kind="volume", label=LABELS["volume"], build=row.get("id"),
                         # (the layer pass runs after the fill: while it runs the fill is done)
                         status=_steps_status(vol, status, running) if lay else status, tool=tool,
                         **(_span(v_start, end) if v_start or status != FAILED else {}), inputs=_inputs(controls, "volume"),
                         steps=vol, outputs=made, log=_log(events, v_start, end)))
    if lay or (first and lay_in):
        groups = _m(row.get("numbers")).get("layer_groups")
        out.append(_node(id="layers", kind="layers", label=LABELS["layers"], build=row.get("id"),
                         status=_steps_status(lay, status, running), tool=tool,
                         **(_span(lay[0].get("started_at"), lay[-1].get("ended_at")) if lay else {}), inputs=lay_in, steps=lay,
                         outputs=[{"key": "layer_groups", "value": groups}] if groups and not running else []))
    return out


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
    """The wires: which node's output feeds which node's input, from the nodes that are there (each fix round takes the round before it; the delivered build feeds the export)."""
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
    if fixes:
        wire(fixes[-1], "mesh", LAST_REVIEW, "mesh")
    for f in fixes:                 # (each back to the step it is for; a family's, all its meshes' at once, to the review)
        to = str(by[f].get("fixes") or ("review" if "review" in by else "volume"))
        wire(to, "decision" if to == "review" else "mesh", f, "commands", kind="loop")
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
    rows = [r for r in (trace or {}).get("builds") or [] if isinstance(r, Mapping)]
    names = {str(r.get("id")): n if i else ("the first mesh" if r.get("ok") else "the first try")
             for i, (r, n) in enumerate(zip(rows, names_of(rows), strict=True))}
    trace = dict(_in_names(trace or {}, names))
    events = list(events or ())
    ev = parse_events(events)
    check = dict(check or {})
    nodes: list[dict[str, Any]] = []
    cad = _cad_node(trace, check)
    if cad:
        nodes.append(cad)
    rep = _repair_node(repair, ev)
    if rep:
        # (no repair asked for, no check of the CAD and no repair: neither is a step of that run)
        nodes += [n for n in (_check_node(check, trace.get("builds") or ()), rep) if n]
    nodes += _mesh_nodes(trace, ev, build, outputs)
    live = str(build.get("status") or "") == "building"
    if live:
        # the build at work has no row in the trace yet, so no id: the one the stored views name and no row does
        told = {str(r.get("id")) for r in trace.get("builds") or [] if isinstance(r, Mapping)}
        new = sorted({k.split("@", 1)[1] for k in views or {} if "@" in k} - told)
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
        own = {str(n.get("id")) for n in g.get("nodes") or []}
        for n in g.get("nodes") or []:
            if n.get("id") == "review" and LAST_REVIEW in own:
                continue                # (a mesh's own count is its last word's)
            nid = str(n.get("id", "")).split(":")[0]
            if nid not in seen:
                order.append(nid)
                seen[nid] = []
            seen[nid].append(n)
    nodes = []
    for nid in order:
        ns = seen[nid]
        finished = sum(1 for n in ns if n.get("status") == DONE)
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


__all__ = ["DONE", "EVENT_TYPES", "FAILED", "LABELS", "NODE_FIELDS", "OP_STAGE", "RUNNING", "WAITING",
           "aevents", "after_mesh", "edges_of", "family_of", "graph_of", "mesher_runs", "parse_events", "read_check", "read_trace"]
