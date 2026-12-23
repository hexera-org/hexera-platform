//! The Rust port of `src/meshpipeline/application/cancel_record.py`: what an owner's cancel decides and writes, as
//! plain data (the reason it keeps, the part the job belongs to, the terminal `cancelled` record with its closing
//! message, and the closing line an outbox row announces).

#![forbid(unsafe_code)]

use serde_json::{Map, Value, json};
use turn_rs::port::dicts::{get_in, items_of, py_dict};
use turn_rs::port::str_or_empty;

type R<T> = Result<T, String>;

/// `REASON_MAX`: how much of the owner's reason is kept.
pub const REASON_MAX: usize = 500;
/// `final_result.FINAL_RESULT_SCHEMA_VERSION`.
const FINAL_RESULT_SCHEMA_VERSION: i64 = 5;

/// `FinalResult`'s fields in the dataclass's order (`to_dict` keeps it), one space apart.
const FIELDS: &str = "schema_version job_id owner_id status engine purpose dimensionality requested_mesh_fidelity \
     effective_mesh_fidelity mesh_fidelity_source fidelity_policy_version approved_snapshot_id \
     executor_success reviewer_verdict review_execution failed_gate patch_contract_ok outcome_code \
     failure_category attempts attempts_max required_ready delivered_types requirement_caveats \
     engine_ladder repair_lineage cad_fidelity mesh_size optional_warnings missing_outputs finalized_at \
     failure_cause failure_detail failure_next_step retry_skipped review_parked review_left \
     review_truncated notes_remarks mark_results repair check_said lead lead_by";

/// The fields `build_cancelled_result` leaves None, False, 0, {} and [] (every other field not named is "").
const NULLS: &str = "requested_mesh_fidelity reviewer_verdict patch_contract_ok failure_category";
const FALSES: &str = "executor_success required_ready retry_skipped";
const ZEROS: &str = "attempts_max review_parked review_truncated";
const DICTS: &str = "engine_ladder repair_lineage cad_fidelity mesh_size review_left repair";
const LISTS: &str = "delivered_types requirement_caveats optional_warnings notes_remarks mark_results check_said lead";

/// Whether `k` is one of the space-separated names.
fn among(names: &str, k: &str) -> bool {
    names.split(' ').any(|n| n == k)
}

/// `str.isspace` for one character: Rust's White_Space plus U+001C..U+001F.
fn py_space(c: char) -> bool {
    c.is_whitespace() || ('\u{1c}'..='\u{1f}').contains(&c)
}

/// Port of `kept_reason`: `(reason or "").strip()[:REASON_MAX]`.
pub fn kept_reason(reason: Option<String>) -> R<String> {
    let reason = reason.unwrap_or_default();
    Ok(reason
        .trim_matches(py_space)
        .chars()
        .take(REASON_MAX)
        .collect())
}

/// `d.get(key)` of a dict's items, None when the key is absent.
fn get(items: &[(Value, Value)], key: &str) -> Value {
    let found = items.iter().find(|(k, _)| k.as_str() == Some(key));
    found.map_or(Value::Null, |(_, v)| v.clone())
}

/// Port of `part_of`: the part this job belongs to ("" for a job of no part).
pub fn part_of(payload: Value) -> R<String> {
    items_of(&payload).map_or(Ok(String::new()), |items| {
        str_or_empty(&get(&items, "session_id"))
    })
}

/// `merge_durable_facts`'s `_s(approved or {}, key)`: the value when it is a str, else "" (Python's AttributeError for
/// a truthy payload that is no dict).
fn text(approved: &Value, key: &str) -> R<String> {
    Ok(get_in(approved, key)?
        .as_str()
        .unwrap_or_default()
        .to_owned())
}

