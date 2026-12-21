//! The Rust port of `src/meshpipeline/engines/capability.py`: which engine can mesh which flow from
//! which form of geometry, and the words for it, read from the engines' declarations. The catalogue
//! is generated into `port/tables.rs` by `rust/tools/gen_engine_specs.py`. The functions that read
//! one `EngineSpec`, and `geometry_form` (it reads files), stay in Python.
//!
//! Values arrive in the recording encoding: plain JSON plus `$int`, `$num`, `$tuple`, `$set`,
//! `$bytes`, `$dict`, `$utf16`/`$codepoints` and `$object`. A `specs` mapping other than `None`
//! can only hold values that are not an `EngineSpec` (one cannot cross as data), so reading it
//! gives Python's errors for those values.

#![forbid(unsafe_code)]

mod tables;

use serde_json::{Map, Value, json};
use tables::{CATALOG, FLOW_KINDS, FLOW_WORDS, FORM_SHORT, FORM_WORDS, GEOMETRY_FORMS};
use tables::{PURPOSE_FLOWS, Spec};
use unicode_general_category::{GeneralCategory as G, get_general_category as category};

/// `repr(s)` for a `str` given as code points (a lone surrogate is one too); `str.isprintable`
/// decides what is escaped.
fn repr_str(points: &[u32]) -> String {
    use G::{Control, Format, LineSeparator, ParagraphSeparator, PrivateUse, SpaceSeparator};
    use G::{Surrogate, Unassigned};
    let has = |c: char| points.contains(&(c as u32));
    let q = ['\'', '"'][usize::from(has('\'') && !has('"'))];
    let mut out = String::from(q);
    for &u in points {
        let Some(c) = char::from_u32(u) else {
            out.push_str(&format!("\\u{u:04x}"));
            continue;
        };
        let cat = category(c);
        let hidden = matches!(cat, Control | Format | Surrogate | PrivateUse | Unassigned)
            || matches!(cat, LineSeparator | ParagraphSeparator | SpaceSeparator) && c != ' ';
        match c {
            '\\' | '\n' | '\r' | '\t' => out.extend(c.escape_default()),
            _ if c == q => out.extend(['\\', c]),
            _ if !hidden => out.push(c),
            _ if u < 0x100 => out.push_str(&format!("\\x{u:02x}")),
            _ if u < 0x10000 => out.push_str(&format!("\\u{u:04x}")),
            _ => out.push_str(&format!("\\U{u:08x}")),
        }
    }
    out.push(q);
    out
}

/// `repr(s)` for a Rust `str`.
fn repr_text(s: &str) -> String {
    repr_str(&s.chars().map(u32::from).collect::<Vec<_>>())
}

/// `repr(b)` for `bytes`.
fn repr_bytes(b: &[u8]) -> String {
    let q = if b.contains(&b'\'') && !b.contains(&b'"') {
        '"'
    } else {
        '\''
    };
    let body: String = b
        .iter()
        .map(|&x| match char::from(x) {
            c @ ('\\' | '\n' | '\r' | '\t') => c.escape_default().to_string(),
            c if c == q => format!("\\{c}"),
            c @ ' '..='~' => c.to_string(),
            _ => format!("\\x{x:02x}"),
        })
        .collect();
    format!("b{q}{body}{q}")
}

/// `repr(x)` for a finite `float`: shortest round-trip digits, fixed notation for decimal
/// exponents -4..16.
fn repr_float(x: f64) -> String {
    // the shortest digits, a tie between two spellings rounded to even as Python does (Rust rounds it up)
    let shortest = format!("{:e}", x.abs());
    let n = shortest.find('e').map_or(0, |e| e.saturating_sub(2));
    let sci = format!("{x:.n$e}");
    let (mant, exp) = sci.split_once('e').unwrap_or((&sci, "0"));
    let exp: i32 = exp.parse().unwrap_or(0);
    if !(-4..16).contains(&exp) {
        return format!("{mant}e{}{:02}", if exp < 0 { '-' } else { '+' }, exp.abs());
    }
    let sign = if x.is_sign_negative() { "-" } else { "" };
    let digits = mant.replace(['-', '.'], "");
    let point = usize::try_from(exp + 1).unwrap_or(0);
    let body = match usize::try_from(-exp - 1) {
        Ok(zeros) => format!("0.{}{digits}", "0".repeat(zeros)),
        Err(_) if digits.len() <= point => format!("{digits:0<point$}.0"),
        Err(_) => format!("{}.{}", &digits[..point], &digits[point..]),
    };
    format!("{sign}{body}")
}

