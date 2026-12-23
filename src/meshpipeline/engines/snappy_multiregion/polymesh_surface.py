# Responsibility: The boundary surface of a multi-region snappyHexMesh polyMesh, under this engine's own name.
# Boundaries: a name only; engines/polymesh_surface.py reads and extracts it, the same way for every flow engine.
from __future__ import annotations

from meshpipeline.engines.polymesh_surface import (
    boundary_surface,
    read_boundary_faces,
    read_boundary_patches,
    read_points,
)

__all__ = ["boundary_surface", "read_boundary_faces", "read_boundary_patches", "read_points"]
