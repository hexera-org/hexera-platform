//! The Rust port of `src/meshpipeline/contracts/shell_thickness.py` (SURF-4): a shell's wall thickness read from the
//! user's own words with one fixed word table. The module's regexes run as CPython 3.12's `re` runs them: `\d`,
//! `\w`/`\b` kept to Unicode 15.0, `\s` as `str.isspace`, and IGNORECASE with `_sre`'s extra cases (k and U+212A, s
//! and U+17F, i and U+130/U+131, µ/μ/Μ one letter), in a character class too. `ThicknessReading`, `read_text` and
//! `read` stay in Python (a frozen dataclass); `read_text_data` and `read_data` are their plain-data adapters.

#![forbid(unsafe_code)]

use std::sync::OnceLock;

use fancy_regex::{Captures, Regex, RegexBuilder};
use ground_plane_rs::port::{dict, type_name};
use measured_setup_rs::port::{float, g, iterate};
use serde_json::{Value, json};
use vocabulary_rs::port::str_or_empty;

/// `_UNITS`: millimetres per unit, by the words a user writes it in (in the dict's order).
const UNITS: &str = "mm=1 millimeter=1 millimeters=1 millimetre=1 millimetres=1 cm=10 centimeter=10 centimeters=10 \
    centimetre=10 centimetres=10 m=1000 meter=1000 meters=1000 metre=1000 metres=1000 in=25.4 inch=25.4 inches=25.4 \
    \"=25.4 thou=0.0254 mil=0.0254 mils=0.0254 um=0.001 µm=0.001 μm=0.001 micron=0.001 microns=0.001";
const MIN_MM: f64 = 1e-4;
const MAX_MM: f64 = 1000.0;

const NUM: &str = r"(?P<num>\d+(?:[.,]\d+)?|\.\d+)";
const END: &str = concat!(
    r"(?![A-Za-z0-9µμ])(?!\s*(?:s|sec|secs|seconds?|ms|min|k|c|f|deg|degrees?|hz|khz|n|kn|pa|kpa|mpa|gpa|bar|kg|g|",
    r"elements?|nodes?|cells?|layers?|parts?|x)\b)(?!\s*[%°])"
);
const JOIN: &str =
    r"(?:\s*(?:of|is|was|at|to|about|around|approx\.?|approximately|roughly|~|=|:|-)\s*|\s+){1,3}";
const KEY: &str = r"(?:wall\s+thickness|sheet\s+thickness|plate\s+thickness|shell\s+thickness|material\s+thickness|thickness|thk\.?)";
const GAUGE: &str = r"(?:gauge|gage)";
const NOUN: &str = r"(?:wall|sheet|plate|gauge|gage)";

const DIGIT: &str = r"[\p{Nd}&&\p{age:15.0}]";
const WORD: &str = r"[\p{L}\p{N}_&&\p{age:15.0}]";
const SPACE_IN_CLASS: &str = r"\s\x{1C}-\x{1F}";

// ------------------------------------------------------------------------------------------------
// Python's text rules (CPython 3.12, Unicode 15.0)

/// The characters `_sre` matches for one pattern character (with re.IGNORECASE: those whose simple lowercase is its
/// lowercase, and `re._casefix`'s extra cases), each as `\x{..}`.
fn cases(c: char, ignorecase: bool) -> String {
    let all: Vec<char> = match c.to_ascii_lowercase() {
        _ if !ignorecase => vec![c],
        'k' => vec!['k', 'K', '\u{212A}'],
        's' => vec!['s', 'S', '\u{17F}'],
        'i' => vec!['i', 'I', '\u{130}', '\u{131}'],
        lo if lo.is_ascii_alphabetic() => vec![lo, lo.to_ascii_uppercase()],
        '\u{B5}' | '\u{3BC}' | '\u{39C}' => vec!['\u{B5}', '\u{3BC}', '\u{39C}'],
        _ => vec![c],
    };
    all.iter()
        .map(|x| format!("\\x{{{:X}}}", *x as u32))
        .collect()
}

