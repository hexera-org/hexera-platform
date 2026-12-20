# Responsibility: Carry the VMTK builder's system prompt and tool set - kept for the engine seam, though Opus's VMTK route (engineer/routes/vmtk_cfd) builds every VMTK attempt.
# Boundaries: text and names only.
from __future__ import annotations

VMTK_SYSTEM = """WORKFLOW (vmtk): every attempt is built by the AI mesh engineer's VMTK route from vmtk_spec.json, not by this builder: the staged lumen (lumen.vtp, opened at the declared openings) is remeshed with an edge length relative to the local centerline radius, filled with tetrahedra, prism layers are grown on the wall, and the native run walks its repair ladder (thinner layers, then none). There is nothing for this builder to author."""

VMTK_TOOL_NAMES = {"read_file", "list_directory", "submit_mesh", "run_mesh"}
