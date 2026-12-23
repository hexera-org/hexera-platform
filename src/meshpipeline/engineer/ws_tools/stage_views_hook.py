# Responsibility: THE PICTURE OF EVERY STEP, AS THE STEP ENDS (Areen, 21 Dec: "build this as the pipeline steps
#   progress"): the part as a run's first build starts, the surface mesh the moment the mesher has made it (a mesher
#   that writes gmsh_prep.STAGE_SURFACE), and at a build's end - whichever route made it - its surface with quality, its
#   cut, its far field and its layers (render/stage_views). For each, Opus chooses the view (render/stage_looks). Of a
#   build that stopped: the steps it had finished, and the place it stopped at from the side Opus was shown it (no view is asked).
# Boundaries: hooks only. The work runs on its own thread (a big mesh's read never holds the run up) and the job's end
#   waits for it, bounded; nothing here ever fails a build or a turn. Only a finished step is ever kept, never a
#   partial mesh.
# Collaborates with: engineer/ws_registry.py (before_build, after_build, job_end), render/stage_views.py,
#   render/stage_looks.py, engineer/gmsh_prep.py (the surface file).
from __future__ import annotations

import asyncio
import json
import logging
import threading
import time
from pathlib import Path
from typing import Any

import numpy as np

from meshpipeline.engineer import ws_registry as R

logger = logging.getLogger(__name__)

#: how long a job's end waits for its views still being made
JOIN_S = 600.0
#: how often a running build is asked whether its surface is done
POLL_S = 2.0
_PENDING: dict[str, list[threading.Thread]] = {}
_RUNNING: dict[tuple[str, str], threading.Event] = {}
_PARTS: set[str] = set()
_LOCK = threading.Lock()


def _diag_of(folder: Path) -> float | None:
    try:
        got = json.loads((folder / "scene" / "scene.json").read_text(encoding="utf-8"))
        d = got.get("diag_mm") if isinstance(got, dict) else None
        return float(d) if isinstance(d, int | float) and d > 0 else None
    except (OSError, ValueError):
        return None


def _words(session: Any) -> str:
    t = getattr(session, "t", None)
    return str((t or {}).get("words") or "") if isinstance(t, dict) else ""


class Chooser:
    """Opus asked from a worker thread, on the loop the session runs on (the model client belongs to it). A step it gave
    no view for is asked for again (SL.TRIES); one still without a view is written in the run's picture record."""

    def __init__(self, job_id: str, words: str = "", loop: Any = None, *, build: str = "", folder: Path | None = None):
        self.job_id, self.words, self.loop, self.build, self.folder = job_id, words, loop, build, folder

    def __call__(self, sheets: list, box: list[float], steps: list[str]) -> dict:
        from meshpipeline.render import stage_looks as SL
        got: dict = {}
        why: list[str] = []
        for n in range(SL.TRIES):
            left = [s for s in steps if s not in got]
            if not left:
                break
            if self.loop is None or not self.loop.is_running():
                why.append("the run's loop had ended")
                break
            if n:
                time.sleep(POLL_S * n)
            fut = asyncio.run_coroutine_threadsafe(
                SL.ask(sheets, box, left, words=self.words, job_id=self.job_id, why=why), self.loop)
            try:
                got.update(fut.result(SL.WAIT_S + 5))
            except Exception as exc:  # noqa: BLE001 - asked again, else the page's own framing
                fut.cancel()
                why.append(f"{type(exc).__name__}: {exc}"[:300])
        left = [s for s in steps if s not in got]
        if left and self.folder is not None:
            from meshpipeline.render.stage_views import note
            note(self.job_id, self.build, "no view chosen", self.folder, steps=left, why=why)
        return got


def _go(job_id: str, name: str, folder: Path, fn: Any, *args: Any, **kw: Any) -> threading.Thread:
    def run() -> None:
        try:
            fn(*args, **kw)
        except Exception as exc:  # noqa: BLE001 - a picture, never the run
            logger.warning("stage views: %s of job %s was not kept", name, job_id, exc_info=True)
            from meshpipeline.render.stage_views import note, why_of
            note(job_id, name, "not kept", folder / "stage_views", why=why_of(exc))
    # (not a daemon: the process waits for it at exit)
    th = threading.Thread(target=run, name=f"stage-views-{name}", daemon=False)
    with _LOCK:
        _PENDING.setdefault(job_id, []).append(th)
    th.start()
    return th


def start(job_id: str, build: dict, folder: Path, choose: Any = None) -> threading.Thread | None:
    """The finished build's views, made on their own thread."""
    if not job_id or not build.get("ok") or not build.get("mesh_path"):
        return None
    from meshpipeline.render.stage_views import keep_build
    return _go(job_id, str(build.get("id")), folder, keep_build, job_id, dict(build), folder / "stage_views",
               diag_mm=_diag_of(folder), choose=choose)


