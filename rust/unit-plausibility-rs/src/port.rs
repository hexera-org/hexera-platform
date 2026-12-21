//! The Rust port of `src/meshpipeline/contracts/unit_plausibility.py`, through its plain-data adapters: which unit
//! makes a measured part a believable size. An ExpectedSize, UnitSuggestion, UnitInference or ScaleConcern is the
//! dict of its fields, a LengthUnit its value. The module's regexes are matched as CPython 3.12's `re` matches
//! them on a str with IGNORECASE: `\w` and `\b` on Unicode 15.0 letters and numbers and `_`, `\s` as `str.isspace`,
//! `\d` as a decimal digit, and an ASCII letter matching the characters `_sre` lowers onto it (`i`: İ, ı; `s`: ſ;
//! `k`: the Kelvin sign). Python's comparisons and arithmetic keep their TypeErrors on values that are no number.

#![forbid(unsafe_code)]

use std::slice::from_ref;
use std::sync::OnceLock;

use geometry_units_rs::port::scale_to_metres;
use ground_plane_rs::port::{dict, type_name};
use measured_setup_rs::port::{float, g, iterate};
use serde_json::{Value, json};
use unicode_general_category::{GeneralCategory as G, get_general_category};
use vocabulary_rs::port::str_or_empty;

/// `CANDIDATES`: the units a suggestion chooses between, in the order it prefers them.
const CANDIDATES: [&str; 4] = ["m", "mm", "in", "cm"];
const PREFERENCE: [&str; 4] = ["m", "mm", "cm", "in"];
const PASSAGE_PREFERENCE: [&str; 4] = ["mm", "cm", "m", "in"];
const DECLARED_BELIEVABLE_M: (f64, f64) = (0.001, 2000.0);
const UNDECLARED_FLOOR_M: f64 = 0.01;
const COMFORTABLE_M: (f64, f64) = (0.005, 500.0);
const SCALE_MARGIN: f64 = 3.0;
const CAR_LENGTH_TO_WIDTH: (f64, f64) = (1.5, 6.0);
const CAR_HEIGHT_TO_WIDTH_MAX: f64 = 1.6;
const CAR_HEIGHT_TO_WIDTH_MIN: f64 = 0.4;
const FLAT_THICKNESS_MAX: f64 = 0.35;
const FLAT_MIDDLE_MIN: f64 = 0.2;

/// The named sizes, by index: EXTERNAL_BODY, INTERNAL_PASSAGE, GROUND_VEHICLE, FLAT_LIFTING.
const NAMED: [(&str, f64, f64, Option<f64>); 4] = [
    ("a body in an external flow", 0.005, 5000.0, None),
    ("a flow passage (pipe, duct or vessel)", 0.01, 100.0, None),
    ("a car-like body on the ground", 0.1, 30.0, Some(4.5)),
    (
        "a thin flat body like a wing or aircraft",
        0.03,
        100.0,
        None,
    ),
];
const EXTERNAL_BODY: usize = 0;
const INTERNAL_PASSAGE: usize = 1;
const GROUND_VEHICLE: usize = 2;
const FLAT_LIFTING: usize = 3;

/// `_KINDS`: (pattern, what it is, shortest, longest) in metres.
const KINDS: [(&str, &str, f64, f64); 15] = [
    (
        r"wind[\s-]*turbine|\biea[\s-]*\d|\bnrel\b|\b\d+(?:\.\d+)?\s*mw\b",
        "a wind turbine blade",
        0.3,
        150.0,
    ),
    (
        r"air(?:craft|liner|plane)|aeroplane|\bjet\b|fuselage|nacelle|glider|\bdrone\b|\buav\b",
        "an aircraft",
        0.1,
        100.0,
    ),
    (r"wind[\s-]*tunnel", "a wind tunnel", 1.0, 500.0),
    (r"\bwings?\b|airfoil|aerofoil", "a wing", 0.05, 100.0),
    (
        concat!(
            r"\bcars?\b|vehicle|automobile|\btrucks?\b|\blorry\b|\bbus\b|\bahmed\b|drivaer|windsor|notchback|",
            r"fastback|squareback"
        ),
        "a car",
        0.1,
        25.0,
    ),
    (
        r"(?<![\w-])buildings?\b|skyscraper|\bcity\b|urban|\bstreets?\b|\btown\b|stadium|\bbridge\b",
        "a building",
        2.0,
        5000.0,
    ),
    (
        r"\bships?\b|\bhull\b|\bboat\b|\byacht\b|submarine|\btanker\b|\bferry\b",
        "a ship",
        0.3,
        500.0,
    ),
    (
        r"motor ?bike|motorcycle|bicycle|\bcyclist\b",
        "a bike",
        0.2,
        4.0,
    ),
    (
        concat!(
            r"\bpipes?\b|\belbow|\btee\b|\bwye\b|reducer|fitting|\bvalves?\b|\bducts?\b|manifold|nozzle|venturi|",
            r"orifice|diffuser|plenum"
        ),
        "a pipe or duct part",
        0.002,
        30.0,
    ),
    (
        r"\bpumps?\b|impeller|volute|compressor|\bfan\b|blower",
        "a pump or fan part",
        0.005,
        10.0,
    ),
    (r"propell?er", "a propeller", 0.01, 10.0),
    (
        r"heat ?sink|\bpcb\b|circuit board|connector",
        "an electronics part",
        0.001,
        1.0,
    ),
    (
        r"artery|aorta|aneurysm|\bstent|carotid|coronary|airway|trachea|bronch",
        "a blood vessel or airway",
        0.001,
        0.5,
    ),
    (r"cyclone", "a cyclone separator", 0.05, 20.0),
    (r"rocket|missile", "a rocket", 0.02, 120.0),
];

