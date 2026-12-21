//! The Rust port of `src/meshpipeline/agents/intake/recommendation.py`: the engines compatible with what the user
//! described, from the declared capabilities; a recommendation is never a selection.

#![forbid(unsafe_code)]

use serde_json::{Value, json};
use vocabulary_rs::port::str_or_empty;

const REQUEST_PHRASES: &str = "which engine|which engines|what engine|what engines|which mesher|which meshers|what mesher|\
    what meshers|which solver can mesh|which tool can mesh|recommend an engine|recommend a engine|\
    recommend engine|recommend engines|recommend a mesher|recommend an mesher|recommend mesher|\
    recommend one|recommend something|recommendation|recommendations|compatible engine|\
    compatible engines|compatible mesher|compatible meshers|compare engine|compare engines|\
    compare the engine|compare the engines|compare mesher|compare meshers|what alternative|\
    what alternatives|which alternative|which alternatives|any alternative|any alternatives|\
    other engine|other engines|other mesher|other meshers|list the compatible|list compatible|\
    engine options|meshing options|what else could|what else can|which else can|suggest an engine|\
    suggest a mesher|suggest an alternative";
const UNAUTHORIZED_GUIDANCE: &str = concat!(
    "Recommendation mode is NOT authorized for this turn: the user's latest message did not ask ",
    "which engines are compatible. Do not name or list any alternative engine. Ask them plainly ",
    "whether they would like engine recommendations, and stop there.",
);
const NO_SELECTION: &str = concat!(
    "You have NOT selected anything: do not say an engine 'is selected', do not ask the user to ",
    "confirm one particular engine, and do not call propose_engine_selection, ",
    "preview_selected_admission, submit_requirements or confirm_dispatch in this turn.",
);

/// Port of `recommendation_requested`: whether the message asks which engine to use.
pub fn recommendation_requested(latest_user_message: String) -> Result<bool, String> {
    let t = consent_rs::port::folded_words(&latest_user_message).join(" ");
    Ok(REQUEST_PHRASES.split('|').any(|p| t.contains(p)))
}

/// Port of `recommend_compatible_engines`: each engine that can do this purpose, whether it takes what was declared.
#[expect(clippy::too_many_arguments, reason = "the original's parameters")]
pub fn recommend_compatible_engines(
    purpose: Option<String>,
    input_kind: Option<String>,
    dimensionality: Option<String>,
    patches: Option<Value>,
    engine_params: Option<Value>,
    geometry_facts: Option<Value>,
    authorized: bool,
    geometry_form: Option<String>,
) -> Result<Value, String> {
    if !authorized {
        return Ok(json!({
            "recommendation_authorized": false, "candidates": [], "compatible_engines": [],
            "authorizes_selection": false, "authorizes_submission": false, "guidance": UNAUTHORIZED_GUIDANCE,
        }));
    }
    let (mut candidates, mut compatible, mut needs_other_input) =
        (Vec::new(), Vec::new(), Vec::new());
    for name in registry_rs::port::engine_names()? {
        let r = validation_rs::port::preview_admission(
            Some(name.clone()),
            purpose.clone(),
            input_kind.clone(),
            dimensionality.clone(),
            patches.clone(),
            engine_params.clone(),
            geometry_facts.clone(),
            geometry_form.clone(),
            None,
        )?;
        let impossible = r["verdict"] == "impossible";
        let supported = r["verdict"] == "supported";
        let code = str_or_empty(&r["blocking_rule_code"])?;
        if impossible && code == "purpose_incompatible" {
            continue;
        }
        let label = registry_rs::port::engine_label(name.clone(), false, String::new())?;
        let codes = r
            .get("blocking_rule_codes")
            .filter(|_| impossible)
            .cloned()
            .unwrap_or_else(|| json!([]));
        let why =
            Some(&r["capability_reason"]).filter(|v| v.as_str().is_some_and(|s| !s.is_empty()));
        let reason = why
            .or(r.get("safe_user_message"))
            .cloned()
            .unwrap_or_else(|| json!(""));
        candidates.push(json!({
            "engine": label, "supported": supported, "verdict": r["verdict"], "blocking_rule_codes": codes, "reason": reason,
        }));
        if supported {
            compatible.push(label);
        }
        if impossible
            && ["input_kind_incompatible", "geometry_form_unsupported"].contains(&code.as_str())
        {
            needs_other_input.push(name);
        }
    }
    let guidance = if !compatible.is_empty() {
        [
            "Offer these as engines that LOOK LIKE they suit this case - a suggestion you are ",
            "making, not a complete menu of everything that exists. Say so in those terms ('a ",
            "couple of engines that should suit this', not 'the options' or 'all engines ",
            "available'), and invite the user to name a different one if they have a preference. ",
            "Use ONLY these rows and these reasons - do not add engines, invent reasons, or rank ",
            &format!(
                "by your own knowledge. {NO_SELECTION} Ask which one the user wants and wait for "
            ),
            "their next message, even if exactly one engine is compatible.",
        ]
        .concat()
    } else if !needs_other_input.is_empty() {
        [
            "NO engine can mesh the geometry as it is currently declared. Every engine listed here ",
            "CAN do this purpose but needs a different geometry, and each row's reason names exactly ",
            "which. Put that to the user as the compromise it is: state what they declared, list ",
            "each engine with the geometry it would need, and ask which they want to pursue - ",
            &format!("supplying different geometry, or changing the purpose. {NO_SELECTION} Report only "),
            "these reasons; do not invent a workaround the catalog did not state.",
        ]
        .concat()
    } else {
        [
            "No registered engine can do this purpose at all, and no change of geometry would help. ",
            &format!("Say so plainly and ask what the user wants to do instead. {NO_SELECTION}"),
        ]
        .concat()
    };
    Ok(json!({
        "recommendation_authorized": true, "candidates": candidates, "compatible_engines": compatible,
        "needs_other_input": needs_other_input, "authorizes_selection": false, "authorizes_submission": false,
        "guidance": guidance,
    }))
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn only_an_asked_for_recommendation_lists_engines() {
        assert!(recommendation_requested("Which  ENGINE should I use?".into()).unwrap());
        assert!(!recommendation_requested("the engine bay".into()).unwrap());
        let ask = |authorized| {
            let (p, k) = (Some("external_cfd".into()), Some("body-surface".into()));
            recommend_compatible_engines(p, k, None, None, None, None, authorized, None).unwrap()
        };
        assert_eq!(ask(false)["candidates"], json!([]));
        assert!(!ask(true)["candidates"].as_array().unwrap().is_empty());
    }
}
