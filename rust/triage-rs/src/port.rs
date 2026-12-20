//! The Rust port of `src/meshpipeline/cad/repair/triage.py` `recommend_dict`: the shadow repair
//! advice for one inspection report, as `recommend(...).to_dict()` gives it. Advice only.

#![forbid(unsafe_code)]

use py_compat::{to_str, truthy};
use serde_json::{Map, Value, json};

const ROUTE_MESH_AS_IS: &str = "mesh_as_is";
const ROUTE_CONSERVATIVE_REPAIR: &str = "conservative_repair";
const ROUTE_MANUAL_CLEANUP: &str = "manual_cleanup";
const ROUTE_ASK_CUSTOMER: &str = "ask_customer";
const ROUTE_ABSTAIN: &str = "abstain";

/// `_REPAIRABLE`.
const REPAIRABLE: [&str; 16] = [
    "wire_gap",
    "small_edge",
    "degenerate_edge",
    "curve_inconsistency",
    "open_shell",
    "duplicate_surface_data",
    "bad_orientation",
    "tolerance_outlier",
    "mesh_overlapping_facets",
    "mesh_edge_through_face",
    "mesh_open_loop",
    "mesh_periodic_surface",
    "mesh_no_volume",
    "mesh_timeout",
    "mesh_probe_error",
    "mesh_other",
];
/// `_NEEDS_JUDGEMENT`.
const NEEDS_JUDGEMENT: [&str; 3] = ["self_intersection", "non_manifold_surface", "small_face"];
/// `_CUSTOMER_MUST_ACT`.
const CUSTOMER_MUST_ACT: [&str; 1] = ["invalid_brep"];
/// `DefectCode` values.
const DEFECT_CODES: [&str; 21] = [
    "invalid_brep",
    "open_shell",
    "wire_gap",
    "small_edge",
    "small_face",
    "degenerate_edge",
    "curve_inconsistency",
    "self_intersection",
    "non_manifold_surface",
    "bad_orientation",
    "tolerance_outlier",
    "duplicate_surface_data",
    "engine_staging_failure",
    "mesh_overlapping_facets",
    "mesh_edge_through_face",
    "mesh_open_loop",
    "mesh_periodic_surface",
    "mesh_no_volume",
    "mesh_timeout",
    "mesh_probe_error",
    "mesh_other",
];
/// `DefectSeverity` values.
const SEVERITIES: [&str; 4] = ["info", "warning", "error", "fatal"];
/// `operations.MAX_DEBRIS_REMOVALS`: the sweep's outer limit.
const MAX_SLIVER_SWEEP: usize = 200;
/// `_MAX_TARGETS`.
const MAX_TARGETS: usize = 20;

/// A Python `dict` built by `dict(value)`: str keys as a map (the only ones looked up), and
/// whether it holds anything at all.
struct PyDict {
    map: Map<String, Value>,
    len: usize,
}

fn type_name(v: &Value) -> &'static str {
    py_compat::type_name(v)
}

/// `hash(key)`: a list or a dict is unhashable.
fn hashable(key: &Value) -> Result<(), String> {
    match type_name(key) {
        "list" | "dict" | "set" => Err(format!("TypeError: unhashable type: '{}'", type_name(key))),
        _ => Ok(()),
    }
}

/// The items of one element of a `dict(sequence)`: `None` when it is not a sequence.
fn element_items(e: &Value) -> Option<Vec<Value>> {
    match e {
        Value::String(s) => Some(s.chars().map(|c| Value::String(c.to_string())).collect()),
        Value::Array(items) => Some(items.clone()),
        Value::Object(m) if py_compat::marker(e).is_none() => {
            Some(m.keys().map(|k| Value::String(k.clone())).collect())
        }
        _ => py_compat::iterate(e).ok(),
    }
}

