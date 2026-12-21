//! The Rust port of `src/meshpipeline/errors.py` (the parts that take plain data).
//!
//! `FailureClass` is a `str` enum, so in Python a plain string equal to a member's value finds
//! that member's entry in a dict keyed by the enum (same hash, `==` true). Anything else that is
//! hashable finds nothing; an unhashable value (list, dict, set) raises `TypeError` on lookup.

#![forbid(unsafe_code)]

use serde_json::Value;

/// A `FailureClass` member, by its string value.
#[derive(Clone, Copy, PartialEq, Eq, Debug)]
enum FailureClass {
    UserInput,
    DomainRejected,
    NotAuthorized,
    DataIntegrity,
    ProviderTransient,
    ProviderDown,
    DependencyDown,
    Resource,
    Internal,
    WorkerLost,
    NeverStarted,
    ReviewEvidenceMissing,
}

impl FailureClass {
    fn from_value(s: &str) -> Option<Self> {
        Some(match s {
            "user_input" => Self::UserInput,
            "domain_rejected" => Self::DomainRejected,
            "not_authorized" => Self::NotAuthorized,
            "data_integrity" => Self::DataIntegrity,
            "provider_transient" => Self::ProviderTransient,
            "provider_down" => Self::ProviderDown,
            "dependency_down" => Self::DependencyDown,
            "resource" => Self::Resource,
            "internal" => Self::Internal,
            "worker_lost" => Self::WorkerLost,
            "never_started" => Self::NeverStarted,
            "review_evidence_missing" => Self::ReviewEvidenceMissing,
            _ => return None,
        })
    }
}

/// Python's `type(x).__name__` for a value that cannot be hashed, or `None` when it can.
/// Codec markers (`{"$tuple": [...]}` and friends) stand for the Python value they encode.
fn unhashable_type(v: &Value) -> Option<&'static str> {
    match v {
        Value::Array(_) => Some("list"),
        Value::Object(map) if let Some((key, inner)) = vocabulary_rs::port::marker(map) => {
            match key {
                "$tuple" => match inner {
                    Value::Array(items) => items.iter().find_map(unhashable_type),
                    _ => None,
                },
                "$set" => Some("set"),
                "$dict" | "$object" | "$map" => Some("dict"),
                // markers for hashable values: floats (NaN, -0), big ints, bytes, odd strings, paths
                _ => None,
            }
        }
        Value::Object(_) => Some("dict"),
        _ => None,
    }
}

/// The dict lookup `fc in table` / `table.get(fc)`: the member `fc` names, `None` when no key
/// matches, or Python's `TypeError` for an unhashable `fc`.
fn lookup(fc: &Value) -> Result<Option<FailureClass>, String> {
    if let Some(name) = unhashable_type(fc) {
        return Err(format!("TypeError: unhashable type: '{name}'"));
    }
    Ok(match fc {
        Value::String(s) => FailureClass::from_value(s),
        _ => None,
    })
}

/// Python `str.isspace` for one character: Rust's `char::is_whitespace` plus the four
/// information separators U+001C..U+001F, which Python's `str.split()` also splits on.
fn py_space(c: char) -> bool {
    c.is_whitespace() || ('\u{1c}'..='\u{1f}').contains(&c)
}

/// `" ".join(s.split())`: runs of Python whitespace collapsed to one space, ends trimmed.
fn collapse_spaces(s: &str) -> String {
    s.split(py_space)
        .filter(|w| !w.is_empty())
        .collect::<Vec<_>>()
        .join(" ")
}

/// One message as the original writes it: adjacent string literals Python joins.
type Pieces = &'static [&'static str];

const GO_AGAIN: Pieces = &[
    "To go again, say so in this chat, with anything to change first; the new run starts when you press ",
    "Proceed on its card.",
];

/// `_USER_MESSAGES[fc]` and whether `GO_AGAIN` ends it, `None` for the two domain classes (they have their own sentences).
fn user_message(fc: FailureClass) -> Option<(Pieces, bool)> {
    use FailureClass::*;
    Some(match fc {
        ReviewEvidenceMissing => (
            &[
                "The review did not produce findings for all required quality criteria, so the review could not ",
                "verify the mesh. This is on our side, not a problem with your geometry or request. ",
            ],
            true,
        ),
        ProviderTransient => (
            &[
                "Some of our systems were temporarily experiencing issues, so the mesh job did not ",
                "complete. This is on our side, not a problem with your geometry or request. ",
            ],
            true,
        ),
        ProviderDown => (
            &[
                "Opus, which this pipeline depends on, was unavailable, so the mesh job did not ",
                "complete. This is on our side, not a problem with your geometry or request. ",
            ],
            true,
        ),
        DependencyDown => (
            &[
                "Part of our infrastructure could not be reached, so the mesh job did not complete. ",
                "This is a temporary issue on our side, not a problem with your geometry or request. ",
            ],
            true,
        ),
        Resource => (
            &[
                "The mesh job ran into a resource limit on our side before it could finish. This is ",
                "not a problem with your request; if it keeps happening, let us know. ",
            ],
            true,
        ),
        Internal => (
            &[
                "Something went wrong on our side while processing the mesh job. This is not a ",
                "problem with your geometry or request. ",
            ],
            true,
        ),
        NotAuthorized => (
            &[
                "That geometry isn't available on this account, so we couldn't start the mesh ",
                "job. If you expected it to be here, please upload it again.",
            ],
            false,
        ),
        DataIntegrity => (
            &[
                "We couldn't confirm that the stored geometry is exactly the file you approved, ",
                "so we stopped rather than mesh the wrong thing. This is on our side. Please ",
                "upload the geometry again - we apologise for the inconvenience.",
            ],
            false,
        ),
        WorkerLost => (
            &[
                "The worker running this job was lost before it finished, so the run was marked ",
                "failed. This is on our side, not your geometry or request. ",
            ],
            true,
        ),
        NeverStarted => (
            &[
                "No worker picked this run up, so it never started and was marked failed. This is on ",
                "our side, not your geometry or request. ",
            ],
            true,
        ),
        UserInput | DomainRejected => return None,
    })
}

