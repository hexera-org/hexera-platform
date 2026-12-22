//! The Rust port of `src/meshpipeline/application/terminal_closing.py`: the closing line of a job that ended without
//! one in its event log, from its stored result record (final-result-rs renders it) or else its status. A lone
//! surrogate in the record is carried as turn-rs carries it.

#![forbid(unsafe_code)]

use final_result_rs::port::render_message_dict;
use sanitizer_rs::port::clean::dict_items;
use serde_json::{Value, json};
use turn_rs::port::carry::{answer, unlone};
use vocabulary_rs::port::truthy;

/// `final_result.CANCELLED_MESSAGE`.
const CANCELLED_MESSAGE: &str = "Cancelled by you.";
/// `failure_cause.GO_AGAIN` (final_result re-exports it).
const GO_AGAIN: &str = concat!(
    "To go again, say so in this chat, with anything to change first; the new run starts when you press ",
    "Proceed on its card."
);

/// The closing line of a record and a status already carried.
fn closing_text(final_result: &Value, status: &Value) -> String {
    // an unreadable record (FinalResult.from_dict raises: no mapping, an unknown schema) falls back to the status
    let rendered = dict_items(final_result)
        .filter(|_| truthy(final_result))
        .and_then(|_| render_message_dict(final_result.clone()).ok());
    if let Some(text) = rendered {
        return text;
    }
    match status.as_str() {
        Some("failed") => {
            format!("This run was marked failed before a result record was written. {GO_AGAIN}")
        }
        Some("cancelled") => format!("{CANCELLED_MESSAGE} No mesh was delivered. {GO_AGAIN}"),
        Some("succeeded") => {
            "This run already succeeded; the result and its downloads are on the job record.".into()
        }
        _ => "This run has ended; what happened is on the job record.".into(),
    }
}

/// Port of `terminal_closing_text_of` (`src/meshpipeline/application/terminal_closing.py`).
pub fn terminal_closing_text_of(
    final_result: serde_json::Value,
    status: serde_json::Value,
) -> Result<serde_json::Value, String> {
    answer((|| {
        Ok(json!(closing_text(
            &unlone(final_result)?,
            &unlone(status)?
        )))
    })())
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn without_a_record_the_status_speaks() {
        let failed = closing_text(&Value::Null, &json!("failed"));
        assert!(failed.ends_with(GO_AGAIN));
        let other = closing_text(&json!({}), &json!("running"));
        assert_eq!(
            other,
            "This run has ended; what happened is on the job record."
        );
    }

    #[test]
    fn an_unreadable_record_falls_back() {
        let text = closing_text(&json!({"schema_version": 999}), &json!("cancelled"));
        assert!(text.starts_with(CANCELLED_MESSAGE));
    }
}