/// The marker name and payload of a one-key marker object this module reads.
fn marker(v: &Value) -> Option<(&str, &Value)> {
    const NAMES: [&str; 9] = [
        "$bytes",
        "$codepoints",
        "$dict",
        "$int",
        "$num",
        "$object",
        "$set",
        "$tuple",
        "$utf16",
    ];
    let (k, inner) = v.as_object().filter(|m| m.len() == 1)?.iter().next()?;
    NAMES.contains(&k.as_str()).then_some((k.as_str(), inner))
}

/// The ints of a marker's array payload (`$bytes`, `$utf16`, `$codepoints`).
fn ints(inner: &Value) -> Vec<u32> {
    let all = inner.as_array().into_iter().flatten();
    all.filter_map(|x| u32::try_from(x.as_u64()?).ok())
        .collect()
}

/// A `str` as code points: a plain string, or a `$utf16` / `$codepoints` one holding a lone
/// surrogate.
fn text(v: &Value) -> Option<Vec<u32>> {
    match (marker(v), v) {
        (Some(("$utf16", inner)), _) => {
            let units: Vec<u16> = ints(inner)
                .into_iter()
                .filter_map(|u| u16::try_from(u).ok())
                .collect();
            let decoded = char::decode_utf16(units);
            Some(
                decoded
                    .map(|c| c.map_or_else(|e| u32::from(e.unpaired_surrogate()), u32::from))
                    .collect(),
            )
        }
        (Some(("$codepoints", inner)), _) => Some(ints(inner)),
        (None, Value::String(s)) => Some(s.chars().map(u32::from).collect()),
        _ => None,
    }
}

/// A `bytes` value's bytes.
fn bytes(v: &Value) -> Option<Vec<u8>> {
    let (_, inner) = marker(v).filter(|m| m.0 == "$bytes")?;
    Some(
        ints(inner)
            .into_iter()
            .filter_map(|x| u8::try_from(x).ok())
            .collect(),
    )
}

/// A `dict`'s items: a plain object, the one an `$object` marker holds, or `$dict` pairs.
fn dict<'a>(v: &'a Value) -> Option<Vec<(Value, &'a Value)>> {
    let plain = |m: &'a Map<String, Value>| {
        m.iter()
            .map(|(k, x)| (Value::String(k.clone()), x))
            .collect()
    };
    match (marker(v), v) {
        (Some(("$object", Value::Object(m))), _) | (None, Value::Object(m)) => Some(plain(m)),
        (Some(("$dict", Value::Array(pairs))), _) => Some(
            pairs
                .iter()
                .filter_map(|kv| match kv.as_array()?.as_slice() {
                    [k, x] => Some((k.clone(), x)),
                    _ => None,
                })
                .collect(),
        ),
        _ => None,
    }
}

/// The items of a list, tuple or set.
fn items(v: &Value) -> Option<&Vec<Value>> {
    match (marker(v), v) {
        (Some(("$tuple" | "$set", Value::Array(a))), _) | (None, Value::Array(a)) => Some(a),
        _ => None,
    }
}

/// `type(v).__name__`.
fn type_name(v: &Value) -> &'static str {
    match (marker(v).map(|m| m.0), v) {
        (Some("$tuple"), _) => "tuple",
        (Some("$set"), _) => "set",
        (Some("$bytes"), _) => "bytes",
        (Some("$int"), _) => "int",
        (Some("$num"), _) => "float",
        (Some("$utf16" | "$codepoints"), _) | (None, Value::String(_)) => "str",
        (None, Value::Number(n)) if n.is_f64() => "float",
        (None, Value::Number(_)) => "int",
        (None, Value::Null) => "NoneType",
        (None, Value::Bool(_)) => "bool",
        (None, Value::Array(_)) => "list",
        _ => "dict",
    }
}

