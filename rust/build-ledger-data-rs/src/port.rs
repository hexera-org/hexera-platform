//! The Rust port of `src/meshpipeline/application/build_ledger_data.py`: the data behind the
//! workspace's plots and panels, shaped from a part's builds (as `Build.model_dump(mode="json")`
//! gives them). Values arrive in rust-anything's recording encoding (plain JSON plus one-key `$`
//! markers); every helper answers what CPython 3.12 answers for the value the encoding stands for.

#![forbid(unsafe_code)]

use serde_json::{Map, Value, json};
use std::cmp::Ordering::{self, Equal, Greater, Less};
use unicode_general_category::{GeneralCategory, get_general_category};

type R<T> = Result<T, String>;

/// `FIELDS`, one `key|label|unit|kind|better` per `;` (kind `s` a setting, `m` a measure).
const FIELDS: &str = "base_size_mm|Base size|mm|s|;growth|Growth||s|;layers|Layers||s|;\
    first_layer_mm|First layer|mm|s|;layer_growth|Layer growth||s|;\
    layer_total_mm|Layer total height|mm|s|;count_target|Count aimed at||s|;\
    element_kind|Element kind||s|;element_order|Element order||s|;volume_mesher|Volume mesher||s|;\
    local_sizes|Local sizes||s|;cells|Cells||m|low;nodes|Nodes||m|low;worst_shape|Worst shape||m|high;\
    under_floor|Cells under the shape floor||m|low;inverted|Inverted elements||m|low;\
    size_min_mm|Smallest size|mm|m|;size_median_mm|Median size|mm|m|;size_max_mm|Largest size|mm|m|;\
    growth_max|Largest growth||m|low;layers_built|Layers built||m|high;layer_cover_pct|Layer cover|%|m|high;\
    first_layer_built_mm|First layer built|mm|m|;y_plus_est_max|y+ estimate, highest||m|;\
    y_plus_est_min|y+ estimate, lowest||m|;cad_gap_max_mm|Distance to CAD, largest|mm|m|low;\
    cells_across_min|Fewest cells across a wall||m|high;max_non_ortho|Worst non-orthogonality|°|m|low;\
    max_skewness|Worst skewness||m|low;seconds|Build time|s|m|low";
const BUILD_FIELD: &str = "build";
const NEAR: f64 = 0.8;
const INT_TYPE: &str =
    "TypeError: int() argument must be a string, a bytes-like object or a real number,";
const FLOAT_TYPE: &str = "TypeError: float() argument must be a string or a real number,";
const ADD_TYPES: &str = "TypeError: unsupported operand type(s) for +:";
const TOO_LONG: &str = "ValueError: Exceeds the limit (4300 digits) for integer string conversion:";
const SET_MAX: &str = "use sys.set_int_max_str_digits() to increase the limit";
/// 2**127: past it a float's integer value no longer fits an `i128`.
const BIG: f64 = 1.7014118346046923e38;
/// The first characters whose title case is not their upper case: the character, then its title.
const TITLE: &str = "ßSs ﬀFf ﬁFi ﬂFl ﬃFfi ﬄFfl ﬅSt ﬆSt ևԵւ ﬓՄն ﬔՄե ﬕՄի ﬖՎն ﬗՄխ Ǆǅ ǅǅ ǆǅ Ǉǈ ǈǈ ǉǈ Ǌǋ ǋǋ ǌǋ \
    Ǳǲ ǲǲ ǳǲ ᾳᾼ ᾼᾼ ῃῌ ῌῌ ῳῼ ῼῼ \u{1fb2}\u{1fba}\u{345} \u{1fb4}\u{386}\u{345} \u{1fb7}\u{391}\u{342}\u{345} \
    \u{1fc2}\u{1fca}\u{345} \u{1fc4}\u{389}\u{345} \u{1fc7}\u{397}\u{342}\u{345} \u{1ff2}\u{1ffa}\u{345} \
    \u{1ff4}\u{38f}\u{345} \u{1ff7}\u{3a9}\u{342}\u{345}";

// ------------------------------------------------------------------------------- Python values
/// A Python mapping: a str-keyed dict, or a dict with other keys as `[key, value]` pairs.
enum Mapping<'a> {
    S(&'a Map<String, Value>),
    P(&'a [Value]),
}

impl<'a> Mapping<'a> {
    fn items(&self) -> Vec<(Value, Value)> {
        match self {
            Self::S(m) => m.iter().map(|(k, v)| (json!(k), v.clone())).collect(),
            Self::P(p) => p
                .iter()
                .filter_map(|kv| Some((kv.get(0)?.clone(), kv.get(1)?.clone())))
                .collect(),
        }
    }

    /// `m.get(key)` for a hashable key, by Python equality.
    fn find(&self, key: &Value) -> Option<&'a Value> {
        match self {
            Self::S(m) => key.as_str().and_then(|k| m.get(k)),
            Self::P(p) => p
                .iter()
                .find(|kv| kv.get(0).is_some_and(|k| py_eq(k, key)))
                .and_then(|kv| kv.get(1)),
        }
    }
}

/// A Python number: an int, an int past `i128` (as its float value), or a float.
#[derive(Clone, Copy, Debug)]
enum N {
    I(i128),
    B(f64),
    F(f64),
}

