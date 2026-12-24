# Responsibility: Declare the model route a sheet's run asks at a stop (AILOOP-11).
# Boundaries: declaration and reading only; engines/shell_ai_fix says where the run is made.
from __future__ import annotations

from meshpipeline.contracts.model_routing import Capability
from meshpipeline.settings.routes import route_from_catalogue


def _route():
    return route_from_catalogue(
        "shell_fixer",
        # its own circuit: an outage of this model never opens the visual reviewer's
        circuit_group="shell_fixer",
        capabilities={Capability.TOOLS, Capability.STREAMING, Capability.MULTIMODAL},
    )


#: the model a sheet's run asks (settings/inventory ROUTE_MATRIX "shell_fixer": SHELL_FIXER_PROVIDER, _MODEL, ...)
SHELL_FIXER_ROUTE = _route()
