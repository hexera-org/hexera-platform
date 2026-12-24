//! The Rust port of `unit_inference` from `src/meshpipeline/application/geometry_check.py` (the rest of that module
//! stays Python): the unit a file that states none most likely is in, as `UnitInference.as_dict()` gives it. What the
//! part is and the inference itself are unit-plausibility-rs's (`expected_from_estimate`, `expected_from_words`,
//! `shape_kind`, `infer_unit` through their `*_data` forms); Python's values (`float()`, `str()`, `.get`) are
//! turn-rs's and ground-plane-rs's.

#![forbid(unsafe_code)]

use serde_json::{Map, Value, json};
use turn_rs::port::{at, at_or, number, str_or_empty};

/// `unit_plausibility.UNIT_WORDS`.
fn unit_words(unit: &str) -> Result<&'static str, String> {
    Ok(match unit {
        "mm" => "millimetres",
        "cm" => "centimetres",
        "m" => "metres",
        "in" => "inches",
        other => return Err(format!("KeyError: {other:?}")),
    })
}

fn truthy(v: &Value) -> bool {
    vocabulary_rs::port::truthy(v)
}

/// A float as the bindings carry it (`{"$num": ...}` for what JSON cannot hold).
fn float_value(x: f64) -> Value {
    if x.is_finite() {
        json!(x)
    } else if x.is_nan() {
        json!({"$num": "NaN"})
    } else if x > 0.0 {
        json!({"$num": "Infinity"})
    } else {
        json!({"$num": "-Infinity"})
    }
}

/// `float(v)` inside `unit_inference`'s `try`: None for the TypeError and ValueError it catches; the rest raises.
fn caught_float(v: &Value) -> Result<Option<f64>, String> {
    match number(v) {
        Ok(x) => Ok(Some(x)),
        Err(e) if e.starts_with("TypeError") || e.starts_with("ValueError") => Ok(None),
        Err(e) => Err(e),
    }
}

/// `max(float(v) for v in size) * 0.001 / float(scale or 0.001)`, None where the `try` catches.
fn longest_of(size: &Value, scale: &Value) -> Result<Option<f64>, String> {
    let sides = match ground_plane_rs::port::iterate(size) {
        Ok(sides) => sides,
        Err(e) if e.starts_with("TypeError") => return Ok(None),
        Err(e) => return Err(e),
    };
    if sides.len() != 3 {
        return Ok(None);
    }
    let mut longest: Option<f64> = None;
    for v in &sides {
        let Some(x) = caught_float(v)? else {
            return Ok(None);
        };
        // (`max` keeps the first of equals and replaces only on `>`)
        longest = Some(match longest {
            Some(m) if x > m => x,
            Some(m) => m,
            None => x,
        });
    }
    let longest = longest.unwrap_or_default();
    let by = if truthy(scale) {
        match caught_float(scale)? {
            Some(by) => by,
            None => return Ok(None),
        }
    } else {
        0.001
    };
    if by == 0.0 {
        return Ok(None); // ZeroDivisionError
    }
    Ok(Some(longest * 0.001 / by))
}

/// `LengthUnit(value)` caught: the unit's value, None for the ValueError.
fn length_unit(value: &Value) -> Option<String> {
    match value {
        Value::String(s) if matches!(s.as_str(), "m" | "mm" | "cm" | "in") => Some(s.clone()),
        _ => None,
    }
}

/// `UnitInference.as_dict()` from the inference's fields (`infer_unit_data`): the fields, then `words`.
fn as_dict(found: &Value) -> Result<Value, String> {
    let field = |k: &str| found.get(k).cloned().unwrap_or_default();
    let unit = str_or_empty(&field("unit"))?;
    let mut said = format!(
        "This reads as {}, {} long - {}?",
        str_or_empty(&field("what"))?,
        unit_plausibility_rs::port::length_words(field("longest_m"))?,
        unit_words(&unit)?
    );
    let (alternative, alternative_m) = (field("alternative"), field("alternative_longest_m"));
    if !alternative.is_null() && !alternative_m.is_null() {
        let alt = str_or_empty(&alternative)?;
        said.push_str(&format!(
            " (In {} it would be {} long.)",
            unit_words(&alt)?,
            unit_plausibility_rs::port::length_in_data(alternative_m, alternative.clone())?
        ));
    }
    let mut out = Map::new();
    for k in [
        "unit",
        "confidence",
        "longest_m",
        "what",
        "why",
        "alternative",
        "alternative_longest_m",
    ] {
        out.insert(k.to_owned(), field(k));
    }
    out.insert("words".to_owned(), json!(said));
    Ok(Value::Object(out))
}

/// Port of `unit_inference` (`src/meshpipeline/application/geometry_check.py:4606`).
///
/// `facts` defaults to `None` in the source.
///
/// `words` defaults to `""` in the source.
pub fn unit_inference(
    proposal: serde_json::Value,
    facts: Option<serde_json::Value>,
    words: String,
) -> Result<Option<serde_json::Value>, String> {
    let facts = facts.unwrap_or_default();
    let size = at(&proposal, "size_mm")?;
    let scale = match at(&proposal, "scale_to_m")? {
        s if truthy(&s) => s,
        _ => at_or(&facts, "scale_to_m")?,
    };
    if !truthy(&size) {
        return Ok(None);
    }
    let Some(longest_file) = longest_of(&size, &scale)? else {
        return Ok(None);
    };
    let part = str_or_empty(&at(&proposal, "part")?)?;
    let expected = match unit_plausibility_rs::port::expected_from_estimate_data(
        json!(part),
        at(&proposal, "real_length_m")?,
    )? {
        Some(e) => Some(e),
        None => {
            unit_plausibility_rs::port::expected_from_words_data(json!(format!("{part}\n{words}")))?
        }
    };
    let flow = if truthy(&at_or(&facts, "fea_measure")?) {
        String::new()
    } else {
        str_or_empty(&at(&proposal, "flow")?)?
    };
    let shape = unit_plausibility_rs::port::shape_kind_data(
        json!(flow),
        size,
        Some(json!(truthy(&at(&proposal, "grounded")?))),
        Some(at(&proposal, "up_axis")?),
    )?;
    let fmt = display_names_rs::port::lower(&str_or_empty(&at_or(&facts, "source_format")?)?);
    let fmt = fmt.trim_start_matches('.');
    let format_unit = matches!(fmt, "glb" | "gltf").then(|| json!("m"));
    let stated = length_unit(&at_or(&facts, "unit_stated_mostly")?).map(Value::String);
    let inferred = unit_plausibility_rs::port::infer_unit_data(
        float_value(longest_file),
        expected,
        shape,
        format_unit,
        stated,
    )?;
    inferred.as_ref().map(as_dict).transpose()
}
