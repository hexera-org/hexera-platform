//! `POST /api/v1/chat/attachments` (`api/v1/chat.py` `chat_attachment`, `application/chat_attachments.accept`): keep
//! one file the user attached in the chat or notes box. In Python's order:
//!
//! - the form (`session_id: uuid.UUID = Form(...)`, `file: UploadFile = File(...)`), read as Starlette's
//!   `MultiPartParser` reads it, in one spelling (below); the fields FastAPI refuses are its 422, after the credential's
//!   refusal (`validation::refused_for_owner`);
//! - the session the caller's tenant holds (`get_for_owner`: 404 "Session not found");
//! - a session with a run takes the file only when Opus owns the part (`engineer_chat.owns`, read as card_view reads
//!   it) or the run has ended (`run_takes_files`), else the 409;
//! - the 30 files a conversation holds (422);
//! - the read (`chat_attachments.read`): what the bytes are (chat-attachment-rules-rs `sniffed`), the empty file, the
//!   sizes and the kind no one reads are refused here; every file that is read - a picture decoded and re-encoded
//!   with PIL, a PDF's text with pypdf, a zip's Word document, a text file (whose saved-email form only Python's
//!   email parser reads) - is read by Python's own `read` on the geometry service (`attachment_read`, ADR-012);
//! - the id, the name (chat-attachment-rules-rs `clean_name`), the index entry, the bytes and the read text stored
//!   as minio-py stores them, the entry added under the session row lock (`add_attachment`: "not_found" when the row
//!   is gone or another member's, "running", "full", each dropping what was stored), and `AttachmentOut` built from
//!   chat-attachment-rules-rs `public`.
//!
//! THE FORM. Rust reads the step-file form's spelling (upload_step_file.rs: `multipart/form-data; boundary=B` alone,
//! CRLF line ends, `Name: value` headers - one `Content-Disposition`, at most one `Content-Type` - no preamble, nothing
//! or one CRLF after the close, each delimiter followed by CRLF or the close) with at most two parts: a text field
//! `session_id` (`form-data; name="session_id"`, ASCII, at most 1024 bytes) and a file `file` (`form-data;
//! name="file"; filename="F"`), in either order. A form with no form content type has neither (both missing, 422).
//! Everything else is Python's, decided before anything is counted: other part names, a repeated part, a file named
//! `session_id`, a text field named `file`, a header line past 4096 bytes (python-multipart's 400 past 4224), a body
//! with no Content-Length or one past `BODY_MOST`, the request of a credential only Python reads, a file that must be
//! read when no geometry service is deployed, and a filename holding a character Unicode 15.0 assigned (U+0CF3,
//! U+0ECE, or past the BMP: the API image's CPython 3.11 reads `str.isprintable` with Unicode 14.0, the name rules'
//! port with 15.0).
//!
//! Python's, decided after counting and before anything is written, with the count given back: a part whose
//! ownership card_view does not read as data, a session whose attachment index is not a JSON object, a kept file
//! past one minio-py part (5 MiB: `storage::upload_range` stores only `application/octet-stream`; a text, PDF or Word
//! file that size is handed over before counting), a read text that cannot be stored as UTF-8 (a lone surrogate), and
//! a geometry service that gives no answer (unreachable, refused, timed out: Python reads in process; a `read` that
//! raised in the service is the route's 500, as in Python).

use std::path::Path;

use axum::extract::Request;
use axum::http::{HeaderMap, Method, StatusCode, Uri, header};
use axum::response::Response;
use serde_json::{Map, Value, json};
use sha2::Digest;
use sqlx::Row;

use super::to_python;
use super::upload_step_file::{
    FileSource, Kind, Source, Spool, content_kind, disposition, find, find_from, read,
};
use crate::auth::{self, Credential};
use crate::python_api;
use crate::units::{card_view, projects};

