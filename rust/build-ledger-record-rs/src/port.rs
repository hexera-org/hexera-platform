//! The Rust port of `src/meshpipeline/application/build_ledger_record.py`.
//!
//! Values arrive in the bridge's encoding: plain JSON plus one-key markers (`$int` for ints beyond
//! i64, `$num` for NaN, infinities and -0.0, `$tuple`, `$set`, `$bytes`, `$dict` for dicts with
//! keys that are not all `str`, `$object` for an escaped dict or an instance, `$path`). The
//! helpers below answer what CPython 3.12 answers for the value a marker stands for.

#![forbid(unsafe_code)]

use std::cmp::Ordering;
use std::sync::LazyLock;

use serde_json::{Map, Value, json};
use unicode_general_category::{GeneralCategory as Gc, get_general_category};

// ------------------------------------------------------------------------------------ constants
#[rustfmt::skip]
pub const STATUS_WORDS: [(&str, &str); 7] = [
    ("building", "Building"), ("passed", "Passed"), ("notes", "Passed with notes"),
    ("concerns", "Delivered with concerns"), ("not_reviewed", "Delivered, not reviewed"),
    ("not_delivered", "Not delivered"), ("stopped", "Stopped"),
];
#[rustfmt::skip]
pub const STEP_NAMES: [(&str, &str); 5] = [
    ("ready", "Getting the machine ready"), ("surface", "Meshing the surface"),
    ("volume", "Filling the volume"), ("layers", "Boundary layers"), ("improve", "Improving the elements"),
];
#[rustfmt::skip]
const KIND_STEP: [(&str, &str); 8] = [
    ("machine", "ready"), ("read", "surface"), ("measure", "surface"), ("refine", "surface"),
    ("fill", "volume"), ("layer", "layers"), ("check", "improve"), ("export", "improve"),
];
#[rustfmt::skip]
const FEA_STEP: [(&str, &str); 6] = [
    ("measuring", "surface"), ("planning", "surface"), ("quality_pass", "improve"),
    ("comparison", "volume"), ("refill", "volume"), ("delivering", "improve"),
];
/// The kind of each key of `meshpipeline.contracts.narration.STAGES` (its first item), which the
/// original imports from that module.
#[rustfmt::skip]
const STAGE_KINDS: &[(&str, &str)] = &[
    ("uploading", "machine"), ("starting", "machine"), ("background", "fill"), // recorded-literal: narration.STAGES key, imported by the original
    ("features", "measure"), ("castellating", "fill"), ("octree", "fill"), ("sizing", "refine"), ("edges", "refine"), // recorded-literal: narration.STAGES key, imported by the original
    ("snapping", "fill"), ("surface", "refine"), ("layers", "layer"), ("cells", "fill"),
    ("volume", "fill"), ("optimising", "check"), ("improving", "check"), ("curving", "check"),
    ("balancing", "check"), ("splitting", "machine"), ("joining", "check"),
    ("machine_fallback", "machine"), ("machine_fallback_vm", "machine"), ("patches", "export"),
    ("checking", "check"), ("returning", "export"), ("ftetwild", "fill"),
    ("ftetwild_improving", "check"), ("ftetwild_sizing", "check"), ("ftetwild_faces", "export"),
    ("wall", "refine"), ("wall_mend", "refine"), ("wrap", "refine"), ("cubes", "fill"),
    ("fill_again", "fill"), ("settling", "check"), ("writing", "export"),
    ("midsurface", "measure"), ("shell_faces", "refine"), ("shell_first", "refine"),
    ("shell_trying", "refine"), ("shell_better", "check"), ("shell_more", "check"),
    ("shell_quality", "check"), ("shell_local", "machine"), ("shell_thick", "fill"),
    ("shell_tidy", "check"),
];
/// `meshpipeline.application.change_request.CHANGE_BRIEF_HEAD`.
const CHANGE_BRIEF_HEAD: &str = "CHANGE ASKED ON THE PREVIOUS RESULT (job ";
static HEAD_RE: LazyLock<Result<regex::Regex, regex::Error>> = LazyLock::new(|| {
    regex::Regex::new(&(regex::escape(CHANGE_BRIEF_HEAD) + r"([0-9a-fA-F-]{1,8})\)"))
});
const LONE: &str = "TypeError: str holds a lone surrogate, which a Rust String cannot hold";

fn lookup<'a>(table: &[(&str, &'a str)], key: &str) -> Option<&'a str> {
    table.iter().find(|(k, _)| *k == key).map(|(_, v)| *v)
}

// ---------------------------------------------------------------------------- Python values
#[rustfmt::skip]
const MARKERS: [&str; 24] = [
    "$bytes", "$codepoints", "$complex", "$cycle", "$date", "$datetime", "$decimal", "$dict",
    "$float", "$fraction", "$int", "$num", "$numpy", "$object", "$path", "$range", "$repr", "$set",
    "$time", "$timedelta", "$tuple", "$undefined", "$utf16", "$uuid",
];

/// The marker a value is written as; `$instance` for `{"$object": name, "attrs": ...}`.
fn marker(v: &Value) -> Option<(&str, &Value)> {
    let Value::Object(m) = v else { return None };
    let pair = |a, b| m.len() == 2 && m.contains_key(a) && m.contains_key(b);
    if pair("$object", "attrs") || pair("$repr", "text") {
        return Some((
            if m.contains_key("$repr") {
                "$repr"
            } else {
                "$instance"
            },
            v,
        ));
    }
    let (k, x) = m.iter().next().filter(|_| m.len() == 1)?;
    MARKERS.contains(&k.as_str()).then_some((k.as_str(), x))
}

/// A `dict` (`isinstance(v, Mapping)`): its items in order, keys as values.
#[derive(Default)]
struct Dict<'a>(Vec<(Value, &'a Value)>);

