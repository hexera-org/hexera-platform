//! The Rust port of `src/meshpipeline/engines/ground_plane.py`: the floor under a body on the ground (INS-9) and
//! the ground patch a declaration names. The numpy frame turns, `ground_rule` and `is_ground_word` stay Python.

#![forbid(unsafe_code)]

use serde_json::{Map, Value, json};
use vocabulary_rs::port::{marker, str_or_empty, truthy};

/// Python's `str.strip()` whitespace.
fn strip(s: &str) -> &str {
    s.trim_matches(|c: char| c.is_whitespace() || ('\u{1C}'..='\u{1F}').contains(&c))
}

/// `str(x or "").strip()`.
fn text(v: &Value) -> Result<String, String> {
    Ok(strip(&str_or_empty(v)?).to_owned())
}

/// Python's type name for a value as the bindings send it.
pub fn type_name(v: &Value) -> &'static str {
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

/// A dict with str keys, as the bindings send one (one that reads like a marker arrives as `{"$object": {...}}`).
pub fn dict(v: &Value) -> Option<&Map<String, Value>> {
    let m = v.as_object()?;
    match marker(m) {
        Some(("$object", inner)) => inner.as_object(),
        Some(_) => None,
        None => Some(m),
    }
}

/// `for x in value`: a list, tuple, set or bytes by its items, a str by its characters, a dict by its keys.
pub fn iterate(v: &Value) -> Result<Vec<Value>, String> {
    if let Some(m) = dict(v) {
        return Ok(m.keys().map(|k| json!(k)).collect());
    }
    match (v, v.as_object().and_then(marker)) {
        (Value::Array(a), _) | (_, Some(("$tuple" | "$set" | "$bytes", Value::Array(a)))) => {
            Ok(a.clone())
        }
        (Value::String(s), _) => Ok(s.chars().map(|c| json!(c.to_string())).collect()),
        (_, Some(("$dict", Value::Array(pairs)))) => {
            Ok(pairs.iter().filter_map(|p| p.get(0).cloned()).collect())
        }
        _ => Err(format!(
            "TypeError: '{}' object is not iterable",
            type_name(v)
        )),
    }
}

/// `for p in value or ()`: a falsy value (whose str() is "") is nothing to iterate.
fn items(v: &Value) -> Result<Vec<Value>, String> {
    if str_or_empty(v)?.is_empty() {
        return Ok(Vec::new());
    }
    iterate(v)
}

/// Port of `floor_of`: the far-field face under a body on the ground for the confirmed up axis.
pub fn floor_of(up_axis: Value) -> Result<Value, String> {
    let t: Vec<char> = text(&up_axis)?.chars().collect();
    // `.lower()` then two characters "+x".."-z": only ASCII letters lower into x, y or z
    if let [sign @ ('+' | '-'), axis] = t[..]
        && let Some(i) = "xyz"
            .find(axis.to_ascii_lowercase())
            .filter(|_| axis.is_ascii())
    {
        return Ok(json!({ "$tuple": [i, if sign == '+' { "min" } else { "max" }] }));
    }
    Ok(json!({ "$tuple": [2, "min"] }))
}

/// A decimal digit's value in any script (Unicode 15.0; a run of decimal digits always starts at its zero).
pub fn digit(c: char) -> Option<u8> {
    let nd = |c: char| {
        format!("{:?}", unicode_general_category::get_general_category(c)) == "DecimalNumber"
    };
    if !nd(c) {
        return None;
    }
    let mut start = c as u32;
    while start > 0 && char::from_u32(start - 1).is_some_and(nd) {
        start -= 1;
    }
    Some(((c as u32 - start) % 10) as u8)
}

/// `int(f)` of a float: truncated; NaN and the infinities refused as Python refuses them.
fn float_int(f: f64) -> Result<i128, String> {
    if f.is_nan() {
        return Err("ValueError: cannot convert float NaN to integer".into());
    }
    if f.is_infinite() {
        return Err("OverflowError: cannot convert float infinity to integer".into());
    }
    Ok(f.trunc() as i128)
}

