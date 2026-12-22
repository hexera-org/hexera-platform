//! The Rust port of `src/meshpipeline/contracts/chat_push_payloads.py`: the chat push's payloads - a reply's status
//! line, its live text so far (tool and code names written out) and a workspace event - as the page's socket reads them.
//! Values cross as the bindings carry them; a lone surrogate (a text cut mid-emoji) travels with turn-rs's `carry`.

#![forbid(unsafe_code)]

use std::sync::OnceLock;

use engine_text_rs::port::{compile, sub, translate, without_tool_names};
use fancy_regex::Regex;
use serde_json::{Map, Value, json};
use turn_rs::port::dicts::{items_of, py_type};
use turn_rs::port::{carry, number, py_str};
use vocabulary_rs::port::truthy;

/// The states a payload may carry (one turn per message, in order).
pub const THINKING: &str = "thinking";
pub const DONE: &str = "done";
pub const FAILED: &str = "failed";
pub const LIVE: &str = "live";
pub const RETRYING: &str = "retrying";
pub const STOPPED: &str = "stopped";
/// The workspace's pushes (contract workspace-v1 8.7), sent with `publish_event`.
pub const VIEW: &str = "view";
pub const CARD: &str = "card";
pub const STUDY: &str = "study";
pub const WORKER: &str = "worker";
/// The part's one live card has changed: the page reads it again.
pub const LIVE_CARD: &str = "live_card";
pub const EVENT_FIELDS: [&str; 6] = ["show", CARD, STUDY, WORKER, "study_id", LIVE_CARD];
/// The fields a live payload may carry, and the most text one carries.
pub const LIVE_FIELDS: [&str; 4] = ["text", "plan", "lines", "thought_s"];
pub const LIVE_TEXT_CHARS: usize = 8000;
/// The fields of a payload that are neither live nor an event's.
const OWN_FIELDS: [&str; 4] = ["key", "status", "doing", "unasked"];

/// `f in FIELDS`: every field a pushed payload may have (the page's socket forwards nothing else).
fn is_field(f: &str) -> bool {
    OWN_FIELDS.contains(&f) || LIVE_FIELDS.contains(&f) || EVENT_FIELDS.contains(&f)
}

/// `s[:n]`.
fn first(s: &str, n: usize) -> String {
    s.chars().take(n).collect()
}

/// `_CODE_NAME`: a code name in running text (`set_size`, `look_views`).
fn code_name() -> &'static Regex {
    static R: OnceLock<Regex> = OnceLock::new();
    R.get_or_init(|| compile(&translate(r"\b([a-z]+(?:_[a-z0-9]+)+)\b", false)))
}

/// `_plain`: tool names and code names written as words.
fn plain(text: &str) -> Result<String, String> {
    let named = without_tool_names(text.to_owned())?;
    Ok(sub(code_name(), &named, |c| {
        c.get(1).map_or("", |m| m.as_str()).replace('_', " ")
    }))
}

/// `round(x, 1)`: the correctly rounded tenth, a tie to the even one.
fn round1(x: f64) -> f64 {
    if x.is_finite() {
        format!("{x:.1}").parse().unwrap_or(x)
    } else {
        x
    }
}

/// A float as the bindings carry it (what JSON cannot hold as a `$num`).
fn float_value(x: f64) -> Value {
    match x {
        _ if x.is_nan() => json!({"$num": "NaN"}),
        _ if x.is_infinite() => json!({"$num": if x > 0.0 { "Infinity" } else { "-Infinity" }}),
        _ if x == 0.0 && x.is_sign_negative() => json!({"$num": "-0"}),
        _ => json!(x),
    }
}

fn no_attribute(v: &Value, name: &str) -> String {
    format!(
        "AttributeError: '{}' object has no attribute '{name}'",
        py_type(v)
    )
}

// ------------------------------------------------------------------------------------------------
// the exports