impl<'a> Dict<'a> {
    fn of(v: &'a Value) -> Option<Self> {
        let pair = |kv: &'a Value| match kv.as_array()?.as_slice() {
            [k, x] => Some((k.clone(), x)),
            _ => None,
        };
        match (marker(v), v) {
            (Some(("$dict", Value::Array(p))), _) => {
                Some(Self(p.iter().filter_map(pair).collect()))
            }
            (Some(("$object", Value::Object(m))), _) | (None, Value::Object(m)) => Some(Self(
                m.iter()
                    .map(|(k, x)| (Value::String(k.clone()), x))
                    .collect(),
            )),
            _ => None,
        }
    }
    /// `v if isinstance(v, Mapping) else {}`.
    fn or_empty(v: Option<&'a Value>) -> Self {
        v.and_then(Self::of).unwrap_or_default()
    }
    /// `d.get(key)` for a `str` key.
    fn get(&self, key: &str) -> Option<&'a Value> {
        self.0
            .iter()
            .find_map(|(k, x)| (k.as_str() == Some(key)).then_some(*x))
    }
    /// `d.get(key)` when it is not None.
    fn some(&self, key: &str) -> Option<&'a Value> {
        self.get(key).filter(|v| !v.is_null())
    }
    fn sub(&self, key: &str) -> Option<Dict<'a>> {
        self.get(key).and_then(Self::of)
    }
    /// `bool(d.get(key))`.
    fn truthy(&self, key: &str) -> bool {
        self.get(key).is_some_and(truthy)
    }
}

/// `type(v).__name__`.
fn type_name(v: &Value) -> String {
    let name = match (marker(v), v) {
        (Some(("$instance" | "$repr", Value::Object(m))), _) => {
            let name = m.get("$object").or(m.get("$repr")).and_then(Value::as_str);
            return name.unwrap_or("object").into();
        }
        (Some(("$tuple", _)), _) => "tuple",
        (Some(("$set", _)), _) => "set",
        (Some(("$bytes", _)), _) => "bytes",
        (Some(("$int", _)), _) => "int",
        (Some(("$num", _)), _) => "float",
        (Some(("$path", _)), _) => "PosixPath",
        (Some(("$utf16" | "$codepoints", _)), _) | (_, Value::String(_)) => "str",
        (_, Value::Null) => "NoneType",
        (_, Value::Bool(_)) => "bool",
        (_, Value::Number(n)) if n.is_f64() => "float",
        (_, Value::Number(_)) => "int",
        (_, Value::Array(_)) => "list",
        (_, Value::Object(_)) => "dict",
    };
    name.into()
}

