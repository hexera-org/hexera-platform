# Responsibility: The distance to the CAD of a mesh's drawn faces, measured in a process of its own with a memory limit, so
#   that nothing the CAD kernel or VTK does with a part can take the delivery down with it: the mesh goes out without this
#   one measure, and one line says why.
# Owns: that process, what it may hold (HOLDS), how it is watched, and the words for a distance that was not measured.
# Boundaries: how the distance is measured is render/surface_extras.cad_gaps'; here it is only run and read back. Never
#   raises for a measure that did not come; a run that was given up (contracts/execution_guard) is still stopped by it.
# Collaborates with: render/surface_extras.py (gaps_of_faces calls `measured`, and is what the process runs),
#   sandbox/safe_exec.py (the guarded child), sandbox/liveness.py (what it holds).
"""WHY A PROCESS OF ITS OWN (22 Dec): a CAD in millimetres was drawn with a chord in metres, a thousand times too fine.
OpenCASCADE filled the worker's 16 GB in 24 s, the kernel ended the worker, and a good mesh of 113,000 cells never came.
The drawing is bounded before it starts now (engines/cad_fidelity.drawn_within); this is for the part nobody thought of."""
from __future__ import annotations

import json
import logging
import os
import sys
import tempfile
from pathlib import Path

import numpy as np

logger = logging.getLogger(__name__)

#: the share of the memory that is free as it starts which the measure may hold: the view, the downloads and the file for
#: Section are made beside it
HOLDS = 0.5
#: how often what it holds is read, seconds: the kernel's drawing takes under a gigabyte in one
_LOOK_S = 0.25
#: the first to go should the machine itself run short (the kernel's own scale, its last step)
_FIRST_TO_GO = 1000


def measured(places_m: np.ndarray, workspace, *, flow: str, cell_m: float) -> tuple[np.ndarray, dict]:
    """surface_extras.cad_gaps(places_m, ...), made in a process of its own: (gap per place in mm, metadata). Where that
    process ran out of its memory, crashed or stood still: (all NaN, {"not_measured": why, in words})."""
    from meshpipeline.engineer.routes.base import STALL_S
    from meshpipeline.engines.cfd_exports import free_bytes
    from meshpipeline.sandbox.liveness import sample_tree
    from meshpipeline.sandbox.safe_exec import MemoryExpired, StalledExpired, StoppedByWatch, run_guarded
    none = np.full(len(places_m), np.nan)
    may_hold = HOLDS * free_bytes()
    with tempfile.TemporaryDirectory(prefix="cad_distance_") as tmp:
        here = Path(tmp)

        def too_much() -> str | None:
            try:
                tree = sample_tree(int((here / "pid").read_text()))
            except (OSError, ValueError):
                return None                 # (it has not begun)
            return "memory" if tree is not None and tree.rss_bytes > may_hold else None
        np.save(here / "places.npy", np.asarray(places_m, dtype=np.float64))
        (here / "ask.json").write_text(json.dumps({"workspace": str(Path(workspace).resolve()), "flow": flow,
                                                   "cell_m": float(cell_m), "may_hold": may_hold}))
        room = f"{may_hold / 2**30:.1f} GB of memory"
        try:
            done = run_guarded([sys.executable, "-m", __name__, str(here)], stall_s=STALL_S, poll_s=_LOOK_S,
                               watch=too_much, env=_env(), capture_output=True, text=True, errors="replace")
        except (StoppedByWatch, MemoryExpired):
            why = f"it needed more than the {room} there was for it"
        except StalledExpired:
            why = "its program stood still"
        else:
            if (here / "info.json").is_file():
                return np.load(here / "gaps.npy"), json.loads((here / "info.json").read_text())
            logger.warning("cad distance: %s", f"{done.stdout or ''}{done.stderr or ''}"[-3000:])
            why = (f"it was ended for want of memory ({room})" if done.returncode == -9 else
                   f"its program ended with {done.returncode}")
    logger.warning("cad distance: not measured: %s", why)
    return none, {"not_measured": f"The distance to the CAD was not measured for the 3D view: {why}. The mesh is not affected."}


def _env() -> dict[str, str]:
    """This process's environment and this checkout's package root."""
    from meshpipeline.engines.fea_driver import shell_env
    env = shell_env()
    env["PYTHONPATH"] = os.pathsep.join([str(Path(__file__).resolve().parents[2]), env.get("PYTHONPATH", "")]).rstrip(os.pathsep)
    return env


def _child(here: Path) -> int:
    """The process's side: the places in, their distances out (info.json last: it says they are whole)."""
    (here / "pid.new").write_text(str(os.getpid()))
    (here / "pid.new").replace(here / "pid")
    logging.basicConfig(level=logging.INFO)
    try:
        Path("/proc/self/oom_score_adj").write_text(str(_FIRST_TO_GO))
    except OSError:
        pass                                # (no such scale here: it is watched all the same)
    from meshpipeline.render import surface_extras as SX
    ask = json.loads((here / "ask.json").read_text())
    gaps, info = SX.cad_gaps(np.load(here / "places.npy"), ask["workspace"], flow=ask["flow"], cell_m=ask["cell_m"],
                             room_bytes=ask["may_hold"] / 2)       # (the places and their search take the rest)
    np.save(here / "gaps.npy", gaps)
    (here / "info.new").write_text(json.dumps(info))
    (here / "info.new").replace(here / "info.json")
    return 0


__all__ = ["HOLDS", "measured"]

if __name__ == "__main__":  # pragma: no cover - the child process
    raise SystemExit(_child(Path(sys.argv[1])))