/// What a value is in Python.
enum P<'a> {
    None,
    Bool(bool),
    Num(N),
    Str(&'a str),
    List(&'a [Value]),
    Tuple(&'a [Value]),
    Set(&'a [Value]),
    Bytes(&'a [Value]),
    Dict(Mapping<'a>),
    Other(&'a str),
}

fn py(v: &Value) -> P<'_> {
    let m = match v {
        Value::Null => return P::None,
        Value::Bool(b) => return P::Bool(*b),
        Value::String(s) => return P::Str(s),
        Value::Array(a) => return P::List(a),
        Value::Number(n) => {
            return P::Num(match (n.as_i64(), n.as_u64()) {
                (Some(i), _) => N::I(i.into()),
                (_, Some(u)) => N::I(u.into()),
                _ => N::F(n.as_f64().unwrap_or(f64::NAN)),
            });
        }
        Value::Object(m) => m,
    };
    if let (2, Some(Value::String(class)), Some(_)) = (m.len(), m.get("$object"), m.get("attrs")) {
        return P::Other(class); // an instance of a class of its own
    }
    let Some((k, x)) = m.iter().next().filter(|_| m.len() == 1) else {
        return P::Dict(Mapping::S(m));
    };
    match (k.as_str(), x) {
        ("$tuple", Value::Array(a)) => P::Tuple(a),
        ("$set", Value::Array(a)) => P::Set(a),
        ("$bytes", Value::Array(a)) => P::Bytes(a),
        ("$dict", Value::Array(a)) => P::Dict(Mapping::P(a)),
        ("$object", Value::Object(o)) => P::Dict(Mapping::S(o)),
        ("$int", Value::String(s)) => P::Num(big(s)),
        ("$num", Value::String(s)) => P::Num(N::F(match s.as_str() {
            "NaN" => f64::NAN,
            "Infinity" => f64::INFINITY,
            "-Infinity" => f64::NEG_INFINITY,
            _ => -0.0,
        })),
        ("$path", _) => P::Other("PosixPath"),
        ("$utf16" | "$codepoints", _) => P::Other("str"),
        _ => P::Dict(Mapping::S(m)),
    }
}

/// An int from its decimal digits.
fn big(d: &str) -> N {
    d.parse()
        .map_or_else(|_| N::B(d.parse().unwrap_or(f64::NAN)), N::I)
}

fn type_name(v: &Value) -> &str {
    match py(v) {
        P::None => "NoneType",
        P::Bool(_) => "bool",
        P::Num(N::F(_)) => "float",
        P::Num(_) => "int",
        P::Str(_) => "str",
        P::List(_) => "list",
        P::Tuple(_) => "tuple",
        P::Set(_) => "set",
        P::Bytes(_) => "bytes",
        P::Dict(_) => "dict",
        P::Other(t) => t,
    }
}

fn attr(v: &Value, name: &str) -> String {
    format!(
        "AttributeError: '{}' object has no attribute '{name}'",
        type_name(v)
    )
}

fn truthy(v: &Value) -> bool {
    match py(v) {
        P::None => false,
        P::Bool(b) => b,
        P::Num(n) => num_cmp(n, N::I(0)) != Some(Equal),
        P::Str(s) => !s.is_empty(),
        P::List(a) | P::Tuple(a) | P::Set(a) | P::Bytes(a) => !a.is_empty(),
        P::Dict(m) => !m.items().is_empty(),
        P::Other(_) => true,
    }
}

/// `v` when `isinstance(v, (int, float))`; a bool only with `bools`.
fn num(v: &Value, bools: bool) -> Option<N> {
    match py(v) {
        P::Num(n) => Some(n),
        P::Bool(b) if bools => Some(N::I(b.into())),
        _ => None,
    }
}

fn mapping(v: &Value) -> Option<Mapping<'_>> {
    match py(v) {
        P::Dict(m) => Some(m),
        _ => None,
    }
}

/// `m.get(k)`; `AttributeError` when `m` is no mapping.
fn get(m: &Value, k: &str) -> R<Value> {
    let map = mapping(m).ok_or_else(|| attr(m, "get"))?;
    Ok(map.find(&json!(k)).cloned().unwrap_or(Value::Null))
}

/// `(v or {}).items()`.
fn items(v: &Value) -> R<Vec<(Value, Value)>> {
    if !truthy(v) {
        return Ok(vec![]);
    }
    mapping(v)
        .map(|m| m.items())
        .ok_or_else(|| attr(v, "items"))
}

/// `list(v)`.
fn iter(v: &Value) -> R<Vec<Value>> {
    match py(v) {
        P::List(a) | P::Tuple(a) | P::Set(a) | P::Bytes(a) => Ok(a.to_vec()),
        P::Str(s) => Ok(s.chars().map(|c| json!(c.to_string())).collect()),
        P::Dict(m) => Ok(m.items().into_iter().map(|(k, _)| k).collect()),
        _ => Err(format!(
            "TypeError: '{}' object is not iterable",
            type_name(v)
        )),
    }
}

/// `list(v or [])`.
fn list(v: &Value) -> R<Vec<Value>> {
    if truthy(v) { iter(v) } else { Ok(vec![]) }
}

/// `hash(v)`, for its `TypeError` only.
fn hash(v: &Value) -> R<()> {
    fn unhashable(v: &Value) -> Option<&'static str> {
        match py(v) {
            P::List(_) => Some("list"),
            P::Set(_) => Some("set"),
            P::Dict(_) => Some("dict"),
            P::Tuple(a) => a.iter().find_map(unhashable),
            _ => None,
        }
    }
    unhashable(v).map_or(Ok(()), |t| {
        Err(format!("TypeError: unhashable type: '{t}'"))
    })
}

/// `a == b` for hashable values where Python compares by identity first (dict and set lookups,
/// tuple items). Every NaN the recording (and `json.loads`) gives is the one `float('nan')`
/// object, so a NaN is the same as a NaN there.
fn py_eq(a: &Value, b: &Value) -> bool {
    if let (Some(x), Some(y)) = (num(a, true), num(b, true)) {
        let nan = |n| matches!(n, N::F(f) if f.is_nan());
        return (nan(x) && nan(y)) || num_cmp(x, y) == Some(Equal);
    }
    match (py(a), py(b)) {
        (P::Tuple(x), P::Tuple(y)) => {
            x.len() == y.len() && x.iter().zip(y).all(|(p, q)| py_eq(p, q))
        }
        _ => a == b,
    }
}

// ------------------------------------------------------------------------------------- numbers
/// `float(n)`.
fn to_f(n: N) -> R<f64> {
    match n {
        N::I(i) => Ok(i as f64),
        N::B(f) if f.is_infinite() => {
            Err("OverflowError: int too large to convert to float".into())
        }
        N::B(f) | N::F(f) => Ok(f),
    }
}

/// A float against an int, exactly, as Python compares them.
fn cmp_fi(x: f64, i: i128) -> Option<Ordering> {
    let t = x.trunc();
    match () {
        _ if x.is_nan() => None,
        _ if t >= BIG => Some(Greater),
        _ if t < -BIG => Some(Less),
        _ => Some((t as i128).cmp(&i).then(x.partial_cmp(&t)?)),
    }
}

fn num_cmp(a: N, b: N) -> Option<Ordering> {
    match (a, b) {
        (N::I(x), N::I(y)) => Some(x.cmp(&y)),
        (N::F(x) | N::B(x), N::I(i)) => cmp_fi(x, i),
        (N::I(i), N::F(x) | N::B(x)) => cmp_fi(x, i).map(Ordering::reverse),
        (N::F(x) | N::B(x), N::F(y) | N::B(y)) => x.partial_cmp(&y),
    }
}

/// A float as the recording writes it.
fn fl(x: f64) -> Value {
    match x {
        _ if x.is_nan() => json!({"$num": "NaN"}),
        _ if x.is_infinite() => json!({"$num": if x > 0.0 { "Infinity" } else { "-Infinity" }}),
        _ if x == 0.0 && x.is_sign_negative() => json!({"$num": "-0"}),
        _ => json!(x),
    }
}

/// An int as the recording writes it.
fn out_int(n: N) -> Value {
    match n {
        N::I(i) => i64::try_from(i).map_or_else(|_| json!({"$int": i.to_string()}), |i| json!(i)),
        N::B(f) | N::F(f) => json!({"$int": format!("{f:.0}")}),
    }
}

/// `int(n)` for a number.
fn int_n(n: N) -> R<N> {
    match n {
        N::F(f) if f.is_nan() => Err("ValueError: cannot convert float NaN to integer".into()),
        N::F(f) if f.is_infinite() => {
            Err("OverflowError: cannot convert float infinity to integer".into())
        }
        N::F(f) if f.trunc().abs() < BIG => Ok(N::I(f.trunc() as i128)),
        N::F(f) => Ok(N::B(f.trunc())),
        n => Ok(n),
    }
}

/// The text `int()` and `float()` parse from a str or bytes, and its repr for their errors.
fn text(v: &Value) -> Option<(String, String)> {
    match py(v) {
        P::Str(s) => Some((ascii(s), quoted(s, false))),
        P::Bytes(a) => {
            let s: String = a
                .iter()
                .filter_map(|x| u8::try_from(x.as_u64()?).ok())
                .map(char::from)
                .collect();
            Some((
                if s.chars().all(|c| c < '\u{7f}') {
                    ascii(&s)
                } else {
                    "?".into()
                },
                quoted(&s, true),
            ))
        }
        _ => None,
    }
}

/// `int(v)`.
fn int_of(v: &Value) -> R<N> {
    if let Some(n) = num(v, true) {
        return int_n(n);
    }
    let (t, r) = text(v).ok_or_else(|| format!("{INT_TYPE} not '{}'", type_name(v)))?;
    let body = t.strip_prefix(['+', '-']).unwrap_or(&t);
    let digits = body.bytes().all(|b| b.is_ascii_digit() || b == b'_');
    let d = format!("{}{}", &t[..t.len() - body.len()], body.replace('_', ""));
    if !body.is_empty() && digits && underscores_ok(body) {
        let n = body.len() - body.matches('_').count();
        return if n > 4300 {
            Err(format!("{TOO_LONG} value has {n} digits; {SET_MAX}"))
        } else {
            Ok(big(&d))
        };
    }
    let r: String = r.chars().take(200).collect(); // `%.200R`
    Err(format!(
        "ValueError: invalid literal for int() with base 10: {r}"
    ))
}

/// `float(v)`.
fn float_of(v: &Value) -> R<f64> {
    if let Some(n) = num(v, true) {
        return to_f(n);
    }
    let (t, r) = text(v).ok_or_else(|| format!("{FLOAT_TYPE} not '{}'", type_name(v)))?;
    let x = underscores_ok(&t)
        .then(|| t.replace('_', "").parse().ok())
        .flatten();
    x.ok_or(format!(
        "ValueError: could not convert string to float: {r}"
    ))
}

/// `_PyUnicode_TransformDecimalAndSpaceToASCII`, then the strip of ASCII whitespace after it.
fn ascii(s: &str) -> String {
    let nd = |c: char| get_general_category(c) == GeneralCategory::DecimalNumber;
    let digit = |c: char| {
        let run = (1..=50)
            .take_while(|k| char::from_u32(c as u32 - k).is_some_and(nd))
            .count();
        char::from(b'0' + (run % 10) as u8)
    };
    let t: String = s
        .chars()
        .map(|c| match c {
            _ if c < '\u{7f}' => c,
            _ if c.is_whitespace() => ' ',
            _ => {
                if nd(c) {
                    digit(c)
                } else {
                    '?'
                }
            }
        })
        .collect();
    t.trim_matches([' ', '\t', '\n', '\x0b', '\x0c', '\r'])
        .into()
}

/// Underscores only between two digits, as Python's number parsing allows them.
fn underscores_ok(t: &str) -> bool {
    let b = t.as_bytes();
    let digit = |j: Option<usize>| j.and_then(|j| b.get(j)).is_some_and(u8::is_ascii_digit);
    (0..b.len()).all(|i| b[i] != b'_' || (digit(i.checked_sub(1)) && digit(Some(i + 1))))
}

// ----------------------------------------------------------------------------------- str / repr
fn is_printable(c: char) -> bool {
    use GeneralCategory as G;
    let hidden = [
        G::Control,
        G::Format,
        G::Surrogate,
        G::PrivateUse,
        G::Unassigned,
        G::LineSeparator,
    ];
    c == ' '
        || !hidden
            .into_iter()
            .chain([G::ParagraphSeparator, G::SpaceSeparator])
            .any(|g| g == get_general_category(c))
}

/// `repr` of a str, or of bytes given as their Latin-1 characters.
fn quoted(s: &str, bytes: bool) -> String {
    let q = if s.contains('\'') && !s.contains('"') {
        '"'
    } else {
        '\''
    };
    let mut out = format!("{}{q}", if bytes { "b" } else { "" });
    for c in s.chars() {
        let (u, printable) = (
            c as u32,
            if bytes {
                (' '..='~').contains(&c)
            } else {
                is_printable(c)
            },
        );
        match c {
            '\\' | '\n' | '\r' | '\t' => out.extend(c.escape_default()),
            _ if c == q => out.extend(['\\', c]),
            _ if printable => out.push(c),
            _ if u < 0x100 => out.push_str(&format!("\\x{u:02x}")),
            _ if u < 0x10000 => out.push_str(&format!("\\u{u:04x}")),
            _ => out.push_str(&format!("\\U{u:08x}")),
        }
    }
    out.push(q);
    out
}

/// `repr(x)` for a float.
fn repr_float(x: f64) -> String {
    // the shortest digits, a tie between two spellings rounded to even as Python does (Rust rounds it up)
    let shortest = format!("{:e}", x.abs());
    let n = shortest.find('e').map_or(0, |e| e.saturating_sub(2));
    let sci = format!("{x:.n$e}");
    let (m, e) = sci.split_once('e').unwrap_or((&sci, "0"));
    let e: i32 = e.parse().unwrap_or(0);
    match x {
        _ if x.is_nan() => "nan".into(),
        _ if x.is_infinite() => (if x > 0.0 { "inf" } else { "-inf" }).into(),
        _ if (-4..16).contains(&e) => {
            let s = format!("{x:.*}", usize::try_from(n as i32 - e).unwrap_or(0));
            if s.contains('.') { s } else { s + ".0" }
        }
        _ => format!("{m}e{}{:02}", if e < 0 { '-' } else { '+' }, e.abs()),
    }
}

fn repr(v: &Value) -> String {
    let seq = |a: &[Value]| a.iter().map(repr).collect::<Vec<_>>().join(", ");
    match py(v) {
        P::None => "None".into(),
        P::Bool(b) => (if b { "True" } else { "False" }).into(),
        P::Num(N::F(f)) => repr_float(f),
        P::Num(_) => v
            .get("$int")
            .and_then(Value::as_str)
            .map_or_else(|| v.to_string(), String::from),
        P::Str(s) => quoted(s, false),
        P::List(a) => format!("[{}]", seq(a)),
        P::Tuple([x]) => format!("({},)", repr(x)),
        P::Tuple(a) => format!("({})", seq(a)),
        P::Set([]) => "set()".into(),
        P::Set(a) => format!("{{{}}}", seq(a)),
        P::Bytes(_) => text(v).map(|(_, r)| r).unwrap_or_default(),
        P::Dict(m) => {
            let kv: Vec<String> = m
                .items()
                .iter()
                .map(|(k, x)| format!("{}: {}", repr(k), repr(x)))
                .collect();
            format!("{{{}}}", kv.join(", "))
        }
        P::Other(_) => match v.get("$path") {
            Some(Value::String(p)) => format!("PosixPath({})", quoted(p, false)),
            _ => v.to_string(),
        },
    }
}

/// `str(v)`.
fn to_str(v: &Value) -> String {
    match (py(v), v.get("$path")) {
        (P::Str(s), _) => s.into(),
        (_, Some(Value::String(p))) => p.clone(),
        _ => repr(v),
    }
}

// ---------------------------------------------------------------------------------- formatting
/// `format(x, f".{p}g")`.
fn fmt_g(x: f64, p: usize) -> String {
    let e: i32 = format!("{:.*e}", p - 1, x)
        .split_once('e')
        .map_or(0, |(_, e)| e.parse().unwrap_or(0));
    let s = match () {
        _ if !x.is_finite() => return repr_float(x),
        _ if (-4..p as i32).contains(&e) => format!("{:.*}", (p as i32 - 1 - e) as usize, x),
        _ => format!("{:.*e}", p - 1, x),
    };
    let (m, exp) = s
        .split_once('e')
        .map_or((s.as_str(), None), |(m, e)| (m, Some(e)));
    let m = if m.contains('.') {
        m.trim_end_matches('0').trim_end_matches('.')
    } else {
        m
    };
    match exp {
        Some(_) => format!("{m}e{}{:02}", if e < 0 { '-' } else { '+' }, e.abs()),
        None => m.into(),
    }
}

/// `f"{i:,}"` for an int's decimal digits.
fn commas(d: &str) -> String {
    let (sign, mag) = d.split_at(usize::from(d.starts_with('-')));
    let groups: Vec<String> = mag
        .as_bytes()
        .rchunks(3)
        .rev()
        .map(|c| String::from_utf8_lossy(c).into())
        .collect();
    format!("{sign}{}", groups.join(","))
}

/// `_fmt(v)` for a number `v` whose value is `n`.
fn fmt(v: &Value, n: N) -> R<String> {
    if let N::F(f) = n {
        return Ok(match f.abs() {
            a if a >= 1e6 => format!("{} M", fmt_g(f / 1e6, 3)),
            _ if f.fract() == 0.0 => commas(&(f as i64).to_string()),
            a if a < 1.0 => {
                let two = format!("{f:.2}");
                if two.parse() == Ok(f) {
                    two
                } else {
                    fmt_g(f, 3)
                }
            }
            _ => fmt_g(f, 4),
        });
    }
    let d = repr(v);
    if d.trim_start_matches('-').len() < 7 {
        return Ok(commas(&d));
    }
    let q: f64 = format!("{d}e-6")
        .parse()
        .map_err(|e| format!("ValueError: {e}"))?;
    if q.is_infinite() {
        return Err("OverflowError: integer division result too large for a float".into());
    }
    Ok(format!("{} M", fmt_g(q, 3)))
}

// -------------------------------------------------------------------------------------- fields
/// The catalogue entry of `key`: its index and `[key, label, unit, kind, better]`.
fn field(key: &str) -> Option<(usize, Vec<&'static str>)> {
    FIELDS
        .split(';')
        .map(|f| f.split('|').collect::<Vec<_>>())
        .enumerate()
        .find(|(_, f)| f[0] == key)
}

/// `str.capitalize`: the first character in title case, the rest in lower case (with the whole
/// string as the context of a final sigma).
fn capitalize(s: &str) -> String {
    let Some(c) = s.chars().next() else {
        return String::new();
    };
    let (u, new) = (c as u32, |c: char| {
        get_general_category(c) == GeneralCategory::Unassigned
    });
    let mut out: String = match TITLE.split(' ').find_map(|e| e.strip_prefix(c)) {
        Some(t) => t.into(),
        None if new(c) || matches!(u, 0x10d0..=0x10fa | 0x10fd..=0x10ff) => c.into(),
        None if (0x1f80..=0x1faf).contains(&u) && u & 8 != 0 => c.into(),
        None if (0x1f80..=0x1faf).contains(&u) => char::from_u32(u + 8).into_iter().collect(),
        None => c.to_uppercase().collect(),
    };
    // The rest in lower case, but a character Unicode 15 (Python 3.12's) does not assign kept as it is.
    let (lower, mut at) = (s.to_lowercase(), 0);
    for (i, ch) in s.chars().enumerate() {
        let n: usize = ch.to_lowercase().map(char::len_utf8).sum();
        match () {
            _ if i == 0 => {}
            _ if new(ch) => out.push(ch),
            _ => out.push_str(&lower[at..at + n]),
        }
        at += n;
    }
    out
}

fn info(key: &str) -> Value {
    let (label, unit, kind, better) = match field(key) {
        Some((_, f)) => (
            f[1].into(),
            f[2],
            if f[3] == "s" { "setting" } else { "measure" },
            f[4],
        ),
        None => (capitalize(&key.replace('_', " ")), "", "measure", ""),
    };
    let mut out = json!({"key": key, "label": label, "unit": unit, "kind": kind});
    if !better.is_empty() {
        out["better"] = json!(better);
    }
    out
}

/// A fact key as `field_info` takes it: a str, else the `AttributeError` of `key.replace`.
fn str_key(k: &Value) -> R<&str> {
    k.as_str().ok_or_else(|| attr(k, "replace"))
}

/// `(0 if a setting else 1, the catalogue's index or 10_000)`.
fn rank(key: &str) -> (u8, usize) {
    field(key).map_or((1, 10_000), |(i, f)| (u8::from(f[3] != "s"), i))
}

/// Port of `field_info`.
pub fn field_info(key: String) -> Result<Value, String> {
    Ok(info(&key))
}

/// Port of `fields_of`.
pub fn fields_of(builds: Value) -> Result<Vec<Value>, String> {
    let mut have: Vec<Value> = vec![];
    for b in iter(&builds)? {
        for (k, v) in items(&get(&b, "facts")?)? {
            if !v.is_null() && !have.iter().any(|h| py_eq(h, &k)) {
                have.push(k);
            }
        }
    }
    let mut keys = have
        .iter()
        .map(|k| str_key(k).map(|s| (rank(s), s)))
        .collect::<R<Vec<_>>>()?;
    keys.sort();
    Ok(keys.into_iter().map(|(_, k)| info(k)).collect())
}

// -------------------------------------------------------------------------------------- series
/// `_value(build, key)`.
fn value(b: &Value, key: &Value) -> R<Value> {
    if !truthy(key) {
        return Ok(Value::Null);
    }
    if key.as_str() == Some(BUILD_FIELD) {
        return get(b, "number");
    }
    let facts = get(b, "facts")?;
    let m = if truthy(&facts) {
        Some(mapping(&facts).ok_or_else(|| attr(&facts, "get"))?)
    } else {
        None
    };
    hash(key)?;
    Ok(m.and_then(|m| m.find(key)).cloned().unwrap_or(Value::Null))
}

/// `int(b.get("number") or 0)`.
fn number(b: &Value) -> R<N> {
    match get(b, "number")? {
        n if truthy(&n) => int_of(&n),
        _ => Ok(N::I(0)),
    }
}

/// The names of the checks whose result is one of `results`.
fn names(checks: &[Value], results: &[&str]) -> R<Vec<String>> {
    let mut out = vec![];
    for c in checks {
        if get(c, "result")?
            .as_str()
            .is_some_and(|r| results.contains(&r))
        {
            out.push(to_str(&get(c, "name")?));
        }
    }
    Ok(out)
}

/// Port of `series_of`.
pub fn series_of(spec: Value, builds: Value) -> Result<Value, String> {
    let sget = |k: &str| get(&spec, k);
    let kind = match sget("kind")? {
        k if truthy(&k) => to_str(&k),
        _ => "scatter".into(),
    };
    let want: Vec<N> = list(&sget("builds")?)?
        .iter()
        .filter_map(|n| num(n, false))
        .filter(|n| !matches!(n, N::F(_)))
        .collect();
    let builds = iter(&builds)?;
    let mut chosen = vec![];
    for b in &builds {
        if want.is_empty() || {
            let n = number(b)?;
            want.iter().any(|w| num_cmp(*w, n) == Some(Equal))
        } {
            chosen.push(b);
        }
    }
    let (mut x_key, y_key) = (sget("x")?, sget("y")?);
    if kind == "bar" && !truthy(&x_key) {
        x_key = json!(BUILD_FIELD);
    }
    let with_checks = sget("checks")? != Value::Bool(false);
    let mut sorted = chosen
        .iter()
        .map(|b| Ok((number(b)?, *b)))
        .collect::<R<Vec<_>>>()?;
    sorted.sort_by(|a, b| num_cmp(a.0, b.0).unwrap_or(Equal));
    let mut points = vec![];
    for (_, b) in sorted {
        let (x, y) = (value(b, &x_key)?, value(b, &y_key)?);
        if x.is_null() || (kind != "histogram" && y.is_null()) {
            continue;
        }
        let checks = list(&if with_checks {
            get(b, "checks")?
        } else {
            Value::Null
        })?;
        let n = mapping(b)
            .and_then(|m| m.find(&json!("number")))
            .ok_or("KeyError: 'number'")?;
        let y = if kind == "histogram" { Value::Null } else { y };
        let mut p = json!({"build": out_int(int_of(n)?), "x": x, "y": y});
        p["c"] = value(b, &sget("colour_by")?)?;
        p["line"] = value(b, &sget("lines_by")?)?;
        let mut fails = names(&checks, &["failed", "not_measured"])?;
        let mut unmeasured = names(&checks, &["not_measured"])?;
        // a mesh delivered with concerns, or that nobody reviewed, never passes
        let status = get(b, "status")?;
        if with_checks && (status == "concerns" || status == "not_reviewed") {
            fails.push("review".to_owned());
            if status == "not_reviewed" {
                unmeasured.push("review".to_owned());
            }
        }
        p["fails"] = json!(fails);
        if !unmeasured.is_empty() {
            p["unmeasured"] = json!(unmeasured);
        }
        points.push(p);
    }
    let mut out = json!({"points": points, "limits": []});
    if with_checks {
        out["limits"] = json!(limits(&chosen, &fields_set(&[&x_key, &y_key])?)?);
    }
    let spread = if kind == "scatter" || kind == "line" {
        spread(&chosen, &x_key, &y_key)?
    } else {
        vec![]
    };
    if !spread.is_empty() {
        out["spread"] = json!(spread);
    }
    Ok(out)
}

/// `{k for k in keys if k}`.
fn fields_set<'a>(keys: &[&'a Value]) -> R<Vec<&'a Value>> {
    let fields: Vec<&Value> = keys.iter().copied().filter(|k| truthy(k)).collect();
    fields.iter().try_for_each(|k| hash(k))?;
    Ok(fields)
}

