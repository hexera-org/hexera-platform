//! The Rust port of `src/meshpipeline/application/delivery_manifest.py`: the parcel of one job,
//! built from its artifact rows (already read as entries) and its terminal record.

#![forbid(unsafe_code)]

use ground_plane_rs::port::{dict, iterate, type_name};
use serde_json::{Map, Value, json};
use vocabulary_rs::port::str_or_empty;

/// `DELIVERY_MANIFEST_VERSION`.
const DELIVERY_MANIFEST_VERSION: i64 = 1;

/// `bool(v)`; a value the shared text rule does not read is one that is always true.
fn truthy(v: &Value) -> bool {
    str_or_empty(v).map_or(true, |t| !t.is_empty())
}

/// `hash(v)` raising for what cannot be in a set or a key.
fn hashable(v: &Value) -> Result<(), String> {
    match type_name(v) {
        kind @ ("list" | "dict" | "set") => Err(format!("TypeError: unhashable type: '{kind}'")),
        "tuple" => iterate(v)?.iter().try_for_each(hashable),
        _ => Ok(()),
    }
}

/// A `Mapping`'s items under its str keys.
fn mapping(v: Option<&Value>) -> Option<Map<String, Value>> {
    let v = v?;
    let pairs = v.get("$dict").and_then(Value::as_array);
    match pairs.filter(|_| dict(v).is_none()) {
        Some(pairs) => Some(
            pairs
                .iter()
                .filter_map(|p| Some((p.get(0)?.as_str()?.to_owned(), p.get(1)?.clone())))
                .collect(),
        ),
        None => dict(v).cloned(),
    }
}

/// `dict(value)` for a `Mapping`, `{}` otherwise.
fn as_dict(v: Option<&Value>) -> Map<String, Value> {
    mapping(v).unwrap_or_default()
}

/// `list(x or [])`.
fn list_of(v: Option<&Value>) -> Result<Vec<Value>, String> {
    match v.filter(|x| truthy(x)) {
        Some(x) => iterate(x),
        None => Ok(Vec::new()),
    }
}

/// `obj[key]` for a str key, with Python's error for each kind of `obj`.
fn subscript<'a>(obj: &'a Value, key: &str) -> Result<&'a Value, String> {
    if let Some(m) = dict(obj) {
        return m.get(key).ok_or_else(|| format!("KeyError: '{key}'"));
    }
    Err(match type_name(obj) {
        "str" => "TypeError: string indices must be integers, not 'str'".into(),
        t @ ("list" | "tuple") => {
            format!("TypeError: {t} indices must be integers or slices, not str")
        }
        t => format!("TypeError: '{t}' object is not subscriptable"),
    })
}

/// `dict(value)` for a truthy value: a mapping as it is; a sequence of pairs; Python's errors.
fn to_dict(value: &Value) -> Result<Map<String, Value>, String> {
    if let Some(m) = mapping(Some(value)) {
        return Ok(m);
    }
    let seq = iterate(value)?;
    let mut out = Map::new();
    for (i, e) in seq.iter().enumerate() {
        let pair = iterate(e).map_err(|_| {
            format!(
                "TypeError: cannot convert dictionary update sequence element #{i} to a sequence"
            )
        })?;
        if pair.len() != 2 {
            return Err(format!(
                "ValueError: dictionary update sequence element #{i} has length {}; 2 is required",
                pair.len()
            ));
        }
        hashable(&pair[0])?;
        if let Value::String(k) = &pair[0] {
            out.insert(k.clone(), pair[1].clone());
        }
    }
    Ok(out)
}

/// `a < b` for two sort-key values: str by code point; anything else only when equal values never
/// need ordering (Python raises when it must compare a str with `None`).
fn less(a: &Value, b: &Value) -> Result<bool, String> {
    match (a, b) {
        (Value::String(x), Value::String(y)) => Ok(x < y),
        _ => Err(format!(
            "TypeError: '<' not supported between instances of '{}' and '{}'",
            type_name(a),
            type_name(b)
        )),
    }
}

/// `(a_class, a_key) < (b_class, b_key)`: the first unequal member decides.
fn key_less(a: &(Value, Value), b: &(Value, Value)) -> Result<bool, String> {
    if a.0 != b.0 {
        less(&a.0, &b.0)
    } else if a.1 != b.1 {
        less(&a.1, &b.1)
    } else {
        Ok(false)
    }
}

