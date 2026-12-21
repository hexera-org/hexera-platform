//! The Rust port of `src/meshpipeline/render/mesh_report.py`: the Mesh report page built from a
//! stored viewer payload, with the three project helpers it calls (`contracts.narration.wall_across`,
//! `contracts.mesh_units.export_units_words` with no arguments, `engines.mesh_requirements.told_status`).
//!
//! The payload arrives as a Python value in the recording encoding (plain JSON plus the `$num` and
//! `$int` number markers). Python's `str()`, `float()`, `int()`, `round()`, format specs,
//! `str.capitalize` and `html.escape` are kept as CPython 3.12 answers them, and every error the
//! original raises (a `float()` or `int()` of a value it cannot convert) keeps its class and message.

#![forbid(unsafe_code)]

use std::sync::LazyLock;

use regex::Regex;
use serde_json::{Map, Value};
use unicode_general_category::{GeneralCategory as G, get_general_category};

type R<T> = Result<T, String>;

static NULL: Value = Value::Null;
static EMPTY: LazyLock<Value> = LazyLock::new(|| Value::Object(Map::new()));

/// The report's rule-id pattern, `\s*\((?:[A-Z]+-[\w.-]+)(?:,\s*[A-Z]+-[\w.-]+)*\)`, with Python's
/// `\s` (`str.isspace`) and `\w` (`str.isalnum` or `_`) spelled out.
static RULE_IDS: LazyLock<Regex> = LazyLock::new(|| {
    let (s, w) = (r"[\s\x1c-\x1f]", r"[\p{L}\p{N}_.\-&&\p{Age=15.0}]");
    Regex::new(&format!(r"{s}*\((?:[A-Z]+-{w}+)(?:,{s}*[A-Z]+-{w}+)*\)")).unwrap_or_else(|e| {
        // INFALLIBLE: the pattern is fixed and valid.
        unreachable!("{e}")
    })
});

const OP: &str = "<=:at most|>=:at least|==:exactly|<:under|>:over|empty:none";
const OUTCOME: &str =
    "pass:Passed|concerns:Passed with notes|unmeasured:Not fully checked|fail:Failed";
const SOLVER_OUT: &str = "pass:Pass|warnings:Warnings|fail:Fail|unmeasured:Not fully checked";
const MET: &str = "<span class=\"ok\">Met</span>";
const CELL_TYPES: [&str; 5] = ["hexahedra", "polyhedra", "prisms", "pyramids", "tetrahedra"];

fn lookup<'a>(table: &'a str, key: &str) -> Option<&'a str> {
    table.split('|').find_map(|kv| {
        kv.split_once(':')
            .filter(|(k, _)| *k == key)
            .map(|(_, v)| v)
    })
}

// =============================================================================================
// Python value semantics
// =============================================================================================

/// A number the recording writes as a one-key marker: `$num` (NaN, ±Infinity, -0) or `$int`.
fn marker(v: &Value) -> Option<(&str, &str)> {
    let (k, x) = v.as_object().filter(|o| o.len() == 1)?.iter().next()?;
    matches!(k.as_str(), "$num" | "$int").then_some((k.as_str(), x.as_str()?))
}

/// The dict a value is, if it is one.
fn dict(v: &Value) -> Option<&Map<String, Value>> {
    let o = v.as_object().filter(|_| marker(v).is_none())?;
    match o.get("$object") {
        Some(Value::Object(inner)) if o.len() == 1 => Some(inner),
        _ => Some(o),
    }
}

/// An `int` (its decimal digits) or a `float`; `bool` is neither here.
enum Num {
    Int(String),
    Float(f64),
}

fn pynum(v: &Value) -> Option<Num> {
    match (v, marker(v)) {
        (Value::Number(n), _) if n.is_f64() => n.as_f64().map(Num::Float),
        (Value::Number(n), _) => Some(Num::Int(n.to_string())),
        (_, Some(("$int", x))) => Some(Num::Int(x.into())),
        (_, Some((_, x))) => x.replace("Infinity", "inf").parse().ok().map(Num::Float),
        _ => None,
    }
}

/// `float(i)` for an int's digits: `OverflowError` past the float range.
fn int_to_float(digits: &str) -> R<f64> {
    let x: f64 = digits.parse().unwrap_or(f64::NAN);
    match x.is_finite() {
        true => Ok(x),
        false => Err("OverflowError: int too large to convert to float".into()),
    }
}

/// `isinstance(v, (int, float)) and not isinstance(v, bool)`, as a float.
fn real(v: &Value) -> R<Option<f64>> {
    match pynum(v) {
        Some(Num::Int(d)) => int_to_float(&d).map(Some),
        Some(Num::Float(x)) => Ok(Some(x)),
        None => Ok(None),
    }
}

/// `type(v).__name__`.
fn type_name(v: &Value) -> &'static str {
    match (v, pynum(v)) {
        (_, Some(Num::Int(_))) => "int",
        (_, Some(Num::Float(_))) => "float",
        (Value::Null, _) => "NoneType",
        (Value::Bool(_), _) => "bool",
        (Value::String(_), _) => "str",
        (Value::Array(_), _) => "list",
        _ => "dict",
    }
}

/// `bool(v)`.
fn truthy(v: &Value) -> bool {
    match (v, pynum(v)) {
        (_, Some(Num::Int(d))) => d.trim_start_matches('-') != "0",
        (_, Some(Num::Float(x))) => x != 0.0,
        (Value::Null, _) => false,
        (Value::Bool(b), _) => *b,
        (Value::String(s), _) => !s.is_empty(),
        (Value::Array(a), _) => !a.is_empty(),
        _ => dict(v).is_some_and(|o| !o.is_empty()),
    }
}

/// `a if c else b`.
fn pick<'a>(c: bool, a: &'a str, b: &'a str) -> &'a str {
    if c { a } else { b }
}

/// `s if c else ""`.
fn only(c: bool, s: String) -> String {
    if c { s } else { String::new() }
}

/// `_e(_num(v))`.
fn en(v: &Value) -> String {
    esc(&num(v))
}

/// `_m(_m(v).get(k1)).get(k2)...`, each step through `_m`.
fn at<'a>(v: &'a Value, path: &[&str]) -> &'a Value {
    path.iter().fold(m(v), |d, k| m(g(d, k)))
}

/// `a or b`.
fn or<'a>(a: &'a Value, b: &'a Value) -> &'a Value {
    if truthy(a) { a } else { b }
}

/// `_m(v)`: the dict, or `{}`.
fn m(v: &Value) -> &Value {
    if dict(v).is_some() { v } else { &EMPTY }
}

/// `_l(v)`: the list's items, or none.
fn l(v: &Value) -> &[Value] {
    v.as_array().map_or(&[], Vec::as_slice)
}

