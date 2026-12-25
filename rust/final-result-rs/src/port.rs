//! The Rust port of the status read's part of `src/meshpipeline/application/final_result.py`:
//! `render_message_dict` (the closing message of a stored record) and the four readers of a
//! stored record (`review_outcome_of`, `review_concerns_of`, `review_notes_of`, `asks_of`).
//!
//! Values are Python values in the recording encoding (`py_compat`). Every error the original
//! raises on a stored record (a schema it cannot read, a missing key, a value of the wrong type)
//! is returned with its class and message as Python builds them.

#![forbid(unsafe_code)]

use std::cmp::Ordering;
use std::sync::LazyLock;

use fancy_regex::{Captures, Regex};
use num_bigint::BigInt;
use py_compat::{Mapping, iterate, marker, repr, repr_str, to_str, truthy, type_name};
use serde_json::{Map, Value, json};

type R<T> = Result<T, String>;

static NULL: Value = Value::Null;

// =============================================================================================
// Python value semantics
// =============================================================================================

fn is_map(v: &Value) -> bool {
    Mapping::of(v).is_some()
}

/// `m.get(k)` on a value known to be a mapping, `None` for anything else.
fn mget<'a>(v: &'a Value, k: &str) -> &'a Value {
    Mapping::of(v).and_then(|m| m.get(k)).unwrap_or(&NULL)
}

/// `v.get(k)`: `AttributeError` when `v` is not a mapping.
fn get<'a>(v: &'a Value, k: &str) -> R<&'a Value> {
    match Mapping::of(v) {
        Some(m) => Ok(m.get(k).unwrap_or(&NULL)),
        None => Err(format!(
            "AttributeError: '{}' object has no attribute 'get'",
            type_name(v)
        )),
    }
}

/// `(c or {}).get(k)`.
fn or_get<'a>(v: &'a Value, k: &str) -> R<&'a Value> {
    if truthy(v) { get(v, k) } else { Ok(&NULL) }
}

/// `m.get(k, default)` on a mapping.
fn get_or<'a>(m: &Mapping<'a>, k: &str, default: &'a Value) -> &'a Value {
    m.get(k).unwrap_or(default)
}

/// The code points of a `str` that holds a lone surrogate (`$utf16` / `$codepoints`).
fn str_marker(v: &Value) -> Option<Vec<u32>> {
    match marker(v)? {
        ("$utf16", Value::Array(units)) => {
            let units: Vec<u16> = units
                .iter()
                .filter_map(|u| u16::try_from(u.as_u64()?).ok())
                .collect();
            Some(
                char::decode_utf16(units)
                    .map(|r| r.map_or_else(|e| u32::from(e.unpaired_surrogate()), u32::from))
                    .collect(),
            )
        }
        ("$codepoints", Value::Array(cps)) => Some(
            cps.iter()
                .filter_map(|c| u32::try_from(c.as_u64()?).ok())
                .collect(),
        ),
        _ => None,
    }
}

/// A code point as Rust text (a lone surrogate, which a `String` cannot hold, as U+FFFD).
fn lossy(cp: u32) -> char {
    char::from_u32(cp).unwrap_or('\u{fffd}')
}

/// `repr(s)` of a `str` given as code points, lone surrogates escaped as Python escapes them.
fn repr_cps(cps: &[u32]) -> String {
    let has = |c: char| cps.contains(&u32::from(c));
    let quote = if has('\'') && !has('"') { '"' } else { '\'' };
    let mut out = quote.to_string();
    for &cp in cps {
        match char::from_u32(cp) {
            Some(c) if c == quote => {
                out.push('\\');
                out.push(c);
            }
            Some(c) => {
                let r = repr_str(&c.to_string());
                out.push_str(&r[1..r.len() - 1]);
            }
            None => out.push_str(&format!("\\u{cp:04x}")),
        }
    }
    out.push(quote);
    out
}

/// `str(v)`.
fn s(v: &Value) -> String {
    match str_marker(v) {
        Some(cps) => cps.into_iter().map(lossy).collect(),
        None => to_str(v),
    }
}

/// `str(v or "")`.
fn s_or(v: &Value) -> String {
    if truthy(v) { s(v) } else { String::new() }
}

/// `s.strip()`.
fn strip(t: &str) -> String {
    py_compat::strip(t).to_string()
}

/// `s.rstrip(chars)` / `s.lstrip(chars)` with an explicit set.
fn rstrip_set<'a>(t: &'a str, set: &str) -> &'a str {
    t.trim_end_matches(|c| set.contains(c))
}

fn lstrip_set<'a>(t: &'a str, set: &str) -> &'a str {
    t.trim_start_matches(|c| set.contains(c))
}

/// `list(v or [])`.
fn items_of(v: &Value) -> R<Vec<Value>> {
    if let Some(cps) = str_marker(v) {
        Ok(cps
            .into_iter()
            .map(|cp| Value::String(lossy(cp).to_string()))
            .collect())
    } else if truthy(v) {
        iterate(v)
    } else {
        Ok(Vec::new())
    }
}

/// `len(v)`.
fn py_len(v: &Value) -> R<usize> {
    match (marker(v), v) {
        (Some(("$tuple" | "$set" | "$dict" | "$bytes", Value::Array(a))), _) => Ok(a.len()),
        (Some(("$object", Value::Object(m))), _) => Ok(m.len()),
        (None, Value::Array(a)) => Ok(a.len()),
        (None, Value::Object(m)) => Ok(m.len()),
        (None, Value::String(t)) => Ok(t.chars().count()),
        _ => Err(format!(
            "TypeError: object of type '{}' has no len()",
            type_name(v)
        )),
    }
}

/// `isinstance(v, int)` (bool included).
fn is_int(v: &Value) -> bool {
    match (marker(v), v) {
        (Some((k, _)), _) => k == "$int",
        (_, Value::Bool(_)) => true,
        (_, Value::Number(n)) => !n.is_f64(),
        _ => false,
    }
}

/// `isinstance(v, (int, float))` (bool included).
fn is_real(v: &Value) -> bool {
    is_int(v)
        || matches!(marker(v), Some(("$num", _)))
        || matches!(v, Value::Number(n) if n.is_f64())
}

fn is_bool(v: &Value) -> bool {
    matches!(v, Value::Bool(_))
}

/// `float(v)` for an int or float (bool included).
fn real(v: &Value) -> R<f64> {
    match (marker(v), v) {
        (Some(("$int", Value::String(d))), _) => {
            let f: f64 = d.parse().unwrap_or(f64::INFINITY);
            if f.is_finite() {
                Ok(f)
            } else {
                Err("OverflowError: int too large to convert to float".into())
            }
        }
        (Some(("$num", Value::String(t))), _) => Ok(match t.as_str() {
            "NaN" => f64::NAN,
            "Infinity" => f64::INFINITY,
            "-Infinity" => f64::NEG_INFINITY,
            _ => -0.0,
        }),
        (_, Value::Bool(b)) => Ok(if *b { 1.0 } else { 0.0 }),
        (_, Value::Number(n)) => Ok(n.as_f64().unwrap_or(f64::NAN)),
        _ => Err(format!(
            "TypeError: float() argument must be a string or a real number, not '{}'",
            type_name(v)
        )),
    }
}

/// `float(v)` for any value.
fn py_float(v: &Value) -> R<f64> {
    if let Some(cps) = str_marker(v) {
        return Err(format!(
            "ValueError: could not convert string to float: {}",
            repr_cps(&cps)
        ));
    }
    match v {
        Value::String(t) => parse_float(t).ok_or_else(|| {
            format!(
                "ValueError: could not convert string to float: {}",
                repr_str(t)
            )
        }),
        _ => real(v),
    }
}

/// `float(v) if isinstance(v, (int, float)) and not isinstance(v, bool) else None`.
fn num(v: &Value) -> R<Option<f64>> {
    if is_real(v) && !is_bool(v) {
        real(v).map(Some)
    } else {
        Ok(None)
    }
}

/// `v` against 0 the way Python compares an int or float: a big int by its sign, never through a
/// float (`-10**400 <= 0` is true where `float(-10**400)` raises).
fn cmp_zero(v: &Value) -> Option<std::cmp::Ordering> {
    match marker(v) {
        Some(("$int", Value::String(d))) => Some(if d.starts_with('-') {
            std::cmp::Ordering::Less
        } else if d == "0" {
            std::cmp::Ordering::Equal
        } else {
            std::cmp::Ordering::Greater
        }),
        _ => real(v).ok()?.partial_cmp(&0.0),
    }
}

/// `int(round(x))` of a float, with Python's errors for NaN and infinity.
fn round_int_text(x: f64) -> R<String> {
    if x.is_nan() {
        Err("ValueError: cannot convert float NaN to integer".into())
    } else if x.is_infinite() {
        Err("OverflowError: cannot convert float infinity to integer".into())
    } else {
        Ok(float_int_text(x.round_ties_even()))
    }
}

/// A Python int: its exact decimal text, and its value (saturated past i128) for arithmetic.
#[derive(Clone, Debug, PartialEq)]
struct PInt {
    v: i128,
    big: BigInt,
    text: String,
}

impl PInt {
    fn of(v: i128) -> Self {
        Self {
            v,
            big: BigInt::from(v),
            text: v.to_string(),
        }
    }

    fn from_text(text: String) -> Self {
        let neg = text.starts_with('-');
        let v = text
            .parse::<i128>()
            .unwrap_or(if neg { i128::MIN } else { i128::MAX });
        // INFALLIBLE: `text` is always the canonical digits of an int read above.
        let big = text.parse::<BigInt>().unwrap_or_default();
        Self { v, big, text }
    }

    /// `float(n)`: Python's OverflowError past the largest float.
    fn float(&self) -> R<f64> {
        let f: f64 = self.text.parse().unwrap_or(f64::INFINITY);
        if f.is_finite() {
            Ok(f)
        } else {
            Err("OverflowError: int too large to convert to float".into())
        }
    }

    fn truthy(&self) -> bool {
        self.v != 0
    }
}

/// `int(x)` of an integral float: its exact digits.
fn float_int_text(f: f64) -> String {
    format!("{:.0}", f.trunc() + 0.0)
}

/// `int(v)`.
fn py_int(v: &Value) -> R<PInt> {
    match (marker(v), v) {
        (Some(("$int", Value::String(d))), _) => Ok(PInt::from_text(d.clone())),
        (Some(("$num", _)), _) | (None, Value::Number(_)) if !matches!(v, Value::Number(n) if !n.is_f64()) =>
        {
            let f = real(v)?;
            if f.is_nan() {
                Err("ValueError: cannot convert float NaN to integer".into())
            } else if f.is_infinite() {
                Err("OverflowError: cannot convert float infinity to integer".into())
            } else {
                Ok(PInt::from_text(float_int_text(f)))
            }
        }
        (None, Value::Number(n)) => Ok(PInt::from_text(n.to_string())),
        (None, Value::Bool(b)) => Ok(PInt::of(i128::from(*b))),
        (None, Value::String(t)) => parse_int(t)?.ok_or_else(|| invalid_literal(&repr_str(t))),
        (Some(("$utf16" | "$codepoints", _)), _) => {
            let cps = str_marker(v).unwrap_or_default();
            let chars: Option<String> = cps.iter().map(|c| char::from_u32(*c)).collect();
            let read = match chars {
                Some(t) => parse_int(&t)?,
                None => None,
            };
            read.ok_or_else(|| invalid_literal(&repr_cps(&cps)))
        }
        (Some(("$bytes", Value::Array(a))), _) => {
            let b: Vec<u8> = a
                .iter()
                .filter_map(|x| u8::try_from(x.as_u64()?).ok())
                .collect();
            let ascii = b
                .is_ascii()
                .then(|| b.iter().map(|c| char::from(*c)).collect::<String>());
            let read = match ascii {
                Some(t) => read_int(&t)?,
                None => None,
            };
            read.ok_or_else(|| invalid_literal(&py_compat::repr_bytes(&b)))
        }
        _ => Err(format!(
            "TypeError: int() argument must be a string, a bytes-like object or a real number, not '{}'",
            type_name(v)
        )),
    }
}

/// CPython's message, which shows at most 200 characters of the literal's repr (`%.200R`).
fn invalid_literal(shown: &str) -> String {
    let shown: String = shown.chars().take(200).collect();
    format!("ValueError: invalid literal for int() with base 10: {shown}")
}

/// The value of a decimal digit (general category Nd): its place in its run of ten.
fn decimal(c: char) -> Option<u32> {
    use unicode_general_category::{GeneralCategory, get_general_category};
    let nd = |c: char| get_general_category(c) == GeneralCategory::DecimalNumber;
    if !nd(c) {
        return None;
    }
    let mut start = u32::from(c);
    while start > 0 && char::from_u32(start - 1).is_some_and(nd) {
        start -= 1;
    }
    Some((u32::from(c) - start) % 10)
}

/// `int(s)` for a str: CPython first turns each non-ASCII decimal digit into its ASCII digit and
/// each non-ASCII space into a space (a character it can do neither with cannot be read).
fn parse_int(t: &str) -> R<Option<PInt>> {
    match ascii_number(t) {
        Some(ascii) => read_int(&ascii),
        None => Ok(None),
    }
}

/// The text CPython's `int()` and `float()` read a str as: each non-ASCII decimal digit as its
/// ASCII digit, each non-ASCII space as a space; `None` when another non-ASCII character is in it.
fn ascii_number(t: &str) -> Option<String> {
    let mut ascii = String::with_capacity(t.len());
    for c in t.chars() {
        if u32::from(c) < 127 {
            ascii.push(c);
        } else if py_compat::is_space(c) {
            ascii.push(' ');
        } else {
            ascii.push(char::from_digit(decimal(c)?, 10)?);
        }
    }
    Some(ascii)
}

/// `float(s)` for a str: the ASCII text above, ASCII whitespace round it, `_` only between digits.
fn parse_float(t: &str) -> Option<f64> {
    let ascii = ascii_number(t)?;
    let body = ascii.trim_matches([' ', '\t', '\n', '\r', '\u{b}', '\u{c}']);
    let b = body.as_bytes();
    for (i, &c) in b.iter().enumerate() {
        let digit = |j: Option<usize>| j.and_then(|j| b.get(j)).is_some_and(u8::is_ascii_digit);
        if c == b'_' && (!digit(i.checked_sub(1)) || !digit(Some(i + 1))) {
            return None;
        }
    }
    body.replace('_', "").parse::<f64>().ok()
}

/// CPython's base-10 reader over ASCII text: ASCII whitespace round it, a sign, digits with single
/// `_` between them, at most 4300 digits (checked once the literal is known to be valid).
fn read_int(t: &str) -> R<Option<PInt>> {
    let body = t.trim_matches([' ', '\t', '\n', '\r', '\u{b}', '\u{c}']);
    let (neg, digits) = match body.strip_prefix('-') {
        Some(rest) => (true, rest),
        None => (false, body.strip_prefix('+').unwrap_or(body)),
    };
    let b = digits.as_bytes();
    if b.is_empty() || !b[0].is_ascii_digit() {
        return Ok(None);
    }
    let run = b
        .iter()
        .position(|c| !c.is_ascii_digit() && *c != b'_')
        .unwrap_or(b.len());
    let scanned = &digits[..run];
    if scanned.contains("__") || scanned.ends_with('_') {
        return Ok(None);
    }
    if run < b.len() {
        return Ok(None);
    }
    let count = scanned.bytes().filter(u8::is_ascii_digit).count();
    if count > 4300 {
        return Err(format!(
            "ValueError: Exceeds the limit (4300 digits) for integer string conversion: value has {count} digits; use sys.set_int_max_str_digits() to increase the limit"
        ));
    }
    let clean: String = scanned.chars().filter(|c| *c != '_').collect();
    let trimmed = clean.trim_start_matches('0');
    let core = if trimmed.is_empty() { "0" } else { trimmed };
    let text = if neg && core != "0" {
        format!("-{core}")
    } else {
        core.to_string()
    };
    Ok(Some(PInt::from_text(text)))
}

/// `int(v or 0)`.
fn int_or0(v: &Value) -> R<PInt> {
    if truthy(v) {
        py_int(v)
    } else {
        Ok(PInt::of(0))
    }
}

/// The type name Python puts in `unhashable type: '...'`, or `None` for a hashable value.
fn unhashable(v: &Value) -> Option<&'static str> {
    match (marker(v), v) {
        (Some(("$tuple", Value::Array(a))), _) => a.iter().find_map(unhashable),
        (Some(("$set" | "$dict" | "$object", _)), _) => Some(type_name(v)),
        (Some(_), _) => None,
        (None, Value::Array(_)) => Some("list"),
        (None, Value::Object(_)) => Some("dict"),
        _ => None,
    }
}

fn hash_check(v: &Value) -> R<()> {
    match unhashable(v) {
        Some(t) => Err(format!("TypeError: unhashable type: '{t}'")),
        None => Ok(()),
    }
}

/// A Python set of caveat kinds: the str members, and whether any other hashable value is in it.
#[derive(Clone, Default)]
struct Kinds {
    strs: Vec<String>,
    other: bool,
}

impl Kinds {
    fn add(&mut self, v: &Value) -> R<()> {
        hash_check(v)?;
        match v {
            Value::String(k) if !self.strs.contains(k) => self.strs.push(k.clone()),
            Value::String(_) => {}
            _ => self.other = true,
        }
        Ok(())
    }

    fn has(&self, k: &str) -> bool {
        self.strs.iter().any(|x| x == k)
    }

    fn any(&self) -> bool {
        self.other || !self.strs.is_empty()
    }

    /// `self <= set(ks)` (true for an empty set).
    fn within(&self, ks: &[&str]) -> bool {
        !self.other && self.strs.iter().all(|x| ks.contains(&x.as_str()))
    }

    /// `self == set(ks)`.
    fn is(&self, ks: &[&str]) -> bool {
        self.within(ks) && ks.iter().all(|k| self.has(k))
    }

    fn minus(&self, ks: &[&str]) -> Self {
        Self {
            strs: self
                .strs
                .iter()
                .filter(|x| !ks.contains(&x.as_str()))
                .cloned()
                .collect(),
            other: self.other,
        }
    }
}

