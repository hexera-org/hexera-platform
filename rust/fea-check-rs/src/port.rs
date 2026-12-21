//! The Rust port of `src/meshpipeline/application/fea_check.py`: what the stage reads off a check's facts - how many
//! bodies the scout found, whether a closed solid can be read, and which findings of the clean check are problems.

#![forbid(unsafe_code)]

use std::collections::BTreeSet;

use ground_plane_rs::port::{iterate, type_name};
use num_bigint::BigInt;
use said_kind_rs::port::get;
use serde_json::{Value, json};
use turn_rs::port::{py_int, py_str};
use unit_clarification_rs::port::lower;
use vocabulary_rs::port::{str_or_empty, truthy};

/// `_BREP_FORMATS`: a Rhino model is read as CAD.
const BREP_FORMATS: [&str; 6] = ["step", "stp", "iges", "igs", "brep", "3dm"];

/// `v.get(key)`, None where the key is not there.
fn at(v: &Value, key: &str) -> Result<Value, String> {
    let held = get(v, key);
    let held = held.ok_or_else(|| {
        format!(
            "AttributeError: '{}' object has no attribute 'get'",
            type_name(v)
        )
    })?;
    Ok(held.cloned().unwrap_or_default())
}

/// `v or {}`.
fn or_empty(v: Value) -> Value {
    if truthy(&v) { v } else { json!({}) }
}

/// Port of `body_count`: how many solid bodies the scout found; None unknown.
pub fn body_count(facts: Option<Value>) -> Result<Option<Value>, String> {
    Ok(bodies(&or_empty(facts.unwrap_or_default()))?
        .map(|n| i64::try_from(&n).map_or_else(|_| json!({ "$int": n.to_string() }), |n| json!(n))))
}

fn bodies(facts: &Value) -> Result<Option<BigInt>, String> {
    let n = at(facts, "solids")?;
    if n.is_null() {
        return Ok(None);
    }
    match py_int(&n) {
        Ok(n) => Ok(Some(n)),
        Err(e) if e.starts_with("TypeError: ") || e.starts_with("ValueError: ") => Ok(None),
        Err(e) => Err(e),
    }
}

/// Whether the file is CAD the clean check read as CAD, by the facts and their `validity`.
fn brep(facts: &Value, validity: &Value) -> Result<bool, String> {
    let format = lower(&str_or_empty(&at(facts, "source_format")?)?);
    Ok(BREP_FORMATS.contains(&format.as_str()) && at(validity, "kind")? != "triangles")
}

/// The codes of the clean check's errors.
fn errors(validity: &Value) -> Result<BTreeSet<String>, String> {
    let reasons = at(validity, "reasons")?;
    let mut out = BTreeSet::new();
    let listed = if truthy(&reasons) {
        iterate(&reasons)?
    } else {
        Vec::new()
    };
    for r in listed.iter().filter(|r| get(r, "").is_some()) {
        let severity = at(r, "severity")?;
        if !truthy(&severity) || py_str(&severity)? == "error" {
            out.insert(py_str(&at(r, "code")?)?);
        }
    }
    Ok(out)
}

/// Port of `has_solid`: whether a closed solid can be read from the file.
pub fn has_solid(facts: Option<Value>) -> Result<bool, String> {
    let f = or_empty(facts.unwrap_or_default());
    let v = or_empty(at(&f, "validity")?);
    let n = bodies(&f)?;
    let brep = brep(&f, &v)?;
    if brep && n.is_some_and(|n| n >= BigInt::from(1)) {
        return Ok(true);
    }
    let kind = at(&v, "kind")?;
    if kind == "unchecked" || kind == "check_failed" || at(&v, "clean")?.is_null() {
        return Ok(true);
    }
    let found = errors(&v)?;
    let open = ["open_shell", "open_boundary", "zero_volume", "flat"]
        .iter()
        .any(|c| found.contains(*c));
    Ok(!(open || !brep && found.contains("non_manifold_edges")))
}

/// `assembly_codes`: closed solids of a CAD assembly passing into each other are its joins, never a problem.
pub fn own_codes(facts: &Value) -> Result<Vec<String>, String> {
    let v = or_empty(at(facts, "validity")?);
    let n = bodies(facts)?;
    let own = brep(facts, &v)? && n.is_some_and(|n| n > BigInt::from(1));
    Ok(if own {
        vec!["bodies_overlap".into()]
    } else {
        Vec::new()
    })
}

/// Port of `assembly_codes`.
pub fn assembly_codes(facts: Option<Value>) -> Result<Value, String> {
    Ok(json!({ "$set": own_codes(&or_empty(facts.unwrap_or_default()))? }))
}

/// Port of `problem_codes`: the clean check's error codes less the assembly's own.
pub fn problem_codes(facts: Option<Value>) -> Result<Value, String> {
    let f = or_empty(facts.unwrap_or_default());
    let mut found = errors(&or_empty(at(&f, "validity")?))?;
    for own in own_codes(&f)? {
        found.remove(&own);
    }
    Ok(json!({ "$set": found }))
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn an_assemblys_overlaps_are_its_joins() {
        let facts = json!({ "solids": 4, "source_format": "STEP", "validity": { "kind": "brep", "clean": false,
            "reasons": [{ "code": "bodies_overlap", "severity": "error" }, { "code": "open_shell" }] } });
        assert_eq!(
            assembly_codes(Some(facts.clone())).unwrap(),
            json!({ "$set": ["bodies_overlap"] })
        );
        assert_eq!(
            problem_codes(Some(facts.clone())).unwrap(),
            json!({ "$set": ["open_shell"] })
        );
        assert!(has_solid(Some(facts)).unwrap());
        assert_eq!(assembly_codes(None).unwrap(), json!({ "$set": [] }));
    }

    #[test]
    fn a_triangle_file_with_an_open_edge_is_no_solid() {
        let facts = json!({ "source_format": "stl", "validity": { "kind": "triangles", "clean": false,
            "reasons": [{ "code": "non_manifold_edges" }] } });
        assert!(!has_solid(Some(facts)).unwrap());
        assert_eq!(body_count(Some(json!({ "solids": "x" }))).unwrap(), None);
    }
}
