# Responsibility: The last check of a finished snappyHexMesh mesh: that all its cells hang together (engines/one_piece).
# Boundaries: a finished mesh; this mesher's own checkMesh record is what it reads.
from __future__ import annotations

from pathlib import Path

#: answered from the mesh check's record: nothing of the mesh is read where it has the number
FROM_THE_MESH_CHECK = True


def check_solvability(workspace: Path, metrics_out: dict | None = None) -> tuple[bool, str] | None:
    from meshpipeline.engines import one_piece
    from meshpipeline.engines.snappy.foam_exec import check_mesh
    return one_piece.check(workspace, check_mesh, metrics_out)