/// Port of `payload`: `{key, status, doing?, unasked?}` (`doing` defaults to `""`).
pub fn payload(
    key: Value,
    status: Value,
    doing: Option<Value>,
    unasked: bool,
) -> Result<Value, String> {
    let _call = carry::call();
    let got = (|| {
        let mut out = Map::new();
        out.insert("key".into(), json!(py_str(&carry::unlone(key)?)?));
        out.insert("status".into(), carry::unlone(status)?);
        let doing = carry::unlone(doing.unwrap_or_else(|| json!("")))?;
        if truthy(&doing) {
            out.insert("doing".into(), json!(first(&py_str(&doing)?, 120)));
        }
        if unasked {
            out.insert("unasked".into(), json!(true));
        }
        Ok(Value::Object(out))
    })();
    carry::answer(got)
}

/// Port of `live_payload`: `{key, status: live, text, plan, lines, thought_s}`, tool and code names written out.
pub fn live_payload(key: Value, live: Value) -> Result<Value, String> {
    let _call = carry::call();
    let got = (|| {
        let mut out = Map::new();
        out.insert("key".into(), json!(py_str(&carry::unlone(key)?)?));
        out.insert("status".into(), json!(LIVE));
        let live = carry::unlone(live)?;
        let items = items_of(&live).ok_or_else(|| no_attribute(&live, "get"))?;
        let get = |f: &str| {
            let found = items.iter().find(|(k, _)| k.as_str() == Some(f));
            found.map_or(Value::Null, |(_, v)| v.clone())
        };
        for f in &LIVE_FIELDS[..2] {
            if let Value::String(s) = get(f)
                && !s.is_empty()
            {
                out.insert((*f).into(), json!(first(&plain(&s)?, LIVE_TEXT_CHARS)));
            }
        }
        if let Value::Array(lines) = get(LIVE_FIELDS[2]) {
            let last = &lines[lines.len().saturating_sub(12)..];
            let shown: Result<Vec<String>, String> = last
                .iter()
                .map(|x| Ok(first(&plain(&py_str(x)?)?, 200)))
                .collect();
            out.insert(LIVE_FIELDS[2].into(), json!(shown?));
        }
        let thought = get(LIVE_FIELDS[3]);
        if matches!(py_type(&thought), "int" | "float" | "bool") {
            out.insert(
                LIVE_FIELDS[3].into(),
                float_value(round1(number(&thought)?)),
            );
        }
        Ok(Value::Object(out))
    })();
    carry::answer(got)
}

/// Port of `event_payload`: `{"status": status, **body}`, or None when a field is one the page's socket does not
/// forward (or is `status` itself).
pub fn event_payload(status: Value, body: Value) -> Result<Option<Value>, String> {
    let _call = carry::call();
    let got = (|| {
        let mut out = Map::new();
        out.insert("status".into(), json!(py_str(&carry::unlone(status)?)?));
        if truthy(&body) {
            for (f, v) in items_of(&body).ok_or_else(|| no_attribute(&body, "items"))? {
                match f.as_str() {
                    Some(f) if is_field(f) && f != "status" => out.insert(f.into(), v),
                    _ => return Ok(Value::Null),
                };
            }
        }
        Ok(Value::Object(out))
    })();
    carry::answer(got).map(|v| Some(v).filter(|v| !v.is_null()))
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn code_names_are_written_as_words() {
        let got = live_payload(json!("m"), json!({"text": "ran set_size then look_views"}));
        assert_eq!(got.unwrap()["text"], json!("ran set size then look views"));
    }

    #[test]
    fn a_tenth_rounds_as_python_rounds() {
        assert_eq!(round1(0.25), 0.2);
        assert_eq!(round1(0.35), 0.3);
        assert_eq!(round1(41.26), 41.3);
    }

    #[test]
    fn an_unforwarded_field_drops_the_event() {
        assert_eq!(event_payload(json!("view"), json!({"evil": 1})), Ok(None));
        assert_eq!(
            event_payload(json!("view"), json!({"status": "x"})),
            Ok(None)
        );
        let got = event_payload(json!(3), json!({"show": "views"})).unwrap();
        assert_eq!(got, Some(json!({"status": "3", "show": "views"})));
    }

    #[test]
    fn a_body_that_is_no_dict_raises() {
        let got = event_payload(json!("view"), json!([1]));
        assert_eq!(
            got,
            Err("AttributeError: 'list' object has no attribute 'items'".into())
        );
        assert_eq!(
            event_payload(json!("view"), json!([])),
            Ok(Some(json!({"status": "view"})))
        );
    }
}
