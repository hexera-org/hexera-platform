# Responsibility: Define exactly what may be handed to a pipeline run, and validate it before dispatch.
# Owns: the accepted and required key sets, intent-fingerprint recomputation, and construction of the run arguments.
# Boundaries: the shape of the hand-off; it launches nothing.
# Collaborates with: pipeline/data_contract.py, which declares what each field means.
from __future__ import annotations

import inspect

# The payload's version, its envelope, the checks and their error: application/dispatch_build (pure, ported by
# rust/dispatch-build-rs), imported back so every caller keeps reading them here.
from meshpipeline.application.dispatch_build import (  # noqa: F401
    _ENVELOPE_KEYS,
    _OPTIONAL_DISPATCH_DEFAULTS,
    DISPATCH_SCHEMA_VERSION,
    DispatchContractError,
    _check_geometry_pair,
    _check_intent_fingerprint,
    _check_patch_contract,
    _check_repair_goal,
    build_with,
    recompute_intent_fingerprint,
    source_ref_of,
    to_run_kwargs_with,
    validate_with,
)


def _run_signature() -> inspect.Signature:
    # The run entry is read from the neutral dispatch_types seam (pipeline_run registers it there at
    # import) - NOT imported from pipeline_run, which would form a cycle (pipeline_run imports this
    # module). It is the registered entry, not a module attribute: rebinding `pipeline_run.run_pipeline`
    # (as tests do to observe kwargs) must never redefine the contract producers are validated against.
    from meshpipeline.application.dispatch_types import run_entry
    return inspect.signature(run_entry())


def accepted_keys() -> frozenset[str]:
    return frozenset(_run_signature().parameters)


def required_keys() -> frozenset[str]:
    return frozenset(n for n, p in _run_signature().parameters.items()
                     if p.default is inspect.Parameter.empty
                     and p.kind not in (p.VAR_POSITIONAL, p.VAR_KEYWORD))


def validate(payload: dict, *, where: str = "dispatch") -> None:
    validate_with(payload, where, accepted_keys(), required_keys())


def build(**fields) -> dict:
    return build_with(fields, accepted_keys(), required_keys())


def to_run_kwargs(payload: dict, *, where: str = "reconstruction") -> dict:
    return to_run_kwargs_with(payload, where, accepted_keys(), required_keys())
