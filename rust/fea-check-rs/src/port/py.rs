//! Python's operations on the values the bindings send, as `fea_check` and the modules it reads use them.

use std::cmp::Ordering;

use num_bigint::BigInt;
use num_traits::FromPrimitive;
use serde_json::{Value, json};
use turn_rs::port::dicts::{hashable, items_of, marker, py_type};
use turn_rs::port::{at, equal, known_case, number, py_int, py_str};
use vocabulary_rs::port::{str_or_empty, truthy};

pub type R<T> = Result<T, String>;

/// `v or {}`.
pub fn or_empty(v: &Value) -> Value {
    if truthy(v) { v.clone() } else { json!({}) }
}

/// `(v or {}).get(key)`.
pub fn get(v: &Value, key: &str) -> R<Value> {
    at(&or_empty(v), key)
}

/// `str(v or "").strip()`.
pub fn text(v: &Value) -> R<String> {
    Ok(strip(&str_or_empty(v)?).to_owned())
}

/// `str.strip()`'s whitespace.
pub fn space(c: char) -> bool {
    c.is_whitespace() || ('\u{1C}'..='\u{1F}').contains(&c)
}

pub fn strip(s: &str) -> &str {
    s.trim_matches(space)
}

/// `s.upper()`, Unicode 15 as CPython 3.12 has it.
pub fn upper(s: &str) -> String {
    s.chars()
        .map(|c| known_case(c, c.to_uppercase().collect()))
        .collect()
}

/// `s[:1].upper() + s[1:]`.
pub fn first_up(s: &str) -> String {
    let mut chars = s.chars();
    chars
        .next()
        .map_or_else(String::new, |c| upper(&c.to_string()) + chars.as_str())
}

/// `int(v)`, None where `int` raises a TypeError or ValueError (an OverflowError is raised).
pub fn int_or_none(v: &Value) -> R<Option<BigInt>> {
    if v.is_null() {
        return Ok(None);
    }
    match py_int(v) {
        Err(e) if e.starts_with("TypeError: ") || e.starts_with("ValueError: ") => Ok(None),
        got => got.map(Some),
    }
}

/// `int(v or 0)`.
pub fn count(v: &Value) -> R<BigInt> {
    if truthy(v) {
        py_int(v)
    } else {
        Ok(BigInt::from(0))
    }
}

/// `float(v or 0.0)`.
pub fn float0(v: &Value) -> R<f64> {
    if truthy(v) { number(v) } else { Ok(0.0) }
}

/// A float as the bindings carry it (NaN and the infinities as markers).
pub fn float_value(x: f64) -> Value {
    if x.is_nan() {
        json!({ "$num": "NaN" })
    } else if x.is_infinite() {
        json!({ "$num": if x > 0.0 { "Infinity" } else { "-Infinity" } })
    } else {
        json!(x)
    }
}

/// `round(x, 6)`: correctly rounded to six decimals, half to even, as `float.__round__` does.
pub fn round6(x: f64) -> f64 {
    if x.is_finite() {
        format!("{x:.6}").parse().unwrap_or(x)
    } else {
        x
    }
}

/// `key in container` for a str key.
pub fn contains(c: &Value, key: &str) -> R<bool> {
    if let Some(items) = items_of(c) {
        return Ok(items.iter().any(|(k, _)| k.as_str() == Some(key)));
    }
    match (marker(c), c) {
        (Some(("$tuple" | "$set", Value::Array(a))), _) | (None, Value::Array(a)) => {
            Ok(a.iter().any(|x| x.as_str() == Some(key)))
        }
        (None, Value::String(s)) => Ok(s.contains(key)),
        (Some(("$bytes", _)), _) => {
            Err("TypeError: a bytes-like object is required, not 'str'".into())
        }
        _ => Err(format!(
            "TypeError: argument of type '{}' is not iterable",
            py_type(c)
        )),
    }
}

/// `c[key]` for a str key.
pub fn subscript(c: &Value, key: &str) -> R<Value> {
    if let Some(items) = items_of(c) {
        let found = items.into_iter().find(|(k, _)| k.as_str() == Some(key));
        return found
            .map(|(_, v)| v)
            .ok_or_else(|| format!("KeyError: '{key}'"));
    }
    Err(match py_type(c) {
        kind @ ("list" | "tuple") => {
            format!("TypeError: {kind} indices must be integers or slices, not str")
        }
        "str" => "TypeError: string indices must be integers, not 'str'".into(),
        "bytes" => "TypeError: byte indices must be integers or slices, not str".into(),
        kind => format!("TypeError: '{kind}' object is not subscriptable"),
    })
}

/// `list(v)`: a list's or tuple's items, a str's characters, a dict's keys.
pub fn list(v: &Value) -> R<Vec<Value>> {
    ground_plane_rs::port::iterate(v)
}