/// `repr(v)`.
fn repr(v: &Value) -> String {
    let join = |a: &[Value]| a.iter().map(repr).collect::<Vec<_>>().join(", ");
    if let Some(points) = text(v) {
        return repr_str(&points);
    }
    if let Some(b) = bytes(v) {
        return repr_bytes(&b);
    }
    match (marker(v), v) {
        (Some(("$tuple", Value::Array(a))), _) if a.len() == 1 => format!("({},)", repr(&a[0])),
        (Some(("$tuple", Value::Array(a))), _) => format!("({})", join(a)),
        (Some(("$set", Value::Array(a))), _) if a.is_empty() => "set()".into(),
        (Some(("$set", Value::Array(a))), _) => format!("{{{}}}", join(a)),
        (Some(("$int", Value::String(digits))), _) => digits.clone(),
        (Some(("$num", Value::String(n))), _) => match n.as_str() {
            "NaN" => "nan".into(),
            "-0" => "-0.0".into(),
            _ => n.replace("Infinity", "inf"),
        },
        (_, Value::Null) => "None".into(),
        (_, Value::Bool(b)) => if *b { "True" } else { "False" }.into(),
        (_, Value::Number(n)) if n.is_f64() => repr_float(n.as_f64().unwrap_or(f64::NAN)),
        (_, Value::Number(n)) => n.to_string(),
        (_, Value::Array(a)) => format!("[{}]", join(a)),
        _ => {
            let pairs = dict(v).unwrap_or_default();
            let shown: Vec<String> = pairs
                .iter()
                .map(|(k, x)| format!("{}: {}", repr(k), repr(x)))
                .collect();
            format!("{{{}}}", shown.join(", "))
        }
    }
}

/// One code point of a `str` as a one-character `str` value.
fn point_value(u: u32) -> Value {
    char::from_u32(u).map_or_else(|| json!({ "$utf16": [u] }), |c| Value::String(c.into()))
}

/// `iter(v)`: list, tuple and set items, dict keys, the characters of a `str`, the ints of `bytes`.
fn iterate(v: &Value) -> Result<Vec<Value>, String> {
    if let Some(a) = items(v) {
        return Ok(a.clone());
    }
    if let Some(points) = text(v) {
        return Ok(points.into_iter().map(point_value).collect());
    }
    if let Some(b) = bytes(v) {
        return Ok(b.into_iter().map(Value::from).collect());
    }
    match dict(v) {
        Some(pairs) => Ok(pairs.into_iter().map(|(k, _)| k).collect()),
        None => Err(format!(
            "TypeError: '{}' object is not iterable",
            type_name(v)
        )),
    }
}

/// Why `k` cannot be a dict key (`unhashable type: 'list'`), if it cannot. (A `frozenset` crosses
/// as a set too, and is refused here as one.)
fn unhashable(k: &Value) -> Option<&'static str> {
    match (marker(k).map(|m| m.0), k) {
        (Some("$tuple"), _) => items(k)?.iter().find_map(unhashable),
        (Some("$set"), _) => Some("set"),
        (None, Value::Array(_)) => Some("list"),
        _ => dict(k).map(|_| "dict"),
    }
}

/// `bool(v)`.
fn truthy(v: &Value) -> bool {
    if let Some(points) = text(v) {
        return !points.is_empty();
    }
    match (marker(v), v) {
        (Some(("$num", n)), _) => *n != "-0",
        (Some(("$int", _)), _) => true,
        (Some(("$bytes", inner)), _) => !ints(inner).is_empty(),
        (_, Value::Null) => false,
        (_, Value::Bool(b)) => *b,
        (_, Value::Number(n)) => n.as_f64().is_some_and(|f| f != 0.0),
        _ => items(v).map_or_else(|| dict(v).is_some_and(|d| !d.is_empty()), |a| !a.is_empty()),
    }
}

/// `str(v or "")`, `None` for a `str` holding a lone surrogate (it cannot name an engine).
fn to_str(v: &Value) -> Option<String> {
    match (truthy(v), text(v)) {
        (false, _) => Some(String::new()),
        (_, Some(points)) => points.into_iter().map(char::from_u32).collect(),
        _ => Some(repr(v)),
    }
}

