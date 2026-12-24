//! The object store (`adapters/object_storage/minio.py`): MinIO locally, Google Cloud Storage through
//! its S3-interoperability endpoint in production, both with SigV4. Only what the ported routes use.

use chrono::{DateTime, Utc};
use hmac::{Hmac, Mac};
use sha2::{Digest, Sha256};

use crate::python_api::optional_env;

fn hmac(key: &[u8], msg: &str) -> Vec<u8> {
    let mut mac = Hmac::<Sha256>::new_from_slice(key).expect("HMAC takes a key of any length");
    mac.update(msg.as_bytes());
    mac.finalize().into_bytes().to_vec()
}

fn hex(bytes: &[u8]) -> String {
    bytes.iter().map(|b| format!("{b:02x}")).collect()
}

/// S3's URI encoding: unreserved characters stay, everything else is `%XX` (upper hex); `/` stays
/// only in a path.
fn uri_encode(s: &str, keep_slash: bool) -> String {
    s.bytes()
        .map(|b| match b {
            b'A'..=b'Z' | b'a'..=b'z' | b'0'..=b'9' | b'-' | b'_' | b'.' | b'~' => {
                char::from(b).to_string()
            }
            b'/' if keep_slash => "/".into(),
            _ => format!("%{b:02X}"),
        })
        .collect()
}

/// The store's settings (`settings/providers.py`).
struct Store {
    endpoint: String,
    public_endpoint: String,
    secure: bool,
    region: String,
    access_key: String,
    secret_key: String,
    bucket: String,
}

fn store() -> Store {
    let endpoint = optional_env("MINIO_ENDPOINT", "localhost:9000");
    let public = optional_env("MINIO_PUBLIC_ENDPOINT", "");
    Store {
        endpoint: endpoint.clone(),
        public_endpoint: if public.trim().is_empty() {
            endpoint
        } else {
            public.trim().to_owned()
        },
        secure: optional_env("MINIO_SECURE", "false").trim().to_lowercase() == "true",
        region: optional_env("MINIO_REGION", "us-east-1"),
        access_key: optional_env("MINIO_ACCESS_KEY", "minioadmin"),
        secret_key: optional_env("MINIO_SECRET_KEY", "minioadmin"),
        bucket: optional_env("MINIO_BUCKET", "mesh-artifacts"),
    }
}

/// A presigned URL for one method on one key, signed against the PUBLIC endpoint (the client holding
/// it is outside this process's network, and the host is part of the signature), as minio-py's
/// `presigned_put_object` / `presigned_get_object` make it: query-string SigV4, only `host` signed,
/// `UNSIGNED-PAYLOAD`.
pub fn presigned(
    method: &str,
    object_key: &str,
    expires_seconds: i64,
    now: DateTime<Utc>,
) -> String {
    presigned_with(method, object_key, expires_seconds, now, &[])
}

/// `presigned` with extra signed query parameters (`response-content-disposition`), which minio-py
/// writes before its own `X-Amz-*` ones; the canonical query that is signed is sorted.
pub fn presigned_with(
    method: &str,
    object_key: &str,
    expires_seconds: i64,
    now: DateTime<Utc>,
    extra: &[(&str, String)],
) -> String {
    let s = store();
    let host = s.public_endpoint.clone();
    sign_url(&s, &host, method, object_key, expires_seconds, now, extra)
}

