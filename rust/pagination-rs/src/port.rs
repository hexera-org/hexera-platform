//! The Rust port of `src/meshpipeline/api/pagination.py` (`clamp_limit`, `encode_cursor`).
//! `decode_cursor` stays in Python: the front door decodes only cursors that re-encode to the same
//! string and hands every other one to Python.

#![forbid(unsafe_code)]

use serde_json::Value;

const DEFAULT_LIMIT: i64 = 25;
const MAX_LIMIT: i64 = 100;

/// Port of `clamp_limit` (`src/meshpipeline/api/pagination.py:11`).
pub fn clamp_limit(limit: i64) -> Result<i64, String> {
    let _ = DEFAULT_LIMIT; // the fallback of `int(limit)` failing, which an i64 never does
    Ok(limit.clamp(1, MAX_LIMIT))
}

/// `type(v).__name__` for the values a recording carries.
fn type_name(v: &Value) -> String {
    match v {
        Value::Null => "NoneType".into(),
        Value::Bool(_) => "bool".into(),
        Value::Number(n) if n.is_f64() => "float".into(),
        Value::Number(_) => "int".into(),
        Value::String(_) => "str".into(),
        Value::Array(_) => "list".into(),
        Value::Object(m) => match m.keys().next().map(String::as_str) {
            Some("$uuid") if m.len() == 1 => "UUID".into(),
            Some("$int") if m.len() == 1 => "int".into(),
            _ => "dict".into(),
        },
    }
}

/// `str(v)` / `f"{v}"` for a UUID or the plain values a wrong-shaped call carries.
fn py_str(v: &Value) -> Result<String, String> {
    Ok(match v {
        Value::Null => "None".into(),
        Value::Bool(b) => if *b { "True" } else { "False" }.into(),
        Value::Number(n) if !n.is_f64() => n.to_string(),
        Value::String(s) => s.clone(),
        Value::Array(a) if a.is_empty() => "[]".into(),
        Value::Object(m) if m.is_empty() => "{}".into(),
        Value::Object(m) if m.len() == 1 => match m.iter().next() {
            Some((k, Value::String(s))) if k == "$uuid" || k == "$int" => s.clone(),
            _ => return Err("NotImplementedError: str() of this value".into()),
        },
        _ => return Err("NotImplementedError: str() of this value".into()),
    })
}

/// `base64.urlsafe_b64encode(raw).decode("ascii")`.
fn urlsafe_b64(bytes: &[u8]) -> String {
    const A: &[u8; 64] = b"ABCDEFGHIJKLMNOPQRSTUVWXYZabcdefghijklmnopqrstuvwxyz0123456789-_";
    let mut out = String::with_capacity(bytes.len().div_ceil(3) * 4);
    for chunk in bytes.chunks(3) {
        let n = chunk
            .iter()
            .enumerate()
            .fold(0u32, |n, (i, &b)| n | u32::from(b) << (16 - 8 * i));
        for i in 0..4 {
            out.push(if i <= chunk.len() {
                char::from(A[(n >> (18 - 6 * i) & 63) as usize])
            } else {
                '='
            });
        }
    }
    out
}

/// Port of `encode_cursor` (`src/meshpipeline/api/pagination.py:19`): `created_at.isoformat()`,
/// `|`, `str(row_id)`, urlsafe base64.
pub fn encode_cursor(
    created_at: serde_json::Value,
    row_id: serde_json::Value,
) -> Result<String, String> {
    let iso = match &created_at {
        Value::Object(m) if m.len() == 1 => match m.iter().next() {
            Some((k, Value::String(s)))
                if matches!(k.as_str(), "$datetime" | "$date" | "$time") =>
            {
                Some(s.clone())
            }
            _ => None,
        },
        _ => None,
    };
    let Some(iso) = iso else {
        return Err(format!(
            "AttributeError: '{}' object has no attribute 'isoformat'",
            type_name(&created_at)
        ));
    };
    Ok(urlsafe_b64(
        format!("{iso}|{}", py_str(&row_id)?).as_bytes(),
    ))
}

#[cfg(test)]
mod tests {
    use super::*;
    use serde_json::json;

    #[test]
    fn limits_clamp() {
        assert_eq!(
            [0, 1, 25, 100, 101, -5].map(|x| clamp_limit(x).unwrap()),
            [1, 1, 25, 100, 100, 1]
        );
    }

    #[test]
    fn cursors_match_python() {
        let c = encode_cursor(
            json!({"$datetime": "2026-01-01T00:00:00-05:30"}),
            json!({"$uuid": "00000000-0000-0000-0000-000000000001"}),
        );
        assert_eq!(
            c.unwrap(),
            "MjAyNi0wMS0wMVQwMDowMDowMC0wNTozMHwwMDAwMDAwMC0wMDAwLTAwMDAtMDAwMC0wMDAwMDAwMDAwMDE="
        );
        let c = encode_cursor(
            json!({"$datetime": "2026-01-01T01:02:03.004500"}),
            json!({"$uuid": "00000000-0000-0000-0000-000000000001"}),
        );
        assert_eq!(
            c.unwrap(),
            "MjAyNi0wMS0wMVQwMTowMjowMy4wMDQ1MDB8MDAwMDAwMDAtMDAwMC0wMDAwLTAwMDAtMDAwMDAwMDAwMDAx"
        );
        assert_eq!(
            encode_cursor(json!(null), json!(0)).unwrap_err(),
            "AttributeError: 'NoneType' object has no attribute 'isoformat'"
        );
    }
}