/// `d.get(k)` on a value `_m` made a dict.
fn g<'a>(d: &'a Value, k: &str) -> &'a Value {
    dict(d).and_then(|o| o.get(k)).unwrap_or(&NULL)
}

fn is_str(v: &Value, s: &str) -> bool {
    v.as_str() == Some(s)
}

/// `v is False`.
fn is_false(v: &Value) -> bool {
    *v == Value::Bool(false)
}

/// `str.isspace` for one character.
fn space(c: char) -> bool {
    c.is_whitespace() || ('\x1c'..='\x1f').contains(&c)
}

/// `s.strip()`.
fn strip(s: &str) -> &str {
    s.trim_matches(space)
}

/// Rust's `1.5e-7` written as Python writes it: `1.5e-07`.
fn exp_form(s: &str) -> String {
    let (m, e) = s.split_once('e').unwrap_or((s, "0"));
    let e: i32 = e.parse().unwrap_or(0);
    format!("{m}e{}{:02}", if e < 0 { '-' } else { '+' }, e.abs())
}

/// `repr(x)` for a float: shortest round-trip digits, fixed for an exponent in -4..16.
fn repr_float(x: f64) -> String {
    match x {
        _ if x.is_nan() => "nan".into(),
        _ if x.is_infinite() => (if x > 0.0 { "inf" } else { "-inf" }).into(),
        _ if x == 0.0 || (1e-4..1e16).contains(&x.abs()) => {
            // a tie between two shortest spellings rounds to even, as Python's does
            let d = format!("{x}").split_once('.').map_or(0, |(_, t)| t.len());
            let s = format!("{x:.d$}");
            if s.contains('.') { s } else { s + ".0" }
        }
        _ => exp_form(&format!("{x:e}")),
    }
}

/// `format(x, '.{p}g')`.
fn fmt_g(x: f64, p: usize) -> String {
    let trim = |s: &str| match s.contains('.') {
        true => s.trim_end_matches('0').trim_end_matches('.').to_string(),
        false => s.to_string(),
    };
    let sci = format!("{x:.*e}", p - 1);
    let (mant, e) = sci.split_once('e').unwrap_or((&sci, "0"));
    let exp: i32 = e.parse().unwrap_or(0);
    match x {
        _ if !x.is_finite() => repr_float(x),
        _ if exp >= -4 && exp < p as i32 => trim(&format!("{x:.*}", (p as i32 - 1 - exp) as usize)),
        _ => exp_form(&format!("{}e{exp}", trim(mant))),
    }
}

