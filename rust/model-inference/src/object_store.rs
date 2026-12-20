//! The object store the decision cache keeps its records in (`adapters/object_storage/minio.py`'s
//! `MinioStore`): MinIO locally, Google Cloud Storage through its S3-interoperability endpoint in
//! production, both signed with SigV4 as minio-py signs them. Only what the decision cache uses
//! (`get_bytes`, `upload_file` with its bucket check), plus listing and deleting for the checks.
//!
//! Requests carry a query-string signature (only `host` signed, `UNSIGNED-PAYLOAD`), as
//! rust/app/src/storage.rs signs them; the store reads the same settings (`settings/providers.py`).

use chrono::{DateTime, Utc};
use hmac::{Hmac, Mac};
use sha2::{Digest, Sha256};

use crate::settings::optional_env;

const TARGET: &str = "meshpipeline.adapters.object_storage.minio";

fn hmac(key: &[u8], msg: &str) -> Vec<u8> {
    match Hmac::<Sha256>::new_from_slice(key) {
        Ok(mut mac) => {
            mac.update(msg.as_bytes());
            mac.finalize().into_bytes().to_vec()
        }
        // HMAC takes a key of any length: this arm is never reached
        Err(_) => Vec::new(),
    }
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

/// `contracts/object_storage.py` `normalize_key`: the key as the store reads it, or the
/// `StorageError` text that refuses it.
pub fn normalize_key(object_key: &str) -> Result<String, String> {
    let r = py_compat::repr_str(object_key);
    if object_key.is_empty() {
        return Err(format!("empty object key: {r}"));
    }
    if object_key.starts_with('/') {
        return Err(format!("object key must be relative, not absolute: {r}"));
    }
    if object_key.contains('\\') {
        return Err(format!("object key must not contain backslashes: {r}"));
    }
    let b = object_key.as_bytes();
    if b.len() >= 2 && b[0].is_ascii_alphabetic() && b[1] == b':' {
        return Err(format!("object key must not be a drive path: {r}"));
    }
    if let Some(seg) = object_key
        .split('/')
        .find(|seg| matches!(*seg, "" | "." | ".."))
    {
        return Err(format!(
            "illegal segment {} in object key: {r}",
            py_compat::repr_str(seg)
        ));
    }
    Ok(object_key.to_owned())
}

/// Why a read failed: `ObjectNotFound`, or `StorageError` with its text.
#[derive(Clone, Debug, PartialEq, Eq)]
pub enum ReadError {
    NotFound,
    Storage(String),
}

/// The store's settings (`settings/providers.py`: MINIO_ENDPOINT, MINIO_ACCESS_KEY,
/// MINIO_SECRET_KEY, MINIO_REGION, MINIO_SECURE, MINIO_BUCKET), read when the store is built.
#[derive(Clone, Debug)]
pub struct ObjectStore {
    endpoint: String,
    secure: bool,
    region: String,
    access_key: String,
    secret_key: String,
    bucket: String,
    http: reqwest::Client,
}

impl ObjectStore {
    pub fn from_env() -> Self {
        Self::new(
            &optional_env("MINIO_ENDPOINT", "localhost:9000"),
            &optional_env("MINIO_ACCESS_KEY", "minioadmin"),
            &optional_env("MINIO_SECRET_KEY", "minioadmin"),
            &optional_env("MINIO_REGION", "us-east-1"),
            optional_env("MINIO_SECURE", "false").trim().to_lowercase() == "true",
            py_compat::strip(&optional_env("MINIO_BUCKET", "mesh-artifacts")),
        )
    }

    pub fn new(
        endpoint: &str,
        access_key: &str,
        secret_key: &str,
        region: &str,
        secure: bool,
        bucket: &str,
    ) -> Self {
        let http = reqwest::Client::builder()
            .timeout(std::time::Duration::from_secs(300))
            .build()
            .unwrap_or_default();
        ObjectStore {
            endpoint: endpoint.to_owned(),
            secure,
            region: region.to_owned(),
            access_key: access_key.to_owned(),
            secret_key: secret_key.to_owned(),
            bucket: bucket.to_owned(),
            http,
        }
    }

    pub fn bucket(&self) -> &str {
        &self.bucket
    }

    /// A SigV4 query-string signed URL for `path` (already `/bucket[/key]`), extra query pairs first.
    fn sign_url(
        &self,
        method: &str,
        path: &str,
        extra: &[(&str, String)],
        now: DateTime<Utc>,
    ) -> String {
        let stamp = now.format("%Y%m%dT%H%M%SZ").to_string();
        let day = now.format("%Y%m%d").to_string();
        let scope = format!("{day}/{}/s3/aws4_request", self.region);
        let path = uri_encode(path, true);
        let amz = [
            ("X-Amz-Algorithm", "AWS4-HMAC-SHA256".to_owned()),
            ("X-Amz-Credential", format!("{}/{scope}", self.access_key)),
            ("X-Amz-Date", stamp.clone()),
            ("X-Amz-Expires", "60".to_owned()),
            ("X-Amz-SignedHeaders", "host".to_owned()),
        ];
        let encoded = |pairs: &[(&str, String)]| -> Vec<String> {
            pairs
                .iter()
                .map(|(k, v)| format!("{}={}", uri_encode(k, false), uri_encode(v, false)))
                .collect()
        };
        let query = [encoded(extra), encoded(&amz)].concat().join("&");
        let mut canonical = [encoded(extra), encoded(&amz)].concat();
        canonical.sort();
        let canonical = canonical.join("&");
        let host = &self.endpoint;
        let request =
            format!("{method}\n{path}\n{canonical}\nhost:{host}\n\nhost\nUNSIGNED-PAYLOAD");
        let to_sign = format!(
            "AWS4-HMAC-SHA256\n{stamp}\n{scope}\n{}",
            hex(&Sha256::digest(request.as_bytes()))
        );
        let mut key = hmac(format!("AWS4{}", self.secret_key).as_bytes(), &day);
        for part in [self.region.as_str(), "s3", "aws4_request"] {
            key = hmac(&key, part);
        }
        let signature = hex(&hmac(&key, &to_sign));
        let scheme = if self.secure { "https" } else { "http" };
        format!("{scheme}://{host}{path}?{query}&X-Amz-Signature={signature}")
    }

    /// One signed request: `key` empty means the bucket itself. Answers (status, body).
    pub async fn request(
        &self,
        method: &str,
        key: &str,
        query: &[(&str, String)],
        body: Option<(Vec<u8>, &str)>,
    ) -> Result<(u16, Vec<u8>), String> {
        let path = if key.is_empty() {
            format!("/{}", self.bucket)
        } else {
            format!("/{}/{key}", self.bucket)
        };
        let url = self.sign_url(method, &path, query, Utc::now());
        let req = match method {
            "HEAD" => self.http.head(url),
            "GET" => self.http.get(url),
            "PUT" => self.http.put(url),
            "DELETE" => self.http.delete(url),
            other => return Err(format!("no {other} to the store")),
        };
        let req = match body {
            Some((bytes, content_type)) => req
                .header(reqwest::header::CONTENT_TYPE, content_type)
                .body(bytes),
            None => req,
        };
        let res = req.send().await.map_err(|e| e.to_string())?;
        let status = res.status().as_u16();
        let bytes = res.bytes().await.map_err(|e| e.to_string())?;
        Ok((status, bytes.to_vec()))
    }

    /// `MinioStore.get_bytes`: the object, `NotFound` on NoSuchKey/NoSuchObject, else a StorageError.
    pub async fn get_bytes(&self, object_key: &str) -> Result<Vec<u8>, ReadError> {
        let key = normalize_key(object_key).map_err(ReadError::Storage)?;
        let failed = || ReadError::Storage(format!("could not read {key}"));
        let (status, body) = self
            .request("GET", &key, &[], None)
            .await
            .map_err(|_| failed())?;
        if (200..300).contains(&status) {
            return Ok(body);
        }
        let text = String::from_utf8_lossy(&body);
        if text.contains("<Code>NoSuchKey</Code>") || text.contains("<Code>NoSuchObject</Code>") {
            return Err(ReadError::NotFound);
        }
        Err(failed())
    }

    /// `MinioStore._ensure_bucket`: create the bucket when it is missing (local convenience); a
    /// failure is only logged.
    async fn ensure_bucket(&self) {
        let made = async {
            let (status, _) = self.request("HEAD", "", &[], None).await?;
            if status == 404 {
                let (status, body) = self.request("PUT", "", &[], None).await?;
                if !(200..300).contains(&status) {
                    return Err(String::from_utf8_lossy(&body).into_owned());
                }
            }
            Ok::<(), String>(())
        }
        .await;
        if let Err(e) = made {
            log::warn!(target: TARGET, "MinioStore: bucket check failed: {e}");
        }
    }

    /// `MinioStore.upload_file` of a small payload: the bucket check, then one PUT.
    pub async fn put_bytes(
        &self,
        object_key: &str,
        data: Vec<u8>,
        content_type: &str,
    ) -> Result<(), String> {
        let key = normalize_key(object_key)?;
        self.ensure_bucket().await;
        match self
            .request("PUT", &key, &[], Some((data, content_type)))
            .await
        {
            Ok((status, _)) if (200..300).contains(&status) => Ok(()),
            Ok((status, _)) => Err(format!("minio upload failed for {key}: status {status}")),
            Err(e) => Err(format!("minio upload failed for {key}: {e}")),
        }
    }

    /// The keys under `prefix` (ListObjectsV2, every page), for the checks.
    pub async fn list_keys(&self, prefix: &str) -> Result<Vec<String>, String> {
        let key_re = regex::Regex::new(r"<Key>([^<]*)</Key>").map_err(|e| e.to_string())?;
        let token_re = regex::Regex::new(r"<NextContinuationToken>([^<]*)</NextContinuationToken>")
            .map_err(|e| e.to_string())?;
        let mut keys = Vec::new();
        let mut token: Option<String> = None;
        loop {
            let mut query = vec![("list-type", "2".to_owned()), ("prefix", prefix.to_owned())];
            if let Some(t) = &token {
                query.push(("continuation-token", t.clone()));
            }
            let (status, body) = self.request("GET", "", &query, None).await?;
            let text = String::from_utf8_lossy(&body).into_owned();
            if status == 404 && text.contains("<Code>NoSuchBucket</Code>") {
                return Ok(keys);
            }
            if !(200..300).contains(&status) {
                return Err(format!("list failed: status {status}"));
            }
            keys.extend(key_re.captures_iter(&text).map(|c| xml_unescape(&c[1])));
            token = token_re.captures(&text).map(|c| xml_unescape(&c[1]));
            if token.is_none() {
                return Ok(keys);
            }
        }
    }

    /// Delete one object, for the checks.
    pub async fn delete(&self, object_key: &str) -> Result<(), String> {
        let key = normalize_key(object_key)?;
        let (status, _) = self.request("DELETE", &key, &[], None).await?;
        if (200..300).contains(&status) || status == 404 {
            Ok(())
        } else {
            Err(format!("delete failed for {key}: status {status}"))
        }
    }
}

fn xml_unescape(s: &str) -> String {
    s.replace("&lt;", "<")
        .replace("&gt;", ">")
        .replace("&quot;", "\"")
        .replace("&apos;", "'")
        .replace("&amp;", "&")
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn keys_are_refused_as_python_refuses_them() {
        assert_eq!(normalize_key("a/b.json").as_deref(), Ok("a/b.json"));
        assert_eq!(normalize_key(""), Err("empty object key: ''".to_owned()));
        assert_eq!(
            normalize_key("a//b"),
            Err("illegal segment '' in object key: 'a//b'".to_owned())
        );
        assert_eq!(
            normalize_key("c:/x"),
            Err("object key must not be a drive path: 'c:/x'".to_owned())
        );
    }
}
