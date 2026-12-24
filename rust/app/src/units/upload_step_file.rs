//! `POST /api/v1/upload/step-file` (`api/v1/upload.py` `upload_step_file`): a geometry file in a multipart body.
//! The policy here, the bytes checked by the geometry service (rust/DECISIONS.md ADR-012): the form read as
//! Starlette's `MultiPartParser` (python-multipart) reads it, the name, the quota and the session (committed first,
//! as Python commits it), the empty file, then the service's `upload_check` (`checked_upload`, `named_as_read`,
//! `sha256_of`, `_declared_unit_evidence` on the uploaded bytes), the write-ahead cleanup intent, the object stored
//! as minio-py stores it, the source transaction (with its compensation), the scout, the greeting and `StepFileOut`.
//!
//! THE FORM. Rust reads only one shape of body, the one every browser and HTTP library sends for one file:
//! `Content-Type: multipart/form-data; boundary=B` (B plain RFC 2046 characters, no other parameter), a body that
//! opens with `--B CRLF`, ONE part whose headers are `Content-Disposition: form-data; name="N"; filename="F"` and at
//! most a `Content-Type`, each `Name: value` with one space, CRLF line ends, the content, then `CRLF --B--` with
//! nothing or one CRLF after it, and no `CRLF --B` inside the content. N `file` is the upload; any other N (with a
//! filename) leaves `file` missing: FastAPI's 422. A request with no form content type at all (none, JSON, text) has
//! an empty form: the same 422. Everything else is Python's, decided before anything is counted: the
//! `application/x-www-form-urlencoded` form, a multipart content type with other parameters, quotes or a boundary
//! outside those characters, no `Content-Length` or one past the size limit (so Python's own 413 stays Python's),
//! more than one part (the assembly's `parts`, text fields, a second file), a part named `parts`, a text field, a
//! name or filename with a quote or a backslash, other part headers, repeated headers, a header line past
//! python-multipart's 4224 bytes (its 400), LF line ends, a preamble or epilogue, a missing close, and a content
//! holding the delimiter.

use std::path::PathBuf;

use axum::extract::Request;
use axum::http::{HeaderMap, StatusCode, header};
use axum::response::Response;
use futures_util::StreamExt;
use serde_json::{Value, json};
use tokio::io::AsyncWriteExt;

use super::upload_finalize::{
    Checked, Scope, create_session, record_source, resolve, scout_and_greet,
};
use super::{MAX_FILE_BYTES, STORE_DOWN, checked_name, quota_refusal, to_python};
use crate::auth::{self, Credential, Principal};
use crate::python_api::{self, json as respond};

/// python-multipart 0.0.31's `DEFAULT_MAX_HEADER_SIZE` (4096 + 128), which Starlette's parser keeps: a part header
/// line (its name, the colon, the spaces after it and its value, as `advance_header_size` counts them; here the whole
/// line, as the one shape read has one space and no blank around the value) past it raises `MultipartParseError`,
/// FastAPI's 400 "There was an error parsing the body". Such a form is Python's.
pub(super) const HEADER_LINE_MOST: usize = 4096 + 128;

/// The read-back and check of an upload of up to the size limit ran with no bound in process: only a hang ends it.
const UPLOAD_CHECK_WITHIN_S: u64 = 3600;

/// FastAPI's 422 for the form without a `file` part.
fn missing() -> Vec<Value> {
    vec![
        json!({ "type": "missing", "loc": ["body", "file"], "msg": "Field required", "input": null }),
    ]
}

/// How Starlette reads the request's form, decided from its `Content-Type` alone.
#[derive(Debug, PartialEq)]
pub(super) enum Kind {
    /// No form content type: `request.form()` is empty without reading the body.
    NotForm,
    /// `multipart/form-data` with this boundary, in the one spelling read here.
    Multipart(Vec<u8>),
    /// Anything else: Python's.
    Python,
}

/// Python's `str.strip()` on the ASCII a header value holds.
fn py_strip(s: &str) -> &str {
    s.trim_matches(|c: char| c.is_ascii_whitespace() || ('\x1c'..='\x1f').contains(&c))
}

/// RFC 2046 `bcharsnospace`.
fn bchar(b: u8) -> bool {
    b.is_ascii_alphanumeric() || b"'()+_,-./:=?".contains(&b)
}

