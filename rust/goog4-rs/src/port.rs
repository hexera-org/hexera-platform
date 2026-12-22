//! The Rust port of `src/meshpipeline/adapters/object_storage/goog4.py`: AWS4 / GOOG4 request
//! signing (HMAC-SHA256), byte for byte as the original builds the canonical request.

#![forbid(unsafe_code)]

use display_names_rs::port::lower;
use ground_plane_rs::port::type_name;
use hmac_sha256::{HMAC, Hash};
use percent_encoding::{AsciiSet, NON_ALPHANUMERIC, utf8_percent_encode};
use serde_json::{Map, Value};
use turn_rs::port::dicts::py_dict;
use turn_rs::port::{is_mapping, joined, known_case, py_str};

/// `urllib.parse.quote(path, safe="/~")`: letters, digits and `_.-~/` stay, every other UTF-8 byte is `%XX`.
const PATH_SAFE: &AsciiSet = &NON_ALPHANUMERIC
    .remove(b'_')
    .remove(b'.')
    .remove(b'-')
    .remove(b'~')
    .remove(b'/');

/// `now.strftime("%Y%m%dT%H%M%SZ")` and `now.strftime("%Y%m%d")` from a `$datetime` marker.
fn stamps(now: &Value) -> Result<(String, String), String> {
    let kind = type_name(now);
    let iso = now.get("$datetime").and_then(Value::as_str);
    let iso = iso.ok_or(format!(
        "AttributeError: '{kind}' object has no attribute 'strftime'"
    ))?;
    let digits = |from: usize, to: usize| {
        iso.get(from..to)
            .unwrap_or_default()
            .replace(['-', ':'], "")
    };
    // glibc's `%Y` does not pad a year below 1000 ("999"), where `isoformat` does ("0999")
    let day = digits(0, 10).trim_start_matches('0').to_owned();
    Ok((format!("{day}T{}Z", digits(11, 19)), day))
}

/// Port of `sign` (`src/meshpipeline/adapters/object_storage/goog4.py:17`).
#[expect(clippy::too_many_arguments, reason = "the original's keywords")]
pub fn sign(
    method: String,
    host: String,
    path: String,
    region: String,
    access_key: String,
    secret_key: String,
    headers: serde_json::Value,
    now: serde_json::Value,
    scheme: String,
    payload_hash: Option<String>,
    query: String,
) -> Result<serde_json::Value, String> {
    let (hdr_prefix, key_prefix, service, term) = match scheme.as_str() {
        "GOOG4" => ("x-goog", "GOOG4", "storage", "goog4_request"),
        "AWS4" => ("x-amz", "AWS4", "s3", "aws4_request"),
        other => {
            let named = py_str(&Value::Array(vec![other.into()]))?;
            return Err(format!("KeyError: {}", &named[1..named.len() - 1]));
        }
    };
    let payload_hash = payload_hash.unwrap_or_else(|| "UNSIGNED-PAYLOAD".into());
    let (stamp, day) = stamps(&now)?;
    if !is_mapping(&headers) {
        return Err(format!(
            "TypeError: '{}' object is not a mapping",
            type_name(&headers)
        ));
    }
    let mut out = Map::new();
    for (k, v) in py_dict(&Some(headers))? {
        out.insert(py_str(&k)?, v);
    }
    out.insert("Host".into(), Value::String(host));
    out.insert(format!("{hdr_prefix}-date"), Value::String(stamp.clone()));
    out.insert(
        format!("{hdr_prefix}-content-sha256"),
        Value::String(payload_hash.clone()),
    );
    // {k.lower().strip(): " ".join(str(v).split())}: a later duplicate key wins; sorted for signing
    let space = |c: char| c.is_whitespace() || matches!(c, '\u{1c}'..='\u{1f}');
    let mut canon = std::collections::BTreeMap::new();
    for (k, v) in &out {
        canon.insert(lower(k).trim_matches(space).to_owned(), joined(&py_str(v)?));
    }
    let names: Vec<&str> = canon.keys().map(String::as_str).collect();
    let signed = names.join(";");
    let block: String = canon.iter().map(|(n, v)| format!("{n}:{v}\n")).collect();
    let path = utf8_percent_encode(&path, PATH_SAFE);
    let verb = method
        .chars()
        .map(|c| known_case(c, c.to_uppercase().collect()));
    let verb: String = verb.collect();
    let request = format!("{verb}\n{path}\n{query}\n{block}\n{signed}\n{payload_hash}");
    let scope = format!("{day}/{region}/{service}/{term}");
    let to_sign = format!(
        "{key_prefix}-HMAC-SHA256\n{stamp}\n{scope}\n{}",
        hex::encode(Hash::hash(request.as_bytes()))
    );
    let key = [day.as_str(), region.as_str(), service, term].iter().fold(
        format!("{key_prefix}{secret_key}").into_bytes(),
        |key, part| HMAC::mac(part, key).to_vec(),
    );
    let sig = hex::encode(HMAC::mac(to_sign, key));
    let auth = format!(
        "{key_prefix}-HMAC-SHA256 Credential={access_key}/{scope}, SignedHeaders={signed}, Signature={sig}"
    );
    out.insert("Authorization".into(), Value::String(auth));
    Ok(Value::Object(out))
}

