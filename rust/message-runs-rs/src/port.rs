//! The Rust port of `src/meshpipeline/agents/intake/message_runs.py`: the runs and the plan one chat message sees, as
//! values - the runs the conversation marks, an ended run as the intake turn is told it, the line said while a run
//! goes, and whether the user typed a requirement once the plan stood.

#![forbid(unsafe_code)]

use ground_plane_rs::port::type_name;
use num_bigint::BigInt;
use serde_json::{Map, Value, json};
use turn_rs::port::carry::{call, relone, unlone};
use turn_rs::port::{at, at_or, is_mapping, items, py_int, py_str};
use user_notes_rs::port::{own_notes_plain as own_notes, system_written_plain as system_written};
use vocabulary_rs::port::truthy;

/// `REOPEN_WHILE_RUNNING`.
const REOPEN_WHILE_RUNNING: &str = concat!(
    "A run of this part is going, so the part check cannot open again until that run ends or is ",
    "stopped."
);
/// `engines/fea_engineer.NEXT_STEP` (not ported yet).
const NEXT_STEP: &str = "Opus reads your next message here and puts its plan on the part's card; the card's Proceed builds it."; // recorded-literal: fea_engineer.NEXT_STEP, a constant the original imports from an unported module
const SOURCE_CHAT: &str = "chat";
const SOURCE_CONSOLE: &str = "console";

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
    let _call = call();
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
    Ok(out.into_iter().map(|id| relone(json!(id))).collect())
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
    let _call = call();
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
    fn a_chat_note_counts_only_after_the_plan() {
        let said =
            json!([{"role": "user", "content": "mesh it"}, {"role": "user", "content": "finer"}]);
        let note = |turn: i64| json!([{"text": "finer", "source": "chat", "turn": turn}]);
        let gate = |count: Value| json!({"approval": {"proposal_msg_count": count}});
        assert!(typed_at_plan_of(gate(json!(1)), said.clone(), note(2)).unwrap());
        assert!(!typed_at_plan_of(gate(json!(1)), said.clone(), note(1)).unwrap());
        assert!(typed_at_plan_of(gate(json!("x")), said, note(1)).unwrap());
    }

    #[test]
    fn a_console_note_is_typed_at_the_plan() {
        let notes = json!([{"text": "finer at the inlet", "source": "console", "turn": 0}]);
        assert!(typed_at_plan_of(Value::Null, json!([]), notes).unwrap());
        assert!(!typed_at_plan_of(Value::Null, json!([]), Value::Null).unwrap());
    }
}