/// `Enum(v)` for a str-valued enum: the member's value, or the ValueError Python raises.
fn enum_of(v: &Value, values: &[&'static str], cls: &str) -> R<&'static str> {
    if let Value::String(t) = v
        && let Some(x) = values.iter().find(|x| **x == t)
    {
        return Ok(x);
    }
    Err(format!("ValueError: {} is not a valid {cls}", repr(v)))
}

/// `dict(v)`: a mapping as it is, a sequence of pairs read into one (string keys kept: no other
/// key can answer a string lookup), and Python's errors for the rest.
fn py_dict(v: &Value) -> R<Value> {
    if is_map(v) {
        return Ok(v.clone());
    }
    let elems = iterate(v)?;
    let mut out = Map::new();
    for (i, e) in elems.iter().enumerate() {
        let pair = iterate(e).map_err(|_| {
            format!(
                "TypeError: cannot convert dictionary update sequence element #{i} to a sequence"
            )
        })?;
        if pair.len() != 2 {
            return Err(format!(
                "ValueError: dictionary update sequence element #{i} has length {}; 2 is required",
                pair.len()
            ));
        }
        hash_check(&pair[0])?;
        if let Value::String(k) = &pair[0] {
            out.insert(k.clone(), pair[1].clone());
        }
    }
    Ok(Value::Object(out))
}

// ---------------------------------------------------------------------------------------------
// str methods and formatting
// ---------------------------------------------------------------------------------------------

/// `str.isalpha` for one character: general category L*.
fn is_alpha(c: char) -> bool {
    use unicode_general_category::{GeneralCategory as G, get_general_category};
    matches!(
        get_general_category(c),
        G::UppercaseLetter
            | G::LowercaseLetter
            | G::TitlecaseLetter
            | G::ModifierLetter
            | G::OtherLetter
    )
}

/// `s.upper()` of one character.
fn upper(c: char) -> String {
    c.to_uppercase().collect()
}

/// `s.capitalize()`: the first character in title case, the rest lower case.
fn capitalize(t: &str) -> String {
    let mut chars = t.chars();
    let Some(first) = chars.next() else {
        return String::new();
    };
    let lower_all = t.to_lowercase();
    let skip = first.to_lowercase().count();
    let rest: String = lower_all.chars().skip(skip).collect();
    format!("{}{rest}", titlecase(first))
}

fn titlecase(c: char) -> String {
    let u = c as u32;
    let single = match u {
        0x1c4..=0x1c6 => Some(0x1c5),
        0x1c7..=0x1c9 => Some(0x1c8),
        0x1ca..=0x1cc => Some(0x1cb),
        0x1f1..=0x1f3 => Some(0x1f2),
        0x1f80..=0x1faf => Some(u | 0x8),
        0x1fb3 | 0x1fbc => Some(0x1fbc),
        0x1fc3 | 0x1fcc => Some(0x1fcc),
        0x1ff3 | 0x1ffc => Some(0x1ffc),
        _ => None,
    };
    if let Some(ch) = single.and_then(char::from_u32) {
        return ch.to_string();
    }
    let pair = |a: u32, rest: &str| char::from_u32(a).map(|ch| format!("{ch}{rest}"));
    let special = match u {
        0x149 => pair(0x2bc, "N"),
        0x1fb2 => pair(0x1fba, "\u{345}"),
        0x1fb4 => pair(0x386, "\u{345}"),
        0x1fb7 => pair(0x391, "\u{342}\u{345}"),
        0x1fc2 => pair(0x1fca, "\u{345}"),
        0x1fc4 => pair(0x389, "\u{345}"),
        0x1fc7 => pair(0x397, "\u{342}\u{345}"),
        0x1ff2 => pair(0x1ffa, "\u{345}"),
        0x1ff4 => pair(0x38f, "\u{345}"),
        0x1ff7 => pair(0x3a9, "\u{342}\u{345}"),
        _ => None,
    };
    if let Some(t) = special {
        return t;
    }
    let up: Vec<char> = c.to_uppercase().collect();
    match up.split_first() {
        Some((f, rest)) if !rest.is_empty() => {
            let tail: String = rest.iter().collect::<String>().to_lowercase();
            format!("{f}{tail}")
        }
        _ => up.into_iter().collect(),
    }
}

/// `s[1:]`.
fn tail(t: &str) -> &str {
    t.char_indices().nth(1).map_or("", |(i, _)| &t[i..])
}

/// `s.splitlines()`.
fn splitlines(t: &str) -> Vec<&str> {
    let mut out = Vec::new();
    let mut start = 0;
    let mut it = t.char_indices().peekable();
    while let Some((i, c)) = it.next() {
        if matches!(
            c,
            '\n' | '\r'
                | '\u{b}'
                | '\u{c}'
                | '\u{1c}'
                | '\u{1d}'
                | '\u{1e}'
                | '\u{85}'
                | '\u{2028}'
                | '\u{2029}'
        ) {
            out.push(&t[start..i]);
            let mut end = i + c.len_utf8();
            if c == '\r' && it.peek().is_some_and(|(_, n)| *n == '\n') {
                it.next();
                end += 1;
            }
            start = end;
        }
    }
    if start < t.len() {
        out.push(&t[start..]);
    }
    out
}

/// `f"{x:.{prec}f}"`.
fn fmt_f(x: f64, prec: usize) -> String {
    if x.is_nan() {
        "nan".into()
    } else if x.is_infinite() {
        if x > 0.0 { "inf" } else { "-inf" }.into()
    } else {
        format!("{x:.prec$}")
    }
}

/// `f"{x:.{prec}g}"` (`prec` 6 for a bare `g`).
fn fmt_g(x: f64, prec: usize) -> String {
    if !x.is_finite() {
        return fmt_f(x, 0);
    }
    if x == 0.0 {
        return if x.is_sign_negative() { "-0" } else { "0" }.into();
    }
    let p = prec.max(1);
    let sci = format!("{:.*e}", p - 1, x);
    let (mant, exp) = sci.split_once('e').unwrap_or((&sci, "0"));
    let exp: i32 = exp.parse().unwrap_or(0);
    let trim = |t: &str| -> String {
        if t.contains('.') {
            t.trim_end_matches('0').trim_end_matches('.').to_string()
        } else {
            t.to_string()
        }
    };
    let p = i32::try_from(p).unwrap_or(i32::MAX);
    if (-4..p).contains(&exp) {
        let decimals = usize::try_from(p - 1 - exp).unwrap_or(0);
        trim(&format!("{x:.decimals$}"))
    } else {
        let sign = if exp < 0 { '-' } else { '+' };
        format!("{}e{sign}{:02}", trim(mant), exp.abs())
    }
}

/// `f"{n:,}"` of an int's text.
fn commas(text: &str) -> String {
    let (sign, digits) = text.strip_prefix('-').map_or(("", text), |d| ("-", d));
    let mut out = String::new();
    for (i, c) in digits.chars().enumerate() {
        if i > 0 && (digits.len() - i) % 3 == 0 {
            out.push(',');
        }
        out.push(c);
    }
    format!("{sign}{out}")
}

/// `format(v, ".{prec}f")` for any value.
fn format_value_f(v: &Value, prec: usize) -> R<String> {
    if is_real(v) {
        return real(v).map(|x| fmt_f(x, prec));
    }
    match v {
        Value::String(_) => {
            Err("ValueError: Unknown format code 'f' for object of type 'str'".into())
        }
        _ => Err(format!(
            "TypeError: unsupported format string passed to {}.__format__",
            type_name(v)
        )),
    }
}

/// Python's `max(a, b)` of two floats: `a` unless `b` is greater.
fn py_max(a: f64, b: f64) -> f64 {
    if b > a { b } else { a }
}

// ---------------------------------------------------------------------------------------------
// Regular expressions
// ---------------------------------------------------------------------------------------------

fn re(p: &str) -> Regex {
    // Python's `re` has no step limit: a long reviewer text must finish, never stop half-way.
    // INFALLIBLE: every pattern is a constant of this file, compiled by the unit tests.
    fancy_regex::RegexBuilder::new(p)
        .backtrack_limit(usize::MAX)
        .build()
        .unwrap_or_else(|e| panic!("bad pattern {p}: {e}"))
}

/// A Python `str` pattern (Unicode `\w`, `\s`, `\b`, `$`).
fn py(p: &str, ignorecase: bool) -> Regex {
    re(&py_re::re_pattern(p, ignorecase))
}

/// `pattern.sub(f, text)`.
fn sub(r: &Regex, text: &str, f: impl Fn(&Captures) -> String) -> String {
    let mut out = String::new();
    let mut last = 0;
    for caps in r.captures_iter(text).map_while(Result::ok) {
        let Some(m) = caps.get(0) else { continue };
        out.push_str(&text[last..m.start()]);
        out.push_str(&f(&caps));
        last = m.end();
    }
    out.push_str(&text[last..]);
    out
}

fn sub_str(r: &Regex, text: &str, with: &str) -> String {
    sub(r, text, |_| with.to_string())
}

fn group(c: &Captures, i: usize) -> String {
    c.get(i).map_or(String::new(), |m| m.as_str().to_string())
}

fn search(r: &Regex, text: &str) -> bool {
    r.is_match(text).unwrap_or(false)
}

/// `pattern.match(text, pos)`: the end of a match that starts at `pos`.
fn match_at(r: &Regex, text: &str, pos: usize) -> Option<usize> {
    match r.find_from_pos(text, pos) {
        Ok(Some(m)) if m.start() == pos => Some(m.end()),
        _ => None,
    }
}

fn lookup<'a>(table: &[(&str, &'a str)], k: &str) -> Option<&'a str> {
    table.iter().find(|(a, _)| *a == k).map(|(_, b)| *b)
}

// =============================================================================================
// contracts/engineering_text.plain
// =============================================================================================

/// `contracts/engineering_text.py`: the math markup a model writes, as the plain engineering text
/// a person reads. Public so other ports (the job status glue's reviewer reasoning) call this one.
pub mod engineering_text {
    use std::sync::LazyLock;

    use fancy_regex::Regex;

    use super::{group, lookup, match_at, re, search, sub, sub_str};

    const WS: &str = " \t\n\r\u{c}\u{b}";
    const NNBSP: &str = "\u{202f}";
    const GREEK: &str = "\u{391}-\u{3a9}\u{3b1}-\u{3c9}";
    const SUP_DIGITS: &str = "\u{2070}\u{b9}\u{b2}\u{b3}\u{2074}-\u{2079}";
    const SUP: &[(char, char)] = &[
        ('0', '⁰'),
        ('1', '¹'),
        ('2', '²'),
        ('3', '³'),
        ('4', '⁴'),
        ('5', '⁵'),
        ('6', '⁶'),
        ('7', '⁷'),
        ('8', '⁸'),
        ('9', '⁹'),
        ('+', '⁺'),
        ('-', '⁻'),
        ('−', '⁻'),
        ('=', '⁼'),
        ('(', '⁽'),
        (')', '⁾'),
        ('a', 'ᵃ'),
        ('b', 'ᵇ'),
        ('c', 'ᶜ'),
        ('d', 'ᵈ'),
        ('e', 'ᵉ'),
        ('f', 'ᶠ'),
        ('g', 'ᵍ'),
        ('h', 'ʰ'),
        ('i', 'ⁱ'),
        ('j', 'ʲ'),
        ('k', 'ᵏ'),
        ('l', 'ˡ'),
        ('m', 'ᵐ'),
        ('n', 'ⁿ'),
        ('o', 'ᵒ'),
        ('p', 'ᵖ'),
        ('r', 'ʳ'),
        ('s', 'ˢ'),
        ('t', 'ᵗ'),
        ('u', 'ᵘ'),
        ('v', 'ᵛ'),
        ('w', 'ʷ'),
        ('x', 'ˣ'),
        ('y', 'ʸ'),
        ('z', 'ᶻ'),
        ('A', 'ᴬ'),
        ('B', 'ᴮ'),
        ('D', 'ᴰ'),
        ('E', 'ᴱ'),
        ('G', 'ᴳ'),
        ('H', 'ᴴ'),
        ('I', 'ᴵ'),
        ('J', 'ᴶ'),
        ('K', 'ᴷ'),
        ('L', 'ᴸ'),
        ('M', 'ᴹ'),
        ('N', 'ᴺ'),
        ('O', 'ᴼ'),
        ('P', 'ᴾ'),
        ('R', 'ᴿ'),
        ('T', 'ᵀ'),
        ('U', 'ᵁ'),
        ('V', 'ⱽ'),
        ('W', 'ᵂ'),
    ];
    const SUB: &[(char, char)] = &[
        ('0', '₀'),
        ('1', '₁'),
        ('2', '₂'),
        ('3', '₃'),
        ('4', '₄'),
        ('5', '₅'),
        ('6', '₆'),
        ('7', '₇'),
        ('8', '₈'),
        ('9', '₉'),
        ('+', '₊'),
        ('-', '₋'),
        ('−', '₋'),
        ('=', '₌'),
        ('(', '₍'),
        (')', '₎'),
        ('a', 'ₐ'),
        ('e', 'ₑ'),
        ('h', 'ₕ'),
        ('i', 'ᵢ'),
        ('j', 'ⱼ'),
        ('k', 'ₖ'),
        ('l', 'ₗ'),
        ('m', 'ₘ'),
        ('n', 'ₙ'),
        ('o', 'ₒ'),
        ('p', 'ₚ'),
        ('r', 'ᵣ'),
        ('s', 'ₛ'),
        ('t', 'ₜ'),
        ('u', 'ᵤ'),
        ('v', 'ᵥ'),
        ('x', 'ₓ'),
        ('β', 'ᵦ'),
        ('γ', 'ᵧ'),
        ('ρ', 'ᵨ'),
        ('φ', 'ᵩ'),
        ('χ', 'ᵪ'),
    ];
    const SUP_AS_IS: &str = "*°′″‴†";
    const SUB_AS_IS: &str = "∞*′";
    const SYMBOLS: &[(&str, &str)] = &[
        ("alpha", "α"),
        ("beta", "β"),
        ("gamma", "γ"),
        ("delta", "δ"),
        ("epsilon", "ε"),
        ("varepsilon", "ε"),
        ("zeta", "ζ"),
        ("eta", "η"),
        ("theta", "θ"),
        ("vartheta", "ϑ"),
        ("iota", "ι"),
        ("kappa", "κ"),
        ("lambda", "λ"),
        ("mu", "μ"),
        ("nu", "ν"),
        ("xi", "ξ"),
        ("pi", "π"),
        ("rho", "ρ"),
        ("varrho", "ρ"),
        ("sigma", "σ"),
        ("tau", "τ"),
        ("upsilon", "υ"),
        ("phi", "φ"),
        ("varphi", "φ"),
        ("chi", "χ"),
        ("psi", "ψ"),
        ("omega", "ω"),
        ("Gamma", "Γ"),
        ("Delta", "Δ"),
        ("Theta", "Θ"),
        ("Lambda", "Λ"),
        ("Xi", "Ξ"),
        ("Pi", "Π"),
        ("Sigma", "Σ"),
        ("Upsilon", "Υ"),
        ("Phi", "Φ"),
        ("Psi", "Ψ"),
        ("Omega", "Ω"),
        ("times", "×"),
        ("cdot", "·"),
        ("div", "÷"),
        ("pm", "±"),
        ("mp", "∓"),
        ("ast", "*"),
        ("star", "*"),
        ("approx", "≈"),
        ("simeq", "≃"),
        ("sim", "~"),
        ("cong", "≅"),
        ("equiv", "≡"),
        ("propto", "∝"),
        ("ne", "≠"),
        ("neq", "≠"),
        ("le", "≤"),
        ("leq", "≤"),
        ("leqslant", "≤"),
        ("ge", "≥"),
        ("geq", "≥"),
        ("geqslant", "≥"),
        ("ll", "≪"),
        ("gg", "≫"),
        ("lt", "<"),
        ("gt", ">"),
        ("to", "→"),
        ("rightarrow", "→"),
        ("leftarrow", "←"),
        ("Rightarrow", "⇒"),
        ("leftrightarrow", "↔"),
        ("infty", "∞"),
        ("partial", "∂"),
        ("nabla", "∇"),
        ("sum", "∑"),
        ("int", "∫"),
        ("circ", "°"),
        ("degree", "°"),
        ("prime", "′"),
        ("dagger", "†"),
        ("ldots", "…"),
        ("dots", "…"),
        ("cdots", "…"),
        ("quad", " "),
        ("qquad", " "),
        ("enspace", " "),
        ("thinspace", NNBSP),
        ("celsius", "°C"),
        ("degreeCelsius", "°C"),
        ("metre", "m"),
        ("meter", "m"),
        ("second", "s"),
        ("kilogram", "kg"),
        ("gram", "g"),
        ("kelvin", "K"),
        ("pascal", "Pa"),
        ("newton", "N"),
        ("joule", "J"),
        ("watt", "W"),
        ("hertz", "Hz"),
        ("litre", "L"),
        ("liter", "L"),
        ("radian", "rad"),
        ("percent", "%"),
        ("kilo", "k"),
        ("mega", "M"),
        ("giga", "G"),
        ("milli", "m"),
        ("micro", "μ"),
        ("nano", "n"),
        ("centi", "c"),
        ("per", "/"),
        ("squared", "²"),
        ("cubed", "³"),
    ];
    const DROPPED: &[&str] = &[
        "left",
        "right",
        "big",
        "Big",
        "bigg",
        "Bigg",
        "bigl",
        "bigr",
        "Bigl",
        "Bigr",
        "displaystyle",
        "textstyle",
        "scriptstyle",
        "limits",
        "nolimits",
        "rm",
        "bf",
        "it",
        "mathstrut",
        "strut",
    ];
    const CONTROL_SYMBOLS: &[(&str, &str)] = &[
        (",", NNBSP),
        (";", " "),
        (":", " "),
        (">", " "),
        (" ", " "),
        ("!", ""),
        ("%", "%"),
        ("_", "_"),
        ("#", "#"),
        ("&", "&"),
        ("$", "$"),
        ("{", "{"),
        ("}", "}"),
    ];
    const TEXT_WRAPPERS: &[&str] = &[
        "text",
        "textrm",
        "textnormal",
        "textit",
        "textbf",
        "textsf",
        "texttt",
        "textup",
        "mbox",
        "emph",
    ];
    const MATH_WRAPPERS: &[&str] = &[
        "mathrm",
        "mathit",
        "mathbf",
        "mathsf",
        "mathtt",
        "mathcal",
        "mathbb",
        "mathnormal",
        "boldsymbol",
        "bm",
        "operatorname",
        "si",
        "unit",
        "num",
    ];
    const VULGAR: &[(&str, &str, &str)] = &[
        ("1", "2", "½"),
        ("1", "3", "⅓"),
        ("2", "3", "⅔"),
        ("1", "4", "¼"),
        ("3", "4", "¾"),
        ("1", "5", "⅕"),
        ("1", "6", "⅙"),
        ("1", "8", "⅛"),
    ];
    const ROOTS: &[(&str, &str)] = &[("", "√"), ("2", "√"), ("3", "∛"), ("4", "∜")];
    const OPERATOR_NAMES: &[&str] = &[
        "sin", "cos", "tan", "sec", "csc", "cot", "arcsin", "arccos", "arctan", "sinh", "cosh",
        "tanh", "exp", "log", "ln", "lg", "max", "min", "sup", "inf", "lim", "det", "arg", "dim",
        "gcd",
    ];
    const ACCENTS: &[(&str, &str)] = &[
        ("bar", "\u{304}"),
        ("overline", "\u{304}"),
        ("hat", "\u{302}"),
        ("widehat", "\u{302}"),
        ("tilde", "\u{303}"),
        ("widetilde", "\u{303}"),
        ("dot", "\u{307}"),
        ("ddot", "\u{308}"),
        ("vec", "\u{20d7}"),
    ];
    const EXTENSIONS: &str = "step|stp|stl|iges|igs|brep|x_t|sat|vtp|vtk|vtu|obj|ply|off|msh|unv|cgns|\
                          foam|h5|json|yaml|yml|txt|csv|log|dat|py|sh|zip|gz|tar|png|jpe?g|3mf|gltf|glb|dae";

    /// ASCII-only case folding of a pattern's letters (`re.ASCII | re.IGNORECASE`).
    fn ascii_ci(p: &str) -> String {
        p.chars()
            .map(|c| {
                if c.is_ascii_alphabetic() {
                    format!("[{}{}]", c.to_ascii_lowercase(), c.to_ascii_uppercase())
                } else {
                    c.to_string()
                }
            })
            .collect()
    }

    const W: &str = "A-Za-z0-9_";

