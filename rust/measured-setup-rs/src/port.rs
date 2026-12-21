//! The Rust port of `src/meshpipeline/agents/intake/measured_setup.py`: what the measured part says against an
//! external-flow submission (a symmetry plane on a whole body, a reference length a unit slip away). Python's
//! `float()`, `max()` and `:g` formats are kept as CPython 3.12 applies them.

#![forbid(unsafe_code)]

use ground_plane_rs::port::{dict, digit, floor_of, ground_patch_name, type_name};
use serde_json::{Map, Value, json};
use vocabulary_rs::port::str_or_empty;

const ON_PLANE: f64 = 0.005;
const REFERENCE_TOO_FAR: f64 = 100.0;

/// `x.get(key)` on a dict, Python's AttributeError on anything else.
fn get<'a>(x: &'a Value, key: &str) -> Result<&'a Value, String> {
    let m = dict(x).ok_or_else(|| {
        format!(
            "AttributeError: '{}' object has no attribute 'get'",
            type_name(x)
        )
    })?;
    Ok(m.get(key).unwrap_or(&Value::Null))
}

/// `for v in value`: a list or tuple by its items, a str by its characters, a dict by its keys.
pub fn iterate(v: &Value) -> Result<Vec<Value>, String> {
    match v {
        Value::Array(a) => Ok(a.clone()),
        Value::String(s) => Ok(s.chars().map(|c| json!(c.to_string())).collect()),
        Value::Object(m) if type_name(v) == "tuple" => {
            Ok(m["$tuple"].as_array().cloned().unwrap_or_default())
        }
        Value::Object(m) if dict(v).is_some() => Ok(m.keys().map(|k| json!(k)).collect()),
        other => Err(format!(
            "TypeError: '{}' object is not iterable",
            type_name(other)
        )),
    }
}

/// `(x or "").strip()` where x must be a str when truthy.
fn stripped(x: &Value, what: &str) -> Result<String, String> {
    match x {
        Value::String(s) => Ok(s
            .trim_matches(|c: char| c.is_whitespace() || ('\u{1C}'..='\u{1F}').contains(&c))
            .to_owned()),
        other if str_or_empty(other)?.is_empty() => Ok(what.to_owned()),
        other => Err(format!(
            "AttributeError: '{}' object has no attribute 'strip'",
            type_name(other)
        )),
    }
}

/// `float(x)`: None when Python raises TypeError or ValueError (the callers catch both).
pub fn float(x: &Value) -> Option<f64> {
    match x {
        Value::Bool(b) => Some(f64::from(u8::from(*b))),
        Value::Number(n) => n.as_f64(),
        Value::Object(m) => match m.get("$num").and_then(Value::as_str)? {
            "NaN" => Some(f64::NAN),
            "Infinity" => Some(f64::INFINITY),
            "-Infinity" => Some(f64::NEG_INFINITY),
            "-0" => Some(-0.0),
            _ => None,
        },
        Value::String(s) => {
            // spaces around, any script's decimal digits read as ASCII, single underscores between digits
            let t =
                s.trim_matches(|c: char| c.is_whitespace() || ('\u{1C}'..='\u{1F}').contains(&c));
            let mut ascii = String::new();
            let chars: Vec<char> = t.chars().collect();
            for (i, &c) in chars.iter().enumerate() {
                let d = digit(c);
                if c == '_' {
                    let around = |j: Option<usize>| {
                        j.and_then(|j| chars.get(j))
                            .is_some_and(|c| digit(*c).is_some())
                    };
                    if !(around(i.checked_sub(1)) && around(Some(i + 1))) {
                        return None;
                    }
                } else if let Some(d) = d {
                    ascii.push(char::from(b'0' + d));
                } else if c.is_ascii() {
                    ascii.push(c);
                } else {
                    return None;
                }
            }
            let lower = ascii.to_ascii_lowercase();
            let body = lower.trim_start_matches(['+', '-']);
            if lower.len() - body.len() > 1 || body.starts_with("0x") {
                return None;
            }
            ascii.parse().ok()
        }
        _ => None,
    }
}

/// `max(xs)` as Python takes it: the first, then each later one only when greater (a NaN never is).
fn py_max(xs: &[f64]) -> Option<f64> {
    let (first, rest) = xs.split_first()?;
    Some(rest.iter().fold(*first, |m, x| if *x > m { *x } else { m }))
}

/// `format(x, ".{p}g")`.
pub fn g(x: f64, p: usize) -> String {
    if x.is_nan() {
        return "nan".into();
    }
    if x.is_infinite() {
        return (if x > 0.0 { "inf" } else { "-inf" }).into();
    }
    if x == 0.0 {
        return (if x.is_sign_negative() { "-0" } else { "0" }).into();
    }
    let sci = format!("{:.*e}", p - 1, x);
    let (mant, exp) = sci.split_once('e').unwrap_or((&sci, "0"));
    let exp: i32 = exp.parse().unwrap_or(0);
    let trim = |s: &str| {
        if s.contains('.') {
            s.trim_end_matches('0').trim_end_matches('.').to_owned()
        } else {
            s.to_owned()
        }
    };
    if exp < -4 || exp >= p as i32 {
        return format!(
            "{}e{}{:02}",
            trim(mant),
            if exp < 0 { '-' } else { '+' },
            exp.abs()
        );
    }
    trim(&format!("{:.*}", (p as i32 - 1 - exp).max(0) as usize, x))
}