/// A Python character class (its `[` taken) as a fancy-regex one; a `\d` in it is added as an alternative, since
/// Unicode 15.0's digits are an intersection.
fn class(chars: &mut std::iter::Peekable<std::str::Chars>, ignorecase: bool) -> String {
    let (mut items, mut digit) = (String::new(), false);
    while let Some(mut c) = chars.next() {
        match c {
            ']' => break,
            '\\' => match chars.next() {
                Some('s') => {
                    items.push_str(SPACE_IN_CLASS);
                    continue;
                }
                Some('d') => {
                    digit = true;
                    continue;
                }
                e => c = e.unwrap_or('\\'),
            },
            _ => {}
        }
        let mut ahead = chars.clone();
        match (ahead.next(), ahead.next()) {
            (Some('-'), Some(hi)) if hi != ']' => {
                chars.nth(1);
                items.push_str(&format!("{}-{}", cases(c, false), cases(hi, false)));
                for x in (c..=hi).filter(char::is_ascii_alphabetic) {
                    items.push_str(&cases(x, ignorecase));
                }
            }
            _ => items.push_str(&cases(c, ignorecase)),
        }
    }
    if digit {
        format!("(?:[{items}]|{DIGIT})")
    } else {
        format!("[{items}]")
    }
}

/// A Python pattern (the subset this module writes) as a fancy-regex one with Python's classes and case rules. `$`
/// is written `\z`: each pattern here that has one ends `\s*$`, which matches before a final newline exactly when it
/// matches at the end.
fn translate(pattern: &str, ignorecase: bool) -> String {
    let mut out = String::new();
    let mut chars = pattern.chars().peekable();
    while let Some(c) = chars.next() {
        match c {
            '\\' => out.push_str(&match chars.next() {
                Some('d') => DIGIT.to_owned(),
                Some('s') => format!("[{SPACE_IN_CLASS}]"),
                Some('w') => WORD.to_owned(),
                Some('b') => format!("(?:(?<={WORD})(?!{WORD})|(?<!{WORD})(?={WORD}))"),
                e => cases(e.unwrap_or('\\'), false),
            }),
            '[' => out.push_str(&class(&mut chars, ignorecase)),
            '$' => out.push_str(r"\z"),
            '(' if chars.next_if_eq(&'?').is_some() => {
                out.push_str("(?");
                // a group's name is copied as it is
                if chars.peek() == Some(&'P') {
                    for n in chars.by_ref() {
                        out.push(n);
                        if n == '>' {
                            break;
                        }
                    }
                }
            }
            c if ignorecase && (c.is_ascii_alphabetic() || matches!(c, 'µ' | 'μ')) => {
                out.push_str(&format!("[{}]", cases(c, true)))
            }
            c => out.push(c),
        }
    }
    out
}

fn compile(pattern: &str, ignorecase: bool) -> Regex {
    RegexBuilder::new(&translate(pattern, ignorecase))
        .backtrack_limit(usize::MAX)
        .build()
        // INFALLIBLE: every pattern is a constant of this file, compiled on first use by every recorded case.
        .unwrap_or_else(|e| unreachable!("{e}"))
}

fn units() -> impl Iterator<Item = (&'static str, f64)> {
    UNITS
        .split_whitespace()
        .filter_map(|p| p.split_once('='))
        .map(|(u, per)| (u, per.parse().unwrap_or(f64::NAN)))
}

/// `_UNIT`: the units longest first (a stable sort, so a tie keeps the table's order).
fn unit() -> String {
    let mut all: Vec<&str> = units().map(|(u, _)| u).collect();
    all.sort_by_key(|u| std::cmp::Reverse(u.chars().count()));
    format!("(?P<unit>{})", all.join("|"))
}

/// `_FORMS`, in the order they are tried at each place in the text.
fn forms() -> &'static [Regex] {
    static R: OnceLock<Vec<Regex>> = OnceLock::new();
    R.get_or_init(|| {
        let u = unit();
        vec![
            compile(
                &format!(r"{NUM}\s*{u}?[\s-]*(?:thick(?:ness)?|thk)\b"),
                true,
            ),
            compile(&format!(r"\b{KEY}{JOIN}{NUM}\s*{u}?{END}"), true),
            compile(&format!(r"\b{GAUGE}{JOIN}{NUM}\s*{u}{END}"), true),
            compile(
                &format!(r"{NUM}\s*{u}[\s-]+{NOUN}\b(?!\s+(?:elements?|mesh|size))"),
                true,
            ),
            compile(
                &format!(r"(?<![A-Za-z0-9_])t\s*=\s*{NUM}\s*{u}?{END}"),
                false,
            ),
        ]
    })
}