/// The SigV4 query-string signature against `host`.
fn sign_url(
    s: &Store,
    host: &str,
    method: &str,
    object_key: &str,
    expires_seconds: i64,
    now: DateTime<Utc>,
    extra: &[(&str, String)],
) -> String {
    let stamp = now.format("%Y%m%dT%H%M%SZ").to_string();
    let day = now.format("%Y%m%d").to_string();
    let scope = format!("{day}/{}/s3/aws4_request", s.region);
    let path = uri_encode(&format!("/{}/{}", s.bucket, object_key), true);
    let amz = [
        ("X-Amz-Algorithm", "AWS4-HMAC-SHA256".to_owned()),
        ("X-Amz-Credential", format!("{}/{scope}", s.access_key)),
        ("X-Amz-Date", stamp.clone()),
        ("X-Amz-Expires", expires_seconds.to_string()),
        ("X-Amz-SignedHeaders", "host".to_owned()),
    ];
    let encoded = |pairs: &[(&str, String)]| -> Vec<String> {
        pairs
            .iter()
            .map(|(k, v)| format!("{}={}", uri_encode(k, false), uri_encode(v, false)))
            .collect()
    };
    // as written in the URL: the extra parameters, then minio's own
    let query = [encoded(extra), encoded(&amz)].concat().join("&");
    // as signed: sorted
    let mut canonical = [encoded(extra), encoded(&amz)].concat();
    canonical.sort();
    let canonical = canonical.join("&");
    let request = format!("{method}\n{path}\n{canonical}\nhost:{host}\n\nhost\nUNSIGNED-PAYLOAD");
    let to_sign = format!(
        "AWS4-HMAC-SHA256\n{stamp}\n{scope}\n{}",
        hex(&Sha256::digest(request.as_bytes()))
    );
    let mut key = hmac(format!("AWS4{}", s.secret_key).as_bytes(), &day);
    for part in [s.region.as_str(), "s3", "aws4_request"] {
        key = hmac(&key, part);
    }
    let signature = hex(&hmac(&key, &to_sign));
    let scheme = if s.secure { "https" } else { "http" };
    format!("{scheme}://{host}{path}?{query}&X-Amz-Signature={signature}")
}

/// `contracts/object_storage.py` `normalize_key`: the key as the store reads it, or the reason it is
/// refused.
pub fn normalize_key(object_key: &str) -> Result<String, String> {
    if object_key.is_empty() {
        return Err(format!("empty object key: '{object_key}'"));
    }
    let b = object_key.as_bytes();
    if object_key.starts_with('/')
        || object_key.contains('\\')
        || (b.len() >= 2 && b[0].is_ascii_alphabetic() && b[1] == b':')
        || object_key
            .split('/')
            .any(|seg| matches!(seg, "" | "." | ".."))
    {
        return Err(format!("object key refused: {object_key}"));
    }
    Ok(object_key.to_owned())
}

/// `MinioStore.stat_object(...).size_bytes`: the stored object's size, asked of the INTERNAL
/// endpoint (this process's view of the network) with a signed HEAD, as minio-py's `stat_object`.
pub async fn stat_size(object_key: &str) -> Result<i64, String> {
    let key = normalize_key(object_key)?;
    let res = internal("HEAD", &key, None).await?;
    if !minio_ok(res.status()) {
        return Err(format!("minio stat failed for {key}: {}", res.status()));
    }
    Ok(res
        .headers()
        .get(reqwest::header::CONTENT_LENGTH)
        .and_then(|v| v.to_str().ok())
        .and_then(|v| v.parse::<i64>().ok())
        .unwrap_or(0))
}

/// One signed request to the INTERNAL endpoint (this process's view of the network), as minio-py's
/// client makes it for `stat_object` / `get_object` / `put_object`.
async fn internal(
    method: &str,
    key: &str,
    body: Option<(Vec<u8>, &str)>,
) -> Result<reqwest::Response, String> {
    internal_with(
        method,
        key,
        &[],
        body.map(|(bytes, kind)| (bytes, Some(kind))),
    )
    .await
}