/// A number's value for `==` and `<` (`bool` counts as an int).
fn number(v: &Value) -> Option<f64> {
    match (marker(v), v) {
        (Some(("$int", Value::String(d))), _) => d.parse().ok(),
        (Some(("$num", Value::String(n))), _) => Some(if n == "-0" {
            -0.0
        } else {
            n.replace("Infinity", "inf").parse().ok()?
        }),
        (None, Value::Bool(b)) => Some(f64::from(u8::from(*b))),
        (None, Value::Number(n)) => n.as_f64(),
        _ => None,
    }
}

/// `a == b` for two dict keys.
fn key_eq(a: &Value, b: &Value) -> bool {
    match (number(a), number(b), items(a), items(b)) {
        (Some(x), Some(y), ..) => x == y,
        (.., Some(x), Some(y)) => x.len() == y.len() && x.iter().zip(y).all(|(p, q)| key_eq(p, q)),
        _ => {
            text(a).is_some_and(|t| text(b) == Some(t))
                || bytes(a).is_some_and(|x| bytes(b) == Some(x))
                || a.is_null() && b.is_null()
        }
    }
}

/// `a < b` for two distinct dict keys: `TypeError` for types that do not order.
fn key_lt(a: &Value, b: &Value) -> Result<bool, String> {
    let refused = || {
        format!(
            "TypeError: '<' not supported between instances of '{}' and '{}'",
            type_name(a),
            type_name(b)
        )
    };
    match (number(a), number(b), text(a), text(b)) {
        (Some(x), Some(y), ..) => Ok(x < y),
        (.., Some(x), Some(y)) => Ok(x < y),
        _ => match (
            marker(a).map(|m| m.0),
            items(a),
            marker(b).map(|m| m.0),
            items(b),
        ) {
            (Some("$tuple"), Some(x), Some("$tuple"), Some(y)) => {
                match x.iter().zip(y).find(|(p, q)| !key_eq(p, q)) {
                    Some((p, q)) => key_lt(p, q),
                    None => Ok(x.len() < y.len()),
                }
            }
            // a set orders by proper inclusion (a frozenset key crosses as a set)
            (Some("$set"), Some(x), Some("$set"), Some(y)) => {
                Ok(x.len() < y.len() && x.iter().all(|p| y.iter().any(|q| key_eq(p, q))))
            }
            _ => match (bytes(a), bytes(b)) {
                (Some(x), Some(y)) => Ok(x < y),
                _ => Err(refused()),
            },
        },
    }
}

/// `sorted(items)` for a dict's items (distinct keys, so the keys decide), as CPython 3.12 sorts
/// a short list (one run, then binary insertion): a comparison that raises raises on the same pair.
fn sorted_items<T>(mut rows: Vec<(Value, T)>) -> Result<Vec<(Value, T)>, String> {
    let n = rows.len();
    let mut run = n.min(2);
    if n >= 2 {
        let down = key_lt(&rows[1].0, &rows[0].0)?;
        while run < n && key_lt(&rows[run].0, &rows[run - 1].0)? == down {
            run += 1;
        }
        if down {
            rows[..run].reverse();
        }
    }
    for i in run..n {
        let (mut lo, mut hi) = (0, i);
        while lo < hi {
            let mid = lo + (hi - lo) / 2;
            if key_lt(&rows[i].0, &rows[mid].0)? {
                hi = mid
            } else {
                lo = mid + 1
            }
        }
        let pivot = rows.remove(i);
        rows.insert(lo, pivot);
    }
    Ok(rows)
}

/// One catalogue value: a declared engine, or a value a caller's mapping holds instead.
enum Entry {
    Engine(&'static Spec),
    Other(Value),
}

impl Entry {
    /// `spec.forms_for(flow)`; `AttributeError` for a value that is not an engine.
    fn forms_for(&self, flow: &str) -> Result<Option<&'static [&'static str]>, String> {
        match self {
            Self::Engine(s) => Ok(s.3.iter().find(|r| r.0 == flow).map(|r| r.1)),
            Self::Other(v) => Err(no_attribute(v, "forms_for")),
        }
    }