/// `bool(v)`.
fn truthy(v: &Value) -> bool {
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

/// `isinstance(v, str)`.
fn is_str(v: &Value) -> bool {
    v.is_string() || matches!(marker(v), Some(("$utf16" | "$codepoints", _)))
}

/// `str(v)`; `key` where `v` is a dict key, so a set in it is a `frozenset`.
fn to_str(v: &Value, key: bool) -> Result<String, String> {
    match (marker(v), v) {
        (Some(("$path", Value::String(p))), _) | (_, Value::String(p)) => Ok(p.clone()),
        (Some(("$utf16" | "$codepoints", _)), _) => Err(LONE.into()),
        _ => repr(v, key),
    }
}

/// A `str()` result used only for equality with a `str` the port holds: a string with a lone
/// surrogate equals none of them, so it reads as "", which equals none of those compared.
fn compared(text: Result<String, String>) -> Result<String, String> {
    text.or_else(|e| if e == LONE { Ok(String::new()) } else { Err(e) })
}

/// `str(v or "")`.
fn str_or_empty(v: Option<&Value>) -> Result<String, String> {
    v.filter(|x| truthy(x))
        .map_or_else(|| Ok(String::new()), |x| to_str(x, false))
}

/// `repr(v)`; `frozen` where a set must be a `frozenset` (a dict key, or inside one).
fn repr(v: &Value, frozen: bool) -> Result<String, String> {
    let seq = |a: &[Value], f: bool| joined(a.iter().map(|x| repr(x, f)));
    Ok(match (marker(v), v) {
        (Some(("$tuple", Value::Array(a))), _) if a.len() == 1 => {
            format!("({},)", repr(&a[0], frozen)?)
        }
        (Some(("$tuple", Value::Array(a))), _) => format!("({})", seq(a, frozen)?),
        (Some(("$set", Value::Array(a))), _) => match (frozen, a.is_empty()) {
            (true, true) => "frozenset()".into(),
            (true, false) => format!("frozenset({{{}}})", seq(a, true)?),
            (false, true) => "set()".into(),
            (false, false) => format!("{{{}}}", seq(a, false)?),
        },
        (Some(("$bytes", Value::Array(a))), _) => {
            let text: String = a
                .iter()
                .filter_map(|x| Some(char::from(u8::try_from(x.as_u64()?).ok()?)))
                .collect();
            quoted(&text, "b", |c| (' '..='~').contains(&c))
        }
        (Some(("$int", Value::String(d))), _) => d.clone(),
        (Some(("$num", Value::String(s))), _) => {
            [("NaN", "nan"), ("Infinity", "inf"), ("-Infinity", "-inf")]
                .iter()
                .find(|(k, _)| k == s)
                .map_or("-0.0", |(_, r)| r)
                .into()
        }
        (Some(("$path", Value::String(p))), _) => {
            format!("PosixPath({})", quoted(p, "", printable))
        }
        (Some((kind @ ("$utf16" | "$codepoints"), Value::Array(a))), _) => {
            quoted_points(&points(kind, a), "", printable)
        }
        _ if Dict::of(v).is_some() => {
            let items = Dict::or_empty(Some(v)).0.into_iter();
            let body = items.map(|(k, x)| Ok(format!("{}: {}", repr(&k, true)?, repr(x, false)?)));
            format!("{{{}}}", joined(body)?)
        }
        (Some(_), _) | (_, Value::Object(_)) => {
            return Err(format!("TypeError: no repr for {}", type_name(v)));
        }
        (_, Value::Null) => "None".into(),
        (_, Value::Bool(b)) => if *b { "True" } else { "False" }.into(),
        (_, Value::Number(n)) => n.as_i64().map_or_else(
            || repr_float(n.as_f64().unwrap_or(f64::NAN)),
            |i| i.to_string(),
        ),
        (_, Value::String(s)) => quoted(s, "", printable),
        (_, Value::Array(a)) => format!("[{}]", seq(a, false)?),
    })
}

/// `", ".join(parts)`.
fn joined(parts: impl Iterator<Item = Result<String, String>>) -> Result<String, String> {
    Ok(parts.collect::<Result<Vec<_>, _>>()?.join(", "))
}

/// `str.isprintable` for one character (Unicode 15.0, as CPython 3.12).
#[rustfmt::skip]
fn printable(c: char) -> bool {
    let hidden = [Gc::Control, Gc::Format, Gc::Surrogate, Gc::PrivateUse, Gc::Unassigned,
        Gc::LineSeparator, Gc::ParagraphSeparator, Gc::SpaceSeparator];
    c == ' ' || !hidden.contains(&get_general_category(c))
}

/// Python's quoting for `repr` of `str` and `bytes`: escapes for `\\`, the quote, `\n`, `\r`, `\t`
/// and what is not printable.
fn quoted(s: &str, prefix: &str, printable: fn(char) -> bool) -> String {
    quoted_points(&s.chars().map(Ok).collect::<Vec<_>>(), prefix, printable)
}

/// [`quoted`] for code points, a lone surrogate as `Err(unit)`.
fn quoted_points(s: &[Result<char, u32>], prefix: &str, printable: fn(char) -> bool) -> String {
    let has = |q: char| s.contains(&Ok(q));
    let quote = if has('\'') && !has('"') { '"' } else { '\'' };
    let mut out = format!("{prefix}{quote}");
    for &c in s {
        match c {
            Err(u) => out.push_str(&format!("\\u{u:04x}")),
            Ok('\\') => out.push_str("\\\\"),
            Ok('\n') => out.push_str("\\n"),
            Ok('\r') => out.push_str("\\r"),
            Ok('\t') => out.push_str("\\t"),
            Ok(c) if c == quote => out.extend(['\\', c]),
            Ok(c) if printable(c) => out.push(c),
            Ok(c) if (c as u32) < 0x100 => out.push_str(&format!("\\x{:02x}", c as u32)),
            Ok(c) if (c as u32) < 0x10000 => out.push_str(&format!("\\u{:04x}", c as u32)),
            Ok(c) => out.push_str(&format!("\\U{:08x}", c as u32)),
        }
    }
    out.push(quote);
    out
}

/// The code points of a `$utf16` (code units) or `$codepoints` string.
fn points(kind: &str, a: &[Value]) -> Vec<Result<char, u32>> {
    let n = a.iter().filter_map(|x| u32::try_from(x.as_u64()?).ok());
    if kind == "$codepoints" {
        return n.map(|u| char::from_u32(u).ok_or(u)).collect();
    }
    let units = n.filter_map(|u| u16::try_from(u).ok());
    char::decode_utf16(units)
        .map(|c| c.map_err(|e| u32::from(e.unpaired_surrogate())))
        .collect()
}

/// `repr(x)` for a finite float: the shortest round-trip digits, fixed notation for a decimal
/// exponent in -4..16 (with a fraction), else `1e+16` style.
fn repr_float(x: f64) -> String {
    let sign = if x.is_sign_negative() { "-" } else { "" };
    // the shortest digits, a tie between two spellings rounded to even as Python does (Rust rounds it up)
    let shortest = format!("{:e}", x.abs());
    let n = shortest.find('e').map_or(0, |e| e.saturating_sub(2));
    let sci = format!("{:.n$e}", x.abs());
    let (mant, exp) = sci.split_once('e').unwrap_or((&sci, "0"));
    let exp: i32 = exp.parse().unwrap_or(0);
    let esign = if exp < 0 { '-' } else { '+' };
    if !(-4..16).contains(&exp) {
        return format!("{sign}{mant}e{esign}{:02}", exp.abs());
    }
    let fixed = format!(
        "{:.*}",
        usize::try_from(n as i32 - exp).unwrap_or(0),
        x.abs()
    );
    let tail = if fixed.contains('.') { "" } else { ".0" };
    format!("{sign}{fixed}{tail}")
}

/// `list(iter(v))`; the characters of a string with a lone surrogate come back as `None` items,
/// which equal no step key and are no mapping, as those characters are.
fn iterate(v: &Value) -> Result<Vec<Value>, String> {
    match (marker(v), v) {
        (Some(("$tuple" | "$set" | "$bytes", Value::Array(a))), _) | (None, Value::Array(a)) => {
            Ok(a.clone())
        }
        (Some(("$utf16" | "$codepoints", Value::Array(a))), _) => Ok(vec![Value::Null; a.len()]),
        (None, Value::String(s)) => Ok(s.chars().map(|c| Value::String(c.into())).collect()),
        _ => match Dict::of(v) {
            Some(d) => Ok(d.0.into_iter().map(|(k, _)| k).collect()),
            None => Err(format!(
                "TypeError: '{}' object is not iterable",
                type_name(v)
            )),
        },
    }
}

/// `v or ()` iterated.
fn iterate_or_empty(v: Option<&Value>) -> Result<Vec<Value>, String> {
    v.filter(|x| truthy(x))
        .map_or_else(|| Ok(Vec::new()), iterate)
}

/// `hash(v)` succeeds.
fn hashable(v: &Value) -> Result<(), String> {
    match (marker(v), v) {
        (Some(("$tuple", Value::Array(a))), _) => a.iter().try_for_each(hashable),
        (Some(("$set" | "$dict" | "$object", _)), _)
        | (None, Value::Object(_) | Value::Array(_)) => {
            Err(format!("TypeError: unhashable type: '{}'", type_name(v)))
        }
        _ => Ok(()),
    }
}

/// `str.isspace` for one character.
fn is_space(c: char) -> bool {
    c.is_whitespace() || ('\u{1c}'..='\u{1f}').contains(&c)
}

fn attr_error(v: &Value, attr: &str) -> String {
    format!(
        "AttributeError: '{}' object has no attribute '{attr}'",
        type_name(v)
    )
}

// ------------------------------------------------------------------------------------ numbers
/// A measured number: an int (in i64, or beyond it as decimal digits) or a finite float.
#[derive(Clone, Copy, Debug)]
enum N<'a> {
    Int(i64),
    Big(&'a str),
    Float(f64),
}

/// `num(v)`: None for a bool, NaN, infinity or anything that is no number.
fn number(v: &Value) -> Option<N<'_>> {
    match (marker(v), v) {
        (Some(("$int", Value::String(d))), _) => Some(N::Big(d)),
        (Some(("$num", Value::String(s))), _) => (s == "-0").then_some(N::Float(-0.0)),
        (_, Value::Number(n)) => match n.as_i64() {
            Some(i) if !n.is_f64() => Some(N::Int(i)),
            _ => n.as_f64().filter(|f| f.is_finite()).map(N::Float),
        },
        _ => None,
    }
}

