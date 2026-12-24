# Responsibility: THE MESHES A RUN CAN GIVE NOW, FOR THE PAGE'S OWN BUTTON (23 Dec: nobody knew they could ask for one in the
#   chat): which finished meshes of a run going on can be taken, the run's own best first, and the user's press as the same mark
#   Opus's tool writes. For a single run and for one build of a study or family alike.
# Owns: how a ready mesh is told on the page (rows: its name, its count, its worst value, what it misses), and the press (take).
# Boundaries: it ranks nothing: the first is the build the run holds for its best (Opus's choice where it made one), as the run
#   itself takes it (engineer/session._ready_taken). It stops nothing: the run reads the mark (engineer/ready_mesh). Whose the
#   run is was checked by the caller (api/v1/workspace/ready_meshes).
# Collaborates with: engineer/ready_mesh.py (the mark, the words), engineer/build_trace.py (the run's trace, which says what is
#   ready), application/run_state.py (whether a job goes on), application/study_service.py (whether a study's build does).
from __future__ import annotations

import asyncio
import logging
from collections.abc import Mapping
from dataclasses import dataclass
from typing import Any

from meshpipeline.engineer import ready_mesh as RM

logger = logging.getLogger(__name__)

#: what the run is told of the press, where Opus's tool gives the user's own words
PRESSED = 'they pressed "Use this mesh" on the page'
#: a mesh's worst value, the first that was measured: (key in its quality, key of its name and unit)
_WORST = (("min", "worst_shape"), ("max_non_ortho", "max_non_ortho"), ("max_skewness", "max_skewness"))


class NotReady(ValueError):
    """The build named is no ready mesh of this run."""


@dataclass(frozen=True)
class Run:
    """A run a mesh can be taken from: `key` is what its trace and its mark are kept under (its job's id, or a study
    build's own - artifact_keys.study_run), `job` its job when it has one."""

    key: str
    session_id: str
    job: str = ""


def _m(v: Any) -> Mapping[str, Any]:
    return v if isinstance(v, Mapping) else {}


def _worst(quality: Mapping[str, Any]) -> str:
    """"worst shape 0.23": the mesh's worst value under the name the page's plots give it; "" when none was measured."""
    from meshpipeline.application.build_ledger_data import field_info
    for key, field in _WORST:
        v = quality.get(key)
        if isinstance(v, int | float) and not isinstance(v, bool):
            f = field_info(field)
            label = f["label"][:1].lower() + f["label"][1:]
            return f"{label} {v:.2f}" if field == "worst_shape" else f"{label} {v:.3g}{f['unit']}"
    return ""


def misses_of(row: Mapping[str, Any]) -> list[str]:
    """What a ready mesh misses, each in the words the run's end has for it (asked_by.miss_words), then what the product's check
    says of it. Not what Opus only set for itself (nobody asked for it), nor what holds."""
    said = [_m(m) for m in row.get("said_with_it") or []]
    out = [str(m["words"]).rstrip(". ") for m in said if m.get(RM.NOT_JOINED)]           # (before anything else of the mesh)
    out += [str(m["said"]) for m in map(_m, row.get("misses") or []) if m.get("said") and not m.get("your_own_target")]
    out += [str(m["what"]).rstrip(". ") for m in said
            if m.get("what") and not m.get("holds") and not m.get("not_judged") and not m.get(RM.NOT_JOINED)]
    return list(dict.fromkeys(out))


def rows(trace: Mapping[str, Any]) -> list[dict[str, Any]]:
    """The ready meshes of a run as the page lists them, from its trace, each by its build's name in the Pipeline: the one the
    run holds for its best first (the last ready one while that is not ready, as the run takes it), then the others, newest
    first. Pure."""
    from meshpipeline.application.build_graph import FIRST, names_of
    ready = [r for r in map(_m, trace.get("ready") or []) if r.get("build")]
    if not ready:
        return []
    made = [_m(b) for b in trace.get("builds") or []]
    built = {str(b.get("id")): (name, b) for name, b in zip(names_of(made), made, strict=True)}
    ids = [str(r["build"]) for r in ready]
    best = str(trace.get("best") or "") if str(trace.get("best") or "") in ids else ids[-1]
    out = []
    newest = ready[::-1]
    for r in sorted(newest, key=lambda r: str(r["build"]) != best):
        bid = str(r["build"])
        name, b = built.get(bid, (FIRST, {}))
        count = r.get("elements")
        noun = "cells" if b.get("cfd") else "elements"
        out.append({k: v for k, v in {
            "build": bid, "name": name, "best": bid == best,
            "count": f"{int(count):,} {noun}" if isinstance(count, int | float) and count else None,
            "worst": _worst(_m(r.get("quality"))), "misses": misses_of(r),
            "meets_all": bool(r.get("meets_everything_asked")),
        }.items() if v not in (None, "")})
    return out