fn limits(builds: &[&Value], fields: &[&Value]) -> R<Vec<Value>> {
    let (mut seen, mut out) = (Vec::<[Value; 3]>::new(), vec![]);
    for b in builds {
        for c in list(&get(b, "checks")?)? {
            let (f, op, lim) = (get(&c, "field")?, get(&c, "op")?, get(&c, "limit")?);
            if !matches!(py(&f), P::Set(_)) {
                hash(&f)?; // a set is looked up as a frozenset
            }
            let Some(n) = num(&lim, false).filter(|_| fields.iter().any(|k| py_eq(k, &f))) else {
                continue;
            };
            hash(&op)?;
            if seen
                .iter()
                .any(|[a, b, c]| py_eq(a, &f) && py_eq(b, &op) && py_eq(c, &lim))
            {
                continue;
            }
            out.push(json!({"field": f, "op": op, "value": lim, "label": format!("limit {}", fmt(&lim, n)?)}));
            seen.push([f, op, lim]);
        }
    }
    Ok(out)
}

/// Port of `limits_of`.
pub fn limits_of(builds: Value, keys: Value) -> Result<Vec<Value>, String> {
    let keys = iter(&keys)?;
    let fields = fields_set(&keys.iter().collect::<Vec<_>>())?;
    limits(&iter(&builds)?.iter().collect::<Vec<_>>(), &fields)
}

