//! The Rust port of `src/meshpipeline/contracts/plan_words.py`: the words a plan's engine and elements are said in.

#![forbid(unsafe_code)]

/// `PLAN_HEX_ENGINE`: the engine of a model that makes bricks.
const PLAN_HEX_ENGINE: &str = "hex mesh (hexahedra where the part sweeps)";
/// `PLAN_HEX_ELEMENTS`.
const PLAN_HEX_ELEMENTS: &str =
    "8-node hexahedra where the part sweeps; tetrahedra where it does not";

/// Port of `tetrahedra_words`: the tetrahedra of an element order.
pub fn tetrahedra_words(order: i64) -> Result<String, String> {
    Ok(match order {
        1 => "4-node (linear) tetrahedra",
        2 => "10-node (quadratic) tetrahedra",
        _ => "tetrahedra",
    }
    .into())
}

/// Port of `plan_engine_words`: the engine as the plan card names it, "" when the stage's own name stands.
pub fn plan_engine_words(kinds: Option<Vec<String>>) -> Result<String, String> {
    let kinds = kinds.unwrap_or_default();
    let has = |kind: &str| kinds.iter().any(|k| k == kind);
    Ok(match (has("solid_hex"), has("shell"), has("solid")) {
        (true, true, _) => "shell and hex mesh",
        (true, false, _) => PLAN_HEX_ENGINE,
        (false, true, true) => "shell and solid mesh",
        _ => "",
    }
    .into())
}

/// Port of `plan_element_words`: the elements of a plan `plan_engine_words` names.
pub fn plan_element_words(kinds: Option<Vec<String>>) -> Result<String, String> {
    let kinds = kinds.unwrap_or_default();
    let has = |kind: &str| kinds.iter().any(|k| k == kind);
    Ok(match (has("solid_hex"), has("solid")) {
        (true, true) => format!("{PLAN_HEX_ELEMENTS}; tetrahedra on the other solid parts"),
        (true, false) => PLAN_HEX_ELEMENTS.into(),
        _ => "plate elements on the shell parts, tetrahedra on the solid parts".into(),
    })
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn a_model_of_bricks_is_never_said_as_tetrahedra() {
        let kinds = |k: &[&str]| Some(k.iter().map(|s| (*s).to_owned()).collect::<Vec<_>>());
        assert_eq!(
            plan_engine_words(kinds(&["solid", "solid_hex"])).unwrap(),
            PLAN_HEX_ENGINE
        );
        assert_eq!(plan_engine_words(kinds(&["shell"])).unwrap(), "");
        assert!(
            plan_element_words(kinds(&["solid", "solid_hex"]))
                .unwrap()
                .ends_with("other solid parts")
        );
        assert_eq!(tetrahedra_words(3).unwrap(), "tetrahedra");
    }
}