/// An integer's digits with `,` between thousands, as `format(i, ',')` writes them.
fn commas(digits: &str) -> String {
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

/// The categories `str.isprintable` refuses (space aside).
const HIDDEN: [G; 8] = [
    G::Control,
    G::Format,
    G::Surrogate,
    G::PrivateUse,
    G::Unassigned,
    G::LineSeparator,
    G::ParagraphSeparator,
    G::SpaceSeparator,
];

/// `repr(s)` for a `str`.
fn repr_str(s: &str) -> String {
    let q = ['\'', '"'][usize::from(s.contains('\'') && !s.contains('"'))];
    let mut o = String::from(q);
    for c in s.chars() {
        let n = c as u32;
        let shown = c.is_ascii_graphic() || c == ' ';
        let printable = shown || !c.is_ascii() && !HIDDEN.contains(&get_general_category(c));
        match c {
            '\\' | '\'' | '"' if c == q || c == '\\' => o.extend(['\\', c]),
            '\n' => o.push_str("\\n"),
            '\r' => o.push_str("\\r"),
            '\t' => o.push_str("\\t"),
            _ if printable => o.push(c),
            _ if n < 0x100 => o.push_str(&format!("\\x{n:02x}")),
            _ if n < 0x10000 => o.push_str(&format!("\\u{n:04x}")),
            _ => o.push_str(&format!("\\U{n:08x}")),
        }
    }
    o.push(q);
    o
}

/// `repr(v)`.
fn repr(v: &Value) -> String {
    let join = |items: Vec<String>| items.join(", ");
    match (v, pynum(v)) {
        (_, Some(Num::Int(d))) => d,
        (_, Some(Num::Float(x))) => repr_float(x),
        (Value::Null, _) => "None".into(),
        (Value::Bool(b), _) => (if *b { "True" } else { "False" }).into(),
        (Value::String(s), _) => repr_str(s),
        (Value::Array(a), _) => format!("[{}]", join(a.iter().map(repr).collect())),
        _ => {
            let kv = |(k, v): (&String, &Value)| format!("{}: {}", repr_str(k), repr(v));
            format!(
                "{{{}}}",
                join(dict(v).into_iter().flatten().map(kv).collect())
            )
        }
    }
}

/// `str(v)`.
fn to_str(v: &Value) -> String {
    v.as_str().map_or_else(|| repr(v), str::to_string)
}

/// `_e(v)`: `html.escape(str(v), quote=True)`.
fn e(v: &Value) -> String {
    esc(&to_str(v))
}

fn esc(s: &str) -> String {
    s.replace('&', "&amp;")
        .replace('<', "&lt;")
        .replace('>', "&gt;")
        .replace('"', "&quot;")
        .replace('\'', "&#x27;")
}

/// The title case of a first letter where it is not its upper case (Unicode 15, as CPython 3.12).
fn title(c: char) -> String {
    const SPECIAL: &str = "ßSs ﬀFf ﬁFi ﬂFl ﬃFfi ﬄFfl ﬅSt ﬆSt ﬓՄն ﬔՄե ﬕՄի ﬖՎն ﬗՄխ \u{587}Եւ ᾲᾺ\u{345} ᾴΆ\u{345} \
                           ᾷ\u{391}\u{342}\u{345} ῂῊ\u{345} ῄΉ\u{345} ῇ\u{397}\u{342}\u{345} ῲῺ\u{345} ῴΏ\u{345} ῷ\u{3a9}\u{342}\u{345} ᾳᾼ ῃῌ ῳῼ";
    let special = SPECIAL
        .split(' ')
        .find(|t| t.starts_with(c))
        .map(|t| t[c.len_utf8()..].to_string());
    let n = c as u32;
    match n {
        0x1C4..=0x1CC => {
            char::from_u32(n - (n - 0x1C4) % 3 + 1).map_or(String::new(), String::from)
        }
        0x1F1..=0x1F3 => "ǲ".into(),
        0x10D0..=0x10FA | 0x10FD..=0x10FF | 0x1FBC | 0x1FCC | 0x1FFC => c.into(),
        0x1F80..=0x1FAF => char::from_u32(n | 8).map_or(String::new(), String::from),
        _ => special.unwrap_or_else(|| old(c, c.to_uppercase().collect())),
    }
}

/// `s.capitalize()`: the first character in title case, the rest in lower case (final sigma
/// judged on the whole string).
fn capitalize(s: &str) -> String {
    // a character Unicode 15 leaves unassigned is neither cased nor case-ignorable there, as U+0378
    let sub = |c: char| if new(c) { '\u{378}' } else { c };
    let (lower, mut chars) = (
        s.chars().map(sub).collect::<String>().to_lowercase(),
        s.chars(),
    );
    let Some(first) = chars.next() else {
        return String::new();
    };
    // `σ` and `ς` are both two bytes, so where each character's lower case starts does not
    // depend on the final-sigma context
    let len = |c: char| sub(c).to_lowercase().map(char::len_utf8).sum::<usize>();
    let (mut at, mut out) = (len(first), title(first));
    for c in chars {
        out += &old(c, lower[at..at + len(c)].to_string());
        at += len(c);
    }
    out
}

/// A character Unicode 15 (CPython 3.12) leaves unassigned.
fn new(c: char) -> bool {
    get_general_category(c) == G::Unassigned
}

/// A case mapping as Unicode 15 (CPython 3.12) has it: a character Unicode 15 leaves unassigned,
/// or a newer mapping onto one, keeps the character as it is.
fn old(c: char, mapped: String) -> String {
    if new(c) || mapped.chars().any(new) {
        c.into()
    } else {
        mapped
    }
}

/// `s[:1].upper() + s[1:]`.
fn upper_first(s: &str) -> String {
    let mut c = s.chars();
    c.next().map_or(String::new(), |f| {
        old(f, f.to_uppercase().collect()) + c.as_str()
    })
}

/// A string with Python's Unicode digits and spaces made ASCII, as `float()` and `int()` read it.
fn ascii_digits(s: &str) -> String {
    let digit = |c: char| {
        let nd = |c: char| get_general_category(c) == G::DecimalNumber;
        let mut zero = c as u32;
        while char::from_u32(zero - 1).is_some_and(nd) {
            zero -= 1;
        }
        char::from_digit((c as u32 - zero) % 10, 10).unwrap_or(c)
    };
    let map = |c: char| match c {
        _ if c.is_whitespace() && !c.is_ascii() => ' ',
        _ if !c.is_ascii() && get_general_category(c) == G::DecimalNumber => digit(c),
        _ => c,
    };
    let t: String = s.chars().map(map).collect();
    t.trim_matches([' ', '\t', '\n', '\x0b', '\x0c', '\r'])
        .to_string()
}

/// `_` between digits dropped; `None` where an underscore is not between two digits.
fn underscores(s: &str) -> Option<String> {
    let b = s.as_bytes();
    let ok = (0..b.len()).all(|i| {
        b[i] != b'_'
            || i > 0 && i + 1 < b.len() && b[i - 1].is_ascii_digit() && b[i + 1].is_ascii_digit()
    });
    ok.then(|| s.replace('_', ""))
}

/// `float(v)`.
fn float(v: &Value) -> R<f64> {
    match (v, pynum(v)) {
        (_, Some(Num::Int(d))) => int_to_float(&d),
        (_, Some(Num::Float(x))) => Ok(x),
        (Value::Bool(b), _) => Ok(f64::from(u8::from(*b))),
        (Value::String(s), _) => {
            let t = ascii_digits(s);
            let parsed = underscores(&t).filter(|t| t.is_ascii()).and_then(|t| {
                let word = t.trim_start_matches(['+', '-']).to_ascii_lowercase();
                let named = matches!(word.as_str(), "inf" | "infinity" | "nan");
                let plain =
                    !word.is_empty() && word.bytes().all(|b| b"0123456789.e+-".contains(&b));
                (named || plain).then(|| t.parse::<f64>().ok()).flatten()
            });
            parsed.ok_or_else(|| {
                format!(
                    "ValueError: could not convert string to float: {}",
                    repr_str(s)
                )
            })
        }
        _ => Err(format!(
            "TypeError: float() argument must be a string or a real number, not '{}'",
            type_name(v)
        )),
    }
}

/// `int(v)`, as its decimal digits.
fn int(v: &Value) -> R<String> {
    match (v, pynum(v)) {
        (_, Some(Num::Int(d))) => Ok(d),
        (_, Some(Num::Float(x))) if x.is_nan() => {
            Err("ValueError: cannot convert float NaN to integer".into())
        }
        (_, Some(Num::Float(x))) if x.is_infinite() => {
            Err("OverflowError: cannot convert float infinity to integer".into())
        }
        (_, Some(Num::Float(x))) => Ok(format!("{:.0}", x.trunc() + 0.0)),
        (Value::Bool(b), _) => Ok(u8::from(*b).to_string()),
        (Value::String(s), _) => {
            let t = ascii_digits(s);
            let body = underscores(&t).filter(|d| {
                let d = d.strip_prefix(['+', '-']).unwrap_or(d);
                !d.is_empty() && d.bytes().all(|b| b.is_ascii_digit())
            });
            let err = || {
                format!(
                    "ValueError: invalid literal for int() with base 10: {}",
                    repr_str(s).chars().take(200).collect::<String>()
                )
            };
            let body = body.ok_or_else(err)?;
            let (neg, d) = body
                .strip_prefix('-')
                .map_or((false, body.trim_start_matches('+')), |d| (true, d));
            if d.len() > 4300 {
                Err(format!(
                    "ValueError: Exceeds the limit (4300 digits) for integer string conversion: value has {} digits; use sys.set_int_max_str_digits() to increase the limit",
                    d.len()
                ))?;
            }
            let d = d.trim_start_matches('0');
            let d = if d.is_empty() { "0" } else { d };
            Ok(format!("{}{d}", pick(neg && d != "0", "-", "")))
        }
        _ => Err(format!(
            "TypeError: int() argument must be a string, a bytes-like object or a real number, not '{}'",
            type_name(v)
        )),
    }
}

/// `round(x, nd)` for a float: the correctly rounded decimal, halves to even.
fn round_to(x: f64, nd: usize) -> f64 {
    if !x.is_finite() {
        return x;
    }
    format!("{x:.nd$}").parse().unwrap_or(x)
}

// =============================================================================================
// The report's pieces
// =============================================================================================

/// `_num(v)`: counts with separators, measures to 3 significant figures.
fn num(v: &Value) -> String {
    match (v, pynum(v)) {
        (_, Some(Num::Int(d))) => commas(&d),
        (_, Some(Num::Float(x))) => num_f(x),
        (Value::Null | Value::Bool(_), _) => "not measured".into(),
        _ if is_str(v, "") => "not measured".into(),
        _ => to_str(v),
    }
}

/// `_num(x)` for a float.
fn num_f(x: f64) -> String {
    match x {
        _ if !x.is_finite() => "not measured".into(),
        _ if x.abs() >= 1e5 => commas(&format!("{x:.0}")),
        _ => fmt_g(x, 3),
    }
}

fn limit_words(op: &Value, limit: &Value) -> String {
    if is_str(op, "empty") {
        return "none".into();
    }
    if let Value::Array(items) = limit {
        let joined: Vec<String> = items.iter().map(to_str).collect();
        return if joined.is_empty() {
            "-".into()
        } else {
            joined.join(", ")
        };
    }
    let op = to_str(op);
    strip(&format!(
        "{} {}",
        lookup(OP, &op).unwrap_or(&op),
        num(limit)
    ))
    .into()
}

/// `_ok(v)`: `{True: .., False: ..}.get(v, ..)`, where `1` and `1.0` are `True`.
fn ok(v: &Value) -> R<String> {
    let key = match (v, pynum(v)) {
        (Value::Array(_), _) => return Err("TypeError: unhashable type: 'list'".into()),
        (_, None) if dict(v).is_some() => return Err("TypeError: unhashable type: 'dict'".into()),
        (Value::Bool(b), _) => Some(*b),
        (_, Some(Num::Int(d))) => [("0", false), ("1", true)]
            .iter()
            .find(|x| x.0 == d)
            .map(|x| x.1),
        (_, Some(Num::Float(x))) => [(0.0, false), (1.0, true)]
            .iter()
            .find(|y| y.0 == x)
            .map(|y| y.1),
        _ => None,
    };
    Ok(match key {
        Some(true) => MET,
        Some(false) => "<span class=\"no\">Not met</span>",
        None => "<span class=\"na\">Not measured</span>",
    }
    .into())
}

/// `_internal(text)`: a code path or a rule file.
fn internal(text: &Value) -> bool {
    let t = to_str(or(text, &Value::String(String::new())));
    [".py", "RULES.md", "engines/", "cad/"]
        .iter()
        .any(|x| t.contains(x))
}

fn table(head: &[&str], rows: &[Vec<String>], cls: &str) -> String {
    let th = each(head, |h| format!("<th>{}</th>", esc(h)));
    let body = each(rows, |r| {
        format!("<tr>{}</tr>", each(r, |c| format!("<td>{c}</td>")))
    });
    let table =
        format!("<table class=\"{cls}\"><thead><tr>{th}</tr></thead><tbody>{body}</tbody></table>");
    only(!rows.is_empty(), table)
}

/// `"".join(f(x) for x in xs)`.
fn each<T>(xs: &[T], f: impl Fn(&T) -> String) -> String {
    xs.iter().map(f).collect()
}

fn section(title: &str, body: &str, sid: &str) -> String {
    let title = esc(title);
    only(
        !body.is_empty(),
        format!("<section id=\"{sid}\"><h2>{title}</h2>{body}</section>"),
    )
}

fn list<'a>(items: impl IntoIterator<Item = &'a Value>) -> String {
    let empty = Value::String(String::new());
    let items: Vec<&Value> = items
        .into_iter()
        .filter(|i| !strip(&to_str(or(i, &empty))).is_empty())
        .collect();
    only(
        !items.is_empty(),
        format!(
            "<ul>{}</ul>",
            each(&items, |i| format!("<li>{}</li>", e(i)))
        ),
    )
}

