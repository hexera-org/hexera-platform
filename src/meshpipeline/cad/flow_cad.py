# Responsibility: THE CAD A FLOW RUN KEEPS BESIDE ITS CASE: the upload itself, with the factor that takes its numbers to metres.
# Owns: that copy and its record (bodyfit_cad.json, the name the hex core gave it; every flow mesher keeps it the same way).
# Boundaries: nothing is read of the CAD and nothing is drawn; its surface in triangles is cad/staged_surface's, for who asks.
# Collaborates with: cad/staging.py (a run's staging), cad/staged_surface.py (draws from it), engines/bodyfit, engines/snappy,
#   engines/cfmesh and engines/netgen (stage a part with it).
from __future__ import annotations

import json
import shutil
from pathlib import Path

#: the staged CAD and its record (the file, the factor that takes the numbers gmsh reads to metres)
CAD_RECORD = "bodyfit_cad.json"
CAD_STEM = "bodyfit_input"


def stage_cad(geom_path, ws, prepared) -> Path | None:
    """Copy the uploaded CAD beside the case and record its metre factor. None when the upload is not a CAD
    file or the units are not known (the size would be a guess)."""
    from meshpipeline.contracts.intake_formats import is_cad
    geom_path, ws = Path(geom_path), Path(ws)
    if not is_cad(geom_path):
        return None
    factor = getattr(prepared, "to_metres", None)
    if factor is None:
        return None
    dst = ws / f"{CAD_STEM}{geom_path.suffix.lower()}"
    if geom_path.resolve() != dst.resolve():
        shutil.copy2(geom_path, dst)
    (ws / CAD_RECORD).write_text(json.dumps({"file": dst.name, "to_metres": float(factor)}))
    return dst


def stage_part(geom_path, ws, *, prepared, stage_timeout_s: float | None = None) -> None:
    """The engine seam's staging of the part itself (cad/staging.stage_part): the CAD with its metre factor, copied."""
    stage_cad(geom_path, ws, prepared)


def read_cad_record(ws) -> dict:
    try:
        d = json.loads((Path(ws) / CAD_RECORD).read_text())
        return d if isinstance(d, dict) else {}
    except (OSError, ValueError):
        return {}