/// `internal` with sub-resource query parameters (`uploads`, `partNumber`, `uploadId`), signed with the rest; a body
/// with no content type is sent with no Content-Type header (as minio-py sends a multipart upload's parts).
async fn internal_with(
    method: &str,
    key: &str,
    extra: &[(&str, String)],
    body: Option<(Vec<u8>, Option<&str>)>,
) -> Result<reqwest::Response, String> {
    let key = normalize_key(key)?;
    let s = store();
    let host = s.endpoint.clone();
    let url = sign_url(&s, &host, method, &key, 60, Utc::now(), extra);
    let client = reqwest::Client::builder()
        .timeout(std::time::Duration::from_secs(300))
        .build()
        .map_err(|e| e.to_string())?;
    let req = match method {
        "HEAD" => client.head(url),
        "GET" => client.get(url),
        "PUT" => client.put(url),
        "POST" => client.post(url),
        "DELETE" => client.delete(url),
        other => return Err(format!("no {other} to the store")),
    };
    let req = match body {
        Some((bytes, Some(content_type))) => req
            .header(reqwest::header::CONTENT_TYPE, content_type)
            .body(bytes),
        Some((bytes, None)) => req.body(bytes),
        None => req,
    };
    req.send()
        .await
        .map_err(|e| format!("minio {method} failed for {key}: {e}"))
}

/// Whether minio-py takes an answer as a success (`Minio._url_open`: `response.status in [200, 204, 206]`). Any other
/// status, another 2xx included, is an error there: an S3 error the status names (a HEAD's 404 is `NoSuchKey`), else
/// `ServerError` or `InvalidResponseError`, which the store raises as its `StorageError`.
fn minio_ok(status: reqwest::StatusCode) -> bool {
    matches!(status.as_u16(), 200 | 204 | 206)
}

/// `MinioStore.exists`: whether an object is stored at the key.
pub async fn exists(key: &str) -> Result<bool, String> {
    let res = internal("HEAD", key, None).await?;
    present(res.status()).ok_or_else(|| format!("minio exists failed for {key}: {}", res.status()))
}

/// What `MinioStore.exists` makes of its HEAD's status: stored (200, 204, 206), not stored (404: minio-py's
/// `NoSuchKey`), else None (its `StorageError`: another 2xx too, which minio-py takes for no success).
fn present(status: reqwest::StatusCode) -> Option<bool> {
    match status.as_u16() {
        404 => Some(false),
        _ if minio_ok(status) => Some(true),
        _ => None,
    }
}

/// `MinioStore.get_bytes`.
pub async fn get_bytes(key: &str) -> Result<Vec<u8>, String> {
    let res = internal("GET", key, None).await?;
    if !minio_ok(res.status()) {
        return Err(format!("minio download failed for {key}: {}", res.status()));
    }
    res.bytes()
        .await
        .map(|b| b.to_vec())
        .map_err(|e| e.to_string())
}

/// `MinioStore.upload_file` of a small payload.
pub async fn put_bytes(key: &str, data: Vec<u8>, content_type: &str) -> Result<(), String> {
    let res = internal("PUT", key, Some((data, content_type))).await?;
    if !minio_ok(res.status()) {
        return Err(format!("minio upload failed for {key}: {}", res.status()));
    }
    Ok(())
}

/// Why a read of a stored object failed, as the Python store names it.
pub enum ReadError {
    /// `ObjectNotFound`: the store says there is no such key.
    NotFound,
    /// `StorageError`: a refused key, or any other failure.
    Storage,
}

impl ReadError {
    /// The Python exception's class name.
    pub fn class(&self) -> &'static str {
        match self {
            Self::NotFound => "ObjectNotFound",
            Self::Storage => "StorageError",
        }
    }
}

