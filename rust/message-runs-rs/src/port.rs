//! The Rust port of `src/meshpipeline/agents/intake/message_runs.py`: the runs and the plan one chat message sees, as
//! values - the runs the conversation marks, an ended run as the intake turn is told it, whether a plan is the older
//! intake's submission, the line said while a run goes, and whether the user typed a requirement once the plan stood.

#![forbid(unsafe_code)]

use ground_plane_rs::port::type_name;
use num_bigint::BigInt;
use serde_json::{Map, Value, json};
use turn_rs::port::dicts::{dict_value, items_of, marker};
use turn_rs::port::{at, at_or, is_mapping, items, lone, py_int, py_str};
use user_notes_rs::port::{own_notes_plain as own_notes, system_written_plain as system_written};
use vocabulary_rs::port::truthy;

/// `REOPEN_WHILE_RUNNING`.
const REOPEN_WHILE_RUNNING: &str = concat!(
    "A run of this part is going, so the part check cannot open again until that run ends or is ",
    "stopped."
);
/// `engines/fea_engineer.NEXT_STEP` (not ported yet).
const NEXT_STEP: &str = "Opus reads your next message here and puts its plan on the part's card; the card's Proceed builds it."; // recorded-literal: fea_engineer.NEXT_STEP, a constant the original imports from an unported module
/// `agents/intake/approval.ENGINEER_REQUEST` (approval-rs keeps it private, and its closure is full).
const ENGINEER_REQUEST: &str = "The mesh the AI mesh engineer planned with the user in the chat, as on the card the user pressed Proceed on. The engineer builds that plan from its own record of the conversation."; // recorded-literal: approval.ENGINEER_REQUEST, a constant the original imports
const SOURCE_CHAT: &str = "chat";
const SOURCE_CONSOLE: &str = "console";

/// A lone surrogate (a message cut mid-emoji) travels inside the port as U+10F800+k, as card-form-edit-rs carries it.
const LONE: u32 = 0x10F800;
const SURROGATE: u32 = 0xD800;

/// A value from the bindings with its lone-surrogate strs (`$utf16`, `$codepoints`) carried; a str holding a character
/// of the carrying range itself is refused, since the port could not tell the two apart.
fn unlone(v: Value) -> Result<Value, String> {
    let own = |s: String| match s.chars().any(|c| u32::from(c) >= LONE) {
        true => {
            Err("ValueError: a str holding U+10F800..U+10FFFF is not read by this port".to_owned())
        }
        false => Ok(s),
    };
    if let Some(points) = lone(&v) {
        let carry = |p: u32| match p {
            SURROGATE..=0xDFFF => char::from_u32(p - SURROGATE + LONE),
            _ => char::from_u32(p),
        };
        let carried: Option<String> = points.into_iter().map(carry).collect();
        return carried
            .map(Value::String)
            .ok_or_else(|| "ValueError: not a code point".to_owned());
    }
    if let Some(pairs) = items_of(&v).filter(|_| marker(&v).is_some_and(|(k, _)| k == "$dict")) {
        let pairs: Result<Vec<_>, String> = pairs
            .into_iter()
            .map(|(k, x)| Ok((unlone(k)?, unlone(x)?)))
            .collect();
        return Ok(dict_value(pairs?));
    }
    Ok(match v {
        Value::String(s) => Value::String(own(s)?),
        Value::Array(a) => Value::Array(a.into_iter().map(unlone).collect::<Result<_, _>>()?),
        Value::Object(m) => Value::Object(
            m.into_iter()
                .map(|(k, x)| Ok((own(k)?, unlone(x)?)))
                .collect::<Result<_, String>>()?,
        ),
        other => other,
    })
}

/// A str for the bindings: a carried lone surrogate back as Python's own (`$codepoints`).
fn lone_text(s: String) -> Value {
    if !s.chars().any(|c| u32::from(c) >= LONE) {
        return Value::String(s);
    }
    let point = |c: char| match u32::from(c) {
        n if n >= LONE => n - LONE + SURROGATE,
        n => n,
    };
    json!({ "$codepoints": s.chars().map(point).collect::<Vec<u32>>() })
}

/// Port of `previous_run_state`: `PreviousRun.as_state` over the run's fields.
pub fn previous_run_state(
    job_id: Value,
    status: Option<Value>,
    outcome: Option<Value>,
    cells: Option<Value>,
    engine: Option<Value>,
    purpose: Option<Value>,
    earlier_job_id: Option<Value>,
) -> Result<Value, String> {
    // a text field left out is its default, ""
    let text = |v: Option<Value>| v.unwrap_or_else(|| json!(""));
    let mut out = Map::new();
    out.insert("job_id".to_owned(), job_id);
    out.insert("status".to_owned(), text(status));
    out.insert("outcome".to_owned(), text(outcome));
    let rest = [
        ("cells", cells.unwrap_or_default()),
        ("engine", text(engine)),
        ("purpose", text(purpose)),
        ("earlier_job_id", text(earlier_job_id)),
    ];
    for (key, value) in rest {
        if truthy(&value) {
            out.insert(key.to_owned(), value);
        }
    }
    Ok(Value::Object(out))
}