    /// `spec.max_passages_for(flow)`.
    fn max_passages_for(&self, flow: &str) -> Result<Option<i64>, String> {
        match self {
            Self::Engine(s) => Ok(s.3.iter().find(|r| r.0 == flow).map(|r| r.2)),
            Self::Other(v) => Err(no_attribute(v, "max_passages_for")),
        }
    }
}

fn no_attribute(v: &Value, name: &str) -> String {
    format!(
        "AttributeError: '{}' object has no attribute '{name}'",
        type_name(v)
    )
}

type Catalog = Vec<(Value, Entry)>;

/// `dict(v)` for a value that is not a mapping: a sequence of key/value pairs.
fn pairs_of(v: &Value) -> Result<Vec<(Value, Value)>, String> {
    let mut out = Vec::new();
    for (i, element) in iterate(v)?.into_iter().enumerate() {
        let parts = iterate(&element).map_err(|_| {
            format!(
                "TypeError: cannot convert dictionary update sequence element #{i} to a sequence"
            )
        })?;
        match <[Value; 2]>::try_from(parts) {
            Ok([k, x]) => match unhashable(&k) {
                Some(kind) => return Err(format!("TypeError: unhashable type: '{kind}'")),
                None => out.push((k, x)),
            },
            Err(p) => {
                let n = p.len();
                return Err(format!(
                    "ValueError: dictionary update sequence element #{i} has length {n}; 2 is required"
                ));
            }
        }
    }
    Ok(out)
}

/// `_catalog(specs)`: the implemented engines, or `dict(specs)`.
fn catalog(specs: Option<&Value>) -> Result<Catalog, String> {
    let Some(given) = specs.filter(|v| !v.is_null()) else {
        let engines = CATALOG.iter().filter(|s| s.1);
        return Ok(engines
            .map(|s| (Value::String(s.0.into()), Entry::Engine(s)))
            .collect());
    };
    let pairs = match dict(given) {
        Some(d) => d.into_iter().map(|(k, x)| (k, x.clone())).collect(),
        None => pairs_of(given)?,
    };
    let mut out: Catalog = Vec::new();
    for (k, x) in pairs {
        match out.iter_mut().find(|(have, _)| key_eq(have, &k)) {
            Some(slot) => slot.1 = Entry::Other(x),
            None => out.push((k, Entry::Other(x))),
        }
    }
    Ok(out)
}

/// The catalogue entry named `name`.
fn named<'a>(cat: &'a Catalog, name: &str) -> Option<&'a Entry> {
    cat.iter()
        .find(|(k, _)| k.as_str() == Some(name))
        .map(|(_, e)| e)
}

/// `accepts(spec, flow, form)`.
fn accepts(spec: &Entry, flow: &str, form: &str) -> Result<Option<bool>, String> {
    if flow.is_empty() || form.is_empty() {
        return Ok(None);
    }
    Ok(spec.forms_for(flow)?.map(|forms| forms.contains(&form)))
}

/// `ladder_order(flow, cat)` as names.
fn ladder(flow: &str, cat: &Catalog) -> Result<Vec<String>, String> {
    let mut rows: Vec<&'static Spec> = Vec::new();
    for (_, entry) in cat {
        if entry.forms_for(flow)?.is_some()
            && let Entry::Engine(s) = entry
        {
            rows.push(s);
        }
    }
    rows.sort_by(|a, b| (a.2, a.0).cmp(&(b.2, b.0)));
    Ok(rows.iter().map(|s| s.0.to_owned()).collect())
}

/// Port of `flow_of` (`src/meshpipeline/engines/capability.py:207`), with `purposes.flow_kind_of`.
pub fn flow_of(purpose: Value) -> Result<String, String> {
    let key = to_str(&purpose).unwrap_or_default();
    Ok(PURPOSE_FLOWS
        .iter()
        .find(|(k, _)| *k == key)
        .map_or("", |(_, f)| f)
        .to_owned())
}

/// Port of `ladder_order` (`src/meshpipeline/engines/capability.py:225`).
pub fn ladder_order(flow: String, specs: Option<Value>) -> Result<Value, String> {
    Ok(json!({ "$tuple": ladder(&flow, &catalog(specs.as_ref())?)? }))
}

