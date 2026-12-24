//! The Rust port of `src/meshpipeline/application/chat_attachment_rules.py`: the rules of an attached file that
//! need no library (application/chat_attachments, NOTE-16) - what its bytes are (`sniffed`: `sniff` with anything
//! zipped told as "zip", since only Python reads a zip's archive), the name the user sees (`clean_name`) and the
//! public row a message or note carries (`public`).

#![forbid(unsafe_code)]

use serde_json::{Map, Value};
use unicode_general_category::{GeneralCategory as Gc, get_general_category};

/// `PUBLIC_KEYS`: the row a message or note carries, never an object key, a hash or the bytes.
pub const PUBLIC_KEYS: [&str; 10] = [
    "id", "kind", "name", "mime", "bytes", "pages", "chars", "cut", "width", "height",
];

/// The tags `_MARKUP` opens with (`re.IGNORECASE` on a bytes pattern folds ASCII letters only).
const MARKUP_TAGS: [&[u8]; 8] = [
    b"!doctype",
    b"html",
    b"svg",
    b"?xml",
    b"script",
    b"head",
    b"body",
    b"iframe",
];

/// `str.isprintable` for one character (Unicode 15.0, as CPython 3.12): not a control, format, surrogate, private use
/// or unassigned code point, nor a separator other than the space.
fn printable(c: char) -> bool {
    let hidden = [
        Gc::Control,
        Gc::Format,
        Gc::Surrogate,
        Gc::PrivateUse,
        Gc::Unassigned,
        Gc::LineSeparator,
        Gc::ParagraphSeparator,
        Gc::SpaceSeparator,
    ];
    c == ' ' || !hidden.contains(&get_general_category(c))
}

/// `str.isspace` for one character: Unicode's White_Space (Rust's `is_whitespace`) and U+001C..U+001F, which Python
/// also counts (bidirectional class B or S).
fn is_space(c: char) -> bool {
    c.is_whitespace() || ('\u{1c}'..='\u{1f}').contains(&c)
}

/// Port of `clean_name`: the last part of what the browser sent (split on `/` and `\`), its printable characters,
/// stripped, at most 120 code points, else `fallback`.
pub fn clean_name(name: Value, fallback: String) -> Result<String, String> {
    // `str(name or "")`: a non-empty bytes value is its repr (`b'...'`)
    let whole = match name
        .as_object()
        .and_then(|m| m.get("$bytes").filter(|_| m.len() == 1))
    {
        Some(Value::Array(raw)) if !raw.is_empty() => {
            let raw: Option<Vec<u8>> = raw
                .iter()
                .map(|b| b.as_u64().and_then(|b| u8::try_from(b).ok()))
                .collect();
            repr_bytes(&raw.ok_or("TypeError: a bytes value the port does not read")?)
        }
        _ => turn_rs::port::str_or_empty(&name)?,
    };
    let last = whole.rsplit(['\\', '/']).next().unwrap_or_default();
    let kept: String = last.chars().filter(|&c| printable(c)).collect();
    let base: String = kept.trim_matches(is_space).chars().take(120).collect();
    Ok(if base.is_empty() { fallback } else { base })
}

/// `repr(b)` for `bytes`: `b'...'` (double quotes when it holds `'` and no `"`), `\\`, `\n`, `\r`, `\t` and the
/// quote escaped, printable ASCII as it is, every other byte `\xNN`.
fn repr_bytes(b: &[u8]) -> String {
    let quote = if b.contains(&b'\'') && !b.contains(&b'"') {
        b'"'
    } else {
        b'\''
    };
    let body: String = b
        .iter()
        .map(|&c| match c {
            b'\\' => "\\\\".to_owned(),
            b'\n' => "\\n".to_owned(),
            b'\r' => "\\r".to_owned(),
            b'\t' => "\\t".to_owned(),
            c if c == quote => format!("\\{}", char::from(c)),
            0x20..=0x7e => char::from(c).to_string(),
            c => format!("\\x{c:02x}"),
        })
        .collect();
    format!("b{q}{body}{q}", q = char::from(quote))
}

/// Python's `type(v).__name__` for a value the bindings send.
fn type_name(v: &Value) -> &'static str {
    match v {
        Value::Null => "NoneType",
        Value::Bool(_) => "bool",
        Value::Number(n) if n.is_f64() => "float",
        Value::Number(_) => "int",
        Value::String(_) => "str",
        Value::Array(_) => "list",
        Value::Object(m) => match m.iter().next().filter(|_| m.len() == 1) {
            Some((k, _)) if k == "$tuple" => "tuple",
            Some((k, _)) if k == "$set" => "set",
            Some((k, _)) if k == "$bytes" => "bytes",
            Some((k, _)) if k == "$int" => "int",
            Some((k, _)) if k == "$num" => "float",
            _ => "dict",
        },
    }
}

