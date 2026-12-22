//! The Rust port of `src/meshpipeline/agents/intake/agent_tools.py`: submit_requirements' own argument names, as the
//! tool schema declares them. The schemas themselves (`INTAKE_TOOLS` and the two chat tools) stay Python constants.

#![forbid(unsafe_code)]

use serde_json::{Value, json};

/// The properties of submit_requirements' parameters, in the schema's order.
const SUBMIT_PROPERTIES: [&str; 19] = [
    "domain",
    "request_txt",
    "review_brief_txt",
    "patches",
    "port_details_note",
    "requested_extents",
    "flow_axis",
    "reference_length_m",
    "repair_goal",
    "requirements_strict",
    "mesh_engine",
    "engine_source",
    "dimensionality",
    "purpose",
    "input_kind",
    "engine_params",
    "mesh_fidelity",
    "user_note_quotes",
    "preview_token",
];

/// Port of `submit_fields`: submit_requirements' argument names, less the single-use preview token.
pub fn submit_fields() -> Result<Value, String> {
    let names: Vec<&str> = SUBMIT_PROPERTIES
        .into_iter()
        .filter(|k| *k != "preview_token")
        .collect();
    Ok(json!({ "$tuple": names }))
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn the_token_is_not_a_field() {
        let fields = submit_fields().unwrap();
        let names = fields["$tuple"].as_array().unwrap();
        assert_eq!(names.len(), 18);
        assert!(!names.contains(&json!("preview_token")));
    }
}
