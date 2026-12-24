//! The Rust port of `src/meshpipeline/application/route_set_rules.py`: what the API does for a route Opus set once the
//! turn's reply is collected - the one turn nobody typed that may follow (its words, whether it is due), what
//! `message.keep_route_set` writes on the locked session's columns, and what the reply's poll says of it. Values travel
//! through `turn_rs::port::carry` (a lone surrogate in a note's words or a message), and the ports this one calls are
//! given them back as the bindings send them.

#![forbid(unsafe_code)]

use serde_json::{Value, json};
use turn_rs::port::carry::{answer, call, relone, unlone};
use turn_rs::port::dicts::{dict_value, items_of, iterate, py_type};
use turn_rs::port::{at, equal, is_mapping, str_or_empty};
use vocabulary_rs::port::truthy;

type R<T> = Result<T, String>;

/// the turn nobody typed when a turn set the route and ended with no plan on the card and no question asked
pub const FOLLOW_KIND: &str = "route set";
pub const FOLLOW_TEXT: &str = "[Nobody typed this. The part is meshed for this now, from the user's words: {what}. No plan is on the card yet. If they asked for a mesh, make the plan now and show it. Otherwise answer anything still open in one short line, or ask what is missing. Repeat nothing they were told.]";

/// `plan_record.WHAT`: each analysis in plain words.
const WHAT: [(&str, &str); 4] = [
    ("fea", "an FEA solid (structural)"),
    ("external_cfd", "CFD, the flow around the part"),
    ("internal_cfd", "CFD, the flow through the part"),
    ("cfd", "CFD, through or around not said yet"),
];

/// `purpose_map.TWO_D` and `DIMENSIONALITY_SET`.
const TWO_D: &str = "2D";
const DIMENSIONALITY_SET: &str = "dimensionality_set";

/// `row.get(key, default)`: the default only for a key that is not there; Python's AttributeError for what is no
/// mapping.
fn get_or(row: &Value, key: &str, default: Value) -> R<Value> {
    at(row, key)?;
    let held = items_of(row).and_then(|items| {
        items
            .into_iter()
            .find(|(k, _)| k.as_str() == Some(key))
            .map(|(_, v)| v)
    });
    Ok(held.unwrap_or(default))
}

/// `not row.get("opus", True)`: the note says Opus does not mesh the part.
fn handed_over(row: &Value) -> R<bool> {
    Ok(!truthy(&get_or(row, "opus", json!(true))?))
}

/// `str(row.get(key) or "")`.
fn text(row: &Value, key: &str) -> R<String> {
    str_or_empty(&at(row, key)?)
}

fn follow_text_of(row: &Value) -> R<String> {
    if handed_over(row)? {
        return Ok(String::new());
    }
    let analysis = text(row, "analysis")?;
    let what = WHAT
        .iter()
        .find(|(k, _)| *k == analysis)
        .map_or("the route you set", |(_, w)| w);
    Ok(FOLLOW_TEXT.replacen("{what}", what, 1))
}

/// Port of `follow_text` (`src/meshpipeline/application/route_set_rules.py:24`).
pub fn follow_text(row: Value) -> Result<String, String> {
    let _call = call();
    let got = unlone(row).and_then(|r| follow_text_of(&r).map(Value::String));
    match answer(got)? {
        Value::String(s) => Ok(s),
        other => Err(format!("SystemError: follow_text answered {other}")),
    }
}

/// Port of `follow_due` (`src/meshpipeline/application/route_set_rules.py:31`).
pub fn follow_due(row: Value, slot: Option<Value>, asked: bool) -> Result<bool, String> {
    let _call = call();
    let due = |row: Value, slot: Value| -> R<bool> {
        // `(slot or {})`
        let slot = if truthy(&slot) { slot } else { json!({}) };
        if follow_text_of(&row)?.is_empty()
            || text(&row, "analysis")? == "cfd"
            || truthy(&at(&slot, "answered_unread")?)
        {
            return Ok(false);
        }
        Ok(!engineer_state_rs::port::has_card(relone(slot))? && !asked)
    };
    let got = unlone(row)
        .and_then(|r| Ok((r, unlone(slot.unwrap_or_default())?)))
        .and_then(|(r, s)| due(r, s).map(Value::Bool));
    Ok(answer(got)? == Value::Bool(true))
}

/// Port of `route_kept` (`src/meshpipeline/application/route_set_rules.py:42`).
pub fn route_kept(
    row: Value,
    messages: Value,
    dimensionality: Value,
    job_id: Value,
) -> Result<Value, String> {
    let _call = call();
    let kept = |row: Value, messages: Value, dimensionality: Value| -> R<Value> {
        if handed_over(&row)? {
            let dim = text(&row, "dimensionality")?;
            let marked = purpose_map_rs::port::with_route_set(
                messages,
                text(&row, "analysis")?,
                false,
                dim.clone(),
            )?;
            let two_d = if dim.to_uppercase() == TWO_D {
                json!(TWO_D)
            } else {
                Value::Null
            };
            return Ok(dict_value(vec![
                (json!("messages"), Value::Array(marked)),
                (json!("dimensionality"), two_d),
                (json!("bookkeeping"), json!(false)),
            ]));
        }
        // `str(dimensionality or "").upper() == TWO_D and any(...)`: the messages are iterated only then
        let mut taken_back = false;
        if str_or_empty(&dimensionality)?.to_uppercase() == TWO_D {
            let all = iterate(&messages).ok_or_else(|| {
                format!("TypeError: '{}' object is not iterable", py_type(&messages))
            })?;
            for m in &all {
                if is_mapping(m) && equal(&at(m, DIMENSIONALITY_SET)?, &json!(TWO_D)) {
                    taken_back = true;
                    break;
                }
            }
        }
        let taken_back = if taken_back { json!("") } else { Value::Null };
        Ok(dict_value(vec![
            (json!("messages"), Value::Null),
            (json!("dimensionality"), taken_back),
            (json!("bookkeeping"), json!(!truthy(&job_id))),
        ]))
    };
    let got = unlone(row).and_then(|r| kept(r, unlone(messages)?, unlone(dimensionality)?));
    answer(got)
}

/// Port of `route_answer` (`src/meshpipeline/application/route_set_rules.py:59`).
pub fn route_answer(row: Value) -> Result<Value, String> {
    let _call = call();
    let said = |row: Value| -> R<Value> {
        let was = at(&row, "was")?;
        if truthy(&was) && !equal(&was, &at(&row, "analysis")?) {
            return Ok(dict_value(vec![(json!("restage"), json!(true))]));
        }
        Ok(dict_value(Vec::new()))
    };
    answer(unlone(row).and_then(said))
}