fn bare_gauge() -> &'static Regex {
    static R: OnceLock<Regex> = OnceLock::new();
    R.get_or_init(|| {
        let units: Vec<&str> = units().map(|(u, _)| u).collect();
        let p = format!(
            r"\b(?:\d+\s*-?\s*(?:gauge|gage|ga)\b|(?:gauge|gage)\s*(?:of|is|=|:)?\s*\d+(?![\d.,]*\s*(?:{})))",
            units.join("|")
        );
        compile(&p, true)
    })
}

fn range_before() -> &'static Regex {
    static R: OnceLock<Regex> = OnceLock::new();
    R.get_or_init(|| compile(r"(?:\d\s*(?:-|–|to)\s*)$", true))
}

fn not_a_wall() -> &'static Regex {
    static R: OnceLock<Regex> = OnceLock::new();
    R.get_or_init(|| compile(r"(?:layer|coating|film|paint|plating)\s*$", true))
}

fn regex_error(e: fancy_regex::Error) -> String {
    format!("RuntimeError: {e}")
}

fn space(c: char) -> bool {
    c.is_whitespace() || ('\u{1C}'..='\u{1F}').contains(&c)
}

/// `" ".join(text.split())`.
fn one_line(s: &str) -> String {
    s.split(space)
        .filter(|w| !w.is_empty())
        .collect::<Vec<_>>()
        .join(" ")
}

/// Python's type name, with the bindings' markers for a big int and a float read as theirs.
fn py_type(v: &Value) -> &'static str {
    match v.as_object() {
        Some(m) if m.len() == 1 && m.contains_key("$int") => "int",
        Some(m) if m.len() == 1 && m.contains_key("$num") => "float",
        _ => type_name(v),
    }
}

/// `for x in v`, with Python's TypeError for a number.
fn items(v: &Value) -> Result<Vec<Value>, String> {
    match py_type(v) {
        t @ ("int" | "float") => Err(format!("TypeError: '{t}' object is not iterable")),
        _ => iterate(v),
    }
}

/// `str(v or "").strip()` is not empty.
fn said_something(v: &Value) -> Result<bool, String> {
    Ok(!str_or_empty(v)?.trim_matches(space).is_empty())
}

// ------------------------------------------------------------------------------------------------

/// A `ThicknessReading`'s fields.
#[derive(Default)]
struct Reading {
    mm: Option<f64>,
    quote: String,
    others_mm: Vec<f64>,
    unread: String,
}

impl Reading {
    fn data(self) -> Value {
        json!({ "mm": self.mm, "quote": self.quote, "others_mm": self.others_mm, "unread": self.unread })
    }
}

/// `_mm`.
fn to_mm(num: &str, unit: Option<&str>) -> Option<f64> {
    let value = float(&json!(num.replace(',', ".")))?;
    // `str.lower()`: a unit's letters are ASCII, µ/μ/Μ, ſ, İ and ı, which Rust lowers as Python does
    let unit = unit.unwrap_or("mm").to_lowercase();
    let per = units().find(|(u, _)| *u == unit).map_or(1.0, |(_, f)| f);
    let mm = value * per;
    if (MIN_MM..=MAX_MM).contains(&mm) {
        g(mm, 6).parse().ok()
    } else {
        None
    }
}

fn found_in(r: &Regex, text: &str) -> Result<bool, String> {
    r.is_match(text).map_err(regex_error)
}

/// One match of a form, taken or passed over as `read_text` does.
fn look(
    m: &Captures,
    said: &str,
    taken: &mut Vec<(usize, usize)>,
    unread: &mut String,
    found: &mut Vec<(usize, f64, String)>,
) -> Result<(), String> {
    let (whole, num) = (m.get(0), m.name("num"));
    let (Some(whole), Some(num)) = (whole, num) else {
        return Ok(());
    };
    let at = num.start();
    if taken.iter().any(|&(a, b)| a <= at && at < b) {
        return Ok(());
    }
    let quote = one_line(whole.as_str());
    taken.push((whole.start(), whole.end()));
    if found_in(range_before(), &said[..at])? {
        if unread.is_empty() {
            *unread = format!("a range ({quote})");
        }
        return Ok(());
    }
    if found_in(not_a_wall(), &said[..whole.start()])? {
        return Ok(());
    }
    match to_mm(num.as_str(), m.name("unit").map(|u| u.as_str())) {
        None if unread.is_empty() => *unread = quote,
        None => {}
        Some(mm) => found.push((whole.start(), mm, quote)),
    }
    Ok(())
}

