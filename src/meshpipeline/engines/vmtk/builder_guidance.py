# Responsibility: Brief a VMTK attempt - the staged lumen, who plans it and who names the patches.
# Boundaries: briefing prose; the AI mesh engineer's VMTK route (engineer/routes/vmtk_cfd), not this text, decides what runs.
from __future__ import annotations

from meshpipeline.engines.base import Briefing

BRIEFING = Briefing(
    geometry_line=("The lumen surface has been staged in the workspace as lumen.vtp (the fluid wall, opened at "
                   "the declared openings); input.stl is a tessellated preview of the same surface."),
    workflow=("VMTK is planned by the AI mesh engineer's VMTK route from its commands: the edge length relative to "
              "the local radius, prism layers on the wall, then the native repair ladder. This builder authors "
              "nothing here."),
    contract_title="Patch contract (user-confirmed) - the mesh will expose these",
    contract_guidance=("The lumen wall becomes the wall patch and each capped opening the inlet / outlet patch of "
                       "its declared name. You do not name patches yourself."),
    domain_default="internal flow through a lumen",
)