/// `Request._get_form`'s `parse_options_header(content_type)` (python-multipart): the type, lower-cased and stripped
/// when the value has no `;`, else the first `;` segment as written; a multipart boundary from its params.
pub(super) fn kind_of(value: Option<&str>) -> Kind {
    let Some(v) = value.filter(|v| !v.is_empty()) else {
        return Kind::NotForm;
    };
    if !v.bytes().all(|b| b == b'\t' || (0x20..0x7f).contains(&b)) {
        return Kind::Python;
    }
    let form = |t: &str| t == "multipart/form-data" || t == "application/x-www-form-urlencoded";
    if !v.contains(';') {
        return if form(py_strip(&v.to_ascii_lowercase())) {
            Kind::Python
        } else {
            Kind::NotForm
        };
    }
    // quotes change how `_parseparam` splits; none are read here
    if v.contains(['"', '\\']) {
        return Kind::Python;
    }
    let segments: Vec<&str> = v.split(';').map(py_strip).collect();
    if segments[0].contains('=') || segments.iter().skip(1).any(|s| s.is_empty()) {
        return Kind::Python;
    }
    if segments[0] == "application/x-www-form-urlencoded" {
        return Kind::Python;
    }
    if segments[0] != "multipart/form-data" {
        return Kind::NotForm;
    }
    let [_, param] = segments[..] else {
        return Kind::Python;
    };
    let Some((key, boundary)) = param.split_once('=') else {
        return Kind::Python;
    };
    let boundary = py_strip(boundary);
    if !py_strip(key).eq_ignore_ascii_case("boundary")
        || boundary.is_empty()
        || boundary.len() > 70
        || !boundary.bytes().all(bchar)
    {
        return Kind::Python;
    }
    Kind::Multipart(boundary.as_bytes().to_vec())
}

/// `kind_of` on the request's headers: a repeated or unreadable `Content-Type` is Python's.
pub(super) fn content_kind(headers: &HeaderMap) -> Kind {
    let mut all = headers.get_all(header::CONTENT_TYPE).iter();
    let first = all.next();
    if all.next().is_some() {
        return Kind::Python;
    }
    match first.map(|v| v.to_str()) {
        None => Kind::NotForm,
        Some(Ok(v)) => kind_of(Some(v)),
        Some(Err(_)) => Kind::Python,
    }
}

/// What the form holds, read the one way it is read here.
#[derive(Debug, PartialEq)]
pub(super) enum Form {
    Python,
    /// No `file` part: FastAPI's 422.
    Missing,
    /// The upload: its filename as Starlette decodes it, and where its content lies in the body.
    File {
        filename: String,
        start: u64,
        end: u64,
    },
}

/// A body read by offset: the request spooled to a file, or bytes in a test.
pub(super) trait Source {
    fn size(&self) -> u64;
    fn read_exact_at(&self, buf: &mut [u8], offset: u64) -> std::io::Result<()>;
}

impl Source for [u8] {
    fn size(&self) -> u64 {
        self.len() as u64
    }
    fn read_exact_at(&self, buf: &mut [u8], offset: u64) -> std::io::Result<()> {
        let start = usize::try_from(offset).map_err(std::io::Error::other)?;
        let got = self
            .get(start..start + buf.len())
            .ok_or_else(|| std::io::Error::from(std::io::ErrorKind::UnexpectedEof))?;
        buf.copy_from_slice(got);
        Ok(())
    }
}

pub(super) struct FileSource(pub(super) std::fs::File, pub(super) u64);

impl Source for FileSource {
    fn size(&self) -> u64 {
        self.1
    }
    fn read_exact_at(&self, buf: &mut [u8], offset: u64) -> std::io::Result<()> {
        std::os::unix::fs::FileExt::read_exact_at(&self.0, buf, offset)
    }
}

pub(super) fn read<S: Source + ?Sized>(src: &S, offset: u64, len: u64) -> std::io::Result<Vec<u8>> {
    let mut buf = vec![0u8; usize::try_from(len).map_err(std::io::Error::other)?];
    src.read_exact_at(&mut buf, offset)?;
    Ok(buf)
}

pub(super) fn find(hay: &[u8], needle: &[u8]) -> Option<usize> {
    hay.windows(needle.len()).position(|w| w == needle)
}

