//! The Rust port of `src/meshpipeline/application/card_form_save.py`: a Save of the card as a rule - the card as read
//! against the card id and revision the user saw, the Save checked row by row (card-form-edit-rs's `edit_result`), the
//! change kept for Opus, the card at its next revision and the saved-changes log with it, with the clock and the
//! change's id given.
//!
//! The card's states and answers and Python's values are card-rules-rs's; the lone-surrogate carry is turn-rs's.

#![forbid(unsafe_code)]

use card_rules_rs::port::{
    BUSY, NONE, OK, OLD, R, STARTING, WAITING, WITHDRAWN, arg, each_or, get, go, int_or, is, kind,
    subscript, text, text_or, with,
};
use serde_json::{Value, json};
use turn_rs::port::carry::{call, out_err, relone, unlone};
use turn_rs::port::dicts::iterate;
use turn_rs::port::{at_or, int};
use vocabulary_rs::port::truthy;

/// `MAX_LOG`: the saved-changes log keeps this many changes.
pub const MAX_LOG: usize = 60;

/// `changes[-MAX_LOG:]`: a list's, a tuple's, a bytes' or a str's last MAX_LOG, or Python's error.
fn last(changes: &Value) -> R<Value> {
    let (k, items) = (kind(changes), iterate(changes));
    let Some(items) = items.filter(|_| k != "dict" && k != "set") else {
        return Err(match k {
            "dict" => format!("KeyError: slice(-{MAX_LOG}, None, None)"),
            _ => format!("TypeError: '{k}' object is not subscriptable"),
        });
    };
    let tail = items[items.len().saturating_sub(MAX_LOG)..].to_vec();
    Ok(match k {
        "str" => json!(tail.iter().filter_map(Value::as_str).collect::<String>()),
        "list" => Value::Array(tail),
        _ => json!({ format!("${k}"): tail }),
    })
}

/// `{"got": got, "row": row, "why": why}`: a Save not taken.
fn not_taken(got: &str, row: &Value, why: Value) -> R<Value> {
    Ok(json!({"got": got, "row": row, "why": why}))
}

/// Port of `log_of` (`src/meshpipeline/application/card_form_save.py:22`).
pub fn log_of(got: Option<Value>) -> Result<Vec<Value>, String> {
    let _call = call();
    let all = arg(got).and_then(|got| logged(&got)).map_err(out_err)?;
    Ok(all.into_iter().map(relone).collect())
}

/// `log_of` on a record already taken in.
fn logged(got: &Value) -> Result<Vec<Value>, String> {
    // (`c.get("id")` on a dict never raises)
    let kept = |c: &Value| kind(c) == "dict" && get(c, "id").is_ok_and(|id| truthy(&id));
    Ok(each_or(&at_or(got, "changes")?)?
        .into_iter()
        .filter(kept)
        .collect())
}

/// Port of `log_record` (`src/meshpipeline/application/card_form_save.py:27`).
pub fn log_record(changes: Value) -> Result<Value, String> {
    let _call = call();
    go(unlone(changes).and_then(|c| Ok(json!({"changes": last(&c)?}))))
}

