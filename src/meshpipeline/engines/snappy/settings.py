# Responsibility: Declare snappy's own tunables.
# Boundaries: declaration only.
from __future__ import annotations

from meshpipeline.contracts.model_routing import Capability
from meshpipeline.settings.env import ConfigurationError, optional_env
from meshpipeline.settings.routes import route_from_catalogue

# the planner's model identity (its OWN, not the builder's)
PLANNER_MODEL: str = optional_env("PLANNER_MODEL", "gpt-5.6-terra")

# the planner's sampling (independent env vars; literal defaults, NOT bcfg.BUILDER_*)
# Defaults equal the builder's conservative structured-tool-use values today, but changing a
# BUILDER_* env can never move these - they are read from PLANNER_* only, and validated.
PLANNER_TEMPERATURE: float = float(optional_env("PLANNER_TEMPERATURE", "0.3"))
if not (0.0 <= PLANNER_TEMPERATURE <= 2.0):
    raise ConfigurationError(f"PLANNER_TEMPERATURE must be in 0.0..2.0, got {PLANNER_TEMPERATURE}")
PLANNER_TOP_P: float = float(optional_env("PLANNER_TOP_P", "0.95"))
if not (0.0 < PLANNER_TOP_P <= 1.0):
    raise ConfigurationError(f"PLANNER_TOP_P must be in (0.0, 1.0], got {PLANNER_TOP_P}")
PLANNER_MIN_P: float = float(optional_env("PLANNER_MIN_P", "0.05"))
if not (0.0 <= PLANNER_MIN_P <= 1.0):
    raise ConfigurationError(f"PLANNER_MIN_P must be in 0.0..1.0, got {PLANNER_MIN_P}")
PLANNER_MAX_TOKENS: int = int(optional_env("PLANNER_MAX_TOKENS", "16384"))
if PLANNER_MAX_TOKENS <= 0:
    raise ConfigurationError(f"PLANNER_MAX_TOKENS must be positive, got {PLANNER_MAX_TOKENS}")

# the planner's model ROUTE (engine-owned; its OWN circuit)
# 1-2 calls per workflow. It has its OWN circuit_group so a builder-model outage does not open the
# planner's circuit and vice versa - they are attributed and failed independently. Re-pointing,
# budgeting or a standby is now a planner-only decision.
PLANNER_ROUTE = route_from_catalogue(
    "planner",
    # Role-named, not vendor-named: it was `deepinfra_planner` until the planner left
    # DeepInfra. An operator-facing identifier that names the wrong vendor misdirects the
    # incident it exists to announce.
    circuit_group="planner",
    capabilities={Capability.TOOLS, Capability.STREAMING},
    rate_limit_backoff_base_s=60.0,
    rate_limit_backoff_max_s=300.0,
)