/// Port of `marked_runs`: the run ids the conversation's messages carry, once each, in order.
pub fn marked_runs(messages: Value) -> Result<Vec<Value>, String> {
    let mut out: Vec<String> = Vec::new();
    for m in items(&unlone(messages)?)? {
        let raw = if is_mapping(&m) {
            at(&m, "job_id")?
        } else {
            Value::Null
        };
        if truthy(&raw) {
            let id = py_str(&raw)?;
            if !out.contains(&id) {
                out.push(id);
            }
        }
    }
    Ok(out.into_iter().map(lone_text).collect())
}

/// Port of `while_running_line`.
pub fn while_running_line() -> Result<String, String> {
    Ok(format!("{REOPEN_WHILE_RUNNING} {NEXT_STEP}"))
}

/// `int(v or 0)` under `except (TypeError, ValueError): 0`; any other error goes on.
fn count_or_zero(v: &Value) -> Result<BigInt, String> {
    if !truthy(v) {
        return Ok(BigInt::from(0));
    }
    match py_int(v) {
        Ok(n) => Ok(n),
        Err(e) if e.starts_with("TypeError:") || e.starts_with("ValueError:") => {
            Ok(BigInt::from(0))
        }
        Err(e) => Err(e),
    }
}

/// `isinstance(v, int)` (a bool is one), as its value.
fn as_int(v: &Value) -> Result<Option<BigInt>, String> {
    match type_name(v) {
        "int" | "bool" => py_int(v).map(Some),
        _ => Ok(None),
    }
}

/// Port of `typed_at_plan_of`: whether a requirement was typed once the plan stood.
pub fn typed_at_plan_of(
    intake_gate: Value,
    messages: Value,
    user_notes: Value,
) -> Result<bool, String> {
    let (intake_gate, messages, user_notes) =
        (unlone(intake_gate)?, unlone(messages)?, unlone(user_notes)?);
    let mut approval = at_or(&intake_gate, "approval")?;
    if !truthy(&approval) {
        approval = json!({});
    }
    let users_then = count_or_zero(&at(&approval, "proposal_msg_count")?)?;
    // a note's turn counts the user's OWN messages; the proposal counted every user message
    let (mut planned_at, mut seen) = (BigInt::from(0), BigInt::from(0));
    for m in items(&messages)? {
        if !is_mapping(&m) || at(&m, "role")? != "user" {
            continue;
        }
        seen += 1;
        if seen > users_then {
            break;
        }
        if !truthy(&at(&m, "_synthetic")?) && !system_written(at(&m, "content")?)? {
            planned_at += 1;
        }
    }
    let notes = if truthy(&user_notes) {
        user_notes
    } else {
        json!([])
    };
    for n in own_notes(notes)? {
        let source = at(&n, "source")?;
        if source == SOURCE_CONSOLE {
            return Ok(true);
        }
        if source == SOURCE_CHAT && as_int(&at(&n, "turn")?)?.is_some_and(|turn| turn > planned_at)
        {
            return Ok(true);
        }
    }
    Ok(false)
}

/// Port of `intake_submission`: a payload the older intake submitted, not the engineer's routing payload.
pub fn intake_submission(approval: Option<Value>) -> Result<bool, String> {
    let payload = at_or(&unlone(approval.unwrap_or_default())?, "payload")?;
    Ok(is_mapping(&payload) && at(&payload, "request_txt")? != ENGINEER_REQUEST)
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn runs_are_marked_once_in_order() {
        let messages =
            json!([{"job_id": "a"}, {"job_id": "b"}, {"job_id": "a"}, "x", {"role": "user"}]);
        assert_eq!(marked_runs(messages).unwrap(), vec!["a", "b"]);
        assert!(marked_runs(Value::Null).unwrap().is_empty());
        let cut = json!([{"job_id": {"$utf16": [0xD83D]}}]);
        assert_eq!(
            marked_runs(cut).unwrap(),
            vec![json!({"$codepoints": [0xD83D]})]
        );
    }

    #[test]
    fn a_state_keeps_only_what_is_set() {
        let got = previous_run_state(
            json!("j"),
            None,
            Some(json!("o")),
            Some(json!(0)),
            Some(json!("e")),
            None,
            Some(json!("")),
        )
        .unwrap();
        assert_eq!(
            got,
            json!({"job_id": "j", "status": "", "outcome": "o", "engine": "e"})
        );
    }

    #[test]
    fn the_engineers_payload_is_no_submission() {
        assert!(
            !intake_submission(Some(json!({"payload": {"request_txt": ENGINEER_REQUEST}})))
                .unwrap()
        );
        assert!(intake_submission(Some(json!({"payload": {"request_txt": "mesh it"}}))).unwrap());
        assert!(!intake_submission(None).unwrap());
    }

    #[test]
    fn a_console_note_is_typed_at_the_plan() {
        let notes = json!([{"text": "finer at the inlet", "source": "console", "turn": 0}]);
        assert!(typed_at_plan_of(Value::Null, json!([]), notes).unwrap());
        assert!(!typed_at_plan_of(Value::Null, json!([]), Value::Null).unwrap());
    }
}
