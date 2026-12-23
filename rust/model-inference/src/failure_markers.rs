//! `adapters/model_inference/failure_markers.py`: the in-band failure markers a role's caller reads.

use crate::errors::CallError;
use crate::model_routing::FailureCategory;

fn rich(c: FailureCategory) -> &'static str {
    use FailureCategory as F;
    match c {
        F::CircuitOpen => "circuit_open",
        F::EmptyResponse => "empty_response",
        F::Timeout => "timeout",
        F::RateLimit => "rate_limit",
        F::Connection => "connection",
        F::ServiceUnavailable => "server_error",
        F::Overload | F::ModelUnavailable => "transient",
        F::Auth
        | F::InsufficientBalance
        | F::InvalidRequest
        | F::ApplicationDefect
        | F::ToolSchema
        | F::PolicyRejection
        | F::InvalidOutput
        | F::QualityFailed => "non_transient",
    }
}

fn minimal(c: FailureCategory) -> &'static str {
    if c == FailureCategory::CircuitOpen {
        "circuit_open"
    } else {
        "unavailable"
    }
}

/// role -> (marker prefix, vocabulary is RICH).
const ROLE_VOCAB: [(&str, &str, bool); 5] = [
    ("builder", "builder", true),
    ("planner", "builder", true),
    ("visual_reviewer", "reviewer", true),
    ("intake", "intake", false),
    // main #651: a spot (engines/shell_spot) reads whether asking again can help, so the shell fixer's marker says which
    ("shell_fixer", "shell_fixer", true),
];

fn roles() -> String {
    let mut r: Vec<&str> = ROLE_VOCAB.iter().map(|x| x.0).collect();
    r.sort_unstable();
    format!(
        "[{}]",
        r.iter()
            .map(|x| py_compat::repr_str(x))
            .collect::<Vec<_>>()
            .join(", ")
    )
}

/// `marker_for(role, category)`.
pub fn marker_for(role: &str, category: FailureCategory) -> Result<String, CallError> {
    let Some((_, prefix, is_rich)) = ROLE_VOCAB.iter().find(|x| x.0 == role) else {
        return Err(CallError::key_error(&format!(
            "role {} does not emit api_failure markers; roles that do: {}",
            py_compat::repr_str(role),
            roles()
        )));
    };
    let reason = if *is_rich {
        rich(category)
    } else {
        minimal(category)
    };
    Ok(format!("<<API_FAILURE:{prefix}_{reason}>>"))
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn prefixes_and_vocabularies() {
        assert_eq!(
            marker_for("planner", FailureCategory::ServiceUnavailable).unwrap(),
            "<<API_FAILURE:builder_server_error>>"
        );
        assert_eq!(
            marker_for("intake", FailureCategory::RateLimit).unwrap(),
            "<<API_FAILURE:intake_unavailable>>"
        );
        assert_eq!(
            marker_for("shell_fixer", FailureCategory::CircuitOpen).unwrap(),
            "<<API_FAILURE:shell_fixer_circuit_open>>"
        );
        assert_eq!(
            marker_for("summarizer", FailureCategory::Timeout)
                .unwrap_err()
                .text,
            "\"role 'summarizer' does not emit api_failure markers; roles that do: ['builder', \
             'intake', 'planner', 'shell_fixer', 'visual_reviewer']\""
        );
        for c in FailureCategory::ALL {
            assert!(marker_for("builder", c).is_ok());
        }
    }
}