/// `list(v or [])`.
pub fn list_or(v: &Value) -> R<Vec<Value>> {
    if truthy(v) { list(v) } else { Ok(Vec::new()) }
}

/// `sep.join(items)`: every item a str, or Python's TypeError.
pub fn join(sep: &str, items: &[Value]) -> R<String> {
    let mut out = Vec::new();
    for (i, v) in items.iter().enumerate() {
        match v.as_str() {
            Some(s) => out.push(s.to_owned()),
            None => {
                let kind = py_type(v);
                return Err(format!(
                    "TypeError: sequence item {i}: expected str instance, {kind} found"
                ));
            }
        }
    }
    Ok(out.join(sep))
}

fn is_number(v: &Value) -> bool {
    matches!(py_type(v), "int" | "float" | "bool")
}

/// `a < b`, with Python's TypeError for values that do not order.
pub fn lt(a: &Value, b: &Value) -> R<bool> {
    if is_number(a) && is_number(b) {
        if py_type(a) != "float" && py_type(b) != "float" {
            return Ok(py_int(a)? < py_int(b)?);
        }
        if py_type(a) == py_type(b) {
            return Ok(number(a)? < number(b)?);
        }
        // an int against a float compares exactly (CPython's float_richcompare): the float's whole part, then its
        // fraction
        let (float, int, swap) = if py_type(a) == "float" {
            (a, b, true)
        } else {
            (b, a, false)
        };
        let (x, n) = (number(float)?, py_int(int)?);
        let order = match BigInt::from_f64(x.trunc()) {
            None if x.is_nan() => return Ok(false),
            None if x > 0.0 => Ordering::Greater,
            None => Ordering::Less,
            Some(w) => w
                .cmp(&n)
                .then((x - x.trunc()).partial_cmp(&0.0).unwrap_or(Ordering::Equal)),
        };
        return Ok(order
            == if swap {
                Ordering::Less
            } else {
                Ordering::Greater
            });
    }
    let seq = |v: &Value| match (marker(v), v) {
        (None, Value::Array(x)) | (Some(("$tuple", Value::Array(x))), _) => Some(x.clone()),
        _ => None,
    };
    match (a, b, seq(a), seq(b)) {
        (Value::String(x), Value::String(y), _, _) => {
            Ok(x.chars().map(point).lt(y.chars().map(point)))
        }
        (_, _, Some(x), Some(y)) if py_type(a) == py_type(b) => {
            match x.iter().zip(&y).find(|(p, q)| !equal(p, q)) {
                Some((p, q)) => lt(p, q),
                None => Ok(x.len() < y.len()),
            }
        }
        _ => Err(format!(
            "TypeError: '<' not supported between instances of '{}' and '{}'",
            py_type(a),
            py_type(b)
        )),
    }
}

/// `sorted(items)`: CPython 3.12's run count and binary insertion (its whole sort below 64 items; the same order as
/// its merges for any length of values that order).
pub fn sorted(items: Vec<Value>) -> R<Vec<Value>> {
    let mut v = items;
    if v.len() < 2 {
        return Ok(v);
    }
    let mut run = 2;
    if lt(&v[1], &v[0])? {
        while run < v.len() && lt(&v[run], &v[run - 1])? {
            run += 1;
        }
        v[..run].reverse();
    } else {
        while run < v.len() && !lt(&v[run], &v[run - 1])? {
            run += 1;
        }
    }
    for start in run..v.len() {
        let (mut l, mut r) = (0, start);
        while l < r {
            let p = l + ((r - l) >> 1);
            if lt(&v[start], &v[p])? {
                r = p
            } else {
                l = p + 1
            }
        }
        let pivot = v.remove(start);
        v.insert(l, pivot);
    }
    Ok(v)
}

/// `max(values)` (the first of equal ones; NaN kept unless a later value compares greater).
pub fn max_f(values: &[f64]) -> f64 {
    values.iter().skip(1).fold(values[0], |m, &x| {
        if x.partial_cmp(&m) == Some(Ordering::Greater) {
            x
        } else {
            m
        }
    })
}

/// A set of hashable values, compared as Python compares them.
#[derive(Default)]
pub struct Seen(Vec<Value>);

impl Seen {
    /// `key in seen`, raising for an unhashable key; then `seen.add(key)` when it was not there.
    pub fn add(&mut self, key: Value) -> R<bool> {
        hashable(&key)?;
        // a NaN is the same object where the stored JSON read it (json.loads keeps one NaN): `in` finds it by identity
        if self.0.iter().any(|k| *k == key || equal(k, &key)) {
            return Ok(false);
        }
        self.0.push(key);
        Ok(true)
    }
}

/// `f"{v}"`.
pub fn shown(v: &Value) -> R<String> {
    py_str(v)
}