// ------------------------------------------------------------------------------------------------
// Python's values

/// Python's type name, the bindings' float and big-int markers included.
fn kind_of(v: &Value) -> &'static str {
    match v
        .as_object()
        .map(|m| (m.contains_key("$num"), m.contains_key("$int")))
    {
        Some((true, _)) => "float",
        Some((_, true)) => "int",
        _ => type_name(v),
    }
}

/// A number's value as Python compares it (a big int past f64 as an infinity); None for a value that is no number.
fn num(v: &Value) -> Option<f64> {
    match v {
        Value::Object(m) if m.len() == 1 && m.contains_key("$int") => {
            m["$int"].as_str()?.parse().ok()
        }
        Value::Bool(_) | Value::Number(_) | Value::Object(_) => float(v),
        _ => None,
    }
}

/// A number turned into a float for arithmetic: OverflowError for a big int past f64, else `refused(type)`.
fn arith(v: &Value, refused: impl FnOnce(&str) -> String) -> Result<f64, String> {
    match num(v) {
        Some(x) if x.is_infinite() && kind_of(v) == "int" => {
            Err("OverflowError: int too large to convert to float".into())
        }
        Some(x) => Ok(x),
        None => Err(format!("TypeError: {}", refused(kind_of(v)))),
    }
}

/// `float(x)`, None where Python raises TypeError or ValueError (the callers catch both).
fn to_float(v: &Value) -> Result<Option<f64>, String> {
    if kind_of(v) == "int" {
        return arith(v, |_| String::new()).map(Some);
    }
    Ok(float(v))
}

/// `a <op> b` for a value against a float (`value_left` when the value is `a`).
fn compare(v: &Value, op: &str, x: f64, value_left: bool) -> Result<bool, String> {
    let (l, r) = if value_left {
        (kind_of(v), "float")
    } else {
        ("float", kind_of(v))
    };
    let n = num(v).ok_or_else(|| {
        format!("TypeError: '{op}' not supported between instances of '{l}' and '{r}'")
    })?;
    let (a, b) = if value_left { (n, x) } else { (x, n) };
    Ok(if op == "<" { a < b } else { a <= b })
}

fn truthy(v: &Value) -> Result<bool, String> {
    Ok(v.get("$int").is_some() || !str_or_empty(v)?.is_empty())
}

/// `repr(value)`: the bracket-less `str()` of a one-item list.
fn repr(v: &Value) -> Result<String, String> {
    if let Some(digits) = v.get("$int") {
        return Ok(digits.as_str().unwrap_or_default().to_owned());
    }
    let list = str_or_empty(&json!([v]))?;
    Ok(list[1..list.len() - 1].to_owned())
}

/// `str(value)`, as an f-string writes it: a str as itself, anything else as its repr.
fn py_str(v: &Value) -> Result<String, String> {
    match v {
        Value::String(s) => Ok(s.clone()),
        v => repr(v),
    }
}

/// A float as the bindings carry one back (JSON spells no NaN, infinity or -0.0).
fn fnum(x: f64) -> Value {
    match () {
        _ if x.is_nan() => json!({ "$num": "NaN" }),
        _ if x.is_infinite() => json!({ "$num": if x > 0.0 { "Infinity" } else { "-Infinity" } }),
        _ if x == 0.0 && x.is_sign_negative() => json!({ "$num": "-0" }),
        _ => json!(x),
    }
}

fn opt(x: Option<f64>) -> Value {
    x.map_or(Value::Null, fnum)
}

/// `str.isspace` (`\s`).
fn space(c: char) -> bool {
    c.is_whitespace() || ('\u{1C}'..='\u{1F}').contains(&c)
}