/// `read_text`.
fn read_text(text: &Value) -> Result<Reading, String> {
    let said = str_or_empty(text)?;
    let (mut found, mut unread, mut taken) = (Vec::new(), String::new(), Vec::new());
    for pattern in forms() {
        for m in pattern.captures_iter(&said) {
            look(
                &m.map_err(regex_error)?,
                &said,
                &mut taken,
                &mut unread,
                &mut found,
            )?;
        }
    }
    if unread.is_empty()
        && let Some(g) = bare_gauge().find(&said).map_err(regex_error)?
        && !taken.iter().any(|&(a, b)| a <= g.start() && g.start() < b)
    {
        unread = format!("a gauge number ({})", one_line(g.as_str()));
    }
    if found.is_empty() {
        return Ok(Reading {
            unread,
            ..Reading::default()
        });
    }
    found.sort_by(|a, b| {
        (a.0, a.1)
            .partial_cmp(&(b.0, b.1))
            .unwrap_or(std::cmp::Ordering::Equal)
            .then_with(|| a.2.cmp(&b.2))
    });
    let first = found[0].1;
    let mut others: Vec<f64> = Vec::new();
    for (_, mm, _) in &found[1..] {
        let most = if first > *mm { first } else { *mm };
        if (mm - first).abs() > 1e-9 * most && !others.contains(mm) {
            others.push(*mm);
        }
    }
    let quote = found.swap_remove(0).2;
    Ok(Reading {
        mm: Some(first),
        quote,
        others_mm: others,
        unread,
    })
}

/// Port of `read_text_data`: `read_text` as plain data.
pub fn read_text_data(text: Value) -> Result<Value, String> {
    Ok(read_text(&text)?.data())
}

/// Port of `read_data`: `read` as plain data - the newest text that names a thickness.
pub fn read_data(texts: Value) -> Result<Value, String> {
    let mut kept = Vec::new();
    for t in items(&texts)? {
        if said_something(&t)? {
            kept.push(t);
        }
    }
    let mut unread = String::new();
    for text in kept.iter().rev() {
        let got = read_text(text)?;
        if got.mm.is_some() {
            if got.unread.is_empty() && !unread.is_empty() {
                return Ok(Reading { unread, ..got }.data());
            }
            return Ok(got.data());
        }
        if unread.is_empty() {
            unread = got.unread;
        }
    }
    Ok(Reading {
        unread,
        ..Reading::default()
    }
    .data())
}

/// Port of `texts_of`: the user's words a run carries, oldest first.
pub fn texts_of(state: Option<Value>) -> Result<Vec<String>, String> {
    let state = state.unwrap_or(Value::Null);
    let empty = serde_json::Map::new();
    let s = if str_or_empty(&state)?.is_empty() {
        &empty
    } else {
        dict(&state).ok_or_else(|| {
            format!(
                "AttributeError: '{}' object has no attribute 'get'",
                py_type(&state)
            )
        })?
    };
    let get = |k: &str| s.get(k).unwrap_or(&Value::Null);
    let mut out = vec![str_or_empty(get("request_txt"))?];
    let notes = get("user_notes");
    if !str_or_empty(notes)?.is_empty() {
        for n in items(notes)? {
            if let Some(n) = dict(&n) {
                out.push(str_or_empty(n.get("text").unwrap_or(&Value::Null))?);
            }
        }
    }
    Ok(out
        .into_iter()
        .filter(|t| !t.trim_matches(space).is_empty())
        .collect())
}

/// Port of `words`: a thickness as it is said, "1.2 mm".
pub fn words(mm: Value) -> Result<String, String> {
    let x = match &mm {
        Value::Object(m) if m.len() == 1 && m.contains_key("$int") => {
            let big: f64 = m["$int"].as_str().unwrap_or("").parse().unwrap_or(f64::NAN);
            if big.is_infinite() {
                return Err("OverflowError: int too large to convert to float".into());
            }
            big
        }
        // `float()` keeps an ASCII character as it is and strips only ASCII spaces: U+1C..U+1F are never read
        Value::String(s) => float(&mm)
            .filter(|_| !s.contains(|c| ('\u{1C}'..='\u{1F}').contains(&c)))
            .ok_or_else(|| {
                let r = str_or_empty(&json!([s])).unwrap_or_default();
                format!(
                    "ValueError: could not convert string to float: {}",
                    &r[1..r.len() - 1]
                )
            })?,
        other => float(other).ok_or_else(|| {
            format!(
                "TypeError: float() argument must be a string or a real number, not '{}'",
                py_type(other)
            )
        })?,
    };
    Ok(format!("{} mm", g(x, 4)))
}
