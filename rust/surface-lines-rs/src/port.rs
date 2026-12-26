//! The Rust port of `src/meshpipeline/engines/surface_lines.py`: the surface file's one line (SURF-6) and the line of a
//! file that is both sides of a sheet (SURF-20), with their thickness words (contracts/shell_thickness `words`, from
//! shell-thickness-rs). Values cross as the bindings hand them over; `float()` and `.get` are turn-rs's, with Python's
//! errors.

#![forbid(unsafe_code)]

use serde_json::{Value, json};
use shell_thickness_rs::port::words;
use turn_rs::port::{at, number};
use vocabulary_rs::port::truthy;

/// `SURFACE_LINE`.
const SURFACE_LINE: &str = "This file is a surface, not a solid. It is meshed as a shell";
/// `ROUTE_SOLID`.
const ROUTE_SOLID: &str = "sewn into a solid";
/// `SAME_THICKNESS`.
const SAME_THICKNESS: f64 = 0.05;
/// `THICKNESS_VARIES`.
const THICKNESS_VARIES: f64 = 0.05;

/// `x or 0.0`: the value, or a float zero for one Python takes as false.
fn or_zero(v: Value) -> Value {
    if truthy(&v) { v } else { json!(0.0) }
}

/// Port of `line`: THE ONE LINE the user reads, on the stage and on the result.
pub fn line(thickness_mm: Value) -> Result<String, String> {
    if truthy(&thickness_mm) {
        Ok(format!("{SURFACE_LINE}, {} thick.", words(thickness_mm)?))
    } else {
        Ok(format!("{SURFACE_LINE}."))
    }
}

/// `_thick_words(two)`: the measured wall, as one number or as a range.
fn thick_words(two: &Value) -> Result<String, String> {
    let t = or_zero(at(two, "thickness_mm")?);
    let lo = or_zero(at(two, "thickness_lo_mm")?);
    let hi = or_zero(at(two, "thickness_hi_mm")?);
    let (_, low, high) = (number(&t)?, number(&lo)?, number(&hi)?);
    if high > low * (1.0 + THICKNESS_VARIES) {
        return Ok(format!("{} to {}", words(lo)?, words(hi)?));
    }
    words(t)
}

/// Port of `skins_line`: SURF-20's ONE LINE.
pub fn skins_line(surface: Value) -> Result<String, String> {
    let two = or_zero_dict(at(&surface, "two_skins")?);
    let apart = thick_words(&two)?;
    let user = at(&two, "user_mm")?;
    if truthy(&user) {
        let given = number(&user)?;
        let measured = number(&or_zero(at(&two, "thickness_mm")?))?;
        if (given - measured).abs() > SAME_THICKNESS * number(&user)? {
            return Ok(format!(
                "This file is both sides of a {apart} sheet, so its mid-surface is meshed as a shell, at the {} you \
                 gave.",
                words(user)?
            ));
        }
    }
    let low = number(&or_zero(at(&two, "thickness_lo_mm")?))?;
    let high = number(&or_zero(at(&two, "thickness_hi_mm")?))?;
    let thick = if at(&two, "route")? == json!(ROUTE_SOLID) && high > low * (1.0 + THICKNESS_VARIES)
    {
        "each region at its own measured thickness".to_owned()
    } else {
        // `surface.get('thickness_mm') or two['thickness_mm']`
        let own = at(&surface, "thickness_mm")?;
        let mm = if truthy(&own) {
            own
        } else {
            item(&two, "thickness_mm")?
        };
        number(&mm)?;
        format!("{} thick", words(mm)?)
    };
    Ok(format!(
        "This file is both sides of a {apart} sheet, so its mid-surface is meshed as a shell, {thick}."
    ))
}

/// `x or {}`.
fn or_zero_dict(v: Value) -> Value {
    if truthy(&v) { v } else { json!({}) }
}

/// `two[key]` of a dict (`at` has read it as one): Python's KeyError for a key it lacks.
fn item(two: &Value, key: &str) -> Result<Value, String> {
    let got = at(two, key)?;
    if got.is_null() && !has_key(two, key) {
        return Err(format!("KeyError: '{key}'"));
    }
    Ok(got)
}

/// Whether the dict holds the key (a `None` value is held).
fn has_key(two: &Value, key: &str) -> bool {
    ground_plane_rs::port::dict(two).is_some_and(|m| m.contains_key(key))
}
