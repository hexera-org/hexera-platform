//! The Rust port of the status read's readers of a stored record in
//! `src/meshpipeline/application/final_result.py`: `review_outcome_of`, `review_concerns_of`,
//! `review_notes_of` and `asks_of`. (`render_message_dict` stays in Python: see the bridge notes.)
//!
//! Values are Python values in the recording encoding (`py_compat`). Every error the original
//! raises on a stored record (a value of the wrong type, an unhashable kind) is returned with its
//! class and message as Python builds them.

#![forbid(unsafe_code)]

use std::sync::LazyLock;

use fancy_regex::{Captures, Regex};
use py_compat::{Mapping, iterate, marker, repr_str, to_str, truthy, type_name};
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

/// A Python int: its exact decimal text, and its value (saturated past i128) for arithmetic.
#[derive(Debug, PartialEq)]
struct PInt {
    v: i128,
    text: String,
}

impl PInt {
    fn of(v: i128) -> Self {
        Self {
            v,
            text: v.to_string(),
        }
    }

    fn from_text(text: String) -> Self {
        let neg = text.starts_with('-');
        let v = text
            .parse::<i128>()
            .unwrap_or(if neg { i128::MIN } else { i128::MAX });
        Self { v, text }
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

fn invalid_literal(shown: &str) -> String {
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
    let mut ascii = String::with_capacity(t.len());
    for c in t.chars() {
        if u32::from(c) < 127 {
            ascii.push(c);
        } else if py_compat::is_space(c) {
            ascii.push(' ');
        } else if let Some(d) = decimal(c) {
            ascii.push(char::from_digit(d, 10).unwrap_or('?'));
        } else {
            return Ok(None);
        }
    }
    read_int(&ascii)
}

/// CPython's base-10 reader over ASCII text: ASCII whitespace round it, a sign, digits with single
/// `_` between them, at most 4300 digits.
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
    let count = scanned.bytes().filter(u8::is_ascii_digit).count();
    if count > 4300 {
        return Err(format!(
            "ValueError: Exceeds the limit (4300 digits) for integer string conversion: value has {count} digits; use sys.set_int_max_str_digits() to increase the limit"
        ));
    }
    if run < b.len() {
        return Ok(None);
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

/// A Python set of caveat kinds: the str members (any other hashable value never equals one).
#[derive(Default)]
struct Kinds {
    strs: Vec<String>,
}

impl Kinds {
    fn add(&mut self, v: &Value) -> R<()> {
        hash_check(v)?;
        if let Value::String(k) = v
            && !self.strs.contains(k)
        {
            self.strs.push(k.clone());
        }
        Ok(())
    }

    fn has(&self, k: &str) -> bool {
        self.strs.iter().any(|x| x == k)
    }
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

// =============================================================================================
// contracts/engineering_text.plain
// =============================================================================================

/// `contracts/engineering_text.py`: the math markup a model writes, as the plain engineering text
/// a person reads. Public so other ports (the job status glue's reviewer reasoning) call this one.
pub mod engineering_text {
    use std::sync::LazyLock;

    use fancy_regex::Regex;

    use super::{group, match_at, re, search, sub, sub_str};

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

    fn lookup<'a>(table: &[(&str, &'a str)], k: &str) -> Option<&'a str> {
        table.iter().find(|(a, _)| *a == k).map(|(_, b)| *b)
    }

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
            let long = format!("a^2 {}", "x ".repeat(60000));
            assert!(plain(&long).starts_with("a² x x"));
        }
    }
}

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

const PLAN_LEAD: &str = "From the plan you accepted:";
const REVIEWER_NOTE_LABEL: &str = "Reviewer note";
const MEASURED_VERDICT: &str = "measured_verdict";
const REVIEWER_NOTES: &str = "reviewer_notes";
const REVIEW_INCONCLUSIVE: &str = "review_inconclusive";
const REVIEW_CONCERNS: &str = "review_concerns";
const GATE_CONCERN: &str = "gate_concern";
const WRAPPED_SURFACE: &str = "wrapped_surface";

// =============================================================================================
// The four readers of a stored record
// =============================================================================================

/// `review_outcome_of(fr)`.
pub fn review_outcome_of(fr: Option<serde_json::Value>) -> Result<Option<String>, String> {
    let fr = fr.unwrap_or(Value::Null);
    outcome_of(&fr).map(|o| o.map(str::to_string))
}