def _stopped(job_id: str, build: dict, folder: Path, out: Path, spot: dict, step: Any) -> None:
    """A STOPPED BUILD'S PICTURES (Areen, 22 Dec): the place it stopped at, on what it left; and the steps it had finished, from
    its whole mesh where it kept one, else its wall."""
    from meshpipeline.engineer import spot_pictures as SP
    from meshpipeline.render import stage_views as SV
    bid, views = str(build.get("id")), folder / "stage_views"
    places = [p for p in spot.get("places") or [] if p.get("at_mm")] or [{"at_mm": p} for p in spot.get("at_mm") or []] \
        or [p for p in spot.get("faults_of_that_surface") or [] if p.get("at_mm")]
    made: dict[str, Any] = {}
    if places:
        with np.load(folder / "scene" / "scene.npz") as z:
            X, T = z["X"], z["T"]
        P = X[np.unique(T)]
        way = SP.side_of(max(places, key=lambda p: int(p.get("how_many") or 1))["at_mm"], [*P.min(axis=0), *P.max(axis=0)])
        up = np.array([0.0, 0.0, 1.0]) - way[2] * way
        up = up / np.linalg.norm(up) if np.linalg.norm(up) > 1e-6 else np.array([0.0, 1.0, 0.0])
        left = SP.surface_of(out, spot, step)
        skin = left[:2] if left is not None and len(left[1]) else (X, T)
        got = SV.stopped(skin[0], skin[1], places,
                         {"dir": [round(float(v), 5) for v in way], "up": [round(float(v), 5) for v in up]})
        made.update({"stop": got} if got else {})
    whole = next((p for p in (out / "case" / "constant" / "polyMesh", out / "mesh.msh") if p.exists()), None) \
        if spot.get("finished_mesh_kept") or spot.get("mesh_stands") else None
    if whole is None and (wall := SP.wall_of(out, spot, step)) is not None and len(wall[1]):
        made["surface"] = SV.wall(*wall)
    kept = SV.store_views(job_id, bid, made, views) if made else {}
    SV.note(job_id, bid, "stopped: kept" if kept else "stopped: nothing to picture", views, views=sorted(kept), places=len(places))
    if whole is not None:
        from meshpipeline.render import stage_views_apart
        stage_views_apart.keep(job_id, build, whole, views, diag_mm=_diag_of(folder))


def _part(job_id: str, folder: Path, choose: Any) -> None:
    """How the CAD steps are pictured: the part's own surface, from the scene Opus plans on."""
    from meshpipeline.render import stage_looks as SL
    from meshpipeline.render.stage_views import _box
    with np.load(folder / "scene" / "scene.npz") as z:
        X, T = z["X"], z["T"]
    P, tri, _bad = SL._tris(X, T.reshape(-1), np.full(len(T), 3, np.int64), 24_000)
    box = _box(X[np.unique(T)])
    SL.keep(job_id, SL.PART, choose([("the part from the numbered sides", SL.sheet_of(P, tri))], box, ["cad"]), folder / "stage_views")


def _surface(job_id: str, build_id: str, folder: Path, ended: threading.Event, choose: Any) -> None:
    """The surface mesh as soon as the mesher has it, while the volume is made (nothing when it never says so)."""
    from meshpipeline.engineer.gmsh_prep import STAGE_SURFACE
    from meshpipeline.render.stage_views import keep_surface
    path = folder / "builds" / build_id / STAGE_SURFACE
    t0 = time.time()
    while not ended.wait(POLL_S):
        if path.exists() and path.stat().st_mtime >= t0 - 1:
            keep_surface(job_id, build_id, path, folder / "stage_views", choose=choose, still=lambda: not ended.is_set())
            return


def wait(job_id: str, timeout: float = JOIN_S) -> None:
    with _LOCK:
        ths = _PENDING.pop(job_id, [])
        for key in [k for k in _RUNNING if k[0] == job_id]:
            _RUNNING.pop(key).set()
        _PARTS.discard(job_id)
    end = time.monotonic() + timeout
    for th in ths:
        th.join(max(0.0, end - time.monotonic()))


def _chooser(session: Any, job: str, build: str) -> Chooser:
    return Chooser(job, _words(session), asyncio.get_running_loop(), build=build,
                   folder=Path(session.dir) / "stage_views")


@R.hook("before_build")
async def watch_steps(session: Any, build_id: str) -> None:
    job = str(getattr(session, "job_id", "") or "")
    if not job:
        return
    folder, choose = Path(session.dir), _chooser(session, job, str(build_id))
    ended = threading.Event()
    with _LOCK:
        first = job not in _PARTS
        _PARTS.add(job)
        _RUNNING[(job, str(build_id))] = ended
    if first:
        _go(job, "part", folder, _part, job, folder, _chooser(session, job, "part"))
    _go(job, f"{build_id}-surface", folder, _surface, job, str(build_id), folder, ended, choose)


@R.hook("after_build")
async def keep_stage_views(session: Any, build: dict) -> None:
    job = str(build.get("job_id") or "")
    with _LOCK:
        ended = _RUNNING.pop((job, str(build.get("id"))), None)
    if ended is not None:
        ended.set()
    folder = Path(session.dir)
    if job and not build.get("ok") and not build.get("stopped"):
        # (what stopped, and where, is what Opus is told: session._stopped_at)
        at = session._stopped_at(str(build.get("id"))) if hasattr(session, "_stopped_at") else None
        if at is not None:
            _go(job, f"{build.get('id')}-stop", folder, _stopped, job, dict(build), folder, folder / "builds" / at[0], dict(at[1]), at[2])
        return
    start(job, build, folder, _chooser(session, job, str(build.get("id"))))


@R.hook("job_end")
async def stage_views_done(job_id: str, session_id: str) -> None:
    await asyncio.to_thread(wait, str(job_id))
