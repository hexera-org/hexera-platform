//! The Rust port of `src/meshpipeline/contracts/mesh_units.py`: the completed mesh's one unit (metres), the unit of the
//! delivered solver decks, and the one sentence every surface says about them. The enum-returning functions stay
//! Python; their `*_value` adapters are ported here.

#![forbid(unsafe_code)]

use serde_json::{Map, Value, json};
use vocabulary_rs::port::{marker, str_or_empty};

const ERROR: &str = "meshpipeline.contracts.mesh_units.MeshUnitsError";

/// `repr(value)`: the bracket-less `str()` of a one-item list.
fn repr(v: &Value) -> Result<String, String> {
    let list = str_or_empty(&json!([v]))?;
    Ok(list[1..list.len() - 1].to_owned())
}

fn type_name(v: &Value) -> &'static str {
    match v {
        Value::Null => "NoneType",
        Value::Bool(_) => "bool",
        Value::Number(n) if n.is_f64() => "float",
        Value::Number(_) => "int",
        Value::String(_) => "str",
        Value::Array(_) => "list",
        Value::Object(m) => match marker(m).map(|(k, _)| k) {
            Some("$num" | "$float") => "float",
            Some("$int") => "int",
            Some("$tuple") => "tuple",
            Some("$set") => "set",
            Some("$bytes") => "bytes",
            _ => "dict",
        },
    }
}

/// A `Mapping`: a plain dict as the bindings send one.
fn mapping(v: &Value) -> Option<&Map<String, Value>> {
    let m = v.as_object()?;
    match marker(m) {
        Some(("$object", inner)) => inner.as_object(),
        Some(_) => None,
        None => Some(m),
    }
}

/// `(record or {}).get(key)`; Python's AttributeError for a truthy value that is no dict.
fn get<'a>(record: &'a Option<Value>, key: &str) -> Result<&'a Value, String> {
    match record {
        Some(v) if !str_or_empty(v)?.is_empty() => {
            let m = mapping(v).ok_or_else(|| {
                format!(
                    "AttributeError: '{}' object has no attribute 'get'",
                    type_name(v)
                )
            })?;
            Ok(m.get(key).unwrap_or(&Value::Null))
        }
        _ => Ok(&Value::Null),
    }
}

/// Port of `validate_completed_mesh_unit_value`: "m", or the error saying why the value is no completed-mesh unit.
pub fn validate_completed_mesh_unit_value(value: Value) -> Result<String, String> {
    match &value {
        Value::String(s) if s == "m" => Ok("m".into()),
        Value::String(_) => Err(format!(
            "{ERROR}: mesh_units={} is not a completed-mesh unit; every engine emits 'm' and a delivered mesh is never rescaled",
            repr(&value)?
        )),
        other => Err(format!(
            "{ERROR}: mesh_units must be the string 'm', not {}",
            type_name(other)
        )),
    }
}

/// Port of `completed_mesh_unit_value`: the unit a manifest states, checked.
pub fn completed_mesh_unit_value(manifest: Option<Value>) -> Result<String, String> {
    let m = manifest
        .as_ref()
        .and_then(mapping)
        .ok_or_else(|| format!("{ERROR}: no mesh manifest to read units from"))?;
    let unit = m.get("mesh_units").ok_or_else(|| {
        format!("{ERROR}: the manifest does not state mesh_units; a completed mesh whose unit is unknown cannot be shown or reviewed")
    })?;
    validate_completed_mesh_unit_value(unit.clone())
}

/// Port of `files_unit`: the unit of the delivered solver decks' lengths ("mm" for the analysis model's decks).
pub fn files_unit(record: Option<Value>) -> Result<String, String> {
    let got = str_or_empty(get(&record, "files_unit")?)?;
    if got == "mm" || got == "m" {
        return Ok(got);
    }
    let routed = !str_or_empty(get(&record, "model_route")?)?.is_empty();
    Ok(if routed { "mm" } else { "m" }.into())
}

/// Port of `export_units_words`: the one sentence about the delivered files' unit.
pub fn export_units_words(
    source_unit: Option<Value>,
    files: Option<String>,
) -> Result<String, String> {
    if files.as_deref() == Some("mm") {
        return Ok(concat!(
            "Lengths in the solver files are in millimetres, the unit set N, mm, t, MPa (density in t/mm3, ",
            "g = 9810 mm/s2), as each file's header says. Places and sizes shown on the check and in the ",
            "result's notes are in millimetres too."
        )
        .into());
    }
    // `LengthUnit(source_unit) if source_unit else None`: a unit's value, else (ValueError) none
    let unit = match source_unit.as_ref() {
        Some(Value::String(s)) if ["m", "mm", "cm", "in"].contains(&s.as_str()) => Some(s.as_str()),
        _ => None,
    };
    let mut said = String::from("Lengths in the delivered files are in metres");
    match unit {
        None => said.push_str(" (converted from your part's own unit)."),
        Some("m") => said.push_str(", the unit your part is in."),
        Some(u) => {
            let words = match u {
                "mm" => "millimetres",
                "cm" => "centimetres",
                _ => "inches",
            };
            // `{scale:g}` of 0.001, 0.01 and 0.0254 is Rust's shortest form too
            let scale = geometry_units_rs::port::scale_to_metres(json!(u))?;
            said.push_str(&format!(
                ": your part is in {words}, so every coordinate is converted (1 {u} = {scale} m)."
            ));
        }
    }
    Ok(said
        + concat!(
            " Places and sizes shown on the check and in the result's notes stay in ",
            "millimetres, as measured on your part. Use consistent units for loads and materials in ",
            "your solver (for example N, m, Pa)."
        ))
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn units_said_once() {
        let mm = export_units_words(Some(json!("mm")), None).unwrap();
        assert!(mm.contains("(1 mm = 0.001 m)"));
        assert!(
            validate_completed_mesh_unit_value(json!("mm"))
                .unwrap_err()
                .contains("mesh_units='mm' is not")
        );
        assert_eq!(
            files_unit(Some(json!({ "model_route": "x" }))).unwrap(),
            "mm"
        );
    }
}