/// `chat_attachments.IMAGE_MAX_BYTES` / `TEXT_MAX_BYTES` / `MAX_PER_SESSION`.
const IMAGE_MAX_BYTES: u64 = 10 * 1024 * 1024;
const TEXT_MAX_BYTES: u64 = 20 * 1024 * 1024;
const MAX_PER_SESSION: usize = 30;
/// The largest body read here: a file past `TEXT_MAX_BYTES` is refused as Python refuses it; a larger body is Python's.
const BODY_MOST: u64 = TEXT_MAX_BYTES + 4 * 1024 * 1024;
/// minio-py's `MIN_PART_SIZE`: a file of at most this many bytes is stored with one PUT (`storage::put_bytes`).
const ONE_PART: usize = 5 * 1024 * 1024;
/// The longest part header line read here: python-multipart refuses one past 4224 bytes (`MultipartParseError`,
/// FastAPI's 400 before the credential), so a longer one is Python's.
const HEADER_LINE_MOST: usize = 4096;
/// The read of a file the service bounds itself (a PDF's 15 s, a picture's pixel cap): this only catches a hang.
const READ_WITHIN_S: u64 = 600;

const KIND_IMAGE: &str = "image";
const KIND_TEXT: &str = "text";
const EMPTY: &str = "That file is empty.";
const TOO_BIG_IMAGE: &str = "That picture is too large: 10 MB is the most.";
const TOO_BIG_FILE: &str = "That file is too large: 20 MB is the most.";
const NOT_ACCEPTED: &str =
    "That kind of file cannot be attached. Pictures, PDF, Word, email and text files can.";
const TOO_MANY_HERE: &str = "This conversation already holds 30 files, the most it can hold.";
const RUN_STARTED: &str = concat!(
    "The run has already started, so a new file cannot reach it. ",
    "Attach it before you approve the next run."
);
const NOT_FOUND: &str = "Session not found";

/// FastAPI's 422 item for a missing form field.
fn missing(field: &str) -> Value {
    json!({ "type": "missing", "loc": ["body", field], "msg": "Field required", "input": null })
}

/// One part of the form, read the one way it is read here.
#[derive(Debug, PartialEq)]
struct Part {
    name: String,
    filename: Option<String>,
    start: u64,
    end: u64,
}

/// `Content-Disposition: form-data; name="N"` (a text field) as `parse_options_header` reads it.
fn field_name(value: &[u8]) -> Option<String> {
    let name = value
        .strip_prefix(b"form-data; name=\"")?
        .strip_suffix(b"\"")?;
    (!name.is_empty()
        && name
            .iter()
            .all(|&b| (0x20..0x7f).contains(&b) && b != b'"' && b != b'\\'))
    .then(|| name.iter().map(|&b| char::from(b)).collect())
}

/// The parts of a body as python-multipart reads them, for the spelling read here (the module's doc); `None` for any
/// other.
fn parts<S: Source + ?Sized>(boundary: &[u8], src: &S) -> std::io::Result<Option<Vec<Part>>> {
    let len = src.size();
    let open = [b"--", boundary, b"\r\n"].concat();
    if read(src, 0, (open.len() as u64).min(len))? != open {
        return Ok(None);
    }
    let delimiter = [b"\r\n--", boundary].concat();
    let mut pos = open.len() as u64;
    let mut found = Vec::new();
    loop {
        if found.len() == 2 {
            return Ok(None);
        }
        let head = read(src, pos, (len - pos).min(16 * 1024))?;
        let mut at = 0;
        let (mut seen_disposition, mut seen_type) = (None, false);
        loop {
            let Some(eol) = find(&head[at..], b"\r\n") else {
                return Ok(None);
            };
            let line = &head[at..at + eol];
            at += eol + 2;
            // python-multipart refuses a header line past DEFAULT_MAX_HEADER_SIZE (4224 bytes): FastAPI's 400
            if line.len() > HEADER_LINE_MOST {
                return Ok(None);
            }
            if line.is_empty() {
                break;
            }
            let Some(colon) = line.iter().position(|&b| b == b':') else {
                return Ok(None);
            };
            let (name, value) = (&line[..colon], &line[colon + 1..]);
            let Some(value) = value.strip_prefix(b" ") else {
                return Ok(None);
            };
            let blank = |b: Option<&u8>| matches!(b, None | Some(b' ' | b'\t'));
            if blank(value.first())
                || blank(value.last())
                || value.contains(&b'\r')
                || value.contains(&b'\n')
            {
                return Ok(None);
            }
            if name.eq_ignore_ascii_case(b"content-disposition") && seen_disposition.is_none() {
                seen_disposition = Some(value.to_vec());
            } else if name.eq_ignore_ascii_case(b"content-type") && !seen_type {
                seen_type = true;
            } else {
                return Ok(None);
            }
        }
        let Some(value) = seen_disposition else {
            return Ok(None);
        };
        let (name, filename) = match (disposition(&value), field_name(&value)) {
            (Some((name, filename)), _) => (name, Some(filename)),
            (None, Some(name)) => (name, None),
            (None, None) => return Ok(None),
        };
        let start = pos + at as u64;
        // the first delimiter from the headers' last line end on ends the content
        let Some(end) = find_from(src, start - 2, &delimiter)? else {
            return Ok(None);
        };
        if end < start {
            return Ok(None);
        }
        found.push(Part {
            name,
            filename,
            start,
            end,
        });
        let after = end + delimiter.len() as u64;
        let next = read(src, after, (len - after).min(4))?;
        match next.as_slice() {
            [b'-', b'-'] | [b'-', b'-', b'\r', b'\n'] => return Ok(Some(found)),
            [b'\r', b'\n', ..] => pos = after + 2,
            _ => return Ok(None),
        }
    }
}