/// The first `needle` at or after `from`, read a megabyte at a time.
pub(super) fn find_from<S: Source + ?Sized>(
    src: &S,
    from: u64,
    needle: &[u8],
) -> std::io::Result<Option<u64>> {
    const CHUNK: u64 = 1024 * 1024;
    let n = needle.len() as u64;
    let mut at = from;
    while at + n <= src.size() {
        let len = (CHUNK + n - 1).min(src.size() - at);
        let buf = read(src, at, len)?;
        if let Some(i) = find(&buf, needle) {
            return Ok(Some(at + i as u64));
        }
        at += CHUNK;
    }
    Ok(None)
}

/// Starlette's `_user_safe_decode` with the default charset: UTF-8, else latin-1.
pub(super) fn user_safe_decode(raw: &[u8]) -> String {
    match std::str::from_utf8(raw) {
        Ok(s) => s.to_owned(),
        Err(_) => raw.iter().map(|&b| char::from(b)).collect(),
    }
}

/// `Content-Disposition: form-data; name="N"; filename="F"` as `parse_options_header` reads it: (N, F); `None` for
/// any other spelling (a text field among them).
pub(super) fn disposition(value: &[u8]) -> Option<(String, String)> {
    let rest = value.strip_prefix(b"form-data; name=\"")?;
    let q = rest.iter().position(|&b| b == b'"')?;
    let (name, rest) = (&rest[..q], &rest[q + 1..]);
    let filename = rest.strip_prefix(b"; filename=\"")?.strip_suffix(b"\"")?;
    if name.contains(&b'\\') || filename.contains(&b'\\') || filename.contains(&b'"') {
        return None;
    }
    Some((user_safe_decode(name), user_safe_decode(filename)))
}

/// The body read as python-multipart reads it, for the one shape read here (the module's doc); `Form::Python` for
/// any other.
pub(super) fn parse<S: Source + ?Sized>(boundary: &[u8], src: &S) -> std::io::Result<Form> {
    let len = src.size();
    let head = read(src, 0, len.min(64 * 1024))?;
    let open = [b"--", boundary, b"\r\n"].concat();
    if !head.starts_with(&open) {
        return Ok(Form::Python);
    }
    let mut pos = open.len();
    let (mut seen_disposition, mut seen_type) = (None, false);
    loop {
        let Some(eol) = find(&head[pos..], b"\r\n") else {
            return Ok(Form::Python);
        };
        let line = &head[pos..pos + eol];
        pos += eol + 2;
        if line.len() > HEADER_LINE_MOST {
            return Ok(Form::Python);
        }
        if line.is_empty() {
            break;
        }
        let Some(colon) = line.iter().position(|&b| b == b':') else {
            return Ok(Form::Python);
        };
        let (name, value) = (&line[..colon], &line[colon + 1..]);
        let Some(value) = value.strip_prefix(b" ") else {
            return Ok(Form::Python);
        };
        let blank = |b: Option<&u8>| matches!(b, None | Some(b' ' | b'\t'));
        if blank(value.first())
            || blank(value.last())
            || value.contains(&b'\r')
            || value.contains(&b'\n')
        {
            return Ok(Form::Python);
        }
        if name.eq_ignore_ascii_case(b"content-disposition") && seen_disposition.is_none() {
            seen_disposition = Some(value.to_vec());
        } else if name.eq_ignore_ascii_case(b"content-type") && !seen_type {
            seen_type = true;
        } else {
            return Ok(Form::Python);
        }
    }
    let Some((name, filename)) = seen_disposition.as_deref().and_then(disposition) else {
        return Ok(Form::Python);
    };
    let start = pos as u64;
    let close = [b"\r\n--", boundary, b"--"].concat();
    let tail_len = (close.len() as u64 + 2).min(len);
    let tail = read(src, len - tail_len, tail_len)?;
    let end = if tail.ends_with(&[close.as_slice(), b"\r\n"].concat()) {
        len - close.len() as u64 - 2
    } else if tail.ends_with(&close) {
        len - close.len() as u64
    } else {
        return Ok(Form::Python);
    };
    if end < start {
        return Ok(Form::Python);
    }
    // the first delimiter from the headers' last line end on must be the close: one part, the content whole
    let delimiter = [b"\r\n--", boundary].concat();
    if find_from(src, start - 2, &delimiter)? != Some(end) {
        return Ok(Form::Python);
    }
    Ok(match name.as_str() {
        "file" => Form::File {
            filename,
            start,
            end,
        },
        "parts" => Form::Python,
        _ => Form::Missing,
    })
}

