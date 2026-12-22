//! What every response of the Python API carries, shared by the Rust routes so each answers as
//! the original does (`api/app.py` middleware, `settings/env.py` readers).

use crate::stored_json::Marked;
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

/// Marks a response the Rust side produced, so the gzip layer treats it as the Python API's
/// middleware would (proxied answers were already treated by Python's own).
#[derive(Clone, Copy)]
pub struct AnsweredHere;

/// Marks the blameless 500: Starlette sends it from its outermost layer, outside the CORS
/// middleware as well as the app's own, so it carries neither's headers.
#[derive(Clone, Copy)]
struct Blameless;

/// How a float is written in a JSON body. FastAPI renders a route that has a return annotation or
/// a `response_model` with pydantic-core (`1e-5` -> `0.00001`, `1.5e-7`, `1e16`), and every other
/// body (`JSONResponse`, an unannotated route, an error) with `json.dumps` (`1e-05`, `1.5e-07`,
/// `1e+16`, as `repr` writes them). serde writes `1e-5`, `1.5e-7`, `1e16`, and `1e15` for 1e15.
#[derive(Clone, Copy)]
pub enum Floats {
    Pydantic,
    Dumps,
}

/// pydantic-core's float text: fixed notation when the decimal exponent is in -5..16 (always with
/// a fraction), else Rust's shortest scientific form (`1.5e-7`, `1e16`).
pub fn pydantic_float(x: f64) -> String {
    let sci = format!("{x:e}");
    let exp: i32 = sci
        .split_once('e')
        .and_then(|(_, e)| e.parse().ok())
        .unwrap_or(0);
    if x == 0.0 || !(-5..16).contains(&exp) || !x.is_finite() {
        return if x == 0.0 {
            py_compat::repr_float(x)
        } else {
            sci
        };
    }
    if exp == -5 {
        let (sign, mant) = sci
            .strip_prefix('-')
            .map_or(("", sci.as_str()), |m| ("-", m));
        let digits: String = mant
            .split('e')
            .next()
            .unwrap_or("")
            .chars()
            .filter(char::is_ascii_digit)
            .collect();
        return format!("{sign}0.0000{digits}");
    }
    py_compat::repr_float(x)
}

/// `json.dumps(value, ensure_ascii=False, separators=(",", ":"))`, as Starlette's `JSONResponse`
/// renders a body: serde's text for everything but floats, which Python writes as `repr` does.
pub fn dumps(v: &serde_json::Value) -> String {
    render(v, Floats::Dumps)
}

/// A body as FastAPI renders it with the given float style.
pub fn render(v: &serde_json::Value, floats: Floats) -> String {
    fn write(v: &serde_json::Value, out: &mut String, floats: Floats) {
        use serde_json::Value;
        // a dict the ports' bindings wrapped because it reads like one of their markers: the dict it is
        if let Some(inner) = v
            .as_object()
            .filter(|m| m.len() == 1)
            .and_then(|m| m.get("$object"))
            .filter(|i| i.is_object())
        {
            return write_map(inner, out, floats);
        }
        match crate::stored_json::marked(v) {
            // pydantic-core's null; `json.dumps` writes the name (a response refuses it first: `json_with`)
            Some(Marked::NonFinite(name)) => {
                return out.push_str(match floats {
                    Floats::Pydantic => "null",
                    Floats::Dumps => name,
                });
            }
            Some(Marked::Int(digits)) => return out.push_str(digits),
            Some(Marked::HalfPair) | None => {}
        }
        match v {
            Value::Number(n) if n.is_f64() => {
                let x = n.as_f64().unwrap_or(f64::NAN);
                out.push_str(&match floats {
                    Floats::Pydantic => pydantic_float(x),
                    Floats::Dumps => py_compat::repr_float(x),
                });
            }
            Value::Array(items) => {
                out.push('[');
                for (i, item) in items.iter().enumerate() {
                    if i > 0 {
                        out.push(',');
                    }
                    write(item, out, floats);
                }
                out.push(']');
            }
            Value::Object(_) => write_map(v, out, floats),
            other => out.push_str(&other.to_string()),
        }
    }
    fn write_map(v: &serde_json::Value, out: &mut String, floats: Floats) {
        out.push('{');
        for (i, (k, item)) in v.as_object().into_iter().flatten().enumerate() {
            if i > 0 {
                out.push(',');
            }
            out.push_str(&serde_json::Value::String(k.clone()).to_string());
            out.push(':');
            write(item, out, floats);
        }
        out.push('}');
    }
    let mut out = String::new();
    write(v, &mut out, floats);
    out
}

