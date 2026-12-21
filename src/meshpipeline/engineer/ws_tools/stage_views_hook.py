# Responsibility: THE LIGHT STAGE VIEWS AFTER EVERY BUILD (v3 Pipeline, "no empty stage boxes"): as each engineer build
#   ends - whichever route made it (gmsh FEA, hex core, snappyHexMesh, cfMesh, VMTK: every route's build reaches the
#   session's after_build point with its record's mesh_path) - its surface with quality, its cut, its far field and its
#   layers are made and stored (engineer/stage_views), so every round's steps have their own picture.
# Boundaries: a hook only. The work runs on its own thread (a big mesh's read never holds the run up) and the job's end
#   waits for it, bounded; nothing here ever fails a build or a turn.
# Collaborates with: engineer/ws_registry.py (after_build, job_end), engineer/stage_views.py.
from __future__ import annotations

import json
import logging
import threading
from pathlib import Path
from typing import Any

from meshpipeline.engineer import ws_registry as R

logger = logging.getLogger(__name__)

#: how long a job's end waits for its views still being made
JOIN_S = 600.0
_PENDING: dict[str, list[threading.Thread]] = {}
_LOCK = threading.Lock()


def _diag_of(folder: Path) -> float | None:
    try:
        got = json.loads((folder / "scene" / "scene.json").read_text(encoding="utf-8"))
        d = got.get("diag_mm") if isinstance(got, dict) else None
        return float(d) if isinstance(d, int | float) and d > 0 else None
    except (OSError, ValueError):
        return None


def start(job_id: str, build: dict, folder: Path) -> threading.Thread | None:
    """The build's views made on their own thread (not a daemon: the process waits for them at exit)."""
    if not job_id or not build.get("ok") or not build.get("mesh_path"):
        return None
    from meshpipeline.engineer.stage_views import keep_build
    th = threading.Thread(target=keep_build, args=(job_id, dict(build), folder / "stage_views"),
                          kwargs={"diag_mm": _diag_of(folder)}, name=f"stage-views-{build.get('id')}", daemon=False)
    with _LOCK:
        _PENDING.setdefault(job_id, []).append(th)
    th.start()
    return th


def wait(job_id: str, timeout: float = JOIN_S) -> None:
    import time
    with _LOCK:
        ths = _PENDING.pop(job_id, [])
    end = time.monotonic() + timeout
    for th in ths:
        th.join(max(0.0, end - time.monotonic()))


@R.hook("after_build")
async def keep_stage_views(session: Any, build: dict) -> None:
    start(str(build.get("job_id") or ""), build, Path(session.dir))


@R.hook("job_end")
async def stage_views_done(job_id: str, session_id: str) -> None:
    import asyncio
    await asyncio.to_thread(wait, str(job_id))