/// The request body on this process's disk, removed when dropped.
pub(super) struct Spool {
    pub(super) path: PathBuf,
    pub(super) len: u64,
}

impl Drop for Spool {
    fn drop(&mut self) {
        let _ = std::fs::remove_file(&self.path);
    }
}

impl Spool {
    pub(super) async fn write(body: axum::body::Body) -> Result<Self, String> {
        let path = std::env::temp_dir().join(format!("hexera-step-file-{}", uuid::Uuid::new_v4()));
        let mut file = tokio::fs::File::create(&path)
            .await
            .map_err(|e| e.to_string())?;
        let mut spool = Self { path, len: 0 };
        let mut stream = body.into_data_stream();
        while let Some(chunk) = stream.next().await {
            let chunk = chunk.map_err(|e| e.to_string())?;
            file.write_all(&chunk).await.map_err(|e| e.to_string())?;
            spool.len += chunk.len() as u64;
        }
        file.flush().await.map_err(|e| e.to_string())?;
        Ok(spool)
    }

    /// The body again, for Python: streamed from the spool, which goes when it has been read.
    pub(super) fn into_body(self) -> Result<axum::body::Body, String> {
        let file = std::fs::File::open(&self.path).map_err(|e| e.to_string())?;
        let file = tokio::fs::File::from_std(file);
        let left = self.len;
        let chunks = futures_util::stream::unfold(
            (file, left, self),
            |(mut file, left, spool)| async move {
                use tokio::io::AsyncReadExt;
                if left == 0 {
                    return None;
                }
                let mut buf =
                    vec![0u8; usize::try_from(left.min(1024 * 1024)).unwrap_or(1024 * 1024)];
                match file.read_exact(&mut buf).await {
                    Ok(n) => Some((
                        Ok::<Vec<u8>, std::io::Error>(buf),
                        (file, left - n as u64, spool),
                    )),
                    Err(e) => Some((Err(e), (file, 0, spool))),
                }
            },
        );
        Ok(axum::body::Body::from_stream(chunks))
    }
}

pub async fn handle(req: Request) -> Response {
    // without a geometry service the bytes can only be checked in the Python API
    if !crate::geometry::configured() || auth::left_to_python(req.headers()) {
        return to_python(req).await;
    }
    let boundary = match content_kind(req.headers()) {
        Kind::Python => return to_python(req).await,
        Kind::NotForm => return crate::validation::refused_for_owner(req, missing()).await,
        Kind::Multipart(boundary) => boundary,
    };
    let declared = req
        .headers()
        .get(header::CONTENT_LENGTH)
        .and_then(|v| v.to_str().ok())
        .and_then(|v| v.parse::<u64>().ok());
    // a body past the limit can hold a file past it: Python's own 413, after the session it opens
    if !declared.is_some_and(|n| n <= MAX_FILE_BYTES as u64) {
        return to_python(req).await;
    }
    let (parts, body) = req.into_parts();
    let spool = match Spool::write(body).await {
        Ok(spool) => spool,
        Err(e) => return python_api::server_error("upload", e),
    };
    let path = spool.path.clone();
    let len = spool.len;
    let form = tokio::task::spawn_blocking(move || {
        let file = std::fs::File::open(&path)?;
        parse(&boundary, &FileSource(file, len))
    })
    .await;
    let (filename, start, end) = match form {
        Ok(Ok(Form::File {
            filename,
            start,
            end,
        })) => (filename, start, end),
        Ok(Ok(Form::Missing)) => {
            let req = Request::from_parts(parts, axum::body::Body::empty());
            return crate::validation::refused_for_owner(req, missing()).await;
        }
        Ok(Ok(Form::Python)) => {
            return match spool.into_body() {
                Ok(body) => to_python(Request::from_parts(parts, body)).await,
                Err(e) => python_api::server_error("upload", e),
            };
        }
        Ok(Err(e)) => return python_api::server_error("upload", e),
        Err(e) => return python_api::server_error("upload", e),
    };
    let req = Request::from_parts(parts, axum::body::Body::empty());
    let counted = crate::rate_limit::plan(&req);
    let headers = req.headers().clone();
    drop(req);
    if let Some(limited) = crate::rate_limit::enforce(counted).await {
        return limited;
    }
    let principal = match auth::resolve(&headers).await {
        Credential::Resolved(p) => p,
        Credential::Refused(res) => return res,
        Credential::Proxy => {
            return python_api::server_error("upload", "unexpected credential");
        }
    };
    match step_file(&principal, &filename, &spool, start, end).await {
        Ok((status, body)) => respond(status, &body),
        Err(e) => python_api::server_error("upload", e),
    }
}

