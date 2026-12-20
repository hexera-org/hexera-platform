//! Glue from the front door to `intake-formats-rs`: `GET /api/v1/client-config`
//! (`api/v1/client_config.py`), the intake capabilities plus the console's settings.

use std::collections::HashMap;
use std::sync::OnceLock;

use axum::extract::Request;
use axum::http::StatusCode;
use axum::response::Response;
use serde_json::{Value, json};

use crate::python_api::{float_env, int_env, json as respond, optional_env};

/// The settings `settings/policy.py` reads once at import.
fn console_settings() -> Result<Value, String> {
    Ok(json!({
        "auth": {
            "signup_enabled": optional_env("CONSOLE_SIGNUP_ENABLED", "true").to_lowercase() == "true",
        },
        "viewer": {
            "grid_px":          float_env("VIEWER_GRID_PX", "2.5")?,
            "fine_fill":        float_env("VIEWER_FINE_FILL", "8")?,
            "frame_frac":       float_env("VIEWER_FRAME_FRAC", "0.85")?,
            "flag_span_factor": float_env("VIEWER_FLAG_SPAN_FACTOR", "2.5")?,
            "max_flags":        int_env("DISPUTE_MAX_FLAGS", "20")?,
        },
    }))
}

/// `route` is the route as wired (`GET /users/{id}`, or `*`), `params` its path parameters.
pub async fn handle(_route: &str, _params: HashMap<String, String>, req: Request) -> Response {
    let counted = crate::rate_limit::plan(&req);
    drop(req);
    if let Some(limited) = crate::rate_limit::enforce(counted).await {
        return limited;
    }
    static SETTINGS: OnceLock<Result<Value, String>> = OnceLock::new();
    let body = SETTINGS
        .get_or_init(console_settings)
        .clone()
        .and_then(|settings| {
            let mut body = json!({ "intake": intake_formats_rs::port::capability_payload()? });
            if let (Some(out), Value::Object(more)) = (body.as_object_mut(), settings) {
                out.extend(more);
            }
            Ok(body)
        });
    match body {
        Ok(body) => respond(StatusCode::OK, &body),
        // Python fails at import on a malformed setting; the Rust route says why instead.
        Err(e) => respond(StatusCode::INTERNAL_SERVER_ERROR, &json!({ "detail": e })),
    }
}
