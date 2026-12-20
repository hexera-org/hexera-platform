//! The model-inference layer, ported from the Python service layer:
//! `contracts/model_routing.py`, `adapters/model_inference/` (routes, providers, the three wire
//! protocols, the attempt loop, the router), the role calls of `contracts/model_inference.py`,
//! `adapters/_shared/resilience.py`'s breakers, `contracts/model_capacity.py` and its controllers,
//! `contracts/inference_telemetry.py` and its Redis sink, the pricing table, and the decision cache
//! (`contracts/decision_cache.py`) over the object store.
//!
//! Providers are called over their HTTP APIs (ADR-004). Equivalence with Python is checked against a
//! fake provider (rust/tools/check_models.sh, ADR-008).

#![forbid(unsafe_code)]

pub mod anthropic_errors;
pub mod call_kwargs;
pub mod capacity;
pub mod contract;
pub mod decision_cache;
pub mod errors;
pub mod failure_markers;
pub mod model_routing;
pub mod object_store;
pub mod partial_json;
pub mod pricing;
pub mod protocols;
pub mod py;
mod py_json;
pub mod resilience;
pub mod router;
pub mod routes;
pub mod routing;
pub mod runtime;
pub mod sdk;
pub mod settings;
pub mod telemetry;
