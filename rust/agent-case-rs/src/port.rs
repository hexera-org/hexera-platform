//! The Rust port of `src/meshpipeline/agents/intake/agent_case.py`: what case the conversation declared - the
//! (purpose, input kind) the user confirmed on the stage, whether a whole thermal model was confirmed, and the case a
//! flow's own words settle when no stage was confirmed.

#![forbid(unsafe_code)]

use geometry_declaration_rs::port as declared;
use purpose_map_rs::port::reading_for_data;
use serde_json::{Value, json};
use turn_rs::port::dicts::{dict_value, items_of};
use turn_rs::port::{at, is_mapping, items, lone};

type R<T> = Result<T, String>;

// lone surrogates: U+D800+k travels inside the port as U+10F800+k, since a Rust str cannot hold one; the words read
// here are matched, never given back

const LONE: u32 = 0x10F800;
const SURROGATE: u32 = 0xD800;
const REFUSED: &str = "ValueError: a str holding U+10F800..U+10FFFF is not read by this port";

/// Every str of a value, dict keys too, through `f` (a dict whose keys stop being strs crosses as `$dict`).
fn walk(v: Value, f: &dyn Fn(Value) -> R<Value>) -> R<Value> {
    if v.is_string() || lone(&v).is_some() {
        return f(v);
    }
    if let Some(pairs) = items_of(&v) {
        let pairs = pairs
            .into_iter()
            .map(|(k, x)| Ok((walk(k, f)?, walk(x, f)?)));
        return Ok(dict_value(pairs.collect::<R<_>>()?));
    }
    Ok(match v {
        Value::Array(a) => Value::Array(a.into_iter().map(|x| walk(x, f)).collect::<R<_>>()?),
        Value::Object(m) => Value::Object(
            m.into_iter()
                .map(|(k, x)| Ok((k, walk(x, f)?)))
                .collect::<R<_>>()?,
        ),
        other => other,
    })
}

/// A value from the bindings with each lone surrogate carried; a str holding the carried range itself is refused.
fn unlone(v: Value) -> R<Value> {
    let refused = |t: &str| t.chars().any(|c| u32::from(c) >= LONE);
    walk(v, &|s| match lone(&s) {
        Some(points) => Ok(json!(
            points.into_iter().filter_map(carry).collect::<String>()
        )),
        None if s.as_str().is_some_and(refused) => Err(REFUSED.into()),
        None => Ok(s),
    })
}

/// A code point as the port carries it.
fn carry(p: u32) -> Option<char> {
    char::from_u32(p + u32::from((SURROGATE..0xE000).contains(&p)) * (LONE - SURROGATE))
}

/// `(purpose, input kind)` a flow's words settle, else ("", "").
fn words_case(state_messages: &Value) -> Result<(String, String), String> {
    let said: Vec<Value> = items(state_messages)?
        .into_iter()
        .filter(is_mapping)
        .collect();
    let reading = reading_for_data(json!(said))?;
    let topology = at(&reading, "topology")?;
    if at(&reading, "route")? == "flow" && (topology == "external" || topology == "internal") {
        let topology = topology.as_str().unwrap_or_default();
        return Ok((format!("{topology}_cfd"), "body-surface".to_owned()));
    }
    Ok((String::new(), String::new()))
}

/// Port of `case_from_words`: (purpose, input kind) a flow's words settle on their own, else ("", "").
pub fn case_from_words(state_messages: Value) -> Result<Value, String> {
    let (purpose, kind) = words_case(&unlone(state_messages)?).unwrap_or_default();
    Ok(json!({ "$tuple": [purpose, kind] }))
}

/// Port of `declared_case`: (purpose, input kind) as the user confirmed them on the stage, or None.
pub fn declared_case(state_messages: Value) -> Result<Option<Value>, String> {
    declared::declared_case(Some(unlone(state_messages)?))
}

/// Port of `thermal_declared`: whether a whole thermal model was confirmed, and the declared case still stands.
pub fn thermal_declared(state_messages: Value) -> Result<bool, String> {
    let said = unlone(state_messages)?;
    Ok(declared::thermal_declared(Some(said.clone()))?
        && declared::declared_case(Some(said))?.is_some())
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn words_that_settle_nothing_rank_nothing() {
        let said = json!([{"role": "user", "content": "hello"}]);
        assert_eq!(
            case_from_words(said.clone()).unwrap(),
            json!({"$tuple": ["", ""]})
        );
        assert!(!thermal_declared(said).unwrap());
        assert_eq!(
            case_from_words(json!(5)).unwrap(),
            json!({"$tuple": ["", ""]})
        );
    }
}