/// `\w` on a str: a letter or a number in Unicode 15.0, or `_`.
fn word(c: char) -> bool {
    c == '_'
        || matches!(
            get_general_category(c),
            G::UppercaseLetter
                | G::LowercaseLetter
                | G::TitlecaseLetter
                | G::ModifierLetter
                | G::OtherLetter
                | G::DecimalNumber
                | G::LetterNumber
                | G::OtherNumber
        )
}

// ------------------------------------------------------------------------------------------------
// the regexes: the subset of `re` the patterns use, matched by backtracking as `_sre` does

enum Re {
    Lit(char),
    Space,
    Digit,
    Word,
    Edge,
    Any(Vec<Re>),
    Alt(Vec<Vec<Re>>),
    Rep(Box<Re>, usize, usize),
    NotAfter(Box<Re>),
}

fn escape(c: char) -> Re {
    match c {
        's' => Re::Space,
        'd' => Re::Digit,
        'w' => Re::Word,
        'b' => Re::Edge,
        c => Re::Lit(c),
    }
}

/// The alternation from `p[*i]` up to its `)` or the end.
fn parse(p: &[char], i: &mut usize) -> Re {
    let (mut alts, mut seq) = (Vec::new(), Vec::new());
    while let Some(&c) = p.get(*i) {
        *i += 1;
        let atom = match c {
            ')' => break,
            '|' => {
                alts.push(std::mem::take(&mut seq));
                continue;
            }
            // `(?:` or `(?<!`
            '(' => {
                let behind = p[*i + 1] == '<';
                *i += if behind { 3 } else { 2 };
                let inner = parse(p, i);
                if behind {
                    Re::NotAfter(Box::new(inner))
                } else {
                    inner
                }
            }
            '[' => {
                let mut set = Vec::new();
                while p[*i] != ']' {
                    let c = p[*i];
                    *i += 1;
                    set.push(if c == '\\' {
                        *i += 1;
                        escape(p[*i - 1])
                    } else {
                        Re::Lit(c)
                    });
                }
                *i += 1;
                Re::Any(set)
            }
            '\\' => {
                *i += 1;
                escape(p[*i - 1])
            }
            c => Re::Lit(c),
        };
        let (lo, hi) = match p.get(*i) {
            Some('?') => (0, 1),
            Some('*') => (0, usize::MAX),
            Some('+') => (1, usize::MAX),
            _ => {
                seq.push(atom);
                continue;
            }
        };
        *i += 1;
        seq.push(Re::Rep(Box::new(atom), lo, hi));
    }
    alts.push(seq);
    Re::Alt(alts)
}

/// One character against a one-character node. A pattern letter matches what `_sre` lowers onto it; a class
/// holds no cased literal, so it is matched as written.
fn one(re: &Re, c: char) -> bool {
    match re {
        Re::Lit(p) => {
            c.to_ascii_lowercase() == *p
                || matches!(
                    (p, c),
                    ('i', '\u{130}' | '\u{131}') | ('s', '\u{17F}') | ('k', '\u{212A}')
                )
        }
        Re::Space => space(c),
        Re::Digit => get_general_category(c) == G::DecimalNumber,
        Re::Word => word(c),
        Re::Any(set) => set.iter().any(|r| one(r, c)),
        _ => false,
    }
}

/// `seq` matched at `t[i..]`, then `k` on where it ends; true as soon as one way through succeeds.
fn at(seq: &[Re], t: &[char], i: usize, k: &mut dyn FnMut(usize) -> bool) -> bool {
    let Some((re, rest)) = seq.split_first() else {
        return k(i);
    };
    match re {
        Re::Alt(alts) => alts.iter().any(|a| at(a, t, i, &mut |j| at(rest, t, j, k))),
        // a repeated character: the longest run first, then shorter ones
        Re::Rep(x, lo, hi) if !matches!(**x, Re::Alt(_)) => {
            let n = t[i..].iter().take(*hi).take_while(|c| one(x, **c)).count();
            n >= *lo && (*lo..=n).rev().any(|c| at(rest, t, i + c, k))
        }
        // an optional group (the only repeated group the patterns have)
        Re::Rep(x, ..) => at(from_ref(&**x), t, i, &mut |j| at(rest, t, j, k)) || at(rest, t, i, k),
        Re::Edge => (i > 0 && word(t[i - 1])) != (i < t.len() && word(t[i])) && at(rest, t, i, k),
        // a one-character lookbehind
        Re::NotAfter(x) => {
            !(i > 0 && at(from_ref(&**x), t, i - 1, &mut |j| j == i)) && at(rest, t, i, k)
        }
        single => i < t.len() && one(single, t[i]) && at(rest, t, i + 1, k),
    }
}