fn float_value(x: f64) -> Value {
    match x {
        x if x.is_nan() => json!({"$num": "NaN"}),
        x if x.is_infinite() => json!({"$num": if x > 0.0 { "Infinity" } else { "-Infinity" }}),
        x if x == 0.0 && x.is_sign_negative() => json!({"$num": "-0"}),
        x => json!(x),
    }
}

fn n_value(n: N<'_>) -> Value {
    match n {
        N::Int(i) => json!(i),
        N::Big(d) => json!({"$int": d}),
        N::Float(x) => float_value(x),
    }
}

/// Two signed decimal integers without leading zeros, compared.
fn dec_cmp(a: &str, b: &str) -> Ordering {
    let (na, da) = a.strip_prefix('-').map_or((false, a), |d| (true, d));
    let (nb, db) = b.strip_prefix('-').map_or((false, b), |d| (true, d));
    let m = da.len().cmp(&db.len()).then_with(|| da.cmp(db));
    nb.cmp(&na).then(if na { m.reverse() } else { m })
}

/// Python's exact comparison of ints and finite floats: the integer parts as decimal digits,
/// then what a float has past its integer part.
fn cmp(a: N<'_>, b: N<'_>) -> Ordering {
    if let (N::Float(x), N::Float(y)) = (a, b) {
        return x.partial_cmp(&y).unwrap_or(Ordering::Equal);
    }
    let split = |n: N<'_>| match n {
        N::Int(i) => (i.to_string(), 0.0),
        N::Big(d) => (d.to_string(), 0.0),
        N::Float(f) if f.trunc() == 0.0 => ("0".to_string(), f),
        N::Float(f) => (format!("{:.0}", f.trunc()), f - f.trunc()),
    };
    let ((ia, fa), (ib, fb)) = (split(a), split(b));
    dec_cmp(&ia, &ib).then(fa.partial_cmp(&fb).unwrap_or(Ordering::Equal))
}

/// `n >= 0`.
fn non_negative(n: N<'_>) -> bool {
    cmp(n, N::Int(0)) != Ordering::Less
}

/// `digits * 10**exp` as the nearest float (halves to even), as Python's int to float and
/// int / int; `OverflowError` with `message` past the largest float.
fn decimal_float(digits: &str, exp: i32, message: &str) -> Result<f64, String> {
    let f: f64 = format!("{digits}e{exp}")
        .parse()
        .map_err(|e| format!("ValueError: {e}"))?;
    if f.is_finite() {
        Ok(f)
    } else {
        Err(format!("OverflowError: {message}"))
    }
}

/// `float(n)`.
fn to_float(n: N<'_>) -> Result<f64, String> {
    match n {
        N::Int(i) => decimal_float(&i.to_string(), 0, ""),
        N::Float(x) => Ok(x),
        N::Big(d) => decimal_float(d, 0, "int too large to convert to float"),
    }
}

/// `round(x, 1)`: the correctly rounded digits (halves to even), read back.
fn round1(x: f64) -> f64 {
    format!("{x:.1}").parse().unwrap_or(x)
}

/// `_put(out, key, v)`: the number, when `v` is one.
trait Put {
    fn put(&mut self, key: &str, v: Option<&Value>);
}

impl Put for Map<String, Value> {
    fn put(&mut self, key: &str, v: Option<&Value>) {
        if let Some(n) = v.and_then(number) {
            self.insert(key.into(), n_value(n));
        }
    }
}

/// `a if isinstance(a, Mapping) else (b if isinstance(b, Mapping) else {})`.
fn either<'a>(a: Option<Dict<'a>>, b: Option<Dict<'a>>) -> Dict<'a> {
    a.or(b).unwrap_or_default()
}

/// `final_result.review_outcome_of` of a record, "" when none applies.
fn outcome_of(final_result: Option<&Value>) -> Result<String, String> {
    let known = final_result.filter(|fr| Dict::of(fr).is_some()).cloned();
    Ok(run_outcome_rs::port::review_outcome_of(known)?.unwrap_or_default())
}

/// `_held`: a mesh held under the cells the part needs.
fn held(fr: &Dict<'_>) -> bool {
    Dict::or_empty(fr.get("mesh_size")).truthy("held")
}

