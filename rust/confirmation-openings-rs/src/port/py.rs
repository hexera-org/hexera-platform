//! Python's operations on the values the bindings send, as the confirmation modules use them (shared by
//! confirmation-words-rs and confirmation-records-rs).

use serde_json::{Map, Value, json};
use turn_rs::port::carry::reprs_back;
use turn_rs::port::dicts::{items_of, marker, py_dict, py_type};
use turn_rs::port::{number, py_str};
use vocabulary_rs::port::truthy;

pub type R<T> = Result<T, String>;

/// `str.strip()`.
pub fn strip(s: &str) -> &str {
    s.trim_matches(display_names_rs::port::py_space)
}

/// `str(v or "").strip()`.
pub fn text(v: &Value) -> R<String> {
    Ok(strip(&str_or(v)?).to_owned())
}

const INT_LIMIT: &str = concat!(
    "ValueError: Exceeds the limit (4300 digits) for integer string conversion; ",
    "use sys.set_int_max_str_digits() to increase the limit"
);

/// Whether the value holds an int past the 4300 digits Python writes out as text.
fn too_long(v: &Value) -> bool {
    match (marker(v), v) {
        (Some(("$int", Value::String(n))), _) => n.trim_start_matches('-').len() > 4300,
        (_, Value::Array(a)) => a.iter().any(too_long),
        (_, Value::Object(m)) => m.values().any(too_long),
        _ => false,
    }
}

/// `str(n)` of an int, with Python's limit on its digits.
pub fn int_text(n: &num_bigint::BigInt) -> R<String> {
    let all = n.to_string();
    if all.trim_start_matches('-').len() > 4300 {
        return Err(INT_LIMIT.into());
    }
    Ok(all)
}

/// `str(v)` (`format(v)` in an f-string), a carried lone surrogate in a repr written as Python writes it.
pub fn show(v: &Value) -> R<String> {
    if too_long(v) {
        return Err(INT_LIMIT.into());
    }
    match v {
        Value::String(s) => Ok(s.clone()),
        _ => Ok(reprs_back(&py_str(v)?)),
    }
}

/// `str(v or "")`.
pub fn str_or(v: &Value) -> R<String> {
    if truthy(v) {
        show(v)
    } else {
        Ok(String::new())
    }
}

/// A float as the bindings carry it (NaN, the infinities and -0.0 as markers).
pub fn fv(x: f64) -> Value {
    match x {
        x if x.is_nan() => json!({ "$num": "NaN" }),
        x if x.is_infinite() => json!({ "$num": if x > 0.0 { "Infinity" } else { "-Infinity" } }),
        x if x == 0.0 && x.is_sign_negative() => json!({ "$num": "-0" }),
        x => json!(x),
    }
}

/// Whether Python's error is one of these classes.
pub fn is(e: &str, kinds: &[&str]) -> bool {
    kinds.iter().any(|k| e.starts_with(&format!("{k}: ")))
}

/// `float(v)`, None where it raises a TypeError or ValueError (an OverflowError is raised).
pub fn float_or_none(v: &Value) -> R<Option<f64>> {
    match number(v) {
        Ok(x) => Ok(Some(x)),
        Err(e) if is(&e, &["TypeError", "ValueError"]) => Ok(None),
        Err(e) => Err(e),
    }
}

/// `_num_or_none`: a finite positive number, else None.
pub fn num_or_none(v: &Value) -> R<Option<f64>> {
    Ok(float_or_none(v)?.filter(|x| x.is_finite() && *x > 0.0))
}

/// `round(x, n)`: the correctly rounded decimal, halves to even.
pub fn round_to(x: f64, n: usize) -> f64 {
    if x.is_finite() {
        format!("{x:.n$}").parse().unwrap_or(x)
    } else {
        x
    }
}

/// `len(v)`.
pub fn py_len(v: &Value) -> R<usize> {
    if let Some(items) = items_of(v) {
        return Ok(items.len());
    }
    match (marker(v), v) {
        (Some(("$tuple" | "$set" | "$bytes", Value::Array(a))), _) | (None, Value::Array(a)) => {
            Ok(a.len())
        }
        (None, Value::String(s)) => Ok(s.chars().count()),
        _ => Err(format!(
            "TypeError: object of type '{}' has no len()",
            py_type(v)
        )),
    }
}

/// `list(v)` / `for x in v`.
pub fn list(v: &Value) -> R<Vec<Value>> {
    ground_plane_rs::port::iterate(v)
}

/// `v[key]` for a str key.
pub fn subscript(v: &Value, key: &str) -> R<Value> {
    if let Some(items) = items_of(v) {
        let found = items.into_iter().find(|(k, _)| k.as_str() == Some(key));
        return found
            .map(|(_, x)| x)
            .ok_or_else(|| format!("KeyError: '{key}'"));
    }
    Err(match py_type(v) {
        kind @ ("list" | "tuple") => {
            format!("TypeError: {kind} indices must be integers or slices, not str")
        }
        "str" => "TypeError: string indices must be integers, not 'str'".into(),
        "bytes" => "TypeError: byte indices must be integers or slices, not str".into(),
        kind => format!("TypeError: '{kind}' object is not subscriptable"),
    })
}

/// `dict(v)`.
pub fn dict_of(v: &Value) -> R<Vec<(Value, Value)>> {
    if let Some(items) = items_of(v) {
        return Ok(items);
    }
    if truthy(v) {
        return py_dict(&Some(v.clone()));
    }
    match turn_rs::port::dicts::iterate(v) {
        Some(_) => Ok(Vec::new()),
        None => Err(format!(
            "TypeError: '{}' object is not iterable",
            py_type(v)
        )),
    }
}

/// `{**d}` as keyword arguments: Python's TypeError for a key that is no str.
pub fn keywords(pairs: Vec<(Value, Value)>) -> R<Map<String, Value>> {
    pairs
        .into_iter()
        .map(|(k, x)| match k {
            Value::String(k) => Ok((k, x)),
            _ => Err("TypeError: keywords must be strings".to_owned()),
        })
        .collect()
}

/// An object made of keyword arguments (`types.SimpleNamespace`, or a subclass): its attributes.
#[derive(Clone, Debug)]
pub struct Obj {
    pub kind: &'static str,
    pub map: Map<String, Value>,
}

impl Obj {
    /// `o.name`.
    pub fn attr(&self, name: &str) -> R<Value> {
        self.map.get(name).cloned().ok_or_else(|| {
            format!(
                "AttributeError: '{}' object has no attribute '{name}'",
                self.kind
            )
        })
    }

    /// `getattr(o, name, None)`.
    pub fn get(&self, name: &str) -> Value {
        self.map.get(name).cloned().unwrap_or(Value::Null)
    }

    /// `dict(vars(o))`, as the bindings carry a dict.
    pub fn value(&self) -> Value {
        let pairs = self.map.iter().map(|(k, x)| (json!(k), x.clone()));
        turn_rs::port::dicts::dict_value(pairs.collect())
    }
}

/// `Fields(**dict(v))` (confirmation_openings.fields).
pub fn fields(v: &Value) -> R<Obj> {
    Ok(Obj {
        kind: "Fields",
        map: keywords(dict_of(v)?)?,
    })
}