    static PROTECTED: LazyLock<Regex> = LazyLock::new(|| {
        re(&format!(
            "(?s)```.*?```|`[^`\\n]+`|{https}://[^ \\t\\n\\r\\f\\v<>()\\[\\]`]+\
         |(?<![A-Za-z])[A-Za-z]:\\\\[{W} .()-]+\\\\[^ \\t\\n\\r\\f\\v`]*\
         |(?<![{W}/~.])(?:~|\\.{{1,2}})?/(?:[{W}.-]+/)+[{W}.-]*\
         |(?<![{W}.-])[{W}-]+(?:\\.[{W}-]+)*\\.(?:{ext})(?![{W}])",
            https = ascii_ci("https?"),
            ext = ascii_ci(EXTENSIONS)
        ))
    });
    static MATH_SPAN: LazyLock<Regex> = LazyLock::new(|| {
        re(
            r"(?s)\\\((?P<inline>.+?)\\\)|\\\[(?P<display>.+?)\\\]|\$\$(?P<block>.+?)\$\$|(?<![\\$A-Za-z0-9])\$(?=[^ \t\n$])(?P<dollar>[^$\n]{1,160}?)(?<=[^ \t\n\\])\$(?![A-Za-z0-9$])",
        )
    });
    static DOLLAR_IS_MATH: LazyLock<Regex> =
        LazyLock::new(|| re(&format!(r"[\\^_=]|^[A-Za-z{GREEK}]{{1,2}}\z")));
    static CONTROL: LazyLock<Regex> = LazyLock::new(|| re(r"(?s)\\(?:[A-Za-z]+|.)"));
    static SIGNED_DIGITS: LazyLock<Regex> = LazyLock::new(|| re(r"[\-−]?[0-9]+(?:\.[0-9]+)?"));
    static ATOM: LazyLock<Regex> = LazyLock::new(|| re(r"^[+\-−]?[^ \t\n+\-−×·/=<>≈≤≥^_()]+\z"));
    static SIMPLE: LazyLock<Regex> =
        LazyLock::new(|| re(&format!(r"^[+\-−]?[A-Za-z0-9.{GREEK}]+\z")));
    static LOWER_AFTER: LazyLock<Regex> = LazyLock::new(|| {
        re(&format!(
            r"(?:^|[^A-Za-z0-9_{GREEK}])[A-Za-z{GREEK}]{{1,3}}\z"
        ))
    });
    static RELATION: LazyLock<Regex> =
        LazyLock::new(|| re(r"[ \t\n]*([=≈≃≅≡≤≥≠<>~≪≫∝→←⇒↔×])[ \t\n]*"));
    static MATH_EN_DASH: LazyLock<Regex> = LazyLock::new(|| re(r"([0-9]) ?– ?([0-9])"));
    static MATH_LOPSIDED_HYPHEN: LazyLock<Regex> = LazyLock::new(|| re(r"([0-9])(?: -|- )([0-9])"));
    static DEGREE_UNIT: LazyLock<Regex> = LazyLock::new(|| re(r"°[ \t]+([CFK])(?![A-Za-z])"));
    static SPACES: LazyLock<Regex> = LazyLock::new(|| re(r"[ \t\n]{2,}"));
    static Y_PLUS: LazyLock<Regex> =
        LazyLock::new(|| re(r"(?<![A-Za-z0-9_+\-])y\+(?![A-Za-z0-9_+])"));
    static K_MODEL: LazyLock<Regex> = LazyLock::new(|| {
        re(
            r"(?<![A-Za-z0-9_])([kK])([-–])(omega|Omega|OMEGA|epsilon|Epsilon|EPSILON)(?![A-Za-z0-9_])",
        )
    });
    static TIMES_TEN: LazyLock<Regex> =
        LazyLock::new(|| re(&format!(r"([0-9]) ?[x*] ?(10[⁻⁺]?[{SUP_DIGITS}]+)")));
    static RANGE: LazyLock<Regex> = LazyLock::new(|| {
        re(
            r"(?<![A-Za-z0-9_.,\-–/:#])(?<!NACA )([0-9]+(?:\.[0-9]+)?)-([0-9]+(?:\.[0-9]+)?)(?![A-Za-z0-9_\-–/]|[.,][0-9])",
        )
    });
    static TRIGGER: LazyLock<Regex> =
        LazyLock::new(|| re(r"[\\^$_]|y\+|[kK][-–][OoEe]|[0-9]-[0-9]|[0-9] ?[x*] ?10"));

    fn char_at(t: &str, i: usize) -> Option<char> {
        t.get(i..).and_then(|r| r.chars().next())
    }

    fn prev_char(t: &str, i: usize) -> Option<char> {
        t.get(..i).and_then(|r| r.chars().next_back())
    }

    fn is_prose_letter(c: Option<char>) -> bool {
        c.is_some_and(|c| c.is_ascii_alphabetic())
    }

    fn is_greek(c: char) -> bool {
        ('\u{391}'..='\u{3a9}').contains(&c) || ('\u{3b1}'..='\u{3c9}').contains(&c)
    }

    /// `engineering_text.plain(text)`.
    pub fn plain(text: &str) -> String {
        if text.is_empty() || !search(&TRIGGER, text) {
            return text.to_string();
        }
        let mut out = String::new();
        let mut pos = 0;
        for m in PROTECTED.find_iter(text).map_while(Result::ok) {
            out.push_str(&free(&text[pos..m.start()]));
            out.push_str(m.as_str());
            pos = m.end();
        }
        out.push_str(&free(&text[pos..]));
        out
    }

    fn free(t: &str) -> String {
        if t.is_empty() {
            return String::new();
        }
        let mut parts = String::new();
        let mut pos = 0;
        for caps in MATH_SPAN.captures_iter(t).map_while(Result::ok) {
            let Some(m) = caps.get(0) else { continue };
            let named = ["inline", "display", "block"]
                .iter()
                .find_map(|n| caps.name(n).map(|g| g.as_str()).filter(|g| !g.is_empty()));
            let body = match named {
                Some(b) => b,
                None => {
                    let d = caps.name("dollar").map_or("", |g| g.as_str());
                    if !search(&DOLLAR_IS_MATH, d) {
                        continue;
                    }
                    d
                }
            };
            parts.push_str(&render(&t[pos..m.start()], false));
            parts.push_str(&math(body));
            pos = m.end();
        }
        parts.push_str(&render(&t[pos..], false));
        let t = sub(&TIMES_TEN, &parts, |c| {
            format!("{} × {}", group(c, 1), group(c, 2))
        });
        let t = sub_str(&Y_PLUS, &t, "y⁺");
        let t = sub(&K_MODEL, &t, |c| {
            let g = if group(c, 3).to_lowercase() == "omega" {
                "ω"
            } else {
                "ε"
            };
            format!("{}{}{g}", group(c, 1), group(c, 2))
        });
        sub(&RANGE, &t, |c| format!("{}–{}", group(c, 1), group(c, 2)))
    }

    fn math(body: &str) -> String {
        let t = render(body, true);
        let t = sub(&RELATION, &t, |c| format!(" {} ", group(c, 1)));
        let t = sub(&MATH_EN_DASH, &t, |c| {
            format!("{}–{}", group(c, 1), group(c, 2))
        });
        let t = sub(&MATH_LOPSIDED_HYPHEN, &t, |c| {
            format!("{}-{}", group(c, 1), group(c, 2))
        });
        let t = sub(&DEGREE_UNIT, &t, |c| format!("°{}", group(c, 1)));
        sub_str(&SPACES, &t, " ")
            .trim_matches(|c| WS.contains(c))
            .to_string()
    }

    fn render(src: &str, in_math: bool) -> String {
        let mut out: Vec<String> = Vec::new();
        let mut i = 0;
        while let Some(ch) = char_at(src, i) {
            let done = if ch == '\\' {
                command(src, i, in_math)
            } else if ch == '^' || ch == '_' {
                script(src, i, in_math)
            } else if in_math && WS.contains(ch) {
                let k = skip_ws(src, i);
                let kept = math_space_kept(last(&out), prev_char(src, i), char_at(src, k));
                Some((if kept { " " } else { "" }.to_string(), k))
            } else if in_math && (ch == '{' || ch == '}') {
                Some((String::new(), i + 1))
            } else if in_math && (ch == '~' || ch == '&') {
                Some((" ".to_string(), i + 1))
            } else {
                None
            };
            match done {
                Some((piece, j)) => {
                    out.push(piece);
                    i = j;
                }
                None => {
                    out.push(ch.to_string());
                    i += ch.len_utf8();
                }
            }
        }
        out.concat()
    }

    fn math_space_kept(last: Option<char>, before: Option<char>, after: Option<char>) -> bool {
        let (Some(last), Some(after)) = (last, after) else {
            return false;
        };
        if last == ',' || last == ';' {
            return true;
        }
        let number_end = last.is_ascii_digit()
            || "\u{2070}\u{b9}\u{b2}\u{b3}\u{2074}\u{2075}\u{2076}\u{2077}\u{2078}\u{2079}"
                .contains(last);
        if number_end && (after == '\\' || after.is_ascii_alphabetic()) {
            return true;
        }
        let spaced = "+-−±";
        before.is_some_and(|b| spaced.contains(b)) || spaced.contains(after)
    }

    fn last(out: &[String]) -> Option<char> {
        out.iter().rev().find_map(|p| p.chars().next_back())
    }

    fn skip_ws(src: &str, mut j: usize) -> usize {
        while let Some(c) = char_at(src, j).filter(|c| WS.contains(*c)) {
            j += c.len_utf8();
        }
        j
    }

    #[derive(PartialEq)]
    enum ArgKind {
        Group,
        Control,
        Char,
    }

    fn arg(src: &str, j: usize) -> Option<(ArgKind, String, usize)> {
        let j = skip_ws(src, j);
        let c = char_at(src, j)?;
        if c == '}' {
            return None;
        }
        if c == '{' {
            let mut depth = 0;
            let mut k = j;
            while let Some(c) = char_at(src, k) {
                if c == '\\' {
                    k += 1;
                    k += char_at(src, k).map_or(1, char::len_utf8);
                    continue;
                }
                if c == '{' {
                    depth += 1;
                } else if c == '}' {
                    depth -= 1;
                    if depth == 0 {
                        return Some((ArgKind::Group, src[j + 1..k].to_string(), k + 1));
                    }
                }
                k += c.len_utf8();
            }
            return None;
        }
        if c == '\\' {
            let end = match_at(&CONTROL, src, j)?;
            return Some((ArgKind::Control, src[j..end].to_string(), end));
        }
        Some((ArgKind::Char, c.to_string(), j + c.len_utf8()))
    }

    fn command(src: &str, i: usize, in_math: bool) -> Option<(String, usize)> {
        let j = match_at(&CONTROL, src, i)?;
        let word = &src[i + 1..j];
        if !is_prose_letter(word.chars().next()) {
            if let Some(sym) = lookup(CONTROL_SYMBOLS, word) {
                return Some((sym.to_string(), j));
            }
            if word == "\\" {
                return Some((
                    if in_math {
                        " ".to_string()
                    } else {
                        src[i..j].to_string()
                    },
                    j,
                ));
            }
            return None;
        }
        let done = control_word(src, word, j, in_math);
        if done.is_none() && in_math {
            return Some((word.to_string(), j));
        }
        done
    }

    fn control_word(src: &str, word: &str, j: usize, in_math: bool) -> Option<(String, usize)> {
        if TEXT_WRAPPERS.contains(&word) || MATH_WRAPPERS.contains(&word) {
            return Some(match arg(src, j) {
                None => (String::new(), j),
                Some((_, body, end)) => (render(&body, MATH_WRAPPERS.contains(&word)), end),
            });
        }
        if word == "textsuperscript" || word == "textsubscript" {
            let (_, body, end) = arg(src, j)?;
            let body = render(&body, false);
            return Some((
                if word == "textsuperscript" {
                    raise(&body)
                } else {
                    lower(&body)
                },
                end,
            ));
        }
        if matches!(word, "frac" | "dfrac" | "tfrac") {
            let (_, n, e1) = arg(src, j)?;
            let (_, d, e2) = arg(src, e1)?;
            let (top, bottom) = (math(&n), math(&d));
            let vulgar = VULGAR
                .iter()
                .find(|(a, b, _)| *a == top && *b == bottom)
                .map(|(_, _, v)| v.to_string());
            return Some((
                vulgar.unwrap_or_else(|| format!("{}/{}", operand(&top), operand(&bottom))),
                e2,
            ));
        }
        if word == "SI" || word == "qty" {
            let (_, value, e1) = arg(src, j)?;
            let (_, unit, e2) = arg(src, e1)?;
            return Some((format!("{} {}", math(&value), math(&unit)), e2));
        }
        if word == "sqrt" {
            let mut root = "√".to_string();
            let mut j = j;
            let k = skip_ws(src, j);
            if char_at(src, k) == Some('[') && src[k..].contains(']') {
                let close = k + src[k..].find(']').unwrap_or(0);
                let index = math(&src[k + 1..close]);
                root = lookup(ROOTS, &index).map_or_else(|| raise(&index) + "√", str::to_string);
                j = close + 1;
            }
            let (_, body, end) = arg(src, j)?;
            return Some((root + &operand(&math(&body)), end));
        }
        if let Some(mark) = lookup(ACCENTS, word) {
            let (_, body, end) = arg(src, j)?;
            let marked: String = math(&body)
                .chars()
                .map(|c| {
                    if WS.contains(c) {
                        c.to_string()
                    } else {
                        format!("{c}{mark}")
                    }
                })
                .collect();
            return Some((marked, end));
        }
        if let Some(sym) = lookup(SYMBOLS, word) {
            return Some((sym.to_string(), if in_math { skip_ws(src, j) } else { j }));
        }
        if DROPPED.contains(&word) {
            return Some((String::new(), if in_math { skip_ws(src, j) } else { j }));
        }
        if in_math {
            let k = skip_ws(src, j);
            let next = char_at(src, k);
            if OPERATOR_NAMES.contains(&word)
                && next.is_some_and(|c| c == '\\' || c.is_ascii_alphanumeric())
            {
                return Some((format!("{word} "), k));
            }
            return Some((word.to_string(), j));
        }
        None
    }

    fn script(src: &str, i: usize, in_math: bool) -> Option<(String, usize)> {
        let op = char_at(src, i)?;
        let before = prev_char(src, i);
        if !in_math {
            let raise_after =
                |c: char| c.is_ascii_alphanumeric() || ")]}°".contains(c) || is_greek(c);
            if op == '^' && !before.is_some_and(raise_after) {
                return None;
            }
            if op == '_' {
                let start = src[..i].char_indices().rev().nth(3).map_or(0, |(k, _)| k);
                if !(before == Some('}') || search(&LOWER_AFTER, &src[start..i])) {
                    return None;
                }
            }
        }
        let script = |body: &str| if op == '^' { raise(body) } else { lower(body) };
        if let Some(end) = match_at(&SIGNED_DIGITS, src, i + 1)
            && (in_math || op != '_')
        {
            return Some((script(&src[i + 1..end]), end));
        }
        let (kind, raw, end) = arg(src, i + 1)?;
        if !in_math {
            if kind == ArgKind::Group && (raw.chars().count() > 24 || raw.contains('\n')) {
                return None;
            }
            if kind == ArgKind::Control && lookup(SYMBOLS, &raw[1..]).is_none() {
                return None;
            }
            if kind == ArgKind::Char {
                if op == '_' {
                    return None;
                }
                let lone_letter =
                    is_prose_letter(raw.chars().next()) && !is_prose_letter(char_at(src, end));
                if !"+-*".contains(raw.as_str()) && !lone_letter {
                    return None;
                }
            }
        }
        let body = if kind == ArgKind::Char {
            raw
        } else {
            math(&raw)
        };
        Some((script(&body), end))
    }

    fn scripted(body: &str, table: &[(char, char)], as_is: &str, mark: char) -> String {
        let body = body.trim_matches(|c| WS.contains(c));
        if body.is_empty() {
            return String::new();
        }
        if body.chars().all(|c| as_is.contains(c)) {
            return body.to_string();
        }
        let mapped: Option<String> = body
            .chars()
            .map(|c| table.iter().find(|(a, _)| *a == c).map(|(_, b)| *b))
            .collect();
        if let Some(m) = mapped {
            return m;
        }
        if search(&SIMPLE, body) {
            format!("{mark}{body}")
        } else {
            format!("{mark}({body})")
        }
    }

    fn raise(body: &str) -> String {
        scripted(body, SUP, SUP_AS_IS, '^')
    }

    fn lower(body: &str) -> String {
        scripted(body, SUB, SUB_AS_IS, '_')
    }

    fn operand(r: &str) -> String {
        let r = r.trim_matches(|c| WS.contains(c));
        if search(&ATOM, r) {
            r.to_string()
        } else {
            format!("({r})")
        }
    }

    #[cfg(test)]
    mod tests {
        use super::*;

        #[test]
        fn every_pattern_compiles() {
            for r in [
                &PROTECTED,
                &MATH_SPAN,
                &DOLLAR_IS_MATH,
                &CONTROL,
                &SIGNED_DIGITS,
                &ATOM,
                &SIMPLE,
                &LOWER_AFTER,
                &RELATION,
                &MATH_EN_DASH,
                &MATH_LOPSIDED_HYPHEN,
                &DEGREE_UNIT,
                &SPACES,
                &Y_PLUS,
                &K_MODEL,
                &TIMES_TEN,
                &RANGE,
                &TRIGGER,
            ] {
                assert!(r.is_match("probe").is_ok());
            }
        }

        #[test]
        fn long_text_finishes() {
            let long = "a^2 ".to_string() + &"x ".repeat(60000);
            assert!(plain(&long).starts_with("a² x x"));
        }
    }
}

// =============================================================================================
// Other modules' words the closing message uses
// =============================================================================================

const MESH_ENGINES: &[(&str, &str)] = &[
    ("bodyfit", "hex core"),
    ("cfmesh", "even-layer cube mesh"),
    ("gmsh", "tetrahedral or shell mesh"),
    ("netgen", "tetrahedral mesh with wall layers"),
    ("snappy", "snapped cube mesh"),
    ("snappy_multiregion", "cube mesh, one per region"),
    ("snapgrid", "cube mesh, one per part"),
    ("vmtk", "tube mesh"),
];
const MESH_ENGINE_BUILDS: &[(&str, &str)] = &[
    ("bodyfit", "Hex core (wall layers + cube core)"),
    ("cfmesh", "Cube mesh (even layer along the wall)"),
    ("gmsh", "Tetrahedral or shell mesh"),
    ("netgen", "Tetrahedral mesh with wall layers"),
    ("snappy", "Cube mesh (cut and snapped to the wall)"),
    ("snappy_multiregion", "Cube mesh, one per region"),
    ("snapgrid", "Cube mesh, one per part (thermal model)"),
    ("vmtk", "Tube mesh"),
];

/// `display_names.engine_builds(key)`.
fn engine_builds(key: &Value) -> String {
    let k = strip(&s_or(key));
    lookup(MESH_ENGINE_BUILDS, &k)
        .or_else(|| lookup(MESH_ENGINES, &k))
        .map_or(k.clone(), str::to_string)
}

/// `engine_fallback.engine_label(name, start=, article=)` (the registry's label, else the name).
fn engine_label(name: &str, start: bool, article: &str) -> String {
    let k = strip(name);
    let mut label = lookup(MESH_ENGINES, &k).map_or(k.clone(), str::to_string);
    if !article.is_empty() && lookup(MESH_ENGINES, name).is_some() && name != "bodyfit" {
        let art = if article != "a" {
            article
        } else if label.chars().next().is_none_or(|c| {
            c.to_lowercase()
                .collect::<String>()
                .chars()
                .all(|l| "aeiou".contains(l))
        }) {
            "an"
        } else {
            "a"
        };
        label = format!("{art} {label}");
    }
    let first = label.split(' ').next().unwrap_or("");
    if start && first.chars().next().is_some_and(is_alpha) && first == first.to_lowercase() {
        label = format!(
            "{}{}",
            label.chars().next().map(upper).unwrap_or_default(),
            tail(&label)
        );
    }
    if label.is_empty() {
        name.to_string()
    } else {
        label
    }
}

/// `contracts/failure_cause.review_stopped_reason(marker)`.
fn review_stopped_reason(marker: &Value) -> &'static str {
    match strip(&s_or(marker)).as_str() {
        "reviewer_stalled" => "the reviewer stopped making progress before it reached a verdict",
        "reviewer_exhausted" => "the reviewer used up its time before it reached a verdict",
        "reviewer_crashed" => {
            "the review step failed with an error on our side before it reached a verdict - nothing about the mesh was found wrong"
        }
        "reviewer_render_unavailable" => {
            "the tool that draws the mesh for the review stopped working"
        }
        "reviewer_evidence_missing" => {
            "the review did not have everything it needs to judge the mesh"
        }
        _ => "Opus, which reviews the mesh, was not available",
    }
}

