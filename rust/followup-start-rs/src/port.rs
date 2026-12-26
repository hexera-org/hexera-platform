//! The Rust port of `src/meshpipeline/application/followup_start.py`: the older change card's messages made the change
//! run's words and notes, and the line said once that run started.

#![forbid(unsafe_code)]

use serde_json::{Value, json};
use turn_rs::port::carry;
use turn_rs::port::dicts::{iterate, py_type};

type R<T> = Result<T, String>;

/// `followup_card.CHANGING`: what is said once the older change card's Proceed was pressed (the words follow).
const CHANGING: &str = "Now making the change you sent: ";
/// `user_notes.SOURCE_CONSOLE`.
const SOURCE_CONSOLE: &str = "console";

fn truthy(v: &Value) -> bool {
    vocabulary_rs::port::truthy(v)
}

/// `for n in notes`: the items, or Python's TypeError.
fn each(v: &Value) -> R<Vec<Value>> {
    iterate(v).ok_or_else(|| format!("TypeError: '{}' object is not iterable", py_type(v)))
}

/// `_typed(n)`: a message's own words as the user typed them ("" for one nobody typed).
fn typed(n: &Value) -> R<String> {
    followup_card_rs::port::_typed(carry::relone(n.clone()))
}

/// `change_notes_at`' body.
fn notes_of(notes: &Value, parent_id: &Value, at: &str) -> R<Value> {
    let listed = each(notes)?;
    let mut words = Vec::new();
    for n in &listed {
        let t = typed(n)?;
        if !t.is_empty() {
            words.push(t);
        }
    }
    let change_of = turn_rs::port::py_str(parent_id)?;
    let mut made = Vec::new();
    for n in &listed {
        let t = typed(n)?;
        if t.is_empty() {
            continue;
        }
        made.push(user_notes_rs::port::make_at(
            t,
            SOURCE_CONSOLE.into(),
            None,
            at.to_owned(),
            None,
            None,
            String::new(),
            change_of.clone(),
            None,
            None,
        )?);
    }
    Ok(json!({"$tuple": [words.join("; "), made]}))
}

/// Port of `change_notes_at` (`src/meshpipeline/application/followup_start.py:19`): engineer_followup.start_change's
/// words and notes from the messages, with the notes' time given - only what the user typed, each note stamped with the
/// finished run it changes.
pub fn change_notes_at(
    notes: Value,
    parent_id: Value,
    at: String,
) -> Result<serde_json::Value, String> {
    let _call = carry::call();
    let got = (|| notes_of(&carry::unlone(notes)?, &carry::unlone(parent_id)?, &at))();
    carry::answer(got)
}

/// Port of `changing_line` (`src/meshpipeline/application/followup_start.py:30`): what is said once the older change
/// card's Proceed started its change run, the messages' own words quoted.
pub fn changing_line(notes: Value) -> Result<String, String> {
    let quoted = followup_card_rs::port::quoted(notes)?;
    Ok(format!("{CHANGING}{quoted}."))
}
