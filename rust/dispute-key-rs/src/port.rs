//! The Rust port of `src/meshpipeline/application/dispute_key.py`: the digest a dispute operation is named by.

#![forbid(unsafe_code)]

use serde_json::{Value, json};
use sha2::{Digest, Sha256};
use turn_rs::port::{carry, dicts, dumps_sorted, py_str};

/// `d.get(key, default)`: Python's AttributeError for what is no mapping.
fn get_or(d: &Value, key: &str, default: Value) -> Result<Value, String> {
    let items = dicts::items_of(d).ok_or_else(|| {
        let t = dicts::py_type(d);
        format!("AttributeError: '{t}' object has no attribute 'get'")
    })?;
    let found = items.into_iter().find(|(k, _)| k.as_str() == Some(key));
    Ok(found.map_or(default, |(_, v)| v))
}

/// `json.dumps(..., sort_keys=True)`'s text as `separators=(",", ":"), ensure_ascii=False` writes it, as code points:
/// no space after a separator, and every escape of a character past U+001F written as the character (a surrogate
/// pair as one, a lone surrogate as itself).
fn compact(ascii: &str) -> Vec<u32> {
    let c: Vec<char> = ascii.chars().collect();
    let hex = |i: usize| -> u32 {
        let digits: String = c[i..i + 4].iter().collect();
        u32::from_str_radix(&digits, 16).unwrap_or_default()
    };
    let (mut out, mut i, mut quoted) = (Vec::new(), 0, false);
    while i < c.len() {
        let next = c.get(i + 1).copied();
        if !quoted && matches!(c[i], ',' | ':') && next == Some(' ') {
            out.push(u32::from(c[i]));
            i += 2;
        } else if quoted && c[i] == '\\' && next == Some('u') && hex(i + 2) >= 0x20 {
            let (high, unit) = (hex(i + 2), |u: u32| u16::try_from(u).unwrap_or_default());
            let paired = i + 12 <= c.len() && c[i + 6] == '\\' && c[i + 7] == 'u';
            let pair = (paired.then(|| hex(i + 8)))
                .and_then(|low| char::decode_utf16([unit(high), unit(low)]).next())
                .and_then(Result::ok)
                .filter(|ch| ch.len_utf16() == 2);
            match pair {
                Some(ch) => (out, i) = ([out, vec![u32::from(ch)]].concat(), i + 12),
                None => (out, i) = ([out, vec![high]].concat(), i + 6),
            }
        } else {
            quoted ^= c[i] == '"';
            let escaped = usize::from(quoted && c[i] == '\\');
            out.extend(c[i..=i + escaped].iter().map(|&x| u32::from(x)));
            i += 1 + escaped;
        }
    }
    out
}

/// Port of `operation_key` (`src/meshpipeline/application/dispute_key.py:11`).
pub fn operation_key(
    owner_id: String,
    parent_job_id: serde_json::Value,
    user_dispute: serde_json::Value,
) -> Result<String, String> {
    let _call = carry::call();
    let user_dispute = carry::unlone(user_dispute)?;
    let intent = json!({
        "owner": owner_id,
        "parent": py_str(&parent_job_id)?,
        "mode": get_or(&user_dispute, "mode", json!(""))?,
        "comment": get_or(&user_dispute, "comment", json!(""))?,
        "flags": get_or(&user_dispute, "flags", json!([]))?,
    });
    let canonical = compact(&dumps_sorted(&intent, false)?);
    // `.encode("utf-8")`: a lone surrogate cannot be written (the error with its args, the str as UTF-16 units)
    let text: Option<String> = canonical.iter().map(|&p| char::from_u32(p)).collect();
    let Some(text) = text else {
        let at = canonical
            .iter()
            .position(|&p| char::from_u32(p).is_none())
            .unwrap_or_default();
        let utf16: Vec<u32> = (canonical.iter())
            .flat_map(|&p| match char::from_u32(p) {
                Some(c) => c
                    .encode_utf16(&mut [0; 2])
                    .iter()
                    .map(|&u| u32::from(u))
                    .collect(),
                None => vec![p],
            })
            .collect();
        let reason = "surrogates not allowed";
        let p = canonical[at];
        return Err(json!({"$error": {
            "type": "UnicodeEncodeError",
            "message": format!("'utf-8' codec can't encode character '\\u{p:04x}' in position {at}: {reason}"),
            "args": ["utf-8", {"$utf16": utf16}, at, at + 1, reason],
        }})
        .to_string());
    };
    Ok(Sha256::digest(text.as_bytes())
        .iter()
        .map(|b| format!("{b:02x}"))
        .collect())
}