fn detail(status: StatusCode, text: &str) -> (StatusCode, Value) {
    (status, json!({ "detail": text }))
}

/// `_close_intent`: best effort by design, the sweep reaches the same conclusion from the object itself.
async fn close_intent(pool: &sqlx::PgPool, object_key: &str, detail: &str) {
    let closed = async {
        let mut tx = pool.begin().await?;
        resolve(&mut tx, object_key, "resolved_deleted", detail).await?;
        tx.commit().await
    }
    .await;
    if let Err(e) = closed {
        eprintln!(
            "upload_step_file: could not close the cleanup intent for {object_key} (it stays pending for maintenance): {e}"
        );
    }
}

/// `upload_step_file`, for a form holding one file and nothing else.
async fn step_file(
    p: &Principal,
    filename: &str,
    spool: &Spool,
    start: u64,
    end: u64,
) -> Result<(StatusCode, Value), String> {
    let (filename, suffix) = match checked_name(filename)? {
        Ok(named) => named,
        Err(refusal) => return Ok((StatusCode::UNPROCESSABLE_ENTITY, refusal)),
    };
    let pool = crate::db::pool().ok_or("database settings unreadable")?;
    // the quota, and the session opened and committed before a byte is kept
    let opened = async {
        let mut tx = pool.begin().await?;
        if let Some(message) = quota_refusal(&mut tx, &p.owner_id).await? {
            return Ok(Err(message));
        }
        let session_id = create_session(&mut tx, p).await?;
        tx.commit().await?;
        Ok::<_, sqlx::Error>(Ok(session_id))
    }
    .await;
    let session_id = match opened {
        Ok(Ok(session_id)) => session_id,
        Ok(Err(message)) => return Ok(detail(StatusCode::TOO_MANY_REQUESTS, &message)),
        Err(e) => {
            eprintln!("upload_step_file: failed to create session: {e}");
            return Ok(detail(
                StatusCode::INTERNAL_SERVER_ERROR,
                "Failed to create chat session",
            ));
        }
    };
    if end == start {
        return Ok(detail(
            StatusCode::UNPROCESSABLE_ENTITY,
            "Uploaded file is empty",
        ));
    }

    // the content check, the digest and the declared unit, on the uploaded bytes (the geometry service)
    let args =
        json!({ "suffix": suffix, "filename": filename, "session_id": session_id.to_string() });
    let read = crate::geometry::call_raw(
        "upload_check",
        &args,
        &spool.path,
        start,
        end - start,
        UPLOAD_CHECK_WITHIN_S,
    )
    .await?;
    if let Some(refused) = read.get("refused") {
        let status = refused["status"]
            .as_u64()
            .and_then(|s| u16::try_from(s).ok())
            .and_then(|s| StatusCode::from_u16(s).ok())
            .ok_or("upload_check: a refusal without a status")?;
        return Ok((status, json!({ "detail": refused["detail"] })));
    }
    let checked = Checked::from(&read).ok_or("upload_check: an unreadable answer")?;
    let scope = Scope::new(uuid::Uuid::new_v4(), p);

    // WRITE-AHEAD CLEANUP INTENT, committed before the object exists; refused (fail closed) when it cannot be
    let intent = sqlx::query(
        "INSERT INTO source_object_cleanups (id, source_id, object_key, state, owner_id, organization_id) \
         VALUES ($1, $2, $3, 'pending', $4, $5) ON CONFLICT (object_key) DO NOTHING",
    )
    .bind(uuid::Uuid::new_v4())
    .bind(scope.source_id)
    .bind(&scope.object_key)
    .bind(&p.owner_id)
    .bind(scope.organization)
    .execute(pool)
    .await;
    if let Err(e) = intent {
        eprintln!(
            "upload_step_file: could not record the source cleanup intent - session_id={session_id}: {e}"
        );
        return Ok(detail(StatusCode::SERVICE_UNAVAILABLE, STORE_DOWN));
    }
    if let Err(e) =
        crate::storage::upload_range(&scope.object_key, &spool.path, start, end - start).await
    {
        eprintln!("upload_step_file: object upload failed - session_id={session_id}: {e}");
        close_intent(
            pool,
            &scope.object_key,
            "object write failed; nothing was stored",
        )
        .await;
        return Ok(detail(StatusCode::SERVICE_UNAVAILABLE, STORE_DOWN));
    }

    // the source transaction; a failure removes this exact object (compensation) and closes its intent
    let recorded = async {
        let mut tx = pool.begin().await.map_err(|e| e.to_string())?;
        let payloads = record_source(&mut tx, &scope, p, &checked, session_id).await?;
        tx.commit().await.map_err(|e| e.to_string())?;
        Ok::<_, String>(payloads)
    }
    .await;
    let (source, interpretation) = match recorded {
        Ok(payloads) => payloads,
        Err(e) => {
            eprintln!("upload_step_file: failed to persist the geometry source: {e}");
            match crate::storage::delete_object(&scope.object_key).await {
                Ok(()) => close_intent(pool, &scope.object_key, "compensated at upload time").await,
                Err(e) => eprintln!(
                    "upload_step_file: compensation delete failed for source {} - the recorded cleanup intent \
                     stays pending and maintenance will retry it: {e}",
                    scope.source_id
                ),
            }
            return Ok(detail(
                StatusCode::INTERNAL_SERVER_ERROR,
                "Failed to record the uploaded geometry.",
            ));
        }
    };
    let greeting = scout_and_greet(
        pool,
        p,
        session_id,
        &source,
        &interpretation,
        "upload_step_file",
    )
    .await;
    Ok((
        StatusCode::OK,
        json!({ "session_id": session_id.to_string(), "step_filename": checked.filename,
                "intake_greeting": greeting }),
    ))
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn content_types() {
        assert_eq!(kind_of(None), Kind::NotForm);
        assert_eq!(kind_of(Some("application/json")), Kind::NotForm);
        assert_eq!(kind_of(Some("multipart/form-data")), Kind::Python);
        assert_eq!(
            kind_of(Some("multipart/form-data; boundary=ab")),
            Kind::Multipart(b"ab".to_vec())
        );
        assert_eq!(
            kind_of(Some("Multipart/Form-Data; boundary=ab")),
            Kind::NotForm
        );
    }

    #[test]
    fn one_file() {
        let body = b"--ab\r\nContent-Disposition: form-data; name=\"file\"; filename=\"a.step\"\r\n\r\nxyz\r\n--ab--\r\n";
        let start = find(body, b"xyz").expect("content") as u64;
        assert_eq!(
            parse(b"ab", &body[..]).expect("read"),
            Form::File {
                filename: "a.step".into(),
                start,
                end: start + 3
            }
        );
        let two = b"--ab\r\nContent-Disposition: form-data; name=\"file\"; filename=\"a.step\"\r\n\r\nx\r\n--ab\r\n\
                    Content-Disposition: form-data; name=\"parts\"; filename=\"b.step\"\r\n\r\ny\r\n--ab--";
        assert_eq!(parse(b"ab", &two[..]).expect("read"), Form::Python);
    }

    /// python-multipart 0.0.31 (the venv's) reads a part header line of 4223 and 4224 bytes and raises
    /// "Maximum header size exceeded" at 4225, a Content-Type line or a Content-Disposition line alike, however the
    /// body is cut into chunks: the first two are read here, the third is Python's (its 400).
    #[test]
    fn header_lines_up_to_python_multiparts_limit() {
        for (len, read_here) in [(4223, true), (4224, true), (4225, false)] {
            let ct = [
                b"Content-Type: application/octet-stream; pad=".as_slice(),
                &b"x".repeat(len - 44),
            ]
            .concat();
            let cd = [
                b"Content-Disposition: form-data; name=\"file\"; filename=\"".as_slice(),
                &b"p".repeat(len - 61),
                b".step\"",
            ]
            .concat();
            assert_eq!((ct.len(), cd.len()), (len, len));
            let with_type = [
                b"--ab\r\nContent-Disposition: form-data; name=\"file\"; filename=\"a.step\"\r\n"
                    .as_slice(),
                &ct,
                b"\r\n\r\nxyz\r\n--ab--\r\n",
            ]
            .concat();
            let named = [b"--ab\r\n".as_slice(), &cd, b"\r\n\r\nxyz\r\n--ab--\r\n"].concat();
            for (body, filename) in [
                (with_type, "a.step".to_owned()),
                (named, format!("{}.step", "p".repeat(len - 61))),
            ] {
                let start = find(&body, b"xyz").expect("content") as u64;
                let want = if read_here {
                    Form::File {
                        filename,
                        start,
                        end: start + 3,
                    }
                } else {
                    Form::Python
                };
                assert_eq!(parse(b"ab", &body[..]).expect("read"), want, "{len}");
            }
        }
    }

    /// Every multipart case `rust/tools/check_validation.py` had FastAPI judge (`*-multipart.json` beside the cases
    /// file): the front door reads the same file, refuses the same missing `file`, or leaves the request to Python.
    #[test]
    #[ignore = "needs the cases rust/tools/check_validation.sh writes"]
    fn every_fastapi_verdict_is_the_same_here_for_the_step_file_form() {
        use base64_free::decode;
        let path = std::env::var("VALIDATION_CASES").expect("VALIDATION_CASES");
        let path = path.strip_suffix(".json").map_or_else(
            || format!("{path}-multipart"),
            |p| format!("{p}-multipart.json"),
        );
        let cases: Vec<Value> =
            serde_json::from_str(&std::fs::read_to_string(path).expect("cases")).expect("json");
        let (mut read_here, mut refused, mut left) = (0, 0, 0);
        let mut wrong = Vec::new();
        for c in &cases {
            let body = decode(c["body_b64"].as_str().expect("body"));
            let got = match kind_of(c["content_type"].as_str()) {
                Kind::Python => Form::Python,
                Kind::NotForm => Form::Missing,
                Kind::Multipart(b) => parse(&b, &body[..]).expect("read"),
            };
            let same = match (c["status"].as_u64(), got) {
                (_, Form::Python) => {
                    left += 1;
                    true
                }
                (Some(422), Form::Missing) => {
                    refused += 1;
                    c["text"].as_str() == Some(&python_api::dumps(&json!({ "detail": missing() })))
                }
                (
                    Some(200),
                    Form::File {
                        filename,
                        start,
                        end,
                    },
                ) => {
                    read_here += 1;
                    use sha2::Digest;
                    let content = &body[usize::try_from(start).expect("start")
                        ..usize::try_from(end).expect("end")];
                    let digest: String = sha2::Sha256::digest(content)
                        .iter()
                        .map(|b| format!("{b:02x}"))
                        .collect();
                    c["values"]
                        == json!({ "file": { "file": { "filename": filename, "sha256": digest } }, "parts": null })
                }
                _ => false,
            };
            if !same {
                wrong.push(c.clone());
            }
        }
        println!(
            "{} multipart cases: {read_here} files read and {refused} refused as FastAPI does, {left} left to Python",
            cases.len()
        );
        assert!(
            wrong.is_empty(),
            "{} of {} differ, e.g. {}",
            wrong.len(),
            cases.len(),
            serde_json::to_string_pretty(&wrong[..wrong.len().min(3)]).unwrap_or_default()
        );
    }

    /// Standard base64 for the test's cases (no crate needed for one test).
    mod base64_free {
        pub fn decode(s: &str) -> Vec<u8> {
            let value = |c: u8| -> u32 {
                match c {
                    b'A'..=b'Z' => u32::from(c - b'A'),
                    b'a'..=b'z' => u32::from(c - b'a') + 26,
                    b'0'..=b'9' => u32::from(c - b'0') + 52,
                    b'+' => 62,
                    _ => 63,
                }
            };
            let mut out = Vec::new();
            for chunk in s.as_bytes().chunks(4) {
                let pad = chunk.iter().filter(|&&c| c == b'=').count();
                let n = chunk
                    .iter()
                    .map(|&c| if c == b'=' { 0 } else { value(c) })
                    .fold(0u32, |acc, v| (acc << 6) | v);
                let bytes = [(n >> 16) as u8, (n >> 8) as u8, n as u8];
                out.extend_from_slice(&bytes[..3 - pad]);
            }
            out
        }
    }
}
