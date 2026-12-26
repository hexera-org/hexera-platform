//! The Rust port of `src/meshpipeline/application/chat_attachment_index.py`: the session's attachment index read as a
//! message or note reads it (`resolve`, `index_of`, `_ID`), through its data form `resolved`.
//!
//! The public row is chat-attachment-rules-rs's `public`; Python's values (`str()`, `.get`, `x or ()`) are turn-rs's.

#![forbid(unsafe_code)]

use serde_json::{Value, json};
use turn_rs::port::dicts::{items_of, marker};

/// `_ID.match(aid)`, `^[0-9a-f]{16}$`: sixteen lowercase hex digits, and Python's `$` also matches before a last `\n`.
fn id_ok(aid: &str) -> bool {
    let head = aid.strip_suffix('\n').unwrap_or(aid);
    head.len() == 16 && head.bytes().all(|b| matches!(b, b'0'..=b'9' | b'a'..=b'f'))
}

/// `str(raw.get("id") if isinstance(raw, Mapping) else raw or "")`.
fn id_of(raw: &Value) -> Result<String, String> {
    if turn_rs::port::is_mapping(raw) {
        return turn_rs::port::py_str(&turn_rs::port::at(raw, "id")?);
    }
    if vocabulary_rs::port::truthy(raw) {
        turn_rs::port::py_str(raw)
    } else {
        Ok(String::new())
    }
}

/// The entry as `public` reads it: a dict the bindings carry under a marker (`{"$object": ...}`, `{"$dict": ...}`) as
/// the `{"$dict": pairs}` form `public` reads by its keys.
fn entry_of(entry: &Value) -> Value {
    match (marker(entry), items_of(entry)) {
        (Some(_), Some(pairs)) => json!({
            "$dict": pairs.into_iter().map(|(k, v)| json!([k, v])).collect::<Vec<_>>()
        }),
        _ => entry.clone(),
    }
}

/// Port of `resolved` (`resolve` over a session whose `attachments` column is `attachments`): the public rows of the
/// ids the index holds, in the order sent, each once.
pub fn resolved(attachments: Value, ids: Value) -> Result<Vec<Value>, String> {
    // `index_of`: `dict(raw) if isinstance(raw, Mapping) else {}`
    let index = items_of(&attachments).unwrap_or_default();
    let mut out = Vec::new();
    let mut seen: Vec<String> = Vec::new();
    for raw in turn_rs::port::items(&ids)? {
        let aid = id_of(&raw)?;
        let held = index
            .iter()
            .find(|(k, _)| k.as_str() == Some(aid.as_str()))
            .map(|(_, v)| v);
        if let Some(entry) = held
            && !seen.contains(&aid)
            && id_ok(&aid)
        {
            seen.push(aid.clone());
            out.push(chat_attachment_rules_rs::port::public(
                aid,
                entry_of(entry),
            )?);
        }
    }
    Ok(out)
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn ids_as_python_matches_them() {
        assert!(id_ok("0123456789abcdef"));
        assert!(id_ok("0123456789abcdef\n"));
        assert!(!id_ok("0123456789abcdef\r"));
        assert!(!id_ok("0123456789ABCDEF"));
        assert!(!id_ok("0123456789abcde"));
        assert!(!id_ok("0123456789abcdef\n\n"));
    }

    #[test]
    fn rows_in_order_each_once() {
        let index =
            json!({"0123456789abcdef": {"kind": "image", "name": "a.png", "mime": null, "x": 1}});
        let got = resolved(
            index,
            json!(["0123456789abcdef", {"id": "0123456789abcdef"}, "ffffffffffffffff"]),
        );
        assert_eq!(
            got,
            Ok(vec![
                json!({"id": "0123456789abcdef", "kind": "image", "name": "a.png"})
            ])
        );
    }
}
