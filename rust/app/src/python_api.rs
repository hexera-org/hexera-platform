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
/// a fraction), else the shortest scientific form (`1.5e-7`, `1e16`) with Python's digits (a tie
/// between two shortest spellings to the even one, where Rust's `{:e}` takes the upper).
pub fn pydantic_float(x: f64) -> String {
    let sci = py_compat::shortest_e(x);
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

/// `api/middleware/pieces.PIECE`: how much of a body goes at once; a longer body leaves in pieces, with no
/// Content-Length (`InPieces`: the hosted front end refuses a reply over its own size only when it states its length).
pub const PIECE: usize = 1024 * 1024;

/// A reply `pieces.in_pieces` makes: a StreamingResponse (no Content-Length; `GZipMiddleware` sees a streaming body).
#[derive(Clone, Copy)]
pub struct Streamed;

/// A body sent with no Content-Length, `PIECE` at a time.
pub fn in_pieces_body(bytes: Vec<u8>) -> axum::body::Body {
    let pieces: Vec<Result<axum::body::Bytes, std::io::Error>> = bytes
        .chunks(PIECE)
        .map(|c| Ok(axum::body::Bytes::copy_from_slice(c)))
        .collect();
    axum::body::Body::from_stream(futures_util::stream::iter(pieces))
}

/// `pieces.in_pieces(request, chunks, media_type=..., headers=...)`: one reply of any length, `Vary: Accept-Encoding`,
/// gzipped at level 1 for a caller that takes gzip, sent as a stream.
pub fn in_pieces(
    accepts_gzip: bool,
    body: Vec<u8>,
    media_type: &'static str,
    headers: &[(header::HeaderName, String)],
) -> Response {
    let (body, gzipped) = if accepts_gzip {
        match zlib_gzip(&body) {
            Ok(z) => (z, true),
            Err(_) => (body, false),
        }
    } else {
        (body, false)
    };
    let mut res = (StatusCode::OK, in_pieces_body(body)).into_response();
    let h = res.headers_mut();
    h.insert(header::VARY, HeaderValue::from_static("Accept-Encoding"));
    for (name, value) in headers {
        if let Ok(v) = HeaderValue::from_str(value) {
            h.insert(name.clone(), v);
        }
    }
    if gzipped {
        h.insert(header::CONTENT_ENCODING, HeaderValue::from_static("gzip"));
    }
    h.insert(header::CONTENT_TYPE, HeaderValue::from_static(media_type));
    res.extensions_mut().insert(AnsweredHere);
    res.extensions_mut().insert(Streamed);
    with_security_headers(res)
}

/// `pieces._packed`: `zlib.compressobj(LEVEL, zlib.DEFLATED, 31)` over the body, then its flush - zlib's own gzip
/// wrapper (its header, mtime 0), through the same library Python's `zlib` is.
fn zlib_gzip(body: &[u8]) -> Result<Vec<u8>, String> {
    let mut z = flate2::Compress::new_gzip(flate2::Compression::new(1), 15);
    let mut out = Vec::with_capacity(body.len() / 2 + 64);
    let mut input = body;
    loop {
        out.reserve(64 * 1024);
        let (before_in, before_out) = (z.total_in(), z.total_out());
        let status = z
            .compress_vec(input, &mut out, flate2::FlushCompress::Finish)
            .map_err(|e| e.to_string())?;
        #[expect(
            clippy::cast_possible_truncation,
            reason = "bytes taken from this call's own input"
        )]
        let taken = (z.total_in() - before_in) as usize;
        input = &input[taken..];
        if status == flate2::Status::StreamEnd {
            return Ok(out);
        }
        if z.total_out() == before_out && taken == 0 && out.capacity() > out.len() {
            return Err("zlib made no progress".into());
        }
    }
}

/// Whether the request takes gzip (`"gzip" in Accept-Encoding`, as Starlette asks).
pub fn accepts_gzip(headers: &axum::http::HeaderMap) -> bool {
    headers
        .get(header::ACCEPT_ENCODING)
        .and_then(|v| v.to_str().ok())
        .is_some_and(|v| v.contains("gzip"))
}