/// `_e(d.get(k) or "")`.
fn eo(d: &Value, k: &str) -> String {
    e_or(g(d, k))
}

/// `_e(_num(d.get(k)))`.
fn ne(d: &Value, k: &str) -> String {
    en(g(d, k))
}

/// `x or ""`, escaped.
fn e_or(v: &Value) -> String {
    if truthy(v) { e(v) } else { String::new() }
}

/// `_e(r.get("label") or r.get("key"))`.
fn label(r: &Value) -> String {
    e(or(g(r, "label"), g(r, "key")))
}

/// `str(v or "")`.
fn str_or(v: &Value) -> String {
    if truthy(v) { to_str(v) } else { String::new() }
}

fn verdict(payload: &Value) -> (String, String) {
    let fea = at(payload, &["surface", "fea"]);
    if truthy(fea) {
        let outcome = str_or(g(m(g(fea, "check")), "outcome"));
        let said = lookup(OUTCOME, &outcome).unwrap_or("Checked").to_string();
        return (
            pick(outcome.is_empty(), "unmeasured", &outcome).into(),
            said,
        );
    }
    let q = m(g(payload, "quality"));
    let rows: Vec<&Value> = l(g(q, "criteria")).iter().map(m).collect();
    let failed = |r: &&Value| is_false(g(r, "passed"));
    let (cls, said) = if is_false(g(q, "production_grade"))
        || rows.iter().any(|r| truthy(g(r, "gating")) && failed(r))
    {
        ("fail", "Failed")
    } else if rows.iter().any(failed) {
        ("concerns", "Passed with notes")
    } else if !rows.is_empty() {
        ("pass", "Passed")
    } else {
        ("unmeasured", "Checked")
    };
    (cls.into(), said.into())
}

/// `contracts.narration.wall_across`: the thinnest wall in elements across it, two figures.
fn wall_across(tw: &Value) -> R<String> {
    let x = float(tw)?;
    let n = fmt_g(
        round_to(
            x,
            [2, 1, 0][usize::from(x.abs() >= 1.0) + usize::from(x.abs() >= 10.0)],
        ),
        6,
    );
    Ok(format!("{n} element{} across", pick(n == "1", "", "s")))
}

fn key_numbers(payload: &Value) -> R<Vec<(String, String)>> {
    let surface = m(g(payload, "surface"));
    let (fea, q, sq) = (
        m(g(surface, "fea")),
        m(g(payload, "quality")),
        m(g(surface, "quality")),
    );
    let mut out: Vec<(String, String)> = Vec::new();
    let firsts = [
        g(fea, "elements"),
        g(q, "cell_count"),
        g(surface, "cell_count"),
        g(sq, "cells"),
    ];
    if let Some(cells) = firsts.into_iter().find(|v| truthy(v)) {
        out.push((
            pick(truthy(fea), "Elements", "Cells").into(),
            commas(&int(cells)?),
        ));
    }
    if !truthy(fea) {
        let (non_ortho, skew) = (g(sq, "max_non_ortho"), g(sq, "max_skewness"));
        if !non_ortho.is_null() {
            out.push((
                "Worst non-orthogonality".into(),
                format!("{}°", num(non_ortho)),
            ));
        }
        if !skew.is_null() {
            out.push(("Worst skewness".into(), num(skew)));
        }
        return Ok(out);
    }
    let mut rows = l(g(m(g(fea, "check")), "rows")).iter().map(m);
    let sj = rows.rfind(|r| to_str(g(r, "key")) == "fea_min_scaled_jacobian");
    if let Some(sj) = sj.filter(|sj| !g(sj, "measured").is_null()) {
        let needs = limit_words(g(sj, "op"), g(sj, "limit"));
        out.push((
            "Worst scaled Jacobian".into(),
            format!("{} (needs {needs})", num(g(sj, "measured"))),
        ));
    }
    let tw = m(g(fea, "through_wall"));
    if truthy(tw) {
        let need = fmt_g(float(or(g(tw, "needed"), &Value::from(2)))?, 3);
        let (held, low, short) = (m(g(tw, "held")), g(tw, "min"), g(tw, "short"));
        let words = if truthy(g(tw, "ok")) && low.is_null() {
            format!("every wall at least {need} elements across")
        } else if truthy(g(tw, "ok")) {
            let across = wall_across(low)?;
            let size = g(held, "size_mm");
            let at = if truthy(size) {
                format!(", held at the {} mm you asked", fmt_g(float(size)?, 3))
            } else {
                String::new()
            };
            format!("thinnest wall {across}{at}")
        } else if truthy(short) {
            format!("{} wall(s) under {need} elements across", l(short).len())
        } else if !low.is_null() {
            format!("thinnest wall {}, {need} planned", wall_across(low)?)
        } else {
            "not measured".into()
        };
        out.push(("Walls".into(), words));
    }
    Ok(out)
}