/// `contracts/mesh_machine.normal_cells()`: settings/policy.CELL_HARD_LIMIT.
fn normal_cells() -> i128 {
    std::env::var("CELL_HARD_LIMIT")
        .ok()
        .and_then(|v| parse_int(&v).ok().flatten())
        .map_or(8_000_000, |p| p.v)
}

/// `engines/verdict_limits.words(row)` for a list row (`op == "empty"`).
fn list_row_words(row: &Value) -> R<String> {
    let said = mget(row, "said");
    if truthy(said) {
        return Ok(s(said));
    }
    let raw = mget(row, "measured");
    let found: Vec<String> = match (marker(raw), raw) {
        (Some(("$tuple", Value::Array(a))), _) | (None, Value::Array(a)) => {
            a.iter().take(6).map(s).collect()
        }
        _ if truthy(raw) => vec![s(raw)],
        _ => Vec::new(),
    };
    let label = mget(row, "label");
    if found.is_empty() {
        return Ok(s_or(label));
    }
    if found
        .iter()
        .all(|x| x.starts_with('(') && x.contains(" mm"))
    {
        return Ok(format!("{}. At {}", s(label), found.join("; ")));
    }
    Ok(format!("{}: {}", s(label), found.join(", ")))
}

/// `pipeline/engine_fallback.attempts_account(record)`.
fn attempts_account(record: &Value) -> R<Vec<String>> {
    let mut rows: Vec<(PInt, Value)> = Vec::new();
    for a in items_of(mget(record, "attempts"))? {
        if !is_map(&a) {
            continue;
        }
        let n = int_or0(mget(&a, "attempt"))?;
        if n.v > 0 && mget(&a, "built") != &Value::Bool(false) {
            rows.push((n, a));
        }
    }
    if rows.len() < 2 {
        return Ok(Vec::new());
    }
    rows.sort_by(|x, y| x.0.big.cmp(&y.0.big));
    let mut out = vec!["What each attempt did:".to_string()];
    for (_, a) in rows {
        let reason = mget(&a, "reason");
        let reason = if truthy(reason) {
            s(reason)
        } else if mget(&a, "kind") == "passed" {
            "it passed".into()
        } else {
            "it did not produce a mesh that passed its checks".into()
        };
        out.push(format!(
            "  - Attempt {} ({}): {reason}.",
            s(mget(&a, "attempt")),
            engine_label(&s_or(mget(&a, "engine")), false, "")
        ));
    }
    Ok(out)
}

static RULE_PAREN: LazyLock<Regex> =
    LazyLock::new(|| py(r"\s*\((?:rule )?[A-Z]{2,}[\w-]*-\d+[a-z]?\)", false));

fn plain_why(why: &str) -> String {
    sub_str(&RULE_PAREN, why, "")
}

fn meshes_built(record: &Value) -> R<usize> {
    let mut n = 0;
    for a in items_of(mget(record, "attempts"))? {
        if is_map(&a)
            && int_or0(mget(&a, "attempt"))?.v > 0
            && mget(&a, "built") != &Value::Bool(false)
        {
            n += 1;
        }
    }
    Ok(n)
}

/// `pipeline/engine_fallback.delivered_note(record)`.
fn delivered_note(record: &Value) -> R<String> {
    let switches: Vec<Value> = items_of(mget(record, "switches"))?
        .into_iter()
        .filter(is_map)
        .collect();
    let by = s_or(mget(record, "delivered_by"));
    if by.is_empty() {
        return Ok(String::new());
    }
    let picked = mget(record, "delivered_from");
    let picked = if is_map(picked) { picked } else { &NULL };
    if truthy(picked) {
        let why_raw = mget(picked, "why");
        let why = plain_why(&if truthy(why_raw) {
            s(why_raw)
        } else {
            "it measured best of this run's meshes".into()
        });
        let raw = s_or(why_raw);
        let rules_why = raw.is_empty() || raw.contains("would not have changed that");
        if truthy(mget(picked, "refused")) && rules_why && meshes_built(record)? <= 1 {
            return Ok(String::new());
        }
        return Ok(format!(
            "This is the mesh from attempt {}, built with {}: {why}.",
            s(mget(picked, "attempt")),
            engine_label(&by, false, "a")
        ));
    }
    let (Some(first), Some(last)) = (switches.first(), switches.last()) else {
        return Ok(String::new());
    };
    if by != s_or(mget(last, "to")) {
        return Ok(String::new());
    }
    Ok(format!(
        "The first engine, {}, could not mesh this shape ({}), so this mesh was built with {} - same boundaries, same units, same settings you approved.",
        engine_label(&s(mget(first, "from")), false, "the"),
        s(mget(first, "reason")),
        engine_label(&s(mget(last, "to")), false, "a")
    ))
}

// ---- engines/cell_census ---------------------------------------------------------------------

const KINDS: [&str; 5] = ["hexahedra", "prisms", "tetrahedra", "pyramids", "polyhedra"];
const NO_CORE_WORDS: &str = "wall-layer prisms and tetrahedra";

fn pct(c: &Value, kind: &str) -> R<f64> {
    let row = or_get(c, kind)?;
    let p = or_get(row, "pct")?;
    if truthy(p) { py_float(p) } else { Ok(0.0) }
}

fn fill_cubes_pct(c: &Value) -> R<Option<f64>> {
    if !truthy(c) {
        return Ok(None);
    }
    let mut rows = Vec::new();
    for k in KINDS {
        rows.push(int_or0(or_get(or_get(c, k)?, "count")?)?);
    }
    let fill: BigInt = rows
        .iter()
        .enumerate()
        .filter(|(i, _)| *i != 1)
        .map(|(_, r)| &r.big)
        .sum();
    if fill <= BigInt::from(0) {
        return Ok(Some(0.0));
    }
    let hexa = 100.0 * rows[0].float()?;
    Ok(Some(hexa / PInt::from_text(fill.to_string()).float()?))
}

fn volume_cubes_pct(volume: &Value) -> R<Option<f64>> {
    if !is_map(volume) || !truthy(volume) {
        return Ok(None);
    }
    num(mget(volume, "hexahedra"))
}

fn has_cube_core(c: &Value, volume: &Value) -> R<bool> {
    if truthy(c) && pct(c, "hexahedra")? <= 0.0 {
        return Ok(false);
    }
    if let Some(v) = volume_cubes_pct(volume)? {
        return Ok(v >= 50.0);
    }
    Ok(fill_cubes_pct(c)?.is_some_and(|s| s >= 25.0))
}

fn pc(v: f64) -> String {
    if v >= 1.0 {
        format!("{}%", fmt_f(v, 0))
    } else if v > 0.0 {
        "under 1%".into()
    } else {
        "0%".into()
    }
}

fn census_line(c: &Value, layered: bool, volume: &Value, lead: bool) -> R<String> {
    if !truthy(c) {
        return Ok(String::new());
    }
    if lead && layered && is_map(volume) {
        let h = or_get_default(volume, "hexahedra")?;
        if h > 0.0 && pct(c, "hexahedra")? > 0.0 {
            let by_volume = py_float(mget(volume, "hexahedra"))?;
            return Ok(format!(
                "Cubes fill {} of the mesh's volume ({} of its cells). {}",
                pc(by_volume),
                pc(pct(c, "hexahedra")?),
                census_line(c, true, volume, false)?
            ));
        }
    }
    if layered {
        let mut parts = Vec::new();
        for k in ["tetrahedra", "pyramids", "polyhedra"] {
            if pct(c, k)? >= 1.0 {
                parts.push(format!("{} {k}", pc(pct(c, k)?)));
            }
        }
        let hexa = pct(c, "hexahedra")?;
        parts.push(if has_cube_core(c, volume)? {
            format!("{} cubes", pc(hexa))
        } else if hexa <= 0.0 {
            "no cubes".into()
        } else {
            format!("only {} cubes", pc(hexa))
        });
        let head = if pct(c, "prisms")? > 0.0 {
            format!(
                "Wall layers: {} of cells are prisms.",
                pc(pct(c, "prisms")?)
            )
        } else {
            "No wall layers.".into()
        };
        return Ok(format!("{head} Fill: {}.", parts.join(", ")));
    }
    let mut parts = Vec::new();
    for k in KINDS {
        if pct(c, k)? > 0.0 {
            parts.push(format!("{} {k}", pc(pct(c, k)?)));
        }
    }
    Ok(if parts.is_empty() {
        String::new()
    } else {
        format!("Cells: {}.", parts.join(", "))
    })
}

/// `float(m.get(k) or 0.0)`.
fn or_get_default(m: &Value, k: &str) -> R<f64> {
    let v = mget(m, k);
    if truthy(v) { py_float(v) } else { Ok(0.0) }
}

// ---- pipeline/cfd_wrap.caveat_lines ----------------------------------------------------------

/// `cad/surface_wrap._mm(m)`.
fn wrap_mm_of(m: f64) -> String {
    let mm = m * 1000.0;
    if mm >= 100.0 {
        format!("{} mm", fmt_f(mm, 0))
    } else if mm >= 10.0 {
        format!("{} mm", fmt_f(mm, 1))
    } else {
        format!("{} mm", fmt_g(mm, 2))
    }
}

fn wrap_caveat_lines(c: &Value) -> R<Vec<String>> {
    let mut lines = vec![
        "  - The mesh was built on a wrapped surface laid over your CAD, not on your exact faces."
            .to_string(),
    ];
    let words = strip(&s_or(mget(c, "words")));
    if !words.is_empty() {
        lines.push(format!("    {words}"));
        return Ok(lines);
    }
    let mut changed = Vec::new();
    for (key, said) in [
        ("sealed_gap_mm", "gaps narrower than about {} were closed"),
        ("sharp_edges_max_mm", "sharp edges were rounded by up to {}"),
        (
            "wall_to_file_max_mm",
            "the wall sits up to {} from your CAD at the worst point",
        ),
    ] {
        let v = mget(c, key);
        if truthy(v) {
            changed.push(said.replace("{}", &wrap_mm_of(py_float(v)? / 1000.0)));
        }
    }
    if !changed.is_empty() {
        lines.push(format!("    What changed: {}.", changed.join("; ")));
    }
    Ok(lines)
}

// ---- engines/resolution_policy.note_lines ----------------------------------------------------

/// `resolution_policy._num(v)`: a finite int or float, else None.
fn finite(v: &Value) -> R<Option<f64>> {
    Ok(num(v)?.filter(|f| f.is_finite()))
}

/// `float(x) or default` over an optional float.
fn or_default(v: Option<f64>, default: f64) -> f64 {
    v.filter(|x| *x != 0.0).unwrap_or(default)
}

fn note_lines(c: &Value) -> R<Vec<String>> {
    let nz = |v: Option<f64>| v.is_some_and(|x| x != 0.0);
    if mget(c, "kind") == "over_cell_limit" {
        let (cells, limit) = (finite(mget(c, "cells"))?, finite(mget(c, "limit"))?);
        let carried = finite(mget(c, "machine_cells"))?;
        if let (Some(cl), Some(l), Some(m)) = (cells, limit, carried)
            && cl != 0.0
            && l != 0.0
            && m != 0.0
            && m > l
            && cl <= m
        {
            return Ok(vec![format!(
                "  - The mesh has {} M cells. Make sure your solver machine has the memory for it.",
                fmt_f(cl / 1e6, 1)
            )]);
        }
        let first = match (cells, limit) {
            (Some(cl), Some(l)) if cl != 0.0 && l != 0.0 => format!(
                "  - The mesh has {} M cells, more than the {} M one job is built to.",
                fmt_f(cl / 1e6, 1),
                fmt_f(l / 1e6, 0)
            ),
            _ => "  - The mesh has more cells than one job is built to.".into(),
        };
        return Ok(vec![
            first,
            "    It is sound, so it is delivered as it is. Make sure your solver machine has the memory for it.".into(),
        ]);
    }
    let x = finite(mget(c, "cells_across"))?;
    let floor = or_default(finite(mget(c, "floor"))?, 12.0);
    let near = mget(c, "narrowest");
    let near = if is_map(near) { near } else { &NULL };
    let at = mget(near, "at_m");
    let width = finite(mget(near, "width_m"))?.map(|m| {
        let v = m * 1000.0;
        if v < 10.0 {
            format!("{} mm", fmt_g(v, 2))
        } else {
            format!("{} mm", fmt_f(v, 0))
        }
    });
    let mut head = "  - The narrowest gap".to_string();
    if let Some(w) = width {
        head += &format!(" (about {w} across");
        if truthy(at) {
            let mut parts = Vec::new();
            for v in iterate(at)? {
                parts.push(fmt_f(py_float(&v)? * 1000.0, 0));
            }
            head += &format!(", at ({}) mm", parts.join(", "));
        }
        head += ")";
    }
    let mut lines = vec![match x {
        Some(x) => format!(
            "{head} has about {} cells across it. The floor is {}.",
            fmt_f(x, 1),
            fmt_g(floor, 6)
        ),
        None => format!(
            "{head} has fewer cells across it than the floor of {}.",
            fmt_g(floor, 6)
        ),
    }];
    if let Some(x) = x.filter(|x| *x > 0.0) {
        lines.push(format!(
            "    That is {} cells short ({}% of the floor) at the narrowest 5% of the wall; the rest of the mesh is finer.",
            fmt_f(py_max(0.0, floor - x), 1),
            fmt_f(x / floor * 100.0, 0)
        ));
    }
    let plan = mget(c, "plan");
    let plan = if is_map(plan) { plan } else { &NULL };
    let (needed, limit) = (finite(mget(plan, "needed"))?, finite(mget(plan, "limit"))?);
    if truthy(mget(plan, "route_big")) && nz(needed) && nz(limit) {
        let (n, l) = (needed.unwrap_or(0.0), limit.unwrap_or(0.0));
        if PInt::from_text(float_int_text(l)).v != normal_cells() {
            lines.push(format!(
                "    The full rule for every gap would need about {} M cells, more than the {} M you asked for, so this mesh puts as many cells in the gaps as that allows.",
                fmt_f(n / 1e6, 0),
                fmt_g(l / 1e6, 3)
            ));
        } else {
            lines.push(format!(
                "    The full rule for every gap would need about {} M cells, more than the {} M one job can build, so this mesh puts as many cells in the gaps as that limit allows. A mesh of about {} M cells is meshed on a bigger machine.",
                fmt_f(n / 1e6, 0),
                fmt_f(l / 1e6, 0),
                fmt_f(n / 1e6, 0)
            ));
        }
    }
    lines.push("    The mesh is sound - no broken cells - so it is delivered. If the flow in that gap matters to you, a finer mesh there resolves it.".into());
    Ok(lines)
}

// ---- contracts/user_notes.result_lines and render/signoff_report.no_empty_leads ---------------

const PLAN_LEAD: &str = "From the plan you accepted:";
const REVIEWER_NOTE_LABEL: &str = "Reviewer note";

fn result_lines(remarks: &[String]) -> Vec<String> {
    remarks
        .iter()
        .map(|r| strip(r))
        .filter(|r| !r.is_empty())
        .map(|r| {
            if r.starts_with("From your ")
                || r.starts_with(PLAN_LEAD)
                || r.starts_with("Default")
                || r.starts_with("Our default")
            {
                r
            } else {
                format!("From your notes: {r}")
            }
        })
        .collect()
}

fn no_empty_leads(text: &str) -> String {
    let body = strip(text);
    // re.split(r"(?<=\.)\s+", ...): split at whitespace runs that follow a full stop
    let mut sentences = Vec::new();
    let mut start = 0;
    let chars: Vec<(usize, char)> = body.char_indices().collect();
    let mut k = 0;
    while k < chars.len() {
        let (i, c) = chars[k];
        if py_compat::is_space(c) && k > 0 && chars[k - 1].1 == '.' {
            let mut e = k;
            while e < chars.len() && py_compat::is_space(chars[e].1) {
                e += 1;
            }
            sentences.push(&body[start..i]);
            start = chars.get(e).map_or(body.len(), |(j, _)| *j);
            k = e;
            continue;
        }
        k += 1;
    }
    sentences.push(&body[start..]);
    let mut out = Vec::new();
    for sentence in sentences {
        let mut t = strip(sentence);
        while t.ends_with(':') {
            let head = t[..t.len() - 1]
                .trim_end_matches(py_compat::is_space)
                .to_string();
            t = match head.rfind(':') {
                Some(cut) => strip(&head[..=cut]),
                None => String::new(),
            };
        }
        if !t.is_empty() {
            out.push(t);
        }
    }
    let joined = out.join(" ");
    if matches!(
        rstrip_set(&joined, ":. "),
        "From your notes" | "From the plan you accepted"
    ) {
        String::new()
    } else {
        joined
    }
}

// =============================================================================================
// The record
// =============================================================================================

const MEASURED_VERDICT: &str = "measured_verdict";
const REVIEWER_NOTES: &str = "reviewer_notes";
const REVIEW_INCONCLUSIVE: &str = "review_inconclusive";
const REVIEW_CONCERNS: &str = "review_concerns";
const GATE_CONCERN: &str = "gate_concern";
const NARROW_PASSAGES: &str = "narrow_passages";
const RESOLUTION_SHORT: &str = "resolution_short";
const THIN_SHORT: &str = "thin_parts_short";
const OVER_CELL_LIMIT: &str = "over_cell_limit";
const PART_NEEDS_MORE: &str = "part_needs_more";
const FLUID_GAP_NAMED: &str = "fluid_gap_named";
const WRAPPED_SURFACE: &str = "wrapped_surface";
/// The measured verdict's key for the plain line of a mesh nobody reviewed.
const NOT_REVIEWED: &str = "not_reviewed";
/// The measured verdict's key for what Opus's own checker found not met.
const OPUS_UNMET: &str = "opus_unmet";
const PHYSICAL_SCALE: &str = "physical_scale";
const CAD_FIDELITY: &str = "cad_fidelity";
const DOMAIN_EXTENT: &str = "domain_extent";
const PAST_A_LIMIT_HEADING: &str = "Past a limit:";
const CANCELLED_MESSAGE: &str = "Cancelled by you.";
const NO_DOWNLOAD: &str = "No downloadable mesh deliverable is available.";

/// `FinalResult`, as `from_dict` reads a stored record: only what the message reads is kept.
struct Fr {
    status: &'static str,
    engine: Value,
    purpose: Value,
    effective_fidelity: Value,
    fidelity_source: Value,
    verdict: Option<&'static str>,
    execution: &'static str,
    caveats: Vec<Value>,
    ladder: Value,
    patch_ok: Value,
    category: Value,
    attempts: PInt,
    attempts_max: PInt,
    required_ready: bool,
    mesh_size: Value,
    warnings: bool,
    detail: String,
    next_step: String,
    retry_skipped: bool,
    parked: PInt,
    left: Value,
    notes: Vec<String>,
    marks: Vec<Value>,
    repair: Value,
    check_said: Vec<String>,
    lead: Vec<String>,
}

fn key<'a>(d: &Mapping<'a>, k: &str) -> R<&'a Value> {
    d.get(k).ok_or_else(|| format!("KeyError: {}", repr_str(k)))
}

fn dict_or_empty(v: &Value) -> Value {
    if is_map(v) {
        v.clone()
    } else {
        Value::Object(Map::new())
    }
}

/// `[str(r) for r in (v or []) if str(r).strip()]`.
fn nonblank_strs(v: &Value) -> R<Vec<String>> {
    Ok(items_of(v)?
        .iter()
        .map(s)
        .filter(|r| !py_compat::strip(r).is_empty())
        .collect())
}

fn enum_repr(cls: &str, v: &str) -> String {
    format!("<{cls}.{v}: '{v}'>")
}