/// `dict(value)` for a value that is not falsy (the caller's `value or {}` took care of those).
fn to_dict(value: &Value) -> Result<PyDict, String> {
    if let Value::Object(m) = value
        && py_compat::marker(value).is_none()
    {
        return Ok(PyDict {
            map: m.clone(),
            len: m.len(),
        });
    }
    let seq = match value {
        Value::Null | Value::Bool(_) | Value::Number(_) => {
            return Err(format!(
                "TypeError: '{}' object is not iterable",
                type_name(value)
            ));
        }
        _ => py_compat::iterate(value)
            .map_err(|_| format!("TypeError: '{}' object is not iterable", type_name(value)))?,
    };
    let mut map = Map::new();
    let mut seen: Vec<Value> = Vec::new();
    for (i, e) in seq.iter().enumerate() {
        let items = element_items(e).ok_or_else(|| {
            format!(
                "TypeError: cannot convert dictionary update sequence element #{i} to a sequence"
            )
        })?;
        if items.len() != 2 {
            return Err(format!(
                "ValueError: dictionary update sequence element #{i} has length {}; 2 is required",
                items.len()
            ));
        }
        hashable(&items[0])?;
        if let Value::String(k) = &items[0] {
            map.insert(k.clone(), items[1].clone());
        }
        if !seen.contains(&items[0]) {
            seen.push(items[0].clone());
        }
    }
    Ok(PyDict {
        map,
        len: seen.len(),
    })
}

/// `dict(value or {})` as a JSON object (only str keys can cross to JSON).
fn dict_or_empty(value: Option<&Value>) -> Result<Value, String> {
    match value {
        Some(v) if truthy(v) => {
            let d = to_dict(v)?;
            if d.len != d.map.len() {
                return Err("TypeError: keys must be str, int, float, bool or None".into());
            }
            Ok(Value::Object(d.map))
        }
        _ => Ok(json!({})),
    }
}

fn get<'a>(m: &'a Map<String, Value>, k: &str) -> Option<&'a Value> {
    m.get(k)
}

/// `report.get("report") if isinstance(report.get("report"), Mapping) else report`.
fn inner(report: &Map<String, Value>) -> &Map<String, Value> {
    match get(report, "report") {
        Some(Value::Object(m)) if py_compat::marker(&Value::Object(m.clone())).is_none() => m,
        _ => report,
    }
}

fn mapping(v: &Value) -> Option<&Map<String, Value>> {
    match v {
        Value::Object(m) if py_compat::marker(v).is_none() => Some(m),
        _ => None,
    }
}

fn defects(report: &Map<String, Value>) -> Option<&Vec<Value>> {
    match get(inner(report), "defects") {
        Some(Value::Array(items)) => Some(items),
        _ => None,
    }
}

/// `_codes`.
fn codes(report: &Map<String, Value>) -> Vec<String> {
    defects(report).map_or_else(Vec::new, |items| {
        items
            .iter()
            .filter_map(mapping)
            .filter_map(|d| d.get("code").filter(|c| truthy(c)).map(to_str))
            .collect()
    })
}

/// `_severities`.
fn severities(report: &Map<String, Value>) -> Vec<String> {
    defects(report).map_or_else(Vec::new, |items| {
        items
            .iter()
            .filter_map(mapping)
            .filter_map(|d| d.get("severity").filter(|c| truthy(c)).map(to_str))
            .collect()
    })
}

/// `_entities`: from `report["report"]` when it is a mapping holding a list, else the report's own.
fn entities(report: &Map<String, Value>) -> Vec<Map<String, Value>> {
    let nested = get(report, "report").and_then(mapping);
    for candidate in [nested, Some(report)].into_iter().flatten() {
        if let Some(Value::Array(found)) = candidate.get("entities") {
            return found.iter().filter_map(mapping).cloned().collect();
        }
    }
    Vec::new()
}

/// `_has_unattributed_invalid`.
fn has_unattributed_invalid(report: &Map<String, Value>) -> bool {
    defects(report).is_some_and(|items| {
        items.iter().filter_map(mapping).any(|d| {
            d.get("code") == Some(&json!("invalid_brep"))
                && d.get("details")
                    .and_then(mapping)
                    .is_some_and(|x| x.get("reason") == Some(&json!("unattributed")))
        })
    })
}

/// `int(value)` as `defect_from_entity` reads an index: `Ok(false)` where Python raises
/// `ValueError` or `TypeError` (the defect is unreadable), `Err` where it raises anything else.
fn int_ok(v: &Value) -> Result<bool, String> {
    match v {
        Value::Bool(_) => Ok(true),
        Value::Number(n) => match n.as_f64() {
            _ if n.is_i64() || n.is_u64() => Ok(true),
            Some(f) if f.is_nan() => Ok(false),
            Some(f) if f.is_infinite() => {
                Err("OverflowError: cannot convert float infinity to integer".into())
            }
            _ => Ok(true),
        },
        Value::String(s) => {
            let t = py_compat::strip(s);
            let t = t.strip_prefix(['+', '-']).unwrap_or(t);
            let parts: Vec<&str> = t.split('_').collect();
            Ok(!t.is_empty()
                && parts
                    .iter()
                    .all(|p| !p.is_empty() && p.chars().all(|c| c.is_ascii_digit())))
        }
        _ => match py_compat::marker(v) {
            Some(("$int", _)) => Ok(true),
            Some(("$float", Value::String(f))) => match f.as_str() {
                "nan" | "-nan" => Ok(false),
                "inf" | "-inf" => {
                    Err("OverflowError: cannot convert float infinity to integer".into())
                }
                _ => Ok(true),
            },
            _ => Ok(false),
        },
    }
}

