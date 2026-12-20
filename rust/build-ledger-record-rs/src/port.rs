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
const STATUS_WORDS: [(&str, &str); 5] = [
    ("building", "Building"), ("passed", "Passed"), ("notes", "Passed with notes"),
    ("not_delivered", "Not delivered"), ("stopped", "Stopped"),
];
#[rustfmt::skip]
const STEP_NAMES: [(&str, &str); 5] = [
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
    ("features", "measure"), ("castellating", "fill"), ("octree", "fill"), ("sizing", "refine"), // recorded-literal: narration.STAGES key, imported by the original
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
    if m.len() == 2 && m.contains_key("$object") && m.contains_key("attrs") {
        return Some(("$instance", v));
    }
    if m.len() == 2 && m.contains_key("$repr") && m.contains_key("text") {
        return Some(("$repr", v));
    }
    let (k, x) = m.iter().next().filter(|_| m.len() == 1)?;
    MARKERS.contains(&k.as_str()).then_some((k.as_str(), x))
}

/// A `dict` (`isinstance(v, Mapping)`): string keys, or `$dict` key/value pairs.
#[derive(Clone, Copy)]
enum Mapping<'a> {
    Str(&'a Map<String, Value>),
    Pairs(&'a [Value]),
}

static EMPTY: LazyLock<Map<String, Value>> = LazyLock::new(Map::new);

impl<'a> Mapping<'a> {
    fn of(v: &'a Value) -> Option<Self> {
        match (marker(v), v) {
            (Some(("$object", Value::Object(m))), _) => Some(Self::Str(m)),
            (Some(("$dict", Value::Array(p))), _) => Some(Self::Pairs(p)),
            (None, Value::Object(m)) => Some(Self::Str(m)),
            _ => None,
        }
    }
    /// `v if isinstance(v, Mapping) else {}`.
    fn or_empty(v: Option<&'a Value>) -> Self {
        v.and_then(Self::of).unwrap_or(Self::Str(&EMPTY))
    }
    fn items(self) -> Vec<(&'a Value, &'a Value)> {
        match self {
            Self::Str(_) => Vec::new(),
            Self::Pairs(p) => p
                .iter()
                .filter_map(|kv| match kv.as_array()?.as_slice() {
                    [k, v] => Some((k, v)),
                    _ => None,
                })
                .collect(),
        }
    }
    fn get(self, key: &str) -> Option<&'a Value> {
        match self {
            Self::Str(m) => m.get(key),
            Self::Pairs(_) => self
                .items()
                .into_iter()
                .find_map(|(k, v)| (k.as_str() == Some(key)).then_some(v)),
        }
    }
    /// `m.get(key)` as a value that is not None.
    fn some(self, key: &str) -> Option<&'a Value> {
        self.get(key).filter(|v| !v.is_null())
    }
    fn sub(self, key: &str) -> Option<Mapping<'a>> {
        self.get(key).and_then(Self::of)
    }
}