/// `int(x)` of one value, as Python reads it (a str: spaces around, a sign, digits of any script with single
/// underscores between; a float truncated).
fn int_of(x: &Value) -> Result<i128, String> {
    match x {
        Value::Bool(b) => Ok(i128::from(*b)),
        Value::Number(n) if n.is_i64() => Ok(i128::from(n.as_i64().unwrap_or(0))),
        Value::Number(n) if n.is_f64() => float_int(n.as_f64().unwrap_or(0.0)),
        Value::Number(n) => Ok(i128::from(n.as_u64().unwrap_or(u64::MAX))),
        Value::Object(m) if type_name(x) != "dict" => match marker(m) {
            Some(("$int", t)) => Ok(t.as_str().map_or(0, |t| {
                let neg = t.starts_with('-');
                t.trim_start_matches('-')
                    .bytes()
                    .try_fold(0_i128, |v, b| {
                        v.checked_mul(10)?
                            .checked_add(i128::from(b.checked_sub(b'0')?))
                    })
                    .map_or(if neg { i128::MIN } else { i128::MAX }, |v| {
                        if neg { -v } else { v }
                    })
            })),
            Some(("$num", t)) => float_int(match t.as_str() {
                Some("Infinity") => f64::INFINITY,
                Some("-Infinity") => f64::NEG_INFINITY,
                Some("-0") => -0.0,
                _ => f64::NAN,
            }),
            Some(("$float", t)) => {
                float_int(t.as_str().and_then(|s| s.parse().ok()).unwrap_or(f64::NAN))
            }
            _ => Err(format!(
                "TypeError: int() argument must be a string, a bytes-like object or a real number, not '{}'",
                type_name(x)
            )),
        },
        Value::String(s) => {
            let bad = || {
                format!(
                    "ValueError: invalid literal for int() with base 10: {}",
                    str_or_empty(&json!([s]))
                        .map(|r| r[1..r.len() - 1].to_owned())
                        .unwrap_or_default()
                )
            };
            let t = s.trim();
            let (neg, body) = match t.strip_prefix('-') {
                Some(b) => (true, b),
                None => (false, t.strip_prefix('+').unwrap_or(t)),
            };
            if body.is_empty()
                || body.starts_with('_')
                || body.ends_with('_')
                || body.contains("__")
            {
                return Err(bad());
            }
            let mut v: i128 = 0;
            for c in body.chars().filter(|c| *c != '_') {
                v = v
                    .saturating_mul(10)
                    .saturating_add(i128::from(digit(c).ok_or_else(bad)?));
            }
            Ok(if neg { -v } else { v })
        }
        other => Err(format!(
            "TypeError: int() argument must be a string, a bytes-like object or a real number, not '{}'",
            type_name(other)
        )),
    }
}

/// `floor[i]`: a tuple's, list's or bytes' item, a str's character, a dict's key `i`; Python's error otherwise.
fn item(floor: &Value, i: usize) -> Result<Value, String> {
    let kind = type_name(floor);
    let parts: Vec<Value> = match floor {
        Value::Object(m) if kind == "tuple" || kind == "bytes" => marker(m)
            .and_then(|(_, a)| a.as_array().cloned())
            .unwrap_or_default(),
        Value::Array(a) => a.clone(),
        Value::String(t) => t.chars().map(|c| json!(c.to_string())).collect(),
        Value::Object(_) if kind == "dict" => return Err(format!("KeyError: {i}")),
        _ => return Err(format!("TypeError: '{kind}' object is not subscriptable")),
    };
    let what = match kind {
        "str" => "string ",
        "bytes" => "",
        "tuple" => "tuple ",
        _ => "list ",
    };
    parts
        .get(i)
        .cloned()
        .ok_or_else(|| format!("IndexError: {what}index out of range"))
}

/// `"xyz"[axis]`, a negative index from the end; an index past the machine's word refused as Python refuses it.
fn letter(axis: i128) -> Result<char, String> {
    if i64::try_from(axis).is_err() {
        return Err("IndexError: cannot fit 'int' into an index-sized integer".into());
    }
    let i = if axis < 0 {
        axis.saturating_add(3)
    } else {
        axis
    };
    (0..3)
        .contains(&i)
        .then(|| "xyz".as_bytes()[i as usize] as char)
        .ok_or_else(|| "IndexError: string index out of range".to_owned())
}

/// Port of `up_word`: the up axis a floor stands for ((1, "max") is "-y").
pub fn up_word(floor: Value) -> Result<String, String> {
    let sign = if item(&floor, 1)? == json!("min") {
        '+'
    } else {
        '-'
    };
    Ok(format!("{sign}{}", letter(int_of(&item(&floor, 0)?)?)?))
}

/// `str(x)` of a name: a str as it is, anything else as Python prints it (for a falsy value its repr, which is its
/// str but for the empty str).
fn str_of(x: &Value) -> Result<String, String> {
    if truthy(x) || x.as_str() == Some("") {
        return str_or_empty(x);
    }
    let r = str_or_empty(&json!([x]))?;
    Ok(r[1..r.len() - 1].to_owned())
}