/// Port of `cancelled_record`: `merge_durable_facts`, then `build_cancelled_result(...).to_dict()` finalized at the
/// time given, its closing message and its schema version.
pub fn cancelled_record(
    job_id: String,
    owner_id: String,
    dispatch_payload: Value,
    current_attempt: Option<i64>,
    finalized_at: String,
) -> R<Value> {
    let a = &dispatch_payload;
    let engine = match text(a, "mesh_engine")? {
        e if e.is_empty() => text(a, "engine")?,
        e => e,
    };
    let (purpose, dimensionality) = (text(a, "purpose")?, text(a, "dimensionality")?);
    let snapshot = text(a, "approved_snapshot_id")?;
    let attempts = current_attempt.filter(|n| *n >= 0).unwrap_or(0);
    let missing =
        artifact_policy_rs::port::required_output_classes(json!(engine), Some(String::new()))?;
    let mut d = Map::new();
    for k in FIELDS.split(' ') {
        let v = match k {
            "schema_version" => json!(FINAL_RESULT_SCHEMA_VERSION),
            "job_id" => json!(job_id),
            "owner_id" => json!(owner_id),
            "status" | "outcome_code" => json!("cancelled"),
            "engine" => json!(engine),
            "purpose" => json!(purpose),
            "dimensionality" => json!(dimensionality),
            "approved_snapshot_id" => json!(snapshot),
            "review_execution" => json!("not_reached"),
            "attempts" => json!(attempts),
            "missing_outputs" => json!(missing),
            "finalized_at" => json!(finalized_at),
            k if among(NULLS, k) => Value::Null,
            k if among(FALSES, k) => json!(false),
            k if among(ZEROS, k) => json!(0),
            k if among(DICTS, k) => json!({}),
            k if among(LISTS, k) => json!([]),
            _ => json!(""),
        };
        d.insert(k.to_owned(), v);
    }
    let record = Value::Object(d);
    // `render_message(result)`: the record read back as `render_message_dict` reads a stored one (the same fields)
    let closing = final_result_rs::port::render_message_dict(record.clone())?;
    let schema = record["schema_version"].clone();
    Ok(json!({ "final_result": record, "closing_message": closing, "schema_version": schema }))
}

/// Port of `closing_of`: `str((dict(event_payload or {}) or {}).get("closing_message") or "")`.
pub fn closing_of(event_payload: Value) -> R<String> {
    str_or_empty(&get(&py_dict(&Some(event_payload))?, "closing_message"))
}

#[cfg(test)]
mod tests {
    use super::*;

    fn some(x: &str) -> Option<String> {
        Some(x.into())
    }

    #[test]
    fn a_reason_is_stripped_the_python_way_and_cut_by_code_points() {
        assert_eq!(kept_reason(None).ok(), some(""));
        assert_eq!(kept_reason(some("\u{1f} no \u{3000}")).ok(), some("no"));
        let long = kept_reason(Some("é".repeat(REASON_MAX + 3))).unwrap_or_default();
        assert_eq!(long.chars().count(), REASON_MAX);
    }

    #[test]
    fn a_part_is_read_only_from_a_dict() {
        assert_eq!(part_of(json!({"session_id": "s1"})).ok(), some("s1"));
        assert_eq!(part_of(json!({"session_id": 0})).ok(), some(""));
        assert_eq!(part_of(json!({"session_id": 5})).ok(), some("5"));
        assert_eq!(part_of(json!(["session_id"])).ok(), some(""));
    }

    #[test]
    fn a_payload_that_is_no_dict_refuses_the_record() {
        let got = cancelled_record("j".into(), "o".into(), json!([1]), Some(1), "t".into());
        let refused = "AttributeError: 'list' object has no attribute 'get'";
        assert_eq!(got.err().as_deref(), Some(refused));
        let ok = cancelled_record("j".into(), "o".into(), json!(null), Some(-4), "t".into());
        let fr = ok.map(|r| r["final_result"].clone()).unwrap_or_default();
        assert_eq!(
            (fr["attempts"].as_i64(), fr["lead_by"].as_str()),
            (Some(0), Some(""))
        );
    }

    #[test]
    fn a_closing_line_reads_the_copied_payload() {
        assert_eq!(
            closing_of(json!([["closing_message", "x"]])).ok(),
            some("x")
        );
        assert_eq!(closing_of(json!({"closing_message": 0})).ok(), some(""));
        assert!(closing_of(json!(3)).is_err());
    }
}