/// `_units`: the FEA block's own sentence, else `contracts.mesh_units.export_units_words()`.
fn units(payload: &Value) -> String {
    let fea = at(payload, &["surface", "fea"]);
    let words = str_or(g(m(g(fea, "units")), "words"));
    if !words.is_empty() {
        return words;
    }
    "Lengths in the delivered files are in metres (converted from your part's own unit). Places and \
     sizes shown on the check and in the result's notes stay in millimetres, as measured on your part. \
     Use consistent units for loads and materials in your solver (for example N, m, Pa)."
        .into()
}

fn fea_limits(fea: &Value) -> R<String> {
    let mut rows = Vec::new();
    for r in l(g(m(g(fea, "check")), "rows")).iter().map(m) {
        if g(r, "measured").is_array() {
            continue;
        }
        if truthy(g(r, "told")) {
            let nearest = pick(is_str(g(r, "told"), "nearest"), "Nearest there is", "");
            let status = str_or(or(g(r, "status"), &Value::from(nearest)));
            let result = match status == "Met" {
                true => MET.to_string(),
                false => format!("<span class=\"na\">{}</span>", esc(&status)),
            };
            rows.push(vec![
                label(r),
                esc(&str_or(g(r, "shown"))),
                "as asked".into(),
                result,
            ]);
            continue;
        }
        let limit = limit_words(g(r, "op"), g(r, "limit"));
        rows.push(vec![
            label(r),
            ne(r, "measured"),
            esc(&limit),
            ok(g(r, "ok"))?,
        ]);
    }
    let note = g(m(g(fea, "check")), "solvers");
    let hint = only(truthy(note), format!("<p class=\"hint\">{}</p>", e(note)));
    Ok(table(&["Check", "Measured", "Limit", "Result"], &rows, "limits") + &hint)
}

/// `engines.mesh_requirements.told_status(r)[1]`: how a row told, not judged, stands.
fn told_status(r: &Value) -> R<String> {
    let has = |k: &str| truthy(g(r, k));
    let built = |r: &Value| match pynum(g(r, "measured")) {
        Some(Num::Int(d)) => int_to_float(&d).map(|_| ()),
        _ => Ok(()),
    };
    let status = if has("aim") && has("target") {
        let said = str_or(g(r, "aim_status"));
        return Ok(pick(said.is_empty(), "Nearly all", &said).into());
    } else if has("aim_not_reached") {
        float(or(g(r, "outside_pct"), &Value::from(0.0)))?;
        "Aim not reached"
    } else if has("target") {
        float(or(g(r, "outside_pct"), &Value::from(0.0)))?;
        match (has("outside"), has("flexible")) {
            (false, _) => "Met",
            (true, true) => "Flexible",
            (true, false) => "Target, not met",
        }
    } else if has("finer_than_asked") {
        built(r)?;
        "Finer than asked"
    } else if has("nearest") {
        "Nearest there is"
    } else if has("already_finer") {
        built(r)?;
        "Already finer - nothing changed"
    } else if is_false(g(r, "applied")) {
        "Not applied"
    } else {
        pick(has("differently"), "Met differently", "Applied (a setting)")
    };
    Ok(status.into())
}

fn asked_rows(payload: &Value) -> R<Vec<Vec<String>>> {
    let mut out = Vec::new();
    for r in l(g(m(g(payload, "asked")), "rows")).iter().map(m) {
        let asked = str_or(g(r, "asked"));
        let from = g(r, "from");
        let came = only(
            truthy(from) && !is_str(from, "stage"),
            format!(" (from your {})", to_str(from)),
        );
        let met = g(r, "met");
        let is_bool = matches!(pynum(met), Some(Num::Int(d)) if d == "0" || d == "1")
            || matches!(pynum(met), Some(Num::Float(x)) if x == 0.0 || x == 1.0)
            || met.is_boolean();
        let result = if is_bool {
            ok(met)?
        } else if !is_false(g(r, "applied")) && truthy(g(r, "layer_cells")) {
            "<span class=\"na\">Told: prism layers</span>".into()
        } else {
            let status = told_status(r)?;
            match status.as_str() {
                "Met" => MET.to_string(),
                _ if status.starts_with("Applied") => {
                    "<span class=\"na\">Set as asked</span>".into()
                }
                _ => format!("<span class=\"na\">{}</span>", esc(&status)),
            }
        };
        let said = format!("You asked: {}{came}", upper_first(&asked));
        out.push(vec![
            esc(&said),
            eo(r, "delivered"),
            esc("as asked"),
            result,
        ]);
    }
    Ok(out)
}

