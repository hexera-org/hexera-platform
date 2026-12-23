# Responsibility: Make sure cfMesh's sharp-edge step runs where OpenFOAM is - on the mesh machine when the worker that
# prepares the case has none - and that a step that did not do its work stops the run there.
# Owns: the record of the step beside the case (FEATURES_FILE), the step itself on the mesh machine, watched for progress,
# the switch of the case's surface to the edge file it wrote, and the stop when it failed.
# Boundaries: runs surfaceFeatureEdges once, on the case's own geom.stl; edits only the meshDict's surfaceFile line.
"""THE SHARP EDGES ARE FOUND WHERE OPENFOAM IS (LAD-cfd-33).

cfMesh keeps a part's sharp edges (a wing's trailing edge, a car's creases) only when it meshes from the edge file
surfaceFeatureEdges writes. The case is prepared on the worker, and the worker's image carries no OpenFOAM (meshing runs
off the box): there the step could never start, it failed every time, and every console cfMesh run meshed off the raw
surface with nothing said - the wing of 4 Dec among them ("surfaceFeatureEdges failed (rc=1); meshing off raw STL").
Now a worker with no OpenFOAM records the step as owed, and the mesh machine runs it before the mesher, watched for
progress as every native run is, with a log. When it fails, the run stops there with the program's own words: no mesh is
made off the plain surface by itself.
"""
from __future__ import annotations

import json
import logging
from pathlib import Path

logger = logging.getLogger(__name__)

#: LAD-cfd-33: the sharp-edge step runs where OpenFOAM is, and the run stops when it fails.
FEATURES_RULE = "LAD-cfd-33"
#: The step's record beside the case: {"angle", "state": "owed" | "done" | "failed", "rc", "words"}.
FEATURES_FILE = "feature_edges.json"
#: The step's log on the mesh machine.
FEATURES_LOG = "surfaceFeatureEdges.log"
#: the step's program, as the stop names it
PROGRAM = "surfaceFeatureEdges"

_SURFACE_LINE = 'surfaceFile "geom.stl";'


def write(workspace, **facts) -> None:
    try:
        (Path(workspace) / FEATURES_FILE).write_text(json.dumps({**facts, "rule": FEATURES_RULE}))
    except OSError:
        logger.debug("feature-edge record not written", exc_info=True)


def read(workspace) -> dict:
    try:
        got = json.loads((Path(workspace) / FEATURES_FILE).read_text())
    except (OSError, ValueError):
        return {}
    return got if isinstance(got, dict) else {}


def owed_here(bashrc: str) -> bool:
    """Whether this machine cannot run the step (no OpenFOAM to source): it is then owed to the mesh machine."""
    return not Path(str(bashrc)).exists()


def features_on_the_mesher(workspace, *, bashrc: str) -> dict | None:
    """Run the owed sharp-edge step in `workspace` (on the mesh machine) and point the meshDict at the edge file it wrote.
    The record after it, or None when no step was owed. native.ProgramStopped when it did not do its work, here or where the
    case was written: a mesh without the part's sharp edges is not the one asked for, and what is done then is Opus's."""
    from meshpipeline.contracts.native_time import wall_for
    from meshpipeline.engines.cfmesh import native as N  # its runner: one seam for every tool of the native run
    ws = Path(workspace)
    rec = read(ws)
    if rec.get("state") == "failed":
        raise N.ProgramStopped(PROGRAM, str(rec.get("words") or f"{PROGRAM} did not finish"))
    if rec.get("state") != "owed":
        return None
    angle = float(rec.get("angle") or 30.0)
    (ws / "geom.fms").unlink(missing_ok=True)       # (an earlier build's: never taken for this one's)
    N.run_program(f"surfaceFeatureEdges -angle {angle:g} geom.stl geom.fms", ws, FEATURES_LOG, bashrc=bashrc, leaves=("geom.fms",),
                  timeout=wall_for(ws))
    md = ws / "system" / "meshDict"
    md.write_text(md.read_text().replace(_SURFACE_LINE, 'surfaceFile "geom.fms";', 1))
    write(ws, angle=angle, state="done", rc=0)
    return read(ws)


__all__ = ["FEATURES_FILE", "FEATURES_LOG", "FEATURES_RULE", "PROGRAM", "features_on_the_mesher", "owed_here", "read", "write"]
