# Responsibility: THE PART'S SURFACE IN TRIANGLES, DRAWN ONCE, WHEN SOMEBODY ASKS FOR IT. A run stages the part itself (its CAD, in the
#   unit written beside it); a mesh is made of that. The triangles serve who measures or meshes on them (a flow's plan, Snappy's
#   surface, a wall wrapped from the file, the closing at the openings), and the first of them has them drawn. (23 Dec: a wheel of
#   2,000 faces stood six minutes at a drawing of 706 MB that no FEA mesh is made from, before Opus was asked anything.)
# Owns: the surface's name in a run's folder and a build's case, which staged CAD it is drawn from and in what unit, and the drawing
#   of it, in a program of its own: a file the CAD kernel dies on never takes the run with it.
# Boundaries: an uploaded triangle file IS its surface (cad/staging writes it) and is never drawn here. How fine it is drawn is
#   cad/cad_tessellate's.
# Collaborates with: cad/staging.py (stages the part), cad/cad_tessellate.py (draws), cad/flow_cad.py (the CAD kept beside a flow
#   run's case, and its unit), engines/gmsh/gmsh_runner.py (the solid staged in metres).
from __future__ import annotations

import fcntl
import logging
import os
import sys
import tempfile
from pathlib import Path

logger = logging.getLogger(__name__)

#: the part's surface, in metres, in a run's folder and in a build's case
STAGED_SURFACE = "input.stl"
#: the step it is said as while it is drawn (contracts/narration.STAGES)
STEP = {"key": "drawing", "label": "drawing the part's surface"}


def path(ws: str | Path) -> Path:
    return Path(ws) / STAGED_SURFACE


def source(ws: str | Path) -> tuple[Path, float] | None:
    """(the CAD staged here, metres per unit of what the CAD kernel reads of it), or None for a triangle file and an empty folder."""
    from meshpipeline.cad.flow_cad import read_cad_record
    ws = Path(ws)
    kept = read_cad_record(ws)
    if kept.get("file") and (cad := ws / str(kept["file"])).is_file():
        return cad, float(kept.get("to_metres") or 1.0)
    for name in ("geometry.brep", "geometry.step"):         # (gmsh stages both in metres)
        if (ws / name).is_file():
            return ws / name, 1.0
    return None


def staged(ws: str | Path) -> bool:
    """Whether the part is staged here, as its CAD or as an uploaded surface."""
    return path(ws).is_file() or source(ws) is not None


def drawn(ws: str | Path) -> Path:
    """The part's surface in triangles, in metres: as it stands here, else drawn now from the CAD staged here (once: who asks
    meanwhile waits for it). The path stays empty only where nothing is staged; a CAD that cannot be drawn raises with why."""
    out = path(ws)
    if out.is_file() or (cad := source(ws)) is None:
        return out
    with open(cad[0], "rb") as one_at_a_time:
        fcntl.flock(one_at_a_time, fcntl.LOCK_EX)
        if not out.is_file():
            from meshpipeline.contracts import mesh_progress
            mesh_progress.report(STEP)
            _draw(*cad, out)
    return out


def _draw(cad: Path, to_metres: float, out: Path) -> None:
    from meshpipeline.sandbox.safe_exec import run_guarded
    with tempfile.TemporaryDirectory(prefix=".drawing-", dir=out.parent) as work:
        made = Path(work) / out.name
        got = run_guarded([sys.executable, "-m", "meshpipeline.cad.staged_surface", str(cad), str(made), repr(float(to_metres))],
                          capture_output=True, text=True)
        if got.returncode != 0 or not made.is_file():
            said = [ln for ln in (got.stderr or got.stdout or "").splitlines() if ln.strip()]
            raise RuntimeError("the part's surface could not be drawn in triangles: "
                               + (said[-1].strip()[:300] if said else f"the CAD kernel stopped (exit {got.returncode})"))
        os.replace(made, out)
    logger.info("staged surface: drawn from %s, %d bytes", cad.name, out.stat().st_size)


if __name__ == "__main__":
    from meshpipeline.cad.cad_tessellate import draw
    draw(sys.argv[1], sys.argv[2], float(sys.argv[3]))
