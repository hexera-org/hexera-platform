//! The Rust port of `src/meshpipeline/application/artifact_policy.py`: which output classes a run must produce before
//! it can be called delivered. Whether an engine declares a deliverable is generated from its spec into
//! `port/tables.rs` (`rust/tools/gen_engine_specs.py artifact-policy-rs`).

#![forbid(unsafe_code)]

mod tables;

use serde_json::Value;
use turn_rs::port::dicts as uc;
use turn_rs::port::py_str;
use vocabulary_rs::port::str_or_empty;

/// `ARTIFACT_POLICY_VERSION`, for the approval that binds it.
pub const ARTIFACT_POLICY_VERSION: &str = "artifacts-v2";
const REQUIRED: [&str; 2] = ["mesh_bundle", "viewer_data"];
const OPTIONAL_CLASSES: [&str; 1] = ["mesh"];
const FEA_PURPOSE: &str = "structural";

fn strip(s: &str) -> &str {
    s.trim_matches(|c: char| c.is_whitespace() || ('\u{1C}'..='\u{1F}').contains(&c))
}

fn required(engine: &Value, purpose: Option<&str>) -> Result<&'static [&'static str], String> {
    let name = display_names_rs::port::lower(strip(&str_or_empty(engine)?));
    let delivers = tables::DELIVERS
        .iter()
        .any(|(n, delivers)| *n == name && *delivers);
    Ok(match purpose.map(strip) {
        _ if !delivers => &[],
        Some(FEA_PURPOSE) => &REQUIRED[..1],
        _ => &REQUIRED,
    })
}

/// `{str(c) for c in (delivered_classes or [])}`.
fn have(delivered_classes: &Value) -> Result<Vec<String>, String> {
    if str_or_empty(delivered_classes)?.is_empty() {
        return Ok(Vec::new());
    }
    let kind = uc::py_type(delivered_classes);
    let all = uc::iterate(delivered_classes)
        .ok_or_else(|| format!("TypeError: '{kind}' object is not iterable"))?;
    all.iter().map(py_str).collect()
}

/// Port of `required_output_classes`: what a run must deliver.
pub fn required_output_classes(
    engine: Value,
    purpose: Option<String>,
) -> Result<Vec<String>, String> {
    Ok(required(&engine, purpose.as_deref())?
        .iter()
        .map(|c| (*c).to_owned())
        .collect())
}

/// Port of `is_required_class`.
pub fn is_required_class(
    engine: Value,
    artifact_class: Value,
    purpose: Option<String>,
) -> Result<bool, String> {
    Ok(required(&engine, purpose.as_deref())?.contains(&py_str(&artifact_class)?.as_str()))
}

/// Port of `required_ready`: whether everything required was delivered.
pub fn required_ready(
    engine: Value,
    delivered_classes: Value,
    purpose: Option<String>,
) -> Result<bool, String> {
    let required = required(&engine, purpose.as_deref())?;
    if required.is_empty() {
        return Ok(false);
    }
    let have = have(&delivered_classes)?;
    Ok(required.iter().all(|c| have.iter().any(|h| h == c)))
}

/// Port of `optional_warnings`: the optional classes that were not delivered.
pub fn optional_warnings(delivered_classes: Value) -> Result<Vec<String>, String> {
    let have = have(&delivered_classes)?;
    Ok(OPTIONAL_CLASSES
        .iter()
        .filter(|c| !have.iter().any(|h| h == *c))
        .map(|c| (*c).to_owned())
        .collect())
}

#[cfg(test)]
mod tests {
    use super::*;
    use serde_json::json;

    #[test]
    fn an_fea_mesh_is_never_held_back_for_a_picture() {
        let ready = |got: Value, purpose: &str| {
            required_ready(json!("Gmsh "), got, Some(purpose.into())).unwrap()
        };
        assert!(
            ready(json!(["mesh_bundle"]), "structural")
                && !ready(json!(["mesh_bundle"]), "external_cfd")
        );
        assert!(
            !required_ready(json!("odd"), json!(["mesh_bundle", "viewer_data"]), None).unwrap()
        );
        assert_eq!(optional_warnings(json!(null)).unwrap(), ["mesh"]);
    }
}
