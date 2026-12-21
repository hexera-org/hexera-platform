# Responsibility: Brief a snappyHexMesh attempt - the staged geometry, who plans it and who names the patches.
# Boundaries: briefing prose; the AI mesh engineer's snappyHexMesh routes (engineer/routes/foam_cfd), not this text, decide what runs.
from __future__ import annotations

from meshpipeline.engines.base import Briefing

BRIEFING = Briefing(
    geometry_line=("A surface STL of the body has been placed in the workspace "
                   "as input.stl."),
    workflow=("snappyHexMesh is planned by the AI mesh engineer's route (engineer/routes/foam_cfd) from its "
              "commands and the runner's own defaults; this builder authors nothing here."),
    contract_title="Patch contract (user-confirmed) - the mesh will expose these",
    contract_guidance=("The body surface is the wall patch and the external boundary the farfield patch, under "
                       "the contract's names; you do not name patches yourself."),
    domain_default="external CFD",
)