/// Builds with the same settings: the settings, and the builds.
type Group<'a> = (Vec<(Value, Value)>, Vec<&'a Value>);

fn spread(builds: &[&Value], x_key: &Value, y_key: &Value) -> R<Vec<Value>> {
    let mut groups: Vec<Group> = vec![];
    for &b in builds {
        let mut s = vec![];
        for (k, v) in items(&get(b, "facts")?)? {
            if rank(str_key(&k)?).0 == 0 {
                s.push((k, v));
            }
        }
        s.sort_by(|a, b| a.0.as_str().cmp(&b.0.as_str()));
        if s.is_empty() || value(b, x_key)?.is_null() || num(&value(b, y_key)?, true).is_none() {
            continue;
        }
        s.iter().try_for_each(|(_, v)| hash(v))?;
        let same = |g: &&mut Group| {
            g.0.len() == s.len()
                && g.0
                    .iter()
                    .zip(&s)
                    .all(|(a, c)| a.0 == c.0 && py_eq(&a.1, &c.1))
        };
        match groups.iter_mut().find(same) {
            Some(g) => g.1.push(b),
            None => groups.push((s, vec![b])),
        }
    }
    let mut out = vec![];
    for (_, members) in groups.iter().filter(|g| g.1.len() > 1) {
        let ys = members
            .iter()
            .map(|b| float_of(&value(b, y_key)?))
            .collect::<R<Vec<f64>>>()?;
        let lo = ys.iter().fold(ys[0], |m, &y| if y < m { y } else { m });
        let hi = ys.iter().fold(ys[0], |m, &y| if y > m { y } else { m });
        out.push(json!({"x": value(members[0], x_key)?, "y_min": fl(lo), "y_max": fl(hi), "n": members.len()}));
    }
    Ok(out)
}