/// `type(v).__name__`.
fn type_name(v: &Value) -> String {
    let name = match (marker(v), v) {
        (Some(("$instance", Value::Object(m))), _) => {
            return m["$object"].as_str().unwrap_or("object").into();
        }
        (Some(("$repr", Value::Object(m))), _) => {
            return m["$repr"].as_str().unwrap_or("object").into();
        }
        (Some(("$tuple", _)), _) => "tuple",
        (Some(("$set", _)), _) => "set",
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

/// `str(v)`.
fn to_str(v: &Value) -> Result<String, String> {
    match (marker(v), v) {
        (Some(("$path", Value::String(p))), _) => Ok(p.clone()),
        (_, Value::String(s)) => Ok(s.clone()),
        _ => repr(v, false),
    }
}

/// `str(v or "")`.
fn str_or_empty(v: Option<&Value>) -> Result<String, String> {
    v.filter(|x| truthy(x))
        .map_or_else(|| Ok(String::new()), to_str)
}

/// `repr(v)`; `frozen` where a set must be a `frozenset` (a dict key, or inside one).
fn repr(v: &Value, frozen: bool) -> Result<String, String> {
    let seq = |a: &[Value], f: bool| -> Result<String, String> {
        Ok(a.iter()
            .map(|x| repr(x, f))
            .collect::<Result<Vec<_>, _>>()?
            .join(", "))
    };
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
        (Some(("$bytes", Value::Array(a))), _) => repr_bytes(a),
        (Some(("$int", Value::String(d))), _) => d.clone(),
        (Some(("$num", Value::String(s))), _) => match s.as_str() {
            "NaN" => "nan".into(),
            "Infinity" => "inf".into(),
            "-Infinity" => "-inf".into(),
            _ => "-0.0".into(),
        },
        (Some(("$path", Value::String(p))), _) => format!("PosixPath({})", repr_str(p)),
        (Some(("$utf16" | "$codepoints", _)), _) => return Err(LONE.into()),
        (Some(("$dict" | "$object", _)), _) | (None, Value::Object(_))
            if Mapping::of(v).is_some() =>
        {
            let body = match Mapping::of(v) {
                Some(Mapping::Str(m)) => m
                    .iter()
                    .map(|(k, x)| Ok(format!("{}: {}", repr_str(k), repr(x, false)?)))
                    .collect::<Result<Vec<_>, String>>()?,
                Some(m) => m
                    .items()
                    .into_iter()
                    .map(|(k, x)| Ok(format!("{}: {}", repr(k, true)?, repr(x, false)?)))
                    .collect::<Result<Vec<_>, String>>()?,
                None => Vec::new(),
            };
            format!("{{{}}}", body.join(", "))
        }
        (Some(_), _) => {
            return Err(format!(
                "TypeError: the repr of a {} is not known here",
                type_name(v)
            ));
        }
        (_, Value::Null) => "None".into(),
        (_, Value::Bool(b)) => if *b { "True" } else { "False" }.into(),
        (_, Value::Number(n)) => match n.as_i64() {
            Some(i) => i.to_string(),
            None => repr_float(n.as_f64().unwrap_or(f64::NAN)),
        },
        (_, Value::String(s)) => repr_str(s),
        (_, Value::Array(a)) => format!("[{}]", seq(a, false)?),
        (_, Value::Object(_)) => return Err("TypeError: unknown value".into()),
    })
}

/// `str.isprintable` for one character (Unicode 15.0, as CPython 3.12).
fn printable(c: char) -> bool {
    c == ' '
        || !matches!(
            get_general_category(c),
            Gc::Control
                | Gc::Format
                | Gc::Surrogate
                | Gc::PrivateUse
                | Gc::Unassigned
                | Gc::LineSeparator
                | Gc::ParagraphSeparator
                | Gc::SpaceSeparator
        )
}

fn repr_str(s: &str) -> String {
    quoted(s, "", printable)
}

fn repr_bytes(a: &[Value]) -> String {
    let text: String = a
        .iter()
        .filter_map(|x| Some(char::from(u8::try_from(x.as_u64()?).ok()?)))
        .collect();
    quoted(&text, "b", |c| (' '..='~').contains(&c))
}

/// Python's quoting for `repr` of `str` and `bytes`: escapes for `\\`, the quote, `\n`, `\r`, `\t`
/// and what is not printable.
fn quoted(s: &str, prefix: &str, printable: fn(char) -> bool) -> String {
    let quote = if s.contains('\'') && !s.contains('"') {
        '"'
    } else {
        '\''
    };
    let mut out = format!("{prefix}{quote}");
    for c in s.chars() {
        match c {
            '\\' => out.push_str("\\\\"),
            '\n' => out.push_str("\\n"),
            '\r' => out.push_str("\\r"),
            '\t' => out.push_str("\\t"),
            c if c == quote => out.extend(['\\', c]),
            c if printable(c) => out.push(c),
            c if (c as u32) < 0x100 => out.push_str(&format!("\\x{:02x}", c as u32)),
            c if (c as u32) < 0x10000 => out.push_str(&format!("\\u{:04x}", c as u32)),
            c => out.push_str(&format!("\\U{:08x}", c as u32)),
        }
    }
    out.push(quote);
    out
}