fn compiled() -> &'static [Re] {
    static RES: OnceLock<Vec<Re>> = OnceLock::new();
    RES.get_or_init(|| {
        KINDS
            .iter()
            .map(|(p, ..)| parse(&p.chars().collect::<Vec<_>>(), &mut 0))
            .collect()
    })
}

/// `re.search(rx, text)` found something.
fn search(re: &Re, t: &[char]) -> bool {
    (0..=t.len()).any(|s| at(from_ref(re), t, s, &mut |_| true))
}

// ------------------------------------------------------------------------------------------------
// lengths

/// `f"{value:,.0f}" if value >= 100 else f"{value:.3g}"`.
fn amount(v: f64) -> String {
    if v < 100.0 || v.is_nan() {
        return g(v, 3);
    }
    let digits = format!("{v:.0}");
    let n = digits.len();
    if !digits.bytes().all(|b| b.is_ascii_digit()) {
        return digits;
    }
    digits
        .chars()
        .enumerate()
        .flat_map(|(i, c)| {
            (i > 0 && (n - i) % 3 == 0)
                .then_some(',')
                .into_iter()
                .chain([c])
        })
        .collect()
}

fn words(metres: f64) -> String {
    let (value, unit) = if metres >= 1000.0 {
        (metres / 1000.0, "km")
    } else if metres >= 1.0 {
        (metres, "m")
    } else if metres >= 0.01 {
        (metres * 100.0, "cm")
    } else {
        (metres * 1000.0, "mm")
    };
    format!("{} {unit}", amount(value))
}

/// `length_in`, for a unit by its value.
fn in_unit(metres: f64, unit: &str) -> String {
    if unit == "mm" && (0.001..1.0).contains(&metres) {
        return format!("{} mm", amount(metres * 1000.0));
    }
    words(metres)
}

/// Port of `length_words`: a length a person can picture: 2.66 cm, 1.05 m, 117 m, 1.05 km.
pub fn length_words(metres: Value) -> Result<String, String> {
    let m = arith(&metres, |t| {
        format!("'>=' not supported between instances of '{t}' and 'float'")
    })?;
    Ok(words(m))
}

/// `LengthUnit(value)`.
fn unit_of(v: &Value) -> Result<&'static str, String> {
    match CANDIDATES.into_iter().find(|u| v.as_str() == Some(*u)) {
        Some(u) => Ok(u),
        None => Err(format!(
            "ValueError: {} is not a valid LengthUnit",
            repr(v)?
        )),
    }
}

fn unit_opt(v: Option<Value>) -> Result<Option<&'static str>, String> {
    v.filter(|v| !v.is_null()).map(|v| unit_of(&v)).transpose()
}

fn scale(unit: &str) -> f64 {
    scale_to_metres(json!(unit)).unwrap_or(1.0)
}

fn unit_words(unit: &str) -> &'static str {
    match unit {
        "mm" => "millimetres",
        "cm" => "centimetres",
        "m" => "metres",
        _ => "inches",
    }
}

/// Port of `length_in_data`: `length_in` with the unit's value.
pub fn length_in_data(metres: Value, unit: Value) -> Result<String, String> {
    if unit_of(&unit)? == "mm" {
        let m = arith(&metres, |t| {
            format!("'<=' not supported between instances of 'float' and '{t}'")
        })?;
        return Ok(in_unit(m, "mm"));
    }
    length_words(metres)
}

// ------------------------------------------------------------------------------------------------
// what the part is

/// An ExpectedSize: its fields as given, and which named size it equals.
struct Size {
    what: Value,
    lo: Value,
    hi: Value,
    typical: Value,
    named: Option<usize>,
}

fn named(i: usize) -> Size {
    let (what, lo, hi, typical) = NAMED[i];
    Size {
        what: json!(what),
        lo: json!(lo),
        hi: json!(hi),
        typical: opt(typical),
        named: Some(i),
    }
}

fn size_data(s: &Size) -> Value {
    json!({ "what": s.what, "lo_m": s.lo, "hi_m": s.hi, "typical_m": s.typical })
}

