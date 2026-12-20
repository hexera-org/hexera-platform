//! The provider HTTP exchange the Python layer gets from its SDK clients, reproduced over reqwest
//! (ADR-004: no SDK). What is reproduced is what reaches the provider or the caller:
//!
//! - the openai client (`openai` 1.109, used for openai, deepinfra and deepseek): POST to
//!   `<base_url>/<path>`, `Authorization: Bearer`, the `x-stainless-retry-count` and
//!   `x-stainless-read-timeout` headers, and its OWN retry loop (2 retries on 408/409/429/5xx, timeouts
//!   and connection errors; `retry-after-ms`/`retry-after` up to 60 s honoured, else 0.5 s doubling to
//!   8 s with `1 - 0.25 * random()` jitter). That loop runs inside each routing attempt in Python too
//!   (the client is built with the SDK's default max_retries), so a 429 there is three requests.
//! - the anthropic client (`anthropic` 2.14, `max_retries=0`): POST to `<base_url>/v1/messages` with
//!   `anthropic-version`, the joined `anthropic-beta`, the stream helper headers, no retry.
//! - the error each SDK raises for a status, a timeout or a broken connection (errors.rs), and the
//!   server-sent-event decoding both SDKs share.
//!
//! Not reproduced: the SDKs' platform headers (`user-agent`, `x-stainless-os`, `-arch`, `-lang`,
//! `-package-version`, `-runtime`, `-runtime-version`, `-async`), which name the Python client; they
//! carry no request content and no provider reads them for the call.

use std::time::Duration;

use bytes::Bytes;
use futures_util::StreamExt;
use serde_json::Value;

use crate::errors::{CallError, Kind, Sdk};
use crate::runtime::{Runtime, Sleeper};

pub const ANTHROPIC_API_VERSION: &str = "2026-10-21";
const INITIAL_RETRY_DELAY: f64 = 0.5;
const MAX_RETRY_DELAY: f64 = 8.0;

/// One HTTP client and what the SDK client was built with.
#[derive(Clone)]
pub struct Endpoint {
    pub sdk: Sdk,
    pub http: reqwest::Client,
    pub base_url: String,
    pub api_key: String,
    /// the read timeout as the SDK writes it in `x-stainless-read-timeout` (Python's str of it)
    pub read_timeout_header: String,
    pub max_retries: u32,
}

/// What a success answered: a body to read whole, or a stream of server-sent events.
pub struct Answer {
    pub status: u16,
    pub headers: Vec<(String, String)>,
    pub response: reqwest::Response,
}

impl Endpoint {
    /// `connect`/`read` in seconds, `read_header` the SDK's rendering of the read timeout.
    pub fn new(
        sdk: Sdk,
        base_url: &str,
        api_key: &str,
        connect: f64,
        read: f64,
        read_header: String,
        max_retries: u32,
    ) -> Result<Endpoint, CallError> {
        let to_d = |s: f64| Duration::try_from_secs_f64(s.max(0.0)).ok();
        let mut b = reqwest::Client::builder();
        if let Some(d) = to_d(connect) {
            b = b.connect_timeout(d);
        }
        if let Some(d) = to_d(read) {
            b = b.read_timeout(d);
        }
        let http = b
            .build()
            .map_err(|e| CallError::other("RuntimeError", e.to_string()))?;
        Ok(Endpoint {
            sdk,
            http,
            base_url: base_url.to_owned(),
            api_key: api_key.to_owned(),
            read_timeout_header: read_header,
            max_retries,
        })
    }

    /// `base_url` with its trailing slash enforced, joined with a relative path.
    fn url(&self, path: &str) -> String {
        let base = if self.base_url.ends_with('/') {
            self.base_url.clone()
        } else {
            format!("{}/", self.base_url)
        };
        format!("{base}{}", path.trim_start_matches('/'))
    }

    fn request(
        &self,
        path: &str,
        body: &[u8],
        retries_taken: u32,
        extra: &[(String, String)],
    ) -> reqwest::RequestBuilder {
        let mut r = self
            .http
            .post(self.url(path))
            .header("content-type", "application/json")
            .header("accept", "application/json");
        if self.sdk == Sdk::Anthropic {
            r = r
                .header("anthropic-version", ANTHROPIC_API_VERSION)
                .header("x-stainless-timeout", "NOT_GIVEN");
        }
        r = r
            .header("x-stainless-retry-count", retries_taken.to_string())
            .header("x-stainless-read-timeout", &self.read_timeout_header);
        for (k, v) in extra {
            r = r.header(k.as_str(), v.as_str());
        }
        if !self.api_key.is_empty() {
            r = r.header("authorization", format!("Bearer {}", self.api_key));
        }
        r.header("user-agent", "hexera-model-inference/0.1")
            .body(body.to_vec())
    }