/// What the form gives the route: where the `session_id` field's text is and the file (filename, content range), each when
/// present; `None` when the form is Python's.
type Fields = (Option<(u64, u64)>, Option<(String, u64, u64)>);

fn fields(found: Vec<Part>) -> Option<Fields> {
    let (mut session, mut file) = (None, None);
    for p in found {
        match (p.name.as_str(), p.filename) {
            ("session_id", None) if session.is_none() && p.end - p.start <= 1024 => {
                session = Some((p.start, p.end));
            }
            ("file", Some(filename)) if file.is_none() => file = Some((filename, p.start, p.end)),
            _ => return None,
        }
    }
    Some((session, file))
}

/// The request as it came, to hand to Python whole.
struct Asked {
    method: Method,
    uri: Uri,
    version: axum::http::Version,
    headers: HeaderMap,
    /// the connection's address among them: the rate limiter counts by it, the proxy forwards it
    extensions: axum::http::Extensions,
}

impl Asked {
    fn request(&self, body: axum::body::Body) -> Request {
        let mut req = Request::new(body);
        *req.method_mut() = self.method.clone();
        *req.uri_mut() = self.uri.clone();
        *req.version_mut() = self.version;
        *req.headers_mut() = self.headers.clone();
        *req.extensions_mut() = self.extensions.clone();
        req
    }
}

