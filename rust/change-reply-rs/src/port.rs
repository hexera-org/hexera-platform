//! The Rust port of `src/meshpipeline/agents/intake/change_reply.py`: a change request's own truth check on the reply,
//! and its did-list.

#![forbid(unsafe_code)]

use std::sync::LazyLock;

use ground_plane_rs::port::iterate;
use plan_talk_rs::port::{at, joined, text_at};
use reply_did_rs::port::{KEPT, NOT_PLACED, NOT_POSSIBLE, SET, item};
use said_kind_rs::port::{Words, fold, get};
use serde_json::Value;
use turn_rs::port::py_str;
use vocabulary_rs::port::truthy;

macro_rules! rx {
    ($name:ident, $($pattern:expr),+) => {
        static $name: LazyLock<Words> = LazyLock::new(|| Words::new(concat!($($pattern),+)));
    };
}
rx!(
    NEW_RUN,
    r"\b(?:new run|re-?run|rebuild\w*|re-?mesh\w*|start(?:ing|ed|s)?\b[^.]{0,30}\b(?:run|mesh))"
);
// a promise that the rest of the mesh stays as it is (a hedge - "should stay" - is no promise)
rx!(
    REST_KEPT,
    r"\b(?:the rest|everything else|all else|every other element)\b(?:(?!\bshould\b)[^.;]){0,25}?",
    r"\b(?:stays|will stay|remains|is kept|won'?t (?:change|move)|is unchanged|stays unchanged)\b",
    r"|\bnothing else (?:will )?(?:change|move)s?\b"
);
rx!(
    NOTHING_STARTED,
    r"\b(?:nothing (?:has )?start|haven'?t started|didn'?t start|not started|no (?:new )?run)"
);
rx!(BUTTON, r"\bproceed\b");

fn is_mapping(v: &Value) -> bool {
    get(v, "").is_some()
}

/// Port of `own_check`: what a change request's reply claims the app does and it does not, "" when nothing.
pub fn own_check(reply: String, facts: Value) -> Result<String, String> {
    let text = fold(&joined(&reply));
    let cannot = Some(at(&facts, "cannot_at_a_spot")?).filter(is_mapping);
    let refused = match &cannot {
        Some(cannot) => truthy(&at(cannot, "nothing_starts")?),
        None => false,
    };
    let happens = text_at(&facts, "what_happens")?;
    let new_run = NEW_RUN.found(&text) && !NOTHING_STARTED.found(&text);
    let said = if refused || happens.contains("nothing starts") {
        if new_run {
            "it says a new run starts, but none does (did_this_turn)"
        } else {
            ""
        }
    } else if happens.contains("has not started") && new_run && !BUTTON.found(&text) {
        "it says the run starts, but only Proceed on the card starts it (did_this_turn)"
    } else if REST_KEPT.found(&text) {
        "it promises the rest of the mesh stays as it is, but the whole part is meshed again"
    } else {
        ""
    };
    Ok(said.into())
}

/// Port of `did_of`: what the system did with a change request, as the reply writer's did-list.
pub fn did_of(facts: Value) -> Result<Vec<Value>, String> {
    let made = |what: &str, status: &str, place: String, why: String| {
        item(what.into(), status.into(), place, why, String::new())
    };
    let happens = text_at(&facts, "what_happens")?;
    let mut out = Vec::new();
    if happens.starts_with("nothing starts") {
        let cannot = is_mapping(&at(&facts, "cannot_at_a_spot")?);
        let status = if cannot { NOT_POSSIBLE } else { NOT_PLACED };
        out.push(made("no new run", status, String::new(), happens)?);
    } else {
        let what = if happens.contains("new run") {
            "put the change on the card (nothing has started: its Proceed starts it)"
        } else {
            "put a second look at the marked spots on the card (nothing has started: its Proceed starts it)"
        };
        out.push(made(what, SET, String::new(), happens)?);
    }
    let applied = at(&facts, "applied")?;
    let applied = if truthy(&applied) {
        iterate(&applied)?
    } else {
        Vec::new()
    };
    for a in applied.iter().filter(|a| is_mapping(a)) {
        let why = "asked of the new run at their marks; the result says what came of it";
        out.push(made(
            &text_at(a, "what")?,
            KEPT,
            text_at(a, "where")?,
            why.into(),
        )?);
    }
    for key in ["marks_not_on_the_part", "marks_not_used", "flow_limit"] {
        let left = at(&facts, key)?;
        if truthy(&left) {
            out.push(made(
                &key.replace('_', " "),
                NOT_POSSIBLE,
                String::new(),
                py_str(&left)?,
            )?);
        }
    }
    Ok(out)
}

#[cfg(test)]
mod tests {
    use super::*;
    use serde_json::json;

    #[test]
    fn a_run_that_waits_for_proceed_is_not_said_to_start() {
        let facts = json!({ "what_happens": "a new run is on the card; it has not started" });
        let checked = |reply: &str| own_check(reply.into(), facts.clone()).unwrap();
        assert!(checked("The new run starts now.").starts_with("it says the run starts"));
        assert_eq!(checked("Press Proceed to start the new run."), "");
        assert!(checked("Everything else stays as it was.").starts_with("it promises"));
        assert_eq!(checked("The rest should stay as it is."), "");
    }

    #[test]
    fn the_list_says_what_is_on_the_card() {
        let did =
            did_of(json!({ "what_happens": "nothing starts: no", "flow_limit": "x" })).unwrap();
        assert_eq!(did[0]["status"], NOT_PLACED);
        assert_eq!(
            (&did[1]["what"], &did[1]["status"]),
            (&json!("flow limit"), &json!(NOT_POSSIBLE))
        );
    }
}