/// `repr(s)` of a str.
fn repr(s: &str) -> Result<String, String> {
    let list = str_or_empty(&json!([s]))?;
    Ok(list[1..list.len() - 1].to_owned())
}

fn sides(bbox_min: &Value, bbox_max: &Value) -> Result<Vec<(usize, &'static str)>, String> {
    let read = |v: &Value| -> Option<Vec<f64>> { iterate(v).ok()?.iter().map(float).collect() };
    let (Some(lo), Some(hi)) = (read(bbox_min), read(bbox_max)) else {
        return Ok(Vec::new());
    };
    if lo.len() != 3 || hi.len() != 3 {
        return Ok(Vec::new());
    }
    let spans: Vec<f64> = lo.iter().zip(&hi).map(|(l, h)| h - l).collect();
    let longest = py_max(&spans).unwrap_or(0.0);
    if longest <= 0.0 {
        return Ok(Vec::new());
    }
    let tol = ON_PLANE * longest;
    let mut out = Vec::new();
    for k in 0..3 {
        if lo[k].abs() < tol && tol < hi[k] {
            out.push((k, "min"));
        } else if hi[k].abs() < tol && lo[k] < -tol {
            out.push((k, "max"));
        }
    }
    Ok(out)
}

/// Port of `half_model_sides`: the sides of the part's box on a plane through the origin, where a half model's cut
/// can be.
pub fn half_model_sides(bbox_min: Value, bbox_max: Value) -> Result<Vec<Value>, String> {
    Ok(sides(&bbox_min, &bbox_max)?
        .into_iter()
        .map(|(k, s)| json!({ "$tuple": [k, s] }))
        .collect())
}

/// `_patches`: the dict patches of the submission.
fn patches(args: &Value) -> Result<Vec<Value>, String> {
    let p = get(args, "patches")?;
    if str_or_empty(p)?.is_empty() {
        return Ok(Vec::new());
    }
    Ok(iterate(p)?
        .into_iter()
        .filter(|x| dict(x).is_some())
        .collect())
}

fn symmetry_errors(args: &Value, facts: &Value, up_axis: &str) -> Result<Vec<String>, String> {
    let mut sym = Vec::new();
    for p in patches(args)? {
        if stripped(get(&p, "type")?, "")? == "symmetry" {
            sym.push(p);
        }
    }
    let dim = str_or_empty(get(args, "dimensionality")?)?;
    // `str(... or "3D").upper() != "3D"`: only ASCII letters upper into "D"
    if sym.len() != 1 || !(if dim.is_empty() { "3D" } else { &dim }).eq_ignore_ascii_case("3D") {
        return Ok(Vec::new());
    }
    let (lo, hi) = (get(facts, "bbox_min_m")?, get(facts, "bbox_max_m")?);
    if lo.is_null() || hi.is_null() {
        return Ok(Vec::new());
    }
    let found = sides(lo, hi)?;
    let name = repr(&stripped(get(&sym[0], "name")?, "symmetry")?)?;
    if found.is_empty() {
        return Ok(vec![format!(
            concat!(
                "patches declare the symmetry plane {name}, but the measured part is a whole body: no ",
                "side of it lies on a plane through the origin, where a half model is cut and the ",
                "symmetry plane is laid. The engine would refuse this setup after the user approved it. ",
                "Tell the user, drop {name} and mesh the whole body (wall + farfield), unless they ",
                "upload a half model cut on such a plane."
            ),
            name = name
        )]);
    }
    let ground = ground_patch_name(Value::Array(patches(args)?))?;
    let f = floor_of(json!(up_axis))?;
    let t = &f["$tuple"];
    let floor = (
        t[0].as_u64().unwrap_or(2) as usize,
        t[1].as_str().unwrap_or("min"),
    );
    if let Some(ground) = ground.filter(|_| found.iter().all(|s| *s == floor)) {
        let ground = repr(&ground)?;
        return Ok(vec![format!(
            concat!(
                "patches declare both the ground {ground} and the symmetry plane {name}, but the ",
                "only side of the measured part on a plane through the origin is the bottom it stands ",
                "on - that is the ground, not a half model's cut, and one face of the domain can be ",
                "only one boundary. Tell the user, and keep {ground} without {name} (the whole ",
                "body on the ground), unless they upload a half model."
            ),
            ground = ground,
            name = name
        )]);
    }
    Ok(Vec::new())
}

