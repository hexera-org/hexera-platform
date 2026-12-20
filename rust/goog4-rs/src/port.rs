//! The Rust port of `src/meshpipeline/adapters/object_storage/goog4.py`: AWS4 / GOOG4 request
//! signing (HMAC-SHA256), byte for byte as the original builds the canonical request.

#![forbid(unsafe_code)]

use hmac_sha256::{HMAC, Hash};
use percent_encoding::{AsciiSet, NON_ALPHANUMERIC, utf8_percent_encode};
use serde_json::{Map, Value};
use unicode_general_category::{GeneralCategory as G, get_general_category};

/// `urllib.parse.quote(path, safe="/~")`: letters, digits and `_.-~/` stay, every other UTF-8 byte is `%XX`.
const PATH_SAFE: &AsciiSet = &NON_ALPHANUMERIC
    .remove(b'_')
    .remove(b'.')
    .remove(b'-')
    .remove(b'~')
    .remove(b'/');

/// Python `str.isspace`.
fn py_space(c: char) -> bool {
    c.is_whitespace() || ('\u{1c}'..='\u{1f}').contains(&c)
}

/// Python `repr` of a `str` (the text a `KeyError` shows); CPython 3.12 escapes the characters of the
/// categories Cc, Cf, Cs, Co, Cn, Zl, Zp and Zs (but the space), from Unicode 15.0 as this crate's 0.6.
fn repr_str(s: &str) -> String {
    let q = if s.contains('\'') && !s.contains('"') {
        '"'
    } else {
        '\''
    };
    use G::{
        Control, Format, LineSeparator, ParagraphSeparator, PrivateUse, SpaceSeparator, Surrogate,
        Unassigned,
    };
    let escaped = [
        Control,
        Format,
        Surrogate,
        PrivateUse,
        Unassigned,
        LineSeparator,
        ParagraphSeparator,
        SpaceSeparator,
    ];
    let hidden = |c| c != ' ' && escaped.contains(&get_general_category(c));
    let body: String = s
        .chars()
        .map(|c| match (c, c as u32) {
            ('\\' | '\n' | '\r' | '\t', _) => c.escape_default().to_string(),
            (c, _) if c == q => format!("\\{c}"),
            (c, u) if hidden(c) && u < 0x100 => format!("\\x{u:02x}"),
            (c, u) if hidden(c) && u < 0x10000 => format!("\\u{u:04x}"),
            (c, u) if hidden(c) => format!("\\U{u:08x}"),
            (c, _) => c.to_string(),
        })
        .collect();
    format!("{q}{body}{q}")
}

/// The letters that have a case mapping only after Unicode 15.0 (Rust's tables are newer): Python 3.12 keeps them.
fn newer_case(c: char) -> bool {
    matches!(c as u32, 0x19b | 0x264 | 0x1c89 | 0x1c8a | 0xa7cb..=0xa7cf | 0xa7d2..=0xa7d5 | 0xa7da..=0xa7dc | 0x10d50..=0x10d85 | 0x16ea0..=0x16ed3)
}