/// `MinioStore.get_bytes`, with the reason a read failed. A failed GET is `ObjectNotFound` only when the
/// store's XML error names the key missing (`exc.code in ("NoSuchKey", "NoSuchObject")`), whatever its
/// status: a 404 for a missing bucket is `NoSuchBucket`, and an answer that is not XML or has no body is
/// minio-py's `InvalidResponseError`, neither of them a missing object.
pub async fn read_object(key: &str) -> Result<Vec<u8>, ReadError> {
    let res = internal("GET", key, None)
        .await
        .map_err(|_| ReadError::Storage)?;
    if minio_ok(res.status()) {
        return res
            .bytes()
            .await
            .map(|b| b.to_vec())
            .map_err(|_| ReadError::Storage);
    }
    // minio-py reads the error from the body only when "application/xml" is one of the
    // content type's `;`-separated pieces, as written (no trimming).
    let xml = res
        .headers()
        .get(reqwest::header::CONTENT_TYPE)
        .and_then(|v| v.to_str().ok())
        .is_some_and(|v| v.split(';').any(|piece| piece == "application/xml"));
    let body = res.bytes().await.map_err(|_| ReadError::Storage)?;
    match xml.then(|| error_code(&body)).flatten() {
        Some("NoSuchKey" | "NoSuchObject") => Err(ReadError::NotFound),
        _ => Err(ReadError::Storage),
    }
}

/// The `<Code>` of an S3 error document (`S3Error.fromxml`'s `findtext(element, "Code")`).
fn error_code(body: &[u8]) -> Option<&str> {
    let text = std::str::from_utf8(body).ok()?;
    let start = text.find("<Code>")? + "<Code>".len();
    let len = text[start..].find("</Code>")?;
    Some(&text[start..start + len])
}

/// `MinioStore.stat_object(...).size_bytes`, with the reason a stat failed: a HEAD that finds no key is
/// `ObjectNotFound` (minio-py names a 404 on an object `NoSuchKey`), anything else `StorageError`.
pub async fn stat_object(key: &str) -> Result<i64, ReadError> {
    let res = internal("HEAD", key, None)
        .await
        .map_err(|_| ReadError::Storage)?;
    match res.status().as_u16() {
        200 | 204 | 206 => Ok(res
            .headers()
            .get(reqwest::header::CONTENT_LENGTH)
            .and_then(|v| v.to_str().ok())
            .and_then(|v| v.parse::<i64>().ok())
            .unwrap_or(0)),
        404 => Err(ReadError::NotFound),
        _ => Err(ReadError::Storage),
    }
}

/// `MinioStore.delete_object`: this exact key removed (a key that is already gone is no failure, as
/// S3's DELETE answers 204 for it); `Err` is the `StorageError` it raises.
pub async fn delete_object(key: &str) -> Result<(), String> {
    let res = internal("DELETE", key, None).await?;
    if !minio_ok(res.status()) {
        return Err(format!("minio delete failed for {key}: {}", res.status()));
    }
    Ok(())
}

/// minio-py's `MIN_PART_SIZE`: `fput_object` with no part size cuts a file into parts of this size (for any file
/// under 50 GB), and sends a file of at most one part with a single PUT.
const MIN_PART_SIZE: u64 = 5 * 1024 * 1024;

/// The text between `<tag>` and `</tag>` in an S3 XML answer.
fn xml_text(body: &str, tag: &str) -> Option<String> {
    let open = format!("<{tag}>");
    let start = body.find(&open)? + open.len();
    let end = start + body[start..].find(&format!("</{tag}>"))?;
    Some(body[start..end].to_owned())
}

/// `len` bytes of `path` from `start`.
async fn read_range(path: &std::path::Path, start: u64, len: u64) -> Result<Vec<u8>, String> {
    use tokio::io::{AsyncReadExt, AsyncSeekExt};
    let mut f = tokio::fs::File::open(path)
        .await
        .map_err(|e| e.to_string())?;
    f.seek(std::io::SeekFrom::Start(start))
        .await
        .map_err(|e| e.to_string())?;
    let mut buf = vec![0u8; usize::try_from(len).map_err(|e| e.to_string())?];
    f.read_exact(&mut buf).await.map_err(|e| e.to_string())?;
    Ok(buf)
}

