"""A FAULT OF OURS IS NEVER A FAILURE OF OPUS'S SETTINGS, AND A MESH THAT WAS BUILT IS NEVER BUILT AGAIN. A mesh machine
that did not run a case says nothing about its commands: the same build, or the same fix, may run again as it is. A mesh that
was made and whose measuring stopped still stands in its build's folder: the same commands go on from it, and only the
measuring runs again."""
from __future__ import annotations

import json
import shutil
import time
from pathlib import Path
from typing import TYPE_CHECKING, Any

if TYPE_CHECKING:
    from meshpipeline.engineer.routes.base import BuildResult

#: in the folder of a build whose mesh stands and was not measured
FILE = "not_measured.json"
OURS = ("a fault on our side, not of these commands: nothing in them was judged. The same commands, or the same fix, may run "
        "again as they are")
#: what of a command does not change the mesh (session._effective, and a fix's own words)
_WORDS = ("id", "sources", "note", "warnings", "asked")
#: in a build's result.json: its rows and notes as its mesher left them, before the finished mesh was measured onto them
AS_MADE = "as_made"
#: how the note of a build that changes places of another's mesh starts (hexcore.rework_case)
ON_ANOTHERS = "the changes run on "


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


def not_run(exc_or_words: BaseException | str) -> str:
    """The words of a case the mesh machine did not run."""
    why = f"{type(exc_or_words).__name__}: {exc_or_words}" if isinstance(exc_or_words, BaseException) else str(exc_or_words)
    return f"the mesh machine did not run the case ({why}): {OURS}"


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


def measured(route: Any, out: Path, t0: float, stall_s: float) -> BuildResult:
    """The mesh in `out` measured by the route's own child, as a build. A measuring that stopped is a fault of ours."""
    from meshpipeline.contracts import mesh_progress
    from meshpipeline.engineer.routes.base import BuildResult, exit_words, run_child
    mesh_progress.report({"key": "measuring", "label": "measuring"})
    code, _s, tail = run_child(route.module, ["measure", str(out / "job.json")], stall_s=stall_s, log=out / "measure.log", watch=out)
    try:
        res = json.loads((out / "result.json").read_text(encoding="utf-8"))
    except (OSError, ValueError):
        res = {}
    r = BuildResult.from_dict({"ok": False, **res, "build_id": out.name, "seconds": round(time.monotonic() - t0, 1)})
    if code != 0:
        r.ok, r.ours, r.error = False, True, not_measured(out, f"{exit_words(code)}: {tail}")
    return r


def _plain(text: str, d: Path) -> dict[str, Any]:
    """A build's job without its folder and without the words of its commands."""
    job = json.loads(text.replace(json.dumps(str(d))[1:-1], "<out>"))
    job["controls"] = [{k: v for k, v in c.items() if k not in _WORDS} for c in job.get("controls") or []]
    return job


def standing(out: Path, job: dict[str, Any]) -> Path | None:
    """The newest build before `out` that made the mesh of this very job and was not measured, or None."""
    now = _plain(json.dumps(job, default=str), out)
    marked = [d for d in out.parent.glob("*/") if d != out and (d / FILE).is_file()]
    for d in sorted(marked, key=lambda p: (p / FILE).stat().st_mtime, reverse=True):
        try:
            text = (d / "job.json").read_text(encoding="utf-8")
            mesh = Path(json.loads(text).get("polymesh") or d / "case" / "constant" / "polyMesh")
            if _plain(text, d) == now and (mesh / "owner").is_file():
                return d
        except (OSError, ValueError):
            continue
    return None


def go_on(d: Path, out: Path, job: dict[str, Any]) -> None:
    """`out` as the build `d` left it before its measuring, its rows under the ids the commands have now."""
    was = json.loads((d / "job.json").read_text(encoding="utf-8")).get("controls") or []
    ids = {a.get("id"): b.get("id") for a, b in zip(was, job.get("controls") or [], strict=True)}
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