/// Whether `defect_from_entity` reads the entity (it returns `None` on `ValueError`/`TypeError`).
fn readable(entity: &Map<String, Value>) -> Result<bool, String> {
    let code = entity.get("code").map_or_else(|| "None".to_owned(), to_str);
    if !DEFECT_CODES.contains(&code.as_str()) {
        return Ok(false);
    }
    let severity = match entity.get("severity").filter(|s| truthy(s)) {
        Some(s) => to_str(s),
        None => "warning".into(),
    };
    if !SEVERITIES.contains(&severity.as_str()) {
        return Ok(false);
    }
    let kind = entity.get("entity_type").filter(|v| !v.is_null());
    let index = entity.get("entity_index").filter(|v| !v.is_null());
    let index_ok = match (kind, index) {
        (Some(_), Some(i)) => int_ok(i)?,
        _ => {
            let whole = entity.get("entity").map_or_else(String::new, to_str);
            let tail = whole.split_once(':').map_or("", |(_, t)| t);
            if tail.is_empty() {
                true
            } else {
                int_ok(&json!(tail))?
            }
        }
    };
    if !index_ok {
        return Ok(false);
    }
    for k in ["measurements", "location"] {
        if dict_or_empty(entity.get(k)).is_err() {
            return Ok(false);
        }
    }
    Ok(true)
}

/// `split(report).judgement` is not empty.
fn any_judgement(report: &Map<String, Value>) -> Result<bool, String> {
    for entity in entities(report) {
        if !readable(&entity)? {
            continue;
        }
        let code = entity.get("code").map(to_str).unwrap_or_default();
        if NEEDS_JUDGEMENT.contains(&code.as_str()) || CUSTOMER_MUST_ACT.contains(&code.as_str()) {
            return Ok(true);
        }
    }
    Ok(false)
}

fn code_is(e: &Map<String, Value>, set: &[&str]) -> bool {
    e.get("code")
        .and_then(Value::as_str)
        .is_some_and(|c| set.contains(&c))
}

/// `_targets`: worst first (a stable sort), at most `_MAX_TARGETS`.
fn targets(entities: &[Map<String, Value>]) -> Result<Vec<Value>, String> {
    let rank = |e: &Map<String, Value>| -> i32 {
        match e
            .get("severity")
            .map_or_else(|| "None".to_owned(), to_str)
            .as_str()
        {
            "fatal" => 3,
            "error" => 2,
            "warning" => 1,
            _ => 0,
        }
    };
    let mut ordered: Vec<&Map<String, Value>> = entities.iter().collect();
    ordered.sort_by_key(|e| -rank(e));
    ordered
        .iter()
        .take(MAX_TARGETS)
        .map(|e| {
            let or = |k: &str, d: Value| e.get(k).cloned().unwrap_or(d);
            Ok(json!({
                "entity": or("entity", json!("")),
                "code": or("code", json!("")),
                "severity": or("severity", json!("")),
                "region": or("region", json!("unknown")),
                "message": or("message", json!("")),
                "measurements": dict_or_empty(e.get("measurements"))?,
                "location": dict_or_empty(e.get("location"))?,
            }))
        })
        .collect()
}

/// `Recommendation(...).to_dict()`.
fn advice(
    route: &str,
    confidence: f64,
    reasons: &[&str],
    evidence: Value,
    abstain: &str,
    profile: &str,
    targets: Vec<Value>,
) -> Value {
    json!({
        "route": route,
        "confidence": confidence,
        "reasons": reasons,
        "evidence": evidence,
        "abstain_reason": abstain,
        "profile": profile,
        "targets": targets,
        "advisor": "repair-v1",
        "shadow": true,
    })
}