/// `_size`: `ExpectedSize(**data)`, a dict equal to a named size being that size.
fn size_of(data: Option<Value>) -> Result<Option<Size>, String> {
    let Some(data) = data.filter(|d| !d.is_null()) else {
        return Ok(None);
    };
    let fields = ["what", "lo_m", "hi_m", "typical_m"];
    let m = dict(&data).ok_or_else(|| format!(
        "TypeError: meshpipeline.contracts.unit_plausibility.ExpectedSize() argument after ** must be a mapping, not {}",
        kind_of(&data)
    ))?;
    if let Some(k) = m.keys().find(|k| !fields.contains(&k.as_str())) {
        return Err(format!(
            "TypeError: ExpectedSize.__init__() got an unexpected keyword argument '{k}'"
        ));
    }
    let missing: Vec<String> = fields[..3]
        .iter()
        .filter(|f| !m.contains_key(**f))
        .map(|f| format!("'{f}'"))
        .collect();
    if !missing.is_empty() {
        let list = match missing.as_slice() {
            [a] => a.clone(),
            [a, b] => format!("{a} and {b}"),
            all => format!("{}, and {}", all[..2].join(", "), all[2]),
        };
        let s = if missing.len() > 1 { "s" } else { "" };
        return Err(format!(
            "TypeError: ExpectedSize.__init__() missing {} required positional argument{s}: {list}",
            missing.len()
        ));
    }
    let field = |k: &str| m.get(k).cloned().unwrap_or(Value::Null);
    let mut size = Size {
        what: field("what"),
        lo: field("lo_m"),
        hi: field("hi_m"),
        typical: field("typical_m"),
        named: None,
    };
    size.named = (0..NAMED.len()).find(|&i| {
        let (what, lo, hi, typical) = NAMED[i];
        size.what.as_str() == Some(what)
            && num(&size.lo) == Some(lo)
            && num(&size.hi) == Some(hi)
            && typical.map_or(size.typical.is_null(), |t| num(&size.typical) == Some(t))
    });
    Ok(Some(size))
}

/// `ExpectedSize.holds`: `lo_m <= metres <= hi_m`, the second only when the first holds.
fn holds(s: &Size, metres: f64) -> Result<bool, String> {
    Ok(compare(&s.lo, "<=", metres, true)? && compare(&s.hi, "<=", metres, false)?)
}

/// Port of `expected_from_words_data`: what the user's words say about the part's real size.
pub fn expected_from_words_data(text: Value) -> Result<Option<Value>, String> {
    let t: Vec<char> = match &text {
        Value::String(s) => s.chars().collect(),
        v if !truthy(v)? => Vec::new(),
        v => {
            return Err(format!(
                "TypeError: expected string or bytes-like object, got '{}'",
                kind_of(v)
            ));
        }
    };
    let hits: Vec<_> = KINDS
        .iter()
        .zip(compiled())
        .filter(|(_, re)| search(re, &t))
        .map(|(k, _)| k)
        .collect();
    let Some(first) = hits.first() else {
        return Ok(None);
    };
    let lo = hits.iter().map(|h| h.2).fold(f64::INFINITY, f64::min);
    let hi = hits.iter().map(|h| h.3).fold(f64::NEG_INFINITY, f64::max);
    Ok(Some(
        json!({ "what": first.1, "lo_m": lo, "hi_m": hi, "typical_m": null }),
    ))
}

/// Port of `expected_from_estimate_data`: the naming model's estimate as a span a factor of ten each way.
pub fn expected_from_estimate_data(what: Value, typical_m: Value) -> Result<Option<Value>, String> {
    let Some(x) = to_float(&typical_m)?.filter(|x| *x > 0.0 && x.is_finite()) else {
        return Ok(None);
    };
    let text = str_or_empty(&what)?;
    let name: String = text
        .split(space)
        .filter(|w| !w.is_empty())
        .collect::<Vec<_>>()
        .join(" ")
        .chars()
        .take(60)
        .collect();
    // `.lower()` brings no character but an ASCII one to an ASCII letter of these words
    let low: String = name
        .chars()
        .map(|c| {
            if c.is_ascii() {
                c.to_ascii_lowercase()
            } else {
                '\0'
            }
        })
        .collect();
    let name = if name.is_empty() {
        "this part".to_owned()
    } else if !["a ", "an ", "the ", "this "]
        .iter()
        .any(|p| low.starts_with(p))
    {
        format!(
            "{}{name}",
            if "aeiou".contains(&low[..1]) {
                "an "
            } else {
                "a "
            }
        )
    } else {
        name
    };
    Ok(Some(
        json!({ "what": name, "lo_m": fnum(x / 10.0), "hi_m": fnum(x * 10.0), "typical_m": fnum(x) }),
    ))
}

/// `_log_gap`: `abs(math.log10(metres / target))`.
fn log_gap(metres: f64, target: &Value) -> Result<f64, String> {
    let t = arith(target, |ty| {
        format!("unsupported operand type(s) for /: 'float' and '{ty}'")
    })?;
    let r = metres / t;
    if r <= 0.0 {
        return Err("ValueError: math domain error".into());
    }
    Ok(r.log10().abs())
}

/// `min(units, key=key)`: the first of the smallest, each key worked out in turn.
fn closest(
    units: &[&'static str],
    key: impl Fn(&str) -> Result<f64, String>,
) -> Result<&'static str, String> {
    let mut best = (units[0], key(units[0])?);
    for &u in &units[1..] {
        let k = key(u)?;
        if k < best.1 {
            best = (u, k);
        }
    }
    Ok(best.0)
}