/// Where the bytes of an upload are: `len` bytes of a file from an offset, or held in memory.
enum Bytes<'a> {
    File(&'a std::path::Path, u64),
    Held(&'a [u8]),
}

impl Bytes<'_> {
    /// `size` bytes from `offset`.
    async fn piece(&self, offset: u64, size: u64) -> Result<Vec<u8>, String> {
        match self {
            Self::File(path, start) => read_range(path, start + offset, size).await,
            Self::Held(data) => {
                let from = usize::try_from(offset).map_err(|e| e.to_string())?;
                let to = usize::try_from(offset + size).map_err(|e| e.to_string())?;
                data.get(from..to)
                    .map(<[u8]>::to_vec)
                    .ok_or_else(|| "a piece past the held bytes".to_owned())
            }
        }
    }
}

/// `MinioStore.upload_file(local_path, object_key)` for the `len` bytes of `path` from `start`, as minio-py's
/// `fput_object` sends them (Content-Type `application/octet-stream`): one PUT for a file of at most one part,
/// else a multipart upload of `MIN_PART_SIZE` parts (so the stored object, its ETag included, is the one Python
/// stores), aborted when a step fails. `Err` is the `StorageError` it raises.
pub async fn upload_range(
    key: &str,
    path: &std::path::Path,
    start: u64,
    len: u64,
) -> Result<(), String> {
    fput(
        key,
        Bytes::File(path, start),
        len,
        "application/octet-stream",
    )
    .await
}

/// `MinioStore.upload_file(local_path=tmp, object_key=key, content_type=content_type)` of a file holding `data` (as
/// `chat_attachments._put` writes it), sent as `upload_range` sends a file: one PUT up to one part, else the
/// multipart upload, the content type on the PUT or on the upload's initiation (`content_type or
/// "application/octet-stream"`), which is what the stored object keeps.
pub async fn upload_held(key: &str, data: &[u8], content_type: &str) -> Result<(), String> {
    let content_type = if content_type.is_empty() {
        "application/octet-stream"
    } else {
        content_type
    };
    fput(key, Bytes::Held(data), data.len() as u64, content_type).await
}

/// minio-py 7.2's `fput_object` -> `put_object` with no part size: the headers (`Content-Type` only) go on the single
/// PUT or on `_create_multipart_upload`; each `_upload_part` carries none; `_complete_multipart_upload` sends its XML
/// as `application/xml`; a failed step aborts the upload.
async fn fput(key: &str, bytes: Bytes<'_>, len: u64, content_type: &str) -> Result<(), String> {
    if len <= MIN_PART_SIZE {
        return put_bytes(key, bytes.piece(0, len).await?, content_type).await;
    }
    let res = internal_with(
        "POST",
        key,
        &[("uploads", String::new())],
        Some((Vec::new(), Some(content_type))),
    )
    .await?;
    let status = res.status();
    let text = res.text().await.map_err(|e| e.to_string())?;
    let upload_id = match xml_text(&text, "UploadId") {
        Some(id) if minio_ok(status) => id,
        _ => {
            return Err(format!(
                "minio upload failed for {key}: initiate answered {status}"
            ));
        }
    };
    let parts = async {
        let mut etags = Vec::new();
        let mut offset = 0;
        let mut number = 1u32;
        while offset < len {
            let size = MIN_PART_SIZE.min(len - offset);
            let data = bytes.piece(offset, size).await?;
            let res = internal_with(
                "PUT",
                key,
                &[("partNumber", number.to_string()), ("uploadId", upload_id.clone())],
                Some((data, None)),
            )
            .await?;
            let etag = res
                .headers()
                .get(reqwest::header::ETAG)
                .and_then(|v| v.to_str().ok())
                .map(str::to_owned);
            match etag {
                Some(etag) if minio_ok(res.status()) => etags.push(etag),
                _ => return Err(format!("minio upload failed for {key}: part {number} answered {}", res.status())),
            }
            offset += size;
            number += 1;
        }
        let body: String = etags
            .iter()
            .enumerate()
            .map(|(i, etag)| format!("<Part><PartNumber>{}</PartNumber><ETag>{etag}</ETag></Part>", i + 1))
            .collect();
        let body = format!(
            "<CompleteMultipartUpload xmlns=\"http://s3.amazonaws.com/doc/2006-03-01/\">{body}</CompleteMultipartUpload>"
        );
        let res = internal_with(
            "POST",
            key,
            &[("uploadId", upload_id.clone())],
            Some((body.into_bytes(), Some("application/xml"))),
        )
        .await?;
        let status = res.status();
        let text = res.text().await.map_err(|e| e.to_string())?;
        if !minio_ok(status) || text.contains("<Error>") {
            return Err(format!("minio upload failed for {key}: complete answered {status}"));
        }
        Ok(())
    }
    .await;
    if parts.is_err() {
        // as minio-py's put_object does on a failed multipart upload
        let _ = internal_with("DELETE", key, &[("uploadId", upload_id)], None).await;
    }
    parts
}