/// Port of `spread_of`.
pub fn spread_of(builds: Value, x_key: Value, y_key: Value) -> Result<Vec<Value>, String> {
    spread(&iter(&builds)?.iter().collect::<Vec<_>>(), &x_key, &y_key)
}

// ----------------------------------------------------------------------------------- histogram
fn band(mid: f64, limit: Option<N>, low: bool, best: Option<N>, past: bool) -> R<&'static str> {
    let near = |c: bool| if c { "near" } else { "ok" };
    let Some(lim) = limit.filter(|_| !past) else {
        return Ok(if past { "past" } else { "ok" });
    };
    let cmp = num_cmp(N::F(mid), lim);
    Ok(match (low, best) {
        (true, _) if matches!(cmp, Some(Less | Equal)) => "past",
        (true, Some(best)) => {
            let bad = to_f(best)? - mid;
            let lim_bad = match (best, lim) {
                (N::I(x), N::I(y)) if x.checked_sub(y).is_some() => N::I(x - y),
                _ => N::F(to_f(best)? - to_f(lim)?),
            };
            near(num_cmp(lim_bad, N::I(0)) == Some(Greater) && bad >= NEAR * to_f(lim_bad)?)
        }
        (true, None) => near(mid <= to_f(lim)? / NEAR),
        _ if matches!(cmp, Some(Greater | Equal)) => "past",
        _ => near(mid >= NEAR * to_f(lim)?),
    })
}

