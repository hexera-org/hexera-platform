"""A FAULT OF OURS IS NEVER A FAILURE OF OPUS'S SETTINGS, AND A MESH THAT WAS BUILT IS NEVER BUILT AGAIN. A mesh machine
that did not run a case says nothing about its commands, and only where that machine was lost may the same build, or the same
fix, run again as it is. A meshing program that ran and ended with no result is a stop like any other, told with its last words.
A mesh that was made and whose measuring stopped still stands in its build's folder: the same commands go on from it, and only
the measuring runs again."""
from __future__ import annotations

import json
import shutil
import time
from pathlib import Path
from typing import TYPE_CHECKING, Any, NamedTuple

if TYPE_CHECKING:
    from meshpipeline.engineer.routes.base import BuildResult

#: in the folder of a build whose mesh stands and was not measured
FILE = "not_measured.json"
OURS = "a fault on our side, not of these commands: nothing in them was judged"
#: said of a machine that was lost, and of nothing else: whatever else broke breaks again
LOST = "The same commands, or the same fix, may run again as they are"
#: what of a command does not change the mesh (session._effective, and a fix's own words)
_WORDS = ("id", "sources", "note", "warnings", "asked")
#: what of a build's job is the machine's it was written on, not the mesh's
_OF_THE_MACHINE = ("threads", "machine_cpus")
#: in a build's result.json: its rows and notes as its mesher left them, before the finished mesh was measured onto them
AS_MADE = "as_made"
#: how the note of a build that changes places of another's mesh starts (hexcore.rework_case)
ON_ANOTHERS = "the changes run on "


#: in the folder of a build that ran to its end: what its route gave back, for a worker that takes the run up before it was read
ENDED = "ended.json"
#: in the folder of a build that passed every check there is before a solver tries it
CHECKED = "checked.json"
UNMEASURED, MEASURED = "not measured", "measured"


def made(out: Path) -> None:
    """THIS MESH IS HOME AND WHOLE, written down before anything reads it: a worker lost while it measures the mesh has lost the
    measuring, never the mesh. Taken away when it is measured."""
    (out / FILE).write_text(json.dumps({"why": "the machine was lost before it was measured"}), encoding="utf-8")


def checked(out: Path) -> None:
    """This mesh passed every check but the trial solve, written down before the solver runs."""
    (out / CHECKED).write_text(json.dumps({"at": round(time.time(), 3)}), encoding="utf-8")


def is_made(out: Path) -> str:
    """UNMEASURED or MEASURED when the mesh of the build in `out` was made, whatever became of the steps after it; "" when not."""
    if (out / FILE).is_file():
        return UNMEASURED
    try:
        return MEASURED if json.loads((out / ENDED).read_text(encoding="utf-8"))["result"].get("ok") else ""
    except (OSError, ValueError, KeyError):
        return ""


def finished(out: Path) -> bool:
    """Whether a build's folder is one a run may go on from: its mesh was made, or it ended and says how."""
    return any((out / f).is_file() for f in (FILE, ENDED, "result.json"))


def mesh_in(out: Path) -> Path | None:
    """The flow mesh that stands in a build's folder, whether or not anything has measured it."""
    try:
        at = json.loads((out / "job.json").read_text(encoding="utf-8")).get("polymesh")
    except (OSError, ValueError):
        return None
    mesh = Path(at or out / "case" / "constant" / "polyMesh")
    return mesh if (out / FILE).is_file() and (mesh / "owner").is_file() else None


def keep_end(out: Path, result: BuildResult, controls: list[dict[str, Any]]) -> None:
    """What the build in `out` gave back, kept as it ended and before a word of it is read."""
    from meshpipeline.engineer.routes.base import write_json
    if out.is_dir() and not result.ours:
        write_json(out / ENDED, {"controls": controls, "result": result.to_dict()})