fn cfd_limits(payload: &Value) -> R<String> {
    let q = m(g(payload, "quality"));
    let mut rows = Vec::new();
    for r in l(g(q, "criteria")).iter().map(m) {
        let gating = pick(
            truthy(g(r, "gating")),
            " <small>(decides the run)</small>",
            "",
        );
        let result = ok(g(r, "passed"))? + gating;
        rows.push(vec![label(r), ne(r, "measured"), eo(r, "ok_when"), result]);
    }
    rows.extend(asked_rows(payload)?);
    let surface = m(g(payload, "surface"));
    let sq = m(g(surface, "quality"));
    let cells = g(sq, "cells");
    let value = |k: &str, v: &Value| -> R<String> {
        let positive = match pynum(cells) {
            Some(Num::Int(d)) => !d.starts_with('-') && d != "0",
            Some(Num::Float(x)) => x > 0.0,
            None => false,
        };
        if !CELL_TYPES.contains(&k) || pynum(v).is_none() || !positive {
            return Ok(num(v));
        }
        let pct = 100.0 * real(v)?.unwrap_or(f64::NAN) / real(cells)?.unwrap_or(f64::NAN);
        let share = match pct {
            _ if 0.0 < pct && pct < 1.0 => "<1".into(),
            _ if pct.is_nan() => {
                return Err("ValueError: cannot convert float NaN to integer".into());
            }
            _ if pct.is_infinite() => {
                return Err("OverflowError: cannot convert float infinity to integer".into());
            }
            _ => format!("{:.0}", pct.round_ties_even() + 0.0),
        };
        Ok(format!("{} ({share}%)", num(v)))
    };
    let mut figures = Vec::new();
    for (k, v) in dict(sq).into_iter().flatten() {
        if !v.is_array() && dict(v).is_none() {
            figures.push(vec![
                esc(&capitalize(&k.replace('_', " "))),
                esc(&value(k, v)?),
            ]);
        }
    }
    let ar = g(
        at(surface, &["quality_fields", "metrics", "aspect_ratio"]),
        "max",
    );
    if dict(sq).is_some_and(|d| !d.contains_key("max_aspect_ratio"))
        && let Some(x) = real(ar)?
    {
        figures.push(vec!["Max aspect ratio".into(), esc(&num_f(x))]);
    }
    let figures = table(&["Mesh figure", "Value"], &figures, "figures");
    Ok(table(&["Check", "Measured", "Limit", "Result"], &rows, "limits") + &figures)
}

/// `_wrap`'s `mm(v)`: metres as millimetres to 3 figures.
fn mm(v: &Value) -> R<String> {
    Ok(match pynum(v) {
        None => "not measured".into(),
        Some(Num::Int(d)) => format!("{} mm", fmt_g(int_to_float(&format!("{d}000"))?, 3)),
        Some(Num::Float(x)) => format!("{} mm", fmt_g(x * 1000.0, 3)),
    })
}

fn wrap(payload: &Value) -> R<String> {
    let w = m(g(payload, "wrap"));
    if !truthy(w) {
        return Ok(String::new());
    }
    let measures = "Wrap distance (gaps up to twice this are closed)=distance_m|Grid cube=cube_m|\
        Largest distance from your CAD, where the wrap lies on it=max_on_cad_m|\
        95th percentile distance, where the wrap lies on it=p95_on_cad_m|\
        Largest distance from your CAD, anywhere=max_m|95th percentile distance, anywhere=p95_m|\
        Bridged spots=bridged_spots|Largest distance of the wetted CAD from the wrap=cad_to_skin_max_m|\
        CAD faces the flow cannot reach (left out)=dry_faces";
    let mut rows = Vec::new();
    for (words, k) in measures.split('|').filter_map(|m| m.split_once('=')) {
        let v = g(w, k);
        let shown = if matches!(k, "bridged_spots" | "dry_faces") {
            num(v)
        } else {
            mm(v)?
        };
        rows.push(vec![words.into(), esc(&shown)]);
    }
    let mut spots = Vec::new();
    for s in l(g(w, "spots")).iter().map(m) {
        let mut at = Vec::new();
        for c in l(g(s, "centre_m")) {
            at.push(fmt_g(float(c)? * 1000.0, 4));
        }
        let area = float(or(g(s, "area_m2"), &Value::from(0.0)))? * 1e6;
        let area = format!("{} mm²", fmt_g(area, 3));
        spots.push(vec![
            esc(&at.join(", ")),
            eo(s, "patch"),
            esc(&mm(g(s, "max_m"))?),
            esc(&area),
        ]);
    }
    let words = g(w, "words");
    let lead = only(
        truthy(words),
        format!("<p>{}.</p>", esc(&capitalize(&str_or(words)))),
    );
    let head = ["Bridged at (x, y, z) mm", "Named", "Up to", "Area"];
    Ok(lead + &table(&["Measure", "Value"], &rows, "figures") + &table(&head, &spots, "limits"))
}

fn places(fea: &Value) -> String {
    let mut out = String::new();
    for r in l(g(m(g(fea, "check")), "rows")).iter().map(m) {
        let places = l(g(r, "measured"));
        if !places.is_empty() {
            let items = each(places, |p| format!("<li>{}</li>", e(p)));
            out += &format!(
                "<div class=\"place\"><h3>{}</h3><ol class=\"coords\">{items}</ol></div>",
                label(r)
            );
        }
    }
    out
}

fn through_wall(fea: &Value) -> String {
    let tw = m(g(fea, "through_wall"));
    if !truthy(tw) {
        return String::new();
    }
    let short: Vec<Vec<String>> = l(g(tw, "short"))
        .iter()
        .map(m)
        .map(|s| vec![e(g(s, "face")), ne(s, "thickness_mm"), ne(s, "elements")])
        .collect();
    format!("<p>{}</p>", eo(tw, "words"))
        + &table(&["Face", "Wall (mm)", "Elements through it"], &short, "")
}

fn hot_spots(fea: &Value) -> R<String> {
    let spots: Vec<&Value> = l(g(fea, "hot_spots")).iter().map(m).collect();
    if spots.is_empty() {
        return Ok(String::new());
    }
    let mut kinds: Vec<(String, usize)> = Vec::new();
    for h in &spots {
        let k = str_or(or(
            or(g(h, "shape"), g(h, "type")),
            &Value::from("hot spot"),
        ));
        match kinds.iter_mut().find(|(x, _)| *x == k) {
            Some((_, n)) => *n += 1,
            None => kinds.push((k, 1)),
        }
    }
    kinds.sort_by(|a, b| b.1.cmp(&a.1).then_with(|| a.0.cmp(&b.0)));
    let kinds: Vec<Vec<String>> = kinds
        .iter()
        .map(|(k, n)| vec![esc(&capitalize(k)), esc(&commas(&n.to_string()))])
        .collect();
    let summary = table(&["Kind", "Count"], &kinds, "kinds");
    let mut rows = Vec::new();
    for h in &spots {
        let p = l(g(h, "at_m"));
        let at = if p.len() == 3 && p.iter().all(|v| v.is_boolean() || pynum(v).is_some()) {
            let mut xs = Vec::new();
            for v in p {
                xs.push(fmt_g(float(v)? * 1000.0, 4));
            }
            format!("({}) mm", xs.join(", "))
        } else {
            "-".into()
        };
        let faces: Vec<String> = l(g(h, "faces")).iter().map(to_str).collect();
        let short = pick(
            truthy(g(h, "short")),
            "<span class=\"no\">short of its rule</span>",
            "",
        );
        let capped = pick(truthy(g(h, "capped")), " capped", "");
        let what = or(g(h, "words"), g(h, "shape"));
        rows.push(vec![
            eo(h, "id"),
            e_or(what),
            esc(&faces.join(", ")),
            esc(&at),
            format!("{short}{capped}"),
        ]);
    }
    Ok(summary + &table(&["Spot", "What", "Faces", "Where", "Note"], &rows, "spots"))
}