/// Port of `save_step` (`src/meshpipeline/application/card_form_save.py:32`).
pub fn save_step(
    row: Option<Value>,
    card_id: Value,
    revision: Value,
    ops: Value,
    log: Option<Value>,
    now: Value,
    change_id: Value,
) -> Result<Value, String> {
    let _call = call();
    go((|| {
        let (row, card_id, revision) = (arg(row)?, unlone(card_id)?, unlone(revision)?);
        let (ops, log, now, change_id) =
            (unlone(ops)?, arg(log)?, unlone(now)?, unlone(change_id)?);
        if row.is_null() || is(&get(&row, "state")?, WITHDRAWN) {
            return not_taken(NONE, &Value::Null, json!(""));
        }
        if text(&get(&row, "id")?)? != text(&card_id)?
            || int_or(&get(&row, "revision")?, 0)? != int_or(&revision, 0)?
        {
            return not_taken(OLD, &row, json!(""));
        }
        let state = get(&row, "state")?;
        if is(&state, STARTING) || !is(&state, WAITING) {
            return not_taken(
                if is(&state, STARTING) { BUSY } else { OLD },
                &row,
                json!(""),
            );
        }
        let form = Some(get(&row, "form")?).filter(truthy).unwrap_or(json!({}));
        let kind_of = text(&get(&row, "kind")?)?;
        let got = unlone(card_form_edit_rs::port::edit_result(
            relone(form),
            relone(ops),
            kind_of,
        )?)?;
        if let Some(why) = got.get("refused") {
            return not_taken("refused", &row, why.clone());
        }
        let id = format!("cs_{}", text(&change_id)?);
        let from = int_or(&get(&row, "revision")?, 1)?;
        let change = json!({
            "id": id, "card_id": text(&subscript(&row, &json!("id"))?)?, "kind": get(&row, "kind")?,
            "from_revision": int(&from), "revision": int(&(int_or(&get(&row, "revision")?, 1)? + 1)),
            "title": text_or(&get(&row, "title")?)?, "at": now, "ops": got["ops"], "said": got["said"],
        });
        let (revision, finger) = (change["revision"].clone(), json!(format!("saved:{id}")));
        let set = vec![
            ("revision", revision),
            ("at", now),
            ("form", got["form"].clone()),
            ("finger", finger),
        ];
        let new = with(&row, &[], set)?;
        let mut all = logged(&log)?;
        all.push(change.clone());
        let changes = last(&Value::Array(all))?;
        Ok(json!({"got": OK, "new": new, "change": change, "log": {"changes": changes}}))
    })())
}

#[cfg(test)]
mod tests {
    use super::*;

    fn save(state: &str, rev: Value, seen: i64) -> Value {
        let row = json!({"id": "c_7", "kind": "plan", "state": state, "revision": rev, "form": {}});
        let (id, now, empty) = (json!("c_7"), json!(1.5), json!([]));
        let got = save_step(
            Some(row),
            id,
            json!(seen),
            empty,
            Some(json!({"changes": 5})),
            now,
            json!("a"),
        );
        got.unwrap_or_else(|e| json!(e))
    }

    #[test]
    fn the_log_keeps_the_last_sixty() {
        let changes: Vec<Value> = (0..75).map(|i| json!({"id": format!("cs_{i}")})).collect();
        let kept = log_record(Value::Array(changes)).unwrap_or_default()["changes"].clone();
        assert_eq!(
            (kept.as_array().map(Vec::len), &kept[0]["id"]),
            (Some(MAX_LOG), &json!("cs_15"))
        );
        assert!(log_record(json!({})).is_err_and(|e| e.starts_with("KeyError: slice(-60,")));
    }

    #[test]
    fn a_save_is_checked_against_the_card_seen() {
        assert_eq!(save("waiting", json!(3), 2)["got"], OLD);
        assert_eq!(save("starting", json!("3"), 3)["got"], BUSY);
        assert_eq!(
            save("withdrawn", json!(3), 3),
            json!({"got": NONE, "row": null, "why": ""})
        );
        assert_eq!(save("waiting", json!(3), 3)["got"], "refused");
        let odd = save("waiting", json!("x"), 3);
        assert!(
            odd.as_str()
                .is_some_and(|e| e.starts_with("ValueError: invalid literal"))
        );
    }

    #[test]
    fn the_log_read_keeps_dicts_with_ids() {
        let log = json!({"changes": [{"id": "cs_1"}, {"id": ""}, "junk", 4, {"x": 1}]});
        assert_eq!(
            log_of(Some(log)).unwrap_or_default(),
            vec![json!({"id": "cs_1"})]
        );
        assert_eq!(log_of(None).unwrap_or_default(), Vec::<Value>::new());
    }
}
