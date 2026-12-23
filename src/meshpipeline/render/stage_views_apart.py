# Responsibility: The step pictures of the whole mesh a STOPPED build kept, read and made in a process of its own while the run
#   goes on, and only where the worker has the room for it and for the next fix: a missing picture is fine, a lost run is not.
# Owns: that process, the room it needs (needs) and may hold, how it is watched, and the note of why there are no pictures.
# Boundaries: what the pictures are is render/stage_views.payloads'; here they are only made apart, read back and stored. Never
#   raises for a picture; a run that was given up (contracts/execution_guard) still stops it.
# Collaborates with: engineer/ws_tools/stage_views_hook.py (asks for them), render/stage_views.py, sandbox/safe_exec.py (the
#   guarded child), sandbox/liveness.py (what it holds).
"""WHERE AND WHY (22 Dec): the mesh is made on the mesh machine, and read here, on the worker (16 GB), where the next fix's mesh is
measured too. On a mesh of 6.0 M cells (0.75 GB of files) the reading peaked at 5.0 GB and the measuring at 8.6 GB."""
from __future__ import annotations

import json
import logging
import os
import sys
import tempfile
import threading
from collections.abc import Mapping
from pathlib import Path
from typing import Any

from meshpipeline.render import stage_views as SV

logger = logging.getLogger(__name__)

#: memory per byte of the mesh's files: what making its pictures takes (measured: 6.6 on 6.0 M cells, mostly tetrahedra, 4.2 on
#: 22.9 M, mostly hexahedra) and what measuring the next fix's mesh of this size takes beside it (11.5 on the 6.0 M)
READS, MEASURES = 8.0, 12.0
#: what the process holds before it has read anything: Python and its libraries
EMPTY = 1e9
#: how often what it holds is read, seconds
_LOOK_S = 0.25
#: the first to go should the machine itself run short (the kernel's own scale, its last step)
_FIRST_TO_GO = 1000
#: one mesh is read at a time: two that each found the room free would take it twice
_ONE = threading.Lock()


def needs(mesh: Path) -> tuple[float, float]:
    """(what the reading may hold, that and the next fix's measuring beside it), bytes."""
    size = sum(f.stat().st_size for f in ([mesh] if mesh.is_file() else mesh.glob("*")) if f.is_file())
    return EMPTY + READS * size, EMPTY + (READS + MEASURES) * size


def keep(job_id: str, build: Mapping[str, Any], mesh: Path, folder: Path, *, diag_mm: float | None = None) -> dict[str, int]:
    """stage_views.keep_build for the whole mesh a stopped build kept: {name: bytes} stored; {} with the reason noted."""
    with _ONE:
        return _keep(job_id, build, mesh, folder, diag_mm)


def _keep(job_id: str, build: Mapping[str, Any], mesh: Path, folder: Path, diag_mm: float | None) -> dict[str, int]:
    from meshpipeline.engineer.routes.base import STALL_S
    from meshpipeline.sandbox.liveness import sample_tree
    from meshpipeline.sandbox.safe_exec import MemoryExpired, StalledExpired, StoppedByWatch, run_guarded
    bid = str(build.get("id") or "")
    may_hold, both = needs(mesh)
    free = SV._free_bytes()
    if free is not None and free < both:
        SV.note(job_id, bid, "not kept", folder, why=f"its pictures and the next fix take up to {both / 1e9:.1f} GB of memory, and "
                                                     f"{free / 1e9:.1f} GB were free")
        return {}
    folder.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory(prefix="stage_views_", dir=folder) as tmp:
        here = Path(tmp)

        def too_much() -> str | None:
            try:
                tree = sample_tree(int((here / "pid").read_text()))
            except (OSError, ValueError):
                return None                 # (it has not begun)
            return "memory" if tree is not None and tree.rss_bytes > may_hold else None
        (here / "ask.json").write_text(json.dumps({"mesh": str(mesh.resolve()), "diag_mm": diag_mm,
                                                   "asked": SV.asked_layers(build.get("controls"))}))
        try:
            done = run_guarded([sys.executable, "-m", __name__, str(here)], stall_s=STALL_S, poll_s=_LOOK_S, watch=too_much,
                               env=_env(), capture_output=True, text=True, errors="replace")
        except (StoppedByWatch, MemoryExpired):
            why = f"its pictures needed more than the {may_hold / 1e9:.1f} GB they may hold"
        except StalledExpired:
            why = "the program that makes them stood still"
        else:
            made = {n: json.loads((here / f"{n}.json").read_text()) for n in SV.FILES if (here / f"{n}.json").is_file()} \
                if done.returncode == 0 else {}
            if made:
                kept = SV.store_views(job_id, bid, made, folder)
                SV.note(job_id, bid, "kept" if kept else "not kept", folder, views=sorted(kept))
                return kept
            logger.warning("stage views apart: %s", f"{done.stdout or ''}{done.stderr or ''}"[-3000:])
            why = "it was ended for want of memory" if done.returncode == -9 else f"its program ended with {done.returncode}"
    SV.note(job_id, bid, "not kept", folder, why=why)
    return {}


def _env() -> dict[str, str]:
    """This process's environment and this checkout's package root."""
    from meshpipeline.engines.fea_driver import shell_env
    env = shell_env()
    env["PYTHONPATH"] = os.pathsep.join([str(Path(__file__).resolve().parents[2]), env.get("PYTHONPATH", "")]).rstrip(os.pathsep)
    return env


def _child(here: Path) -> int:
    """The process's side: the mesh in, its payloads out."""
    (here / "pid.new").write_text(str(os.getpid()))
    (here / "pid.new").replace(here / "pid")
    logging.basicConfig(level=logging.INFO)
    try:
        Path("/proc/self/oom_score_adj").write_text(str(_FIRST_TO_GO))
        os.nice(10)                         # (the run goes first)
    except OSError:
        pass                                # (no such scale here: it is watched all the same)
    ask = json.loads((here / "ask.json").read_text())
    mesh = Path(ask["mesh"])
    v = SV.read_build(mesh, scale_hint=ask["diag_mm"])
    if v is None:
        return 0
    for name, payload in SV.payloads(v, polymesh=mesh if mesh.name == "polyMesh" else None, asked=ask["asked"]).items():
        (here / f"{name}.new").write_text(json.dumps(payload, separators=(",", ":")))
        (here / f"{name}.new").replace(here / f"{name}.json")
    return 0


__all__ = ["keep", "needs"]

if __name__ == "__main__":  # pragma: no cover - the child process
    raise SystemExit(_child(Path(sys.argv[1])))