fn notes(fr: &Dict<'_>) -> Result<Vec<String>, String> {
    let mut out: Vec<String> = Vec::new();
    let mut add = |note: String| {
        if !out.contains(&note) {
            out.push(note);
        }
    };
    for c in &iterate_or_empty(fr.get("requirement_caveats"))? {
        let Some(c) = Dict::of(c) else { continue };
        let kind = c.get("kind").and_then(Value::as_str).unwrap_or_default();
        if kind == "measured_verdict" {
            for r in &iterate_or_empty(c.get("missed"))? {
                let label =
                    Dict::of(r).map_or(Ok(String::new()), |r| str_or_empty(r.get("label")))?;
                let label = label.trim_matches(is_space);
                if !label.is_empty() {
                    add(label.to_owned());
                }
            }
        } else if kind == "wrapped_surface" {
            add("built on a wrapped surface".to_owned());
        }
    }
    if held(fr) {
        let size = Dict::or_empty(fr.get("mesh_size"));
        let need = count_words(size.get("needs_cells").cloned().unwrap_or(Value::Null))?;
        let need = if need.is_empty() {
            need
        } else {
            format!("{need} ")
        };
        add(format!("held under the {need}cells the part needs"));
    }
    Ok(out)
}

/// Port of `notes_of`: what a "Passed with notes" build has open.
pub fn notes_of(final_result: Option<Value>) -> Result<Vec<String>, String> {
    notes(&Dict::or_empty(final_result.as_ref()))
}

// --------------------------------------------------------------------------------------- port
/// Port of `status_of` (`src/meshpipeline/application/build_ledger_record.py:34`).
pub fn status_of(
    job_status: serde_json::Value,
    final_result: Option<serde_json::Value>,
) -> Result<String, String> {
    // getattr(job_status, "value", job_status): only an instance carries attributes.
    let v = match (marker(&job_status), &job_status) {
        (Some(("$instance", Value::Object(m))), _) => Dict::or_empty(m.get("attrs")).get("value"),
        _ => None,
    }
    .unwrap_or(&job_status);
    // Only a str (or a path, whose str is its text) can have the str of a status word.
    let s = match (marker(v), v) {
        (Some(("$path", Value::String(p))), _) | (None, Value::String(p)) => p.as_str(),
        _ => "",
    };
    Ok(match s {
        "succeeded" => {
            let fr = Dict::or_empty(final_result.as_ref());
            match outcome_of(final_result.as_ref())?.as_str() {
                "delivered_with_concerns" | "asks_not_met" => "concerns",
                "passed_with_notes" => "notes",
                "passed" if held(&fr) => "notes",
                "passed" => "passed",
                _ => "not_reviewed",
            }
        }
        "failed" => "not_delivered",
        "cancelled" => "stopped",
        _ => "building",
    }
    .into())
}

/// Port of `parent_job_of` (`src/meshpipeline/application/build_ledger_record.py:50`).
///
/// `own_id` defaults to `""` in the source.
pub fn parent_job_of(
    payload: Option<serde_json::Value>,
    own_id: Option<serde_json::Value>,
) -> Result<Option<String>, String> {
    // str(own_id), only compared: a lone surrogate equals no `of`, so it reads as "".
    let own = || {
        compared(
            own_id
                .as_ref()
                .map_or(Ok(String::new()), |v| to_str(v, false)),
        )
    };
    let p = Dict::or_empty(payload.as_ref());
    if let Some(d) = p.sub("user_dispute") {
        if d.get("mode").is_some_and(|m| m.as_str() != Some("rebuild")) {
            return Ok(None);
        }
        return match d.get("of_job_id") {
            Some(Value::String(of)) if !of.is_empty() && *of != own()? => Ok(Some(of.clone())),
            Some(of) if is_str(of) && !of.is_string() => Err(LONE.into()),
            _ => Ok(None),
        };
    }
    // change_request.changed_from(dict(p), str(own_id))
    let own_id = own()?;
    let mut stamps = Vec::new();
    for n in iterate_or_empty(p.get("user_notes"))? {
        if let Some(n) = Dict::of(&n) {
            stamps.push(str_or_empty(n.get("change_of"))?);
        }
    }
    let of = stamps
        .into_iter()
        .rev()
        .find(|s| !s.is_empty())
        .unwrap_or_default();
    let brief = str_or_empty(p.get("review_brief_txt"))?;
    let re = HEAD_RE.as_ref().map_err(|e| format!("re.error: {e}"))?;
    let last = re.captures_iter(&brief).filter_map(|c| c.get(1)).last();
    Ok(match last {
        Some(h) if !of.is_empty() && of.starts_with(h.as_str()) && of != own_id => Some(of),
        _ => None,
    })
}

/// Port of `study_of` (`src/meshpipeline/application/build_ledger_record.py:65`).
pub fn study_of(payload: Option<serde_json::Value>) -> Result<serde_json::Value, String> {
    let mut out = Map::new();
    let st = Dict::or_empty(payload.as_ref())
        .sub("study")
        .unwrap_or_default();
    let Some(id) = st.get("id").filter(|v| truthy(v)) else {
        return Ok(Value::Object(out));
    };
    let id: String = to_str(id, false)?.chars().take(64).collect();
    out.insert("id".into(), Value::String(id));
    for k in ["round", "build"] {
        if let Some(v) = st
            .get(k)
            .filter(|v| matches!(number(v), Some(N::Int(_) | N::Big(_))))
        {
            out.insert(k.into(), v.clone());
        }
    }
    if let Some(Value::String(m)) = st.get("worker_mode")
        && ["as_set", "fix", "free"].contains(&m.as_str())
    {
        out.insert("worker_mode".into(), Value::String(m.clone()));
    }
    Ok(Value::Object(out))
}

/// Port of `num` (`src/meshpipeline/application/build_ledger_record.py:88`).
pub fn num(v: serde_json::Value) -> Result<serde_json::Value, String> {
    Ok(number(&v).map_or(Value::Null, n_value))
}