/// A lone surrogate U+D800+k travels inside the port as U+10F800+k (a Rust str cannot hold one), as in
/// card-form-edit-rs; a str that holds a character of that range itself is refused, as the two could not be told apart.
const LONE: u32 = 0x10F800;
const SURROGATE: u32 = 0xD800; // recorded-literal: the first UTF-16 surrogate, Unicode's own constant

/// A character's code point as Python's str holds it.
fn point(c: char) -> u32 {
    let n = u32::from(c);
    if n >= LONE { n - LONE + SURROGATE } else { n }
}

/// A value from the bindings with its lone-surrogate strs (`$utf16`, `$codepoints`) as the port carries them.
pub fn un(v: Value) -> R<Value> {
    if let Some(points) = turn_rs::port::lone(&v) {
        // a code point no char holds is a surrogate: it travels as its stand-in
        let carry = |p: u32| {
            let stand_in = p
                .checked_sub(SURROGATE)
                .filter(|k| *k < 0x800)
                .map(|k| k + LONE);
            char::from_u32(p).or_else(|| stand_in.and_then(char::from_u32))
        };
        return points
            .into_iter()
            .map(carry)
            .collect::<Option<String>>()
            .map(Value::String)
            .ok_or_else(|| "ValueError: not a code point".into());
    }
    let own = |s: String| match s.chars().any(|c| u32::from(c) >= LONE) {
        true => {
            Err("ValueError: a str holding U+10F800..U+10FFFF is not read by this port".to_owned())
        }
        false => Ok(s),
    };
    if let Some(("$dict", _)) = marker(&v) {
        let pairs = items_of(&v)
            .unwrap_or_default()
            .into_iter()
            .map(|(k, x)| Ok((un(k)?, un(x)?)));
        return Ok(turn_rs::port::dicts::dict_value(pairs.collect::<R<_>>()?));
    }
    Ok(match v {
        Value::String(s) => Value::String(own(s)?),
        Value::Array(a) => Value::Array(a.into_iter().map(un).collect::<R<_>>()?),
        Value::Object(m) => Value::Object(
            m.into_iter()
                .map(|(k, x)| Ok((own(k)?, un(x)?)))
                .collect::<R<_>>()?,
        ),
        other => other,
    })
}

/// `un` of an optional argument (None as None).
pub fn un_o(v: Option<Value>) -> R<Value> {
    un(v.unwrap_or_default())
}

/// A str holding a carried lone surrogate, as the bindings' `$codepoints`.
fn lone_text(s: &str) -> Option<Value> {
    s.chars()
        .any(|c| u32::from(c) >= LONE)
        .then(|| json!({ "$codepoints": s.chars().map(point).collect::<Vec<_>>() }))
}

/// A value for the bindings: each carried lone surrogate back as Python's own.
fn re(v: Value) -> Value {
    let lone_key = |p: &Vec<(Value, Value)>| {
        p.iter()
            .any(|(k, _)| k.as_str().and_then(lone_text).is_some())
    };
    if let Some(p) = items_of(&v).filter(lone_key) {
        return json!({ "$dict": p.into_iter().map(|(k, x)| json!([re(k), re(x)])).collect::<Vec<_>>() });
    }
    match v {
        Value::String(s) => lone_text(&s).unwrap_or(Value::String(s)),
        Value::Array(a) => Value::Array(a.into_iter().map(re).collect()),
        Value::Object(m) => Value::Object(m.into_iter().map(|(k, x)| (k, re(x))).collect()),
        other => other,
    }
}

/// An error for the bindings: a carried lone surrogate back as Python writes it in a repr (`\ud800`), or, held in
/// the message itself, through the bindings' `$error`.
fn out_err(e: String) -> String {
    let mut out = e;
    for c in out.clone().chars().filter(|c| u32::from(*c) >= LONE) {
        out = out.replace(
            &format!("\\U{:08x}", u32::from(c)),
            &format!("\\u{:04x}", point(c)),
        );
    }
    match out
        .split_once(": ")
        .filter(|_| out.chars().any(|c| u32::from(c) >= LONE))
    {
        Some((kind, message)) => {
            json!({ "$error": { "type": kind, "message": re(json!(message)) } }).to_string()
        }
        None => out,
    }
}

/// An export's answer for the bindings: its value with lone surrogates back as Python's, its error as Python's.
pub fn go<T: serde::Serialize>(f: impl FnOnce() -> R<T>) -> Result<Value, String> {
    f().map(|t| re(serde_json::to_value(t).unwrap_or_default()))
        .map_err(out_err)
}

/// An optional flag argument: its truthiness, `default` when left out.
pub fn flag(v: Option<Value>, default: bool) -> bool {
    v.map_or(default, |v| truthy(&v))
}