/// Port of `build_from_entries` (`src/meshpipeline/application/delivery_manifest.py`).
pub fn build_from_entries(
    job_id: String,
    entries: Value,
    final_result: Option<Value>,
) -> Result<Value, String> {
    let fr = match final_result.as_ref().filter(|f| truthy(f)) {
        Some(f) => to_dict(f)?,
        None => Map::new(),
    };
    // sorted(..., key=...): every key is read first (a missing one is a KeyError), then a stable
    // insertion sort compares the next item with the ones before it, as CPython does for short runs
    let mut keyed: Vec<((Value, Value), Value)> = Vec::new();
    for e in iterate(&entries)? {
        let k = (
            subscript(&e, "class")?.clone(),
            subscript(&e, "logical_key")?.clone(),
        );
        let mut at = keyed.len();
        while at > 0 && key_less(&k, &keyed[at - 1].0)? {
            at -= 1;
        }
        keyed.insert(at, (k, e));
    }
    let entries: Vec<Value> = keyed.into_iter().map(|(_, e)| e).collect();
    let lineage = as_dict(fr.get("repair_lineage"));
    let repaired = !lineage.is_empty();
    // the parcel's fields in the order Python evaluates them
    let mut visible = Vec::new();
    for e in &entries {
        if truthy(subscript(e, "customer_visible")?) {
            visible.push(e.clone());
        }
    }
    let mut classes: Vec<String> = Vec::new();
    for e in &entries {
        match subscript(e, "class")? {
            Value::String(c) => classes.push(c.clone()),
            other => {
                return Err(format!(
                    "TypeError: '<' not supported between instances of '{}' and 'str'",
                    type_name(other)
                ));
            }
        }
    }
    classes.sort();
    classes.dedup();
    let mut parcel = Map::new();
    parcel.insert("manifest_version".into(), json!(DELIVERY_MANIFEST_VERSION));
    parcel.insert("job_id".into(), json!(job_id));
    parcel.insert("artifacts".into(), Value::Array(entries));
    parcel.insert("customer_visible".into(), Value::Array(visible));
    parcel.insert(
        "required_ready".into(),
        json!(fr.get("required_ready").is_some_and(truthy)),
    );
    parcel.insert("delivered_classes".into(), json!(classes));
    parcel.insert(
        "missing_outputs".into(),
        Value::Array(list_of(fr.get("missing_outputs"))?),
    );
    parcel.insert(
        "status".into(),
        fr.get("status").cloned().unwrap_or_else(|| json!("")),
    );
    parcel.insert(
        "outcome_code".into(),
        fr.get("outcome_code").cloned().unwrap_or_else(|| json!("")),
    );
    parcel.insert(
        "requirement_caveats".into(),
        Value::Array(list_of(fr.get("requirement_caveats"))?),
    );
    parcel.insert(
        "optional_warnings".into(),
        Value::Array(list_of(fr.get("optional_warnings"))?),
    );
    parcel.insert("built_from_repaired_geometry".into(), json!(repaired));
    let source = if repaired {
        as_dict(lineage.get("original"))
    } else {
        Map::new()
    };
    parcel.insert("repair_lineage".into(), Value::Object(lineage));
    parcel.insert("source_identity".into(), Value::Object(source));
    let gaps = evidence_gaps(Value::Object(parcel.clone()))?;
    parcel.insert("evidence_gaps".into(), json!(gaps));
    Ok(Value::Object(parcel))
}

/// Port of `evidence_gaps` (`src/meshpipeline/application/delivery_manifest.py`).
pub fn evidence_gaps(parcel: Value) -> Result<Vec<String>, String> {
    let p = mapping(Some(&parcel)).ok_or_else(|| {
        format!(
            "AttributeError: '{}' object has no attribute 'get'",
            type_name(&parcel)
        )
    })?;
    let classes = list_of(p.get("delivered_classes"))?;
    classes.iter().try_for_each(hashable)?;
    let has = |c: &str| classes.iter().any(|x| x.as_str() == Some(c));
    let mut gaps = Vec::new();
    if !p.get("required_ready").is_some_and(truthy) {
        gaps.push("the required mesh deliverables are not all ready".to_owned());
    }
    if p.get("built_from_repaired_geometry").is_some_and(truthy) {
        if !has("repaired_cad") {
            gaps.push(
                "this mesh was built from repaired geometry the customer cannot download"
                    .to_owned(),
            );
        }
        if !has("repair_report") {
            gaps.push("geometry was repaired but no report explains what changed".to_owned());
        }
        if !p.get("source_identity").is_some_and(truthy) {
            gaps.push("the repaired delivery does not identify the original upload".to_owned());
        }
    }
    Ok(gaps)
}