/// `suggest` on a float length: the proposed unit and the suggestion's fields.
fn suggest(
    longest: f64,
    in_effect: &str,
    declared: bool,
    expected: Option<&Size>,
) -> Result<Option<(&'static str, Value)>, String> {
    let length = |u: &str| longest * scale(u);
    let here = length(in_effect);
    let made = |best: &'static str, why: String| {
        (
            best,
            json!({ "unit": best, "instead_of": in_effect, "longest_m": fnum(length(best)),
                       "longest_in_effect_m": fnum(here), "why": why }),
        )
    };
    if let Some(e) = expected {
        if holds(e, here)? {
            return Ok(None);
        }
        let mut fits = Vec::new();
        for u in CANDIDATES {
            if u != in_effect && holds(e, length(u))? {
                fits.push(u);
            }
        }
        if !fits.is_empty() {
            let best = if truthy(&e.typical)? {
                closest(&fits, |u| log_gap(length(u), &e.typical))?
            } else {
                fits[0]
            };
            let size = if compare(&e.lo, "<", here, false)? {
                "small"
            } else {
                "large"
            };
            let why = format!(
                "{} is {size} for {}",
                in_unit(here, in_effect),
                py_str(&e.what)?
            );
            return Ok(Some(made(best, why)));
        }
    }
    let (lo, hi) = if declared {
        DECLARED_BELIEVABLE_M
    } else {
        (UNDECLARED_FLOOR_M, DECLARED_BELIEVABLE_M.1)
    };
    if lo <= here && here <= hi {
        return Ok(None);
    }
    let fits: Vec<&str> = CANDIDATES
        .into_iter()
        .filter(|u| *u != in_effect && COMFORTABLE_M.0 <= length(u) && length(u) <= COMFORTABLE_M.1)
        .collect();
    if fits.is_empty() {
        return Ok(None);
    }
    let best = closest(&fits, |u| log_gap(length(u), &json!(1.0)))?;
    let size = if here < lo { "small" } else { "large" };
    Ok(Some(made(
        best,
        format!("{} is very {size} for a part", in_unit(here, in_effect)),
    )))
}

/// `float(longest)` when it is a positive finite length.
fn length_of(v: &Value) -> Result<Option<f64>, String> {
    Ok(to_float(v)?.filter(|x| *x > 0.0 && x.is_finite()))
}

/// Port of `suggest_data`: the unit to propose instead of `in_effect`, or None when the part is believable.
pub fn suggest_data(
    longest_file_units: Value,
    in_effect: Value,
    declared: Value,
    expected: Option<Value>,
) -> Result<Option<Value>, String> {
    let in_effect = unit_of(&in_effect)?;
    let expected = size_of(expected)?;
    let Some(longest) = length_of(&longest_file_units)? else {
        return Ok(None);
    };
    Ok(
        suggest(longest, in_effect, truthy(&declared)?, expected.as_ref())?
            .map(|(_, fields)| fields),
    )
}

fn proposed(longest: f64, expected: Option<&Size>) -> Result<&'static str, String> {
    Ok(suggest(longest, "mm", false, expected)?.map_or("mm", |(unit, _)| unit))
}

/// Port of `proposed_unit_data`: the unit to propose for a file that declares none.
pub fn proposed_unit_data(
    longest_file_units: Value,
    expected: Option<Value>,
) -> Result<String, String> {
    let expected = size_of(expected)?;
    match length_of(&longest_file_units)? {
        Some(longest) => Ok(proposed(longest, expected.as_ref())?.into()),
        None => Ok("mm".into()),
    }
}

// ------------------------------------------------------------------------------------------------
// what the shape says

