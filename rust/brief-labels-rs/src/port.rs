//! The Rust port of `src/meshpipeline/application/brief_labels.py`: the plan card's display labels (purpose, engine,
//! input and detail in words, the loose-surface Input row, the engine named by what the model builds) and the
//! loose-surface words its engine check says. The words are the shared ports': purposes-rs and registry-rs (labels),
//! loose-chat-rs (`input_words`, `meshed_words`), plan-words-rs (`plan_engine_words`), display-names-rs (`str.lower`,
//! `str.capitalize`, whitespace).

#![forbid(unsafe_code)]

use display_names_rs::port::{capitalize, lower, py_space};
use serde_json::{Value, json};
use turn_rs::port::dicts::{dict_value, iterate, py_dict, py_type};
use turn_rs::port::{at, is_mapping, py_str};
use vocabulary_rs::port::truthy;

type R<T> = Result<T, String>;

/// `model_spec.READING_WORDS`: the engine row while the words are read into the model.
const READING_WORDS: &str = "Reading your notes…";
/// `pipeline/enums.DEFAULT_MESH_FIDELITY` (`MeshFidelity.STANDARD`).
const DEFAULT_MESH_FIDELITY: &str = "standard";
/// `pipeline/enums.MeshFidelitySource.USER`.
const USER: &str = "user";
const DEFAULT: &str = "default";
/// The input kinds a mostly-loose model is never called (`_add_display_labels`).
const SOLID_INPUTS: [&str; 2] = ["solid-body", "solid-assembly"];

/// `dict(brief)`: its items in order, with Python's errors (`dict(v or {})` of a truthy value; a falsy one that is
/// no empty container is not iterable).
fn entries(brief: &Value) -> R<Vec<(Value, Value)>> {
    if !truthy(brief) && matches!(brief, Value::Null | Value::Bool(_) | Value::Number(_)) {
        return Err(format!(
            "TypeError: '{}' object is not iterable",
            py_type(brief)
        ));
    }
    py_dict(&Some(brief.clone()))
}

/// `d.get(key)` of a str key.
fn get<'a>(d: &'a [(Value, Value)], key: &str) -> &'a Value {
    d.iter()
        .find(|(k, _)| k.as_str() == Some(key))
        .map_or(&Value::Null, |(_, v)| v)
}

/// `d[key] = v` of a str key: in its place when there, else last.
fn put(d: &mut Vec<(Value, Value)>, key: &str, v: Value) {
    match d.iter_mut().find(|(k, _)| k.as_str() == Some(key)) {
        Some(slot) => slot.1 = v,
        None => d.push((json!(key), v)),
    }
}

/// `set(kinds or ())`'s strs (an unhashable item raises as `set` does).
fn kinds_of(kinds: &Value) -> R<Option<Vec<String>>> {
    if !truthy(kinds) {
        return Ok(None);
    }
    let items = iterate(kinds)
        .ok_or_else(|| format!("TypeError: '{}' object is not iterable", py_type(kinds)))?;
    let mut out = Vec::new();
    for item in items {
        match (&item, py_type(&item)) {
            (Value::String(s), _) => out.push(s.clone()),
            (_, kind @ ("list" | "dict" | "set")) => {
                return Err(format!("TypeError: unhashable type: '{kind}'"));
            }
            _ => {}
        }
    }
    Ok(Some(out))
}

/// `pipeline/enums.fidelity_value_text(effective=..., source=...)`.
fn fidelity_value_text(effective: &Value, source: &str) -> R<String> {
    let text = if truthy(effective) {
        py_str(effective)?
    } else {
        String::new()
    };
    let tier = lower(text.trim_matches(py_space));
    if tier.is_empty() {
        return Ok(String::new());
    }
    let suffix = if source == USER {
        "user requested"
    } else {
        "system default"
    };
    Ok(format!("{} ({suffix})", capitalize(&tier)))
}

/// `_add_display_labels(brief)` on the brief's entries.
fn add_display_labels(brief: &mut Vec<(Value, Value)>) -> R<()> {
    for key in ["purpose", "engine", "input_kind"] {
        let raw = get(brief, key).clone();
        if truthy(&raw) {
            let name = py_str(&raw)?;
            let label = match key {
                "purpose" => purposes_rs::port::purpose_label(name)?,
                "engine" => registry_rs::port::engine_label(name, false, String::new())?,
                _ => purposes_rs::port::input_kind_label(name)?,
            };
            put(brief, &format!("{key}_label"), json!(label));
        }
    }
    let loose = get(brief, "loose_surfaces").clone();
    let solid = get(brief, "input_kind")
        .as_str()
        .is_some_and(|k| SOLID_INPUTS.contains(&k));
    if is_mapping(&loose) && solid {
        let words = loose_chat_rs::port::input_words(loose)?;
        put(brief, "input_kind_label", words);
    }
    if truthy(get(brief, "engine_label")) {
        let named = plan_words_rs::port::plan_engine_words(kinds_of(get(brief, "model_kinds"))?)?;
        if !named.is_empty() {
            put(brief, "engine_label", json!(named));
        }
    }
    if truthy(get(brief, "engine_label")) && truthy(get(brief, "model_reading")) {
        put(brief, "engine_label", json!(READING_WORDS));
    }
    let requested = get(brief, "mesh_fidelity").clone();
    let label = if truthy(&requested) {
        fidelity_value_text(&requested, USER)?
    } else {
        fidelity_value_text(&json!(DEFAULT_MESH_FIDELITY), DEFAULT)?
    };
    put(brief, "mesh_fidelity_label", json!(label));
    Ok(())
}

/// Port of `labelled`: the brief with its display labels.
pub fn labelled(brief: Value) -> Result<Value, String> {
    let mut d = entries(&brief)?;
    add_display_labels(&mut d)?;
    Ok(dict_value(d))
}

/// Port of `loose_said`: how build_checks says a model of loose surfaces is meshed for flow around it, when it says so.
pub fn loose_said(brief: Value) -> Result<Option<String>, String> {
    let loose = at(&brief, "loose_surfaces")?;
    if !truthy(&loose) || py_str(&at(&brief, "purpose")?)? != "external_cfd" {
        return Ok(None);
    }
    // (`meshed_words(str(engine))`; any failure there is None)
    let engine = match py_str(&at(&brief, "engine")?) {
        Ok(e) => e,
        Err(_) => return Ok(None),
    };
    Ok(loose_chat_rs::port::meshed_words(json!(engine))
        .ok()
        .and_then(|v| v.as_str().map(str::to_owned)))
}