/// `s.lower()` / `s.upper()` as Python 3.12 maps case: those letters split the text and stay as they are.
fn py_case(s: &str, f: fn(&str) -> String) -> String {
    let mut kept = s.matches(newer_case);
    s.split(newer_case)
        .map(f)
        .reduce(|a, b| a + kept.next().unwrap_or_default() + &b)
        .unwrap_or_default()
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

/// `now.strftime("%Y%m%dT%H%M%SZ")` and `now.strftime("%Y%m%d")` from a `$datetime` marker.
fn stamps(now: &Value) -> Result<(String, String), String> {
    let iso = match now {
        Value::Object(m) if m.len() == 1 => m.get("$datetime").and_then(Value::as_str),
        _ => None,
    };
    let iso = iso.ok_or_else(|| {
        format!(
            "AttributeError: '{}' object has no attribute 'strftime'",
            type_name(now)
        )
    })?;
    // glibc's `%Y` does not pad a year below 1000 ("999"), where `isoformat` does ("0999")
    let d: String = iso
        .chars()
        .take(10)
        .filter(char::is_ascii_digit)
        .skip_while(|c| *c == '0')
        .collect();
    let t: String = iso
        .chars()
        .skip(11)
        .take(8)
        .filter(char::is_ascii_digit)
        .collect();
    Ok((format!("{d}T{t}Z"), d))
}

/// Port of `sign` (`src/meshpipeline/adapters/object_storage/goog4.py:17`).
#[expect(
    clippy::too_many_arguments,
    reason = "the original's keyword parameters, one for one"
)]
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
        other => return Err(format!("KeyError: {}", repr_str(other))),
    };
    let payload_hash = payload_hash.unwrap_or_else(|| "UNSIGNED-PAYLOAD".into());
    let (stamp, day) = stamps(&now)?;
    let mut out: Map<String, Value> = match headers {
        Value::Object(m) => match m.get("$object") {
            Some(Value::Object(inner)) if m.len() == 1 => inner.clone(),
            _ => m,
        },
        other => {
            return Err(format!(
                "TypeError: '{}' object is not a mapping",
                type_name(&other)
            ));
        }
    };
    out.insert("Host".into(), Value::String(host));
    out.insert(format!("{hdr_prefix}-date"), Value::String(stamp.clone()));
    out.insert(
        format!("{hdr_prefix}-content-sha256"),
        Value::String(payload_hash.clone()),
    );
    // {k.lower().strip(): " ".join(str(v).split())}: a later duplicate key wins; sorted for signing
    let canon: std::collections::BTreeMap<String, String> = out
        .iter()
        .map(|(k, v)| {
            let words: Vec<String> = py_str(v)
                .split(py_space)
                .filter(|w| !w.is_empty())
                .map(str::to_owned)
                .collect();
            (
                py_case(k, str::to_lowercase)
                    .trim_matches(py_space)
                    .to_owned(),
                words.join(" "),
            )
        })
        .collect();
    let signed = canon
        .keys()
        .map(String::as_str)
        .collect::<Vec<_>>()
        .join(";");
    let headers_block: String = canon.iter().map(|(n, v)| format!("{n}:{v}\n")).collect();
    let path = utf8_percent_encode(&path, PATH_SAFE).to_string();
    let request = [
        py_case(&method, str::to_uppercase),
        path,
        query,
        headers_block,
        signed.clone(),
        payload_hash,
    ]
    .join("\n");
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
    use serde_json::json;

    /// The original `goog4.sign` on real datetimes (`record` passes a datetime in `--inputs` as a dict).
    #[test]
    fn signatures_match_the_original_for_real_datetimes() {
        let auth = |m: &str, p: &str, hd: Value, now: &str, sc: &str, ph: Option<&str>, q: &str| {
            let (h, k, n) = (
                "storage.example.com".into(),
                "secret/example+key".into(),
                json!({ "$datetime": now }),
            );
            let (r, a, ph) = ("auto".into(), "AKEXAMPLE".into(), ph.map(str::to_owned));
            sign(
                m.into(),
                h,
                p.into(),
                r,
                a,
                k,
                hd,
                n,
                sc.into(),
                ph,
                q.into(),
            )
            .unwrap()["Authorization"]
                .clone()
        };
        let hg = json!({"Content-Type": "model/step", "x-goog-if-generation-match": "0"});
        let want = "GOOG4-HMAC-SHA256 Credential=AKEXAMPLE/20260102/auto/storage/goog4_request, SignedHeaders=content-type;host;x-goog-content-sha256;x-goog-date;x-goog-if-generation-match, Signature=2274487655e7ec8ff785da7fb7ecdb0790ac0b9a58c41f839c705500f7948f69";
        assert_eq!(
            auth(
                "put",
                "/bucket/jobs/a b/é ü.step",
                hg,
                "2026-01-02T03:04:05+00:00",
                "GOOG4",
                None,
                ""
            ),
            want
        );
        let ha =
            json!({"Host": "pre.example.com", "authorization": "old", "content-type": "a   b\tc"});
        let ph = Some("e3b0c44298fc1c149afbf4c8996fb92427ae41e4649b934ca495991b7852b855");
        let want = "AWS4-HMAC-SHA256 Credential=AKEXAMPLE/20261231/auto/s3/aws4_request, SignedHeaders=authorization;content-type;host;x-amz-content-sha256;x-amz-date, Signature=0aff8b03c633c6cd37ed99fca32da78ec2932a520a185f513e2cf276ad940747";
        assert_eq!(
            auth(
                "GET",
                "/bucket/key",
                ha,
                "2026-12-31T23:59:59.123456",
                "AWS4",
                ph,
                "uploads=&x=1"
            ),
            want
        );
        // a year below 1000, a letter cased only after Unicode 15.0 (kept) and a final sigma
        let hy = json!({"X-\u{a7cb}-ΟΔΟΣ": "v"});
        let want = "GOOG4-HMAC-SHA256 Credential=AKEXAMPLE/9990102/auto/storage/goog4_request, SignedHeaders=host;x-goog-content-sha256;x-goog-date;x-\u{a7cb}-οδος, Signature=443407dc8fd6272b0836a6f110ed9f0bbd085b969fd3cbe94be48fc4e46ebcdf";
        assert_eq!(
            auth(
                "p\u{264}t",
                "/b/k",
                hy,
                "0999-01-02T03:04:05",
                "GOOG4",
                None,
                ""
            ),
            want
        );
        assert_eq!(
            utf8_percent_encode("/b/a b/é~", PATH_SAFE).to_string(),
            "/b/a%20b/%C3%A9~"
        );
    }
}
