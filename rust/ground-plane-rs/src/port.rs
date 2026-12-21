//! The Rust port of `src/meshpipeline/engines/ground_plane.py`: the floor under a body on the ground (INS-9) and
//! the ground patch a declaration names. The numpy frame turns, `ground_rule` and `is_ground_word` stay Python.

#![forbid(unsafe_code)]

use serde_json::{Map, Value, json};
use vocabulary_rs::port::{marker, str_or_empty};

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

/// `int(x)` of one value, as Python reads it (a str: spaces around, a sign, digits of any script with single
/// underscores between; a float truncated).
fn int_of(x: &Value) -> Result<i64, String> {
    match x {
        Value::Bool(b) => Ok(i64::from(*b)),
        Value::Number(n) if n.is_i64() => Ok(n.as_i64().unwrap_or(0)),
        Value::Number(n) if n.is_f64() => Ok(n.as_f64().unwrap_or(0.0).trunc() as i64),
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
            let mut v: i64 = 0;
            for c in body.chars().filter(|c| *c != '_') {
                v = v
                    .saturating_mul(10)
                    .saturating_add(i64::from(digit(c).ok_or_else(bad)?));
            }
            Ok(if neg { -v } else { v })
        }
        other => Err(format!(
            "TypeError: int() argument must be a string, a bytes-like object or a real number, not '{}'",
            type_name(other)
        )),
    }
}

/// Port of `up_word`: the up axis a floor stands for ((1, "max") is "-y").
pub fn up_word(floor: Value) -> Result<String, String> {
    let kind = type_name(&floor);
    let parts: Vec<Value> = match &floor {
        Value::Object(m) if kind == "tuple" => m["$tuple"].as_array().cloned().unwrap_or_default(),
        Value::Array(a) => a.clone(),
        Value::String(t) => t.chars().map(|c| json!(c.to_string())).collect(),
        Value::Object(_) => return Err("KeyError: 1".into()),
        _ => return Err(format!("TypeError: '{kind}' object is not subscriptable")),
    };
    let what = if kind == "str" { "string" } else { kind };
    let at = |i: usize| {
        parts
            .get(i)
            .ok_or_else(|| format!("IndexError: {what} index out of range"))
    };
    let sign = if *at(1)? == json!("min") { '+' } else { '-' };
    let axis = int_of(at(0)?)?;
    // `"xyz"[i]`, a negative index from the end
    let i = if axis < 0 { axis + 3 } else { axis };
    let c = (0..3)
        .contains(&i)
        .then(|| "xyz".as_bytes()[i as usize] as char);
    Ok(format!(
        "{sign}{}",
        c.ok_or("IndexError: string index out of range")?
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