fn solvers(fea: &Value) -> String {
    let mut out = String::new();
    for sv in l(g(fea, "solvers")).iter().map(m) {
        let mut rows = Vec::new();
        for r in l(g(sv, "rows")).iter().map(m) {
            let side = pick(str_or(g(r, "op")) == "<=", "over", "under");
            let bound = |k: &str| match g(r, k).is_null() {
                true => "-".into(),
                false => esc(&format!("{side} {}", num(g(r, k)))),
            };
            let status = to_str(g(r, "status"));
            let said =
                lookup(SOLVER_OUT, &status).map_or_else(|| str_or(g(r, "status")), str::to_string);
            let basis = only(!internal(g(r, "source")), eo(r, "source"));
            rows.push(vec![
                label(r),
                ne(r, "measured"),
                bound("warn"),
                bound("error"),
                esc(&said),
                basis,
            ]);
        }
        let ready = pick(
            is_false(g(sv, "file_ready")),
            " · the file is not available",
            "",
        );
        let outcome = lookup(SOLVER_OUT, &to_str(g(sv, "outcome"))).unwrap_or("");
        out += &format!(
            "<div class=\"solver\"><h3>{} <span class=\"tag {}\">{}</span></h3>\
             <p class=\"hint\">{} · {}{ready} · {}</p><p>{}</p>",
            e(g(sv, "label")),
            eo(sv, "outcome"),
            esc(outcome),
            eo(sv, "file"),
            eo(sv, "element"),
            eo(sv, "tested_words"),
            eo(sv, "words"),
        );
        let head = ["Check", "Measured", "Warns", "Fails", "Result", "Basis"];
        out += &(table(&head, &rows, "") + "</div>");
    }
    out
}

/// Rows of a list of dicts, each cell made by `cell` from the row.
fn rows_of(v: &Value, cell: impl Fn(&Value) -> Vec<String>) -> Vec<Vec<String>> {
    l(v).iter().map(m).map(cell).collect()
}

fn joints(fea: &Value) -> String {
    let a = m(g(fea, "assembly"));
    if !truthy(a) {
        return String::new();
    }
    let mut out = format!("<p>{}</p>", eo(a, "words"));
    let opened: Vec<&Value> = l(g(a, "open_bonded")).iter().map(m).collect();
    if !opened.is_empty() {
        let head = match opened.len() {
            1 => "A bonded pair is open".to_string(),
            n => format!("{n} bonded pairs are open"),
        };
        let words = list(opened.iter().map(|o| g(o, "words")));
        out += &format!(
            "<div class=\"alert\"><b>{}</b>: the solver will not join these faces.{words}</div>",
            esc(&head)
        );
    }
    let pairs = rows_of(g(a, "pairs"), |c| {
        let parts: Vec<String> = l(g(c, "parts")).iter().map(to_str).collect();
        let by = pick(
            is_str(g(c, "source"), "user"),
            "you, on the stage",
            "Hexera",
        );
        let kind = esc(&str_or(g(c, "kind")));
        vec![
            esc(&parts.join(" and ")),
            esc(&capitalize(&str_or(g(c, "type")))),
            kind,
            esc(by),
            eo(c, "words"),
        ]
    });
    let head = ["Parts", "Joined as", "How they meet", "Set by", "In words"];
    out += &table(&head, &pairs, "pairs");
    let joints = rows_of(g(a, "joints"), |j| {
        vec![eo(j, "name"), esc(&str_or(g(j, "kind"))), eo(j, "words")]
    });
    if !joints.is_empty() {
        out += "<h3>Joints in the solver files</h3>";
        out += &table(&["Name", "Kind", "What it ties"], &joints, "");
    }
    let parts = rows_of(g(a, "parts"), |p| {
        vec![eo(p, "id"), eo(p, "name"), ne(p, "elements")]
    });
    if !parts.is_empty() {
        out += "<h3>Parts</h3>";
        out += &table(&["Part", "Name", "Elements"], &parts, "");
    }
    out + &list(l(g(a, "notes")))
}

fn faces(fea: &Value) -> String {
    let mut out = String::new();
    if truthy(g(fea, "faces_short")) {
        out += &format!("<p>{}</p>", e(g(fea, "faces_short")));
    }
    let skins = rows_of(g(fea, "skins_left_out"), |s| {
        vec![eo(s, "face"), eo(s, "on"), eo(s, "words")]
    });
    if !skins.is_empty() {
        out += "<h3>Skins of no thickness, left out</h3>";
        out += &table(&["Face", "Lies on", "Why"], &skins, "");
    }
    let merged = rows_of(g(fea, "merged_faces"), |m| {
        vec![eo(m, "face"), eo(m, "into"), ne(m, "width_mm")]
    });
    if !merged.is_empty() {
        out += "<h3>Tiny faces meshed with a neighbour</h3>";
        out += &table(&["Face", "Meshed as part of", "Width (mm)"], &merged, "");
    }
    let named = rows_of(g(fea, "faces"), |f| {
        vec![
            eo(f, "name"),
            eo(f, "cad_name"),
            eo(f, "kind"),
            ne(f, "area_mm2"),
        ]
    });
    if !named.is_empty() {
        out += "<h3>Named faces</h3>";
        out += &table(&["Face", "CAD name", "Kind", "Area (mm²)"], &named, "");
    }
    out
}

fn times(fea: &Value) -> String {
    let rows: Vec<Vec<String>> = l(g(m(g(fea, "times")), "rows"))
        .iter()
        .filter(|r| l(r).len() == 2)
        .map(|r| l(r).iter().map(e).collect())
        .collect();
    table(&["Step", "Time"], &rows, "times")
}

fn download(fea: &Value) -> String {
    let dl = m(g(fea, "download"));
    let rows = rows_of(g(dl, "contains"), |c| vec![eo(c, "file"), eo(c, "words")]);
    let later = only(
        truthy(g(dl, "later")),
        format!("<p class=\"hint\">{}</p>", e(g(dl, "later"))),
    );
    table(&["File", "What it is"], &rows, "") + &later
}

