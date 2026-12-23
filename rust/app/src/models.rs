//! The model layer (rust/model-inference) installed as the Python API installs its own
//! (`runtime/composition.py` `install_adapters`): one router for the process, read from the same
//! settings (`Settings::from_env`: the providers, the routes, the breakers' `CIRCUIT_*`), wrapped
//! in the decision cache (`CachingModelRouter(router, model_of=_route_model)`, `AI_DECISION_CACHE`,
//! records in the object store), with the Redis telemetry sink and the Redis capacity controller.
//!
//! Installing it changes no route: a route uses it only once it asks [`ready`]. The router is not
//! installed (and every route that needs it stays Python's) when the settings are refused, as the
//! Python API would refuse to start, or when Langfuse tracing is configured: Python then traces each
//! call (`adapters/model_inference/tracing.py`), which the crate does not.

use std::sync::{Arc, OnceLock};

use model_inference::capacity::{self, RedisCapacityController};
use model_inference::decision_cache;
use model_inference::router::{self, ModelRouter, Router};
use model_inference::runtime::Runtime;
use model_inference::settings::{self, Settings};
use model_inference::telemetry::{self, RedisInferenceTelemetrySink};

static READY: OnceLock<bool> = OnceLock::new();

/// Install the process's router; called once at startup.
pub fn install() {
    let ready = match build() {
        Ok(()) => true,
        Err(why) => {
            eprintln!("the model layer is not installed, so its routes stay Python's: {why}");
            false
        }
    };
    let _ = READY.set(ready);
}

fn build() -> Result<(), String> {
    // `tracing._is_langfuse_enabled`: both keys set
    let langfuse = !settings::optional_env("LANGFUSE_PUBLIC_KEY", "").is_empty()
        && !settings::optional_env("LANGFUSE_SECRET_KEY", "").is_empty();
    if langfuse {
        return Err("Langfuse tracing is configured".into());
    }
    let settings = Arc::new(Settings::from_env().map_err(|e| e.to_string())?);
    let (redis_url, prefix) = (
        settings.providers.redis_url.clone(),
        settings.providers.redis_key_prefix.clone(),
    );
    let inner = Arc::new(Router::new(settings, Arc::new(Runtime::system())));
    let caching = decision_cache::caching_router(inner).map_err(|e| e.to_string())?;
    router::set_model_router(Some(Arc::new(caching) as Arc<dyn ModelRouter>));
    telemetry::set_inference_telemetry(Some(Arc::new(RedisInferenceTelemetrySink::new(
        &redis_url, &prefix,
    ))));
    capacity::set_capacity_controller(Some(Arc::new(RedisCapacityController::new(
        &redis_url, &prefix,
    ))));
    Ok(())
}

/// Whether the router is installed (Python's `_wire.configured()` holds in the API process).
pub fn ready() -> bool {
    READY.get().copied().unwrap_or(false) && router::router_installed()
}