#[cfg(test)]
mod tests {
    use super::*;

    /// The original `goog4.sign` on real datetimes (`record` passes a datetime in `--inputs` as a dict): the scheme,
    /// method, path, headers, time, payload hash and query, then the scope, signed headers and signature it gave.
    const CASES: &str = r#"[
["GOOG4", "put", "/bucket/jobs/a b/é ü.step", {"Content-Type": "model/step", "x-goog-if-generation-match": "0"}, "2026-01-02T03:04:05+00:00", null, "", "20260102/auto/storage/goog4_request", "content-type;host;x-goog-content-sha256;x-goog-date;x-goog-if-generation-match", "2274487655e7ec8ff785da7fb7ecdb0790ac0b9a58c41f839c705500f7948f69"],
["AWS4", "GET", "/bucket/key", {"Host": "pre.example.com", "authorization": "old", "content-type": "a   b\tc"}, "2026-12-31T23:59:59.123456", "e3b0c44298fc1c149afbf4c8996fb92427ae41e4649b934ca495991b7852b855", "uploads=&x=1", "20261231/auto/s3/aws4_request", "authorization;content-type;host;x-amz-content-sha256;x-amz-date", "0aff8b03c633c6cd37ed99fca32da78ec2932a520a185f513e2cf276ad940747"],
["GOOG4", "p\u0264t", "/b/k", {"X-\ua7cb-ΟΔΟΣ": "v"}, "0999-01-02T03:04:05", null, "", "9990102/auto/storage/goog4_request", "host;x-goog-content-sha256;x-goog-date;x-\ua7cb-οδος", "443407dc8fd6272b0836a6f110ed9f0bbd085b969fd3cbe94be48fc4e46ebcdf"]
]"#;

    #[test]
    fn signatures_match_the_original_for_real_datetimes() {
        let cases: Vec<Vec<Value>> = serde_json::from_str(CASES).unwrap();
        assert_eq!(cases.len(), 3);
        assert_eq!(
            utf8_percent_encode("/b/a b/é~", PATH_SAFE).to_string(),
            "/b/a%20b/%C3%A9~"
        );
        assert!(stamps(&Value::Null).is_err_and(|e| e.ends_with("no attribute 'strftime'")));
        for c in &cases {
            let t = |i: usize| c[i].as_str().unwrap_or_default().to_owned();
            let (host, key) = ("storage.example.com".into(), "secret/example+key".into());
            let now = serde_json::json!({ "$datetime": c[4] });
            let hash = c[5].as_str().map(str::to_owned);
            let got = sign(
                t(1),
                host,
                t(2),
                "auto".into(),
                "AKEXAMPLE".into(),
                key,
                c[3].clone(),
                now,
                t(0),
                hash,
                t(6),
            );
            let (scheme, scope, signed, signature) = (t(0), t(7), t(8), t(9));
            assert_eq!(
                got.unwrap()["Authorization"],
                format!(
                    "{scheme}-HMAC-SHA256 Credential=AKEXAMPLE/{scope}, SignedHeaders={signed}, Signature={signature}"
                )
            );
        }
    }
}