/// `FinalResult.from_dict(d)`, then `__post_init__`'s invariant.
fn from_dict(dv: &Value) -> R<Fr> {
    let Some(d) = Mapping::of(dv) else {
        return Err("TypeError: final_result is not a mapping".into());
    };
    let v = d.get("schema_version").unwrap_or(&NULL);
    hash_check(v)?;
    let readable =
        matches!(v, Value::Number(n) if n.as_f64().is_some_and(|f| f == 4.0 || f == 5.0));
    if !readable {
        return Err(format!(
            "ValueError: final_result schema_version {} is not readable (accepted: [4, 5]) - refusing to render it",
            repr(v)
        ));
    }
    let empty = Value::String(String::new());
    let empty_list = Value::Array(Vec::new());
    key(&d, "job_id")?;
    key(&d, "owner_id")?;
    let status = enum_of(
        key(&d, "status")?,
        &["succeeded", "failed", "cancelled"],
        "TerminalStatus",
    )?;
    let rv = d.get("reviewer_verdict").unwrap_or(&NULL);
    let verdict = if rv.is_null() {
        None
    } else {
        Some(enum_of(rv, &["passed", "failed"], "ReviewVerdict")?)
    };
    let caveats = items_of(d.get("requirement_caveats").unwrap_or(&NULL))?;
    let ladder = dict_or_empty(d.get("engine_ladder").unwrap_or(&NULL));
    let not_reached = json!("not_reached");
    let execution = enum_of(
        get_or(&d, "review_execution", &not_reached),
        &["not_reached", "completed", "failed_to_complete"],
        "ReviewExecution",
    )?;
    let zero = json!(0);
    let attempts = py_int(get_or(&d, "attempts", &zero))?;
    let attempts_max = py_int(get_or(&d, "attempts_max", &zero))?;
    let required_ready = truthy(d.get("required_ready").unwrap_or(&NULL));
    iterate(get_or(&d, "delivered_types", &empty_list))?;
    let mesh_size = dict_or_empty(d.get("mesh_size").unwrap_or(&NULL));
    let warnings = !iterate(get_or(&d, "optional_warnings", &empty_list))?.is_empty();
    iterate(get_or(&d, "missing_outputs", &empty_list))?;
    let g = |k: &str| d.get(k).unwrap_or(&NULL);
    let fr = Fr {
        status,
        engine: get_or(&d, "engine", &empty).clone(),
        purpose: get_or(&d, "purpose", &empty).clone(),
        effective_fidelity: get_or(&d, "effective_mesh_fidelity", &empty).clone(),
        fidelity_source: get_or(&d, "mesh_fidelity_source", &empty).clone(),
        verdict,
        execution,
        caveats,
        ladder,
        patch_ok: g("patch_contract_ok").clone(),
        category: g("failure_category").clone(),
        attempts,
        attempts_max,
        required_ready,
        mesh_size,
        warnings,
        detail: s_or(g("failure_detail")),
        next_step: s_or(g("failure_next_step")),
        retry_skipped: truthy(g("retry_skipped")),
        parked: int_or0(g("review_parked"))?,
        left: {
            let left = dict_or_empty(g("review_left"));
            int_or0(g("review_truncated"))?;
            left
        },
        notes: nonblank_strs(g("notes_remarks"))?,
        marks: items_of(g("mark_results"))?
            .into_iter()
            .filter(is_map)
            .collect(),
        repair: dict_or_empty(g("repair")),
        check_said: nonblank_strs(g("check_said"))?,
        lead: nonblank_strs(g("lead"))?,
    };
    if fr.verdict.is_some() != (fr.execution == "completed") {
        return Err(format!(
            "ValueError: reviewer_verdict must be present exactly when review_execution == completed; got verdict={} execution={}",
            fr.verdict
                .map_or("None".into(), |v| enum_repr("ReviewVerdict", v)),
            enum_repr("ReviewExecution", fr.execution)
        ));
    }
    Ok(fr)
}

impl Fr {
    /// What `to_dict()` hands `review_outcome_of` and `asks_of`: the keys they read.
    fn record(&self) -> Value {
        json!({
            "requirement_caveats": self.caveats,
            "status": self.status,
            "reviewer_verdict": self.verdict,
            "failure_category": self.category,
        })
    }

    fn is_fea(&self) -> bool {
        strip(&s_or(&self.purpose)) == "structural"
    }

    fn count_noun(&self) -> String {
        let noun = s_or(mget(&self.mesh_size, "noun"));
        if !noun.is_empty() {
            noun
        } else if self.is_fea() {
            "elements".into()
        } else {
            "cells".into()
        }
    }

    fn valid_words(&self) -> String {
        let noun = self.count_noun();
        if noun == "cells" {
            if self.patch_ok == Value::Bool(true) && !self.is_fea() {
                "The mesh is valid and every boundary you named is there with the right type".into()
            } else {
                "The mesh is valid".into()
            }
        } else {
            format!("The mesh is valid: no broken or inverted {noun}")
        }
    }
}

// =============================================================================================
// The four readers of a stored record
// =============================================================================================

/// `review_outcome_of(fr)`.
pub fn review_outcome_of(fr: Option<serde_json::Value>) -> Result<Option<String>, String> {
    let fr = fr.unwrap_or(Value::Null);
    outcome_of(&fr).map(|o| o.map(str::to_string))
}

use run_outcome_rs::port::{asks_tally, asks_words, outcome_of};

/// `asks_of(fr)`.
pub fn asks_of(fr: Option<serde_json::Value>) -> Result<Option<serde_json::Value>, String> {
    run_outcome_rs::port::asks_of(fr)
}

/// `review_concerns_of(fr)`.
pub fn review_concerns_of(fr: Option<serde_json::Value>) -> Result<Vec<String>, String> {
    let fr = fr.unwrap_or(Value::Null);
    if !is_map(&fr) {
        return Ok(Vec::new());
    }
    let mut caveats: Vec<Value> = items_of(mget(&fr, "requirement_caveats"))?
        .into_iter()
        .filter(is_map)
        .collect();
    caveats.sort_by_key(|c| mget(c, "kind") != GATE_CONCERN);
    let mut out = Vec::new();
    for c in &caveats {
        let kind = mget(c, "kind");
        if kind == GATE_CONCERN && truthy(mget(c, "words")) {
            out.push(plain_rule_ids(&s(mget(c, "words"))));
        }
        if kind == REVIEW_CONCERNS {
            for item in items_of(mget(c, "items"))? {
                if is_map(&item) && truthy(mget(&item, "label")) {
                    let mark = if mget(&item, "severity") == "material" {
                        "Important: "
                    } else {
                        ""
                    };
                    out.push(format!("{mark}{}", s(mget(&item, "label"))));
                }
            }
        }
        if kind == MEASURED_VERDICT {
            for r in items_of(mget(c, "missed"))? {
                if is_map(&r) {
                    out.push(plan_said(&row_words(&r)?));
                }
            }
            for said in items_of(mget(c, OPUS_UNMET))? {
                out.push(s(&said));
            }
        }
    }
    Ok(out.into_iter().filter(|x| !x.is_empty()).collect())
}

/// `review_notes_of(fr)`.
pub fn review_notes_of(fr: Option<serde_json::Value>) -> Result<Vec<String>, String> {
    let fr = fr.unwrap_or(Value::Null);
    if !is_map(&fr) {
        return Ok(Vec::new());
    }
    let mut out = Vec::new();
    for c in items_of(mget(&fr, "requirement_caveats"))? {
        if is_map(&c) && mget(&c, "kind") == REVIEWER_NOTES {
            for i in items_of(mget(&c, "items"))? {
                if is_map(&i) {
                    out.push(note_text(&i, true));
                }
            }
        }
    }
    Ok(out.into_iter().filter(|x| !x.is_empty()).collect())
}

static VERDICT_TOKEN: LazyLock<Regex> = LazyLock::new(|| {
    py(
        r"^\s*(?:CONCERN|PASS|FAIL|PASSED|FAILED|OK)\s*[.:-]\s*",
        false,
    )
});
static PROCESS_WORDS: LazyLock<Regex> =
    LazyLock::new(|| py("adjudicat|wrong[- ]problem finding|rubric", true));
static EVIDENCE: LazyLock<Regex> = LazyLock::new(|| {
    let az = "[a-zA-Z\u{130}\u{131}\u{17f}\u{212a}]";
    let tags = py_re::re_pattern(r"\[(?:evidence|cites?)[^\]]*\]", true);
    let ids = py_re::re_pattern(r"\(\s*AZ-\d{3}(?:\s*,\s*AZ-\d{3})*\s*\)", false).replace("AZ", az);
    re(&format!("{tags}|{ids}"))
});
static SNAKE: LazyLock<Regex> = LazyLock::new(|| py(r"\b([a-z]+(?:_[a-z0-9]+)+)\b", false));
static SPACE_RUN: LazyLock<Regex> = LazyLock::new(|| py(r"\s+", false));
static SPACE_PUNCT: LazyLock<Regex> = LazyLock::new(|| py(r"\s+([.,;:])", false));

fn plain_finding(text: &str) -> String {
    let t = sub_str(&VERDICT_TOKEN, &strip(&engineering_text::plain(text)), "");
    let t = sub(&SNAKE, &sub_str(&EVIDENCE, &t, ""), |c| {
        group(c, 1).replace('_', " ")
    });
    let t = strip(&sub(&SPACE_PUNCT, &sub_str(&SPACE_RUN, &t, " "), |c| {
        group(c, 1)
    }));
    // re.split(r"(?<=[.!?])\s+(?=[A-Z])", t)
    let chars: Vec<(usize, char)> = t.char_indices().collect();
    let mut sentences = Vec::new();
    let (mut start, mut k) = (0, 0);
    while k < chars.len() {
        if k > 0 && py_compat::is_space(chars[k].1) && ".!?".contains(chars[k - 1].1) {
            let mut e = k;
            while e < chars.len() && py_compat::is_space(chars[e].1) {
                e += 1;
            }
            if e < chars.len() && chars[e].1.is_ascii_uppercase() {
                sentences.push(&t[start..chars[k].0]);
                start = chars[e].0;
                k = e;
                continue;
            }
        }
        k += 1;
    }
    sentences.push(&t[start..]);
    let kept: Vec<&str> = sentences
        .iter()
        .copied()
        .filter(|x| !x.is_empty() && !search(&PROCESS_WORDS, x))
        .collect();
    strip(&if kept.is_empty() {
        sentences.join(" ")
    } else {
        kept.join(" ")
    })
}

fn note_text(item: &Value, labelled: bool) -> String {
    let mut finding = plain_finding(&s_or(mget(item, "finding")));
    let label = sub_str(&VERDICT_TOKEN, &strip(&s_or(mget(item, "label"))), "");
    let bare = rstrip_set(&label, " .:");
    if !label.is_empty() && finding.to_lowercase().starts_with(&bare.to_lowercase()) {
        let rest: String = finding.chars().skip(bare.chars().count()).collect();
        finding = sub_str(&VERDICT_TOKEN, lstrip_set(&rest, " .:-"), "");
    }
    let body = if finding.is_empty() { label } else { finding };
    if !labelled {
        body
    } else if body.is_empty() {
        String::new()
    } else {
        format!("{REVIEWER_NOTE_LABEL}: {body}")
    }
}

// =============================================================================================
// The closing message
// =============================================================================================

static RULE_ID: LazyLock<Regex> = LazyLock::new(|| {
    py(
        r"\s*\((?:rule |see )?(?:LAD|VER|RUN|CFDREQ|NOTE|SW|STD|INS|WRAP|PLAN|SHMESH|SURF|MESH|ENG|FLOW|SHSTAGE|MIXED|RESULT)-[\w-]+\)",
        false,
    )
});
static THINGS_ASKED: LazyLock<Regex> =
    LazyLock::new(|| py(r"\bOf the (\d+) things? you asked for\b", false));
static ONE_ELEMENT: LazyLock<Regex> = LazyLock::new(|| py(r"\b1 element\(s\)", false));
static PAST_OF: LazyLock<Regex> =
    LazyLock::new(|| py(r" \(\d[\d,]* of [\d,]+ elements? past the limit\)$", false));
static TABS: LazyLock<Regex> = LazyLock::new(|| py(r"[ \t]{2,}", false));
static SPACE_DOT: LazyLock<Regex> = LazyLock::new(|| py(r"\s+\.", false));
static DOTS: LazyLock<Regex> = LazyLock::new(|| py(r"\.(\s*\.)+", false));
static WAY_ON: LazyLock<Regex> = LazyLock::new(|| py(r",? or name \w+ as the engine", false));

fn plain_rule_ids(text: &str) -> String {
    sub_str(&RULE_ID, text, "")
}

fn plan_said(text: &str) -> String {
    let mut t = text.to_string();
    if !t.contains("(from your flow conditions)")
        && !t.contains("the proposal you accepted")
        && !t.contains(", the default)")
        && !t.contains(", our default)")
    {
        return t;
    }
    t = t
        .replace(", as asked", ", as planned")
        .replace("than asked", "than planned");
    if let Some(rest) = t.strip_prefix("From your notes:") {
        t = format!("{PLAN_LEAD}{rest}");
        t = sub(&THINGS_ASKED, &t, |c| {
            let n = group(c, 1);
            format!("Of the {n} thing{} in it", if n == "1" { "" } else { "s" })
        });
    }
    t
}

fn row_words(r: &Value) -> R<String> {
    let text = if mget(r, "op") == "empty" && truthy(mget(r, "label")) {
        list_row_words(r)?
    } else {
        let w = mget(r, "words");
        s_or(if truthy(w) { w } else { mget(r, "label") })
    };
    let text = sub_str(&ONE_ELEMENT, &text, "1 element").replace("element(s)", "elements");
    Ok(text.replace("at a cusp in the CAD", "at a sharp point in the CAD"))
}

fn past_of_said(r: &Value) -> String {
    let (n, of) = (mget(r, "past"), mget(r, "past_of"));
    // (only the count is kept from a bool: True passes as the int 1, as Python's check lets it)
    let n = if is_int(n) && !is_bool(n) {
        py_int(n).ok()
    } else {
        None
    };
    let of = if is_int(of) { py_int(of).ok() } else { None };
    match (n, of) {
        (Some(n), Some(of)) if n.v > 0 && of.v > 0 => format!(
            " ({} of {} element{} past the limit)",
            commas(&n.text),
            commas(&of.text),
            if of.v == 1 { "" } else { "s" }
        ),
        _ => String::new(),
    }
}

fn unrepeated(line: &str, said: &str) -> String {
    let mut t = plan_said(line);
    for row in splitlines(said) {
        let body = strip(row);
        if !row.starts_with("  - ") || body.chars().count() < 42 {
            continue;
        }
        let cut = sub_str(&PAST_OF, tail(tail(&body)), "");
        let cut = rstrip_set(&cut, ".");
        if t.contains(cut) {
            t = t.replace(cut, "");
        }
    }
    let t = strip(&sub_str(
        &DOTS,
        &sub_str(&SPACE_DOT, &sub_str(&TABS, &t, " "), "."),
        ".",
    ));
    no_empty_leads(&t)
}

fn measured_rows(c: &Value, kinds: &Kinds) -> R<Vec<Value>> {
    let mut out = Vec::new();
    for r in items_of(mget(c, "missed"))? {
        if !is_map(&r) {
            continue;
        }
        let k = s_or(mget(&r, "key"));
        let elsewhere = match k.as_str() {
            "requirement_near_misses" => Some(DOMAIN_EXTENT),
            "size_concerns" => Some(PHYSICAL_SCALE),
            "passage_cells_across" => Some(NARROW_PASSAGES),
            _ => None,
        };
        let by_note = (k == "passage_cells_across").then_some(RESOLUTION_SHORT);
        if !elsewhere.is_some_and(|x| kinds.has(x)) && !by_note.is_some_and(|x| kinds.has(x)) {
            out.push(r);
        }
    }
    Ok(out)
}

fn render_left(left: &Value) -> R<String> {
    let count = int_or0(mget(left, "count"))?;
    let codes = mget(left, "codes");
    let mut pairs = Mapping::of(codes).map(|m| m.items()).unwrap_or_default();
    pairs.sort_by(|a, b| match (&a.0, &b.0) {
        (Value::String(x), Value::String(y)) => x.cmp(y),
        _ => Ordering::Equal,
    });
    let what: Vec<String> = pairs
        .iter()
        .map(|(code, n)| format!("{} {}", s(n), s(code).replace('_', " ")))
        .collect();
    let what = what.join(", ");
    let one = count.v == 1;
    let things = if one {
        "1 thing".to_string()
    } else {
        format!("{} things", count.text)
    };
    Ok(format!(
        "You chose to leave {things} as {}{}, so the run went on with the part as it stands. It still failed, and there is nothing new to ask you about, so the run ends here rather than asking you the same questions again.",
        if one { "it was" } else { "they were" },
        if what.is_empty() {
            String::new()
        } else {
            format!(" ({what})")
        }
    ))
}

fn render_parked(count: &PInt) -> String {
    let things = if count.v == 1 {
        "1 thing".to_string()
    } else {
        format!("{} things", count.text)
    };
    format!(
        concat!(
            "The repair is waiting on you. It left {things} for you to decide, and nothing was ",
            "changed without you: your file is as it was except for the repairs it was sure of. ",
            "Review them and the run will pick up from there."
        ),
        things = things
    )
}

fn render_standalone(repair: &Value) -> String {
    let counts = mget(repair, "counts");
    let (found, fixed) = (mget(counts, "found"), mget(counts, "fixed"));
    let tally = if is_int(found) && is_int(fixed) && truthy(found) {
        format!(": {} of {} problems fixed", s(fixed), s(found))
    } else {
        String::new()
    };
    let outcome = s_or(mget(repair, "outcome"));
    let changed = outcome == "repaired" || outcome == "partly_repaired";
    let applied_false = mget(repair, "applied") == &Value::Bool(false);
    if changed && truthy(mget(repair, "waiting_for_review")) {
        return format!(
            concat!(
                "We found fixes{tally} that need your approval, but we could not set up the ",
                "review, so nothing was applied. Your original STEP is unchanged; please run the ",
                "repair again."
            ),
            tally = tally
        );
    }
    if applied_false && truthy(mget(repair, "declined_by_person")) {
        return "You kept your original CAD, so the repair's changes were not applied. Your original STEP is unchanged; the repair report says what we found.".into();
    }
    if changed && applied_false {
        return format!(
            concat!(
                "We found fixes{tally}, but they change your part more than we apply without ",
                "your approval, so they were not applied. Your original STEP is unchanged; the ",
                "repair report says what we found."
            ),
            tally = tally
        );
    }
    match outcome.as_str() {
        "repaired" => format!(
            concat!(
                "Your CAD was repaired{tally}. Download the repaired STEP and the repair report ",
                "below."
            ),
            tally = tally
        ),
        "partly_repaired" => format!(
            concat!(
                "Your CAD was partly repaired{tally}. Download the repaired STEP below; the ",
                "repair report says what was left as is and why."
            ),
            tally = tally
        ),
        "unchanged" => "Your CAD was checked and nothing needed changing. Your original STEP is handed back below.".into(),
        _ => "We couldn't repair your CAD automatically, so it is unchanged. Your original STEP is handed back below, and the repair report says what we found.".into(),
    }
}

fn render_change_review(repair: &Value) -> R<String> {
    let biggest = num(mget(repair, "max_change_mm"))?;
    let mut threshold = num(mget(repair, "review_threshold_mm"))?;
    if threshold.is_none() {
        threshold = num(mget(repair, "allowed_change_mm"))?;
    }
    let why = match (biggest, threshold) {
        (Some(b), Some(t)) if b > t => format!(
            " The largest change is {} mm; changes over {} mm need your approval.",
            fmt_g(b, 3),
            fmt_g(t, 3)
        ),
        _ => String::new(),
    };
    let then = if mget(repair, "choice") == "standalone" {
        "Approve them and we'll give you the repaired STEP, or keep your original file."
    } else {
        "Approve them and we'll mesh the repaired part, or keep your original and we'll mesh that."
    };
    Ok(format!(
        concat!(
            "Some fixes change your part more than we apply without your approval, so the repair ",
            "is waiting for your review.{why} Your original file is unchanged until you decide. ",
            "{then}"
        ),
        why = why,
        then = then
    ))
}

