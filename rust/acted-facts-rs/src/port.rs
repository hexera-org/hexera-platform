//! The Rust port of `src/meshpipeline/engines/acted_facts.py`: the run's own facts the notes' acts are told against
//! (NOTE-15) - the engine an attempt meshes with, the ladder's attempts, the flow topology of the purpose, the
//! conditions the user confirmed - and what the user's model sets a part to be meshed as (NOTE-spec25).

#![forbid(unsafe_code)]

use serde_json::{Map, Value, json};
use turn_rs::port::dicts::{dict_value, items_of};
use turn_rs::port::{at, at_or, is_mapping, items, str_or_empty, text_at};
use vocabulary_rs::port::truthy;

type R<T> = Result<T, String>;

/// engines/fea_review `FEA_PURPOSE`.
const FEA_PURPOSE: &str = "structural";

/// `str.isspace()` of one character.
fn space(c: char) -> bool {
    c.is_whitespace() || ('\u{1c}'..='\u{1f}').contains(&c)
}

/// The facts read inside `facts_of`'s `try`: each lands as it is read, and the first that raises ends the reading.
fn read_into(out: &mut Map<String, Value>, s: &Value) -> R<()> {
    let ladder = at(s, "engine_ladder")?;
    let ladder = if is_mapping(&ladder) {
        ladder
    } else {
        json!({})
    };
    let mut attempts = Vec::new();
    for a in items(&at_or(&ladder, "attempts")?)? {
        if let Some(pairs) = items_of(&a).filter(|_| is_mapping(&a)) {
            attempts.push(dict_value(pairs));
        }
    }
    out.insert("attempts".into(), Value::Array(attempts));
    let purpose = text_at(s, "purpose")?;
    let fea = !purpose.is_empty() && purpose.trim_matches(space) == FEA_PURPOSE;
    let topology = if fea {
        "fea".to_owned()
    } else {
        purposes_rs::port::topology_of(purpose)?
    };
    out.insert("topology".into(), json!(topology));
    let patches = at(s, "intake_patches")?;
    let patches = if truthy(&patches) { patches } else { json!([]) };
    let conditions = flow_conditions_rs::port::read(text_at(s, "request_txt")?, Some(patches))?;
    out.insert("conditions".into(), conditions.unwrap_or_default());
    out.insert("model".into(), model_facts(at(s, "model_spec")?)?);
    Ok(())
}

/// Port of `facts_of` (`src/meshpipeline/engines/acted_facts.py:22`).
///
/// `engine` defaults to `""` in the source.
pub fn facts_of(state: Option<Value>, engine: String) -> Result<Value, String> {
    let s = state.filter(is_mapping).unwrap_or_else(|| json!({}));
    let named = if engine.is_empty() {
        str_or_empty(&at(&s, "engine")?)?
    } else {
        engine
    };
    let mut out = Map::new();
    let engine = display_names_rs::port::lower(named.trim_matches(space));
    out.insert("engine".into(), json!(engine));
    out.insert("attempts".into(), json!([]));
    out.insert("topology".into(), json!(""));
    out.insert("conditions".into(), Value::Null);
    // (a fact not read is an act not claimed)
    let _ = read_into(&mut out, &s);
    Ok(Value::Object(out))
}

/// What `model_facts` reads inside its `try`.
fn model_of(spec: &Value) -> R<Value> {
    let mut kinds: Vec<String> = if is_mapping(spec) {
        spec_file_rs::port::treated(spec)?
            .into_iter()
            .map(|(_, t)| t)
            .collect()
    } else {
        Vec::new()
    };
    kinds.sort();
    kinds.dedup();
    if kinds.is_empty() {
        return Ok(json!({}));
    }
    let mut quotes = Vec::new();
    for r in items(&at(spec, "brief")?)? {
        if !is_mapping(&r) {
            continue;
        }
        let mut treats = false;
        for s in items(&at(&r, "set")?)? {
            if is_mapping(&s) && str_or_empty(&at_or(&s, "path")?)?.ends_with(".treatment") {
                treats = true;
                break;
            }
        }
        if treats {
            quotes.push(text_at(&r, "quote")?);
        }
    }
    let quotes: Vec<String> = quotes
        .into_iter()
        .filter(|q| !q.trim_matches(space).is_empty())
        .collect();
    Ok(json!({"kinds": kinds, "quotes": quotes}))
}

/// Port of `model_facts` (`src/meshpipeline/engines/acted_facts.py:43`).
pub fn model_facts(spec: Value) -> Result<Value, String> {
    // (a fact not read is an act not claimed)
    Ok(model_of(&spec).unwrap_or_else(|_| json!({})))
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn a_structural_purpose_is_fea() {
        let got = facts_of(Some(json!({"purpose": "structural "})), " GMSH ".into()).unwrap();
        assert_eq!(got["engine"], "gmsh");
        assert_eq!(got["topology"], "fea");
    }

    #[test]
    fn a_state_that_is_no_dict_has_no_facts() {
        let got = facts_of(Some(json!([1])), String::new()).unwrap();
        assert_eq!(got["engine"], "");
        assert_eq!(got["conditions"], Value::Null);
    }
}
