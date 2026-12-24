//! The Rust port of `src/meshpipeline/application/run_ended.py`: what Opus is told at a run's end on its part - the
//! kind and the words of the turn nobody typed that hands the run's leftover messages to Opus - and the line the user
//! reads when Opus could not be asked.

#![forbid(unsafe_code)]

use serde_json::Value;

/// `RUN_ENDED_KIND`: the kind of the turn nobody typed at a run's end (`chat_extras.mark_unasked`).
pub const RUN_ENDED_KIND: &str = "run ended";
/// `RUN_ENDED_TEXT`: its words, how the run ended in place of `{how}` and what to plan on in place of `{base}`.
const RUN_ENDED_TEXT: &str = "[Nobody typed this. The run has ended: {how}. The user sent the messages below while it \
                              was building, and that run did not build them. Read them now. Where they ask for a \
                              change, plan it on {base}, set it and state the plan: your plan is the part's card, and \
                              only its Proceed builds it - never say it has started. Answer anything still open. One \
                              or two short sentences; repeat nothing they were told.]";
/// `ENDED_HOW`: how the run ended, as Opus is told it, by the job's status.
const ENDED_HOW: [(&str, &str); 2] = [
    ("succeeded", "it delivered its mesh"),
    (
        "cancelled",
        "the user stopped it, so it delivered no new mesh",
    ),
];
/// `ENDED_OTHER`: any other status.
const ENDED_OTHER: &str = "it delivered no mesh";
/// `JobStatus.succeeded.value`.
const SUCCEEDED: &str = "succeeded";
/// What Opus plans the change on, after a run that delivered its mesh and after any other.
const ON_DELIVERED: &str = "the mesh just delivered";
const ON_LAST: &str = "the last mesh delivered, or from scratch when none was";
/// `OPUS_NOT_ASKED`: said to the user when Opus could not be asked, even twice.
pub const OPUS_NOT_ASKED: &str = "Opus isn't answering right now, so it has not read what you sent while the run was \
                                  building. Your message is kept: Opus reads it with your next message.";

/// Port of `ended_text` (`src/meshpipeline/application/run_ended.py:25`).
pub fn ended_text(status: Value) -> Result<String, String> {
    let said = turn_rs::port::py_str(&status)?;
    let how = ENDED_HOW
        .iter()
        .find(|(k, _)| *k == said)
        .map_or(ENDED_OTHER, |(_, v)| v);
    // `status == JobStatus.succeeded.value`: only a str equals it
    let base = if status.as_str() == Some(SUCCEEDED) {
        ON_DELIVERED
    } else {
        ON_LAST
    };
    // `str.format`: each field once, the words put in as they are
    Ok(RUN_ENDED_TEXT
        .replace("{how}", how)
        .replacen("{base}", base, 1))
}

#[cfg(test)]
mod tests {
    use super::*;
    use serde_json::json;

    #[test]
    fn the_status_chooses_how_and_what_to_plan_on() {
        let done = ended_text(json!("succeeded")).unwrap_or_default();
        assert!(
            done.contains("ended: it delivered its mesh.")
                && done.contains("plan it on the mesh just delivered,")
        );
        let stopped = ended_text(json!("cancelled")).unwrap_or_default();
        assert!(
            stopped.contains("so it delivered no new mesh.")
                && stopped.contains("from scratch when none was,")
        );
        let other = ended_text(json!(null)).unwrap_or_default();
        assert!(other.contains("ended: it delivered no mesh."));
    }
}