/// `_DOMAIN_MESSAGES[fc]`: (lead, next step) for the two classes whose reason reaches the user.
fn domain_message(fc: FailureClass) -> Option<(Pieces, Pieces)> {
    match fc {
        FailureClass::UserInput => Some((
            &["This run could not start because of the upload, not our systems"],
            &["Upload the file again and start a new run."],
        )),
        FailureClass::DomainRejected => Some((
            &[
                "This geometry cannot be meshed as it is - the problem is in the geometry file, not our ",
                "systems",
            ],
            &["Fix the geometry and upload it again."],
        )),
        _ => None,
    }
}

/// Port of `user_message_for` (`src/meshpipeline/errors.py:298`).
///
/// `reason` defaults to `""` in the source. It is folded in only for the domain classes.
pub fn user_message_for(fc: serde_json::Value, reason: String) -> Result<String, String> {
    let member = lookup(&fc)?;
    if let Some((lead, next_step)) = member.and_then(domain_message) {
        let (lead, next_step) = (lead.concat(), next_step.concat());
        let r = collapse_spaces(&reason);
        let r = r.trim_end_matches('.');
        return Ok(if r.is_empty() {
            format!("{lead}. {next_step}")
        } else {
            format!("{lead}: {r}. {next_step}")
        });
    }
    // (a class the original does not know is said as an internal failure)
    let said = member
        .and_then(user_message)
        .or_else(|| user_message(FailureClass::Internal));
    let (words, go_again) = said.unwrap_or_default();
    Ok(words.concat()
        + &if go_again {
            GO_AGAIN.concat()
        } else {
            String::new()
        })
}

/// Port of `failed_reason_for` (`src/meshpipeline/errors.py:311`).
pub fn failed_reason_for(fc: serde_json::Value) -> Result<String, String> {
    use FailureClass::*;
    let reason = match lookup(&fc)? {
        Some(ProviderTransient | ProviderDown | DependencyDown | ReviewEvidenceMissing) => {
            "api_failure"
        }
        Some(DomainRejected) => "mesh_generation",
        Some(
            Resource | Internal | NotAuthorized | DataIntegrity | UserInput | WorkerLost
            | NeverStarted,
        )
        | None => "unhandled",
    };
    Ok(reason.to_owned())
}

#[cfg(test)]
mod tests {
    use super::*;
    use serde_json::json;

    #[test]
    fn a_plain_string_finds_its_member() {
        assert_eq!(
            failed_reason_for(json!("domain_rejected")).unwrap(),
            "mesh_generation"
        );
        assert_eq!(
            failed_reason_for(json!("provider_down")).unwrap(),
            "api_failure"
        );
        assert_eq!(failed_reason_for(json!("nope")).unwrap(), "unhandled");
        assert_eq!(failed_reason_for(json!(null)).unwrap(), "unhandled");
    }

    #[test]
    fn unhashable_values_raise_type_error() {
        assert_eq!(
            failed_reason_for(json!([])).unwrap_err(),
            "TypeError: unhashable type: 'list'"
        );
        assert_eq!(
            user_message_for(json!({}), String::new()).unwrap_err(),
            "TypeError: unhashable type: 'dict'"
        );
        assert!(failed_reason_for(json!({"$tuple": [1, "a"]})).is_ok());
        assert!(failed_reason_for(json!({"$tuple": [[1]]})).is_err());
        assert_eq!(
            failed_reason_for(json!({"$num": "NaN"})).unwrap(),
            "unhandled"
        );
        assert!(failed_reason_for(json!({"$object": {"$x": 1}})).is_err());
    }

    #[test]
    fn the_domain_reason_is_folded_in_tidied() {
        assert_eq!(
            user_message_for(
                json!("user_input"),
                "  expired \u{1c} after\n30 days.. ".into()
            )
            .unwrap(),
            "This run could not start because of the upload, not our systems: expired after 30 days. Upload the file again and start a new run."
        );
        assert_eq!(
            user_message_for(json!("user_input"), " . ".into()).unwrap(),
            "This run could not start because of the upload, not our systems. Upload the file again and start a new run."
        );
    }

    #[test]
    fn system_classes_ignore_the_reason() {
        let said = user_message_for(json!("internal"), String::new()).unwrap();
        assert!(said.ends_with("Proceed on its card."));
        assert_eq!(
            user_message_for(json!("internal"), "secret bucket".into()).unwrap(),
            said
        );
        assert_eq!(user_message_for(json!(42), String::new()).unwrap(), said);
    }
}