    /// One SDK call: the request, the SDK's retries, and its error for a refused answer.
    pub async fn post(
        &self,
        rt: &Runtime,
        path: &str,
        body: &Value,
        extra: &[(String, String)],
    ) -> Result<Answer, CallError> {
        let bytes =
            serde_json::to_vec(body).map_err(|e| CallError::other("TypeError", e.to_string()))?;
        let max = self.max_retries;
        let mut retries_taken = 0u32;
        loop {
            let remaining = max - retries_taken;
            let sent = self
                .request(path, &bytes, retries_taken, extra)
                .send()
                .await;
            let response = match sent {
                Ok(r) => r,
                Err(e) => {
                    if remaining > 0 {
                        self.sleep_for_retry(rt, retries_taken, None).await;
                        retries_taken += 1;
                        continue;
                    }
                    return Err(if e.is_timeout() {
                        CallError::api_timeout(self.sdk)
                    } else {
                        CallError::api_connection(self.sdk)
                    });
                }
            };
            let status = response.status().as_u16();
            let headers = header_pairs(response.headers());
            if (200..300).contains(&status) {
                return Ok(Answer {
                    status,
                    headers,
                    response,
                });
            }
            if remaining > 0 && should_retry(status, &headers) {
                self.sleep_for_retry(rt, retries_taken, Some(&headers))
                    .await;
                retries_taken += 1;
                continue;
            }
            let text = match response.bytes().await {
                Ok(b) => String::from_utf8_lossy(&b).into_owned(),
                Err(e) => return Err(body_error(&e)),
            };
            return Err(status_error_from_text(self.sdk, status, &text, headers));
        }
    }

    async fn sleep_for_retry(
        &self,
        rt: &Runtime,
        retries_taken: u32,
        headers: Option<&[(String, String)]>,
    ) {
        let remaining = self.max_retries - retries_taken;
        let wait = calculate_retry_timeout(rt, self.max_retries, remaining, headers);
        log::info!(target: "openai._base_client", "Retrying request in {wait} seconds");
        rt.clock.sleep(Sleeper::Sdk, wait).await;
    }
}

fn header_pairs(h: &reqwest::header::HeaderMap) -> Vec<(String, String)> {
    h.iter()
        .map(|(k, v)| {
            (
                k.as_str().to_ascii_lowercase(),
                String::from_utf8_lossy(v.as_bytes()).into_owned(),
            )
        })
        .collect()
}

fn header<'a>(headers: &'a [(String, String)], name: &str) -> Option<&'a str> {
    headers
        .iter()
        .find(|(k, _)| k == name)
        .map(|(_, v)| v.as_str())
}

/// `_should_retry`.
fn should_retry(status: u16, headers: &[(String, String)]) -> bool {
    match header(headers, "x-should-retry") {
        Some("true") => return true,
        Some("false") => return false,
        _ => {}
    }
    matches!(status, 408 | 409 | 429) || status >= 500
}

/// `_parse_retry_after_header`.
fn parse_retry_after(headers: &[(String, String)]) -> Option<f64> {
    if let Some(ms) = header(headers, "retry-after-ms").and_then(py_compat::parse_float) {
        return Some(ms / 1000.0);
    }
    let raw = header(headers, "retry-after")?;
    if let Some(s) = py_compat::parse_float(raw) {
        return Some(s);
    }
    let date = chrono::DateTime::parse_from_rfc2822(py_compat::strip(raw)).ok()?;
    let now = std::time::SystemTime::now()
        .duration_since(std::time::UNIX_EPOCH)
        .map(|d| d.as_secs_f64())
        .unwrap_or(0.0);
    Some(date.timestamp() as f64 - now)
}

/// `_calculate_retry_timeout`.
fn calculate_retry_timeout(
    rt: &Runtime,
    max_retries: u32,
    remaining: u32,
    headers: Option<&[(String, String)]>,
) -> f64 {
    if let Some(after) = headers.and_then(parse_retry_after)
        && after > 0.0
        && after <= 60.0
    {
        return after;
    }
    let nb = f64::from((max_retries - remaining).min(1000));
    let sleep = (INITIAL_RETRY_DELAY * 2f64.powf(nb)).min(MAX_RETRY_DELAY);
    let jitter = 1.0 - 0.25 * rt.sdk_random();
    let t = sleep * jitter;
    if t >= 0.0 { t } else { 0.0 }
}

