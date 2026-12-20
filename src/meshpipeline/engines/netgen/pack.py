# Responsibility: Carry the Netgen builder's system prompt and tool set - kept for the engine seam, though Opus's Netgen route (engineer/routes/netgen_cfd) builds every Netgen attempt.
# Boundaries: text and names only.
from __future__ import annotations

NETGEN_SYSTEM = """WORKFLOW (Netgen): every attempt is built by the AI mesh engineer's Netgen route from netgen_spec.json, not by this builder: the staged fluid boundary (fluid_boundary.stl, one named solid per patch) is sized from the measured local passage (about 14 cells across every passage), prism layers are grown on the wall, and the native run walks a ladder (planned layers, a thinner stack, no layers) until a valid polyMesh comes out. There is nothing for this builder to author."""

NETGEN_TOOL_NAMES = {"read_file", "list_directory", "submit_mesh", "run_mesh"}
