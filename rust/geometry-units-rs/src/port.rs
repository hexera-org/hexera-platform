//! The Rust port of `src/meshpipeline/contracts/geometry_units.py`: a length unit read from the user's words, and
//! each unit's scale to metres. The classes stay Python; `parse_unit` wraps `parse_unit_value` in `LengthUnit`.

#![forbid(unsafe_code)]

use serde_json::{Value, json};
use vocabulary_rs::port::str_or_empty;

/// `repr(value)`: the bracket-less `str()` of a one-item list.
fn repr(v: &Value) -> Result<String, String> {
    let list = str_or_empty(&json!([v]))?;
    Ok(list[1..list.len() - 1].to_owned())
}

/// Port of `parse_unit_value`: "m", "mm", "cm" or "in" for the ways a user writes a unit.
pub fn parse_unit_value(answer: String) -> Result<String, String> {
    let stripped =
        answer.trim_matches(|c: char| c.is_whitespace() || ('\u{1C}'..='\u{1F}').contains(&c));
    // `.lower()`: only ASCII letters lower into an alias, so a token with anything else matches none
    let lowered = stripped.to_lowercase();
    let token = lowered.trim_end_matches('.');
    if token.is_empty() {
        return Err(
            "meshpipeline.contracts.geometry_units.UnitResolutionError: no unit was given".into(),
        );
    }
    let unit = match token {
        "m" | "metre" | "metres" | "meter" | "meters" => "m",
        "mm" | "millimetre" | "millimetres" | "millimeter" | "millimeters" => "mm",
        "cm" | "centimetre" | "centimetres" | "centimeter" | "centimeters" => "cm",
        "in" | "inch" | "inches" => "in",
        _ => {
            let shown = repr(&json!(answer))?;
            return Err(format!(
                "meshpipeline.contracts.geometry_units.UnitResolutionError: {shown} is not one of: metres, millimetres, centimetres, inches"
            ));
        }
    };
    Ok(unit.into())
}

/// Port of `scale_to_metres`: `SCALE_TO_METRES[unit]` (a str equal to a unit's value finds it, as the enum is a str).
pub fn scale_to_metres(unit: Value) -> Result<f64, String> {
    match &unit {
        Value::String(s) => match s.as_str() {
            "m" => return Ok(1.0),
            "mm" => return Ok(1e-3),
            "cm" => return Ok(1e-2),
            "in" => return Ok(0.0254),
            _ => {}
        },
        Value::Array(_) => return Err("TypeError: unhashable type: 'list'".into()),
        Value::Object(m) if !m.contains_key("$tuple") && !m.contains_key("$num") => {
            return Err("TypeError: unhashable type: 'dict'".into());
        }
        _ => {}
    }
    Err(format!("KeyError: {}", repr(&unit)?))
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn units_as_people_write_them() {
        assert_eq!(parse_unit_value(" Millimetres. ".into()).unwrap(), "mm");
        assert_eq!(parse_unit_value("IN".into()).unwrap(), "in");
        assert!(
            parse_unit_value("...".into())
                .unwrap_err()
                .ends_with("no unit was given")
        );
        assert!(
            parse_unit_value("feet".into())
                .unwrap_err()
                .ends_with("'feet' is not one of: metres, millimetres, centimetres, inches")
        );
        assert_eq!(scale_to_metres(json!("in")).unwrap(), 0.0254);
        assert_eq!(scale_to_metres(json!("ft")).unwrap_err(), "KeyError: 'ft'");
    }
}