fn checked_before_line(fr: &Fr) -> String {
    if fr.status == "cancelled" || fr.check_said.is_empty() {
        return String::new();
    }
    let said: Vec<String> = fr
        .check_said
        .iter()
        .map(|x| strip(x))
        .filter(|x| !x.is_empty())
        .map(|x| {
            if x.ends_with(['.', '!', '?']) {
                x
            } else {
                format!("{x}.")
            }
        })
        .collect();
    if said.is_empty() {
        String::new()
    } else {
        format!("Checked before meshing: {}", said.join(" "))
    }
}

fn notes_told(fr: &Fr, said: &str) -> Vec<String> {
    let remarks: Vec<String> = fr
        .notes
        .iter()
        .filter(|r| !r.starts_with("Most of the time, "))
        .cloned()
        .collect();
    result_lines(&remarks)
        .iter()
        .map(|x| unrepeated(x, said))
        .filter(|x| !x.is_empty())
        .collect()
}

/// `render_message_dict(fr)`: the closing message of a stored record.
pub fn render_message_dict(fr: serde_json::Value) -> Result<String, String> {
    let record = from_dict(&py_dict(&fr)?)?;
    let text = render_message(&record)?;
    let lead: &[String] = if record.status == "cancelled" {
        &[]
    } else {
        &record.lead
    };
    Ok(plain_rule_ids(&if lead.is_empty() {
        text
    } else {
        let mut all = lead.to_vec();
        all.push(text);
        all.join("\n")
    }))
}

fn render_message(fr: &Fr) -> R<String> {
    let repair = &fr.repair;
    let cancelled = fr.status == "cancelled";
    if truthy(mget(repair, "candidate_lost")) && !cancelled {
        return Ok(if truthy(mget(repair, "candidate_unreachable")) {
            "We couldn't reach the repaired part you approved just now, so nothing was applied. Your original file is unchanged. Run the repair again to get a fresh result to review."
        } else {
            "The repaired part you reviewed is no longer stored, so we can't apply it. Your original file is unchanged. Run the repair again to get a fresh result to review."
        }
        .into());
    }
    if fr.parked.v > 0 && fr.status == "failed" {
        if truthy(mget(repair, "waiting_for_review")) {
            return render_change_review(repair);
        }
        return Ok(render_parked(&fr.parked));
    }
    if mget(repair, "choice") == "standalone" && !cancelled {
        return Ok(render_standalone(repair));
    }
    let outcome = render_outcome(fr)?;
    let mut text = [vec![outcome.clone()], notes_told(fr, &outcome)]
        .concat()
        .join("\n");
    let checked = checked_before_line(fr);
    if !checked.is_empty() {
        text = format!("{text}\n{checked}");
    }
    let ladder = &fr.ladder;
    let offer = mget(ladder, "offer");
    if fr.status == "succeeded" {
        let mut extra = vec![delivered_note(ladder)?];
        if is_map(offer) && truthy(mget(offer, "optional")) {
            extra.push(strip(&s_or(mget(offer, "text"))));
        }
        let mut all = vec![text];
        all.extend(extra.into_iter().filter(|e| !e.is_empty()));
        return Ok(all.join("\n"));
    }
    if fr.status == "failed" && truthy(&fr.left) {
        text = format!("{text}\n{}", render_left(&fr.left)?);
    }
    if fr.status == "failed" {
        let mut all = vec![text];
        all.extend(attempts_account(ladder)?);
        text = all.join("\n");
    }
    if fr.status == "failed" && is_map(offer) && !strip(&s_or(mget(offer, "text"))).is_empty() {
        return Ok(format!("{text}\n{}", strip(&s(mget(offer, "text")))));
    }
    Ok(text)
}

fn mm_text(metres: &Value) -> R<Option<String>> {
    if !is_real(metres) || is_bool(metres) || cmp_zero(metres).is_some_and(|o| o.is_le()) {
        return Ok(None);
    }
    let m = real(metres)?;
    let mm = m * 1000.0;
    Ok(Some(if mm >= 10.0 {
        format!("{} mm", fmt_f(mm, 0))
    } else {
        format!("{} mm", fmt_g(mm, 2))
    }))
}

fn narrow_passage_lines(c: &Value) -> R<Vec<String>> {
    let width = mm_text(mget(c, "width_m"))?;
    let share = num(mget(c, "share"))?;
    let x = num(mget(c, "cells_across"))?;
    let floor = or_default(num(mget(c, "floor"))?, 12.0);
    let main_w = mm_text(mget(c, "main_way_width_m"))?;
    let main_x = num(mget(c, "main_cells_across"))?;
    let mut first = "  - The narrowest gaps".to_string();
    if let Some(w) = &width {
        first += &format!(" are about {w} across");
    }
    if let Some(sh) = share {
        first += &format!(
            "{} cover about {}% of the wall",
            if width.is_some() { " and" } else { "" },
            fmt_g(py_max(sh * 100.0, 0.1), 2)
        );
    }
    let mut lines = vec![format!("{first}.")];
    lines.push(format!(
        "    They have about {} cells across them. The floor is {}.",
        x.map_or("too few".into(), |x| fmt_f(x, 1)),
        fmt_g(floor, 6)
    ));
    let mut way = "    The flow can go round these gaps".to_string();
    if let Some(w) = main_w {
        way += &format!(": its main way through is at least {w} across");
        if let Some(mx) = main_x {
            way += &format!(", with about {} or more cells across it", fmt_f(mx, 1));
        }
    }
    lines.push(format!("{way}. So the mesh is delivered."));
    let spots = num(mget(c, "spots"))?;
    let aim = or_default(num(mget(c, "aim"))?, 13.0);
    let (need, limit) = (num(mget(c, "cells_needed"))?, num(mget(c, "cell_limit"))?);
    let narrow = mm_text(mget(c, "spot_narrowest_m"))?;
    let where_ = mget(c, "spot_where_m");
    if let Some(sp) = spots.filter(|x| *x != 0.0) {
        let is_seq = matches!(
            (marker(where_), where_),
            (Some(("$tuple", _)), _) | (None, Value::Array(_))
        );
        let at = if is_seq && py_len(where_)? == 3 {
            let mut parts = Vec::new();
            for v in iterate(where_)? {
                parts.push(fmt_f(py_float(&v)? * 1000.0, 0));
            }
            format!(" at ({}) mm", parts.join(", "))
        } else {
            String::new()
        };
        let narrowest = narrow.map_or(String::new(), |n| format!(", the narrowest {n} across{at}"));
        lines.push(format!(
            "    The mesh plan found {} narrow place(s){narrowest}. The rule is {} cells across every gap.",
            fmt_f(sp, 0),
            fmt_g(aim, 6)
        ));
    }
    match need {
        Some(n) if n != 0.0 && limit.is_none_or(|l| n > l) => {
            let bigger = if n > normal_cells() as f64 {
                " - that mesh runs on a bigger machine."
            } else {
                "."
            };
            lines.push(format!(
                "    {} cells across all of them takes about {} million cells{bigger}",
                fmt_g(aim, 6),
                fmt_g(n / 1e6, 3)
            ));
        }
        _ => lines.push("    A finer mesh resolves these gaps.".into()),
    }
    lines.push(format!("    {GO_AGAIN}"));
    Ok(lines)
}

fn concern_lines(c: &Value) -> R<Vec<String>> {
    let mut items: Vec<Value> = items_of(mget(c, "items"))?
        .into_iter()
        .filter(is_map)
        .collect();
    items.sort_by_key(|i| mget(i, "severity") != "material");
    let mut lines = Vec::new();
    for item in &items {
        let mark = if mget(item, "severity") == "material" {
            "IMPORTANT - "
        } else {
            ""
        };
        lines.push(format!("  - {mark}{}", s(mget(item, "label"))));
        if truthy(mget(item, "finding")) {
            lines.push(format!("    Reviewer: {}", s(mget(item, "finding"))));
        }
        if truthy(mget(item, "asked_for_rebuild")) {
            lines.push(
                "    (the review asked for a rebuild for this; the rebuild could not satisfy it)"
                    .into(),
            );
        }
    }
    Ok(lines)
}

fn caveat_lines(c: &Value, kind: &Value, kinds: &Kinds, all_kinds: &Kinds) -> R<Vec<String>> {
    let k = kind.as_str().unwrap_or("");
    let mut lines = Vec::new();
    match k {
        MEASURED_VERDICT => {
            if kinds.has(GATE_CONCERN) {
                lines.push(PAST_A_LIMIT_HEADING.to_string());
            }
            for r in measured_rows(c, all_kinds)? {
                lines.push(format!(
                    "  - {}{}",
                    plan_said(&row_words(&r)?),
                    past_of_said(&r)
                ));
            }
        }
        DOMAIN_EXTENT => {
            let (req, meas, ruler) = (
                get(c, "requested")?,
                get(c, "measured")?,
                get(c, "ruler_m")?,
            );
            let dir = get(c, "direction")?;
            if [req, meas, ruler].iter().all(|v| is_real(v) && !is_bool(v)) {
                lines.push(format!(
                    "  - {} margin: requested {}, delivered {} reference-lengths (1 reference-length = {} m)",
                    s(dir),
                    fmt_g(real(req)?, 6),
                    fmt_g(real(meas)?, 6),
                    fmt_g(real(ruler)?, 6)
                ));
            } else {
                let d = if truthy(dir) {
                    s(dir)
                } else {
                    "a domain".into()
                };
                lines.push(format!(
                    "  - {d} margin fell short of the request (see the result record)"
                ));
            }
        }
        "layer_coverage" => {
            let cov = format_value_f(get(c, "coverage_pct")?, 1)?;
            let (cw, ct) = (get(c, "cells_with")?, get(c, "cells_targeted")?);
            let counts = if is_int(cw) && is_int(ct) {
                format!(" ({} of {} targeted wall cells)", s(cw), s(ct))
            } else {
                String::new()
            };
            lines.push(format!(
                "  - near-wall prism layers were added on {cov}% of the targeted wall cells{counts}. Skin friction and y+ are unreliable on the uncovered wall area, and integrated force coefficients (drag, lift) will be biased by it."
            ));
            let per = get(c, "per_patch")?;
            let per_len = if truthy(per) { py_len(per)? } else { 0 };
            if per_len > 1 {
                let Some(m) = Mapping::of(per) else {
                    return Err(format!(
                        "AttributeError: '{}' object has no attribute 'items'",
                        type_name(per)
                    ));
                };
                for (n, v) in m.items() {
                    lines.push(format!(
                        "    - patch {}: reached {} of {} target layers ({}% of target thickness)",
                        s(&n),
                        s(get(v, "layers")?),
                        s(get(v, "target")?),
                        s(get(v, "coverage_pct")?)
                    ));
                }
            }
            if truthy(get(c, "finding")?) {
                lines.push(format!(
                    "    Reviewer's finding: {}",
                    engineering_text::plain(&s(get(c, "finding")?))
                ));
            }
        }
        REVIEW_INCONCLUSIVE => {
            let n = get(c, "reruns")?;
            let n = if is_int(n) && !is_bool(n) {
                py_int(n)?
            } else {
                PInt::of(0)
            };
            let again = match n.v {
                v if v <= 0 => String::new(),
                1 => " (it was started again once)".into(),
                2 => " (it was started again twice)".into(),
                _ => format!(" (it was started again {} times)", n.text),
            };
            lines.push(format!(
                "  - the final visual review did not finish{again}: {}. So no review verdict was reached on this mesh against your brief. That is on our side, not your geometry's.",
                review_stopped_reason(get(c, "marker")?)
            ));
        }
        REVIEW_CONCERNS => lines.extend(concern_lines(c)?),
        NARROW_PASSAGES => lines.extend(narrow_passage_lines(c)?),
        PHYSICAL_SCALE => {
            let words = strip(&s_or(get(c, "words")?));
            if words.is_empty() {
                lines.push("  - The mesh is not a believable size for what it is. Check the unit of the file.".into());
            } else {
                lines.push(format!("  - {words}"));
                lines.push("    Every check on the mesh itself passed, but a mesh at the wrong scale gives wrong results. If the unit is wrong, that is the thing to change. ".to_string() + GO_AGAIN);
            }
        }
        WRAPPED_SURFACE => lines.extend(wrap_caveat_lines(c)?),
        RESOLUTION_SHORT | OVER_CELL_LIMIT => lines.extend(note_lines(c)?),
        PART_NEEDS_MORE | FLUID_GAP_NAMED => {
            lines.push(format!("  - {}", strip(&s_or(get(c, "words")?))))
        }
        CAD_FIDELITY => {
            for i in items_of(get(c, "items")?)? {
                let t = strip(&s(&i));
                if !t.is_empty() {
                    lines.push(format!("  - {t}"));
                }
            }
            if !lines.is_empty() {
                lines.push("    The mesh is sound and every boundary you named is there. If these spots matter for your analysis, a finer mesh there follows the CAD more closely.".into());
            }
        }
        GATE_CONCERN => {
            let words = get(c, "words")?;
            let words = if truthy(words) {
                s(words)
            } else {
                "a check refused this mesh".into()
            };
            lines.push(format!("  - {words}."));
            if truthy(get(c, "more")?) {
                lines.push(format!("    {}.", s(get(c, "more")?)));
            }
            if truthy(get(c, "way_on")?) {
                let w = strip(&sub_str(&WAY_ON, &s(get(c, "way_on")?), ""));
                lines.push(format!("    To get a better mesh: {w}."));
            }
        }
        _ => lines
            .push("  - a stated deviation of an unrecognized kind (see the result record)".into()),
    }
    Ok(lines)
}

/// The caveat's kind as `(c or {}).get("kind") or "domain_extent"`.
fn kind_of(c: &Value) -> R<Value> {
    let k = or_get(c, "kind")?;
    Ok(if truthy(k) {
        k.clone()
    } else {
        json!(DOMAIN_EXTENT)
    })
}

fn heading(kinds: &Kinds) -> &'static str {
    if kinds.is(&[DOMAIN_EXTENT]) {
        "Delivered with stated deviations from your request:"
    } else if kinds.is(&[MEASURED_VERDICT]) {
        PAST_A_LIMIT_HEADING
    } else if kinds.is(&[REVIEW_INCONCLUSIVE]) {
        "Delivered with a stated caveat:"
    } else if kinds.is(&[REVIEW_CONCERNS]) {
        "Delivered with the reviewer's concerns:"
    } else if kinds.any() && kinds.within(&[NARROW_PASSAGES, RESOLUTION_SHORT, FLUID_GAP_NAMED]) {
        "Delivered with a note on its narrowest gaps:"
    } else if kinds.any() && kinds.within(&[OVER_CELL_LIMIT, PART_NEEDS_MORE]) {
        "Delivered with a note on its size:"
    } else if kinds.is(&[PHYSICAL_SCALE]) {
        "Delivered with a concern about its size:"
    } else if kinds.is(&[WRAPPED_SURFACE]) {
        "Delivered on a wrapped surface:"
    } else if kinds.is(&[CAD_FIDELITY]) {
        "Delivered with a note on how closely it follows your CAD:"
    } else if kinds.has(GATE_CONCERN) {
        "Did not pass:"
    } else {
        "Delivered with stated deviations:"
    }
}

fn closing(fr: &Fr, kinds: &Kinds) -> R<Option<String>> {
    let core = kinds.minus(&[
        NARROW_PASSAGES,
        PHYSICAL_SCALE,
        RESOLUTION_SHORT,
        OVER_CELL_LIMIT,
        WRAPPED_SURFACE,
        CAD_FIDELITY,
        GATE_CONCERN,
        PART_NEEDS_MORE,
        FLUID_GAP_NAMED,
    ]);
    let tell = |t: &str| {
        format!(
            "{}{t} before you rely on the results. {GO_AGAIN}",
            fr.valid_words()
        )
    };
    Ok(if kinds.has(GATE_CONCERN) {
        Some(format!(
            "The mesh is valid, but the check above did not pass, so it is delivered as it is. Weigh it before you rely on the results. {GO_AGAIN}"
        ))
    } else if core.has(MEASURED_VERDICT) {
        let asks = asks_tally(&fr.record())?;
        Some(match asks {
            Some((missed, total, unchecked)) if missed != BigInt::from(0) => {
                let w = asks_words(&missed, &total, &unchecked);
                tell(&format!(", but {w}: each is listed above. Weigh them"))
            }
            _ => tell(". The figures above are past the mesh's limits: weigh them"),
        })
    } else if core.is(&[DOMAIN_EXTENT]) {
        Some("Every mesh-quality check passed; only the margins above fell short of the request. Rebuild with relaxed constraints if they matter for your analysis.".into())
    } else if core.is(&[REVIEW_INCONCLUSIVE]) {
        Some(format!(
            "{}, but the review did not finish. Look it over yourself before you rely on it. {GO_AGAIN}",
            fr.valid_words()
        ))
    } else if core.has(REVIEW_CONCERNS) && !core.has("layer_coverage") {
        Some(tell(
            ". The reviewer's points above are for you to weigh: look at those areas",
        ))
    } else if core.any() {
        Some("The mesh passes all structural quality gates and a pressure-operator solvability check - the case will run. The quality review judged near-wall layer coverage short of its bar; treat near-wall quantities accordingly.".into())
    } else {
        None
    })
}

fn engine_line(fr: &Fr) -> R<String> {
    let name = engine_builds(&fr.engine);
    let size = &fr.mesh_size;
    if truthy(mget(size, "engine_words")) {
        return Ok(format!("Engine: {}", s(mget(size, "engine_words"))));
    }
    let cen = mget(size, "cell_census");
    if mget(size, "cell_census_layered") == &Value::Bool(true) && is_map(cen) && truthy(cen) {
        let vol = mget(size, "cell_census_volume_pct");
        let vol = if is_map(vol) { vol } else { &NULL };
        let words = if !truthy(cen) || has_cube_core(cen, vol)? {
            name
        } else {
            format!("{NO_CORE_WORDS} (no cube core in this mesh)")
        };
        return Ok(format!("Engine: {words}"));
    }
    let planned = if s_or(&fr.engine) == "bodyfit" && s_or(&fr.purpose) == "internal_cfd" {
        NO_CORE_WORDS.into()
    } else {
        name
    };
    Ok(format!("Engine: {planned}"))
}

fn mesh_size_line(fr: &Fr) -> R<String> {
    let sz = &fr.mesh_size;
    let cells = mget(sz, "cells");
    if is_bool(cells) || !is_real(cells) || cmp_zero(cells).is_some_and(|o| o.is_le()) {
        return Ok(String::new());
    }
    let c = round_int_text(real(cells)?)?;
    let machine = s_or(mget(sz, "machine"));
    let on = if machine.is_empty() {
        String::new()
    } else {
        format!(", built on {machine}")
    };
    let mut line = format!("Size: {} {}{on}.", commas(&c), fr.count_noun());
    let need = mget(sz, "needs_cells");
    if is_real(need)
        && !is_bool(need)
        && cmp_zero(need).is_some_and(|o| o.is_gt())
        && !truthy(mget(sz, "held"))
    {
        let m = real(need)? / 1e6;
        let millions = if m < 10.0 {
            format!("{} million", fmt_g(m, 2))
        } else {
            format!("{} million", round_int_text(m)?)
        };
        line += &format!(" This part needs about {millions} cells for a good mesh.");
    }
    let ts = mget(sz, "true_size");
    if is_map(ts) && truthy(ts) && truthy(mget(ts, "words")) {
        line += &format!("\n{}", s(mget(ts, "words")));
    }
    let wrap = mget(sz, "wrap");
    let wrap = if is_map(wrap) { wrap } else { &NULL };
    let mut noted = false;
    for c in &fr.caveats {
        if or_get(c, "kind")? == WRAPPED_SURFACE && or_get(c, "source")? == "mesh" {
            noted = true;
            break;
        }
    }
    if truthy(wrap) && (truthy(mget(wrap, "words")) || truthy(mget(wrap, "first_cell_words"))) {
        let said: Vec<String> = [
            if noted { &NULL } else { mget(wrap, "words") },
            mget(wrap, "first_cell_words"),
        ]
        .iter()
        .filter(|x| truthy(x))
        .map(|x| s(x))
        .collect();
        if !said.is_empty() {
            line += &format!("\n{}", said.join(" "));
        }
    }
    let cen = mget(sz, "cell_census");
    if is_map(cen) && truthy(cen) {
        let vol = mget(sz, "cell_census_volume_pct");
        let vol = if is_map(vol) { vol } else { &NULL };
        let said = census_line(
            cen,
            mget(sz, "cell_census_layered") == &Value::Bool(true),
            vol,
            true,
        )?;
        if !said.is_empty() {
            line += &format!("\n{said}");
        }
    }
    for told in items_of(mget(sz, "told"))? {
        line += &format!("\n{}", s(&told));
    }
    if truthy(mget(sz, "no_cube_core")) {
        line += &format!("\nNo cube core: {}.", s(mget(sz, "no_cube_core")));
    }
    Ok(line)
}