/// `_all_place(where)`.
fn all_place(place: Option<&Value>) -> bool {
    let one = [place.cloned().unwrap_or(Value::Null)];
    let places = if let Some(Value::Array(a)) = place {
        a.as_slice()
    } else {
        &one
    };
    places.iter().any(|w| {
        w.as_str()
            .is_some_and(|s| s.trim_matches(is_space).to_lowercase() == "all")
    })
}

fn settings(controls: Option<&Value>) -> Result<Map<String, Value>, String> {
    let mut out = Map::new();
    let mut local = 0_i64;
    for c in iterate_or_empty(controls)? {
        let Some(c) = Dict::of(&c) else { continue };
        match compared(str_or_empty(c.get("op")))?.as_str() {
            "size" if all_place(c.get("where")) => out.put("base_size_mm", c.get("size_mm")),
            "size" | "graded_size" | "expression_size" => local += 1,
            "growth" => out.put("growth", c.get("rate")),
            "layers" => {
                out.put("layers", c.get("count"));
                out.put("first_layer_mm", c.get("first_mm"));
                out.put("layer_growth", c.get("growth"));
                out.put("layer_total_mm", c.get("total_mm"));
            }
            "count_target" => out.put("count_target", c.some("count").or(c.get("elements"))),
            "elements" => {
                if let Some(kind) = c.get("kind").filter(|k| is_str(k) && truthy(k)) {
                    out.insert("element_kind".into(), kind.clone());
                }
                out.put("element_order", c.get("order"));
            }
            "volume_mesher" => {
                if let Some(a) = c.get("algorithm").filter(|a| is_str(a)) {
                    out.insert("volume_mesher".into(), a.clone());
                }
            }
            _ => {}
        }
    }
    if local != 0 {
        out.insert("local_sizes".into(), json!(local));
    }
    Ok(out)
}

#[rustfmt::skip]
const CFD: [(&str, &str); 5] = [
    ("coverage_pct", "layer_cover_pct"), ("layer_cover_pct", "layer_cover_pct"), ("y_plus_max", "y_plus_est_max"),
    ("y_plus_min", "y_plus_est_min"), ("first_layer_mm", "first_layer_built_mm"),
];

/// Port of `settings_of` (`src/meshpipeline/application/build_ledger_record.py:108`).
pub fn settings_of(controls: Option<serde_json::Value>) -> Result<serde_json::Value, String> {
    settings(controls.as_ref()).map(Value::Object)
}

fn measured(numbers: Option<&Value>, summary: Option<&Value>) -> Map<String, Value> {
    let (n, s) = (Dict::or_empty(numbers), Dict::or_empty(summary));
    let mut out = Map::new();
    out.put("cells", n.some("elements").or(s.get("elements")));
    out.put("nodes", n.some("nodes").or(s.get("nodes")));
    let q = either(n.sub("quality"), s.sub("quality"));
    out.put("worst_shape", q.get("min"));
    out.put("inverted", q.get("inverted"));
    out.put(
        "under_floor",
        n.some("under_floor").or(q.get("under_limit")),
    );
    let size = either(n.sub("size_mm"), s.sub("size_everywhere_mm"));
    out.put("size_min_mm", size.get("min"));
    out.put("size_median_mm", size.get("median"));
    out.put("size_max_mm", size.get("max"));
    out.put("growth_max", Dict::or_empty(n.get("growth")).get("max"));
    out.put("layers_built", Dict::or_empty(s.get("layers")).get("all"));
    let cfd = Dict::or_empty(s.get("cfd"));
    for (src, key) in CFD {
        if !out.contains_key(key) {
            out.put(key, cfd.get(src));
        }
    }
    let across: Vec<N<'_>> = match (s.get("through_wall"), s.sub("through_wall")) {
        (Some(Value::Array(walls)), _) => {
            let walls = walls.iter().filter_map(Dict::of);
            walls
                .filter_map(|w| w.some("min").or(w.get("cells")).and_then(number))
                .collect()
        }
        (_, Some(d)) if d.get("min").is_some() => {
            d.get("min").and_then(number).into_iter().collect()
        }
        (_, Some(d)) => d.0.into_iter().filter_map(|(_, v)| number(v)).collect(),
        _ => Vec::new(),
    };
    // min(across): the first value no later one is smaller than.
    let least = across
        .into_iter()
        .reduce(|m, x| if cmp(x, m) == Ordering::Less { x } else { m });
    if let Some(m) = least {
        out.insert("cells_across_min".into(), n_value(m));
    }
    out
}

/// Port of `measured_of` (`src/meshpipeline/application/build_ledger_record.py:145`).
///
/// `summary` defaults to `None` in the source.
pub fn measured_of(
    numbers: Option<serde_json::Value>,
    summary: Option<serde_json::Value>,
) -> Result<serde_json::Value, String> {
    Ok(Value::Object(measured(numbers.as_ref(), summary.as_ref())))
}