/// A JSON body as FastAPI sends it for an annotated route (`application/json`, compact
/// separators, pydantic-core's floats): what nearly every route here is.
pub fn json(status: StatusCode, body: &serde_json::Value) -> Response {
    json_with(status, body, Floats::Pydantic)
}

/// A body `JSONResponse` renders: `json.dumps` floats (errors, explicit responses, routes with no
/// return annotation).
pub fn json_dumps(status: StatusCode, body: &serde_json::Value) -> Response {
    json_with(status, body, Floats::Dumps)
}

fn json_with(status: StatusCode, body: &serde_json::Value, floats: Floats) -> Response {
    if crate::stored_json::unsendable(body, matches!(floats, Floats::Pydantic)) {
        return server_error("a response body", "ValueError: a value JSON cannot carry");
    }
    let mut res = (
        status,
        [(header::CONTENT_TYPE, "application/json")],
        render(body, floats),
    )
        .into_response();
    res.extensions_mut().insert(AnsweredHere);
    with_security_headers(res)
}

/// `api/app.py` `_unhandled_exception_handler`: a blameless 500. The real error is logged here and
/// never sent to the client, as Python logs it and sends this fixed text.
pub const BLAMELESS_500: &str = "Internal server error - please try again. If it persists, this is on our side, not your request.";

pub fn server_error(route: &str, e: impl std::fmt::Display) -> Response {
    eprintln!("Unhandled error on {route}: {e}");
    // Starlette answers an unhandled exception in its outermost middleware, outside the app's
    // own: the reply carries none of the security headers the app's middleware adds
    let mut res = (
        StatusCode::INTERNAL_SERVER_ERROR,
        [(header::CONTENT_TYPE, "application/json")],
        render(
            &serde_json::json!({ "detail": BLAMELESS_500 }),
            Floats::Dumps,
        ),
    )
        .into_response();
    res.extensions_mut().insert(AnsweredHere);
    res.extensions_mut().insert(Blameless);
    res
}

/// `CORSMiddleware` as `api/app.py` adds it (`allow_origins=CORS_ORIGINS.split(",")`, credentials
/// unless `*` is among them, every method and header) for the answers given here; it is the
/// outermost middleware, so a 429 gets its headers too. A preflight (`OPTIONS` with
/// `Access-Control-Request-Method`) is never answered here: every unit leaves `OPTIONS` to Python.
pub async fn cors_like_starlette(
    req: axum::extract::Request,
    next: axum::middleware::Next,
) -> Response {
    let origin = req.headers().get(header::ORIGIN).cloned();
    let mut res = next.run(req).await;
    let Some(origin) = origin else {
        return res;
    };
    if res.extensions().get::<AnsweredHere>().is_none()
        || res.extensions().get::<Blameless>().is_some()
    {
        return res;
    }
    let configured = optional_env("CORS_ORIGINS", "*");
    let allowed: Vec<&str> = configured.split(',').collect();
    let headers = res.headers_mut();
    if allowed.contains(&"*") {
        headers.insert(
            header::ACCESS_CONTROL_ALLOW_ORIGIN,
            HeaderValue::from_static("*"),
        );
        return res;
    }
    headers.insert(
        header::ACCESS_CONTROL_ALLOW_CREDENTIALS,
        HeaderValue::from_static("true"),
    );
    // Starlette reads a header as latin-1 and compares it with the configured text
    let text: String = origin.as_bytes().iter().map(|&b| char::from(b)).collect();
    if allowed.contains(&text.as_str()) {
        headers.insert(header::ACCESS_CONTROL_ALLOW_ORIGIN, origin);
        // `add_vary_header`: appended to a Vary already there (gzip's `Accept-Encoding`)
        let vary = match headers.get(header::VARY) {
            Some(existing) => {
                let mut v = existing.as_bytes().to_vec();
                v.extend_from_slice(b", Origin");
                HeaderValue::from_bytes(&v).unwrap_or(HeaderValue::from_static("Origin"))
            }
            None => HeaderValue::from_static("Origin"),
        };
        headers.insert(header::VARY, vary);
    }
    res
}