/// `engines_for` over a catalogue.
fn engines_in(flow: &str, form: &str, cat: &Catalog) -> Result<Vec<String>, String> {
    let mut out = Vec::new();
    for n in ladder(flow, cat)? {
        let entry = named(cat, &n).ok_or_else(|| format!("KeyError: {}", repr_text(&n)))?;
        if form.is_empty() || accepts(entry, flow, form)? != Some(false) {
            out.push(n);
        }
    }
    Ok(out)
}

/// Port of `engines_for` (`src/meshpipeline/engines/capability.py:234`). A `form` of `None` narrows
/// nothing, as `""` does (`not form`).
pub fn engines_for(
    flow: String,
    form: Option<String>,
    specs: Option<Value>,
) -> Result<Vec<String>, String> {
    engines_in(&flow, &form.unwrap_or_default(), &catalog(specs.as_ref())?)
}

/// Port of `engines_covering` (`src/meshpipeline/engines/capability.py:254`), with `covers_passages`.
pub fn engines_covering(
    engines: Value,
    flow: String,
    passages: Value,
    specs: Option<Value>,
) -> Result<Vec<Value>, String> {
    let cat = catalog(specs.as_ref())?;
    // `isinstance(passages, int) and passages > 1` (a bool is no count): None, a float, a str or a
    // count of one rules nothing out.
    let count = match (marker(&passages), &passages) {
        (Some(("$int", Value::String(d))), _) => Some(if d.starts_with('-') {
            i64::MIN
        } else {
            i64::MAX
        }),
        (None, Value::Number(n)) => n.as_i64(),
        _ => None,
    };
    let mut out = Vec::new();
    for n in iterate(&engines)? {
        if let Some(kind) = unhashable(&n) {
            return Err(format!("TypeError: unhashable type: '{kind}'"));
        }
        let entry = cat.iter().find(|(k, _)| key_eq(k, &n)).map(|(_, e)| e);
        let covers = match (entry, count) {
            (Some(spec), Some(p)) if flow == "internal" && p > 1 => {
                spec.max_passages_for(&flow)?.is_none_or(|limit| p <= limit)
            }
            _ => true,
        };
        if covers {
            out.push(n);
        }
    }
    Ok(out)
}

/// Port of `capability_table` (`src/meshpipeline/engines/capability.py:262`).
pub fn capability_table(specs: Option<Value>) -> Result<Value, String> {
    let cat = catalog(specs.as_ref())?;
    let mut rows = Vec::new();
    for (key, entry) in sorted_items(cat.iter().map(|(k, e)| (k.clone(), e)).collect())? {
        for flow in FLOW_KINDS {
            for form in GEOMETRY_FORMS {
                let can = accepts(entry, flow, form)? == Some(true);
                rows.push(json!([{ "$tuple": [key, flow, form] }, can]));
            }
        }
    }
    Ok(json!({ "$dict": rows }))
}

/// Port of `engine_words` (`src/meshpipeline/engines/capability.py:273`).
pub fn engine_words(name: String) -> Result<String, String> {
    display_names_rs::port::display_name("mesh_engine".into(), name)
}

/// A Python `str` as code points: it may hold a lone surrogate.
type Text = Vec<u32>;

fn points(s: &str) -> Text {
    s.chars().map(u32::from).collect()
}

/// `str.isspace` for one character.
fn space(c: char) -> bool {
    c.is_whitespace() || ('\u{1c}'..='\u{1f}').contains(&c)
}

/// The `str` value of code points: a plain string, or the `$utf16` (`$codepoints` where a high
/// surrogate comes right before a low one) marker for one that holds a lone surrogate.
fn str_value(p: Text) -> Value {
    if let Some(s) = p
        .iter()
        .map(|&u| char::from_u32(u))
        .collect::<Option<String>>()
    {
        return Value::String(s);
    }
    let units = |w: &[u32]| {
        w.iter()
            .map(|&u| u16::try_from(u).unwrap_or_default())
            .collect::<Vec<_>>()
    };
    let high_low = |w: &[u32]| matches!(char::decode_utf16(units(w)).next(), Some(Ok(c)) if c.len_utf16() == 2);
    if p.windows(2).any(high_low) {
        return json!({ "$codepoints": p });
    }
    let mut units: Vec<u16> = Vec::new();
    for u in p {
        match char::from_u32(u) {
            Some(c) => units.extend(c.encode_utf16(&mut [0; 2]).iter()),
            None => units.extend(u16::try_from(u).ok()),
        }
    }
    json!({ "$utf16": units })
}

