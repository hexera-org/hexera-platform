//! The Rust port of `src/meshpipeline/render/stage_look_nodes.py`: which look a pipeline node carries - Opus's view of
//! its own build's step (render/stage_looks), the part's for the CAD steps.

#![forbid(unsafe_code)]

use build_graph_detail_rs::port::{each, set};
use serde_json::Value;
use turn_rs::port::{at, at_or, py_str, text_at};
use vocabulary_rs::port::truthy;

/// `PART`: the CAD steps' looks (CAD in, Check, Repair) are the part's, not a build's.
const PART: &str = "part";
/// `STEPS`: a look's step -> the kinds of node it pictures.
const STEPS: [(&str, &[&str]); 6] = [
    ("cad", &["cad", "check", "repair"]),
    ("surface", &["surface"]),
    ("volume", &["volume"]),
    ("layers", &["layers"]),
    ("far_field", &["far_field"]),
    ("quality", &["quality", "review", "fix"]),
];

/// Port of `attach`: each node's `look` (in place).
pub fn attach(nodes: &mut Value, looks: &Value) -> Result<(), String> {
    each(nodes, |n| {
        let kind = py_str(&at(n, "kind")?)?;
        let step = STEPS
            .iter()
            .find(|(_, kinds)| kinds.contains(&kind.as_str()))
            .map(|(step, _)| *step);
        let own = if step == Some("cad") {
            PART.to_owned()
        } else {
            text_at(n, "build")?
        };
        let got = at_or(&at_or(looks, &own)?, step.unwrap_or_default())?;
        if truthy(&got) {
            set(n, "look", got)?;
        }
        Ok(())
    })
}

/// Port of `attach_data`: `attach`, with the nodes it filled returned.
pub fn attach_data(nodes: &mut Value, looks: Option<Value>) -> Result<Value, String> {
    attach(nodes, &looks.unwrap_or_default())?;
    Ok(nodes.clone())
}

#[cfg(test)]
mod tests {
    use super::*;
    use serde_json::json;

    #[test]
    fn the_cad_steps_take_the_parts_look_and_the_rest_their_builds() {
        let mut nodes = json!([{"kind": "check", "build": "b1"}, {"kind": "volume", "build": "b1"},
                               {"kind": "export", "build": "b1"}, {"kind": "surface"}]);
        let looks = json!({"part": {"cad": {"dir": [1, 0, 0]}}, "b1": {"volume": {"dir": [0, 1, 0]}, "cad": 1}});
        attach(&mut nodes, &looks).unwrap_or_default();
        assert_eq!(nodes[0]["look"], json!({"dir": [1, 0, 0]}));
        assert_eq!(nodes[1]["look"], json!({"dir": [0, 1, 0]}));
        assert!(nodes[2].get("look").is_none() && nodes[3].get("look").is_none());
    }

    #[test]
    fn looks_that_are_not_a_mapping_fail_as_python_does() {
        let mut nodes = json!([{"kind": "surface", "build": "b1"}]);
        let got = attach(&mut nodes, &json!(["b1"]));
        assert_eq!(
            got,
            Err("AttributeError: 'list' object has no attribute 'get'".to_owned())
        );
    }
}