/// `sum(items)` as CPython 3.12 adds: exact ints while they fit a C long, then floats with
/// Neumaier's compensation (ints that fit a C long added plainly), then plain `+`.
fn py_sum(items: &[Value]) -> R<N> {
    let long = |n: i128| i64::try_from(n).ok();
    let (mut acc, mut c, mut fast) = (N::I(0), 0.0, true);
    let settle = |acc: N, c: f64, fast: bool| match acc {
        N::F(f) if fast && c != 0.0 && c.is_finite() => N::F(f + c),
        acc => acc,
    };
    for v in items {
        match (acc, num(v, true)) {
            (N::I(i), Some(N::I(b))) if fast && long(b).is_some() && long(i + b).is_some() => {
                acc = N::I(i + b)
            }
            (N::F(f), Some(N::F(x))) if fast => {
                let t = f + x;
                c += if f.abs() >= x.abs() {
                    (f - t) + x
                } else {
                    (x - t) + f
                };
                acc = N::F(t);
            }
            (N::F(f), Some(N::I(b))) if fast && long(b).is_some() => acc = N::F(f + b as f64),
            (a, n) => {
                acc = match (settle(a, c, fast), n) {
                    (N::I(x), Some(N::I(y))) if x.checked_add(y).is_some() => N::I(x + y),
                    (a, Some(b)) => N::F(to_f(a)? + to_f(b)?),
                    (a, None) => {
                        let t = if matches!(a, N::F(_)) { "float" } else { "int" };
                        return Err(format!("{ADD_TYPES} '{t}' and '{}'", type_name(v)));
                    }
                };
                fast = fast && matches!((a, acc), (N::I(_), N::F(_)));
            }
        }
    }
    Ok(settle(acc, c, fast))
}