fn reference_errors(args: &Value, confirmed: &Value) -> Result<Vec<String>, String> {
    let ref_v = get(args, "reference_length_m")?;
    let size = get(confirmed, "size_mm")?;
    let r = match ref_v {
        Value::Number(n) => n.as_f64().unwrap_or(0.0),
        Value::Object(_) => match float(ref_v) {
            Some(x) if ref_v.get("$num").is_some() => x,
            _ => return Ok(Vec::new()),
        },
        _ => return Ok(Vec::new()),
    };
    let Value::Array(items) = size else {
        return Ok(Vec::new());
    };
    if r <= 0.0 {
        return Ok(Vec::new());
    }
    let Some(values) = items.iter().map(float).collect::<Option<Vec<f64>>>() else {
        return Ok(Vec::new());
    };
    let Some(longest_m) = py_max(&values).map(|m| m / 1000.0) else {
        return Ok(Vec::new());
    };
    if longest_m <= 0.0 {
        return Ok(Vec::new());
    }
    let ratio = r / longest_m;
    if (1.0 / REFERENCE_TOO_FAR..=REFERENCE_TOO_FAR).contains(&ratio) {
        return Ok(Vec::new());
    }
    let (r, ratio, longest) = (g(r, 6), g(ratio, 3), g(longest_m, 6));
    Ok(vec![format!(
        concat!(
            "reference_length_m {r} m is {ratio} times the part's measured longest side ",
            "({longest} m, as confirmed on the picture): the far field is sized in reference ",
            "lengths, so a length this far off builds the domain the wrong size. It is usually a slip ",
            "between millimetres and metres. Do not submit it: tell the user the measured length and ",
            "ask which they mean."
        ),
        r = r,
        ratio = ratio,
        longest = longest
    )])
}

/// Port of `setup_errors`: what the measured part says against this submission, as sentences for the model.
pub fn setup_errors(
    args: Value,
    facts: Option<Value>,
    confirmed: Option<Value>,
) -> Result<Vec<String>, String> {
    if str_or_empty(get(&args, "purpose")?)? != "external_cfd" {
        return Ok(Vec::new());
    }
    let or_empty = |v: Option<Value>| -> Result<Value, String> {
        let v = v.unwrap_or(Value::Null);
        Ok(if str_or_empty(&v)?.is_empty() {
            json!({})
        } else {
            v
        })
    };
    let (facts, confirmed) = (or_empty(facts)?, or_empty(confirmed)?);
    let up = match dict(&confirmed) {
        Some(m) => str_or_empty(m.get("up_axis").unwrap_or(&Value::Null))?,
        None => String::new(),
    };
    let mut out = symmetry_errors(&args, &facts, &up)?;
    out.extend(reference_errors(&args, &confirmed)?);
    Ok(out)
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn python_numbers() {
        // CPython 3.12's format(x, "g"), ".3g" and ".2g" of each: x g .3g .2g, one row per line
        let rows = "0.125 0.125 0.125 0.12\n0.0001234 0.0001234 0.000123 0.00012\n1234567 1.23457e+06 1.23e+06 1.2e+06\n\
            123456 123456 1.23e+05 1.2e+05\n1e16 1e+16 1e+16 1e+16\n-0.0 -0 -0 -0\n100 100 100 1e+02\n1.25 1.25 1.25 1.2\n15.5 15.5 15.5 16";
        for row in rows.lines() {
            let f: Vec<&str> = row.split(' ').collect();
            let x: f64 = f[0].parse().unwrap();
            assert_eq!([g(x, 6), g(x, 3), g(x, 2)], [f[1], f[2], f[3]], "{x}");
        }
        // CPython 3.12's float() of each: text=value
        for (s, v) in [
            ("1_000.5", 1000.5),
            (" 2 ", 2.0),
            ("\u{661}.\u{665}", 1.5),
            ("1e1_0", 1e10),
            ("1.", 1.0),
            (".5", 0.5),
        ] {
            assert_eq!(float(&json!(s)), Some(v), "{s}");
        }
        for s in ["1__0", "_1", "0x10", "1e", "++1"] {
            assert_eq!(float(&json!(s)), None, "{s}");
        }
        assert!(
            float(&json!("+NaN")).is_some_and(f64::is_nan)
                && float(&json!("-Infinity")) == Some(f64::NEG_INFINITY)
        );
    }

    #[test]
    fn a_half_model_and_a_unit_slip() {
        assert_eq!(
            half_model_sides(json!([0, -1, -1]), json!([2, 1, 1])).unwrap(),
            vec![json!({ "$tuple": [0, "min"] })]
        );
        let args = json!({ "purpose": "external_cfd", "reference_length_m": 1000, "patches": [] });
        let said = setup_errors(args, None, Some(json!({ "size_mm": [1000.0, 50, 20] }))).unwrap();
        assert!(said[0].starts_with(
            "reference_length_m 1000 m is 1e+03 times the part's measured longest side (1 m"
        ));
    }
}