/// `_make_status_error_from_response`: the text stripped and read as JSON; the message the SDK writes.
pub fn status_error_from_text(
    sdk: Sdk,
    status: u16,
    text: &str,
    headers: Vec<(String, String)>,
) -> CallError {
    let stripped = py_compat::strip(text);
    let (body, msg) = match crate::py::json_loads(stripped.as_bytes()) {
        Ok(v) => {
            let m = format!("Error code: {status} - {}", py_compat::repr(&v));
            (Some(v), m)
        }
        Err(_) => (
            Some(Value::String(stripped.to_owned())),
            if stripped.is_empty() {
                format!("Error code: {status}")
            } else {
                stripped.to_owned()
            },
        ),
    };
    CallError::status_error(sdk, status, msg, body, headers)
}

/// An error while reading a body or a stream after the response began: httpx's own exception
/// (the SDKs do not wrap it).
pub fn body_error(e: &reqwest::Error) -> CallError {
    if e.is_timeout() {
        CallError::other("ReadTimeout", "")
    } else {
        CallError::other(
            "RemoteProtocolError",
            "peer closed connection without sending complete message body (incomplete chunked read)",
        )
    }
}

/// A whole body read as the SDK reads a non-streamed answer: JSON when the content type says so (a
/// `JSONDecodeError` when it is not), else JSON if it parses, else the text itself.
pub enum Parsed {
    Json(Value),
    Text(String),
}

pub async fn read_body(answer: Answer) -> Result<Parsed, CallError> {
    let ctype = header(&answer.headers, "content-type")
        .unwrap_or("*")
        .split(';')
        .next()
        .unwrap_or("")
        .to_owned();
    let bytes = answer.response.bytes().await.map_err(|e| body_error(&e))?;
    match crate::py::json_loads(&bytes) {
        Ok(v) => Ok(Parsed::Json(v)),
        Err(msg) if ctype.ends_with("json") => Err(CallError::other("JSONDecodeError", msg)),
        Err(_) => Ok(Parsed::Text(String::from_utf8_lossy(&bytes).into_owned())),
    }
}

/// One server-sent event.
#[derive(Clone, Debug, Default, PartialEq)]
pub struct Sse {
    pub event: Option<String>,
    pub data: String,
}

impl Sse {
    /// `sse.json()`: `json.loads(data)`.
    pub fn json(&self) -> Result<Value, CallError> {
        crate::py::json_loads(self.data.as_bytes())
            .map_err(|m| CallError::other("JSONDecodeError", m))
    }
}

/// The SDKs' `SSEDecoder` over a response body.
pub struct SseStream {
    body: futures_util::stream::BoxStream<'static, Result<Bytes, reqwest::Error>>,
    buf: Vec<u8>,
    /// How much of `buf` holds no line end (each chunk is searched once, not from byte 0 again).
    scanned: usize,
    event: Option<String>,
    data: Vec<String>,
    last_id: Option<String>,
    retry: Option<i64>,
    done: bool,
}

impl SseStream {
    pub fn new(answer: Answer) -> SseStream {
        SseStream {
            body: answer.response.bytes_stream().boxed(),
            buf: Vec::new(),
            scanned: 0,
            event: None,
            data: Vec::new(),
            last_id: None,
            retry: None,
            done: false,
        }
    }

    /// `decode(line)`: an event when the line ends one.
    fn decode(&mut self, line: &str) -> Option<Sse> {
        if line.is_empty() {
            if self.event.is_none()
                && self.data.is_empty()
                && self.last_id.is_none()
                && self.retry.is_none()
            {
                return None;
            }
            let sse = Sse {
                event: self.event.take(),
                data: self.data.join("\n"),
            };
            self.data.clear();
            self.retry = None;
            return Some(sse);
        }
        if line.starts_with(':') {
            return None;
        }
        let (field, value) = match line.split_once(':') {
            Some((f, v)) => (f, v.strip_prefix(' ').unwrap_or(v)),
            None => (line, ""),
        };
        match field {
            "event" => self.event = Some(value.to_owned()),
            "data" => self.data.push(value.to_owned()),
            "id" => {
                if !value.contains('\0') {
                    self.last_id = Some(value.to_owned());
                }
            }
            "retry" => self.retry = value.parse().ok(),
            _ => {}
        }
        None
    }

