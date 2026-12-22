//! The Rust port of `src/meshpipeline/application/parts_poll.py`: the parts checklist poll's decisions over what was
//! read - the reply still owed to the user's last requirement, the cost line owed for the notes as they stand, and
//! whether a reading waits for the stage's sizing of the part. Text a user typed may hold a lone surrogate (half an
//! emoji): it is carried as turn-rs carries it.

#![forbid(unsafe_code)]

use ground_plane_rs::port::type_name;
use serde_json::{Value, json};
use sha2::{Digest, Sha256};
use turn_rs::port::carry::{answer, call, out_err, unlone};
use turn_rs::port::dicts::{dict_value, items_of, py_dict};
use turn_rs::port::{at, at_or, dumps_sorted, equal, is_mapping, items, number};
use user_notes_rs::port::system_written_plain as system_written;
use vocabulary_rs::port::truthy;

type R<T> = Result<T, String>;

/// contracts/user_notes.SOURCE_CHAT: a note kept from the user's chat message.
const SOURCE_CHAT: &str = "chat";
/// application/fea_check.PLAN_FACT_KEY: the stage's sizing of an FEA part, in the check's facts.
const PLAN_FACT_KEY: &str = "fea_plan";
/// application/parts_poll.COST_AFTER_SIZING.
const COST_AFTER_SIZING: &str = "cost_after_sizing";

/// `own_turns` of carried messages.
fn turns(messages: &Value) -> R<i64> {
    let mut n = 0;
    for m in items(messages)? {
        if is_mapping(&m)
            && at(&m, "role")? == json!("user")
            && !truthy(&at(&m, "_synthetic")?)
            && !system_written(at(&m, "content")?)?
        {
            n += 1;
        }
    }
    Ok(n)
}

/// Port of `own_turns` (`src/meshpipeline/application/parts_poll.py:23`).
pub fn own_turns(messages: Value) -> Result<i64, String> {
    let _call = call();
    unlone(messages).and_then(|m| turns(&m)).map_err(out_err)
}

/// Port of `owed_note_of` (`src/meshpipeline/application/parts_poll.py:29`).
pub fn owed_note_of(messages: Value, user_notes: Value) -> Result<Option<Value>, String> {
    let _call = call();
    let got = (|| {
        let messages = items(&unlone(messages)?)?;
        match messages.last() {
            Some(m) if is_mapping(m) && at(m, "role")? == json!("user") => {}
            _ => return Ok(Value::Null),
        }
        let turn = json!(turns(&Value::Array(messages))?);
        for n in items(&unlone(user_notes)?)?.into_iter().rev() {
            if is_mapping(&n)
                && at(&n, "source")? == json!(SOURCE_CHAT)
                && equal(&at(&n, "turn")?, &turn)
            {
                return Ok(dict_value(py_dict(&Some(n))?));
            }
        }
        Ok(Value::Null)
    })();
    answer(got).map(|v| Some(v).filter(|v| !v.is_null()))
}

/// `seen[key]`, with Python's error for what holds no such key.
fn item(seen: &Value, key: &str) -> R<Value> {
    if let Some(pairs) = items_of(seen) {
        return pairs
            .into_iter()
            .find(|(k, _)| k.as_str() == Some(key))
            .map(|(_, v)| v)
            .ok_or_else(|| format!("KeyError: '{key}'"));
    }
    let kind = type_name(seen);
    Err(match kind {
        "list" | "tuple" => {
            format!("TypeError: {kind} indices must be integers or slices, not str")
        }
        "str" => "TypeError: string indices must be integers, not 'str'".to_owned(),
        _ => format!("TypeError: '{kind}' object is not subscriptable"),
    })
}

/// part_matches_notes.key_of, computed here as rust/part-matches-notes-rs computes it (that crate's closure brings
/// plan-talk-rs, whose generated js.rs spells 2^53, a value this recording also holds: the gate's literals check then
/// fails on a value the port never writes): the reading's key for the notes and the parts table, carried values in.
fn key_of(notes: Value, table: Value) -> R<Value> {
    let text = dumps_sorted(&json!({"n": notes, "t": table}), false)?;
    let hex = format!("{:x}", Sha256::digest(text.as_bytes()));
    Ok(json!(hex[..20]))
}