/// `bool_env(name, "false")` for a setting read when the caller does not state it.
fn setting(name: &str) -> Result<bool, String> {
    let raw = std::env::var(name).unwrap_or_default();
    let v = py_compat::strip(&raw).to_lowercase();
    match if v.is_empty() { "false" } else { v.as_str() } {
        "true" | "1" | "yes" | "on" => Ok(true),
        "false" | "0" | "no" | "off" => Ok(false),
        _ => Err(format!(
            "ConfigurationError: Environment variable '{name}' must be a boolean - one of true/1/yes/on or false/0/no/off - got {}.",
            py_compat::repr_str(&raw)
        )),
    }
}

/// Port of `recommend_dict` (`src/meshpipeline/cad/repair/triage.py:460`).
pub fn recommend_dict(
    repair_status: String,
    report: Option<Value>,
    target_engine: String,
    review_enabled: Option<bool>,
    fix_small_faces: Option<bool>,
) -> Result<Value, String> {
    let review_on = match review_enabled {
        Some(b) => b,
        None => setting("CAD_REPAIR_REVIEW_ENABLED")?,
    };
    let sweep_on = match fix_small_faces {
        Some(b) => b,
        None => setting("CAD_REPAIR_FIX_SMALL_FACES")?,
    };
    // `dict(report or {})`: only str keys are ever read; any key counts for "is it empty"
    let (payload, held) = match report.as_ref().filter(|r| truthy(r)) {
        Some(r) => {
            let d = to_dict(r)?;
            (d.map, d.len)
        }
        None => (Map::new(), 0),
    };
    let abstain =
        |why: &str, evidence: Value| advice(ROUTE_ABSTAIN, 0.0, &[], evidence, why, "", vec![]);
    if payload.get("service_failure").is_some_and(truthy) {
        return Ok(abstain(
            "the inspection did not complete, so there is no evidence to advise on",
            json!({}),
        ));
    }
    if held == 0 {
        return Ok(abstain("this job has no inspection report", json!({})));
    }
    let status = repair_status;
    if status == "inconclusive" {
        return Ok(abstain("the inspection was inconclusive", json!({})));
    }
    let codes = codes(&payload);
    let entities = entities(&payload);
    let mut distinct: Vec<&String> = codes.iter().collect();
    distinct.sort();
    distinct.dedup();
    let evidence = json!({
        "defect_codes": distinct, "repair_status": status, "target_engine": target_engine,
        "located_entities": entities.len(),
    });
    let review = review_on && any_judgement(&payload)?;
    if status == "clean" && codes.is_empty() && !review {
        return Ok(advice(
            ROUTE_MESH_AS_IS,
            0.9,
            &["the inspection found no defects"],
            evidence,
            "",
            "",
            vec![],
        ));
    }
    let known = |c: &str| {
        REPAIRABLE.contains(&c) || NEEDS_JUDGEMENT.contains(&c) || CUSTOMER_MUST_ACT.contains(&c)
    };
    let mut unknown: Vec<&str> = codes
        .iter()
        .map(String::as_str)
        .filter(|c| !known(c))
        .collect();
    if !unknown.is_empty() {
        unknown.sort_unstable();
        unknown.dedup();
        return Ok(abstain(
            &format!("no rule covers {}", unknown.join(", ")),
            evidence,
        ));
    }
    if severities(&payload).iter().any(|s| s == "fatal") {
        return Ok(advice(
            ROUTE_ASK_CUSTOMER,
            0.85,
            &["the file cannot be read or carries no geometry to mesh"],
            evidence,
            "",
            "",
            vec![],
        ));
    }
    let conservative = |reason: &str, evidence: Value, t: Vec<Value>| {
        advice(
            ROUTE_CONSERVATIVE_REPAIR,
            0.7,
            &[reason],
            evidence,
            "",
            "conservative",
            t,
        )
    };
    let judgement: Vec<Map<String, Value>> = entities
        .iter()
        .filter(|e| code_is(e, &NEEDS_JUDGEMENT))
        .cloned()
        .collect();
    let mut judgement_codes: Vec<&str> = codes
        .iter()
        .map(String::as_str)
        .filter(|c| NEEDS_JUDGEMENT.contains(c))
        .collect();
    judgement_codes.sort_unstable();
    judgement_codes.dedup();
    if !judgement_codes.is_empty() && !review {
        let intersections: Vec<&Map<String, Value>> = entities
            .iter()
            .filter(|e| code_is(e, &["self_intersection"]))
            .collect();
        let located_invalidity = entities.iter().any(|e| code_is(e, &["invalid_brep"]));
        let only_small_face = judgement_codes == ["small_face"];
        let wire_invalidity = judgement_codes
            .iter()
            .all(|c| *c == "self_intersection" || *c == "small_face")
            && !intersections.is_empty()
            && intersections.iter().all(|e| {
                matches!(
                    e.get("kernel_status").and_then(Value::as_str),
                    Some("SelfIntersectingWire" | "IntersectingWires")
                )
            })
            && located_invalidity
            && (!judgement_codes.contains(&"small_face") || sweep_on);
        if wire_invalidity {
            return Ok(conservative(
                "the invalid topology and wire intersection are located, so the bounded global repair can be measured before any sliver cleanup",
                evidence,
                targets(&entities)?,
            ));
        }
        let small_faces: Vec<Map<String, Value>> = entities
            .iter()
            .filter(|e| code_is(e, &["small_face"]))
            .cloned()
            .collect();
        let sweepable = only_small_face
            && sweep_on
            && !small_faces.is_empty()
            && small_faces.len() <= MAX_SLIVER_SWEEP;
        let written: Vec<Map<String, Value>> = entities
            .iter()
            .filter(|e| code_is(e, &REPAIRABLE) && !code_is(e, &["small_edge"]))
            .cloned()
            .collect();
        if !sweepable && only_small_face && !written.is_empty() {
            return Ok(conservative(
                "the located defects are in how the file was written; the sliver faces beside them are left as they are",
                evidence,
                targets(&written)?,
            ));
        }
        if !sweepable {
            let aimed = if judgement.is_empty() {
                &entities
            } else {
                &judgement
            };
            return Ok(advice(
                ROUTE_MANUAL_CLEANUP,
                0.6,
                &["the defects found are questions about intent that no cap can answer"],
                evidence,
                "",
                "manual_review",
                targets(aimed)?,
            ));
        }
        let mut aimed = small_faces;
        aimed.extend(entities.iter().filter(|e| code_is(e, &REPAIRABLE)).cloned());
        return Ok(conservative(
            "every located defect is a measured sliver the bounded sweep can remove and account for, or is in how the file was written",
            evidence,
            targets(&aimed)?,
        ));
    }
    let repairable: Vec<Map<String, Value>> = entities
        .iter()
        .filter(|e| code_is(e, &REPAIRABLE))
        .cloned()
        .collect();
    if !repairable.is_empty() || review {
        return Ok(conservative(
            "every located defect is in how the file was written, not in what the part is",
            evidence,
            targets(&repairable)?,
        ));
    }
    if codes
        .iter()
        .any(|c| CUSTOMER_MUST_ACT.contains(&c.as_str()))
    {
        let reason = if has_unattributed_invalid(&payload) {
            "OpenCASCADE calls the part invalid but attributes it to no entity, so there is nothing for an automatic repair to aim at"
        } else {
            "the part's B-rep is invalid in a way this baseline cannot localise"
        };
        return Ok(advice(
            ROUTE_MANUAL_CLEANUP,
            0.5,
            &[reason],
            evidence,
            "",
            "manual_review",
            targets(&entities)?,
        ));
    }
    if !codes.is_empty() {
        return Ok(conservative(
            "every defect found is in how the file was written, not in what the part is",
            evidence,
            vec![],
        ));
    }
    Ok(abstain(
        &format!(
            "the report is not readable as advice (status {})",
            py_compat::repr_str(&status)
        ),
        evidence,
    ))
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn python_dict_conversion_refuses_as_python_does() {
        assert_eq!(
            to_dict(&json!("ab")).err().unwrap(),
            "ValueError: dictionary update sequence element #0 has length 1; 2 is required"
        );
        assert_eq!(
            to_dict(&json!(5)).err().unwrap(),
            "TypeError: 'int' object is not iterable"
        );
        assert_eq!(
            to_dict(&json!([1])).err().unwrap(),
            "TypeError: cannot convert dictionary update sequence element #0 to a sequence"
        );
        assert_eq!(
            to_dict(&json!([["a", 1], ["a", 2]])).unwrap().map["a"],
            json!(2)
        );
    }

    #[test]
    fn a_clean_report_meshes_as_it_is() {
        let got = recommend_dict(
            "clean".into(),
            Some(json!({"defects": []})),
            "gmsh".into(),
            Some(false),
            Some(false),
        )
        .unwrap();
        assert_eq!(got["route"], json!("mesh_as_is"));
        assert_eq!(got["evidence"]["located_entities"], json!(0));
    }
}
