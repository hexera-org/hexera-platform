//! The Rust port of `src/meshpipeline/application/check_retry.py`'s `naming_purpose`: the words a naming run again is
//! handed (api/v1/geometry.retry_check) - on Opus's part the route line Opus set (`purpose_map.set_analysis_line`,
//! through purpose-map-rs), else the words the earlier naming was handed, else everything the user has said
//! (`geometry_hold.purpose_from`). `retry_decision` is not ported here: it is the check's time box
//! (`check_hold.time_boxed`, `retry_step`), whose gated port in check-hold-rs is private, and a copy of it would put this
//! crate past its size limit (ADR-014); the Rust app asks the geometry service for it. Values arrive as the bindings
//! carry them (turn-rs): a dict that reads like a marker as `{"$object": ...}`, a text holding half of a surrogate
//! pair as `$utf16` / `$codepoints`, an int past 64 bits as `$int`.

#![forbid(unsafe_code)]

use serde_json::{Value, json};
use turn_rs::port::carry;
use turn_rs::port::dicts::items_of;
use turn_rs::port::{at, equal, py_str};
use vocabulary_rs::port::truthy;

type R<T> = Result<T, String>;

/// `v == text` of a value and a str.
fn is(v: &Value, text: &str) -> bool {
    v.as_str() == Some(text)
}

/// `v.get(key)`, with Python's AttributeError for what is no dict (a text holding half of a surrogate pair is a
/// `str`).
fn get(v: &Value, key: &str) -> R<Value> {
    if turn_rs::port::lone(v).is_some() {
        return Err("AttributeError: 'str' object has no attribute 'get'".to_owned());
    }
    at(v, key)
}

/// `str.strip()` with no argument: Python's whitespace (`str.isspace`), the information separators U+001C..U+001F
/// included.
fn py_strip(s: &str) -> &str {
    s.trim_matches(|c: char| c.is_whitespace() || ('\u{1c}'..='\u{1f}').contains(&c))
}

/// `str(m.get("content", "")).strip()` of one message.
fn content_of(m: &Value) -> R<String> {
    let content = items_of(m)
        .unwrap_or_default()
        .into_iter()
        .find(|(k, _)| is(k, "content"))
        .map_or_else(|| json!(""), |(_, v)| v);
    Ok(py_strip(&py_str(&content)?).to_owned())
}

/// `text[:n]` in code points, a negative `n` counted from the end.
fn head(text: &str, n: i64) -> String {
    let count = i64::try_from(text.chars().count()).unwrap_or(i64::MAX);
    let n = if n < 0 {
        (count + n).max(0)
    } else {
        n.min(count)
    };
    text.chars().take(usize::try_from(n).unwrap_or(0)).collect()
}

/// `geometry_hold.purpose_from(messages)`: everything the user has said, the analysis line last.
fn purpose_from(messages: &Value) -> R<String> {
    let listed = if truthy(messages) {
        ground_plane_rs::port::iterate(messages)?
    } else {
        Vec::new()
    };
    let mut said = Vec::new();
    for m in &listed {
        if !equal(&get(m, "role")?, &json!("user")) {
            continue;
        }
        let text = content_of(m)?;
        if !text.is_empty() {
            said.push(text);
        }
    }
    let said = said.join("\n");
    let line = purpose_map_rs::port::set_analysis_line(messages.clone(), false)?;
    if line.is_empty() {
        return Ok(head(&said, 2000));
    }
    let room = 2000 - i64::try_from(line.chars().count()).unwrap_or(i64::MAX) - 1;
    Ok(format!("{}\n{line}", head(&said, room)))
}

/// `naming_purpose` over values whose lone surrogates are carried (`carry::unlone`).
fn naming(messages: &Value, requested: &Value, opus: bool) -> R<String> {
    if opus {
        return purpose_map_rs::port::set_analysis_line(messages.clone(), true);
    }
    let given = if truthy(requested) {
        get(requested, "purpose_text")?
    } else {
        Value::Null
    };
    if truthy(&given) {
        return py_str(&given);
    }
    purpose_from(messages)
}

/// Port of `naming_purpose` (`src/meshpipeline/application/check_retry.py:37`): the words, a str (`$codepoints` when
/// they hold half of a surrogate pair).
pub fn naming_purpose(
    messages: serde_json::Value,
    requested: serde_json::Value,
    opus: bool,
) -> Result<serde_json::Value, String> {
    let _call = carry::call();
    let got = carry::unlone(messages)
        .and_then(|m| Ok((m, carry::unlone(requested)?)))
        .and_then(|(m, q)| naming(&m, &q, opus));
    carry::answer(got.map(Value::String))
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn a_slice_counts_code_points_and_a_negative_end_from_the_back() {
        assert_eq!(head("Wärme", 2), "Wä");
        assert_eq!(head("abcdef", -2), "abcd");
        assert_eq!(head("ab", -5), "");
        assert_eq!(head("ab", 9), "ab");
    }

    #[test]
    fn strip_takes_python_whitespace_and_the_separators() {
        assert_eq!(py_strip("\u{2003} x \u{1c}\n"), "x");
        assert_eq!(py_strip("\u{200b}x"), "\u{200b}x");
    }
}