fn fidelity_line(fr: &Fr) -> String {
    if fr.is_fea() || !truthy(&fr.effective_fidelity) || !truthy(&fr.fidelity_source) {
        return String::new();
    }
    let tier = strip(&s_or(&fr.effective_fidelity)).to_lowercase();
    if tier.is_empty() {
        return String::new();
    }
    let suffix = if s(&fr.fidelity_source) == "user" {
        "user requested"
    } else {
        "system default"
    };
    format!("Mesh detail preference: {} ({suffix})", capitalize(&tier))
}

fn marks_not_made_words(rows: &[Value]) -> String {
    let n = rows
        .iter()
        .filter(|r| matches!(mget(r, "status").as_str(), Some("not_done" | "partly")))
        .count();
    if n == 0 {
        return String::new();
    }
    format!(
        "the mesh passed its checks, but {n} change{} you asked for {} not made.",
        if n == 1 { "" } else { "s" },
        if n == 1 { "was" } else { "were" }
    )
}

fn render_success(fr: &Fr) -> R<String> {
    let mut lines: Vec<String> = Vec::new();
    let mut all_kinds = Kinds::default();
    for c in &fr.caveats {
        all_kinds.add(&kind_of(c)?)?;
    }
    let mut shown = Vec::new();
    for c in &fr.caveats {
        let k = or_get(c, "kind")?;
        if k == REVIEWER_NOTES || k == THIN_SHORT {
            continue;
        }
        if k == MEASURED_VERDICT && measured_rows(c, &all_kinds)?.is_empty() {
            continue;
        }
        shown.push(c);
    }
    let mut keyed = Vec::new();
    for c in shown {
        keyed.push((or_get(c, "kind")? != GATE_CONCERN, c));
    }
    keyed.sort_by_key(|(k, _)| *k);
    if !keyed.is_empty() {
        let mut kinds = Kinds::default();
        let mut kind_values = Vec::new();
        for (_, c) in &keyed {
            let k = kind_of(c)?;
            kinds.add(&k)?;
            kind_values.push(k);
        }
        lines.push(heading(&kinds).to_string());
        for ((_, c), k) in keyed.iter().zip(&kind_values) {
            lines.extend(caveat_lines(c, k, &kinds, &all_kinds)?);
        }
        let core = kinds.minus(&[
            NARROW_PASSAGES,
            PHYSICAL_SCALE,
            RESOLUTION_SHORT,
            OVER_CELL_LIMIT,
            WRAPPED_SURFACE,
            CAD_FIDELITY,
            GATE_CONCERN,
            PART_NEEDS_MORE,
            FLUID_GAP_NAMED,
        ]);
        if kinds.has(WRAPPED_SURFACE) && !core.any() {
            lines.push("The mesh passed every automatic check. It follows the wrap, not your exact CAD: for a mesh on your exact surface, close the gaps and remove the crossing faces in the CAD, then upload the fixed file.".into());
        }
        if let Some(close) = closing(fr, &kinds)? {
            lines.push(close);
        }
    }
    lines.push("Mesh generation completed successfully.".into());
    if truthy(&fr.engine) {
        lines.push(engine_line(fr)?);
    }
    let ladder = &fr.ladder;
    let moved = mget(ladder, "first_pick");
    let moved = strip(&s_or(if is_map(moved) {
        mget(moved, "words")
    } else {
        &NULL
    }));
    if !moved.is_empty() {
        lines.push(moved);
    }
    let size = mesh_size_line(fr)?;
    if !size.is_empty() {
        lines.push(size);
    }
    let fid = fidelity_line(fr);
    if !fid.is_empty() {
        lines.push(fid);
    }
    if !fr.required_ready {
        lines.push("Required deliverable: prepared".into());
    }
    let mut measured = None;
    for c in &fr.caveats {
        if or_get(c, "kind")? == MEASURED_VERDICT {
            measured = Some(c);
            break;
        }
    }
    let mut said = 0;
    for c in &fr.caveats {
        if or_get(c, "kind")? == REVIEWER_NOTES {
            for i in items_of(get(c, "items")?)? {
                if is_map(&i) && !note_text(&i, false).is_empty() {
                    said += 1;
                }
            }
        }
    }
    if said > 0 {
        let one = said == 1;
        lines.push(format!(
            "The AI reviewer left {} for you to weigh; {} in the panel beside the mesh. Reviewer notes do not decide the result.",
            if one { "a note".to_string() } else { format!("{said} notes") },
            if one { "it is" } else { "they are" }
        ));
    }
    if measured.is_some() || all_kinds.has(GATE_CONCERN) {
        let record = fr.record();
        let said_outcome = outcome_of(&record)?.unwrap_or("");
        let mut verdict = match said_outcome {
            "passed_with_notes" => "passed, with notes".to_string(),
            "asks_not_met" => "delivered, but not everything you asked for was met".into(),
            "delivered_with_concerns" => "delivered with concerns".into(),
            "delivered_not_reviewed" => "delivered, not reviewed".into(),
            _ => "passed".into(),
        };
        let asks = if said_outcome == "asks_not_met" {
            asks_tally(&record)?
        } else {
            None
        };
        if let Some((missed, total, unchecked)) = asks {
            verdict = format!("delivered, but {}", asks_words(&missed, &total, &unchecked));
        } else if let Some(m) =
            measured.filter(|m| mget(m, "outcome") == "concerns" && !all_kinds.has(GATE_CONCERN))
        {
            let n = items_of(mget(m, "missed"))?
                .iter()
                .filter(|r| is_map(r))
                .count();
            verdict = if n > 0 {
                format!(
                    "delivered with {n} limit{} not met",
                    if n == 1 { "" } else { "s" }
                )
            } else {
                "delivered with limits not met".into()
            };
        }
        if verdict == "passed" {
            let marks = marks_not_made_words(&fr.marks);
            if !marks.is_empty() {
                verdict = marks;
            }
        }
        // a mesh nobody reviewed is said so beside any verdict, once
        let unreviewed = s_or(measured.map_or(&NULL, |m| mget(m, NOT_REVIEWED)));
        if !unreviewed.is_empty() && !fr.lead.join("\n").contains(&unreviewed) {
            verdict = format!("{verdict}. {unreviewed}");
        }
        lines.push(format!("Verdict: {verdict}"));
    } else if fr.verdict == Some("passed") {
        lines.push("Review: passed".into());
    } else if fr.execution == "failed_to_complete" {
        lines.push("Review: did not finish (see above)".into());
    } else if fr.verdict == Some("failed") {
        lines.push("Review: delivered with concerns (see above)".into());
    }
    if fr.warnings {
        lines.push(
            "Note: an optional preview could not be prepared, but your mesh is ready.".into(),
        );
    }
    Ok(lines.join("\n"))
}

const CATEGORIES: &[&str] = &[
    "incompatible_requirements",
    "authoring_failed",
    "native_execution_failed",
    "required_output_missing",
    "gate_failed",
    "input_rejected",
    "review_rejected",
    "attempts_exhausted",
    "delivery_failed",
    "timed_out",
    "internal_pipeline_failure",
    "worker_lost",
    "never_started",
];

/// `_CATEGORY_META[cat]`: (headline, retry-sensible, user-change-needed).
fn category_meta(cat: &str) -> (&'static str, bool, bool) {
    match cat {
        "incompatible_requirements" => (
            "The requested setup cannot be meshed as specified.",
            false,
            true,
        ),
        "authoring_failed" => ("The mesh specification could not be prepared.", true, false),
        "native_execution_failed" => (
            "The mesh could not be generated for this geometry.",
            true,
            false,
        ),
        "required_output_missing" => (
            "The mesh run finished without producing the required output.",
            true,
            false,
        ),
        "gate_failed" => ("The mesh did not pass one of its checks.", true, false),
        "input_rejected" => ("The geometry cannot be meshed as it is.", false, true),
        "review_rejected" => ("The mesh did not pass review.", true, false),
        "attempts_exhausted" => (
            "A valid mesh could not be produced within the allowed attempts.",
            true,
            false,
        ),
        "delivery_failed" => (
            "The mesh was built but could not be stored for download.",
            true,
            false,
        ),
        "timed_out" => ("The job ran out of time before completing.", true, false),
        "worker_lost" => (
            "The worker running this job was lost before it finished.",
            true,
            false,
        ),
        "never_started" => ("No worker picked this run up.", true, false),
        _ => (
            "Something went wrong on our side while running the job.",
            true,
            false,
        ),
    }
}

/// `failure_cause.GO_AGAIN`: the one way on after a run that ended.
const GO_AGAIN: &str = "To go again, say so in this chat, with anything to change first; the new run starts when you press Proceed on its card.";

/// `errors.user_message_for(_CATEGORY_CLASS[cat])` for the categories errors.py owns, without its way on.
fn class_message(cat: &str) -> Option<(&'static str, bool)> {
    match cat {
        "input_rejected" => Some((
            "This geometry cannot be meshed as it is - the problem is in the geometry file, not our systems. Fix the geometry and upload it again.",
            false,
        )),
        "worker_lost" => Some((
            "The worker running this job was lost before it finished, so the run was marked failed. This is on our side, not your geometry or request. ",
            true,
        )),
        "never_started" => Some((
            "No worker picked this run up, so it never started and was marked failed. This is on our side, not your geometry or request. ",
            true,
        )),
        _ => None,
    }
}

fn render_outcome(fr: &Fr) -> R<String> {
    if fr.status == "succeeded" {
        return render_success(fr);
    }
    if fr.status == "cancelled" {
        let lines = [
            CANCELLED_MESSAGE,
            &format!("No mesh was delivered. {GO_AGAIN}"),
        ];
        return Ok(lines.join("\n"));
    }
    let cat = if truthy(&fr.category) {
        enum_of(&fr.category, CATEGORIES, "FailureCategory")?
    } else {
        "internal_pipeline_failure"
    };
    let (headline, retry_ok, user_change) = category_meta(cat);
    let mut lines = vec!["Mesh generation did not complete successfully.".to_string()];
    if let Some((msg, again)) = class_message(cat) {
        lines.push(NO_DOWNLOAD.into());
        lines.push(if fr.detail.is_empty() {
            format!("{msg}{}", if again { GO_AGAIN } else { "" })
        } else {
            fr.detail.clone()
        });
        return Ok(lines.join("\n"));
    }
    if !fr.detail.is_empty() {
        lines.push(fr.detail.clone());
        lines.push(NO_DOWNLOAD.into());
        if fr.retry_skipped {
            lines.push("Not tried again: another attempt would hit the same problem.".into());
        }
        if !fr.next_step.is_empty() {
            lines.push(fr.next_step.clone());
        }
        return Ok(lines.join("\n"));
    }
    lines.push(headline.into());
    lines.push(if cat == "delivery_failed" {
        "The mesh was built, but the required output could not be stored, so no download is available. This is our fault, not your geometry's.".into()
    } else {
        NO_DOWNLOAD.into()
    });
    if cat == "attempts_exhausted" && fr.attempts_max.truthy() {
        lines.push(format!(
            "Attempts used: {}/{}.",
            fr.attempts.text, fr.attempts_max.text
        ));
    }
    if user_change {
        lines.push(format!(
            "A change to the request is needed before this can be meshed. {GO_AGAIN}"
        ));
    } else if retry_ok {
        lines.push(GO_AGAIN.into());
    }
    Ok(lines.join("\n"))
}

/// Python built-in semantics this port keeps (held here, out of the shared `py-compat` crate, so a port built on this
/// one carries no ungated helper crate).
mod py_compat {
    // Python built-in semantics that ported code has to keep, in one place.
    //
    // Values arrive as `serde_json::Value` in rust-anything's recording encoding: plain JSON, plus
    // one-key `$` markers for what JSON cannot hold (`$tuple`, `$set`, `$dict`, `$bytes`, `$int`,
    // `$num`, `$object`, `$path`, `$utf16`). Every helper here answers what CPython 3.12 answers for
    // the value the encoding stands for.

    use serde_json::{Map, Value};

    // ---------------------------------------------------------------------------------------------
    // Strings
    // ---------------------------------------------------------------------------------------------

    /// `str.isspace` for one character: Rust's `char::is_whitespace` plus U+001C..U+001F.
    pub fn is_space(c: char) -> bool {
        c.is_whitespace() || ('\u{1c}'..='\u{1f}').contains(&c)
    }

    /// `s.split()`: runs of Python whitespace as separators, no empty pieces.
    pub fn split_ws(s: &str) -> Vec<&str> {
        s.split(is_space).filter(|w| !w.is_empty()).collect()
    }

    /// `" ".join(s.split())`.
    pub fn collapse_ws(s: &str) -> String {
        split_ws(s).join(" ")
    }

    /// `s.strip()`.
    pub fn strip(s: &str) -> &str {
        s.trim_matches(is_space)
    }

    /// `s[:n]`: the first `n` code points.
    pub fn head(s: &str, n: usize) -> String {
        s.chars().take(n).collect()
    }

    /// `str.isprintable` for one character, as `repr` uses it. Covers the categories Python treats as
    /// non-printable (Cc, Cf, Cs, Co, Zl, Zp, Zs other than space); unassigned code points are not
    /// tabled and count as printable.
    pub fn is_printable(c: char) -> bool {
        let u = c as u32;
        !matches!(u,
            0x00..=0x1f | 0x7f..=0xa0 | 0xad | 0x600..=0x605 | 0x61c | 0x6dd | 0x70f | 0x890..=0x891
            | 0x8e2 | 0x1680 | 0x180e | 0x2000..=0x200f | 0x2028..=0x202f | 0x205f..=0x2064
            | 0x2066..=0x206f | 0x3000 | 0xe000..=0xf8ff | 0xfeff | 0xfff9..=0xfffb | 0x110bd | 0x110cd
            | 0x13430..=0x1343f | 0x1bca0..=0x1bca3 | 0x1d173..=0x1d17a | 0xe0001 | 0xe0020..=0xe007f
            | 0xf0000..=0x10ffff)
    }

    /// `repr(s)` for a `str`.
    pub fn repr_str(s: &str) -> String {
        let quote = if s.contains('\'') && !s.contains('"') {
            '"'
        } else {
            '\''
        };
        let mut out = String::with_capacity(s.len() + 2);
        out.push(quote);
        for c in s.chars() {
            match c {
                '\\' => out.push_str("\\\\"),
                '\n' => out.push_str("\\n"),
                '\r' => out.push_str("\\r"),
                '\t' => out.push_str("\\t"),
                c if c == quote => {
                    out.push('\\');
                    out.push(c);
                }
                c if is_printable(c) => out.push(c),
                c => out.push_str(&escape_code_point(c as u32)),
            }
        }
        out.push(quote);
        out
    }

    fn escape_code_point(u: u32) -> String {
        if u < 0x100 {
            format!("\\x{u:02x}")
        } else if u < 0x10000 {
            format!("\\u{u:04x}")
        } else {
            format!("\\U{u:08x}")
        }
    }

    /// `repr(b)` for `bytes`.
    pub fn repr_bytes(b: &[u8]) -> String {
        let quote = if b.contains(&b'\'') && !b.contains(&b'"') {
            b'"'
        } else {
            b'\''
        };
        let mut out = String::from("b");
        out.push(char::from(quote));
        for &c in b {
            match c {
                b'\\' => out.push_str("\\\\"),
                b'\n' => out.push_str("\\n"),
                b'\r' => out.push_str("\\r"),
                b'\t' => out.push_str("\\t"),
                c if c == quote => {
                    out.push('\\');
                    out.push(char::from(c));
                }
                0x20..=0x7e => out.push(char::from(c)),
                c => out.push_str(&format!("\\x{c:02x}")),
            }
        }
        out.push(char::from(quote));
        out
    }

    // ---------------------------------------------------------------------------------------------
    // Numbers
    // ---------------------------------------------------------------------------------------------

    /// `repr(x)` (and `str(x)`) for a `float`: the shortest round-trip digits, fixed notation for a
    /// decimal exponent in -4..16 (always with a fraction), else `1e+16` style.
    pub fn repr_float(x: f64) -> String {
        if x.is_nan() {
            return "nan".into();
        }
        if x.is_infinite() {
            return if x > 0.0 { "inf" } else { "-inf" }.into();
        }
        if x == 0.0 {
            return if x.is_sign_negative() { "-0.0" } else { "0.0" }.into();
        }
        // Rust's `{:e}` has the shortest length but takes the upper of two equally near spellings; the
        // nearest of that length (a tie to even) is Python's when it reads back as `x`, which at a power
        // of two it may not (the gap below is half the gap above): Rust's is then the one that does
        let shortest = format!("{:e}", x.abs());
        let n = shortest.find('e').map_or(0, |e| e.saturating_sub(2));
        let nearest = format!("{x:.n$e}");
        let sci = match nearest.parse::<f64>() == Ok(x) {
            true => nearest,
            false => format!("{x:e}"),
        };
        let (mant, exp) = sci.split_once('e').unwrap_or((&sci, "0"));
        let exp: i32 = exp.parse().unwrap_or(0);
        let (sign, mant) = mant.strip_prefix('-').map_or(("", mant), |m| ("-", m));
        let digits: String = mant.chars().filter(char::is_ascii_digit).collect();
        if (-4..16).contains(&exp) {
            let point = exp + 1; // digits before the decimal point
            let body = if point <= 0 {
                format!(
                    "0.{}{digits}",
                    "0".repeat(usize::try_from(-point).unwrap_or(0))
                )
            } else {
                let p = usize::try_from(point).unwrap_or(0);
                if digits.len() <= p {
                    format!("{digits}{}.0", "0".repeat(p - digits.len()))
                } else {
                    format!("{}.{}", &digits[..p], &digits[p..])
                }
            };
            format!("{sign}{body}")
        } else {
            let esign = if exp < 0 { '-' } else { '+' };
            format!("{sign}{mant}e{esign}{:02}", exp.abs())
        }
    }

    /// `float(s)` for a `str` with ASCII digits: surrounding whitespace, a sign, `inf`/`nan` words, and
    /// `_` only between digits. `None` where Python raises `ValueError`.
    pub fn parse_float(s: &str) -> Option<f64> {
        let t = strip(s);
        let b = t.as_bytes();
        for (i, &c) in b.iter().enumerate() {
            if c == b'_' {
                let digit =
                    |j: Option<usize>| j.and_then(|j| b.get(j)).is_some_and(u8::is_ascii_digit);
                if !digit(i.checked_sub(1)) || !digit(Some(i + 1)) {
                    return None;
                }
            } else if !c.is_ascii() {
                return None;
            }
        }
        t.replace('_', "").parse::<f64>().ok()
    }

    // ---------------------------------------------------------------------------------------------
    // Values in the recording encoding
    // ---------------------------------------------------------------------------------------------

