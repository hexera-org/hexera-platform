//! The Rust port of `src/meshpipeline/application/part_matches_view.py`: the parts checklist as the request card shows
//! it, from what was read - the reading of the notes as they stand (its rows, count and cost, the asks its reader
//! holds and how the run meets them), or the last reading's rows while the notes are read again. The rows with the
//! faces picked with the words, the reader's asks and the CFD reader's lines come in as the caller read them.

#![forbid(unsafe_code)]

use part_matches_notes_rs::port as notes;
use serde_json::{Value, json};
use turn_rs::port::dicts::{dict_value, items_of};
use turn_rs::port::{at, at_or, is_mapping, items};
use vocabulary_rs::port::truthy;

type R<T> = Result<T, String>;

const ROUTE_CFD: &str = "cfd";

/// `x == "text"`.
fn is(v: &Value, text: &str) -> bool {
    v.as_str() == Some(text)
}

/// `{**v, key: x, ...}`, or Python's error for what is no mapping.
fn with(v: &Value, more: &[(&str, Value)]) -> R<Value> {
    let mut m = items_of(v).ok_or_else(|| {
        let kind = ground_plane_rs::port::type_name(v);
        format!("TypeError: '{kind}' object is not a mapping")
    })?;
    for (k, x) in more {
        match m.iter_mut().find(|(have, _)| have.as_str() == Some(k)) {
            Some(slot) => slot.1 = x.clone(),
            None => m.push((json!(k), x.clone())),
        }
    }
    Ok(dict_value(m))
}

/// `stored is not None and stored.get("status") == "done"`.
fn done(stored: &Value) -> R<bool> {
    Ok(!stored.is_null() && is(&at(stored, "status")?, "done"))
}

/// Port of `shown_reading` (`src/meshpipeline/application/part_matches_view.py:124`).
pub fn shown_reading(current: bool, stored: Option<Value>) -> Result<Option<Value>, String> {
    let stored = stored.unwrap_or_default();
    if current && done(&stored)? {
        return Ok(Some(stored));
    }
    let last = if done(&stored)? {
        stored
    } else {
        at_or(&stored, "previous")?
    };
    Ok(Some(last)
        .filter(is_mapping)
        .filter(|l| done(l).unwrap_or(false)))
}

/// Port of `shown` (`src/meshpipeline/application/part_matches_view.py:135`).
#[expect(clippy::too_many_arguments, reason = "the original's signature")]
pub fn shown(
    own: Value,
    seen: Value,
    notes_only: bool,
    stored: Option<Value>,
    current: bool,
    waits: Value,
    faced: Option<Value>,
    asks: Value,
    lines: Value,
) -> Result<Value, String> {
    let stored = stored.unwrap_or_default();
    let flow = || -> R<bool> { Ok(is(&at(&seen, "route")?, ROUTE_CFD)) };
    if current && done(&stored)? {
        let got = notes::with_notes(faced, own.clone())?.filter(truthy);
        let got = got.unwrap_or_else(|| json!({"status": "done", "rows": [], "unsure": []}));
        let counted = notes::with_counts(Some(got.clone()), own.clone(), json!(flow()?))?;
        let got = counted.filter(truthy).unwrap_or(got);
        let mut got = notes::with_cost(got, Some(at(&stored, "cost")?))?;
        if truthy(&at(&stored, "cost_pending")?) || truthy(&waits) {
            got = with(&got, &[("cost_pending", json!(true))])?;
        }
        if is(&at_or(&at(&stored, "section")?, "status")?, "failed") {
            got = with(&got, &[("failed", json!(true))])?;
        }
        let asks = notes::with_note_ids(asks, own)?;
        let mut lines = lines;
        if truthy(&asks) {
            got = with(&got, &[("asks", asks.clone())])?;
            if !flow()? && !truthy(&lines) {
                let mut open = Vec::new();
                for a in items(&asks)? {
                    if !notes::covered(a.clone(), at(&got, "rows")?)? {
                        open.push(a);
                    }
                }
                lines = notes::ask_lines(Value::Array(open))?;
            }
        }
        if flow()? {
            lines = notes::listed_once(lines, at(&got, "rows")?)?;
            let mut more = vec![("flow", json!(true))];
            if notes_only {
                more.push(("notes_only", json!(true)));
            }
            got = with(&got, &more)?;
        }
        return if truthy(&lines) {
            with(&got, &[("lines", lines)])
        } else {
            Ok(got)
        };
    }
    let reading = current && !stored.is_null() && is(&at(&stored, "status")?, "reading");
    let status = if reading { "reading" } else { "ready" };
    let old = match faced {
        Some(f) => notes::with_notes(Some(f), own.clone())?,
        None => None,
    };
    match old.filter(truthy) {
        Some(old) => {
            let counted = notes::with_counts(Some(old.clone()), own, json!(flow()?))?;
            let old = counted.filter(truthy).unwrap_or(old);
            with(&old, &[("status", json!(status)), ("stale", json!(true))])
        }
        None => Ok(json!({"status": status})),
    }
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn the_last_reading_done_is_shown_while_the_words_are_read() {
        let last = json!({"key": "k0", "status": "done", "section": {}});
        let stored = json!({"key": "k1", "status": "reading", "previous": last});
        assert_eq!(
            shown_reading(true, Some(stored.clone())).unwrap(),
            Some(last)
        );
        let out = shown(
            json!([]),
            json!({"route": "fea"}),
            false,
            Some(stored),
            true,
            json!(""),
            None,
            json!([]),
            json!([]),
        )
        .unwrap();
        assert_eq!(out, json!({"status": "reading"}));
    }

    #[test]
    fn a_done_reading_with_no_rows_still_says_done() {
        let stored = json!({"key": "k", "status": "done", "cost_pending": true});
        let out = shown(
            json!([]),
            json!({"route": "fea"}),
            false,
            Some(stored),
            true,
            json!(""),
            None,
            json!([]),
            json!([]),
        )
        .unwrap();
        assert_eq!(out["status"], "done");
        assert_eq!(out["cost_pending"], true);
    }
}