/// `list.sort` on float keys as CPython sorts a list under 64 items: the first natural run
/// (a strictly descending one reversed), then binary insertion, comparing with `<` only.
fn sort_by_key(v: &mut Vec<(f64, Value)>) {
    let n = v.len();
    let mut run = n.min(2);
    if n > 1 && v[1].0 < v[0].0 {
        while run < n && v[run].0 < v[run - 1].0 {
            run += 1;
        }
        v[..run].reverse();
    } else {
        while run < n && v[run].0.partial_cmp(&v[run - 1].0) != Some(Less) {
            run += 1;
        }
    }
    for start in run..n {
        let (mut l, mut r) = (0, start);
        while l < r {
            let p = l + (r - l) / 2;
            if v[start].0 < v[p].0 {
                r = p
            } else {
                l = p + 1
            }
        }
        let item = v.remove(start);
        v.insert(l, item);
    }
}

/// Port of `histogram_of`.
pub fn histogram_of(surface: Option<Value>, measure: String) -> Result<Option<Value>, String> {
    let sub =
        |m: &Value, k: &str| get(m, k).map(|v| if mapping(&v).is_some() { v } else { json!({}) });
    let surface = surface.filter(truthy).unwrap_or(json!({}));
    let md = get(
        &sub(&sub(&surface, "quality_fields")?, "metrics")?,
        &measure,
    )?;
    let sp = if mapping(&md).is_some() {
        get(&md, "spread")?
    } else {
        Value::Null
    };
    if mapping(&sp).is_none() {
        return Ok(None);
    }
    let (edges, counts) = (list(&get(&sp, "edges")?)?, list(&get(&sp, "counts")?)?);
    let past = match get(&sp, "past_counts")? {
        p if truthy(&p) => iter(&p)?,
        _ => vec![json!(0); counts.len()],
    };
    if edges.len() != counts.len() + 1 {
        return Ok(None);
    }
    let lim_v = get(&md, "limit")?;
    let limit = num(&lim_v, false);
    let low = truthy(&get(&md, "low")?)
        || (edges.len() > 1 && float_of(&edges[0])? > float_of(&edges[edges.len() - 1])?);
    let best = num(&get(&md, "best")?, true);
    let mut bins = vec![];
    for (i, c) in counts.iter().enumerate() {
        let (a, b) = (float_of(&edges[i])?, float_of(&edges[i + 1])?);
        let (lo, hi) = (if b < a { b } else { a }, if b > a { b } else { a });
        let count = out_int(int_of(c)?);
        let past = past.get(i).is_some_and(truthy);
        let band = band((lo + hi) / 2.0, limit, low, best, past)?;
        bins.push((
            lo,
            json!({"from": fl(lo), "to": fl(hi), "count": count, "band": band}),
        ));
    }
    sort_by_key(&mut bins);
    let n = match get(&sp, "n")? {
        n if truthy(&n) => int_of(&n)?,
        _ => int_n(py_sum(&counts)?)?,
    };
    let bins: Vec<Value> = bins.into_iter().map(|(_, b)| b).collect();
    let limit = if limit.is_some() { lim_v } else { Value::Null };
    Ok(Some(
        json!({"measure": measure, "limit": limit, "n": out_int(n), "bins": bins}),
    ))
}

