//! The Rust port of `src/meshpipeline/contracts/one_click.py` (INT-tmp45/46): the one plain sentence and the one
//! click that settle a stop, and the send text a message is. Python's `str()`, `split()`, `upper()` and `lower()` as
//! CPython 3.12 (Unicode 15.0) applies them.

#![forbid(unsafe_code)]

use serde_json::{Map, Value, json};
use unicode_general_category::{GeneralCategory, get_general_category};
use vocabulary_rs::port::{marker, str_or_empty};

const RULE: &str = "INT-tmp45";
const REMARK_SEND: &str = "mark the openings again";
const SENDS: [&str; 1] = [REMARK_SEND];
const WAY_KEY: &str = "way_forward";

/// Letters Unicode 15.0 had with no uppercase, which later versions (Rust's tables) gave one: ɤ, ƛ, ꟓ, ꟕ.
const UPPERCASED_AFTER_15: [char; 4] = ['\u{264}', '\u{19B}', '\u{A7D3}', '\u{A7D5}'];

/// `str.split()` joined by one space: runs of Python whitespace (`str.isspace`) as single spaces, none at the ends.
fn one_line_str(s: &str) -> String {
    s.split(|c: char| c.is_whitespace() || ('\u{1C}'..='\u{1F}').contains(&c))
        .filter(|w| !w.is_empty())
        .collect::<Vec<_>>()
        .join(" ")
}

/// `_one_line`: `" ".join(str(text or "").split())`.
fn one_line(v: &Value) -> Result<String, String> {
    Ok(one_line_str(&str_or_empty(v)?))
}

/// `s[:1].upper() + s[1:]`: the first letter's full uppercase as Unicode 15.0 has it.
fn capital(s: &str) -> String {
    let mut chars = s.chars();
    let Some(c) = chars.next() else {
        return String::new();
    };
    let keep =
        get_general_category(c) == GeneralCategory::Unassigned || UPPERCASED_AFTER_15.contains(&c);
    let first: String = if keep {
        c.to_string()
    } else {
        c.to_uppercase().collect()
    };
    first + chars.as_str()
}

fn click_of(said: &str) -> Value {
    json!({ "label": capital(said), "send": said })
}

/// Port of `click`: {"label", "send"}, the label the send text with its first letter a capital.
pub fn click(send: String) -> Result<Value, String> {
    Ok(click_of(&one_line_str(&send)))
}

/// Port of `sentence`: '<Before>, reply "<send>" <after>.' or 'Reply "<send>" <after>.'
pub fn sentence(after: String, send: Option<String>, before: String) -> Result<String, String> {
    let said = one_line_str(send.as_deref().unwrap_or(REMARK_SEND));
    let tail_line = one_line_str(&after);
    let tail = tail_line.trim_end_matches('.');
    let lead_line = one_line_str(&before);
    let lead = lead_line.trim_end_matches([',', '.', ' ']);
    let head = if lead.is_empty() {
        format!("Reply \"{said}\"")
    } else {
        format!("{}, reply \"{said}\"", capital(lead))
    };
    Ok(if tail.is_empty() {
        format!("{head}.")
    } else {
        format!("{head} {tail}.")
    })
}

/// Port of `way`: {"words": its one sentence, "choices": [its click], "rule"}.
pub fn way(after: String, send: Option<String>, before: String) -> Result<Value, String> {
    let words = sentence(after, send.clone(), before)?;
    let said = one_line_str(send.as_deref().unwrap_or(REMARK_SEND));
    Ok(json!({ "words": words, "choices": [click_of(&said)], "rule": RULE }))
}

fn type_name(v: &Value) -> &'static str {
    match v {
        Value::Null => "NoneType",
        Value::Bool(_) => "bool",
        Value::Number(n) if n.is_f64() => "float",
        Value::Number(_) => "int",
        Value::String(_) => "str",
        Value::Array(_) => "list",
        Value::Object(m) => match marker(m).map(|(k, _)| k) {
            Some("$num" | "$float") => "float",
            Some("$int") => "int",
            Some("$tuple") => "tuple",
            Some("$set") => "set",
            Some("$bytes") => "bytes",
            _ => "dict",
        },
    }
}