/// Port of `facts_of` (`src/meshpipeline/application/build_ledger_record.py:190`).
///
/// `engineer` defaults to `None` in the source.
///
/// `final_result` defaults to `None` in the source.
///
/// `quality` defaults to `None` in the source.
///
/// `seconds` defaults to `None` in the source.
pub fn facts_of(
    engineer: Option<serde_json::Value>,
    final_result: Option<serde_json::Value>,
    quality: Option<serde_json::Value>,
    seconds: Option<serde_json::Value>,
) -> Result<serde_json::Value, String> {
    let e = Dict::or_empty(engineer.as_ref());
    let fr = Dict::or_empty(final_result.as_ref());
    let q = Dict::or_empty(quality.as_ref());
    let mut out = settings(e.get("controls"))?;
    out.extend(measured(e.get("numbers"), e.get("summary")));
    out.extend(speed(e.get("speed")));
    if !out.contains_key("cells") {
        out.put("cells", Dict::or_empty(fr.get("mesh_size")).get("cells"));
    }
    out.put("max_non_ortho", q.get("max_non_ortho"));
    out.put("max_skewness", q.get("max_skewness"));
    if !out.contains_key("cells") {
        out.put("cells", q.get("cells"));
    }
    let cf = Dict::or_empty(fr.get("cad_fidelity"));
    for src in ["mesh_to_cad_max_mm", "max_mm", "distance_max_mm"] {
        if !out.contains_key("cad_gap_max_mm") {
            out.put("cad_gap_max_mm", cf.get(src));
        }
    }
    let sec = seconds.as_ref().and_then(number);
    if let Some(sec) = sec.filter(|n| non_negative(*n)) {
        out.insert("seconds".into(), float_value(round1(to_float(sec)?)));
    }
    Ok(Value::Object(out))
}

/// `speed_of`: the build's speed sample, flat; nothing when the build logged none.
fn speed(sample: Option<&Value>) -> Map<String, Value> {
    let sp = Dict::or_empty(sample);
    let mut out = Map::new();
    if let Some(mesher) = sp.get("mesher").filter(|m| is_str(m) && truthy(m)) {
        out.insert("volume_mesher".into(), mesher.clone());
    }
    out.put("mesh_threads", sp.get("threads"));
    out.put("mesh_seconds", sp.get("mesh_seconds"));
    out.put("build_seconds", sp.get("build_seconds"));
    out
}

/// Port of `speed_of`.
pub fn speed_of(speed_sample: Option<serde_json::Value>) -> Result<serde_json::Value, String> {
    Ok(Value::Object(speed(speed_sample.as_ref())))
}

/// Port of `clean_facts` (`src/meshpipeline/application/build_ledger_record.py:217`).
pub fn clean_facts(facts: Option<serde_json::Value>) -> Result<serde_json::Value, String> {
    let mut out = Map::new();
    if let Some(f) = facts.as_ref().filter(|f| truthy(f)) {
        for (k, v) in Dict::of(f).ok_or_else(|| attr_error(f, "items"))?.0 {
            if (is_str(v) && truthy(v)) || number(v).is_some() {
                out.insert(to_str(&k, true)?, v.clone());
            }
        }
    }
    // A result that reads like a marker crosses as a dict under `$object`, as the bridge expects.
    let out = Value::Object(out);
    Ok(if marker(&out).is_some() {
        json!({"$object": out})
    } else {
        out
    })
}

/// `_step_of(key)`.
fn step_of(key: &str) -> &'static str {
    let kind = lookup(STAGE_KINDS, key).unwrap_or("");
    lookup(&FEA_STEP, key)
        .or_else(|| lookup(&KIND_STEP, kind))
        .unwrap_or("")
}

/// Port of `steps_of` (`src/meshpipeline/application/build_ledger_record.py:237`).
///
/// `flow` defaults to `False` in the source.
///
/// `reused` defaults to `()` in the source.
pub fn steps_of(
    stages: Option<serde_json::Value>,
    flow: Option<serde_json::Value>,
    reused: Option<serde_json::Value>,
) -> Result<Vec<serde_json::Value>, String> {
    let mut total: Vec<(&str, f64)> = Vec::new();
    for st in iterate_or_empty(stages.as_ref())? {
        let Some(st) = Dict::of(&st) else { continue };
        let step = step_of(&compared(str_or_empty(st.get("key")))?);
        let sec = st.get("seconds").and_then(number);
        if let Some(sec) = sec.filter(|n| !step.is_empty() && non_negative(*n)) {
            let sec = to_float(sec)?;
            match total.iter_mut().find(|(k, _)| *k == step) {
                Some((_, t)) => *t += sec,
                None => total.push((step, 0.0 + sec)),
            }
        }
    }
    let again = reused.as_ref().map_or_else(|| Ok(Vec::new()), iterate)?;
    let flow = flow.as_ref().is_some_and(truthy);
    again.iter().try_for_each(hashable)?;
    let mut out = Vec::new();
    for (key, name) in STEP_NAMES
        .into_iter()
        .filter(|(k, _)| flow || *k != "layers")
    {
        let t = total.iter().find(|(k, _)| *k == key);
        let seconds = t.map_or(Value::Null, |(_, t)| float_value(round1(*t)));
        let reused = again.iter().any(|a| a.as_str() == Some(key));
        out.push(json!({"name": name, "seconds": seconds, "reused": reused}));
    }
    Ok(out)
}

/// Port of `tries_of` (`src/meshpipeline/application/build_ledger_record.py:259`).
pub fn tries_of(engineer: Option<serde_json::Value>) -> Result<Vec<serde_json::Value>, String> {
    let e = Dict::or_empty(engineer.as_ref());
    let kept = compared(str_or_empty(e.get("delivered")))?;
    let mut out = Vec::new();
    for t in iterate_or_empty(e.get("tries"))? {
        let Some(t) = Dict::of(&t) else { continue };
        let Some(id) = t.get("id").filter(|v| truthy(v)) else {
            continue;
        };
        let tid = to_str(id, false)?;
        let why = str_or_empty(t.get("why"))?;
        let why = if why.is_empty() && tid == kept {
            "kept".into()
        } else {
            why
        };
        let why: String = why.chars().take(200).collect();
        out.push(json!({"id": tid, "kept": tid == kept, "why": why}));
    }
    Ok(out)
}

/// `v / 10**k`, correctly rounded as Python's float / int and int / int.
fn div_pow10(v: N<'_>, k: i32) -> Result<f64, String> {
    const TOO_LARGE: &str = "integer division result too large for a float";
    match v {
        N::Float(x) => Ok(x / 10f64.powi(k)),
        N::Int(i) => decimal_float(&i.to_string(), -k, TOO_LARGE),
        N::Big(d) => decimal_float(d, -k, TOO_LARGE),
    }
}