/// How the read of the file begins, decided from its bytes alone.
enum Reading {
    /// `read`'s refusal from the bytes: (status, line).
    Refused(StatusCode, &'static str),
    /// Read by Python's own `read` on the geometry service; `kind` as `sniffed` tells it.
    Service,
}

pub async fn handle(req: Request) -> Response {
    if auth::left_to_python(req.headers()) {
        return to_python(req).await;
    }
    let boundary = match content_kind(req.headers()) {
        Kind::Python => return to_python(req).await,
        Kind::NotForm => {
            return crate::validation::refused_for_owner(
                req,
                vec![missing("session_id"), missing("file")],
            )
            .await;
        }
        Kind::Multipart(boundary) => boundary,
    };
    let declared = req
        .headers()
        .get(header::CONTENT_LENGTH)
        .and_then(|v| v.to_str().ok())
        .and_then(|v| v.parse::<u64>().ok());
    if !declared.is_some_and(|n| n <= BODY_MOST) {
        return to_python(req).await;
    }
    let (parts_of, body) = req.into_parts();
    let asked = Asked {
        method: parts_of.method.clone(),
        uri: parts_of.uri.clone(),
        version: parts_of.version,
        headers: parts_of.headers.clone(),
        extensions: parts_of.extensions.clone(),
    };
    let spool = match Spool::write(body).await {
        Ok(spool) => spool,
        Err(e) => return python_api::server_error("chat_attachment", e),
    };
    // the form, the session id's text, and the first TEXT_MAX_BYTES + 1 bytes of the file (`file.read(...)`)
    let (path, len) = (spool.path.clone(), spool.len);
    let read_form = tokio::task::spawn_blocking(move || -> std::io::Result<_> {
        let src = FileSource(std::fs::File::open(&path)?, len);
        let Some((session, file)) = parts(&boundary, &src)?.and_then(fields) else {
            return Ok(None);
        };
        let session = match session {
            Some((s, e)) => Some(read(&src, s, e - s)?),
            None => None,
        };
        let file = match file {
            Some((filename, start, end)) => {
                let data = read(&src, start, (end - start).min(TEXT_MAX_BYTES + 1))?;
                Some((filename, start, data))
            }
            None => None,
        };
        Ok(Some((session, file)))
    })
    .await;
    let (session, file) = match read_form {
        Ok(Ok(Some(read))) => read,
        Ok(Ok(None)) => return hand_over(&asked, spool).await,
        Ok(Err(e)) => return python_api::server_error("chat_attachment", e),
        Err(e) => return python_api::server_error("chat_attachment", e),
    };
    // the fields as pydantic judges them: an empty field is missing (FastAPI), a session id must be a UUID
    let mut items = Vec::new();
    let session_id = match session {
        Some(raw) if !raw.is_ascii() => return hand_over(&asked, spool).await,
        Some(raw) if !raw.is_empty() => {
            let text: String = raw.iter().map(|&b| char::from(b)).collect();
            let given = std::collections::HashMap::from([("session_id".to_owned(), text)]);
            match crate::validation::path_uuids(&given, &["session_id"]) {
                Ok(canonical) => canonical["session_id"].parse::<uuid::Uuid>().ok(),
                Err(refused) => {
                    items.extend(refused.into_iter().map(|mut item| {
                        item["loc"] = json!(["body", "session_id"]);
                        item
                    }));
                    None
                }
            }
        }
        _ => {
            items.push(missing("session_id"));
            None
        }
    };
    if file.is_none() {
        items.push(missing("file"));
    }
    let (Some(session_id), Some((filename, start, data))) = (session_id, file) else {
        let req = asked.request(axum::body::Body::empty());
        return crate::validation::refused_for_owner(req, items).await;
    };
    if !unicode_14_alike(&filename) {
        return hand_over(&asked, spool).await;
    }
    let reading = reading_of(&data);
    if matches!(reading, Reading::Service)
        && (!crate::geometry::configured() || (!is_image(&data) && data.len() > ONE_PART))
    {
        return hand_over(&asked, spool).await;
    }

    let counted = crate::rate_limit::plan(&asked.request(axum::body::Body::empty()));
    // (the plan counted with: a hand-over gives back exactly the keys it incremented)
    let given_back = counted.clone();
    if let Some(limited) = crate::rate_limit::enforce(counted).await {
        return limited;
    }
    let (principal, plan_count) = match auth::resolve_counted(&asked.headers).await {
        (Credential::Resolved(p), plan_count) => (p, plan_count),
        (Credential::Refused(res), _) => return res,
        (Credential::Proxy, _) => (projects::unreachable_proxy(), auth::PlanCount::default()),
    };
    // the store and the row are written to the end however the client goes
    let kept = tokio::spawn(async move {
        let got = accept(
            &principal,
            session_id,
            &filename,
            &data,
            reading,
            &spool.path,
            start,
        )
        .await;
        (got, spool)
    })
    .await;
    match kept {
        Ok((Ok(row), _)) => python_api::json(StatusCode::OK, &row),
        Ok((Err(Fail::Refused(status, line)), _)) => {
            python_api::json(status, &json!({ "detail": line }))
        }
        Ok((Err(Fail::Raised(e)), _)) => python_api::server_error("chat_attachment", e),
        Ok((Err(Fail::Python(why)), spool)) => {
            // Python answers the same request whole and counts it: the count made here is given back
            eprintln!("chat attachment: left to Python - session={session_id}: {why}");
            auth::give_back(given_back, plan_count).await;
            hand_over(&asked, spool).await
        }
        Err(e) => python_api::server_error("chat_attachment", e),
    }
}

/// The request again for Python, its body streamed from the spool.
async fn hand_over(asked: &Asked, spool: Spool) -> Response {
    match spool.into_body() {
        Ok(body) => to_python(asked.request(body)).await,
        Err(e) => python_api::server_error("chat_attachment", e),
    }
}

/// Whether `str.isprintable` reads every character of the name alike under Unicode 14.0 (the API image's CPython
/// 3.11) and 15.0 (chat-attachment-rules-rs, CPython 3.12): Unicode 15.0 assigned U+0CF3 and U+0ECE in the BMP and
/// the rest of its new characters past it, so a name with neither and nothing past the BMP is read alike.
fn unicode_14_alike(name: &str) -> bool {
    name.chars()
        .all(|c| (c as u32) < 0x10000 && !matches!(c, '\u{0cf3}' | '\u{0ece}'))
}

/// Whether the bytes are a picture (`sniff`'s "png" / "jpeg" / "webp", told by the first 12 bytes alone).
fn is_image(data: &[u8]) -> bool {
    let head = data[..data.len().min(12)].to_vec();
    matches!(
        chat_attachment_rules_rs::port::sniffed(head)
            .ok()
            .flatten()
            .as_deref(),
        Some("png" | "jpeg" | "webp")
    )
}

/// `chat_attachments.read`'s refusals from the bytes alone, in its order: the empty file, a picture past its size,
/// any other file past its size (whatever it is: a zip's Word check cannot make it a picture), a kind no one reads.
fn reading_of(data: &[u8]) -> Reading {
    let size = data.len() as u64;
    if data.is_empty() {
        return Reading::Refused(StatusCode::UNPROCESSABLE_ENTITY, EMPTY);
    }
    if is_image(data) {
        return if size > IMAGE_MAX_BYTES {
            Reading::Refused(StatusCode::PAYLOAD_TOO_LARGE, TOO_BIG_IMAGE)
        } else {
            Reading::Service
        };
    }
    if size > TEXT_MAX_BYTES {
        return Reading::Refused(StatusCode::PAYLOAD_TOO_LARGE, TOO_BIG_FILE);
    }
    match chat_attachment_rules_rs::port::sniffed(data.to_vec()) {
        Ok(None) => Reading::Refused(StatusCode::UNSUPPORTED_MEDIA_TYPE, NOT_ACCEPTED),
        _ => Reading::Service,
    }
}

/// How the accept ends before its row.
enum Fail {
    /// Python raises: its blameless 500.
    Raised(String),
    /// Python answers the request whole (why, logged).
    Python(String),
    /// The route's own refusal.
    Refused(StatusCode, String),
}

impl From<String> for Fail {
    fn from(e: String) -> Self {
        Fail::Raised(e)
    }
}

impl From<&str> for Fail {
    fn from(e: &str) -> Self {
        Fail::Raised(e.to_owned())
    }
}

impl From<sqlx::Error> for Fail {
    fn from(e: sqlx::Error) -> Self {
        Fail::Raised(e.to_string())
    }
}

fn refused<T>(status: StatusCode, line: &str) -> Result<T, Fail> {
    Err(Fail::Refused(status, line.to_owned()))
}

/// `index_of`'s count of an attachment index as stored: an object's keys, nothing for NULL; `None` for anything else,
/// which `dict(s.attachments or {})` reads in its own way.
fn held(index: &Option<Value>) -> Option<usize> {
    match index {
        None | Some(Value::Null) => Some(0),
        Some(Value::Object(m)) => Some(m.len()),
        Some(_) => None,
    }
}

/// `run_takes_files` for a session with a run: Opus owns the part, or the run has ended.
async fn run_takes_files(sid: uuid::Uuid, job: uuid::Uuid) -> Result<bool, Fail> {
    let session = match card_view::session_of(sid).await {
        Ok(Some(session)) => session,
        Ok(None) => return Err(Fail::Python("the session went away".into())),
        Err(why) => return Err(Fail::Python(why)),
    };
    let owner = card_view::owner_of(&session, &sid.hyphenated().to_string())
        .await
        .map_err(Fail::Python)?;
    match owner.opus {
        Some(true) => return Ok(true),
        Some(false) => {}
        None => {
            return Err(Fail::Python(
                "whether Opus owns the part was not read".into(),
            ));
        }
    }
    let pool = crate::db::pool().ok_or("database settings unreadable")?;
    // a run whose state cannot be read is treated as going
    let status = sqlx::query("SELECT status::text AS status FROM simulation_jobs WHERE id = $1")
        .bind(job)
        .fetch_optional(pool)
        .await
        .ok()
        .flatten()
        .and_then(|r| r.try_get::<String, _>("status").ok());
    Ok(matches!(
        status.as_deref(),
        Some("succeeded" | "failed" | "cancelled")
    ))
}

/// What the service's `attachment_read` gives back, read.
struct Got {
    kind: String,
    mime: String,
    data: Vec<u8>,
    text: Vec<u8>,
    chars: Value,
    pages: Value,
    cut: Value,
    width: Value,
    height: Value,
}

/// `chat_attachments.read` on the geometry service, for the bytes the route read (`data`, also at `start` in `path`).
async fn read_on_service(data: &[u8], path: &Path, start: u64) -> Result<Got, Fail> {
    use base64::Engine;
    let answer = crate::geometry::call_raw(
        "attachment_read",
        &json!({}),
        path,
        start,
        data.len() as u64,
        READ_WITHIN_S,
    )
    .await
    .map_err(|e| {
        // `read` raised in the service: Python's route raises too (its 500); a service that could not answer
        // (unreachable, refused, timed out) is no answer of the route's: Python reads the file in process
        if e.0.contains("answered 500 Internal Server Error: {\"") {
            Fail::Raised(e.0)
        } else {
            Fail::Python(e.0)
        }
    })?;
    if let Some(no) = answer.get("refused") {
        let status = no["status"]
            .as_u64()
            .and_then(|s| u16::try_from(s).ok())
            .and_then(|s| StatusCode::from_u16(s).ok())
            .ok_or("attachment_read: a refusal without a status")?;
        let line = no["line"]
            .as_str()
            .ok_or("attachment_read: a refusal without its line")?;
        return refused(status, line);
    }
    if let Some(why) = answer.get("python").and_then(Value::as_str) {
        return Err(Fail::Python(why.to_owned()));
    }
    let b64 = |v: &Value| -> Result<Option<Vec<u8>>, Fail> {
        match v {
            Value::Null => Ok(None),
            Value::String(s) => base64::engine::general_purpose::STANDARD
                .decode(s)
                .map(Some)
                .map_err(|e| Fail::Raised(format!("attachment_read: {e}"))),
            _ => Err(Fail::Raised("attachment_read: an unreadable answer".into())),
        }
    };
    let text = |k: &str| {
        answer[k]
            .as_str()
            .map(str::to_owned)
            .ok_or_else(|| Fail::Raised(format!("attachment_read: no {k}")))
    };
    let kind = text("kind")?;
    // every key the answer always carries (`data` null for the bytes sent), and what the kind always holds: a text's
    // chars and cut, a picture's width and height
    let needed: &[&str] = if kind == KIND_TEXT {
        &["chars", "cut"]
    } else {
        &["width", "height"]
    };
    let field = |k: &str| match answer.get(k) {
        Some(v) if !(needed.contains(&k) && v.is_null()) => Ok(v.clone()),
        _ => Err(Fail::Raised(format!("attachment_read: no {k}"))),
    };
    Ok(Got {
        mime: text("mime")?,
        data: b64(&field("data")?)?.unwrap_or_else(|| data.to_vec()),
        text: b64(&field("text")?)?.ok_or("attachment_read: no text")?,
        chars: field("chars")?,
        pages: field("pages")?,
        cut: field("cut")?,
        width: field("width")?,
        height: field("height")?,
        kind,
    })
}

/// `chat_attachments.new_id`: `secrets.token_hex(8)`.
fn new_id() -> Result<String, Fail> {
    let mut raw = [0u8; 8];
    getrandom::fill(&mut raw).map_err(|e| Fail::Raised(e.to_string()))?;
    Ok(raw.iter().map(|b| format!("{b:02x}")).collect())
}

/// `chat_attachments.object_key` (`user_pictures.attachment_key`).
fn object_key(sid: uuid::Uuid, aid: &str, part: &str) -> String {
    format!("sessions/{sid}/attachments/{aid}/{part}")
}

/// `chat_attachments.entry_for`: the session index's entry for one kept file.
fn entry_for(aid: &str, name: &str, got: &Got, sid: uuid::Uuid) -> Value {
    let digest: String = sha2::Sha256::digest(&got.data)
        .iter()
        .map(|b| format!("{b:02x}"))
        .collect();
    let mut entry = Map::new();
    let mut put = |k: &str, v: Value| {
        entry.insert(k.to_owned(), v);
    };
    put("kind", json!(got.kind));
    put("name", json!(name));
    put("mime", json!(got.mime));
    put("bytes", json!(got.data.len()));
    put("object_key", json!(object_key(sid, aid, "file")));
    put("sha256", json!(digest));
    // datetime.now(UTC).isoformat(timespec="seconds")
    let at = chrono::Utc::now().format("%Y-%m-%dT%H:%M:%S+00:00");
    put("at", json!(at.to_string()));
    if got.kind == KIND_TEXT {
        put("text_key", json!(object_key(sid, aid, "text.txt")));
        put("chars", got.chars.clone());
        put("cut", got.cut.clone());
        if !got.pages.is_null() {
            put("pages", got.pages.clone());
        }
    } else {
        put("width", got.width.clone());
        put("height", got.height.clone());
    }
    Value::Object(entry)
}

/// `accept` after the credential: the public row as `AttachmentOut` gives it, or how the request ends.
async fn accept(
    p: &auth::Principal,
    sid: uuid::Uuid,
    filename: &str,
    data: &[u8],
    reading: Reading,
    path: &Path,
    start: u64,
) -> Result<Value, Fail> {
    let pool = crate::db::pool().ok_or("database settings unreadable")?;
    let (where_, arg) = projects::scope("chat_sessions", p);
    let row = sqlx::query(&format!(
        "SELECT chat_sessions.job_id, chat_sessions.attachments FROM chat_sessions \
         WHERE chat_sessions.id = $2 AND {where_}"
    ))
    .bind(arg)
    .bind(sid)
    .fetch_optional(pool)
    .await?;
    let Some(row) = row else {
        return refused(StatusCode::NOT_FOUND, NOT_FOUND);
    };
    let job: Option<uuid::Uuid> = row.try_get("job_id")?;
    let index: Option<Value> = row.try_get("attachments")?;
    let with_run = job.is_some();
    if let Some(job) = job
        && !run_takes_files(sid, job).await?
    {
        return refused(StatusCode::CONFLICT, RUN_STARTED);
    }
    let Some(count) = held(&index) else {
        return Err(Fail::Python(
            "an attachment index that is not an object".into(),
        ));
    };
    if count >= MAX_PER_SESSION {
        return refused(StatusCode::UNPROCESSABLE_ENTITY, TOO_MANY_HERE);
    }
    let got = match reading {
        Reading::Refused(status, line) => return refused(status, line),
        Reading::Service => read_on_service(data, path, start).await?,
    };
    if got.data.len() > ONE_PART {
        return Err(Fail::Python("a kept picture past one minio-py part".into()));
    }
    let aid = new_id()?;
    let fallback = if got.kind == KIND_IMAGE {
        "pasted.png"
    } else {
        "file.txt"
    };
    let shown = chat_attachment_rules_rs::port::clean_name(json!(filename), fallback.to_owned())?;
    let entry = entry_for(&aid, &shown, &got, sid);
    let file_key = object_key(sid, &aid, "file");
    crate::storage::put_bytes(&file_key, got.data.clone(), &got.mime).await?;
    let text_key = (got.kind == KIND_TEXT).then(|| object_key(sid, &aid, "text.txt"));
    if let Some(key) = &text_key {
        crate::storage::put_bytes(key, got.text.clone(), "text/plain; charset=utf-8").await?;
    }

    // the entry under the session row lock (`add_attachment`): the run may have started, or another file filled the
    // session, while this one was read - then its bytes are dropped
    let mut tx = pool.begin().await?;
    let locked = sqlx::query(
        "SELECT owner_id, job_id, attachments FROM chat_sessions WHERE chat_sessions.id = $1 FOR UPDATE",
    )
    .bind(sid)
    .fetch_optional(&mut *tx)
    .await?;
    let status = match &locked {
        None => "not_found",
        Some(r) if r.try_get::<String, _>("owner_id")? != p.owner_id => "not_found",
        Some(r) if r.try_get::<Option<uuid::Uuid>, _>("job_id")?.is_some() && !with_run => {
            "running"
        }
        Some(r) => match held(&r.try_get("attachments")?) {
            Some(n) if n >= MAX_PER_SESSION => "full",
            Some(_) => "added",
            None => {
                return Err(Fail::Raised(
                    "an attachment index that is not an object".into(),
                ));
            }
        },
    };
    if status == "added" {
        sqlx::query(
            "UPDATE chat_sessions SET attachments = (CASE WHEN coalesce(jsonb_typeof(attachments), 'null') = 'null' \
             THEN '{}'::jsonb ELSE attachments END) || jsonb_build_object($2::text, $3::jsonb), \
             updated_at = now() WHERE chat_sessions.id = $1",
        )
        .bind(sid)
        .bind(&aid)
        .bind(&entry)
        .execute(&mut *tx)
        .await?;
        tx.commit().await?;
    } else {
        drop(tx);
        // best effort: the bytes of a refused file are swept with the session
        for key in std::iter::once(&file_key).chain(text_key.as_ref()) {
            let _ = crate::storage::delete_object(key).await;
        }
        return match status {
            "not_found" => refused(StatusCode::NOT_FOUND, NOT_FOUND),
            "running" => refused(StatusCode::CONFLICT, RUN_STARTED),
            _ => refused(StatusCode::UNPROCESSABLE_ENTITY, TOO_MANY_HERE),
        };
    }
    // `AttachmentOut` from `public(aid, entry)`: every field, None as null
    let row = chat_attachment_rules_rs::port::public(aid, entry)?;
    Ok(Value::Object(
        chat_attachment_rules_rs::port::PUBLIC_KEYS
            .iter()
            .map(|k| ((*k).to_owned(), row.get(*k).cloned().unwrap_or(Value::Null)))
            .collect(),
    ))
}

#[cfg(test)]
mod tests {
    use super::*;