/// A `Mapping`: a plain dict as the bindings send one.
fn mapping(v: &Value) -> Option<&Map<String, Value>> {
    let m = v.as_object()?;
    match marker(m) {
        Some(("$object", inner)) => inner.as_object(),
        Some(_) => None,
        None => Some(m),
    }
}

/// Port of `way_of`: the way a record carries (under WAY_KEY, or the record itself), checked: one sentence and one
/// click whose send text is answered.
pub fn way_of(record: Value) -> Result<Option<Value>, String> {
    let Some(rec) = mapping(&record) else {
        return Ok(None);
    };
    let got = rec.get(WAY_KEY).and_then(mapping).unwrap_or(rec);
    let get = |k: &str| got.get(k).cloned().unwrap_or(Value::Null);
    let words = one_line(&get("words"))?;
    let choices_v = get("choices");
    // `got.get("choices") or ()`, iterated: a list or tuple by its items, a str by its characters, a dict by its keys
    let items: Vec<Value> = if str_or_empty(&choices_v)?.is_empty() {
        Vec::new()
    } else {
        match &choices_v {
            Value::Array(a) => a.clone(),
            Value::Object(m) if type_name(&choices_v) == "tuple" => {
                m["$tuple"].as_array().cloned().unwrap_or_default()
            }
            _ if let Some(m) = mapping(&choices_v) => m.keys().map(|k| json!(k)).collect(),
            // its keys, of which none is a dict
            Value::Object(m) if m.contains_key("$dict") => Vec::new(),
            Value::String(s) => s.chars().map(|c| json!(c.to_string())).collect(),
            other => {
                return Err(format!(
                    "TypeError: '{}' object is not iterable",
                    type_name(other)
                ));
            }
        }
    };
    let choices: Vec<&Map<String, Value>> = items.iter().filter_map(mapping).collect();
    if words.is_empty() || choices.len() != 1 {
        return Ok(None);
    }
    let send = one_line(choices[0].get("send").unwrap_or(&Value::Null))?;
    if !SENDS.contains(&send.as_str()) || !words.contains(&format!("\"{send}\"")) {
        return Ok(None);
    }
    let rule = str_or_empty(&get("rule"))?;
    Ok(Some(
        json!({ "words": words, "choices": [click_of(&send)], "rule": if rule.is_empty() { RULE.to_owned() } else { rule } }),
    ))
}

/// Port of `offer_of`: the engine ladder's one offer for a way, its text the way's sentence.
pub fn offer_of(record: Value, optional: bool) -> Result<Option<Value>, String> {
    let Some(w) = way_of(record)? else {
        return Ok(None);
    };
    let mut offer = json!({ "kind": "way_forward", "engine": "", "same_contract": false, "changes": [],
                            "reply": w["choices"][0]["send"], "text": w["words"], "rule": RULE });
    if optional {
        offer["optional"] = json!(true);
    }
    Ok(Some(offer))
}

/// Port of `answered_send`: the send text a message is (case, spacing and a closing stop or bang aside), else "".
pub fn answered_send(text: String) -> Result<String, String> {
    let lowered = one_line_str(&text).to_lowercase();
    let said = lowered
        .trim_end_matches(['.', '!'])
        .trim_matches(|c: char| c.is_whitespace() || ('\u{1C}'..='\u{1F}').contains(&c));
    Ok(if SENDS.contains(&said) {
        said.to_owned()
    } else {
        String::new()
    })
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn a_way_and_its_click() {
        let w = way(
            "to try again".into(),
            None,
            "when the holes are marked".into(),
        )
        .unwrap();
        assert_eq!(
            w["words"],
            "When the holes are marked, reply \"mark the openings again\" to try again."
        );
        assert_eq!(w["choices"][0]["label"], "Mark the openings again");
        assert_eq!(
            way_of(json!({ "way_forward": w.clone() })).unwrap(),
            Some(w)
        );
        assert_eq!(
            answered_send("  Mar\u{212A} the  openings again!! ".into()).unwrap(),
            REMARK_SEND
        );
        assert_eq!(click("\u{df}x".into()).unwrap()["label"], "SSx");
    }
}
