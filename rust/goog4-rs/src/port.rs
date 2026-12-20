//! The Rust port of `src/meshpipeline/adapters/object_storage/goog4.py`: AWS4 / GOOG4 request
//! signing (HMAC-SHA256), byte for byte as the original builds the canonical request.

#![forbid(unsafe_code)]

use hmac::{Hmac, Mac};
use serde_json::{Map, Value};
use sha2::{Digest, Sha256};

const UNSIGNED: &str = "UNSIGNED-PAYLOAD";

fn hmac(key: &[u8], msg: &str) -> Result<Vec<u8>, String> {
    let mut mac = Hmac::<Sha256>::new_from_slice(key).map_err(|e| e.to_string())?;
    mac.update(msg.as_bytes());
    Ok(mac.finalize().into_bytes().to_vec())
}

fn hex(bytes: &[u8]) -> String {
    bytes.iter().map(|b| format!("{b:02x}")).collect()
}

/// Python `str.isspace`.
fn py_space(c: char) -> bool {
    c.is_whitespace() || ('\u{1c}'..='\u{1f}').contains(&c)
}

/// Python `repr` of a `str` (the text a `KeyError` shows).
fn repr_str(s: &str) -> String {
    let q = if s.contains('\'') && !s.contains('"') { '"' } else { '\'' };
    let hidden =
        |u: u32| matches!(u, 0xa0 | 0xad | 0x2000..=0x200f | 0x2028..=0x202f | 0x205f..=0x2064 | 0x3000 | 0xfeff);
    let body: String = s
        .chars()
        .map(|c| match (c, c as u32) {
            ('\\', _) | ('\n', _) | ('\r', _) | ('\t', _) => c.escape_default().to_string(),
            (c, _) if c == q => format!("\\{c}"),
            (c, u) if c.is_control() || hidden(u) => {
                if u < 0x100 {
                    format!("\\x{u:02x}")
                } else {
                    format!("\\u{u:04x}")
                }
            }
            (c, _) => c.to_string(),
        })
        .collect();
    format!("{q}{body}{q}")
}

/// `type(v).__name__` for a recorded value.
fn type_name(v: &Value) -> &'static str {
    match v {
        Value::Null => "NoneType",
        Value::String(_) => "str",
        Value::Array(_) => "list",
        Value::Bool(_) => "bool",
        Value::Number(n) if n.is_f64() => "float",
        Value::Number(_) => "int",
        Value::Object(_) => "dict",
    }
}

/// `str(v)` for a header value.
fn py_str(v: &Value) -> String {
    match v {
        Value::String(s) => s.clone(),
        Value::Null => "None".into(),
        Value::Bool(b) => if *b { "True" } else { "False" }.into(),
        other => other.to_string(),
    }
}

/// `urllib.parse.quote(path, safe="/~")`: UTF-8 bytes, `%XX` for all but letters, digits, `_.-~/`.
fn quote(path: &str) -> String {
    path.bytes()
        .map(|b| match b {
            b'A'..=b'Z' | b'a'..=b'z' | b'0'..=b'9' | b'_' | b'.' | b'-' | b'~' | b'/' => char::from(b).to_string(),
            _ => format!("%{b:02X}"),
        })
        .collect()
}

/// `now.strftime("%Y%m%dT%H%M%SZ")` and `now.strftime("%Y%m%d")` from a `$datetime` marker.
fn stamps(now: &Value) -> Result<(String, String), String> {
    let iso = match now {
        Value::Object(m) if m.len() == 1 => m.get("$datetime").and_then(Value::as_str),
        _ => None,
    };
    let iso = iso.ok_or_else(|| format!("AttributeError: '{}' object has no attribute 'strftime'", type_name(now)))?;
    let d: String = iso.chars().take(10).filter(char::is_ascii_digit).collect();
    let t: String = iso.chars().skip(11).take(8).filter(char::is_ascii_digit).collect();
    Ok((format!("{d}T{t}Z"), d))
}