    fn next_line(&mut self) -> Option<Result<String, CallError>> {
        let Some(found) = self.buf[self.scanned..]
            .iter()
            .position(|&b| b == b'\n' || b == b'\r')
        else {
            self.scanned = self.buf.len();
            return None;
        };
        let pos = self.scanned + found;
        let mut end = pos + 1;
        if self.buf[pos] == b'\r' {
            match self.buf.get(pos + 1) {
                Some(b'\n') => end = pos + 2,
                Some(_) => {}
                // a lone \r at the end of what has arrived: wait for the next byte
                None if !self.done => {
                    self.scanned = pos;
                    return None;
                }
                None => {}
            }
        }
        // the SDKs decode each line strictly: bytes that are not UTF-8 raise UnicodeDecodeError
        let line = match std::str::from_utf8(&self.buf[..pos]) {
            Ok(text) => Ok(text.to_owned()),
            Err(e) => Err(unicode_decode_error(&self.buf[..pos], &e)),
        };
        self.buf.drain(..end);
        self.scanned = 0;
        Some(line)
    }

    /// The next event, `None` at the end of the body.
    pub async fn next(&mut self) -> Option<Result<Sse, CallError>> {
        loop {
            while let Some(line) = self.next_line() {
                let line = match line {
                    Ok(line) => line,
                    Err(e) => {
                        self.done = true;
                        return Some(Err(e));
                    }
                };
                if let Some(sse) = self.decode(&line) {
                    return Some(Ok(sse));
                }
            }
            if self.done {
                return None;
            }
            match self.body.next().await {
                Some(Ok(chunk)) => {
                    self.buf.extend_from_slice(&chunk);
                    // a bound the SDKs do not have, kept on purpose: one unfinished line past 64 MiB
                    // is no provider's stream, and holding it would only grow the process
                    if self.buf.len() > MAX_SSE_LINE {
                        self.done = true;
                        return Some(Err(CallError::other(
                            "RemoteProtocolError",
                            "a server-sent event line longer than 64 MiB".to_owned(),
                        )));
                    }
                }
                Some(Err(e)) => {
                    self.done = true;
                    return Some(Err(body_error(&e)));
                }
                None => self.done = true,
            }
        }
    }
}

/// Is this the error kind a `ValueError` handler catches? (anthropic.py catches ValueError around the
/// stream: the SDK's tool-input parser raises one.)
pub fn is_value_error(e: &CallError) -> bool {
    // UnicodeDecodeError and JSONDecodeError are ValueError subclasses
    e.kind == Kind::Other
        && matches!(
            e.class.as_str(),
            "ValueError" | "JSONDecodeError" | "UnicodeDecodeError"
        )
}

/// The longest unfinished server-sent event line held (see `SseStream::next`).
const MAX_SSE_LINE: usize = 64 * 1024 * 1024;

/// Python's `UnicodeDecodeError` text for `bytes.decode("utf-8")` failing on this line.
fn unicode_decode_error(line: &[u8], e: &std::str::Utf8Error) -> CallError {
    let at = e.valid_up_to();
    let byte = line[at];
    let reason = match e.error_len() {
        None => "unexpected end of data",
        Some(_)
            if (0x80..=0xbf).contains(&byte) || byte >= 0xf5 || byte == 0xc0 || byte == 0xc1 =>
        {
            "invalid start byte"
        }
        Some(_) => "invalid continuation byte",
    };
    // the bad sequence's length: Python names one byte, or the range a longer sequence spans
    let span = e.error_len().unwrap_or(line.len() - at);
    let which = if span <= 1 {
        format!("byte 0x{byte:02x} in position {at}")
    } else {
        format!("bytes in position {at}-{}", at + span - 1)
    };
    CallError::other(
        "UnicodeDecodeError",
        format!("'utf-8' codec can't decode {which}: {reason}"),
    )
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn a_line_that_is_not_utf8_is_refused_as_python_decodes_it() {
        // each text is CPython 3.12's own for that line
        let cases: [(&[u8], &str); 5] = [
            (
                b"\xf0\x9f\x28",
                "'utf-8' codec can't decode bytes in position 0-1: invalid continuation byte",
            ),
            (
                b"ok \xe2",
                "'utf-8' codec can't decode byte 0xe2 in position 3: unexpected end of data",
            ),
            (
                b"data: \xe2\x28",
                "'utf-8' codec can't decode byte 0xe2 in position 6: invalid continuation byte",
            ),
            (
                b"data: \xff",
                "'utf-8' codec can't decode byte 0xff in position 6: invalid start byte",
            ),
            (
                b"data: \xe2\x82",
                "'utf-8' codec can't decode bytes in position 6-7: unexpected end of data",
            ),
        ];
        for (line, text) in cases {
            let e = std::str::from_utf8(line).unwrap_err();
            let got = unicode_decode_error(line, &e);
            assert_eq!(got.class, "UnicodeDecodeError");
            assert_eq!(got.text, text);
            assert!(is_value_error(&got));
        }
    }
}