/// Port of `engine_words`: a build's engine as the user reads it (what it builds), from its key or a name a record
/// kept for it; "" for anything else, so an id never reaches a user.
pub fn engine_words(engine: Value) -> Result<String, String> {
    use display_names_rs::port::{
        MESH_ENGINE_ALIASES, MESH_ENGINE_BUILDS, lookup, lower, py_space,
    };
    let said = if truthy(&engine) {
        turn_rs::port::py_str(&engine)?
    } else {
        String::new()
    };
    let k = said.trim_matches(py_space);
    if let Some(words) = lookup(MESH_ENGINE_BUILDS, k) {
        return Ok(words.to_owned());
    }
    let low = lower(k);
    let named = |(_, names): &&(&str, &[&str])| names.iter().any(|n| lower(n) == low);
    let key = if low.is_empty() {
        None
    } else {
        MESH_ENGINE_ALIASES.iter().find(named)
    };
    Ok(key
        .and_then(|(e, _)| lookup(MESH_ENGINE_BUILDS, e))
        .unwrap_or("")
        .to_owned())
}

/// Port of `count_words` (`src/meshpipeline/application/build_ledger_record.py:277`).
pub fn count_words(n: serde_json::Value) -> Result<String, String> {
    let Some(v) = number(&n) else {
        return Ok(String::new());
    };
    if cmp(v, N::Int(1_000_000)) != Ordering::Less {
        return Ok(format!("{:.1} M", div_pow10(v, 6)?));
    }
    if cmp(v, N::Int(10_000)) != Ordering::Less {
        return Ok(format!("{:.0} k", div_pow10(v, 3)?));
    }
    // f"{int(round(v)):,}"
    let digits = match v {
        N::Int(i) => i.to_string(),
        N::Big(d) => d.to_string(),
        N::Float(x) if x.round_ties_even() == 0.0 => "0".into(),
        N::Float(x) => format!("{:.0}", x.round_ties_even()),
    };
    let (sign, d) = digits.split_at(usize::from(digits.starts_with('-')));
    let groups = d.as_bytes().rchunks(3).rev().map(String::from_utf8_lossy);
    Ok(format!("{sign}{}", groups.collect::<Vec<_>>().join(",")))
}

/// Port of `summary_of` (`src/meshpipeline/application/build_ledger_record.py:289`).
///
/// `final_result` defaults to `None` in the source.
pub fn summary_of(
    status: String,
    facts: serde_json::Value,
    final_result: Option<serde_json::Value>,
) -> Result<String, String> {
    let fr = Dict::or_empty(final_result.as_ref());
    match status.as_str() {
        "not_delivered" => {
            let detail = str_or_empty(fr.get("failure_detail"))?;
            let why = detail
                .split(is_space)
                .filter(|w| !w.is_empty())
                .collect::<Vec<_>>()
                .join(" ");
            let why: String = why.chars().take(240).collect();
            return Ok(if why.is_empty() {
                "Not delivered.".into()
            } else {
                format!("Not delivered: {why}")
            });
        }
        "stopped" => return Ok("Stopped before it finished.".into()),
        "building" => return Ok(String::new()),
        _ => {}
    }
    let mut line = match status.as_str() {
        "not_reviewed" | "concerns" => "Delivered",
        _ => lookup(&STATUS_WORDS, &status).unwrap_or(&status),
    }
    .to_string();
    let f = Dict::of(&facts).ok_or_else(|| attr_error(&facts, "get"))?;
    let cells = count_words(f.get("cells").cloned().unwrap_or(Value::Null))?;
    if !cells.is_empty() {
        line += &format!(" at {cells} cells");
    }
    if let Some(w) = f.get("worst_shape").and_then(number) {
        line += &format!("; worst shape {:.2}", to_float(w)?);
    }
    Ok(line
        + &match status.as_str() {
            "concerns" => match outcome_of(final_result.as_ref())?.as_str() {
                "delivered_with_concerns" => "; a check or the review left points open.",
                "asks_not_met" => "; not everything asked for was met.",
                _ => "; with concerns.",
            }
            .to_owned(),
            "notes" => match notes(&fr)? {
                open if open.is_empty() => ".".to_owned(),
                open => format!("; open: {}.", open.join(", ")),
            },
            "not_reviewed" => "; not reviewed.".to_owned(),
            _ => ".".to_owned(),
        })
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn counts_read_as_the_cards_say_them() {
        assert_eq!(count_words(json!(3_400_000)).unwrap(), "3.4 M");
        assert_eq!(count_words(json!(12_500)).unwrap(), "12 k");
        assert_eq!(count_words(json!(9999.5)).unwrap(), "10,000");
        assert_eq!(count_words(json!(-1_234_567)).unwrap(), "-1,234,567");
        assert_eq!(count_words(json!(true)).unwrap(), "");
    }

    #[test]
    fn floats_repr_as_python() {
        assert_eq!(repr_float(1e20), "1e+20");
        assert_eq!(repr_float(1e-5), "1e-05");
        assert_eq!(repr_float(123_456_789.123), "123456789.123");
        assert_eq!(repr_float(2.0), "2.0");
        assert_eq!(repr_float(-0.0), "-0.0");
    }

    #[test]
    fn ints_and_floats_compare_exactly() {
        assert_eq!(cmp(N::Int(2), N::Float(2.0)), Ordering::Equal);
        assert_eq!(cmp(N::Int(i64::MAX), N::Float(9.3e18)), Ordering::Less);
        assert_eq!(cmp(N::Float(-0.5), N::Int(0)), Ordering::Less);
        assert_eq!(
            cmp(N::Big("-18446744073709551616"), N::Float(-1e300)),
            Ordering::Greater
        );
        assert_eq!(round1(0.25), 0.2);
    }
}
