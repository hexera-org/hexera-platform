//! What every response of the Python API carries, shared by the Rust routes so each answers as
//! the original does (`api/app.py` middleware, `settings/env.py` readers).

use axum::http::{HeaderValue, StatusCode, header};
use axum::response::{IntoResponse, Response};

/// The security headers `api/app.py` adds to every response.
pub fn with_security_headers(mut res: Response) -> Response {
    let h = res.headers_mut();
    h.insert(
        "referrer-policy",
        HeaderValue::from_static("strict-origin-when-cross-origin"),
    );
    h.insert(
        "x-content-type-options",
        HeaderValue::from_static("nosniff"),
    );
    h.insert("x-frame-options", HeaderValue::from_static("DENY"));
    res
}

/// A JSON body as FastAPI sends it (`application/json`, compact separators).
pub fn json(status: StatusCode, body: &serde_json::Value) -> Response {
    let res = (
        status,
        [(header::CONTENT_TYPE, "application/json")],
        body.to_string(),
    )
        .into_response();
    with_security_headers(res)
}

/// `optional_env(name, default)`: the variable as set (even empty), else the default.
pub fn optional_env(name: &str, default: &str) -> String {
    std::env::var(name).unwrap_or_else(|_| default.to_owned())
}

/// Python `str.strip()` whitespace.
fn py_space(c: char) -> bool {
    c.is_whitespace() || ('\u{1c}'..='\u{1f}').contains(&c)
}

/// The text Python's `float()` / `int()` accept, without `_` (only between digits) and outer spaces.
fn py_number_text(s: &str) -> Option<String> {
    let t = s.trim_matches(py_space);
    let b = t.as_bytes();
    let ok = b.iter().enumerate().all(|(i, &c)| {
        c.is_ascii()
            && (c != b'_'
                || (i > 0
                    && b[i - 1].is_ascii_digit()
                    && b.get(i + 1).is_some_and(u8::is_ascii_digit)))
    });
    ok.then(|| t.replace('_', ""))
}

/// `float(optional_env(name, default))`; `Err` with Python's message where it raises.
pub fn float_env(name: &str, default: &str) -> Result<f64, String> {
    let raw = optional_env(name, default);
    py_number_text(&raw)
        .and_then(|t| t.parse::<f64>().ok())
        .ok_or_else(|| format!("ValueError: could not convert string to float: '{raw}'"))
}

/// `int(optional_env(name, default))`; `Err` with Python's message where it raises.
pub fn int_env(name: &str, default: &str) -> Result<i64, String> {
    let raw = optional_env(name, default);
    py_number_text(&raw)
        .filter(|t| !t.contains(['.', 'e', 'E']) && !t.to_ascii_lowercase().contains("inf"))
        .and_then(|t| t.parse::<i64>().ok())
        .ok_or_else(|| format!("ValueError: invalid literal for int() with base 10: '{raw}'"))
}

/// The running Python API, for glue that hands a request it does not answer back to it.
static ORIGINAL: std::sync::OnceLock<crate::original::Original> = std::sync::OnceLock::new();

pub fn set_original(o: crate::original::Original) {
    let _ = ORIGINAL.set(o);
}

pub fn original() -> Option<crate::original::Original> {
    ORIGINAL.get().cloned()
}