    /// The keys the bridge writes as markers (`MARKERS` in the generated `pyconv.rs`): a dict with
    /// one other `$` key (`{"$note": "x"}`) crosses as the dict it is.
    const MARKERS: &str = "$bytes $codepoints $complex $cycle $date $datetime $decimal $dict $float \
                           $fraction $int $num $numpy $object $path $range $repr $set $time $timedelta \
                           $tuple $undefined $utf16 $uuid";

    /// The marker name and payload of a one-key marker object, or `None` for any other value.
    pub fn marker(v: &Value) -> Option<(&str, &Value)> {
        match v {
            Value::Object(m) if m.len() == 1 => {
                let (k, inner) = m.iter().next()?;
                MARKERS
                    .split(' ')
                    .any(|n| n == k)
                    .then_some((k.as_str(), inner))
            }
            _ => None,
        }
    }

    /// A Python mapping view of a value: a plain object, `$object` or `$dict`.
    pub enum Mapping<'a> {
        Str(&'a Map<String, Value>),
        Pairs(&'a [Value]),
    }

    impl<'a> Mapping<'a> {
        /// `isinstance(v, Mapping)`.
        pub fn of(v: &'a Value) -> Option<Self> {
            match (marker(v), v) {
                (Some(("$object", Value::Object(m))), _) => Some(Self::Str(m)),
                (Some(("$dict", Value::Array(p))), _) => Some(Self::Pairs(p)),
                (Some(_), _) => None,
                (None, Value::Object(m)) => Some(Self::Str(m)),
                _ => None,
            }
        }

        /// `m.get(key)` for a string key.
        pub fn get(&self, key: &str) -> Option<&'a Value> {
            match self {
                Self::Str(m) => m.get(key),
                Self::Pairs(p) => p.iter().find_map(|kv| match kv.as_array()?.as_slice() {
                    [Value::String(k), v] if k == key => Some(v),
                    _ => None,
                }),
            }
        }

        /// `m.items()`, keys as values (strings for a plain object).
        pub fn items(&self) -> Vec<(Value, &'a Value)> {
            match self {
                Self::Str(m) => m
                    .iter()
                    .map(|(k, v)| (Value::String(k.clone()), v))
                    .collect(),
                Self::Pairs(p) => p
                    .iter()
                    .filter_map(|kv| match kv.as_array()?.as_slice() {
                        [k, v] => Some((k.clone(), v)),
                        _ => None,
                    })
                    .collect(),
            }
        }

        pub fn len(&self) -> usize {
            match self {
                Self::Str(m) => m.len(),
                Self::Pairs(p) => p.len(),
            }
        }

        pub fn is_empty(&self) -> bool {
            self.len() == 0
        }
    }

    /// `type(v).__name__`.
    pub fn type_name(v: &Value) -> &'static str {
        match (marker(v), v) {
            (Some(("$tuple", _)), _) => "tuple",
            (Some(("$set", _)), _) => "set",
            (Some(("$dict" | "$object", _)), _) => "dict",
            (Some(("$bytes", _)), _) => "bytes",
            (Some(("$int", _)), _) => "int",
            (Some(("$num", _)), _) => "float",
            (Some(("$path", _)), _) => "PosixPath",
            (Some(("$utf16" | "$codepoints", _)), _) => "str",
            (_, Value::Null) => "NoneType",
            (_, Value::Bool(_)) => "bool",
            (_, Value::Number(n)) if n.is_f64() => "float",
            (_, Value::Number(_)) => "int",
            (_, Value::String(_)) => "str",
            (_, Value::Array(_)) => "list",
            (_, Value::Object(_)) => "dict",
        }
    }

    /// `bool(v)`.
    pub fn truthy(v: &Value) -> bool {
        match (marker(v), v) {
            (Some(("$num", Value::String(s))), _) => s != "-0",
            (Some(("$tuple" | "$set" | "$dict" | "$bytes", Value::Array(a))), _) => !a.is_empty(),
            (Some(("$object", Value::Object(m))), _) => !m.is_empty(),
            (Some(_), _) => true,
            (_, Value::Null) => false,
            (_, Value::Bool(b)) => *b,
            (_, Value::Number(n)) => n.as_f64().is_some_and(|f| f != 0.0),
            (_, Value::String(s)) => !s.is_empty(),
            (_, Value::Array(a)) => !a.is_empty(),
            (_, Value::Object(m)) => !m.is_empty(),
        }
    }

    /// `str(v)`: a `str` as itself, everything else as `repr` except `PosixPath`, which prints its path.
    pub fn to_str(v: &Value) -> String {
        match (marker(v), v) {
            (Some(("$path", Value::String(p))), _) => p.clone(),
            (_, Value::String(s)) => s.clone(),
            _ => repr(v),
        }
    }

    /// `repr(v)`.
    pub fn repr(v: &Value) -> String {
        let seq = |items: &[Value]| items.iter().map(repr).collect::<Vec<_>>().join(", ");
        match (marker(v), v) {
            (Some(("$tuple", Value::Array(a))), _) if a.len() == 1 => format!("({},)", repr(&a[0])),
            (Some(("$tuple", Value::Array(a))), _) => format!("({})", seq(a)),
            (Some(("$set", Value::Array(a))), _) if a.is_empty() => "set()".into(),
            (Some(("$set", Value::Array(a))), _) => format!("{{{}}}", seq(a)),
            (Some(("$bytes", Value::Array(a))), _) => {
                let b: Vec<u8> = a
                    .iter()
                    .filter_map(|x| u8::try_from(x.as_u64()?).ok())
                    .collect();
                repr_bytes(&b)
            }
            (Some(("$int", Value::String(d))), _) => d.clone(),
            (Some(("$num", Value::String(s))), _) => match s.as_str() {
                "NaN" => "nan".into(),
                "Infinity" => "inf".into(),
                "-Infinity" => "-inf".into(),
                _ => "-0.0".into(),
            },
            (Some(("$path", Value::String(p))), _) => format!("PosixPath({})", repr_str(p)),
            (Some(("$dict" | "$object", _)), _) | (None, Value::Object(_)) => {
                let m = Mapping::of(v).map(|m| m.items()).unwrap_or_default();
                let body: Vec<String> = m
                    .iter()
                    .map(|(k, x)| format!("{}: {}", repr(k), repr(x)))
                    .collect();
                format!("{{{}}}", body.join(", "))
            }
            (_, Value::Null) => "None".into(),
            (_, Value::Bool(b)) => if *b { "True" } else { "False" }.into(),
            (_, Value::Number(n)) => match (n.as_i64(), n.as_u64()) {
                (Some(i), _) => i.to_string(),
                (None, Some(u)) => u.to_string(),
                _ => repr_float(n.as_f64().unwrap_or(f64::NAN)),
            },
            (_, Value::String(s)) => repr_str(s),
            (_, Value::Array(a)) => format!("[{}]", seq(a)),
            _ => v.to_string(),
        }
    }

    /// `list(iter(v))`: list and tuple items, set items in their recorded order, dict keys, the
    /// characters of a `str`, the ints of `bytes`; `TypeError` for a value that is not iterable.
    pub fn iterate(v: &Value) -> Result<Vec<Value>, String> {
        let chars = |s: &str| s.chars().map(|c| Value::String(c.to_string())).collect();
        match (marker(v), v) {
            (Some(("$tuple" | "$set" | "$bytes", Value::Array(a))), _) => Ok(a.clone()),
            (Some(("$dict" | "$object", _)), _) | (None, Value::Object(_)) => Ok(Mapping::of(v)
                .map(|m| m.items().into_iter().map(|(k, _)| k).collect())
                .unwrap_or_default()),
            (None, Value::Array(a)) => Ok(a.clone()),
            (None, Value::String(s)) => Ok(chars(s)),
            _ => Err(format!(
                "TypeError: '{}' object is not iterable",
                type_name(v)
            )),
        }
    }
}

/// Python `re` patterns as the regex crates read them (held here, out of the shared `py-re` crate).
mod py_re {
    // Python `re` patterns rewritten for the `regex` / `fancy-regex` crates, so a port matches what
    // CPython 3.12 matches. Apart from `py-compat` so a unit that needs no regex does not carry it.

    // ---------------------------------------------------------------------------------------------
    // Regular expressions
    // ---------------------------------------------------------------------------------------------

    /// Python's `\w` for `str` patterns, as the inside of a character class.
    const WORD_IN_CLASS: &str = r"\p{L}\p{N}_";
    /// Python's `\s` for `str` patterns, as the inside of a character class.
    const SPACE_IN_CLASS: &str = r"\s\x1c-\x1f";

    /// A Python `re` pattern rewritten so the `regex` / `fancy-regex` crates match what Python matches:
    /// `\w`, `\W`, `\s`, `\S`, `\b`, `\B` take Python's definitions, `$` also matches before a final
    /// newline, `\Z` is the very end, and with `ignorecase` each ASCII letter matches the characters
    /// Python's `re.IGNORECASE` folds onto it (`i`: `ı` `İ`; `s`: `ſ`; `k`: Kelvin sign).
    pub fn re_pattern(pattern: &str, ignorecase: bool) -> String {
        let word = format!("[{WORD_IN_CLASS}]");
        let boundary = format!("(?:(?<={word})(?!{word})|(?<!{word})(?={word}))");
        let non_boundary = format!("(?:(?<={word})(?={word})|(?<!{word})(?!{word}))");
        let mut out = String::new();
        let mut in_class = false;
        let mut chars = pattern.chars().peekable();
        while let Some(c) = chars.next() {
            match (c, in_class) {
                ('\\', _) => {
                    let Some(e) = chars.next() else {
                        out.push('\\');
                        break;
                    };
                    match (e, in_class) {
                        ('w', false) => out.push_str(&word),
                        ('w', true) => out.push_str(WORD_IN_CLASS),
                        ('W', _) => out.push_str(&format!("[^{WORD_IN_CLASS}]")),
                        ('s', false) => out.push_str(&format!("[{SPACE_IN_CLASS}]")),
                        ('s', true) => out.push_str(SPACE_IN_CLASS),
                        ('S', _) => out.push_str(&format!("[^{SPACE_IN_CLASS}]")),
                        ('b', false) => out.push_str(&boundary),
                        ('B', false) => out.push_str(&non_boundary),
                        ('Z', false) => out.push_str(r"\z"),
                        (e, _) => {
                            out.push('\\');
                            out.push(e);
                        }
                    }
                }
                ('[', false) => {
                    in_class = true;
                    out.push('[');
                    if chars.peek() == Some(&'^') {
                        out.push('^');
                        chars.next();
                    }
                    if chars.peek() == Some(&']') {
                        out.push_str("\\]");
                        chars.next();
                    }
                }
                (']', true) => {
                    in_class = false;
                    out.push(']');
                }
                ('$', false) => out.push_str(r"(?=\n?\z)"),
                (c, _) if ignorecase && c.is_ascii_alphabetic() => {
                    let fold = ignorecase_fold(c);
                    if in_class {
                        out.push_str(&fold);
                    } else {
                        out.push('[');
                        out.push_str(&fold);
                        out.push(']');
                    }
                }
                (c, _) => out.push(c),
            }
        }
        out
    }

    /// The characters Python's `re.IGNORECASE` matches for one ASCII letter, as class contents.
    fn ignorecase_fold(c: char) -> String {
        let lower = c.to_ascii_lowercase();
        let extra = match lower {
            'i' => "\u{131}\u{130}",
            's' => "\u{17f}",
            'k' => "\u{212a}",
            _ => "",
        };
        format!("{lower}{}{extra}", lower.to_ascii_uppercase())
    }
}

#[cfg(test)]
mod tests {
    use super::*;

    /// CPython 3.12's `repr(2.0 ** k)` where the nearest spelling of the shortest length does not
    /// read back (the gap below a power of two is half the gap above), and two ties to even.
    const POWERS_OF_TWO: [(i32, &str); 46] = [
        (-1017, "7.120236347223045e-307"),
        (-1007, "7.291122019556398e-304"),
        (-957, "8.209073602596753e-289"),
        (-921, "5.641232424577593e-278"),
        (-808, "5.858190679279809e-244"),
        (-791, "7.678447687145631e-239"),
        (-788, "6.142758149716505e-238"),
        (-778, "6.290184345309701e-235"),
        (-705, "5.940911144672375e-213"),
        (-695, "6.083493012144512e-210"),
        (-662, "5.225680706521042e-200"),
        (-652, "5.351097043477547e-197"),
        (-549, "5.426657103235053e-166"),
        (-509, "5.966672584960166e-154"),
        (-496, "4.887898181599368e-150"),
        (-489, "6.256509672447191e-148"),
        (-383, "5.075883674631299e-116"),
        (-366, "6.653062250012736e-111"),
        (-296, "7.854549544476363e-90"),
        (-140, "7.174648137343064e-43"),
        (-97, "6.310887241768095e-30"),
        (-77, "6.617444900424222e-24"),
        (-44, "5.684341886080802e-14"),
        (-24, "5.960464477539063e-08"),
        (89, "6.189700196426902e+26"),
        (122, "5.316911983139664e+36"),
        (132, "5.444517870735016e+39"),
        (172, "5.986310706507379e+51"),
        (182, "6.129982163463556e+54"),
        (275, "6.070840288205404e+82"),
        (305, "6.518515124270356e+91"),
        (345, "7.167183174968974e+103"),
        (378, "6.156563468186638e+113"),
        (398, "6.455624695217272e+119"),
        (405, "8.263199609878108e+121"),
        (481, "6.243497100631985e+144"),
        (534, "5.623642243178996e+160"),
        (544, "5.758609657015292e+163"),
        (554, "5.896816288783659e+166"),
        (574, "6.183260036827614e+172"),
        (594, "6.483618076376552e+178"),
        (710, "5.386379163185535e+213"),
        (803, "5.334411546303884e+241"),
        (863, "6.150157786156811e+259"),
        (896, "5.282945311356653e+269"),
        (976, "6.386688990511104e+293"),
    ];

    #[test]
    fn float_repr_of_powers_of_two_and_ties() {
        for (k, want) in POWERS_OF_TWO {
            let x = f64::from_bits(u64::try_from(k + 1023).unwrap() << 52);
            assert_eq!(py_compat::repr_float(x), want, "2**{k}");
            assert_eq!(py_compat::repr_float(-x), format!("-{want}"), "-2**{k}");
        }
        // a tie between two shortest spellings goes to the even one, as Python's does
        assert_eq!(
            py_compat::repr_float(2f64.powi(-25)),
            "2.9802322387695312e-08"
        );
        assert_eq!(
            py_compat::repr_float(2f64.powi(49) + 0.25),
            "562949953421312.2"
        );
    }

    #[test]
    fn every_pattern_compiles() {
        for r in [
            &RULE_PAREN,
            &VERDICT_TOKEN,
            &PROCESS_WORDS,
            &EVIDENCE,
            &SNAKE,
            &SPACE_RUN,
            &SPACE_PUNCT,
            &RULE_ID,
            &THINGS_ASKED,
            &ONE_ELEMENT,
            &PAST_OF,
            &TABS,
            &SPACE_DOT,
            &DOTS,
            &WAY_ON,
        ] {
            assert!(r.is_match("probe").is_ok());
        }
    }

    #[test]
    fn floats_format_as_python() {
        assert_eq!(fmt_f(0.5, 0), "0");
        assert_eq!(fmt_f(1.5, 0), "2");
        assert_eq!(fmt_f(2.5, 0), "2");
        assert_eq!(fmt_f(0.125, 2), "0.12");
        assert_eq!(fmt_f(-0.4, 0), "-0");
        assert_eq!(fmt_g(0.0001234, 3), "0.000123");
        assert_eq!(fmt_g(1234567.0, 6), "1.23457e+06");
        assert_eq!(fmt_g(100000.0, 6), "100000");
        assert_eq!(fmt_g(1e-5, 2), "1e-05");
        assert_eq!(fmt_g(2.0, 3), "2");
        assert_eq!(fmt_g(12345.678, 3), "1.23e+04");
        assert_eq!(float_int_text(2f64.powi(70)), "1180591620717411303424");
        assert_eq!(float_int_text(-0.5), "0");
        assert_eq!(commas("-1234567"), "-1,234,567");
    }

    #[test]
    fn typed_asks_are_the_shared_record_readers() {
        // python: asks_of(fr), review_outcome_of(fr) of these records
        let record = |asks: Value| json!({ "status": "succeeded", "requirement_caveats": [{ "kind": "measured_verdict", "outcome": "pass", "asks": asks }] });
        let missed = record(json!({ "missed": 1, "total": 3, "unchecked": 2 }));
        let met = record(json!({ "missed": 0, "total": 3 }));
        assert_eq!(
            asks_of(Some(missed.clone())),
            Ok(Some(json!({ "missed": 1, "total": 3, "unchecked": 2 })))
        );
        assert_eq!(
            review_outcome_of(Some(missed)),
            Ok(Some("asks_not_met".into()))
        );
        assert_eq!(
            asks_of(Some(met.clone())),
            Ok(Some(json!({ "missed": 0, "total": 3 })))
        );
        assert_eq!(review_outcome_of(Some(met)), Ok(Some("passed".into())));
        assert_eq!(asks_of(None), Ok(None));
    }

    #[test]
    fn python_str_methods() {
        assert_eq!(capitalize("ßtandard"), "Sstandard");
        assert_eq!(capitalize("ǆx"), "ǅx");
        assert_eq!(splitlines("a\r\nb\x0bc\n"), vec!["a", "b", "c"]);
        assert_eq!(
            no_empty_leads("From your notes: Each part as you set it:"),
            ""
        );
        assert_eq!(no_empty_leads("A. B: c:  D."), "A. B: c:  D.");
        assert_eq!(no_empty_leads("A. B: c:"), "A.");
    }

    #[test]
    fn plain_renders_math() {
        assert_eq!(
            engineering_text::plain(r"\(y^+=30\text{–}300\)"),
            "y⁺ = 30–300"
        );
        assert_eq!(
            engineering_text::plain("k-omega at 30-300"),
            "k-ω at 30–300"
        );
        assert_eq!(engineering_text::plain("see `a_b` here"), "see `a_b` here");
    }

    #[test]
    fn big_counts_stay_exact() {
        let big = BigInt::from(10).pow(40);
        assert_eq!(
            asks_words(&big, &big, &BigInt::from(0)),
            format!("{big} of the {big} things you asked for were not met")
        );
        assert_eq!(parse_float("\u{ff10}.\u{ff10}1"), Some(0.01));
        assert_eq!(parse_float("\u{1c}1.5"), None);
    }

    #[test]
    fn ints_read_as_python() {
        assert_eq!(float_int_text(2f64.powi(70)), "1180591620717411303424");
        assert_eq!(float_int_text(-0.5), "0");
        assert_eq!(
            parse_int(" -0_7 ").map(|p| p.map(|p| p.text)),
            Ok(Some("-7".into()))
        );
        assert_eq!(parse_int("1__0"), Ok(None));
        assert_eq!(
            parse_int("\u{ff13}\u{2003}").map(|p| p.map(|p| p.v)),
            Ok(Some(3))
        );
        assert_eq!(parse_int("\u{1c}1"), Ok(None));
        assert_eq!(parse_int("_1"), Ok(None));
        assert_eq!(
            py_int(&json!("2.5")).unwrap_err(),
            "ValueError: invalid literal for int() with base 10: '2.5'"
        );
        assert_eq!(py_int(&json!(2.9)).map(|p| p.v), Ok(2));
    }

    #[test]
    fn notes_read_as_python() {
        let item = json!({"label": "Cells degrade at sharp edges", "finding": "Cells degrade at sharp edges: CONCERN. The cells at the lip are skewed [evidence: c-002]."});
        assert_eq!(
            note_text(&item, true),
            "Reviewer note: The cells at the lip are skewed."
        );
        assert_eq!(
            plan_said(
                "From your notes: Of the 1 thing you asked for: y+ 55, as asked (from your flow conditions)"
            ),
            "From the plan you accepted: Of the 1 thing in it: y+ 55, as planned (from your flow conditions)"
        );
    }
}