/// `urllib.parse.quote(path, safe="/~")`.
fn quoted_path(path: &str) -> String {
    path.bytes()
        .map(|b| match b {
            b'A'..=b'Z' | b'a'..=b'z' | b'0'..=b'9' | b'_' | b'.' | b'-' | b'~' | b'/' => {
                char::from(b).to_string()
            }
            _ => format!("%{b:02X}"),
        })
        .collect()
}

/// `MinioStore.create_object_if_absent`: the object written only if nothing is at the key, by the store's own
/// precondition (`If-None-Match: *`, then `x-goog-if-generation-match: 0` where the store refuses the first; on Google
/// Cloud Storage only the second, signed GCS's own way, `_goog4_create`). Ok(true) written, Ok(false) already there.
///
/// It has run only against local MinIO: prove its GCS branch in a personal environment before relying on it. Unlike
/// minio-py it does not create a missing bucket (`_ensure_bucket`, a local convenience) and signs the body's sha256.
pub async fn create_if_absent(
    key: &str,
    body: Vec<u8>,
    content_type: &str,
) -> Result<bool, String> {
    let key = normalize_key(key)?;
    let env = optional_env;
    let endpoint = env("MINIO_ENDPOINT", "localhost:9000");
    let google = endpoint
        .split(':')
        .next()
        .unwrap_or_default()
        .to_lowercase()
        .ends_with("googleapis.com");
    let secure = env("MINIO_SECURE", "false").trim().to_lowercase() == "true";
    let region = env("MINIO_REGION", "us-east-1");
    let path = format!("/{}/{key}", env("MINIO_BUCKET", "mesh-artifacts"));
    let url = format!(
        "{}://{endpoint}{}",
        if secure { "https" } else { "http" },
        quoted_path(&path)
    );
    let conditions: &[(&str, &str)] = if google {
        &[("x-goog-if-generation-match", "0")]
    } else {
        &[("If-None-Match", "*"), ("x-goog-if-generation-match", "0")]
    };
    let mut last = String::new();
    for (name, value) in conditions {
        let mut headers = serde_json::Map::new();
        headers.insert("Content-Type".into(), serde_json::json!(content_type));
        let (scheme, region, payload_hash) = if google {
            use base64::Engine as _;
            use md5::Digest as _;
            headers.insert(
                "Content-Length".into(),
                serde_json::json!(body.len().to_string()),
            );
            let md5 = base64::engine::general_purpose::STANDARD.encode(md5::Md5::digest(&body));
            headers.insert("Content-MD5".into(), serde_json::json!(md5));
            (
                "GOOG4",
                if region.is_empty() {
                    "auto".to_owned()
                } else {
                    region.clone()
                },
                None,
            )
        } else {
            let hash: String = Sha256::digest(&body)
                .iter()
                .map(|b| format!("{b:02x}"))
                .collect();
            ("AWS4", region.clone(), Some(hash))
        };
        headers.insert((*name).into(), serde_json::json!(value));
        let now = chrono::Utc::now()
            .format("%Y-%m-%dT%H:%M:%S%.6f+00:00")
            .to_string();
        let signed = goog4_rs::port::sign(
            "PUT".into(),
            endpoint.clone(),
            path.clone(),
            region,
            env("MINIO_ACCESS_KEY", "minioadmin"),
            env("MINIO_SECRET_KEY", "minioadmin"),
            serde_json::Value::Object(headers),
            serde_json::json!({ "$datetime": now }),
            scheme.into(),
            payload_hash,
            String::new(),
        )?;
        let client = reqwest::Client::builder()
            .timeout(std::time::Duration::from_secs(60))
            .build()
            .map_err(|e| e.to_string())?;
        let mut req = client.put(&url).body(body.clone());
        for (k, v) in signed.as_object().into_iter().flatten() {
            req = req.header(k.as_str(), v.as_str().unwrap_or_default());
        }
        // (the client's own retries: a refused connection or a 5xx gateway answer is asked again, twice)
        let mut tries = 0;
        let res = loop {
            let sent = req
                .try_clone()
                .ok_or("the request body cannot be sent again")?
                .send()
                .await;
            tries += 1;
            match sent {
                Ok(res) if tries < 3 && matches!(res.status().as_u16(), 500 | 502 | 503 | 504) => {}
                Err(_) if tries < 3 => {}
                Ok(res) => break res,
                Err(e) => return Err(format!("minio conditional create failed for {key}: {e}")),
            }
        };
        let status = res.status().as_u16();
        // GCS: `_goog4_create`'s `resp.status in (200, 201)`; S3/MinIO: `client._execute`, minio-py's successes alone
        if (google && matches!(status, 200 | 201)) || (!google && minio_ok(res.status())) {
            return Ok(true);
        }
        if matches!(status, 409 | 412) {
            return Ok(false);
        }
        let text = res.text().await.unwrap_or_default();
        let code = text
            .split_once("<Code>")
            .and_then(|(_, rest)| rest.split_once("</Code>"))
            .map(|(c, _)| c.to_owned())
            .unwrap_or_default();
        // (minio-py's S3Error code; the GCS request answers by its status alone)
        if !google
            && matches!(
                code.as_str(),
                "PreconditionFailed" | "ConditionalRequestConflict"
            )
        {
            return Ok(false);
        }
        last = format!("{status} {code}");
        if !google
            && matches!(
                code.as_str(),
                "NotImplemented" | "InvalidArgument" | "InvalidRequest"
            )
        {
            eprintln!(
                "MinioStore: the store refused the {name} precondition ({code}) - asking with the other"
            );
            continue;
        }
        break;
    }
    Err(format!("minio conditional create failed for {key}: {last}"))
}