/// `api/middleware/pieces.RelayEncoding`, just outside the gzip: a request that carries `x-relay-encoding` (the console's
/// relay, on every request) gets a compressed reply's `Content-Encoding` named `x-relay-encoded` instead, which the relay
/// turns back for the browser. A reply Python answered comes through already named; a request without it is untouched.
pub async fn relay_encoding(req: axum::extract::Request, next: axum::middleware::Next) -> Response {
    let asks = req.headers().contains_key("x-relay-encoding");
    let mut res = next.run(req).await;
    if asks && let Some(told) = res.headers_mut().remove(header::CONTENT_ENCODING) {
        res.headers_mut()
            .insert(header::HeaderName::from_static("x-relay-encoded"), told);
    }
    res
}

/// `InPieces` then `GZipMiddleware(minimum_size=8192, compresslevel=1)` (`api/app.py`) for the responses answered here:
/// a body of at least 8192 bytes gets `Vary: Accept-Encoding` and is gzipped when the request accepts gzip; a body over
/// `PIECE` (or a streamed reply) leaves in pieces, with no Content-Length; a streamed reply already encoded passes as it
/// is. Proxied responses pass untouched.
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
    let streamed = res.extensions().get::<Streamed>().is_some();
    let (mut parts, body) = res.into_parts();
    let Ok(bytes) = axum::body::to_bytes(body, usize::MAX).await else {
        return StatusCode::INTERNAL_SERVER_ERROR.into_response();
    };
    // (InPieces, inside the gzip: a body longer than one piece is a streaming body to it, whatever its size)
    let in_pieces = streamed || bytes.len() > PIECE;
    let sent = |b: Vec<u8>, parts: axum::http::response::Parts| {
        if in_pieces {
            let mut parts = parts;
            parts.headers.remove(header::CONTENT_LENGTH);
            Response::from_parts(parts, in_pieces_body(b))
        } else {
            Response::from_parts(parts, axum::body::Body::from(b))
        }
    };
    if bytes.len() < 8192 && !in_pieces {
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
        return sent(bytes.to_vec(), parts);
    }
    use std::io::Write as _;
    let mut encoder = flate2::write::GzEncoder::new(Vec::new(), flate2::Compression::new(1));
    match encoder.write_all(&bytes).and_then(|()| encoder.finish()) {
        Ok(z) => {
            parts
                .headers
                .insert(header::CONTENT_ENCODING, HeaderValue::from_static("gzip"));
            if !in_pieces && let Ok(v) = HeaderValue::from_str(&z.len().to_string()) {
                parts.headers.insert(header::CONTENT_LENGTH, v);
            }
            sent(z, parts)
        }
        Err(_) => sent(bytes.to_vec(), parts),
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

/// CPython 3.12's `_PyUnicode_TransformDecimalAndSpaceToASCII`, which `int()` and `float()` run first: ASCII kept
/// as it is (so `\x1c`-`\x1f` stay, unlike `str.strip`), a non-ASCII space made `' '`, a decimal digit of any script
/// made its ASCII digit; None where any other character stands (CPython cuts the text there and refuses it).
fn py_number_ascii(s: &str) -> Option<String> {
    s.chars()
        .map(|c| match c {
            _ if c < '\u{7f}' => Some(c),
            // (Rust's `char::is_whitespace` names the same non-ASCII characters as Python's `str.isspace`)
            _ if c.is_whitespace() => Some(' '),
            _ => ground_plane_rs::port::digit(c).map(|d| char::from(b'0' + d)),
        })
        .collect()
}

/// The spaces `int()` and `float()` strip once the text is ASCII (`Py_ISSPACE`): never `\x1c`-`\x1f`.
fn py_number_space(c: char) -> bool {
    matches!(c, ' ' | '\t' | '\n' | '\x0b' | '\x0c' | '\r')
}

/// The text Python's `float()` / `int()` accept, without `_` (only between digits) and outer spaces.
fn py_number_text(s: &str) -> Option<String> {
    let ascii = py_number_ascii(s)?;
    let t = ascii.trim_matches(py_number_space);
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
    py_float(&optional_env(name, default))
}

/// `float(raw)` of a `str`; `Err` with Python's message where it raises.
fn py_float(raw: &str) -> Result<f64, String> {
    py_number_text(raw)
        .and_then(|t| t.parse::<f64>().ok())
        .ok_or_else(|| {
            format!(
                "ValueError: could not convert string to float: {}",
                py_compat::repr_str(raw)
            )
        })
}

/// `int(optional_env(name, default))`; `Err` with Python's message where it raises.
pub fn int_env(name: &str, default: &str) -> Result<i64, String> {
    py_int(&optional_env(name, default))
}

/// `int(raw)` (base 10) of a `str`; `Err` with Python's message (`%.200R`) where it raises, and where the value
/// does not fit 64 bits.
pub fn py_int(raw: &str) -> Result<i64, String> {
    py_number_text(raw)
        .filter(|t| !t.contains(['.', 'e', 'E']) && !t.to_ascii_lowercase().contains("inf"))
        .and_then(|t| t.parse::<i64>().ok())
        .ok_or_else(|| {
            let repr: String = py_compat::repr_str(raw).chars().take(200).collect();
            format!("ValueError: invalid literal for int() with base 10: {repr}")
        })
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
mod number_tests {
    use super::{py_float, py_int};

    /// `int(s)` and `float(s)` as the venv's CPython 3.12.14 answers them: `\x1c`-`\x1f` are not their spaces
    /// (though `str.strip` strips them), every other space Python names is, and any script's decimal digits count.
    #[test]
    fn int_and_float_read_text_as_cpython_does() {
        let int_err = |s: &str| format!("ValueError: invalid literal for int() with base 10: {s}");
        let float_err = |s: &str| format!("ValueError: could not convert string to float: {s}");
        for (text, int_says, float_says) in [
            (" 5\x1c", Err(r"' 5\x1c'"), Err(r"' 5\x1c'")),
            ("\x1c5", Err(r"'\x1c5'"), Err(r"'\x1c5'")),
            ("5\x1f", Err(r"'5\x1f'"), Err(r"'5\x1f'")),
            (" 2.5\x1e", Err(r"' 2.5\x1e'"), Err(r"' 2.5\x1e'")),
            ("\x1f2.5", Err(r"'\x1f2.5'"), Err(r"'\x1f2.5'")),
            ("5\x1d", Err(r"'5\x1d'"), Err(r"'5\x1d'")),
            (" 5 ", Ok(5), Ok(5.0)),
            ("\t-5\n", Ok(-5), Ok(-5.0)),
            ("\x0b+5\x0c", Ok(5), Ok(5.0)),
            ("\u{a0}5\u{3000}", Ok(5), Ok(5.0)),
            ("\u{85}5", Ok(5), Ok(5.0)),
            ("\u{2028}5\u{2029}", Ok(5), Ok(5.0)),
            ("1_0", Ok(10), Ok(10.0)),
            ("1__0", Err("'1__0'"), Err("'1__0'")),
            ("_1", Err("'_1'"), Err("'_1'")),
            ("\u{665}\u{660}", Ok(50), Ok(50.0)),
            ("\u{ff15}", Ok(5), Ok(5.0)),
            ("\u{180e}5", Err(r"'\u180e5'"), Err(r"'\u180e5'")),
            ("\u{200b}5", Err(r"'\u200b5'"), Err(r"'\u200b5'")),
            ("5\x7f", Err(r"'5\x7f'"), Err(r"'5\x7f'")),
            ("1e3", Err("'1e3'"), Ok(1000.0)),
            ("1.5", Err("'1.5'"), Ok(1.5)),
            ("1\u{a0}2", Err(r"'1\xa02'"), Err(r"'1\xa02'")),
            ("0x10", Err("'0x10'"), Err("'0x10'")),
        ] {
            assert_eq!(py_int(text), int_says.map_err(int_err), "int({text:?})");
            assert_eq!(
                py_float(text),
                float_says.map_err(float_err),
                "float({text:?})"
            );
        }
        assert_eq!(py_float("inf"), Ok(f64::INFINITY));
        assert_eq!(py_float("-Infinity"), Ok(f64::NEG_INFINITY));
        assert!(py_float("nan").is_ok_and(f64::is_nan));
        for word in ["inf", "-Infinity", "nan"] {
            assert_eq!(py_int(word), Err(int_err(&format!("'{word}'"))));
        }
        // `int()` cuts its message's repr at 200 characters (`%.200R`); `float()` does not
        let long = format!("\u{e9}{}", "9".repeat(250));
        assert_eq!(
            py_int(&long),
            Err(int_err(&format!("'\u{e9}{}", "9".repeat(198))))
        );
        assert_eq!(py_float(&long), Err(float_err(&format!("'{long}'"))));
    }

    /// The non-ASCII characters `str.isspace` names in CPython 3.12.14 (every one of them, listed by the venv's
    /// Python) are the ones `char::is_whitespace` names, which `py_number_ascii` relies on.
    #[test]
    fn non_ascii_spaces_are_pythons() {
        let python: [u32; 19] = [
            0x85, 0xa0, 0x1680, 0x2000, 0x2001, 0x2002, 0x2003, 0x2004, 0x2005, 0x2006, 0x2007,
            0x2008, 0x2009, 0x200a, 0x2028, 0x2029, 0x202f, 0x205f, 0x3000,
        ];
        let rust: Vec<u32> = ('\u{80}'..=char::MAX)
            .filter(|c| c.is_whitespace())
            .map(u32::from)
            .collect();
        assert_eq!(rust, python);
    }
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
        // `json.dumps([2.0 ** -24, 2.0 ** 89, 2.0 ** -25])`: the shortest digits that read back, a tie to even
        assert_eq!(
            super::dumps(&json!([2f64.powi(-24), 2f64.powi(89), 2f64.powi(-25)])),
            "[5.960464477539063e-08,6.189700196426902e+26,2.9802322387695312e-08]"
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
            (2f64.powi(-44), "5.684341886080802e-14"),
            (2f64.powi(-24), "5.960464477539063e-8"),
            (2f64.powi(89), "6.189700196426902e26"),
            (2f64.powi(976), "6.386688990511104e293"),
            (2f64.powi(-25), "2.9802322387695312e-8"),
            (2f64.powi(49) + 0.25, "562949953421312.2"),
            (9_999_999_999_999_998.0, "9999999999999998.0"),
            (1e300, "1e300"),
        ] {
            assert_eq!(super::pydantic_float(x), text, "{x:e}");
        }
    }
}

#[cfg(test)]
mod relay_tests {
    use axum::http::{Request, header};
    use tower::ServiceExt;

    /// `RelayEncoding`: with the ask, a compressed reply's Content-Encoding is named x-relay-encoded; without it, or on
    /// a reply that is not compressed, nothing changes.
    #[tokio::test]
    async fn a_compressed_reply_is_named_for_the_relay_only_when_asked() {
        let app = axum::Router::new()
            .route(
                "/packed",
                axum::routing::get(|| async { ([(header::CONTENT_ENCODING, "gzip")], "x") }),
            )
            .route("/plain", axum::routing::get(|| async { "x" }))
            .layer(axum::middleware::from_fn(super::relay_encoding));
        let ask = |path: &str, asked: bool| {
            let mut req = Request::get(path);
            if asked {
                req = req.header("x-relay-encoding", "1");
            }
            req.body(axum::body::Body::empty()).unwrap_or_default()
        };
        let asked = app.clone().oneshot(ask("/packed", true)).await.ok();
        let h = asked
            .as_ref()
            .map(|r| r.headers().clone())
            .unwrap_or_default();
        assert_eq!(
            h.get("x-relay-encoded").map(|v| v.as_bytes()),
            Some(&b"gzip"[..])
        );
        assert!(!h.contains_key(header::CONTENT_ENCODING));
        let unasked = app.clone().oneshot(ask("/packed", false)).await.ok();
        let h = unasked
            .as_ref()
            .map(|r| r.headers().clone())
            .unwrap_or_default();
        assert_eq!(
            h.get(header::CONTENT_ENCODING).map(|v| v.as_bytes()),
            Some(&b"gzip"[..])
        );
        assert!(!h.contains_key("x-relay-encoded"));
        let plain = app.oneshot(ask("/plain", true)).await.ok();
        let h = plain
            .as_ref()
            .map(|r| r.headers().clone())
            .unwrap_or_default();
        assert!(!h.contains_key("x-relay-encoded") && !h.contains_key(header::CONTENT_ENCODING));
    }
}