/// `repr(x)` for a float: shortest round-trip digits; fixed notation for exponents -4..16.
fn repr_float(x: f64) -> String {
    if x.is_nan() {
        return "nan".into();
    }
    if x.is_infinite() {
        return if x > 0.0 { "inf" } else { "-inf" }.into();
    }
    let sci = format!("{:e}", x.abs());
    let (mant, exp) = sci.split_once('e').unwrap_or((&sci, "0"));
    let exp: i32 = exp.parse().unwrap_or(0);
    let digits: String = mant.chars().filter(char::is_ascii_digit).collect();
    let sign = if x.is_sign_negative() { "-" } else { "" };
    let body = if (-4..16).contains(&exp) {
        let point = usize::try_from(exp + 1).unwrap_or(0);
        if exp < 0 {
            format!(
                "0.{}{digits}",
                "0".repeat(usize::try_from(-exp - 1).unwrap_or(0))
            )
        } else if digits.len() <= point {
            format!("{digits}{}.0", "0".repeat(point - digits.len()))
        } else {
            format!("{}.{}", &digits[..point], &digits[point..])
        }
    } else {
        format!("{mant}e{}{:02}", if exp < 0 { '-' } else { '+' }, exp.abs())
    };
    format!("{sign}{body}")
}

/// `list(iter(v))`; strings whose code units cannot be held come back as `None` items, which
/// equal no step key and are no mapping.
fn iterate(v: &Value) -> Result<Vec<Value>, String> {
    match (marker(v), v) {
        (Some(("$tuple" | "$set" | "$bytes", Value::Array(a))), _) | (None, Value::Array(a)) => {
            Ok(a.clone())
        }
        (Some(("$utf16" | "$codepoints", Value::Array(a))), _) => Ok(vec![Value::Null; a.len()]),
        (None, Value::String(s)) => Ok(s.chars().map(|c| Value::String(c.into())).collect()),
        _ => match Mapping::of(v) {
            Some(Mapping::Str(m)) => Ok(m.keys().map(|k| Value::String(k.clone())).collect()),
            Some(m) => Ok(m.items().into_iter().map(|(k, _)| k.clone()).collect()),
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
        (Some(("$set", _)), _) => Err("TypeError: unhashable type: 'set'".into()),
        (Some(("$dict" | "$object", _)), _)
        | (None, Value::Object(_))
        | (None, Value::Array(_)) => Err(format!("TypeError: unhashable type: '{}'", type_name(v))),
        _ => Ok(()),
    }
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
    match (na, nb) {
        (true, false) => Ordering::Less,
        (false, true) => Ordering::Greater,
        _ => {
            let m = da.len().cmp(&db.len()).then_with(|| da.cmp(db));
            if na { m.reverse() } else { m }
        }
    }
}

/// 2**63, the first float above every i64.
#[expect(clippy::cast_precision_loss, reason = "-2**63 converts exactly")]
const TWO_63: f64 = -(i64::MIN as f64);

/// Python's exact comparison of ints and floats (no NaN reaches it).
fn cmp(a: N<'_>, b: N<'_>) -> Ordering {
    match (a, b) {
        (N::Int(x), N::Int(y)) => x.cmp(&y),
        (N::Float(x), N::Float(y)) => x.partial_cmp(&y).unwrap_or(Ordering::Equal),
        (N::Int(i), N::Float(f)) => {
            if f >= TWO_63 {
                Ordering::Less
            } else if f < -TWO_63 {
                Ordering::Greater
            } else {
                let t = f.trunc();
                #[expect(
                    clippy::cast_possible_truncation,
                    reason = "f is integral and inside i64 here"
                )]
                let ti = t as i64;
                i.cmp(&ti)
                    .then_with(|| 0.0_f64.partial_cmp(&(f - t)).unwrap_or(Ordering::Equal))
            }
        }
        (N::Big(d), N::Float(f)) if f.abs() < TWO_63 => {
            if d.starts_with('-') {
                Ordering::Less
            } else {
                Ordering::Greater
            }
        }
        (N::Big(d), N::Float(f)) => dec_cmp(d, &format!("{f:.0}")),
        (N::Big(d), N::Int(i)) => dec_cmp(d, &i.to_string()),
        (N::Big(x), N::Big(y)) => dec_cmp(x, y),
        (x, y) => cmp(y, x).reverse(),
    }
}

/// `float(n)`.
fn to_float(n: N<'_>) -> Result<f64, String> {
    match n {
        #[expect(
            clippy::cast_precision_loss,
            reason = "int to float rounds to nearest, as Python"
        )]
        N::Int(i) => Ok(i as f64),
        N::Float(x) => Ok(x),
        N::Big(d) => d
            .parse::<f64>()
            .ok()
            .filter(|f| f.is_finite())
            .ok_or_else(|| "OverflowError: int too large to convert to float".to_string()),
    }
}