/// `GZipMiddleware(minimum_size=8192)` (`api/app.py`) for the responses answered here: a body of at
/// least 8192 bytes gets `Vary: Accept-Encoding`, and is gzipped (level 9) when the request accepts
/// gzip. Proxied responses pass untouched.
pub async fn gzip_like_starlette(
    req: axum::extract::Request,
    next: axum::middleware::Next,
) -> Response {
    let accepts_gzip = req
        .headers()
        .get(header::ACCEPT_ENCODING)
        .and_then(|v| v.to_str().ok())
        .is_some_and(|v| v.contains("gzip"));
    let res = next.run(req).await;
    if res.extensions().get::<AnsweredHere>().is_none()
        || res.headers().contains_key(header::CONTENT_ENCODING)
    {
        return res;
    }
    let (mut parts, body) = res.into_parts();
    let Ok(bytes) = axum::body::to_bytes(body, usize::MAX).await else {
        return StatusCode::INTERNAL_SERVER_ERROR.into_response();
    };
    if bytes.len() < 8192 {
        return Response::from_parts(parts, axum::body::Body::from(bytes));
    }
    let vary = parts
        .headers
        .get(header::VARY)
        .and_then(|v| v.to_str().ok())
        .map(str::to_owned);
    let vary = match vary {
        Some(v) if !v.is_empty() => format!("{v}, Accept-Encoding"),
        _ => "Accept-Encoding".to_owned(),
    };
    if let Ok(v) = HeaderValue::from_str(&vary) {
        parts.headers.insert(header::VARY, v);
    }
    if !accepts_gzip {
        return Response::from_parts(parts, axum::body::Body::from(bytes));
    }
    use std::io::Write as _;
    let mut encoder = flate2::write::GzEncoder::new(Vec::new(), flate2::Compression::new(9));
    match encoder.write_all(&bytes).and_then(|()| encoder.finish()) {
        Ok(z) => {
            parts
                .headers
                .insert(header::CONTENT_ENCODING, HeaderValue::from_static("gzip"));
            if let Ok(v) = HeaderValue::from_str(&z.len().to_string()) {
                parts.headers.insert(header::CONTENT_LENGTH, v);
            }
            Response::from_parts(parts, axum::body::Body::from(z))
        }
        Err(_) => Response::from_parts(parts, axum::body::Body::from(bytes)),
    }
}

/// `optional_env(name, default)`: the variable as set (even empty), else the default. A value that is
/// not UTF-8 is still set: Python reads it (surrogateescape) as a non-empty string, so it is read here
/// with its bad bytes replaced, never as absent (a key would otherwise fall back to "no gate").
pub fn optional_env(name: &str, default: &str) -> String {
    match std::env::var_os(name) {
        Some(value) => value.to_string_lossy().into_owned(),
        None => default.to_owned(),
    }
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

#[cfg(test)]
mod dumps_tests {
    use serde_json::json;

    #[test]
    fn floats_are_written_as_python_writes_them() {
        let v: serde_json::Value = serde_json::from_str(
            r#"{"a":1e15,"b":1e16,"c":1.5e-7,"d":3.0,"e":[0.1,2,-0.0],"f":"é\n"}"#,
        )
        .unwrap();
        assert_eq!(
            super::dumps(&v),
            r#"{"a":1000000000000000.0,"b":1e+16,"c":1.5e-07,"d":3.0,"e":[0.1,2,-0.0],"f":"é\n"}"#
        );
        assert_eq!(
            super::dumps(&json!({"n": 7, "s": null, "t": true})),
            r#"{"n":7,"s":null,"t":true}"#
        );
    }
}

#[cfg(test)]
mod pydantic_tests {
    #[test]
    fn floats_are_written_as_pydantic_core_writes_them() {
        for (x, text) in [
            (1e-5, "0.00001"),
            (9.99e-6, "9.99e-6"),
            (1e-6, "1e-6"),
            (1.2345e-5, "0.000012345"),
            (1e16, "1e16"),
            (1e15, "1000000000000000.0"),
            (0.1, "0.1"),
            (1.5e-7, "1.5e-7"),
            (3.0, "3.0"),
            (-0.0, "-0.0"),
            (2.5e-5, "0.000025"),
            (1.234_567_890_123_456_8e17, "1.2345678901234568e17"),
            (5e-324, "5e-324"),
            (-2.5e-6, "-2.5e-6"),
            (9_999_999_999_999_998.0, "9999999999999998.0"),
            (1e300, "1e300"),
        ] {
            assert_eq!(super::pydantic_float(x), text, "{x:e}");
        }
    }
}
