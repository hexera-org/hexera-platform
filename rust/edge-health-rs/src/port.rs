//! The Rust port of `src/meshpipeline/cad/edge_health.py`'s pure readers of a stored Health payload: its counts, the
//! places of some findings left out, and the counts in the stage's words.

#![forbid(unsafe_code)]

use std::collections::BTreeSet;

use num_bigint::BigInt;
use said_kind_rs::port::get;
use serde_json::{Map, Value, json};
use turn_rs::port::{py_int, py_str};
use unit_clarification_rs::port::py_dict;
use vocabulary_rs::port::truthy;

/// `SPOT_WORDS`: the clean check's other findings, in the words the stage's legend and the chat use.
const SPOT_WORDS: [(&str, &str); 10] = [
    ("self_intersection", "the surface passes through itself"),
    ("bodies_overlap", "parts pass into each other"),
    ("invalid_brep", "faulty geometry"),
    ("loose_tolerance", "a gap the file papers over"),
    ("degenerate_faces", "a face with no area"),
    ("duplicate_faces", "a face written twice"),
    ("inside_out", "a body turned inside out"),
    ("zero_volume", "a closed sheet with no volume"),
    (
        "inconsistent_orientation",
        "faces that disagree which side is out",
    ),
    (
        "non_manifold_vertices",
        "surfaces that meet at a single point",
    ),
];

/// Port of `counts_of`: the counts a payload carries, the empty ones left out.
pub fn counts_of(payload: Option<Value>) -> Result<Value, String> {
    let counts = payload.as_ref().and_then(|p| get(p, "counts")).flatten();
    let mut out = Map::new();
    for (k, v) in py_dict(&counts.cloned())? {
        if !v.is_null() {
            out.insert(py_str(&k)?, v);
        }
    }
    Ok(Value::Object(out))
}

/// Port of `without_codes`: the places of `codes` left out of the payload, in place; whether any was.
pub fn without_codes(payload: &mut Value, codes: Vec<String>) -> Result<bool, String> {
    let codes: BTreeSet<String> = codes.into_iter().collect();
    let said = |words: &Value| {
        SPOT_WORDS
            .iter()
            .any(|(code, said)| words == said && codes.contains(*code))
    };
    let Some(Value::Array(spots)) = get(payload, "spots")
        .flatten()
        .filter(|_| !codes.is_empty())
    else {
        return Ok(false);
    };
    let mut kept = Vec::new();
    for spot in spots {
        let field = |key: &str| get(spot, key).flatten().cloned().unwrap_or_default();
        let code = field("code");
        let left_out = if truthy(&code) {
            codes.contains(&py_str(&code)?)
        } else {
            said(&field("words"))
        };
        if !left_out {
            kept.push(spot.clone());
        }
    }
    if kept.len() == spots.len() {
        return Ok(false);
    }
    let count = kept.len();
    payload["spots"] = Value::Array(kept);
    let Some(m) = payload.as_object_mut() else {
        return Ok(true);
    };
    let counts = m.entry("counts").or_insert_with(|| json!({}));
    if get(counts, "").is_none() {
        let refused = match ground_plane_rs::port::type_name(counts) {
            "list" => "list indices must be integers or slices, not str".to_owned(),
            kind => format!("'{kind}' object does not support item assignment"),
        };
        return Err(format!("TypeError: {refused}"));
    }
    counts["check_spots"] = json!(count);
    Ok(true)
}

/// Port of `words`: the counts in the stage's own words, "" with none.
pub fn words(counts: Option<Value>) -> Result<String, String> {
    let held = py_dict(&counts)?;
    if held.is_empty() {
        return Ok(String::new());
    }
    let one = BigInt::from(1);
    let count = |key: &str| -> Result<BigInt, String> {
        let v = held.iter().find(|(k, _)| k == key).map(|(_, v)| v);
        v.filter(|v| truthy(v)).map_or(Ok(BigInt::ZERO), py_int)
    };
    let (open, branch, loose) = (count("open")?, count("branching")?, count("loose_faces")?);
    let spots = count("check_spots")?;
    let mut parts = Vec::new();
    for (n, what, after) in [
        (open, "open edge", " (used by one face only)"),
        (branch, "edge", " where more than two faces meet"),
        (loose, "loose face", " (in no solid)"),
        (spots, "other place", " the clean check flagged"),
    ] {
        if n != BigInt::ZERO {
            let s = if n == one { "" } else { "s" };
            parts.push(format!("{} {what}{s}{after}", commas(&n)));
        }
    }
    Ok(if parts.is_empty() {
        "all edges closed, nothing loose".into()
    } else {
        parts.join(", ")
    })
}

/// `f"{n:,}"`.
fn commas(n: &BigInt) -> String {
    let digits = n.magnitude().to_string();
    let mut out = String::from(if n < &BigInt::ZERO { "-" } else { "" });
    for (i, d) in digits.chars().enumerate() {
        if i > 0 && (digits.len() - i).is_multiple_of(3) {
            out.push(',');
        }
        out.push(d);
    }
    out
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn a_findings_places_are_left_out_by_code_or_by_words() {
        let mut p = json!({ "spots": [{ "code": "bodies_overlap" }, { "words": "parts pass into each other" }, { "code": "flat" }], "counts": { "open": 2, "check_spots": 3 } });
        assert!(without_codes(&mut p, vec!["bodies_overlap".into()]).unwrap());
        assert_eq!(
            p,
            json!({ "spots": [{ "code": "flat" }], "counts": { "open": 2, "check_spots": 1 } })
        );
        assert!(!without_codes(&mut p, vec!["bodies_overlap".into()]).unwrap());
        assert!(!without_codes(&mut p, Vec::new()).unwrap());
    }

    #[test]
    fn counts_are_said_in_words() {
        let said = words(Some(
            json!({ "open": 1, "branching": 2, "loose_faces": 20437, "check_spots": 0 }),
        ))
        .unwrap();
        assert_eq!(
            said,
            "1 open edge (used by one face only), 2 edges where more than two faces meet, 20,437 loose faces (in no solid)"
        );
        assert_eq!(
            words(Some(json!({ "x": 0 }))).unwrap(),
            "all edges closed, nothing loose"
        );
        assert_eq!(words(None).unwrap(), "");
    }
}