/// `engine_words(n)` for any value: `display_name` reads `str(n or "")`, and gives back the
/// stripped key for a name it does not hold (a `str` with a lone surrogate never names one).
fn words_of(n: &Value) -> Result<Text, String> {
    let raw = match (truthy(n), text(n)) {
        (false, _) => Text::new(),
        (_, Some(p)) => p,
        _ => points(&repr(n)),
    };
    if let Some(name) = raw
        .iter()
        .map(|&u| char::from_u32(u))
        .collect::<Option<String>>()
    {
        return Ok(points(&engine_words(name)?));
    }
    let keep = |u: &u32| !char::from_u32(*u).is_some_and(space);
    let (first, last) = (raw.iter().position(keep), raw.iter().rposition(keep));
    Ok(first
        .zip(last)
        .map_or_else(Text::new, |(a, b)| raw[a..=b].to_vec()))
}

/// A word from a `capability` table: `table.get(key, key or fallback)`.
fn word<'a>(table: &[(&str, &'a str)], key: &'a str, fallback: &'a str) -> &'a str {
    let own = if key.is_empty() { fallback } else { key };
    table
        .iter()
        .find(|(k, _)| *k == key)
        .map_or(own, |(_, w)| w)
}

/// `capability._join`.
fn join(items: &[Text], last: &str) -> Text {
    match items.split_last() {
        Some((end, rest)) if !rest.is_empty() => {
            let mut out = rest.join(&points(", ")[..]);
            out.extend(points(&format!(" {last} ")));
            out.extend(end);
            out
        }
        _ => items.concat(),
    }
}

/// Port of `form_words` (`src/meshpipeline/engines/capability.py:284`).
pub fn form_words(form: String, short: bool) -> Result<String, String> {
    let table = if short { FORM_SHORT } else { FORM_WORDS };
    Ok(word(table, &form, "this kind of file").to_owned())
}

/// Port of `flow_words` (`src/meshpipeline/engines/capability.py:288`).
pub fn flow_words(flow: String) -> Result<String, String> {
    Ok(word(FLOW_WORDS, &flow, "this case").to_owned())
}

/// `_able_and_takers`: the engines that take this file, and {another form: the engines that would
/// take the request in it}, keeping only forms some engine takes.
type Takers = Vec<(Value, Vec<Value>)>;

fn able_and_takers(
    flow: &str,
    form: &str,
    able: Option<Vec<String>>,
    takers: Option<Value>,
    exclude: Option<Vec<String>>,
    specs: Option<Value>,
) -> Result<(Vec<String>, Takers), String> {
    let skip = exclude.unwrap_or_default();
    let can = match able {
        Some(a) => a,
        None => {
            let all = engines_in(flow, form, &catalog(specs.as_ref())?)?;
            all.into_iter().filter(|n| !skip.contains(n)).collect()
        }
    };
    let other: Vec<(Value, Value)> = match takers.filter(|t| !t.is_null()) {
        Some(t) => {
            let d = dict(&t).ok_or_else(|| no_attribute(&t, "items"))?;
            d.into_iter().map(|(k, x)| (k, x.clone())).collect()
        }
        None => {
            let mut out = Vec::new();
            for f in GEOMETRY_FORMS.iter().filter(|f| **f != form) {
                let names = engines_in(flow, f, &catalog(specs.as_ref())?)?;
                out.push((json!(f), json!(names)));
            }
            out
        }
    };
    let mut kept = Vec::new();
    for (f, v) in other {
        let listed = iterate(&v)?;
        if !listed.is_empty() {
            kept.push((f, listed));
        }
    }
    Ok((can, kept))
}

/// The first geometry form the takers name, and who takes it.
fn first_form(other: &Takers) -> Option<(&'static str, &Vec<Value>)> {
    GEOMETRY_FORMS.iter().find_map(|f| {
        other
            .iter()
            .find(|(k, _)| k.as_str() == Some(f))
            .map(|(_, v)| (*f, v))
    })
}

