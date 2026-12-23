//! The Rust port of `src/meshpipeline/application/followup_card.py`: the messages a run's end takes up on a route with
//! no Opus path, the card they go on and the line the user reads.

#![forbid(unsafe_code)]

use serde_json::{Value, json};
use turn_rs::port::carry;
use turn_rs::port::dicts::{iterate, py_type};
use turn_rs::port::{at, py_str};

type R<T> = Result<T, String>;

/// `HANDED_OVER`, `NO_MESH`, `STOPPED` and `PRESS`: what the user reads, their words between.
const HANDED_OVER: &str =
    "Here's the mesh. The change you sent while it was building is on the card: ";
const NO_MESH: &str = "This run did not deliver a mesh. The change you sent while it was building is on the card, to build it with: ";
const STOPPED: &str = "The run was stopped, so the change you sent while it was building was not made. It is on the card: ";
const PRESS: &str = " Press Proceed to start it.";

fn truthy(v: &Value) -> bool {
    vocabulary_rs::port::truthy(v)
}

/// `str.isspace()` of one character.
fn space(c: char) -> bool {
    c.is_whitespace() || ('\u{1c}'..='\u{1f}').contains(&c)
}

/// `for n in notes`: the items, or Python's TypeError.
fn each(v: &Value) -> R<Vec<Value>> {
    iterate(v).ok_or_else(|| format!("TypeError: '{}' object is not iterable", py_type(v)))
}

/// `str(v or "")`.
fn text_or_empty(v: &Value) -> R<String> {
    if truthy(v) {
        py_str(v)
    } else {
        Ok(String::new())
    }
}

/// `engineer/record.typed_words(n).strip()`: the words of a message the user typed (a dict not marked `told`).
fn typed(n: &Value) -> R<String> {
    if turn_rs::port::dicts::items_of(n).is_none() || truthy(&at(n, "told")?) {
        return Ok(String::new());
    }
    Ok(text_or_empty(&at(n, "words")?)?
        .trim_matches(space)
        .to_owned())
}

/// A text for the bindings: a carried lone surrogate cannot cross as a Rust String.
fn back(t: String) -> R<String> {
    match carry::relone(json!(t)) {
        Value::String(t) => Ok(t),
        _ => Err(
            "ValueError: a text holding half of a surrogate pair is not returned by this port"
                .into(),
        ),
    }
}

/// `quoted`'s body.
fn quotes(notes: &Value) -> R<String> {
    let mut said = Vec::new();
    for n in each(notes)? {
        let t = typed(&n)?;
        if !t.is_empty() {
            said.push(format!("“{t}”"));
        }
    }
    Ok(said.join("; "))
}

/// Port of `_typed` (`src/meshpipeline/application/followup_card.py:26`).
pub fn _typed(n: serde_json::Value) -> Result<String, String> {
    let _call = carry::call();
    typed(&carry::unlone(n)?)
        .and_then(back)
        .map_err(carry::out_err)
}

/// Port of `quoted` (`src/meshpipeline/application/followup_card.py:33`).
pub fn quoted(notes: serde_json::Value) -> Result<String, String> {
    let _call = carry::call();
    quotes(&carry::unlone(notes)?)
        .and_then(back)
        .map_err(carry::out_err)
}

/// Port of `left_of` (`src/meshpipeline/application/followup_card.py:37`).
pub fn left_of(notes: serde_json::Value) -> Result<Vec<serde_json::Value>, String> {
    let _call = carry::call();
    let got = (|| {
        let mut out = Vec::new();
        for n in each(&carry::unlone(notes)?)? {
            if at(&n, "about")?.as_str() == Some("question") {
                continue;
            }
            if !text_or_empty(&at(&n, "words")?)?
                .trim_matches(space)
                .is_empty()
            {
                out.push(carry::relone(n));
            }
        }
        Ok(out)
    })();
    got.map_err(carry::out_err)
}

/// Port of `card_of` (`src/meshpipeline/application/followup_card.py:42`).
pub fn card_of(
    job_id: serde_json::Value,
    notes: serde_json::Value,
    delivered: serde_json::Value,
) -> Result<serde_json::Value, String> {
    let _call = carry::call();
    let got = (|| {
        let rest = if truthy(&delivered) {
            "the delivered mesh"
        } else {
            "the last run, again"
        };
        let title = card_rules_rs::port::title("change".into(), Some(json!(rest)))?;
        let notes = each(&carry::unlone(notes)?)?;
        let mut rows = Vec::new();
        for n in &notes {
            let t = typed(n)?;
            if !t.is_empty() {
                rows.push(json!(["Change", t]));
            }
        }
        let ids = notes.iter().map(|n| at(n, "id")).collect::<R<Vec<_>>>()?;
        let what = card_rules_rs::port::finger_of(carry::relone(json!([ids])))?;
        let mut kept = Vec::new();
        for (n, id) in notes.iter().zip(ids) {
            kept.push(json!({"id": id, "words": at(n, "words")?}));
        }
        let data = json!({"of_job": job_id, "notes": kept});
        Ok(carry::relone(
            json!({"kind": "change", "ref": job_id, "card_title": title, "rows": rows,
                                "what": what, "data": data}),
        ))
    })();
    got.map_err(carry::out_err)
}

/// Port of `ended_line` (`src/meshpipeline/application/followup_card.py:53`).
pub fn ended_line(
    cancelled: serde_json::Value,
    delivered: serde_json::Value,
    mine: serde_json::Value,
) -> Result<String, String> {
    let _call = carry::call();
    let head = if truthy(&cancelled) {
        STOPPED
    } else if truthy(&delivered) {
        HANDED_OVER
    } else {
        NO_MESH
    };
    let said = quotes(&carry::unlone(mine)?).map_err(carry::out_err)?;
    back(format!("{head}{said}.{PRESS}")).map_err(carry::out_err)
}