async def _now(run: Run) -> tuple[bool, dict[str, Any]]:
    """(whether a mesh of the run can still be taken, its trace as far as it is this machine's)."""
    from meshpipeline.application import build_graph as BG
    if run.job:
        from meshpipeline.application import run_state as RS
        state, trace, _log = await RS.read(run.session_id, run.job)
    else:
        kept = await asyncio.to_thread(BG.read_trace, run.key)
        state, trace = {}, kept or {}
    return state.get("going") is not False and not trace.get("done") and not trace.get("reporting"), dict(trace)


async def _mark(run: Run) -> dict[str, Any] | None:
    try:
        return await asyncio.to_thread(RM.taken, run.key)
    except Exception:  # noqa: BLE001 - the mark is written once: a second press changes nothing
        logger.warning("take mesh: whether one was taken could not be read - run=%s", run.key, exc_info=True)
        return None


def _taken(mark: Mapping[str, Any], trace: Mapping[str, Any]) -> dict[str, Any]:
    failed = _m(trace.get("choice_failed"))       # (their mesh failed the last check: engineer/session._choice_failed)
    return {"meshes": [], "over": True, "build": str(mark.get("build") or ""),
            "says": failed.get("says") if failed and failed.get("build") == mark.get("build")
            else RM.LINES["stopped" if mark.get("why") == RM.BY_STOP else "taken"]}


def _nothing_to_take(can: bool, trace: Mapping[str, Any]) -> dict[str, Any]:
    return {"meshes": [], "over": not can, **({"says": RM.LINES["chosen"]} if trace.get("reporting") else {})}


async def offered(run: Run) -> dict[str, Any]:
    """{meshes, over, build?, says?}: the ready meshes the user could take now. `over`: no build runs any more in this run - the
    user took one (`build`), Opus chose the one that goes out, or the run ended; `says` is then the line for it."""
    can, trace = await _now(run)
    if (can or trace.get("reporting")) and (mark := await _mark(run)):
        return _taken(mark, trace)
    return {"meshes": rows(trace), "over": False} if can else _nothing_to_take(can, trace)


async def take(run: Run, build: str = "") -> dict[str, Any]:
    """THE USER TAKES A READY MESH: `build`, or the run's best. The mark is the one Opus's tool writes, so the run stops its
    build and ends as always. A second press answers the first one's; a press after the run chose or ended changes nothing.
    NotReady when `build` is no ready mesh of it."""
    can, trace = await _now(run)
    if (can or trace.get("reporting")) and (mark := await _mark(run)):
        return _taken(mark, trace)
    listed = rows(trace) if can else []
    if not listed:
        return _nothing_to_take(can, trace)
    if build and build not in {r["build"] for r in listed}:
        raise NotReady(build)
    mark = await asyncio.to_thread(RM.ask, run.key, build=build or listed[0]["build"], words=PRESSED, why=RM.BY_BUTTON)
    logger.info("take mesh: the user took %s of run %s (first asked: %s)", mark.get("build"), run.key, mark.get("first"))
    return _taken(mark, trace)


async def run_of(row: Mapping[str, Any], session_id: str) -> Run | None:
    """The run that makes the build `row` of the part's list: its job, or the study worker on it now. None when nothing is
    making it."""
    if row.get("job_id"):
        return Run(str(row["job_id"]), session_id, job=str(row["job_id"]))
    if not row.get("study_id"):
        return None
    from meshpipeline.application import study_service as SS
    from meshpipeline.artifact_keys import study_run
    got = await asyncio.to_thread(SS.worker_brief, str(row["study_id"]), int(row["number"]))
    if not got or got.get("state") != "working":
        return None
    return Run(study_run(str(row["study_id"]), int(row["number"]), int(got["attempt"])), session_id)


__all__ = ["PRESSED", "NotReady", "Run", "misses_of", "offered", "rows", "run_of", "take"]