const CSS: &str = r#"
:root{--ink:#1d1b18;--muted:#5d5a54;--faint:#8a867e;--line:#e3e0d8;--soft:#f6f5f1;--ok:#24804f;--warn:#9a6a12;--no:#b3261e;--accent:#e8611a}
*{box-sizing:border-box}
body{margin:0;background:#fff;color:var(--ink);font:13px/1.5 -apple-system,"Segoe UI",Roboto,"Helvetica Neue",Arial,sans-serif}
main{max-width:900px;margin:0 auto;padding:32px 28px 48px}
header{border-bottom:2px solid var(--accent);padding-bottom:14px;margin-bottom:8px}
.brand{font:600 11px/1 inherit;letter-spacing:.14em;color:var(--muted);text-transform:uppercase}
h1{font-size:22px;margin:8px 0 4px;font-weight:600}
.verdict{font-size:15px;font-weight:600;margin:6px 0 0}
.verdict.pass{color:var(--ok)}.verdict.concerns,.verdict.unmeasured{color:var(--warn)}.verdict.fail{color:var(--no)}
dl.keys{display:flex;flex-wrap:wrap;gap:0;margin:14px 0 0}
dl.keys div{padding:0 18px 0 0;margin:0 18px 6px 0;border-right:1px solid var(--line)}
dl.keys div:last-child{border:0}
dl.keys dt{font-size:11px;color:var(--faint)}dl.keys dd{margin:0;font-size:15px;font-weight:600}
nav{margin:14px 0 0;font-size:12px;color:var(--muted)}nav a{color:var(--muted);margin-right:12px}
section{margin-top:26px}
h2{font-size:15px;margin:0 0 8px;padding-bottom:4px;border-bottom:1px solid var(--line)}
h3{font-size:13px;margin:14px 0 6px}
table{width:100%;border-collapse:collapse;margin:6px 0 10px;font-size:12px}
th{text-align:left;font-weight:600;color:var(--muted);border-bottom:1px solid var(--line);padding:5px 8px 5px 0}
td{border-bottom:1px solid var(--line);padding:5px 8px 5px 0;vertical-align:top;font-variant-numeric:tabular-nums}
tr{break-inside:avoid;page-break-inside:avoid}
ul,ol{margin:4px 0 10px;padding-left:20px}li{margin:2px 0}
ol.coords{columns:2;column-gap:28px;font-variant-numeric:tabular-nums}
.ok{color:var(--ok)}.no{color:var(--no);font-weight:600}.na{color:var(--warn)}
.hint{color:var(--faint);font-size:12px}
.tag{font-size:11px;font-weight:600;border:1px solid var(--line);border-radius:10px;padding:1px 7px;margin-left:6px;color:var(--muted)}
.tag.pass{color:var(--ok)}.tag.warnings,.tag.unmeasured{color:var(--warn)}.tag.fail{color:var(--no)}
.alert{border:1px solid var(--no);background:#fdf3f2;border-radius:6px;padding:8px 12px;margin:8px 0;color:var(--no)}
.alert ul{color:var(--ink)}
.units{background:var(--soft);border-radius:6px;padding:8px 12px}
footer{margin-top:32px;color:var(--faint);font-size:11px;border-top:1px solid var(--line);padding-top:10px}
@media print{main{padding:0;max-width:none}nav{display:none}section{break-inside:auto}
  h2,h3{break-after:avoid;page-break-after:avoid}@page{margin:16mm 14mm}}
"#;

/// Port of `mesh_report_html` (`src/meshpipeline/render/mesh_report.py:419`).
pub fn mesh_report_html(payload: Option<serde_json::Value>) -> Result<String, String> {
    let p = m(payload.as_ref().unwrap_or(&NULL));
    let surface = m(g(p, "surface"));
    let (fea, thermal) = (m(g(surface, "fea")), m(g(surface, "thermal")));
    let is_fea = truthy(fea);
    let (cls, said) = verdict(p);
    let title = if is_fea {
        "FEA mesh"
    } else {
        pick(truthy(thermal), "Thermal mesh", "CFD mesh")
    };
    let keys = each(&key_numbers(p)?, |(k, v)| {
        format!("<div><dt>{}</dt><dd>{}</dd></div>", esc(k), esc(v))
    });
    let summary = str_or(or(g(fea, "summary"), g(thermal, "summary")));
    let lead = str_or(g(fea, "lead"));
    let lead = RULE_IDS.replace_all(&lead, "");
    let lead = strip(&lead);
    // (`fea` is `{}` when it is not an FEA mesh: every FEA-only piece is then empty)
    let (units, wrapped) = (
        format!("<p class=\"units\">{}</p>", esc(&units(p))),
        wrap(p)?,
    );
    let limits = if is_fea {
        fea_limits(fea)?
    } else {
        cfd_limits(p)?
    };
    let sections = [
        ("units", "Units", units),
        ("wrap", "Wrapped surface", wrapped),
        ("limits", "Every limit", limits),
        ("places", "Places set aside, with coordinates", places(fea)),
        ("walls", "Through the walls", through_wall(fea)),
        ("joints", "Parts and joints", joints(fea)),
        ("plan", "The plan, in words", list(l(g(fea, "plan_words")))),
        ("hot-spots", "Hot spots", hot_spots(fea)?),
        ("solvers", "Per solver", solvers(fea)),
        ("faces", "Faces", faces(fea)),
        ("files", "What the download holds", download(fea)),
        ("time", "Where the time went", times(fea)),
    ];
    let body = each(&sections, |(sid, t, b)| section(t, b, sid));
    let nav: String = sections
        .iter()
        .filter(|(_, _, b)| !b.is_empty())
        .map(|(sid, t, _)| format!("<a href=\"#{sid}\">{}</a>", esc(t)))
        .collect();
    let title = esc(title);
    let mut out = format!(
        "<!DOCTYPE html>\n<html lang=\"en\"><head><meta charset=\"utf-8\">\
         <meta name=\"viewport\" content=\"width=device-width,initial-scale=1\">\
         <title>Mesh report · {title}</title><style>{CSS}</style></head><body><main>\
         <header><div class=\"brand\">Hexera · Mesh report</div><h1>{title}</h1>"
    );
    if !lead.is_empty() {
        out += &format!("<p class=\"verdict concerns lead\">{}</p>", esc(lead));
    }
    out += &format!("<p class=\"verdict {}\">{}</p>", esc(&cls), esc(&said));
    if !summary.is_empty() {
        out += &format!("<p>{}</p>", esc(&summary));
    }
    if !keys.is_empty() {
        out += &format!("<dl class=\"keys\">{keys}</dl>");
    }
    if !nav.is_empty() {
        out += &format!("<nav>{nav}</nav>");
    }
    Ok(out
        + "</header>"
        + &body
        + "<footer>Made by Hexera from the delivered mesh. Every number here was measured on the files \
           in your download.</footer></main></body></html>\n")
}

#[cfg(test)]
mod tests {
    use super::*;
    use serde_json::json;

    #[test]
    fn converts_and_formats_like_python() {
        assert_eq!(
            (float(&json!(" 1_000.5 ")), int(&json!("-007"))),
            (Ok(1000.5), Ok("-7".into()))
        );
        assert_eq!(
            (commas("-1234567"), fmt_g(0.000123456, 3)),
            ("-1,234,567".into(), "0.000123".into())
        );
        assert_eq!(
            (capitalize("ΑΣ"), capitalize("ßx")),
            ("Ας".into(), "Ssx".into())
        );
        assert!(float(&json!("1__0")).is_err());
    }
}
