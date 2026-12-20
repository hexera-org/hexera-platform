//! Python built-in semantics that ported code has to keep, in one place.
//!
//! Values arrive as `serde_json::Value` in rust-anything's recording encoding: plain JSON, plus
//! one-key `$` markers for what JSON cannot hold (`$tuple`, `$set`, `$dict`, `$bytes`, `$int`,
//! `$num`, `$object`, `$path`, `$utf16`). Every helper here answers what CPython 3.12 answers for
//! the value the encoding stands for.

#![forbid(unsafe_code)]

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
    let sci = format!("{x:e}"); // shortest digits: "-1.5e-7", "1e16"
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
            let digit = |j: Option<usize>| j.and_then(|j| b.get(j)).is_some_and(u8::is_ascii_digit);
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

/// The marker name and payload of a one-key `$` object, or `None` for any other value.
pub fn marker(v: &Value) -> Option<(&str, &Value)> {
    match v {
        Value::Object(m) if m.len() == 1 => {
            let (k, inner) = m.iter().next()?;
            k.starts_with('$').then_some((k.as_str(), inner))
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

#[cfg(test)]
mod tests {
    use super::*;
    use serde_json::json;

    #[test]
    fn float_repr_matches_python() {
        let cases = [
            (1e16, "1e+16"),
            (1e15, "1000000000000000.0"),
            (123456789012345678.0, "1.2345678901234568e+17"),
            (1.5e-7, "1.5e-07"),
            (0.0001, "0.0001"),
            (0.00001, "1e-05"),
            (1.0 / 3.0, "0.3333333333333333"),
            (5e-324, "5e-324"),
            (-1.0, "-1.0"),
            (100.0, "100.0"),
            (-0.0, "-0.0"),
        ];
        for (x, want) in cases {
            assert_eq!(repr_float(x), want, "{x}");
        }
    }

    #[test]
    fn repr_matches_python() {
        let v = json!([1, "a", null, true, 1.5, {"k": "v"}, "it's", "q\"q", "b'\"", "\n\u{0}é😀\u{200b}\u{a0}"]);
        assert_eq!(
            repr(&v),
            r#"[1, 'a', None, True, 1.5, {'k': 'v'}, "it's", 'q"q', 'b\'"', '\n\x00é😀\u200b\xa0']"#
        );
        assert_eq!(repr(&json!({"$tuple": [1]})), "(1,)");
        assert_eq!(repr(&json!({"$set": []})), "set()");
        assert_eq!(
            repr(&json!({"$bytes": [97, 39, 34, 10, 0, 128]})),
            r#"b'a\'"\n\x00\x80'"#
        );
    }

    #[test]
    fn truthiness() {
        for v in [
            json!(null),
            json!(0),
            json!(0.0),
            json!(""),
            json!([]),
            json!({}),
            json!({"$num": "-0"}),
            json!({"$tuple": []}),
        ] {
            assert!(!truthy(&v), "{v}");
        }
        for v in [
            json!(1),
            json!("x"),
            json!([0]),
            json!({"$num": "NaN"}),
            json!({"$int": "99999999999999999999"}),
        ] {
            assert!(truthy(&v), "{v}");
        }
    }

    #[test]
    fn iteration() {
        assert_eq!(
            iterate(&json!({"a": 1, "b": 2})).unwrap(),
            vec![json!("a"), json!("b")]
        );
        assert_eq!(iterate(&json!("xy")).unwrap(), vec![json!("x"), json!("y")]);
        assert_eq!(
            iterate(&json!(true)).unwrap_err(),
            "TypeError: 'bool' object is not iterable"
        );
    }

    #[test]
    fn whitespace_and_floats() {
        assert_eq!(collapse_ws(" a\u{1c}b \u{3000}c\n"), "a b c");
        assert_eq!(parse_float(" 1_000 "), Some(1000.0));
        assert_eq!(parse_float("1__0"), None);
    }

    #[test]
    fn end_anchor_allows_a_final_newline() {
        assert_eq!(re_pattern(r"^a$", false), r"^a(?=\n?\z)");
        assert_eq!(re_pattern(r"[\s_]", true), r"[\s\x1c-\x1f_]");
    }
}
