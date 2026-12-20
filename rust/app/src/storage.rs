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
        public_endpoint: if public.trim().is_empty() {
            endpoint
        } else {
            public.trim().to_owned()
        },
        secure: optional_env("MINIO_SECURE", "false").trim().to_lowercase() == "true",
        region: optional_env("MINIO_REGION", "us-east-1"),
        access_key: optional_env("MINIO_ACCESS_KEY", ""),
        secret_key: optional_env("MINIO_SECRET_KEY", ""),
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
    let s = store();
    let stamp = now.format("%Y%m%dT%H%M%SZ").to_string();
    let day = now.format("%Y%m%d").to_string();
    let scope = format!("{day}/{}/s3/aws4_request", s.region);
    let path = uri_encode(&format!("/{}/{}", s.bucket, object_key), true);
    let query = [
        ("X-Amz-Algorithm", "AWS4-HMAC-SHA256".to_owned()),
        ("X-Amz-Credential", format!("{}/{scope}", s.access_key)),
        ("X-Amz-Date", stamp.clone()),
        ("X-Amz-Expires", expires_seconds.to_string()),
        ("X-Amz-SignedHeaders", "host".to_owned()),
    ]
    .iter()
    .map(|(k, v)| format!("{k}={}", uri_encode(v, false)))
    .collect::<Vec<_>>()
    .join("&");
    let host = &s.public_endpoint;
    let request = format!("{method}\n{path}\n{query}\nhost:{host}\n\nhost\nUNSIGNED-PAYLOAD");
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
