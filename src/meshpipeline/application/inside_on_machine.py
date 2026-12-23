# Responsibility: THE INSIDE OF A DELIVERED FLOW MESH TOO LARGE FOR THE WORKER, ASKED OF THE MESH MACHINE: which machine, the
#   wait for it, and what the build's mark says of it meanwhile and after.
# Owns: when a finished delivery asks for it (after_hand_over) and when the page's request does (begin).
# Boundaries: what runs there is engines/inside_job's, and it puts the file with the build itself: a worker that goes away
#   meanwhile costs nothing. Whose machine it is, and that the next Proceed takes a conversation's back at once, is the mesh
#   executor's (contracts/mesh_execution.run_aside).
# Collaborates with: application/flow_inside.py (a delivery), application/build_inside.py (the page's request).
from __future__ import annotations

import logging
import tempfile
import threading
from collections.abc import Mapping
from datetime import timedelta
from pathlib import Path
from typing import Any

from meshpipeline.application import build_mesh as BM
from meshpipeline.application import flow_inside
from meshpipeline.application.build_mesh import BuildMesh
from meshpipeline.contracts import mesh_execution as ME
from meshpipeline.engines import inside_job

logger = logging.getLogger(__name__)

NOT_HAD = "The machine that cuts a mesh of this size open could not be had just now."


def after_hand_over(m: BuildMesh, size: Mapping[str, int], over: threading.Event) -> None:
    """The file of the build just delivered, once its worker's task is over: its conversation's machine is free by then,
    until the next Proceed takes it back. With none up, or taken back, it is made when it is asked for, as every file of a
    study's builds is: nobody looks at all of them."""
    if m.job_id:
        _make(m, size, over)
    else:
        flow_inside.mark(m, {"large": dict(size), "lost": True})


def begin(m: BuildMesh, size: Mapping[str, int]) -> None:
    """The page asked for it: begun on a thread of its own, for the worker's next task never waits for a machine."""
    flow_inside.mark(m, {"large": dict(size)})
    threading.Thread(target=_make, args=(m, size), daemon=True, name=f"flow-inside-machine-{m.label}").start()


def _make(m: BuildMesh, size: Mapping[str, int], over: threading.Event | None = None) -> None:
    """...of a mesh being delivered, whose task is over with `over`; None: the page waits for it."""
    from meshpipeline.application.build_inside import not_made
    said: Mapping[str, Any] = {}
    try:
        with flow_inside.beating(m, {"large": dict(size)}):
            if over is not None:
                over.wait()
            session = _session_of(m)
            if session or over is None:
                said = _run(m, size, session, only_there=over is not None)
            if over is None and session and said.get("given_way"):
                said = _run(m, size, "")
    except Exception:  # noqa: BLE001 - LOCAL FIX, NEVER FATAL: it is asked for again
        logger.warning("flow inside: %s was not made on a machine", m.label, exc_info=True)
    if said.get("inside"):
        logger.info("flow inside: %s kept, made on %s: %s", m.label,
                    (said.get("ran_on") or {}).get("machine") or "the mesh job", said["inside"])
    elif said.get("rc") == 0:
        flow_inside.mark(m, {"none": flow_inside.NOT_MADE})
    else:
        logger.warning("flow inside: %s was not made on a machine: %s", m.label,
                       "its conversation meshes again" if said.get("given_way") else str(said.get("log_tail"))[:300])
        flow_inside.mark(m, {"large": dict(size), "lost": True})
        if over is None:
            not_made(m, NOT_HAD)


def _session_of(m: BuildMesh) -> str:
    from meshpipeline.persistence.repositories.native_submission_repository import session_of
    try:
        return session_of(m.job_id) if m.job_id else ""
    except Exception:  # noqa: BLE001 - then on a machine of its own
        logger.warning("flow inside: whose conversation %s is of was not read", m.label, exc_info=True)
        return ""


def _run(m: BuildMesh, size: Mapping[str, int], session: str, *, only_there: bool = False) -> dict[str, Any]:
    from meshpipeline.application.build_inside import case_key
    from meshpipeline.contracts import mesh_machine as MM
    from meshpipeline.contracts.native_time import wall_s
    from meshpipeline.engines.flow_section import INSIDE_FILE
    machine = MM.choose(process_gib=size["bytes"] / 2 ** 30, why="cell count",
                        workspace_gib=size["cells"] * MM.FLOW_FILE_BYTES_PER_CELL / 2 ** 30)
    store, wall = BM._store(), wall_s(machine)
    life = timedelta(seconds=2 * wall)          # (the run's own time, and as long again to have its machine)
    with tempfile.TemporaryDirectory(prefix="flow_inside_sent_") as tmp:
        ws = Path(tmp) / "ws"
        ws.mkdir()
        MM.write(ws, machine)
        inside_job.pack(ws, case=store.create_download_url(object_key=case_key(m), expires_in=life),
                        to=store.create_upload_url(object_key=m.key(INSIDE_FILE), expires_in=life))
        return ME.run_aside(ws, engine=inside_job.NAME, timeout=wall, session_id=session, only_there=only_there)


__all__ = ["NOT_HAD", "after_hand_over", "begin"]