fn shape_kind(
    flow: &Value,
    size: &Value,
    grounded: bool,
    up_axis: &Value,
) -> Result<Option<usize>, String> {
    // `[abs(float(v)) for v in size]`, None on a TypeError or ValueError
    let Ok(items) = iterate(size) else {
        return Ok(None);
    };
    let mut sides = Vec::new();
    for v in &items {
        match to_float(v)? {
            Some(x) => sides.push(x.abs()),
            None => return Ok(None),
        }
    }
    if sides.len() != 3 || !sides.iter().all(|v| v.is_finite()) || sides.iter().all(|v| *v <= 0.0) {
        return Ok(None);
    }
    let flow = str_or_empty(flow)?.to_ascii_lowercase();
    if flow == "internal" {
        return Ok(Some(INTERNAL_PASSAGE));
    }
    if flow != "external" {
        return Ok(None);
    }
    // `_up_index`
    let axis = str_or_empty(up_axis)?;
    let last = axis
        .trim_matches(space)
        .chars()
        .last()
        .map(|c| c.to_ascii_lowercase());
    let up = last.and_then(|c| "xyz".find(c)).unwrap_or(2);
    let height = sides[up];
    let mut flat: Vec<f64> = (0..3).filter(|i| *i != up).map(|i| sides[i]).collect();
    flat.sort_by(|a, b| b.total_cmp(a));
    let (length, width) = (flat[0], flat[1]);
    if width > 0.0 && length >= height {
        let ratio = length / width;
        let car_like = CAR_LENGTH_TO_WIDTH.0 <= ratio
            && ratio <= CAR_LENGTH_TO_WIDTH.1
            && height <= CAR_HEIGHT_TO_WIDTH_MAX * width;
        if car_like && (grounded || height >= CAR_HEIGHT_TO_WIDTH_MIN * width) {
            return Ok(Some(GROUND_VEHICLE));
        }
    }
    let mut abc = sides.clone();
    abc.sort_by(|a, b| b.total_cmp(a));
    if !grounded && abc[2] <= FLAT_THICKNESS_MAX * abc[0] && abc[1] >= FLAT_MIDDLE_MIN * abc[0] {
        return Ok(Some(FLAT_LIFTING));
    }
    Ok(Some(EXTERNAL_BODY))
}

/// Port of `shape_kind_data`: what the measured shape and the flow say the part is.
pub fn shape_kind_data(
    flow: Value,
    size: Value,
    grounded: Option<Value>,
    up_axis: Option<Value>,
) -> Result<Option<Value>, String> {
    let grounded = truthy(&grounded.unwrap_or(Value::Bool(false)))?;
    let found = shape_kind(&flow, &size, grounded, &up_axis.unwrap_or(Value::Null))?;
    Ok(found.map(|i| size_data(&named(i))))
}

/// Port of `infer_unit_data`: the unit a file that declares none is most likely in, from what the part is.
pub fn infer_unit_data(
    longest_file_units: Value,
    expected: Option<Value>,
    shape: Option<Value>,
    format_unit: Option<Value>,
    stated: Option<Value>,
) -> Result<Option<Value>, String> {
    let (expected, shape) = (size_of(expected)?, size_of(shape)?);
    let (format_unit, stated) = (unit_opt(format_unit)?, unit_opt(stated)?);
    let Some(longest) = length_of(&longest_file_units)? else {
        return Ok(None);
    };
    let kind = expected.or(shape);
    let known = kind
        .as_ref()
        .is_some_and(|k| !matches!(k.named, Some(EXTERNAL_BODY | INTERNAL_PASSAGE)));
    let kind = kind.unwrap_or(Size {
        what: json!("a part"),
        lo: json!(COMFORTABLE_M.0),
        hi: json!(COMFORTABLE_M.1),
        typical: Value::Null,
        named: None,
    });
    let first = format_unit.filter(|_| known).unwrap_or("mm");
    let length = |u: &str| longest * scale(u);
    let mut fits = Vec::new();
    for u in CANDIDATES {
        if holds(&kind, length(u))? {
            fits.push(u);
        }
    }
    let typical = truthy(&kind.typical)?;
    let gap = |u: &str| log_gap(length(u), &kind.typical);
    let ranked = |units: Vec<&'static str>| -> Result<Vec<&'static str>, String> {
        if typical {
            let mut keyed = units
                .into_iter()
                .map(|u| Ok((gap(u)?, u)))
                .collect::<Result<Vec<_>, String>>()?;
            keyed.sort_by(|a, b| a.0.partial_cmp(&b.0).unwrap_or(std::cmp::Ordering::Equal));
            return Ok(keyed.into_iter().map(|(_, u)| u).collect());
        }
        let order = if kind.named == Some(INTERNAL_PASSAGE) {
            PASSAGE_PREFERENCE
        } else {
            PREFERENCE
        };
        let mut units = units;
        units.sort_by_key(|u| order.iter().position(|o| o == u));
        Ok(units)
    };
    let what = py_str(&kind.what)?;
    let made = |unit: &str, conf: &str, why: String, alt: Option<&str>| {
        json!({ "unit": unit, "confidence": conf, "longest_m": fnum(length(unit)), "what": kind.what, "why": why,
                "alternative": alt, "alternative_longest_m": opt(alt.map(length)) })
    };
    let others_than = |u: &str| ranked(fits.iter().copied().filter(|f| *f != u).collect());
    let sure = |yes: bool| if yes { "high" } else { "medium" };
    let unsure = |yes: bool| if yes { "medium" } else { "low" };
    if let Some(stated) = stated.filter(|s| fits.contains(s)) {
        let alt = others_than(stated)?.first().copied();
        let why = format!(
            "most of the file's parts state {}, and {} is a believable size for {what}",
            unit_words(stated),
            in_unit(length(stated), stated)
        );
        return Ok(Some(made(stated, "high", why, alt)));
    }
    if fits.is_empty() {
        let unit = proposed(longest, None)?;
        let alt = (unit != first).then_some(first);
        return Ok(Some(made(
            unit,
            "low",
            format!("no unit makes it a believable size for {what}"),
            alt,
        )));
    }
    if fits.contains(&first) {
        let others = others_than(first)?;
        let alt = others.first().copied();
        let conf = if others.is_empty() {
            sure(known)
        } else {
            unsure(known)
        };
        let so_is = alt
            .map(|a| format!("; so is {}", in_unit(length(a), a)))
            .unwrap_or_default();
        let why = format!(
            "{} is a believable size for {what}{so_is}",
            in_unit(length(first), first)
        );
        return Ok(Some(made(first, conf, why, alt)));
    }
    let mut best = ranked(fits.clone())?;
    if first != "mm" && best.contains(&"mm") {
        best.retain(|u| *u != "mm");
        best.insert(0, "mm");
    }
    let unit = best[0];
    let conf = if best.len() == 1 || (typical && gap(best[1])? - gap(unit)? >= 1.0) {
        sure(known)
    } else {
        unsure(known)
    };
    let small = compare(&kind.lo, "<", length(first), false)?;
    let why = format!(
        "{} is too {} for {what}; {} is believable",
        in_unit(length(first), first),
        if small { "small" } else { "large" },
        in_unit(length(unit), unit)
    );
    let alt = if conf == "low" && best.len() > 1 {
        best[1]
    } else {
        first
    };
    Ok(Some(made(unit, conf, why, Some(alt))))
}