def ended(out: Path, controls: list[dict[str, Any]]) -> BuildResult | None:
    """What this very build gave back when it ran, or None: it was not run to its end, or with other commands."""
    from meshpipeline.engineer.routes.base import BuildResult
    try:
        was = json.loads((out / ENDED).read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return None
    if was.get("controls") != json.loads(json.dumps(controls, default=str)):
        return None
    return BuildResult.from_dict(was["result"])


def before_measuring(result: dict[str, Any]) -> None:
    """The rows and notes a measuring starts from, kept as they are: a build that goes on from this mesh starts from them again."""
    result[AS_MADE] = json.loads(json.dumps({k: result.get(k) or [] for k in ("applied", "notes")}, default=str))


def result_of(d: Path) -> dict[str, Any]:
    """What the build in `d` wrote of itself; {} when it left nothing to read."""
    try:
        return dict(json.loads((d / "result.json").read_text(encoding="utf-8")))
    except (OSError, ValueError, TypeError):
        return {}


def rows_of(d: Path, controls: list[dict[str, Any]], *, measured: bool = False) -> tuple[list[dict[str, Any]], list[str]]:
    """A MESH CHANGED AT A PLACE STILL ANSWERS FOR EVERY COMMAND IT WAS MADE WITH (22 Dec, a fan: layers 1.98 mm high where the card says
    2.23 were told on the first mesh, and "passed" with nothing beside it once a bad cell had been mended). The rows and notes
    of the build in `d`, under the ids its commands have now, as its mesher left them: what is measured is measured again on the mesh
    as it is after the change. `measured`: as they were measured there, for a mesh that did not change."""
    try:
        was = json.loads((d / "job.json").read_text(encoding="utf-8")).get("controls") or []
    except (OSError, ValueError):
        return [], []
    res = result_of(d)

    def plain(c: dict[str, Any]) -> str:
        return json.dumps({k: v for k, v in c.items() if k not in _WORDS}, sort_keys=True, default=str)
    now: dict[str, list[Any]] = {}
    for c in controls:
        now.setdefault(plain(c), []).append(c.get("id"))
    ids = {str(c.get("id")): now[plain(c)].pop(0) if now.get(plain(c)) else None for c in was}
    made = res if measured else res.get(AS_MADE) or res
    # (a row of no command, as what the mesher refined by itself, is the mesh's own; a rework that changed nothing is no part of it)
    return ([{**r, "id": ids.get(str(r.get("id")), r.get("id"))} for r in made.get("applied") or []
             if ids.get(str(r.get("id")), "") is not None and (r.get("op") != "rework" or (r.get("done") or r.get("changed")) and r.get("id") is not None)],
            [n for n in made.get("notes") or [] if not str(n).startswith(ON_ANOTHERS)])


class NoMesh(NamedTuple):
    """A run that came back with no word of its mesher's own: why, and whether it was our machine's fault."""
    why: str
    ours: bool


def no_mesh(ran: dict[str, Any], out: Path) -> NoMesh | None:
    """What ended a run (its last words, kept beside the build in `out`, or what the platform says of its machine); None when the
    mesher ran to an end of its own."""
    from meshpipeline.contracts import last_words
    from meshpipeline.contracts.mesh_execution import MACHINE_LOST_KEY
    if ended := last_words.of(ran):
        (out / "native.json").write_text(json.dumps(ran, default=str), encoding="utf-8")
        return NoMesh(last_words.words(ended), False)
    if fault := machine_fault(ran):
        return NoMesh(not_run(fault, lost=bool(ran.get(MACHINE_LOST_KEY))), True)
    return None


def not_run(exc_or_words: BaseException | str, *, lost: bool = False) -> str:
    """The words of a case the mesh machine did not run; `lost`: it was taken away or stopped under the run."""
    why = f"{type(exc_or_words).__name__}: {exc_or_words}" if isinstance(exc_or_words, BaseException) else str(exc_or_words)
    return f"the mesh machine did not run the case ({why}): {OURS}" + (f". {LOST}" if lost else "")


def machine_fault(ran: dict[str, Any]) -> str:
    """What the platform said when the machine, not the mesher, failed; "" when the mesher ran."""
    from meshpipeline.contracts.mesh_execution import RC_INFRASTRUCTURE
    if int(ran.get("rc", 1)) != RC_INFRASTRUCTURE or ran.get("stopped"):
        return ""
    return (str(ran.get("log_tail") or "").strip().splitlines() or ["no words"])[-1][:300]


def not_measured(out: Path, why: str) -> str:
    """Mark a build whose mesh stands and whose measuring stopped; the words Opus reads."""
    (out / FILE).write_text(json.dumps({"why": why}), encoding="utf-8")
    return (f"the mesh was built but could not be measured ({why}): {OURS}. The mesh stands: they go on from it, and only "
            "the measuring runs again")


def measure(route: Any, out: Path, stall_s: float) -> str:
    """The mesh in `out` read by the route's own program, on a machine that holds it; "" when it was measured, else how that program
    ended. Its steps are on the run's live line as it says them."""
    from meshpipeline.contracts import mesh_progress
    from meshpipeline.engineer.routes.base import run_where_it_fits
    from meshpipeline.engines import child_says
    mesh_progress.report({"key": "measuring", "label": "measuring"})
    log = out / "measure.log"
    code, _s, tail = run_where_it_fits(route.module, ["measure", str(out / "job.json")], mesh=out, stall_s=stall_s, log=log, watch=out,
                                       reader=child_says.Reader(log))
    return child_says.ended_words(code, tail)


def measured(route: Any, out: Path, t0: float, stall_s: float) -> BuildResult:
    """The mesh in `out` measured by the route's own child, as a build. A measuring that stopped is a fault of ours."""
    from meshpipeline.engineer.routes.base import BuildResult
    made(out)
    why = measure(route, out, stall_s)
    try:
        res = json.loads((out / "result.json").read_text(encoding="utf-8"))
    except (OSError, ValueError):
        res = {}
    r = BuildResult.from_dict({"ok": False, **res, "build_id": out.name, "seconds": round(time.monotonic() - t0, 1)})
    if why:
        r.ok, r.ours, r.error = False, True, not_measured(out, why)
    else:
        (out / FILE).unlink(missing_ok=True)
    return r


def _plain(text: str, d: Path) -> dict[str, Any]:
    """What a build's job asks for: without its folder, the words of its commands and the cores of the machine it was written on. A setting
    that is empty asks for nothing: one a later version has does not make a finished mesh of the version before another one."""
    job = json.loads(text.replace(json.dumps(str(d))[1:-1], "<out>"))
    job["controls"] = [{k: v for k, v in c.items() if k not in _WORDS} for c in job.get("controls") or []]
    job["state"] = {k: v for k, v in (job.get("state") or {}).items() if v}
    return {k: v for k, v in job.items() if v and k not in _OF_THE_MACHINE}


def standing(out: Path, job: dict[str, Any]) -> Path | None:
    """The newest build that made the mesh of this very job and was not measured - `out` itself, when the worker that built it was
    lost there - or None."""
    now = _plain(json.dumps(job, default=str), out)
    marked = [d for d in out.parent.glob("*/") if (d / FILE).is_file()]
    for d in sorted(marked, key=lambda p: (p / FILE).stat().st_mtime, reverse=True):
        try:
            text = (d / "job.json").read_text(encoding="utf-8")
            mesh = Path(json.loads(text).get("polymesh") or d / "case" / "constant" / "polyMesh")
            if _plain(text, d) == now and (mesh / "owner").is_file():
                return d
        except (OSError, ValueError):
            continue
    return None


def left_to_measure(route: Any, out: Path, controls: list[dict[str, Any]], t0: float, stall_s: float) -> BuildResult | None:
    """The build in `out` measured, when its mesh was made with these commands and only that is missing; None: it makes its mesh."""
    try:
        job = json.loads((out / "job.json").read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return None
    if mesh_in(out) is None or standing(out, {**job, "controls": controls}) != out:
        return None
    go_on(out, out, {**job, "controls": controls})
    return measured(route, out, t0, stall_s)


def go_on(d: Path, out: Path, job: dict[str, Any]) -> None:
    """`out` as the build `d` left it before its measuring, its rows under the ids the commands have now."""
    was = json.loads((d / "job.json").read_text(encoding="utf-8")).get("controls") or []
    ids = {a.get("id"): b.get("id") for a, b in zip(was, job.get("controls") or [], strict=True)}
    if d != out:
        shutil.rmtree(out, ignore_errors=True)
        shutil.copytree(d, out, ignore=shutil.ignore_patterns(FILE, "spot.json", "measure.log"))
    (out / "job.json").write_text(json.dumps(job, default=str), encoding="utf-8")
    try:
        res = json.loads((out / "result.json").read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return
    res.update(res.pop(AS_MADE, None) or {})      # (a measuring that stopped half way had written on them)
    for r in res.get("applied") or []:
        r["id"] = ids.get(r.get("id"), r.get("id"))
    (out / "result.json").write_text(json.dumps(res, default=str), encoding="utf-8")