/// `round(x, 1)`: the correctly rounded digits (halves to even), read back.
fn round1(x: f64) -> f64 {
    format!("{x:.1}").parse().unwrap_or(x)
}

/// `min(values)`: the first value no later one is smaller than.
fn min_of<'a>(values: &[N<'a>]) -> Option<N<'a>> {
    let (&first, rest) = values.split_first()?;
    Some(rest.iter().fold(
        first,
        |m, &x| if cmp(x, m) == Ordering::Less { x } else { m },
    ))
}

fn put(out: &mut Map<String, Value>, key: &str, v: Option<&Value>) {
    if let Some(n) = v.and_then(number) {
        out.insert(key.into(), n_value(n));
    }
}

fn get_attr_error(v: &Value, attr: &str) -> String {
    format!(
        "AttributeError: '{}' object has no attribute '{attr}'",
        type_name(v)
    )
}

// --------------------------------------------------------------------------------------- port
/// Port of `status_of` (`src/meshpipeline/application/build_ledger_record.py:34`).
pub fn status_of(
    job_status: serde_json::Value,
    final_result: Option<serde_json::Value>,
) -> Result<String, String> {
    // getattr(job_status, "value", job_status): only an instance carries attributes.
    let v = match (marker(&job_status), &job_status) {
        (Some(("$instance", Value::Object(m))), _) => Mapping::or_empty(m.get("attrs"))
            .get("value")
            .unwrap_or(&job_status),
        _ => &job_status,
    };
    // Only a str (or a path, whose str is its text) can have the str of a status word.
    let s = match (marker(v), v) {
        (Some(("$path", Value::String(p))), _) => p.as_str(),
        (None, Value::String(s)) => s.as_str(),
        _ => "",
    };
    Ok(match s {
        "succeeded" => {
            let fr = Mapping::or_empty(final_result.as_ref());
            let size = Mapping::or_empty(fr.get("mesh_size"));
            let noted = [
                fr.get("requirement_caveats"),
                size.get("held"),
                fr.get("lead"),
            ]
            .into_iter()
            .any(|x| x.is_some_and(truthy));
            if noted { "notes" } else { "passed" }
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
    own_id: String,
) -> Result<Option<String>, String> {
    let p = Mapping::or_empty(payload.as_ref());
    if let Some(d) = p.sub("user_dispute") {
        if d.get("mode").is_some_and(|m| m.as_str() != Some("rebuild")) {
            return Ok(None);
        }
        return match d.get("of_job_id") {
            Some(Value::String(of)) if !of.is_empty() && *of != own_id => Ok(Some(of.clone())),
            Some(of) if matches!(marker(of), Some(("$utf16" | "$codepoints", _))) => {
                Err(LONE.into())
            }
            _ => Ok(None),
        };
    }
    // change_request.changed_from(dict(p), str(own_id))
    let mut stamps = Vec::new();
    for n in iterate_or_empty(p.get("user_notes"))? {
        if let Some(n) = Mapping::of(&n) {
            stamps.push(str_or_empty(n.get("change_of"))?);
        }
    }
    let of = stamps
        .into_iter()
        .rev()
        .find(|s| !s.is_empty())
        .unwrap_or_default();
    let brief = str_or_empty(p.get("review_brief_txt"))?;
    let re = HEAD_RE.as_ref().map_err(|e| e.to_string())?;
    let last = re.captures_iter(&brief).filter_map(|c| c.get(1)).last();
    Ok(match last {
        Some(h) if !of.is_empty() && of.starts_with(h.as_str()) && of != own_id => Some(of),
        _ => None,
    })
}

/// Port of `study_of` (`src/meshpipeline/application/build_ledger_record.py:65`).
pub fn study_of(payload: Option<serde_json::Value>) -> Result<serde_json::Value, String> {
    let p = Mapping::or_empty(payload.as_ref());
    let mut out = Map::new();
    let Some(st) = p.sub("study") else {
        return Ok(Value::Object(out));
    };
    let Some(id) = st.get("id").filter(|v| truthy(v)) else {
        return Ok(Value::Object(out));
    };
    out.insert(
        "id".into(),
        Value::String(to_str(id)?.chars().take(64).collect()),
    );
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

fn all_place(place: Option<&Value>) -> bool {
    let one = [place.cloned().unwrap_or(Value::Null)];
    let places = match place {
        Some(Value::Array(a)) => a.as_slice(),
        _ => &one,
    };
    let space = |c: char| c.is_whitespace() || ('\u{1c}'..='\u{1f}').contains(&c);
    places.iter().any(|w| {
        w.as_str()
            .is_some_and(|s| s.trim_matches(space).to_lowercase() == "all")
    })
}

fn settings(controls: Option<&Value>) -> Result<Map<String, Value>, String> {
    let mut out = Map::new();
    let mut local = 0_i64;
    for c in iterate_or_empty(controls)? {
        let Some(c) = Mapping::of(&c) else { continue };
        match str_or_empty(c.get("op"))?.as_str() {
            "size" if all_place(c.get("where")) => put(&mut out, "base_size_mm", c.get("size_mm")),
            "size" | "graded_size" | "expression_size" => local += 1,
            "growth" => put(&mut out, "growth", c.get("rate")),
            "layers" => {
                put(&mut out, "layers", c.get("count"));
                put(&mut out, "first_layer_mm", c.get("first_mm"));
                put(&mut out, "layer_growth", c.get("growth"));
                put(&mut out, "layer_total_mm", c.get("total_mm"));
            }
            "count_target" => put(
                &mut out,
                "count_target",
                c.some("count").or(c.get("elements")),
            ),
            "elements" => {
                if let Some(kind) = c.get("kind").filter(|k| is_str(k) && truthy(k)) {
                    out.insert("element_kind".into(), kind.clone());
                }
                put(&mut out, "element_order", c.get("order"));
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

/// `isinstance(v, str)`.
fn is_str(v: &Value) -> bool {
    v.is_string() || matches!(marker(v), Some(("$utf16" | "$codepoints", _)))
}

/// Port of `settings_of` (`src/meshpipeline/application/build_ledger_record.py:108`).
pub fn settings_of(controls: Option<serde_json::Value>) -> Result<serde_json::Value, String> {
    settings(controls.as_ref()).map(Value::Object)
}

fn measured(numbers: Option<&Value>, summary: Option<&Value>) -> Map<String, Value> {
    let n = Mapping::or_empty(numbers);
    let s = Mapping::or_empty(summary);
    let mut out = Map::new();
    put(&mut out, "cells", n.some("elements").or(s.get("elements")));
    put(&mut out, "nodes", n.some("nodes").or(s.get("nodes")));
    let q = n
        .sub("quality")
        .or(s.sub("quality"))
        .unwrap_or(Mapping::Str(&EMPTY));
    put(&mut out, "worst_shape", q.get("min"));
    put(&mut out, "inverted", q.get("inverted"));
    put(
        &mut out,
        "under_floor",
        n.some("under_floor").or(q.get("under_limit")),
    );
    let size = n
        .sub("size_mm")
        .or(s.sub("size_everywhere_mm"))
        .unwrap_or(Mapping::Str(&EMPTY));
    put(&mut out, "size_min_mm", size.get("min"));
    put(&mut out, "size_median_mm", size.get("median"));
    put(&mut out, "size_max_mm", size.get("max"));
    put(
        &mut out,
        "growth_max",
        Mapping::or_empty(n.get("growth")).get("max"),
    );
    put(
        &mut out,
        "layers_built",
        Mapping::or_empty(s.get("layers")).get("all"),
    );
    let cfd = Mapping::or_empty(s.get("cfd"));
    for (src, key) in [
        ("coverage_pct", "layer_cover_pct"),
        ("layer_cover_pct", "layer_cover_pct"),
        ("y_plus_max", "y_plus_est_max"),
        ("y_plus_min", "y_plus_est_min"),
        ("first_layer_mm", "first_layer_built_mm"),
    ] {
        if !out.contains_key(key) {
            put(&mut out, key, cfd.get(src));
        }
    }
    let across: Vec<N<'_>> = match s.get("through_wall") {
        Some(Value::Array(walls)) => walls
            .iter()
            .filter_map(Mapping::of)
            .filter_map(|w| w.some("min").or(w.get("cells")).and_then(number))
            .collect(),
        Some(w) => match Mapping::of(w) {
            Some(m) if m.get("min").is_some() => {
                m.get("min").and_then(number).into_iter().collect()
            }
            Some(Mapping::Str(m)) => m.values().filter_map(number).collect(),
            Some(m) => m
                .items()
                .into_iter()
                .filter_map(|(_, v)| number(v))
                .collect(),
            None => Vec::new(),
        },
        None => Vec::new(),
    };
    if let Some(m) = min_of(&across) {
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
    let e = Mapping::or_empty(engineer.as_ref());
    let fr = Mapping::or_empty(final_result.as_ref());
    let q = Mapping::or_empty(quality.as_ref());
    let mut out = settings(e.get("controls"))?;
    out.extend(measured(e.get("numbers"), e.get("summary")));
    if !out.contains_key("cells") {
        put(
            &mut out,
            "cells",
            Mapping::or_empty(fr.get("mesh_size")).get("cells"),
        );
    }
    for src in ["max_non_ortho", "max_skewness"] {
        put(&mut out, src, q.get(src));
    }
    if !out.contains_key("cells") {
        put(&mut out, "cells", q.get("cells"));
    }
    let cf = Mapping::or_empty(fr.get("cad_fidelity"));
    for src in ["mesh_to_cad_max_mm", "max_mm", "distance_max_mm"] {
        if !out.contains_key("cad_gap_max_mm") {
            put(&mut out, "cad_gap_max_mm", cf.get(src));
        }
    }
    if let Some(sec) = seconds.as_ref().and_then(number) {
        if cmp(sec, N::Int(0)) != Ordering::Less {
            out.insert("seconds".into(), float_value(round1(to_float(sec)?)));
        }
    }
    Ok(Value::Object(out))
}

/// Port of `clean_facts` (`src/meshpipeline/application/build_ledger_record.py:217`).
pub fn clean_facts(facts: Option<serde_json::Value>) -> Result<serde_json::Value, String> {
    let mut out = Map::new();
    let Some(f) = facts.as_ref().filter(|f| truthy(f)) else {
        return Ok(Value::Object(out));
    };
    let items: Vec<(String, &Value)> = match Mapping::of(f) {
        Some(Mapping::Str(m)) => m.iter().map(|(k, v)| (k.clone(), v)).collect(),
        Some(m) => m
            .items()
            .into_iter()
            .map(|(k, v)| Ok((if is_str(k) { to_str(k)? } else { repr_key(k)? }, v)))
            .collect::<Result<_, String>>()?,
        None => return Err(get_attr_error(f, "items")),
    };
    for (k, v) in items {
        if (is_str(v) && truthy(v)) || number(v).is_some() {
            out.insert(k, v.clone());
        }
    }
    Ok(Value::Object(out))
}

/// `str(k)` for a dict key: a set there is a `frozenset`.
fn repr_key(k: &Value) -> Result<String, String> {
    match (marker(k), k) {
        (Some(("$path", Value::String(p))), _) => Ok(p.clone()),
        _ => repr(k, true),
    }
}

fn step_of(key: &str) -> &'static str {
    lookup(&FEA_STEP, key)
        .or_else(|| lookup(&KIND_STEP, lookup(STAGE_KINDS, key).unwrap_or("")))
        .unwrap_or("")
}

/// Port of `steps_of` (`src/meshpipeline/application/build_ledger_record.py:237`).
///
/// `flow` defaults to `False` in the source.
///
/// `reused` defaults to `()` in the source.
pub fn steps_of(
    stages: Option<serde_json::Value>,
    flow: bool,
    reused: Option<serde_json::Value>,
) -> Result<Vec<serde_json::Value>, String> {
    let mut total: Vec<(&str, f64)> = Vec::new();
    for st in iterate_or_empty(stages.as_ref())? {
        let Some(st) = Mapping::of(&st) else { continue };
        let step = step_of(&str_or_empty(st.get("key"))?);
        let Some(sec) = st.get("seconds").and_then(number) else {
            continue;
        };
        if !step.is_empty() && cmp(sec, N::Int(0)) != Ordering::Less {
            let sec = to_float(sec)?;
            match total.iter_mut().find(|(k, _)| *k == step) {
                Some((_, t)) => *t += sec,
                None => total.push((step, 0.0 + sec)),
            }
        }
    }
    let again = match &reused {
        None => Vec::new(),
        Some(r) => iterate(r)?,
    };
    again.iter().try_for_each(hashable)?;
    let mut out = Vec::new();
    for (key, name) in STEP_NAMES {
        if key == "layers" && !flow {
            continue;
        }
        let seconds = total
            .iter()
            .find(|(k, _)| *k == key)
            .map_or(Value::Null, |(_, t)| float_value(round1(*t)));
        let reused = again.iter().any(|a| a.as_str() == Some(key));
        out.push(json!({"name": name, "seconds": seconds, "reused": reused}));
    }
    Ok(out)
}

/// Port of `tries_of` (`src/meshpipeline/application/build_ledger_record.py:259`).
pub fn tries_of(engineer: Option<serde_json::Value>) -> Result<Vec<serde_json::Value>, String> {
    let e = Mapping::or_empty(engineer.as_ref());
    let kept = str_or_empty(e.get("delivered"))?;
    let mut out = Vec::new();
    for t in iterate_or_empty(e.get("tries"))? {
        let Some(t) = Mapping::of(&t) else { continue };
        let Some(id) = t.get("id").filter(|v| truthy(v)) else {
            continue;
        };
        let tid = to_str(id)?;
        let mut why = str_or_empty(t.get("why"))?;
        if why.is_empty() && tid == kept {
            why = "kept".into();
        }
        let why: String = why.chars().take(200).collect();
        out.push(json!({"id": tid, "kept": tid == kept, "why": why}));
    }
    Ok(out)
}

/// `v / 10**k` for a number: correctly rounded, as Python's int / int and float / int.
fn div_pow10(v: N<'_>, k: i32) -> Result<f64, String> {
    match v {
        N::Float(x) => Ok(x / 10f64.powi(k)),
        N::Int(i) => format!("{i}e-{k}")
            .parse::<f64>()
            .map_err(|e| e.to_string()),
        N::Big(d) => format!("{d}e-{k}")
            .parse::<f64>()
            .ok()
            .filter(|f| f.is_finite())
            .ok_or_else(|| {
                "OverflowError: integer division result too large for a float".to_string()
            }),
    }
}

/// An integer's decimal digits with `,` between thousands (`format(n, ",")`).
fn grouped(digits: &str) -> String {
    let (sign, d) = digits.strip_prefix('-').map_or(("", digits), |d| ("-", d));
    let mut out = String::new();
    for (i, c) in d.chars().enumerate() {
        if i > 0 && (d.len() - i) % 3 == 0 {
            out.push(',');
        }
        out.push(c);
    }
    format!("{sign}{out}")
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
    Ok(grouped(&match v {
        N::Int(i) => i.to_string(),
        N::Big(d) => d.to_string(),
        N::Float(x) => {
            let r = x.round_ties_even();
            if r == 0.0 {
                "0".to_string()
            } else {
                format!("{r:.0}")
            }
        }
    }))
}

/// Port of `summary_of` (`src/meshpipeline/application/build_ledger_record.py:289`).
///
/// `final_result` defaults to `None` in the source.
pub fn summary_of(
    status: String,
    facts: serde_json::Value,
    final_result: Option<serde_json::Value>,
) -> Result<String, String> {
    let fr = Mapping::or_empty(final_result.as_ref());
    match status.as_str() {
        "not_delivered" => {
            let detail = str_or_empty(fr.get("failure_detail"))?;
            let why = detail
                .split(|c: char| c.is_whitespace() || ('\u{1c}'..='\u{1f}').contains(&c))
                .filter(|w| !w.is_empty())
                .collect::<Vec<_>>()
                .join(" ");
            return Ok(if why.is_empty() {
                "Not delivered.".into()
            } else {
                format!(
                    "Not delivered: {}",
                    why.chars().take(240).collect::<String>()
                )
            });
        }
        "stopped" => return Ok("Stopped before it finished.".into()),
        "building" => return Ok(String::new()),
        _ => {}
    }
    let mut line = lookup(&STATUS_WORDS, &status)
        .unwrap_or(&status)
        .to_string();
    let f = Mapping::of(&facts).ok_or_else(|| get_attr_error(&facts, "get"))?;
    let cells = count_words(f.get("cells").cloned().unwrap_or(Value::Null))?;
    if !cells.is_empty() {
        line += &format!(" at {cells} cells");
    }
    if let Some(w) = f.get("worst_shape").and_then(number) {
        line += &format!("; worst shape {:.2}", to_float(w)?);
    }
    Ok(line + ".")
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
        assert_eq!(cmp(N::Int(i64::MAX), N::Float(TWO_63)), Ordering::Less);
        assert_eq!(
            cmp(N::Big("-18446744073709551616"), N::Float(-1e300)),
            Ordering::Greater
        );
        assert_eq!(round1(0.25), 0.2);
    }
}
