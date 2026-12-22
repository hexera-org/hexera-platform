//! The Rust port of `src/meshpipeline/contracts/run_outcome.py`: how a finished run's review came out, read from its
//! stored record alone, and the typed asks it missed, counted and said.

#![forbid(unsafe_code)]

use ground_plane_rs::port::{iterate, type_name};
use num_bigint::BigInt;
use said_kind_rs::port::get;
use serde_json::{Value, json};
use turn_rs::port::{lone, py_int};
use vocabulary_rs::port::{str_or_empty, truthy};

pub const REVIEW_INCONCLUSIVE: &str = "review_inconclusive";
pub const REVIEW_CONCERNS: &str = "review_concerns";
pub const MEASURED_VERDICT: &str = "measured_verdict";
pub const GATE_CONCERN: &str = "gate_concern";
pub const WRAPPED_SURFACE: &str = "wrapped_surface";
/// The measured verdict's key for the plain line of a mesh nobody reviewed.
pub const NOT_REVIEWED: &str = "not_reviewed";
/// The measured verdict's key for what Opus's own checker found not met.
pub const OPUS_UNMET: &str = "opus_unmet";
/// How a row nobody typed is led on the result, now and before 20 Dec.
pub const DEFAULT_LEAD: &str = "Default";
pub const DEFAULT_LEADS: [&str; 2] = [DEFAULT_LEAD, "Our default"];

/// `v.get(key)` of a mapping, null when it is not there.
fn at(v: &Value, key: &str) -> Value {
    get(v, key).flatten().cloned().unwrap_or_default()
}

/// `[x for x in v.get(key) or [] if isinstance(x, Mapping)]`.
fn mappings(v: &Value, key: &str) -> Result<Vec<Value>, String> {
    let held = at(v, key);
    let mut all = if truthy(&held) {
        iterate(&held)?
    } else {
        Vec::new()
    };
    all.retain(|x| get(x, "").is_some());
    Ok(all)
}

/// `str(v or "")`; half of a surrogate pair, which starts no word asked for here, reads as U+FFFD.
fn words(v: &Value) -> Result<String, String> {
    let shown = |p: u32| char::from_u32(p).unwrap_or('\u{fffd}');
    lone(v).map_or_else(
        || str_or_empty(v),
        |points| Ok(points.into_iter().map(shown).collect()),
    )
}

/// `int(v.get(key) or 0)`.
fn count(v: &Value, key: &str) -> Result<BigInt, String> {
    let held = at(v, key);
    if truthy(&held) {
        py_int(&held)
    } else {
        Ok(BigInt::ZERO)
    }
}

/// The typed asks of a delivered run's record: missed, of how many, and how many could not be checked.
pub type Asks = (BigInt, BigInt, BigInt);

/// `asks_of` as numbers.
pub fn asks_tally(fr: &Value) -> Result<Option<Asks>, String> {
    if get(fr, "").is_none() {
        return Ok(None);
    }
    let caveats = mappings(fr, "requirement_caveats")?;
    let Some(measured) = caveats.iter().find(|c| at(c, "kind") == MEASURED_VERDICT) else {
        return Ok(None);
    };
    let got = at(measured, "asks");
    if get(&got, "").is_some() && count(&got, "total")? > BigInt::ZERO {
        return Ok(Some((
            count(&got, "missed")?,
            count(&got, "total")?,
            count(&got, "unchecked")?,
        )));
    }
    let mut typed = 0;
    for row in mappings(measured, "missed")? {
        let asked = words(&at(&row, "key"))?.starts_with("asked_");
        if asked {
            let label = words(&at(&row, "label"))?;
            typed += i32::from(!DEFAULT_LEADS.iter().any(|lead| label.starts_with(lead)));
        }
    }
    Ok((typed > 0).then(|| (typed.into(), BigInt::ZERO, BigInt::ZERO)))
}

fn int(n: &BigInt) -> Value {
    i64::try_from(n).map_or_else(|_| json!({ "$int": n.to_string() }), |n| json!(n))
}

/// Port of `asks_of`: the typed asks a delivered run's record carries, None with none typed.
pub fn asks_of(fr: Option<Value>) -> Result<Option<Value>, String> {
    Ok(
        asks_tally(&fr.unwrap_or_default())?.map(|(missed, total, unchecked)| {
            let mut out = json!({ "missed": int(&missed), "total": int(&total) });
            if unchecked != BigInt::ZERO {
                out["unchecked"] = int(&unchecked);
            }
            out
        }),
    )
}