    fn body(parts: &[(&str, Option<&str>, &[u8])]) -> Vec<u8> {
        let mut out = Vec::new();
        for (name, filename, content) in parts {
            out.extend_from_slice(b"--ab\r\nContent-Disposition: form-data; name=\"");
            out.extend_from_slice(name.as_bytes());
            out.push(b'"');
            if let Some(f) = filename {
                out.extend_from_slice(format!("; filename=\"{f}\"").as_bytes());
            }
            out.extend_from_slice(b"\r\n\r\n");
            out.extend_from_slice(content);
            out.extend_from_slice(b"\r\n");
        }
        out.extend_from_slice(b"--ab--\r\n");
        out
    }

    #[test]
    fn the_two_fields_in_either_order() {
        let sid = b"0a5e0000-0000-4000-8000-000000000001";
        for b in [
            body(&[("session_id", None, sid), ("file", Some("a.png"), b"xy")]),
            body(&[("file", Some("a.png"), b"xy"), ("session_id", None, sid)]),
        ] {
            let found = parts(b"ab", &b[..]).expect("read").expect("read here");
            let (session, file) = fields(found).expect("fields");
            let (s, e) = session.expect("session");
            assert_eq!(&b[s as usize..e as usize], sid);
            let (filename, start, end) = file.expect("file");
            assert_eq!(
                (filename.as_str(), &b[start as usize..end as usize]),
                ("a.png", &b"xy"[..])
            );
        }
    }