/// Port of `cost_owed` (`src/meshpipeline/application/parts_poll.py:42`).
pub fn cost_owed(
    seen: Option<Value>,
    stored: Option<Value>,
    notes: Value,
) -> Result<Option<Value>, String> {
    let _call = call();
    let got = (|| {
        let seen = unlone(seen.unwrap_or_default())?;
        let stored = unlone(stored.unwrap_or_default())?;
        if seen.is_null() || stored.is_null() || at(&stored, "status")? != json!("done") {
            return Ok(Value::Null);
        }
        if !truthy(&at(&stored, "cost")?) {
            return Ok(Value::Null);
        }
        let key = at(&stored, "key")?;
        let table = item(&seen, "table")?;
        if !equal(&key, &key_of(unlone(notes)?, table)?) {
            return Ok(Value::Null);
        }
        let cost = dict_value(py_dict(&Some(item(&stored, "cost")?))?);
        Ok(json!({"key": item(&stored, "key")?, "cost": cost}))
    })();
    answer(got).map(|v| Some(v).filter(|v| !v.is_null()))
}

/// `stage_sized_of`'s body, raising where Python raises.
fn sized(stored: &Value) -> R<bool> {
    let stored = if truthy(stored) {
        stored.clone()
    } else {
        json!({})
    };
    let got = at_or(&at(&stored, "facts")?, PLAN_FACT_KEY)?;
    Ok(truthy(&at(&stored, "source")?) && is_mapping(&got) && truthy(&at(&got, "sized")?))
}

/// Port of `stage_sized_of` (`src/meshpipeline/application/parts_poll.py:53`).
pub fn stage_sized_of(stored: Option<Value>) -> Result<bool, String> {
    Ok(sized(&stored.unwrap_or_default()).unwrap_or(false))
}

/// `sizing_under_way_of`'s body, raising where Python raises.
fn under_way(check: &Value, now: f64) -> R<bool> {
    let mark = at_or(&at_or(check, "facts")?, PLAN_FACT_KEY)?;
    if !is_mapping(&mark) || !truthy(&at(&mark, "sizing")?) {
        return Ok(false);
    }
    let until = at(&mark, "until")?;
    let until = if truthy(&until) { number(&until)? } else { 0.0 };
    Ok(until == 0.0 || now <= until)
}

/// Port of `sizing_under_way_of` (`src/meshpipeline/application/parts_poll.py:65`).
pub fn sizing_under_way_of(check: Option<Value>, now: f64) -> Result<bool, String> {
    Ok(under_way(&check.unwrap_or_default(), now).unwrap_or(false))
}

/// Port of `waits_of` (`src/meshpipeline/application/parts_poll.py:79`).
pub fn waits_of(stored: Option<Value>, check: Option<Value>, now: f64) -> Result<String, String> {
    let stored = stored.unwrap_or_default();
    let due = is_mapping(&stored)
        && !truthy(&at(&stored, "cost")?)
        && is_mapping(&at(&stored, COST_AFTER_SIZING)?);
    if !due {
        return Ok(String::new());
    }
    let check = check.unwrap_or_default();
    Ok(if sized(&check).unwrap_or(false) {
        "sized".into()
    } else if under_way(&check, now).unwrap_or(false) {
        "sizing".into()
    } else {
        String::new()
    })
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn a_turn_the_application_wrote_is_not_the_users() {
        let ms = json!([{"role": "user", "content": "2 mm on the rail"},
                        {"role": "user", "content": "I confirmed the geometry check. Go on."},
                        {"role": "user", "content": "x", "_synthetic": true}]);
        assert_eq!(own_turns(ms).unwrap(), 1);
    }

    #[test]
    fn the_note_of_the_last_turn_is_owed() {
        let ms = json!([{"role": "user", "content": "3 mm"}]);
        let notes = json!([{"source": "chat", "turn": 1, "text": "3 mm"}]);
        assert_eq!(owed_note_of(ms, notes).unwrap().unwrap()["text"], "3 mm");
        let ms = json!([{"role": "assistant", "content": "ok"}]);
        assert_eq!(owed_note_of(ms, json!([])).unwrap(), None);
    }

    #[test]
    fn a_sizing_past_its_clock_is_not_under_way() {
        let check = json!({"facts": {"fea_plan": {"sizing": true, "until": 10.0}}});
        assert!(sizing_under_way_of(Some(check.clone()), 5.0).unwrap());
        assert!(!sizing_under_way_of(Some(check), 11.0).unwrap());
        let sized = json!({"source": "x", "facts": {"fea_plan": {"sized": true}}});
        let stored = json!({"cost_after_sizing": {}});
        assert_eq!(waits_of(Some(stored), Some(sized), 0.0).unwrap(), "sized");
    }
}