// ------------------------------------------------------------------------------------- outputs
/// Port of `output_kind`. A mesh whose key says "export" is a mesh, as the table has it anyway.
pub fn output_kind(artifact_type: String, logical_key: String) -> Result<Option<String>, String> {
    let _ = logical_key;
    let kind = match artifact_type.as_str() {
        "mesh" | "repaired_cad" | "returned_cad" => "mesh",
        "mesh_bundle" => "bundle",
        "repair_report" | "signoff_report" => "report",
        "mesh_hints" => "settings",
        _ => return Ok(None),
    };
    Ok(Some(kind.into()))
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn formats_capitalizes_sums_and_sorts_as_python() {
        let g = |v: f64| (format!("{v:.2}"), fmt_g(v, 3), fmt_g(v, 4));
        assert_eq!(g(0.125), ("0.12".into(), "0.125".into(), "0.125".into()));
        assert_eq!(
            g(-0.004),
            ("-0.00".into(), "-0.004".into(), "-0.004".into())
        );
        assert_eq!(
            g(9999.5),
            ("9999.50".into(), "1e+04".into(), "1e+04".into())
        );
        assert_eq!(
            capitalize("y plus ΑΣ") + &capitalize("ßa") + &capitalize("ǆx"),
            "Y plus ας".to_owned() + "Ssa" + "ǅx"
        );
        assert!(matches!(py_sum(&vec![json!(0.1); 10]), Ok(N::F(f)) if f == 1.0));
        let mut v: Vec<(f64, Value)> = [3.0, 1.0, f64::NAN, 2.0, 0.5]
            .map(|x| (x, Value::Null))
            .to_vec();
        sort_by_key(&mut v);
        assert_eq!(
            format!("{:?}", v.iter().map(|p| p.0).collect::<Vec<_>>()),
            "[0.5, 1.0, 2.0, 3.0, NaN]"
        );
    }
}