/// Port of `into_the_ground`: why no box can be laid, the flow running into the ground under the body; "" when it
/// runs along it.
pub fn into_the_ground(name: Value, floor: Value, flow_axis: Value) -> Result<String, String> {
    let axis = int_of(&item(&floor, 0)?)?;
    if int_of(&flow_axis)? != axis {
        return Ok(String::new());
    }
    let letter = letter(axis)?;
    Ok(format!(
        "The ground '{}' lies under the body, across {letter} (up is {}), but the flow was declared along {letter} \
         - into the ground, so no box can be laid with that ground under the body.",
        str_of(&name)?,
        up_word(floor)?
    ))
}

/// Port of `is_ground`: a wall named ground, any capitalisation (`casefold`/`lower` against ASCII words: only
/// ASCII letters fold into them).
pub fn is_ground(name: Value, role: Value) -> Result<bool, String> {
    Ok(text(&name)?.eq_ignore_ascii_case("ground") && text(&role)?.eq_ignore_ascii_case("wall"))
}

/// `_name_role`: a dict's name and type (or role); anything else has neither attribute here.
fn name_role(p: &Value) -> Result<(String, String), String> {
    let Some(m) = dict(p) else {
        return Ok((String::new(), String::new()));
    };
    let get = |k: &str| m.get(k).cloned().unwrap_or(Value::Null);
    let typed = get("type");
    let role = if vocabulary_rs::port::str_or_empty(&typed)?.is_empty() {
        get("role")
    } else {
        typed
    };
    Ok((text(&get("name"))?, text(&role)?))
}

/// Port of `ground_patch_name`: the declared ground patch under the user's own spelling.
pub fn ground_patch_name(patches: Value) -> Result<Option<String>, String> {
    for p in items(&patches)? {
        let (name, role) = name_role(&p)?;
        if is_ground(json!(name), json!(role))? {
            return Ok(Some(name));
        }
    }
    Ok(None)
}

/// Port of `body_walls`: every declared wall but the ground.
pub fn body_walls(patches: Value) -> Result<Vec<String>, String> {
    let mut out = Vec::new();
    for p in items(&patches)? {
        let (name, role) = name_role(&p)?;
        if role == "wall" && !is_ground(json!(name), json!(role))? {
            out.push(name);
        }
    }
    Ok(out)
}

/// Port of `manifest_is_grounded`: an external mesh whose patch roles include the ground wall.
pub fn manifest_is_grounded(manifest: Option<Value>) -> Result<bool, String> {
    let manifest = manifest.unwrap_or(Value::Null);
    let empty = Map::new();
    let m = if str_or_empty(&manifest)?.is_empty() {
        &empty
    } else {
        dict(&manifest).ok_or_else(|| {
            format!(
                "AttributeError: '{}' object has no attribute 'get'",
                type_name(&manifest)
            )
        })?
    };
    if str_or_empty(m.get("flow_topology").unwrap_or(&Value::Null))? == "internal" {
        return Ok(false);
    }
    let types = m.get("patch_types").cloned().unwrap_or(Value::Null);
    if str_or_empty(&types)?.is_empty() {
        return Ok(false);
    }
    let pt = dict(&types).ok_or_else(|| {
        format!(
            "AttributeError: '{}' object has no attribute 'items'",
            type_name(&types)
        )
    })?;
    for (n, r) in pt {
        if is_ground(json!(n), r.clone())? {
            return Ok(true);
        }
    }
    Ok(false)
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn the_floor_follows_the_up_axis() {
        assert_eq!(
            floor_of(json!(" -Y ")).unwrap(),
            json!({ "$tuple": [1, "max"] })
        );
        assert_eq!(
            floor_of(json!("up")).unwrap(),
            json!({ "$tuple": [2, "min"] })
        );
        assert_eq!(up_word(json!({ "$tuple": [1, "max"] })).unwrap(), "-y");
        let patches =
            json!([{ "name": " Ground ", "type": "wall" }, { "name": "body", "role": "wall" }]);
        assert_eq!(
            ground_patch_name(patches.clone()).unwrap().as_deref(),
            Some("Ground")
        );
        assert_eq!(body_walls(patches).unwrap(), vec!["body".to_owned()]);
        let m = json!({ "flow_topology": "external", "patch_types": { "ground": "wall" } });
        assert!(manifest_is_grounded(Some(m)).unwrap());
        // CPython 3.12's int() of each
        for (t, v) in [
            ("\u{663}", 3),
            (" 1_0 ", 10),
            ("-2", -2),
            ("+1", 1),
            ("\u{1D7D3}", 5),
        ] {
            assert_eq!(int_of(&json!(t)).unwrap(), v, "{t}");
        }
        assert!(
            int_of(&json!("1__0"))
                .unwrap_err()
                .ends_with("base 10: '1__0'")
        );
    }
}
