# Responsibility: Brief a Netgen attempt - the staged geometry, who plans it and who names the patches.
# Boundaries: briefing prose; the AI mesh engineer's Netgen route (engineer/routes/netgen_cfd), not this text, decides what runs.
from __future__ import annotations

from meshpipeline.engines.base import Briefing

BRIEFING = Briefing(
    geometry_line=("The fluid boundary has been staged in the workspace as fluid_boundary.stl: one "
                   "named solid per patch - the wall and every declared opening."),
    workflow=("Netgen is planned by its passage plan (engines/netgen/plan.py) with the AI mesh engineer's "
              "commands as its inputs: the cell size at every wall point from the measured passage, prism "
              "layers on the wall, then the native ladder. This builder authors nothing here."),
    contract_title="Patch contract (user-confirmed) - the mesh will expose these",
    contract_guidance=("Every staged solid becomes the patch of the same name; the walls are typed "
                       "wall. You do not name patches yourself."),
    domain_default="internal CFD",
)