// ------------------------------------------------------------------------------------------------
// the delivered mesh

/// Port of `scale_concern_data`: the concern a delivered mesh carries when it is not a believable size for `kind`.
pub fn scale_concern_data(
    longest_m: Value,
    kind: Option<Value>,
    unit_in_effect: Option<Value>,
) -> Result<Option<Value>, String> {
    let kind = size_of(kind)?;
    let unit_in_effect = unit_opt(unit_in_effect)?;
    let l = to_float(&longest_m)?;
    let (Some(kind), Some(l)) = (kind, l.filter(|l| *l > 0.0 && l.is_finite())) else {
        return Ok(None);
    };
    let lo = arith(&kind.lo, |t| {
        format!("unsupported operand type(s) for /: '{t}' and 'float'")
    })? / SCALE_MARGIN;
    if lo <= l {
        let hi = arith(&kind.hi, |t| match t {
            "str" | "list" | "tuple" => "can't multiply sequence by non-int of type 'float'".into(),
            t => format!("unsupported operand type(s) for *: '{t}' and 'float'"),
        })?;
        if l <= hi * SCALE_MARGIN {
            return Ok(None);
        }
    }
    let too = if compare(&kind.lo, "<", l, false)? {
        "small"
    } else {
        "large"
    };
    let (mut other, mut other_m) = (None, None);
    if let Some(unit) = unit_in_effect {
        let file_units = l / scale(unit);
        let mut fits = Vec::new();
        for u in CANDIDATES {
            if u != unit && holds(&kind, file_units * scale(u))? {
                fits.push(u);
            }
        }
        if !fits.is_empty() {
            let found = if truthy(&kind.typical)? {
                closest(&fits, |u| log_gap(file_units * scale(u), &kind.typical))?
            } else {
                fits[0]
            };
            (other, other_m) = (Some(found), Some(file_units * scale(found)));
        }
    }
    Ok(Some(
        json!({ "longest_m": fnum(l), "what": kind.what, "too": too, "other_unit": other, "other_longest_m": opt(other_m) }),
    ))
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn python_formats_and_regexes() {
        // CPython 3.12's f"{x:,.0f}": half to even on the exact binary value
        for (x, s) in [
            (100.5, "100"),
            (101.5, "102"),
            (2500.5, "2,500"),
            (1234567.0, "1,234,567"),
            (999.5, "1,000"),
        ] {
            assert_eq!(amount(x), s, "{x}");
        }
        assert_eq!(words(0.0266), "2.66 cm");
        assert_eq!(words(117.0), "117 m");
        assert_eq!(in_unit(0.117, "mm"), "117 mm");
        let found = |t: &str| {
            expected_from_words_data(json!(t))
                .unwrap()
                .map(|v| v["what"].clone())
        };
        assert_eq!(
            found("an IEA 15 MW blade"),
            Some(json!("a wind turbine blade"))
        );
        assert_eq!(found("the mesh-building steps"), None);
        assert_eq!(found("a \u{17F}hip hull"), Some(json!("a ship")));
        assert_eq!(found("PIPES"), Some(json!("a pipe or duct part")));
        assert_eq!(found("pipes_x"), None);
    }
}