/// Port of `sign` (`src/meshpipeline/adapters/object_storage/goog4.py:17`).
#[expect(clippy::too_many_arguments, reason = "the original's keyword parameters, one for one")]
pub fn sign(
    method: String, host: String, path: String, region: String, access_key: String, secret_key: String,
    headers: serde_json::Value, now: serde_json::Value, scheme: String, payload_hash: Option<String>, query: String,
) -> Result<serde_json::Value, String> {
    let (hdr_prefix, key_prefix, service, term) = match scheme.as_str() {
        "GOOG4" => ("x-goog", "GOOG4", "storage", "goog4_request"),
        "AWS4" => ("x-amz", "AWS4", "s3", "aws4_request"),
        other => return Err(format!("KeyError: {}", repr_str(other))),
    };
    let payload_hash = payload_hash.unwrap_or_else(|| UNSIGNED.into());
    let (stamp, day) = stamps(&now)?;
    let mut out: Map<String, Value> = match headers {
        Value::Object(m) => match m.get("$object") {
            Some(Value::Object(inner)) if m.len() == 1 => inner.clone(),
            _ => m,
        },
        other => {
            return Err(format!("TypeError: '{}' object is not a mapping", type_name(&other)));
        }
    };
    out.insert("Host".into(), Value::String(host));
    out.insert(format!("{hdr_prefix}-date"), Value::String(stamp.clone()));
    out.insert(format!("{hdr_prefix}-content-sha256"), Value::String(payload_hash.clone()));
    // {k.lower().strip(): " ".join(str(v).split())}: a later duplicate key wins; sorted for signing
    let canon: std::collections::BTreeMap<String, String> = out
        .iter()
        .map(|(k, v)| {
            let words: Vec<String> = py_str(v).split(py_space).filter(|w| !w.is_empty()).map(str::to_owned).collect();
            (k.to_lowercase().trim_matches(py_space).to_owned(), words.join(" "))
        })
        .collect();
    let signed = canon.keys().map(String::as_str).collect::<Vec<_>>().join(";");
    let headers_block: String = canon.iter().map(|(n, v)| format!("{n}:{v}\n")).collect();
    let request = [method.to_uppercase(), quote(&path), query, headers_block, signed.clone(), payload_hash].join("\n");
    let scope = format!("{day}/{region}/{service}/{term}");
    let to_sign = [format!("{key_prefix}-HMAC-SHA256"), stamp, scope.clone(), hex(&Sha256::digest(request.as_bytes()))]
        .join("\n");
    let mut key = hmac(format!("{key_prefix}{secret_key}").as_bytes(), &day)?;
    for part in [region.as_str(), service, term] {
        key = hmac(&key, part)?;
    }
    let sig = hex(&hmac(&key, &to_sign)?);
    out.insert(
        "Authorization".into(),
        Value::String(format!(
            "{key_prefix}-HMAC-SHA256 Credential={access_key}/{scope}, SignedHeaders={signed}, Signature={sig}"
        )),
    );
    Ok(Value::Object(out))
}

#[cfg(test)]
mod tests {
    use super::*;
    use serde_json::json;

    /// The original `goog4.sign` on real datetimes (`record` passes the original datetimes as dicts).
    #[test]
    fn signatures_match_the_original_for_real_datetimes() {
        let (ak, sk, host) =
            ("AKEXAMPLE".to_owned(), "secret/example+key".to_owned(), "storage.example.com".to_owned());
        let hg = json!({"Content-Type": "model/step", "x-goog-if-generation-match": "0"});
        let ng = json!({"$datetime": "2026-01-02T03:04:05+00:00"});
        let g = sign(
            "put".into(),
            host.clone(),
            "/bucket/jobs/a b/é ü.step".into(),
            "auto".into(),
            ak.clone(),
            sk.clone(),
            hg,
            ng,
            "GOOG4".into(),
            None,
            String::new(),
        );
        assert_eq!(
            g.unwrap()["Authorization"],
            "GOOG4-HMAC-SHA256 Credential=AKEXAMPLE/20260102/auto/storage/goog4_request, SignedHeaders=content-type;host;x-goog-content-sha256;x-goog-date;x-goog-if-generation-match, Signature=2274487655e7ec8ff785da7fb7ecdb0790ac0b9a58c41f839c705500f7948f69"
        );
        let ha = json!({"Host": "pre.example.com", "authorization": "old", "content-type": "a   b\tc"});
        let na = json!({"$datetime": "2026-12-31T23:59:59.123456"});
        let ph = Some("e3b0c44298fc1c149afbf4c8996fb92427ae41e4649b934ca495991b7852b855".to_owned());
        let a = sign(
            "GET".into(),
            host,
            "/bucket/key".into(),
            "auto".into(),
            ak,
            sk,
            ha,
            na,
            "AWS4".into(),
            ph,
            "uploads=&x=1".into(),
        );
        assert_eq!(
            a.unwrap()["Authorization"],
            "AWS4-HMAC-SHA256 Credential=AKEXAMPLE/20261231/auto/s3/aws4_request, SignedHeaders=authorization;content-type;host;x-amz-content-sha256;x-amz-date, Signature=0aff8b03c633c6cd37ed99fca32da78ec2932a520a185f513e2cf276ad940747"
        );
        assert_eq!(quote("/b/a b/é~"), "/b/a%20b/%C3%A9~");
    }
}
