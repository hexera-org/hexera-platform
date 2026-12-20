//! The geometry service's client (rust/DECISIONS.md ADR-012; `runtime/geometry_service.py`): the geometry a
//! request needs synchronously, asked of the worker image's own code over HTTP. `GEOMETRY_SERVICE_URL` blank (no
//! service deployed) means the routes that need it are left to the Python API, decided before counting.

use serde_json::{Value, json};

/// Whether a geometry service is configured.
pub fn configured() -> bool {
    !crate::python_api::optional_env("GEOMETRY_SERVICE_URL", "")
        .trim()
        .is_empty()
}

/// Why a call gave no answer: the service refused, failed, or could not be reached. Every one is the route's
/// blameless 500 (the in-process call it replaces would have raised).
#[derive(Debug)]
pub struct Failed(pub String);

impl From<Failed> for String {
    fn from(f: Failed) -> Self {
        f.0
    }
}

impl std::fmt::Display for Failed {
    fn fmt(&self, f: &mut std::fmt::Formatter<'_>) -> std::fmt::Result {
        f.write_str(&self.0)
    }
}

fn client() -> &'static reqwest::Client {
    static CLIENT: std::sync::OnceLock<reqwest::Client> = std::sync::OnceLock::new();
    CLIENT.get_or_init(|| {
        reqwest::Client::builder()
            // the in-process call had no bound; this one only catches a service that hangs
            .timeout(std::time::Duration::from_secs(300))
            .redirect(reqwest::redirect::Policy::none())
            .build()
            .unwrap_or_default()
    })
}

/// `POST <url>/v1/<function>` with `args`: the function's value (`Value::Null` for Python's None).
pub async fn call(function: &str, args: &Value) -> Result<Value, Failed> {
    let base = crate::python_api::optional_env("GEOMETRY_SERVICE_URL", "");
    let token = crate::python_api::optional_env("GEOMETRY_SERVICE_TOKEN", "");
    let url = format!("{}/v1/{function}", base.trim().trim_end_matches('/'));
    let res = client()
        .post(&url)
        .header("x-geometry-token", token)
        .header(reqwest::header::CONTENT_TYPE, "application/json")
        .body(serde_json::to_vec(args).unwrap_or_default())
        .send()
        .await
        .map_err(|e| {
            Failed(format!(
                "geometry service unreachable for {function}: {}",
                e.without_url()
            ))
        })?;
    let status = res.status();
    let unreadable = || {
        Failed(format!(
            "geometry service gave {function} an unreadable answer ({status})"
        ))
    };
    let raw = res.bytes().await.map_err(|_| unreadable())?;
    let body: Value = serde_json::from_slice(&raw).map_err(|_| unreadable())?;
    if status.is_success() {
        return Ok(body.get("result").cloned().unwrap_or(Value::Null));
    }
    let error = body.get("error").cloned().unwrap_or_else(|| json!({}));
    Err(Failed(format!(
        "geometry service: {function} answered {status}: {error}"
    )))
}
