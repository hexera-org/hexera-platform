# Responsibility: Carry the snappyHexMesh builder's system prompt and tool set - kept for the engine seam, though Opus's snappyHexMesh routes (engineer/routes/foam_cfd: SnappyCfd round a body, SnappyInside through a part) build every snappyHexMesh attempt.
# Boundaries: text and names only.
from __future__ import annotations

SNAPPY_SYSTEM = """WORKFLOW (snappyHexMesh): every attempt is built by the AI mesh engineer's snappyHexMesh route (engineer/routes/foam_cfd), not by this builder: round a body the route lays the far-field box and writes blockMeshDict + snappyHexMeshDict from Opus's commands and the runner's own defaults; through a part it stages the fluid once and writes the internal case. There is nothing for this builder to author."""

SNAPPY_TOOL_NAMES = {"read_file", "list_directory", "submit_mesh", "run_mesh"}