fn outcome_of(fr: &Value) -> R<Option<&'static str>> {
    if !is_map(fr) {
        return Ok(None);
    }
    let caveats: Vec<Value> = items_of(mget(fr, "requirement_caveats"))?
        .into_iter()
        .filter(is_map)
        .collect();
    let mut kinds = Kinds::default();
    for c in &caveats {
        kinds.add(mget(c, "kind"))?;
    }
    let (status, verdict) = (mget(fr, "status"), mget(fr, "reviewer_verdict"));
    let succeeded = status == "succeeded";
    let measured = caveats.iter().find(|c| mget(c, "kind") == MEASURED_VERDICT);
    if kinds.has(GATE_CONCERN) && succeeded {
        return Ok(Some("delivered_with_concerns"));
    }
    if let (Some(m), true) = (measured, succeeded) {
        if let Some(asks) = asks_tally(fr)?
            && asks.0.truthy()
        {
            return Ok(Some("asks_not_met"));
        }
        return Ok(Some(
            if mget(m, "outcome") == "concerns" || kinds.has(WRAPPED_SURFACE) {
                "passed_with_notes"
            } else {
                "passed"
            },
        ));
    }
    if succeeded {
        if kinds.has(REVIEW_INCONCLUSIVE) {
            return Ok(Some("review_inconclusive"));
        }
        if verdict == "failed" || kinds.has(REVIEW_CONCERNS) {
            return Ok(Some("delivered_with_concerns"));
        }
        if verdict == "passed" {
            return Ok(Some(if kinds.has(WRAPPED_SURFACE) {
                "passed_with_notes"
            } else {
                "passed"
            }));
        }
        return Ok(None);
    }
    Ok((mget(fr, "failure_category") == "review_rejected").then_some("wrong_problem"))
}

/// `asks_of(fr)` as (missed, total, unchecked if said).
fn asks_tally(fr: &Value) -> R<Option<(PInt, PInt, Option<PInt>)>> {
    if !is_map(fr) {
        return Ok(None);
    }
    let caveats = items_of(mget(fr, "requirement_caveats"))?;
    let Some(measured) = caveats
        .iter()
        .find(|c| is_map(c) && mget(c, "kind") == MEASURED_VERDICT)
    else {
        return Ok(None);
    };
    let got = mget(measured, "asks");
    if is_map(got) && int_or0(mget(got, "total"))?.v > 0 {
        let missed = int_or0(mget(got, "missed"))?;
        let total = int_or0(mget(got, "total"))?;
        let unchecked = if int_or0(mget(got, "unchecked"))?.truthy() {
            Some(py_int(mget(got, "unchecked"))?)
        } else {
            None
        };
        return Ok(Some((missed, total, unchecked)));
    }
    let mut typed = 0;
    for r in items_of(mget(measured, "missed"))? {
        if is_map(&r)
            && s_or(mget(&r, "key")).starts_with("asked_")
            && !s_or(mget(&r, "label")).starts_with("Our default")
        {
            typed += 1;
        }
    }
    Ok((typed > 0).then(|| (PInt::of(typed), PInt::of(0), None)))
}

fn int_value(p: &PInt) -> Value {
    if (-(1_i128 << 53)..=(1_i128 << 53)).contains(&p.v) && p.text.len() < 40 {
        json!(i64::try_from(p.v).unwrap_or(0))
    } else {
        json!({"$int": p.text})
    }
}

/// `asks_of(fr)`.
pub fn asks_of(fr: Option<serde_json::Value>) -> Result<Option<serde_json::Value>, String> {
    let fr = fr.unwrap_or(Value::Null);
    Ok(asks_tally(&fr)?.map(|(missed, total, unchecked)| {
        let mut out = Map::new();
        out.insert("missed".into(), int_value(&missed));
        out.insert("total".into(), int_value(&total));
        if let Some(u) = unchecked {
            out.insert("unchecked".into(), int_value(&u));
        }
        Value::Object(out)
    }))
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
// Reviewer notes and measured rows in words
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

fn plain_rule_ids(text: &str) -> String {
    sub_str(&RULE_ID, text, "")
}

fn plan_said(text: &str) -> String {
    let mut t = text.to_string();
    if !t.contains("(from your flow conditions)")
        && !t.contains("the proposal you accepted")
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

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn every_pattern_compiles() {
        for r in [
            &VERDICT_TOKEN,
            &PROCESS_WORDS,
            &EVIDENCE,
            &SNAKE,
            &SPACE_RUN,
            &SPACE_PUNCT,
            &RULE_ID,
            &THINGS_ASKED,
            &ONE_ELEMENT,
        ] {
            assert!(r.is_match("probe").is_ok());
        }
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
        assert_eq!(engineering_text::plain(r"$$\frac{1}{2}\rho U^2$$"), "½ρU²");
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
