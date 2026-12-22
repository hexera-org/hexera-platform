//! A Save checked against the card seen, and the saved-changes log kept to its last MAX_LOG.

use card_form_save_rs::port::{MAX_LOG, log_of, log_record, save_step};
use card_rules_rs::port::{BUSY, NONE, OLD};
use serde_json::{Value, json};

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
        None,
        None,
        None,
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