/// Port of `public`: the id, then each public key the entry holds with a value other than None, in `PUBLIC_KEYS`'
/// order.
pub fn public(attachment_id: String, entry: Value) -> Result<Value, String> {
    // a dict with keys other than str crosses as `{"$dict": [[key, value], ...]}`: its str keys are the ones read
    let pairs: Map<String, Value>;
    let fields = match &entry {
        Value::Object(m) if m.len() == 1 && m.contains_key("$dict") => {
            pairs = m["$dict"]
                .as_array()
                .into_iter()
                .flatten()
                .filter_map(|p| match p.as_array().map(Vec::as_slice) {
                    Some([Value::String(k), v]) => Some((k.clone(), v.clone())),
                    _ => None,
                })
                .collect();
            &pairs
        }
        Value::Object(m) if type_name(&entry) == "dict" => m,
        other => {
            return Err(format!(
                "AttributeError: '{}' object has no attribute 'get'",
                type_name(other)
            ));
        }
    };
    let mut out = Map::new();
    out.insert("id".to_owned(), Value::String(attachment_id));
    for key in &PUBLIC_KEYS[1..] {
        match fields.get(*key) {
            None | Some(Value::Null) => {}
            Some(v) => {
                out.insert((*key).to_owned(), v.clone());
            }
        }
    }
    Ok(Value::Object(out))
}

/// `bytes.lstrip()` with no argument: ASCII whitespace (space, `\t`, `\n`, `\r`, `\x0b`, `\x0c`).
fn lstrip_ascii(b: &[u8]) -> &[u8] {
    let n = b
        .iter()
        .take_while(|c| matches!(c, b' ' | b'\t' | b'\n' | b'\r' | 0x0b | 0x0c))
        .count();
    &b[n..]
}

/// `_MARKUP.match(head)`: `^\s*<` and one of the tags, ASCII letters in any case (`\s` in a bytes pattern is
/// `[ \t\n\r\f\v]`).
fn markup(head: &[u8]) -> bool {
    let rest = lstrip_ascii(head);
    let Some(rest) = rest.strip_prefix(b"<") else {
        return false;
    };
    MARKUP_TAGS
        .iter()
        .any(|tag| rest.len() >= tag.len() && rest[..tag.len()].eq_ignore_ascii_case(tag))
}

/// Port of `sniffed`: "zip" for anything zipped, else `sniff` - "png" / "jpeg" / "webp" / "pdf" / "text" by the
/// bytes alone, or None.
pub fn sniffed(data: Vec<u8>) -> Result<Option<String>, String> {
    if data.starts_with(b"PK\x03\x04") {
        return Ok(Some("zip".to_owned()));
    }
    let kind = |k: &str| Ok(Some(k.to_owned()));
    if data.starts_with(b"\x89PNG\r\n\x1a\n") {
        return kind("png");
    }
    if data.starts_with(b"\xff\xd8\xff") {
        return kind("jpeg");
    }
    if data.len() >= 12 && &data[..4] == b"RIFF" && &data[8..12] == b"WEBP" {
        return kind("webp");
    }
    if lstrip_ascii(&data[..data.len().min(1024)]).starts_with(b"%PDF-") {
        return kind("pdf");
    }
    let head = &data[..data.len().min(2048)];
    // `.lstrip(b"\xef\xbb\xbf")`: any run of those three bytes, in any order
    let bom = head
        .iter()
        .take_while(|b| matches!(b, 0xef | 0xbb | 0xbf))
        .count();
    if data.contains(&0) || markup(&head[bom..]) {
        return Ok(None);
    }
    if std::str::from_utf8(&data).is_err() {
        return Ok(None);
    }
    // `_CONTROL` over the decoded text: its ranges are ASCII, and no byte of a multi-byte UTF-8 sequence is
    if data
        .iter()
        .any(|&b| matches!(b, 0x00..=0x08 | 0x0b | 0x0e..=0x1f | 0x7f))
    {
        return Ok(None);
    }
    kind("text")
}

#[cfg(test)]
mod tests {
    use super::*;
    use serde_json::json;

    #[test]
    fn kinds_by_bytes() {
        let k = |d: &[u8]| sniffed(d.to_vec()).expect("sniffed");
        assert_eq!(k(b"PK\x03\x04rest").as_deref(), Some("zip"));
        assert_eq!(k(b"  \n%PDF-1.7").as_deref(), Some("pdf"));
        assert_eq!(k(b"\xef\xbb\xbf <SVG onload=x>"), None);
        assert_eq!(k(b"<bodyguard>").as_deref(), None);
        assert_eq!(k(b"a\x0cb").as_deref(), Some("text"));
        assert_eq!(k(b"a\x0bb"), None);
        assert_eq!(k(b"\xed\xa0\x80"), None);
        assert_eq!(k(b"").as_deref(), Some("text"));
    }

    #[test]
    fn names() {
        let n = |v: Value| clean_name(v, "pasted.png".into()).expect("name");
        assert_eq!(n(json!("C:\\shots/bore\u{200b} .png ")), "bore .png");
        assert_eq!(n(json!(null)), "pasted.png");
        assert_eq!(n(json!(" \u{a0}\u{3000} ")), "pasted.png");
        assert_eq!(n(json!("x".repeat(130))).len(), 120);
    }

    #[test]
    fn public_rows() {
        let row = public(
            "ab".into(),
            json!({"kind": "text", "pages": null, "object_key": "k", "cut": false}),
        )
        .expect("row");
        assert_eq!(row, json!({"id": "ab", "kind": "text", "cut": false}));
        assert!(public("ab".into(), json!([1])).is_err());
    }
}