/// Port of `who_can` (`src/meshpipeline/engines/capability.py:315`). The answer is a `str` value:
/// an engine name the caller passed may hold a lone surrogate.
pub fn who_can(
    flow: String,
    form: String,
    able: Option<Vec<String>>,
    takers: Option<Value>,
    exclude: Option<Vec<String>>,
    specs: Option<Value>,
    named: bool,
) -> Result<Value, String> {
    let (can, other) = able_and_takers(&flow, &form, able, takers, exclude, specs)?;
    let flow_w = word(FLOW_WORDS, &flow, "this case");
    let short = word(FORM_SHORT, &form, "this kind of file");
    if !can.is_empty() && !named {
        return Ok(json!(format!(
            "Other engines here can mesh {flow_w} from {short}."
        )));
    }
    if !can.is_empty() {
        let names: Vec<Text> = can
            .into_iter()
            .map(|n| engine_words(n).map(|w| points(&w)))
            .collect::<Result<_, _>>()?;
        let mut out = join(&names, "and");
        out.extend(points(&format!(" can mesh {flow_w} from {short}.")));
        return Ok(str_value(out));
    }
    if other.is_empty() {
        return Ok(json!(format!(
            "No engine here can mesh {flow_w} as it is set up."
        )));
    }
    let (alt, takers) = first_form(&other).ok_or("StopIteration: ")?;
    let names: Vec<Text> = takers.iter().map(words_of).collect::<Result<_, _>>()?;
    let mut out = points(&format!(
        "No engine here can mesh {flow_w} from {short} yet - "
    ));
    if named {
        out.extend(join(&names, "and"));
        out.extend(points(if takers.len() > 1 { " take" } else { " takes" }));
    } else {
        out.extend(points(&format!("the engines that mesh {flow_w} take")));
    }
    out.extend(points(&format!(
        " {}.",
        word(FORM_WORDS, alt, "this kind of file")
    )));
    Ok(str_value(out))
}

/// Port of `way_on` (`src/meshpipeline/engines/capability.py:345`).
pub fn way_on(
    flow: String,
    form: String,
    able: Option<Vec<String>>,
    takers: Option<Value>,
    exclude: Option<Vec<String>>,
    specs: Option<Value>,
) -> Result<String, String> {
    let (can, other) = able_and_takers(&flow, &form, able, takers, exclude, specs)?;
    if let Some(first) = can.into_iter().next() {
        let first = engine_words(first)?;
        return Ok(format!(
            "Say \"use {first}\" to mesh it with {first}, or tell me what to change in {}",
            "this chat."
        ));
    }
    if other.iter().any(|(k, _)| k.as_str() == Some("cad")) {
        let what = if flow == "internal" {
            "the fluid region itself"
        } else {
            "the part"
        };
        return Ok(format!(
            "Export {what} as a STEP or IGES solid from your CAD tool and upload it in {}",
            "this chat - that file can be meshed."
        ));
    }
    if !other.is_empty() {
        let (alt, _) = first_form(&other).ok_or("StopIteration: ")?;
        let alt = word(FORM_WORDS, alt, "this kind of file");
        return Ok(format!(
            "Upload {alt} of the part in this chat - that file can be meshed."
        ));
    }
    Ok("Tell me what to change in this chat.".into())
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn python_semantics() {
        let keys = vec![json!("b"), json!("a"), json!("c")];
        let keys: Vec<(Value, ())> = keys.into_iter().map(|k| (k, ())).collect();
        let sorted: Vec<Value> = sorted_items(keys)
            .unwrap()
            .into_iter()
            .map(|r| r.0)
            .collect();
        assert_eq!(sorted, vec![json!("a"), json!("b"), json!("c")]);
        let err = sorted_items(vec![(json!(1), ()), (json!("a"), ())]).unwrap_err();
        assert_eq!(
            err,
            "TypeError: '<' not supported between instances of 'str' and 'int'"
        );
        assert_eq!(pairs_of(&json!(["ab", [1, 2]])).unwrap().len(), 2);
    }
}