#[cfg(test)]
mod tests {
    use super::{error_code, minio_ok, present};

    #[test]
    fn only_minio_pys_successes_count_as_stored() {
        let at = |n: u16| reqwest::StatusCode::from_u16(n).expect("a status");
        for n in [200, 204, 206] {
            assert!(minio_ok(at(n)));
            assert_eq!(present(at(n)), Some(true));
        }
        assert_eq!(present(at(404)), Some(false));
        // other 2xx are minio-py's ServerError (a HEAD has no body to read an error from): the store's StorageError
        for n in [201, 202, 203, 205, 207, 299, 301, 304, 403, 409, 500, 503] {
            assert!(!minio_ok(at(n)), "{n}");
            assert_eq!(present(at(n)), None, "{n}");
        }
    }

    #[test]
    fn error_code_reads_the_s3_error_code() {
        let key = b"<?xml version=\"1.0\" encoding=\"UTF-8\"?>\n<Error><Code>NoSuchKey</Code><Message>m</Message></Error>";
        let bucket =
            b"<?xml version=\"1.0\" encoding=\"UTF-8\"?>\n<Error><Code>NoSuchBucket</Code></Error>";
        assert_eq!(error_code(key), Some("NoSuchKey"));
        assert_eq!(error_code(bucket), Some("NoSuchBucket"));
        assert_eq!(error_code(b""), None);
        assert_eq!(error_code(b"<Error><Code>NoSuchKey"), None);
    }
}