    #[test]
    fn other_shapes_are_python_s() {
        let three = body(&[
            ("session_id", None, b"x"),
            ("file", Some("a"), b"y"),
            ("note", None, b"z"),
        ]);
        assert!(parts(b"ab", &three[..]).expect("read").is_none());
        let named = body(&[("other", None, b"x")]);
        assert!(fields(parts(b"ab", &named[..]).expect("read").expect("parts")).is_none());
        let twice = body(&[("file", Some("a"), b"x"), ("file", Some("b"), b"y")]);
        assert!(fields(parts(b"ab", &twice[..]).expect("read").expect("parts")).is_none());
        let lf =
            b"--ab\nContent-Disposition: form-data; name=\"file\"; filename=\"a\"\n\nx\n--ab--\n";
        assert!(parts(b"ab", &lf[..]).expect("read").is_none());
        let empty_file = body(&[("file", Some(""), b"")]);
        let (session, file) =
            fields(parts(b"ab", &empty_file[..]).expect("read").expect("parts")).expect("fields");
        assert!(session.is_none());
        let (_, start, end) = file.expect("file");
        assert_eq!(start, end);
    }

    #[test]
    fn refusals_by_bytes() {
        assert!(matches!(
            reading_of(b""),
            Reading::Refused(StatusCode::UNPROCESSABLE_ENTITY, EMPTY)
        ));
        assert!(matches!(
            reading_of(b"<svg/>"),
            Reading::Refused(_, NOT_ACCEPTED)
        ));
        assert!(matches!(reading_of(b"PK\x03\x04"), Reading::Service));
        assert!(matches!(reading_of(b"notes"), Reading::Service));
        let mut big = b"\x89PNG\r\n\x1a\n".to_vec();
        big.resize(IMAGE_MAX_BYTES as usize + 1, 0);
        assert!(matches!(
            reading_of(&big),
            Reading::Refused(_, TOO_BIG_IMAGE)
        ));
        big.truncate(IMAGE_MAX_BYTES as usize);
        assert!(matches!(reading_of(&big), Reading::Service));
    }
}