/// `review_outcome_of`: the review outcome of a stored record, None when none applies.
pub fn outcome_of(fr: &Value) -> Result<Option<&'static str>, String> {
    if get(fr, "").is_none() {
        return Ok(None);
    }
    let caveats = mappings(fr, "requirement_caveats")?;
    let mut kinds = Vec::new();
    for c in &caveats {
        let kind = at(c, "kind");
        if let unhashable @ ("list" | "dict" | "set") = type_name(&kind) {
            return Err(format!("TypeError: unhashable type: '{unhashable}'"));
        }
        kinds.push(kind);
    }
    let has = |kind: &str| kinds.iter().any(|k| k == kind);
    let passed = |notes: bool| Some(if notes { "passed_with_notes" } else { "passed" });
    if at(fr, "status") != "succeeded" {
        let wrong = at(fr, "failure_category") == "review_rejected";
        return Ok(wrong.then_some("wrong_problem"));
    }
    if has(GATE_CONCERN) {
        return Ok(Some("delivered_with_concerns"));
    }
    if let Some(measured) = caveats.iter().find(|c| at(c, "kind") == MEASURED_VERDICT) {
        // the measured limits decided: the review's verdict is never read
        let missed = asks_tally(fr)?.is_some_and(|(missed, ..)| missed != BigInt::ZERO);
        return Ok(if missed {
            Some("asks_not_met")
        } else if truthy(&at(measured, NOT_REVIEWED)) {
            Some("delivered_not_reviewed")
        } else if truthy(&at(measured, OPUS_UNMET)) {
            Some("delivered_with_concerns")
        } else if has(REVIEW_INCONCLUSIVE) {
            // a review that did not finish is never "passed", even when the measured limits held
            Some("review_inconclusive")
        } else {
            passed(at(measured, "outcome") == "concerns" || has(WRAPPED_SURFACE))
        });
    }
    let verdict = at(fr, "reviewer_verdict");
    Ok(if has(REVIEW_INCONCLUSIVE) {
        Some("review_inconclusive")
    } else if verdict == "failed" || has(REVIEW_CONCERNS) {
        Some("delivered_with_concerns")
    } else if verdict == "passed" {
        passed(has(WRAPPED_SURFACE))
    } else if get(&at(fr, "repair"), "choice")
        .flatten()
        .is_some_and(|c| c == "standalone")
    {
        // a repaired CAD file is no mesh: no mesh review applies
        None
    } else {
        Some("delivered_not_reviewed")
    })
}

/// Port of `review_outcome_of`.
pub fn review_outcome_of(fr: Option<Value>) -> Result<Option<String>, String> {
    Ok(outcome_of(&fr.unwrap_or_default())?.map(str::to_owned))
}

/// `asks_missed_words`: the typed asks a mesh missed, in the words every place that says them shares.
pub fn asks_words(missed: &BigInt, total: &BigInt, unchecked: &BigInt) -> String {
    let (n, of, one) = (missed, total, BigInt::from(1));
    let u = unchecked.min(n).max(&BigInt::ZERO).clone();
    let things = |k: &BigInt| if *k == one { "thing" } else { "things" };
    let were = |k: &BigInt| if *k == one { "was" } else { "were" };
    if *n <= BigInt::ZERO {
        return String::new();
    }
    if u == BigInt::ZERO {
        return if *of == one && *n == one {
            "the one thing you asked for was not met".to_owned()
        } else if of >= n {
            format!(
                "{n} of the {of} {} you asked for {} not met",
                things(of),
                were(n)
            )
        } else {
            format!("{n} {} you asked for {} not met", things(n), were(n))
        };
    }
    if u < *n {
        let miss = n - &u;
        let of_them = if of >= n {
            format!("{miss} of the {of} things")
        } else {
            format!("{miss} {}", things(&miss))
        };
        return format!(
            "{of_them} you asked for {} not met and {u} could not be checked",
            were(&miss)
        );
    }
    let head = match of.cmp(n) {
        std::cmp::Ordering::Equal if *n == one => "the one thing".to_owned(),
        std::cmp::Ordering::Equal => format!("the {n} things"),
        std::cmp::Ordering::Greater => format!("{n} of the {of} things"),
        std::cmp::Ordering::Less => format!("{n} {}", things(n)),
    };
    format!("{head} you asked for could not be checked")
}

/// Port of `asks_missed_words`.
pub fn asks_missed_words(
    missed: i64,
    total: Option<i64>,
    unchecked: Option<i64>,
) -> Result<String, String> {
    let [total, unchecked] = [total, unchecked].map(|n| n.unwrap_or_default().into());
    Ok(asks_words(&missed.into(), &total, &unchecked))
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn a_mesh_nobody_reviewed_never_passes() {
        let of = |fr: Value| outcome_of(&fr).unwrap();
        assert_eq!(
            of(json!({ "status": "succeeded" })),
            Some("delivered_not_reviewed")
        );
        assert_eq!(
            of(json!({ "status": "succeeded", "reviewer_verdict": "passed" })),
            Some("passed")
        );
        let missed = json!({ "kind": "measured_verdict", "asks": { "missed": 1, "total": 3 } });
        assert_eq!(
            of(json!({ "status": "succeeded", "requirement_caveats": [missed] })),
            Some("asks_not_met")
        );
        assert_eq!(
            of(json!({ "status": "failed", "failure_category": "review_rejected" })),
            Some("wrong_problem")
        );
    }

    #[test]
    fn asks_are_said_with_their_number() {
        assert_eq!(
            asks_missed_words(1, Some(3), None).unwrap(),
            "1 of the 3 things you asked for was not met"
        );
        assert_eq!(
            asks_missed_words(2, Some(2), Some(2)).unwrap(),
            "the 2 things you asked for could not be checked"
        );
    }
}
