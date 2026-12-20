//! The Rust port of `src/meshpipeline/persistence/repositories/tenant_scope.py`
//! (`parsed_organization_id`, `stamp`). `scope` builds a SQLAlchemy clause and stays in Python;
//! the front door's glue writes the same WHERE in SQL.

#![forbid(unsafe_code)]

use serde_json::{Map, Value, json};

/// Python `str.isspace`.
fn py_space(c: char) -> bool {
    c.is_whitespace() || ('\u{1c}'..='\u{1f}').contains(&c)
}

/// `int(text, 16)` for ASCII text: outer whitespace, a sign, an optional `0x` prefix, `_` only
/// between digits (or right after the prefix). `None` where Python raises `ValueError`.
fn py_int_hex(text: &str) -> Option<(bool, u128)> {
    let t = text.trim_matches(py_space);
    let (negative, t) = match t.as_bytes().first() {
        Some(b'-') => (true, &t[1..]),
        Some(b'+') => (false, &t[1..]),
        _ => (false, t),
    };
    let (prefixed, digits) = match t.get(..2) {
        Some(p) if p.eq_ignore_ascii_case("0x") => (true, &t[2..]),
        _ => (false, t),
    };
    let b = digits.as_bytes();
    if b.is_empty() {
        return None;
    }
    let mut value: u128 = 0;
    for (i, &c) in b.iter().enumerate() {
        if c == b'_' {
            let after_prefix = i == 0 && prefixed;
            let between =
                i > 0 && b[i - 1] != b'_' && b.get(i + 1).is_some_and(u8::is_ascii_hexdigit);
            if !(after_prefix && b.get(1).is_some_and(u8::is_ascii_hexdigit)) && !between {
                return None;
            }
            continue;
        }
        let d = char::from(c).to_digit(16)?;
        value = value.checked_mul(16)?.checked_add(u128::from(d))?;
    }
    Some((negative, value))
}

/// `uuid.UUID(text)`: `None` where it raises.
fn py_uuid(text: &str) -> Option<String> {
    let hex = text.replace("urn:", "").replace("uuid:", "");
    let hex = hex.trim_matches(['{', '}']).replace('-', "");
    if hex.chars().count() != 32 {
        return None;
    }
    let (negative, value) = py_int_hex(&hex)?;
    if negative && value != 0 {
        return None; // out of range
    }
    let h = format!("{value:032x}");
    Some(format!(
        "{}-{}-{}-{}-{}",
        &h[..8],
        &h[8..12],
        &h[12..16],
        &h[16..20],
        &h[20..]
    ))
}

/// Port of `parsed_organization_id` (`src/meshpipeline/persistence/repositories/tenant_scope.py:9`).
pub fn parsed_organization_id(
    organization_id: String,
) -> Result<Option<serde_json::Value>, String> {
    if organization_id.is_empty() {
        return Ok(None);
    }
    Ok(py_uuid(&organization_id).map(|u| json!({ "$uuid": u })))
}

/// Port of `stamp` (`src/meshpipeline/persistence/repositories/tenant_scope.py:49`).
pub fn stamp(owner_id: String, organization_id: String) -> Result<serde_json::Value, String> {
    let mut values = Map::new();
    values.insert("owner_id".into(), Value::String(owner_id));
    if let Some(parsed) = parsed_organization_id(organization_id)? {
        values.insert("organization_id".into(), parsed);
    }
    Ok(Value::Object(values))
}

#[cfg(test)]
mod tests {
    use super::*;

    fn parsed(s: &str) -> Option<String> {
        parsed_organization_id(s.into())
            .unwrap()
            .map(|v| v["$uuid"].as_str().unwrap().to_owned())
    }

    #[test]
    fn uuid_spellings_python_accepts() {
        let id = "0a000000-0000-4000-8000-000000000001";
        for s in [
            id,
            "0A000000-0000-4000-8000-000000000001",
            "{0a000000-0000-4000-8000-000000000001}",
            "0a000000000040008000000000000001",
            "urn:uuid:0a000000-0000-4000-8000-000000000001",
            "0a00-0000-0000-4000-8000-000000000001",
            "+a000000000040008000000000000001",
            "{{0a000000000040008000000000000001}}",
            "uuid:urn:0a000000000040008000000000000001",
        ] {
            assert_eq!(parsed(s).as_deref(), Some(id), "{s}");
        }
        assert_eq!(
            parsed("0a0000000000400080000000000000_1").as_deref(),
            Some("00a00000-0000-0400-0800-000000000001")
        );
    }

    #[test]
    fn spellings_python_refuses() {
        for s in [
            "",
            "x",
            " 0a000000-0000-4000-8000-000000000001 ",
            "0x00000000400080000000000000001",
            "-a000000000040008000000000000001",
            "0a000000000040008000000000000-01",
            "g0000000000040008000000000000001",
        ] {
            assert_eq!(parsed(s), None, "{s}");
        }
    }

    #[test]
    fn stamp_sets_the_organisation_only_when_it_parses() {
        assert_eq!(
            stamp("u".into(), "x".into()).unwrap(),
            json!({"owner_id": "u"})
        );
        assert_eq!(
            stamp("u".into(), "0a000000000040008000000000000001".into()).unwrap(),
            json!({"owner_id": "u", "organization_id": {"$uuid": "0a000000-0000-4000-8000-000000000001"}})
        );
    }
}
