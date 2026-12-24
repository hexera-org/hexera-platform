//! The reader's rules and their words, shared by `check` and the exports (and by standard-lines-rs).

use num_bigint::BigInt;
use num_traits::FromPrimitive;
use serde_json::{Map, Value, json};
use turn_rs::port::carry::{call, out_err, relone, unlone};

use super::difflib;
use super::text::{self, Rx, first, float_of, group, strip, words};
use crate::rx;

pub type R<T> = Result<T, String>;

// ------------------------------------------------------------------------------------------------
// Python's values

/// A dict as the bindings carry one.
pub fn dict(v: &Value) -> Option<&Map<String, Value>> {
    ground_plane_rs::port::dict(v)
}

/// `d.get(key)` (None for no such key or no dict).
pub fn get<'a>(v: &'a Value, key: &str) -> &'a Value {
    static NONE: Value = Value::Null;
    dict(v).and_then(|m| m.get(key)).unwrap_or(&NONE)
}

pub fn truthy(v: &Value) -> bool {
    vocabulary_rs::port::truthy(v)
}

/// `str(v or "")`.
pub fn text_of(v: &Value) -> R<String> {
    turn_rs::port::str_or_empty(v)
}

/// `str(v)`.
pub fn py_str(v: &Value) -> R<String> {
    turn_rs::port::py_str(v)
}

/// `repr(v)`.
pub fn repr(v: &Value) -> R<String> {
    let list = py_str(&json!([v]))?;
    Ok(list[1..list.len() - 1].to_owned())
}

/// `" ".join(str(v or "").split())`.
pub fn one_line(v: &Value) -> R<String> {
    Ok(words(&text_of(v)?).join(" "))
}

/// A float as the bindings carry it.
pub fn num(x: f64) -> Value {
    match x {
        _ if x.is_nan() => json!({"$num": "NaN"}),
        _ if x.is_infinite() => json!({"$num": if x > 0.0 { "Infinity" } else { "-Infinity" }}),
        _ if x == 0.0 && x.is_sign_negative() => json!({"$num": "-0"}),
        _ => json!(x),
    }
}

/// `_f`: a finite float the value reads as, else None (a bool is none); `float()`'s OverflowError (an int past the
/// floats) is not caught there, so it is raised.
pub fn f(v: &Value) -> R<Option<f64>> {
    if v.is_boolean() {
        return Ok(None);
    }
    match turn_rs::port::number(v) {
        Ok(x) => Ok(Some(x).filter(|x| x.is_finite())),
        Err(e) if e.starts_with("OverflowError") => Err(e),
        Err(_) => Ok(None),
    }
}

/// A number of the set these rules made (a float or None).
pub fn own(v: &Value) -> Option<f64> {
    v.as_f64()
}

/// `x in UNITS_MM` and its millimetres.
pub fn unit_mm(unit: &str) -> Option<f64> {
    Some(match unit {
        "mm" => 1.0,
        "cm" => 10.0,
        "m" => 1000.0,
        "in" => 25.4,
        "um" => 1e-3,
        _ => return None,
    })
}

/// `int(round(n))`, an int Python's way (halves to even).
fn int_of(n: f64) -> BigInt {
    BigInt::from_f64(n.round_ties_even()).unwrap_or_default()
}

/// An export's call: its arguments with their lone surrogates carried, `f` run on them, its answer given back as
/// Python's own, nothing carried outliving the call.
pub fn export<const N: usize>(
    mut args: [Value; N],
    f: impl FnOnce([Value; N]) -> R<Value>,
) -> R<Value> {
    let _call = call();
    for v in &mut args {
        *v = unlone(std::mem::take(v)).map_err(out_err)?;
    }
    f(args).map(relone).map_err(out_err)
}

// ------------------------------------------------------------------------------------------------
// numbers in the user's words

/// `_g`: at most 4 significant digits, no trailing zeros.
pub fn g(v: f64) -> String {
    let four: f64 = measured_setup_rs::port::g(v, 4).parse().unwrap_or(v);
    measured_setup_rs::port::g(four, 6)
}

/// `_DASHES.sub("-", t)`.
pub fn dashes(t: &str) -> String {
    t.chars()
        .map(|c| {
            if ('\u{2010}'..='\u{2015}').contains(&c) || c == '\u{2212}' {
                '-'
            } else {
                c
            }
        })
        .collect()
}

rx!(num_rx, r"(?<![\w.])(?:\d+(?:[.,]\d+)?|\.\d+)", false);
rx!(relative_rx, r"\b(?:half|quarter|twice|double)\b", true);
rx!(
    fraction_rx,
    r"(?<![\w./])(\d+)\s*/\s*(\d+)(?![\w./])",
    false
);
rx!(
    beside_rx,
    "(?<![\\w.])(\\d+\\s*/\\s*\\d+|\\d+(?:[.,]\\d+)?|\\.\\d+)[\\s-]*([a-z\u{b5}\u{3bc}]+|[\\\"\u{201d}])?",
    false
);
rx!(
    sci_rx,
    r"(?<![\w.])(\d+(?:\.\d+)?|\.\d+)\s*(?:[eE]|[x*]\s*10\s*\^?|\*\*)\s*([-+]?\d+)(?![\w.])",
    false
);
rx!(
    count_rx,
    concat!(
        r"(?<![\w.])(\d+(?:[.,]\d+)?|\.\d+)\s*(k|thousand|m|mio|mn|mln|million|millions|millionen|millones|",
        "mill\u{f3}n|millon|milioni|milione|milh\u{f5}es|milhoes|b|bn|billion|\u{4e07}|\u{5104})?(?![a-z\u{e0}-\u{ff}])"
    ),
    true
);
rx!(thousands_rx, r"(?<=\d)[,' _](?=\d{3}(?!\d))", false);
rx!(comma_pair_rx, r"(?<![\w.])(\d+),(\d+)(?![\w.])", false);

/// `_WORDS`: numbers people write as words.
pub const NUMBER_WORDS: [(&str, f64); 25] = [
    ("zero", 0.0),
    ("no", 0.0),
    ("half", 0.5),
    ("quarter", 0.25),
    ("one", 1.0),
    ("two", 2.0),
    ("twice", 2.0),
    ("double", 2.0),
    ("three", 3.0),
    ("four", 4.0),
    ("five", 5.0),
    ("six", 6.0),
    ("seven", 7.0),
    ("eight", 8.0),
    ("nine", 9.0),
    ("ten", 10.0),
    ("twelve", 12.0),
    ("fifteen", 15.0),
    ("twenty", 20.0),
    ("thirty", 30.0),
    ("forty", 40.0),
    ("fifty", 50.0),
    ("sixty", 60.0),
    ("ninety", 90.0),
    ("hundred", 100.0),
];

/// `re.search(rf"\b{w}\b", t)` for a word of letters.
pub fn has_word(t: &str, w: &str) -> bool {
    static RX: std::sync::OnceLock<Vec<(String, Rx)>> = std::sync::OnceLock::new();
    let all = RX.get_or_init(|| {
        NUMBER_WORDS
            .iter()
            .map(|(w, _)| (w.to_string(), Rx::new(&format!(r"\b{w}\b"), false)))
            .collect()
    });
    all.iter()
        .find(|(x, _)| x == w)
        .is_some_and(|(_, r)| r.found(t))
}

/// `_relative_only`: a size read off a share word alone.
pub fn relative_only(value: f64, quote: &str) -> bool {
    if !relative_rx().found(quote) {
        return false;
    }
    let digits: Vec<f64> = num_rx()
        .texts(quote)
        .iter()
        .filter_map(|m| float_of(&m.replace(',', ".")))
        .collect();
    !digits
        .iter()
        .any(|d| (d - value).abs() <= 1e-9 * 1f64.max(d.abs()))
}

/// `_norm`.
pub fn norm(t: &str) -> String {
    let t = dashes(t).replace('\u{d7}', "x").replace('\u{2019}', "'");
    words(&patch_names_rs::port::casefold(&t)).join(" ")
}

/// `_squash`.
pub fn squash(t: &str) -> String {
    norm(t)
        .chars()
        .filter(|c| *c != '_' && (*c == '.' || text::is_word(*c)))
        .collect()
}

/// `_unit_beside`: the length unit written right after `value`, or None.
pub fn unit_beside(value: f64, quote: &str) -> Option<&'static str> {
    let t = patch_names_rs::port::casefold(&dashes(quote));
    for m in beside_rx().all(&t) {
        let raw = group(&t, &m, 1).unwrap_or("");
        let num = match raw.split_once('/') {
            Some((a, b)) => {
                let (a, b) = (float_of(a)?, float_of(b)?);
                (b != 0.0).then(|| a / b)
            }
            None => float_of(&raw.replace(',', ".")),
        };
        let Some(num) = num else { continue };
        if (num - value).abs() > 1e-9 * 1f64.max(value.abs()) {
            continue;
        }
        let unit = match group(&t, &m, 2).unwrap_or("") {
            "mm" | "millimetres" | "millimeters" | "millimetre" | "millimeter" => "mm",
            "cm" => "cm",
            "um" | "\u{b5}m" | "\u{3bc}m" | "microns" | "micron" => "um",
            "inches" | "inch" | "\"" | "\u{201d}" => "in",
            "metres" | "meters" => "m",
            _ => continue,
        };
        return Some(unit);
    }
    None
}

/// `_sci`.
pub fn sci(t: &str) -> Vec<f64> {
    let t = dashes(t).replace('\u{d7}', "x");
    let mut out = Vec::new();
    for g in sci_rx().findall(&t) {
        let (Some(a), e) = (float_of(g[0]), text::ascii_digits(g[1])) else {
            continue;
        };
        // `10.0 ** int(e)`: an int too long to read (4300 digits), too large for a float, or a power past the
        // floats is Python's error, and the number is skipped
        let digits = e.trim_start_matches(['+', '-']);
        if digits.len() > 4300 {
            continue;
        }
        let Ok(n) = e.parse::<f64>() else { continue };
        if !n.is_finite() {
            continue;
        }
        let p = 10f64.powf(n);
        if p.is_infinite() {
            continue;
        }
        out.push(a * p);
    }
    out
}

/// `_counts`.
pub fn counts(t: &str) -> Vec<f64> {
    let t = thousands_rx().sub(&dashes(t), |_| String::new());
    let mut out: Vec<f64> = count_rx()
        .findall(&t)
        .iter()
        .filter_map(|g| {
            let n = float_of(&g[0].replace(',', "."))?;
            let mult =
                match patch_names_rs::port::casefold(g[1]).as_str() {
                    "k" | "thousand" => 1e3,
                    "m" | "mio" | "mn" | "mln" | "million" | "millions" | "millionen"
                    | "millones" => 1e6,
                    "mill\u{f3}n" | "millon" | "milioni" | "milione" | "milh\u{f5}es"
                    | "milhoes" => 1e6,
                    "b" | "bn" | "billion" => 1e9,
                    "\u{4e07}" => 1e4,
                    "\u{5104}" => 1e8,
                    _ => 1.0,
                };
            Some(n * mult)
        })
        .collect();
    out.extend(sci(&t));
    out.extend(numbers(&t));
    out
}

/// `_numbers`.
pub fn numbers(t: &str) -> Vec<f64> {
    let t = dashes(t);
    let mut out: Vec<f64> = fraction_rx()
        .findall(&t)
        .iter()
        .filter_map(|g| {
            let (a, b) = (float_of(g[0])?, float_of(g[1])?);
            (b != 0.0).then(|| a / b)
        })
        .collect();
    out.extend(sci(&t));
    let t = fraction_rx().sub(&t, |_| " ".into());
    out.extend(
        num_rx()
            .texts(&t)
            .iter()
            .filter_map(|m| float_of(&m.replace(',', "."))),
    );
    for g in comma_pair_rx().findall(&t) {
        out.extend([float_of(g[0]), float_of(g[1])].into_iter().flatten());
    }
    let folded = patch_names_rs::port::casefold(&t);
    out.extend(
        NUMBER_WORDS
            .iter()
            .filter(|(w, _)| has_word(&folded, w))
            .map(|(_, v)| *v),
    );
    out
}

/// `_in_quote`.
pub fn in_quote(value: f64, numbers: &[f64]) -> bool {
    numbers
        .iter()
        .any(|n| (value - n).abs() <= 1e-9 * 1f64.max(n.abs()))
}

/// `_quoted`: the quote is the user's own words.
pub fn quoted(quote: &str, said: &str, said_squashed: &str) -> bool {
    let q = norm(quote);
    let sq = squash(quote);
    !q.is_empty() && (said.contains(&q) || (sq.chars().count() >= 4 && said_squashed.contains(&sq)))
}

rx!(piece_rx, "\\n+|(?<=[.!?;\u{3002}\u{ff1b}])\\s*", false);

/// `_locate`: the user's own line nearest the quote, when it is at least `QUOTE_ALIKE` (0.9) like it.
pub fn locate(quote: &str, notes: &str) -> Option<String> {
    let q = norm(quote);
    if q.chars().count() < 6 {
        return None;
    }
    let (mut best, mut score) = (None, 0.9);
    for piece in piece_rx().split(notes) {
        let piece = words(piece).join(" ");
        if piece.is_empty() {
            continue;
        }
        let r = difflib::ratio(&q, &norm(&piece));
        if r >= score {
            (best, score) = (Some(piece), r);
        }
    }
    best
}

// ------------------------------------------------------------------------------------------------
// what fits no field (NOTE-8, NOTE-12)

rx!(
    pub mesh_words_rx,
    concat!(
        r"\b(?:elements?|nodes?|quads?|trias?|triangles?|tets?|tetrahedr\w+|hex\w*|",
        r"layers?|refine\w*|coarse\w*|jacobian|warp\w*|aspect|skew\w*|taper|washers?|",
        r"cells?|mesh|sizes?|patch(?:es)?)\b"
    ),
    true
);
rx!(
    pub around_rx,
    concat!(
        r"\b(?:export\w*|files?|formats?|decks?|units?|fluent|openfoam|nastran|abaqus|ansys|",
        r"calculix|cgns|ls-?dyna|optistruct|star-?ccm\+?|su2|numbering|ids?|offsets?|minutes?|",
        r"hours?|cost|credits?|price|delete|erase|confidential|nda)\b"
    ),
    true
);

/// `_NOT_MESH_HINTS`: what to do instead, the first that fits.
const HINTS: [(&str, &str); 9] = [
    (
        r"\b(?:delete|remove|erase|wipe)\b.*\b(?:files?|cad|models?|uploads?|data|geometry)\b",
        "deleting one file on request is not offered yet",
    ),
    (
        r"\b(?:train\w*|confidential|nda|privacy)\b",
        "how your data is kept is set for your whole organisation, not run by run",
    ),
    (
        "\\b(?:cost|credits?|price|spend\\w*|dollars?|euros?|pounds)\\b|[$\u{20ac}\u{a3}]\\s*\\d",
        "a cost limit is not a setting yet; the run costs what the mesh needs",
    ),
    (
        r"\b(?:minutes?|hours?|mins?|hrs?|seconds?|deadline)\b",
        "a time limit is not a setting yet; the run takes as long as the mesh needs",
    ),
    (
        r"\b(?:ids?|numbering)\b|\b(?:node|element|cell|grid)s?\b.*\b(?:numbers?|offset|start\w*)\b",
        "node and element numbers start at 1; an offset is not a setting yet",
    ),
    (
        r"\b(?:mm|millimet\w+|cm|centimet\w+|metres?|meters?|inch\w*|units?)\b",
        "every file is written in metres and says so",
    ),
    (
        r"\b(?:cgns|ls-?dyna|optistruct|star-?ccm\+?|su2|exodus|med|unv|radioss|\.k)\b",
        "that format is not written yet; the formats that are written are offered at download",
    ),
    (
        concat!(
            r"\b(?:export\w*|files?|formats?|decks?|fluent|openfoam|nastran|abaqus|ansys|calculix|bdf|inp|cdb|",
            r"ensight|solver)\b"
        ),
        "every solver file comes with the mesh; pick the one you want at download",
    ),
    (
        concat!(
            r"\b(?:load\w*|forces?|pressure|supports?|fixed|clamp\w*|constrain\w*|materials?|steel|alumin\w*|",
            r"modulus|densit\w*|temperature|heat|inlet|outlet|velocity|speed|turbulen\w*|k-?omega|k-?epsilon|",
            r"sst|wall functions?|boundary conditions?|reynolds|viscosit\w*)\b"
        ),
        "it is a setting of your solver, not of the mesh: set it there (every face is a named group in the files)",
    ),
];
/// `NOT_MESH_DEFAULT`.
pub const NOT_MESH_DEFAULT: &str =
    "it asks nothing of the mesh, so the mesh does not change for it";

fn hints() -> &'static [(Rx, &'static str)] {
    static H: std::sync::OnceLock<Vec<(Rx, &str)>> = std::sync::OnceLock::new();
    H.get_or_init(|| HINTS.iter().map(|(p, w)| (Rx::new(p, true), *w)).collect())
}

rx!(
    units_said_rx,
    r"\b(?:units?|dimensions?|lengths?|numbers?)\b",
    true
);
rx!(
    files_said_rx,
    r"\b(?:export\w*|files?|decks?|writ\w*|output\w*|deliver\w*)\b",
    true
);

/// `_notes_unit`: a line that only gives the notes' own unit.
pub fn notes_unit(t: &str, stated: &str) -> bool {
    unit_mm(stated).is_some() && units_said_rx().found(t) && !files_said_rx().found(t)
}

pub fn instead(quote: &str) -> &'static str {
    hints()
        .iter()
        .find(|(rx, _)| rx.found(quote))
        .map_or(NOT_MESH_DEFAULT, |(_, w)| w)
}

rx!(
    mesh_as_rx,
    r"\b(?:shell|mid-?surface|solid|fea|cfd|structural|static|modal|buckling|analysis)\b",
    true
);
rx!(
    marker_rx,
    r"^(?:\[n\d+\]\s*\(.*\)|<<<|>>>|\.\.\. \(cut here.*)$",
    false
);
rx!(
    clause_rx,
    "[.;!?\u{3002}\u{ff1b}]+\\s+|[.;!?\u{3002}\u{ff1b}]+$",
    false
);
rx!(
    lead_rx,
    "^(?:[\\s,:\\-\u{2013}]+|(?:but|and|also|then)\\b)+",
    true
);

/// `str.splitlines()`'s line ends.
fn line_end(c: char) -> bool {
    matches!(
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
    )
}

/// `str.splitlines()`.
fn splitlines(t: &str) -> Vec<&str> {
    let mut out = Vec::new();
    let mut rest = t;
    while !rest.is_empty() {
        match rest.char_indices().find(|(_, c)| line_end(*c)) {
            Some((i, c)) => {
                out.push(&rest[..i]);
                let skip = if c == '\r' && rest[i + 1..].starts_with('\n') {
                    2
                } else {
                    c.len_utf8()
                };
                rest = &rest[i + skip..];
            }
            None => {
                out.push(rest);
                rest = "";
            }
        }
    }
    out
}

/// Where `re.finditer(r"\s+".join(map(re.escape, q.split())), text, re.I)` matches: each word as `_sre` matches it
/// under IGNORECASE, the gaps one or more spaces.
fn spans_of(q: &[Vec<char>], text: &[char]) -> Vec<(usize, usize)> {
    let mut out = Vec::new();
    let mut i = 0;
    'start: while i < text.len() {
        let mut at = i;
        for (n, w) in q.iter().enumerate() {
            if n > 0 {
                let from = at;
                while at < text.len() && text::space(text[at]) {
                    at += 1;
                }
                if at == from {
                    i += 1;
                    continue 'start;
                }
            }
            for c in w {
                if at >= text.len() || text::fold_key(text[at]) != text::fold_key(*c) {
                    i += 1;
                    continue 'start;
                }
                at += 1;
            }
        }
        out.push((i, at));
        i = if at > i { at } else { i + 1 };
    }
    out
}

/// `_left_over`: the clauses no quote covers that speak of the mesh (`words`), at least `least` words, as written.
pub fn left_over(notes: &str, quotes: &[String], words_rx: &Rx, least: usize) -> Vec<String> {
    let kept: Vec<&str> = splitlines(notes)
        .into_iter()
        .filter(|l| marker_rx().match_at(strip(l), 0).is_none())
        .collect();
    let text: Vec<char> = kept.join("\n").chars().collect();
    let mut mask = vec![false; text.len()];
    let mut qs: Vec<String> = Vec::new();
    for q in quotes {
        let one = words(q).join(" ");
        if !strip(q).is_empty() && !qs.contains(&one) {
            qs.push(one);
        }
    }
    for q in &qs {
        let ws: Vec<Vec<char>> = words(q).iter().map(|w| w.chars().collect()).collect();
        for (s, e) in spans_of(&ws, &text) {
            mask[s..e].iter_mut().for_each(|m| *m = true);
        }
    }
    let mut runs = Vec::new();
    let mut start = None;
    for i in 0..=text.len() {
        let free = i < text.len() && !mask[i] && text[i] != '\n';
        match (free, start) {
            (true, None) => start = Some(i),
            (false, Some(s)) => {
                runs.push(text[s..i].iter().collect::<String>());
                start = None;
            }
            _ => {}
        }
    }
    let mut out: Vec<String> = Vec::new();
    for run in &runs {
        for piece in clause_rx().split(run) {
            let cut = lead_rx().sub(strip(piece), |_| String::new());
            let piece = strip(&cut).trim_matches([' ', ',', ':', '-', '\u{2013}']);
            if words(piece).len() >= least
                && words_rx.found(piece)
                && !mesh_as_rx().found(piece)
                && !out.iter().any(|o| o == piece)
            {
                out.push(first(piece, 400).to_owned());
            }
        }
    }
    out
}

// ------------------------------------------------------------------------------------------------
// the value being replaced (NOTE-7)

rx!(
    replaced_rx,
    concat!(
        r"\b(?:instead\s+of|rather\s+than|in\s+place\s+of|replacing|not)\s+(?:the\s+|a\s+|an\s+|your\s+|our\s+)?",
        r"(?:(?:current|planned|proposed|suggested|default|usual|old|original|earlier)\s+)?",
        r"(\d+(?:[.,]\d+)?\s*(?:k|thousand|m|mio|mn|million|millions)?)(?![\w.])"
    ),
    true
);
rx!(
    from_to_rx,
    concat!(
        r"\bfrom\s+(\d+(?:[.,]\d+)?\s*(?:k|thousand|m|mio|mn|million|millions)?)\s+(?:[a-z]+\s+){0,2}?to\s+",
        r"(\d+(?:[.,]\d+)?\s*(?:k|thousand|m|mio|mn|million|millions)?)(?![\w.])"
    ),
    true
);
rx!(clause_end_rx, r"[.;:!?\n]|,\s", false);
rx!(letters_rx, r"[a-z]+", false);

const CHANGE_WORDS: &str = "change changed changes changing go goes going went move moved moving switch switched \
    switching reduce reduced reducing increase increased increasing decrease decreased decreasing drop dropped dropping \
    raise raised raising lower lowered lowering bump bumped cut cutting bring brought take took adjust adjusted update \
    updated modify modified alter altered up down back";
const RANGE_WORDS: &str = "range ranges ranging ranged vary varies varying varied anywhere span spans spanning grade graded grading";

fn among(list: &str, w: &str) -> bool {
    list.split(' ').filter(|x| !x.is_empty()).any(|x| x == w)
}

/// `replaced_numbers`.
pub fn replaced(quote: &str) -> Vec<f64> {
    let t = dashes(quote);
    let mut out = Vec::new();
    for m in replaced_rx().all(&t) {
        out.extend(counts(group(&t, &m, 1).unwrap_or("")));
    }
    for m in from_to_rx().all(&t) {
        let start = m[0].map_or(0, |(s, _)| s);
        let pieces = clause_end_rx().split(&t[..start]);
        let clause = pieces.last().copied().unwrap_or("");
        let folded = patch_names_rs::port::casefold(clause);
        let before = letters_rx().texts(&folded);
        if before.last().is_some_and(|w| among(RANGE_WORDS, w)) {
            continue;
        }
        let (old, new) = (
            counts(group(&t, &m, 1).unwrap_or("")),
            counts(group(&t, &m, 2).unwrap_or("")),
        );
        let goes_down = !old.is_empty() && !new.is_empty() && old[0] > new[0];
        if before.iter().any(|w| among(CHANGE_WORDS, w)) || goes_down {
            out.extend(old);
        }
    }
    out
}

// ------------------------------------------------------------------------------------------------
// a clause that asks nothing (NOTE-8)

const FILLER_WORDS: &str = "a about all also am and any anything are as at be been but by can could did do does doing \
    done else even every everything for from go going good great had has have here i i'd i'm id im in is it it's its \
    just keep let let's lets like look looking looks me more my nice no nothing now of ok okay on only or other \
    otherwise our perfect please really rest right same seem seems so sound sounds still sure than that that's thats \
    the them then there these thing things this those to too us very was we well were what whatever which with yes \
    yeah yep you your agree agreed approve approved fine correct cool lovely excellent awesome happy thanks thank \
    cheers proceed continue carry ahead stay stays remain remains want wanted should would will can't cannot don't dont";
const AMOUNT_WORDS: &str = "cell cells element elements node nodes count counts number numbers amount total mesh meshes budget";
const RESTRAINT_WORDS: &str = "not too overly overdo overdoes overdoing overdid overdone overboard crazy mad wild nuts \
    insane silly excessive excessively extreme extremely huge enormous massive giant reasonable reasonably sensible \
    sensibly sane moderate moderately modest manageable lot lots much many try trying tried careful mindful avoid \
    light lean bloated";
const OPENER_WORDS: &str = "i i'd id i'm im we we'd want wanted would like need needs needed the a an my our this that it \
    its for to be is please so mesh meshes meshed meshing make made let let's lets should could can will just";

rx!(
    mesh_terms_rx,
    concat!(
        r"\b(?:mesh\w*|cells?|elements?|nodes?|sizes?|sized|layers?|prism\w*|inflation|y\+|yplus|",
        r"wall|walls|boundary|grid|resolution|resolve\w*|refine\w*|finer|coarser|coarse|detail\w*|",
        r"quality|skew\w*|orthogonal\w*|aspect|jacobian|warp\w*|quads?|trias?|triangles?|tets?|hex\w*|",
        r"gaps?|thickness|edges?|growth|count|budget)\b"
    ),
    true
);
rx!(
    nothing_clause_rx,
    r"[,.;:!?()]+|\s+-\s+|\b(?:and|but)\b",
    false
);
rx!(digit_rx, r"\d", false);
rx!(word_rx, r"[a-z][a-z']*", false);

fn restraint(ws: &[&str]) -> bool {
    ws.iter().any(|w| among(RESTRAINT_WORDS, w))
        && ws
            .iter()
            .all(|w| among(FILLER_WORDS, w) || among(RESTRAINT_WORDS, w) || among(AMOUNT_WORDS, w))
}

fn opener(ws: &[&str]) -> bool {
    ws.iter().any(|w| w.starts_with("mesh")) && ws.iter().all(|w| among(OPENER_WORDS, w))
}

/// `asks_nothing`.
pub fn nothing(t: &str) -> bool {
    let t = norm(t).replace('\u{2019}', "'");
    let clauses: Vec<&str> = nothing_clause_rx()
        .split(&t)
        .into_iter()
        .filter(|c| !strip(c).is_empty())
        .collect();
    if clauses.is_empty() {
        return false;
    }
    for c in clauses {
        if digit_rx().found(c)
            || NUMBER_WORDS
                .iter()
                .any(|(w, _)| *w != "no" && has_word(c, w))
        {
            return false;
        }
        let ws = word_rx().texts(c);
        if ws.is_empty() {
            return false;
        }
        if !mesh_terms_rx().found(c) && ws.iter().all(|w| among(FILLER_WORDS, w)) {
            continue;
        }
        if opener(&ws) {
            continue;
        }
        if !restraint(&ws) {
            return false;
        }
    }
    true
}

// ------------------------------------------------------------------------------------------------
// the shell's element kind (NOTE-11, NOTE-28)

const TRIA: &str = r"(?:triangles?|triangular|trias?|tris?)";
const QUAD: &str = r"(?:quads?|quadrilaterals?)";

rx!(
    no_kind_rx,
    r"\b(?:no|without|avoid|zero|never|not)\s+(?:\w+\s+){0,2}?(tri\w*|quad\w*)",
    true
);
rx!(
    said_triangles_rx,
    format!(
        concat!(
            r"\b(?:{t}\s+(?:elements?\s+|mesh\s+)?only|only\s+{t}|all[- ]{t}|(?:tria|tri|triangle|triangular)\s+",
            r"(?:shell\s+)?mesh(?:es|ing)?|no\s+{q}|without\s+{q}|avoid\s+{q}|",
            r"(?:shell\s+)?elements?\s*(?:[:=]|are|as)\s*{t}|use\s+{t})\b"
        ),
        t = TRIA,
        q = QUAD
    ),
    true
);
rx!(
    said_quads_rx,
    format!(
        concat!(
            r"\b(?:{q}\s+(?:elements?\s+|mesh\s+)?only|only\s+{q}|all[- ]{q}|pure\s+{q}|no\s+{t}|",
            r"without\s+{t}|avoid\s+{t}|(?:shell\s+)?elements?\s*(?:[:=]|are|as)\s*{q}|use\s+(?:only\s+)?{q})\b"
        ),
        t = TRIA,
        q = QUAD
    ),
    true
);
rx!(
    prefer_quads_rx,
    format!(
        concat!(
            r"\b(?:(?:mostly|mainly|largely|predominantly|primarily|preferably|ideally|prefer(?:red|ably)?)\s+",
            r"(?:4[- ]node\s+)?{q}|{q}[- ]dominant|{q}\s+(?:are\s+)?(?:preferred|where(?:ver)?\s+possible|",
            r"as\s+much\s+as\s+possible|mostly|first)|(?:a\s+few|some|occasional|fewest)\s+{t}|{t}\s+(?:only\s+)?",
            r"(?:where|when|if)\s+(?:they(?:'re|\s+are)?\s+|it\s+is\s+|it's\s+)?(?:needed|necessary|required|",
            r"unavoidable|better|fit|fits|fitting|suit|suits|appropriate|a\s+quad\s+(?:can(?:no|')?t|cannot|would|",
            r"does(?:n't|\s+not)))\w*)"
        ),
        t = TRIA,
        q = QUAD
    ),
    true
);

/// `prefers_quads`.
pub fn prefers(t: &str) -> bool {
    prefer_quads_rx().found(t)
}

/// `PREFERRED_WORDS`.
pub const PREFERRED_WORDS: &str = "shell elements: mostly quads, triangles where they fit better";

/// `_kind_said`.
pub fn kind_said(what: &str, quote: &str) -> String {
    let shell = what == "quads_only" || what == "triangles_only";
    if shell && prefers(quote) {
        return "quads_only".into();
    }
    match no_kind_rx().search(quote) {
        Some(m) if shell => {
            let word = group(quote, &m, 1).unwrap_or("").to_lowercase();
            if word.starts_with("tri") {
                "quads_only"
            } else {
                "triangles_only"
            }
            .into()
        }
        _ => what.into(),
    }
}

/// `kind_words`: the words a shell element-kind row says.
pub fn kind_row_words(want: &str, quote: &str) -> R<String> {
    // `shell_requirements.QUADS_PREFERRED` is on: quads are held strictly only where `STRICT_KIND` says so
    if want == "quads" && (prefers(quote) || !strict_kind_rx().found(quote)) {
        return Ok(PREFERRED_WORDS.into());
    }
    match want {
        "quads" => Ok("shell elements: quads only, no triangles".into()),
        "triangles" => Ok("shell elements: triangles only".into()),
        _ => Err(format!("KeyError: {}", repr(&json!(want))?)),
    }
}

rx!(
    strict_kind_rx,
    concat!(
        r"\b(?:at\s+all|no\s+exceptions?|without\s+(?:any\s+)?exceptions?|strict(?:ly)?|must|never|",
        r"absolutely|mandatory|required|exclusively|pure(?:ly)?|(?:zero|0)\s+tri\w*)\b|100\s*%"
    ),
    true
);

/// `kind_in_words`: "quads", "triangles" or "", the first written.
pub fn kind_in(t: &str) -> &'static str {
    if prefers(t) {
        return "quads";
    }
    match (said_quads_rx().search(t), said_triangles_rx().search(t)) {
        (Some(q), Some(r)) => {
            let start = |m: &text::Spans| m[0].map_or(0, |(s, _)| s);
            if start(&q) < start(&r) {
                "quads"
            } else {
                "triangles"
            }
        }
        (Some(_), None) => "quads",
        (None, Some(_)) => "triangles",
        (None, None) => "",
    }
}

rx!(kind_piece_rx, r"\n+|(?<=[.!?;])\s+", false);

/// `_kind_by_words`.
pub fn kind_by_words(notes: &str) -> Option<(&'static str, String)> {
    for piece in kind_piece_rx().split(notes) {
        let piece = words(piece).join(" ");
        if piece.is_empty() || piece.contains('%') || marker_rx().match_at(&piece, 0).is_some() {
            continue;
        }
        let got = kind_in(&piece);
        if !got.is_empty() {
            return Some((got, first(&piece, 400).to_owned()));
        }
    }
    None
}

// ------------------------------------------------------------------------------------------------
// the words of a row

/// `_short(quote)` of a str: whole, on one line.
pub fn short(t: &str) -> String {
    words(t).join(" ")
}

fn own_unit(unit: &str, value: f64) -> String {
    if matches!(unit, "mm" | "x_global" | "none") {
        String::new()
    } else {
        format!(
            " ({} {})",
            g(value),
            if unit == "in" { "inch" } else { unit }
        )
    }
}

/// `_size_words`.
pub fn size_words(
    what: &str,
    mm: f64,
    multiple: Option<f64>,
    unit: &str,
    value: f64,
    cells: bool,
) -> String {
    let tail = multiple.map_or_else(
        || own_unit(unit, value),
        |m| format!(" ({} x the global size)", g(m)),
    );
    let mm = g(mm);
    if cells {
        return match what {
            "global" => format!("cell size {mm} mm{tail}"),
            "min_edge" => format!("no cell smaller than {mm} mm{tail}"),
            "max_edge" => format!("no cell larger than {mm} mm{tail}"),
            "near_wall" => format!("cells of {mm} mm at the walls{tail}"),
            "thickness" => format!("wall thickness {mm} mm{tail}"),
            _ => format!(
                "cell sizes grow by at most {} from one cell to the next",
                g(value)
            ),
        };
    }
    match what {
        "global" => format!("global element size {mm} mm{tail}"),
        "min_edge" => format!("shortest element edge over {mm} mm{tail}"),
        "max_edge" => format!("longest element edge under {mm} mm{tail}"),
        "thickness" => format!("wall thickness {mm} mm{tail}"),
        "near_wall" => format!("elements of {mm} mm at the walls{tail}"),
        _ => format!(
            "sizes grow by at most {} from one element to the next",
            g(value)
        ),
    }
}

/// `_count`: 8 million, 2.5 million, 500,000.
pub fn count_said(n: f64) -> String {
    if n >= 1e6 {
        return format!("{} million", g(n / 1e6));
    }
    turn_rs::port::commas(&int_of(n))
}

/// `_count_words`.
pub fn count_words(what: &str, n: f64, cells: bool) -> String {
    let (said, noun) = (count_said(n), if cells { "cells" } else { "elements" });
    match what {
        "target" => format!("about {said} {noun}"),
        "ceiling" => format!("at most {said} {noun}"),
        _ => format!("at least {said} {noun}"),
    }
}

/// `_layer_words`.
pub fn layer_words(what: &str, value: f64, mm: Option<f64>, unit: &str) -> String {
    match what {
        "count" => {
            let n = value.trunc();
            if n == 0.0 {
                "no boundary layers".into()
            } else {
                format!(
                    "{} boundary layer{}",
                    int_of(n),
                    if n == 1.0 { "" } else { "s" }
                )
            }
        }
        "first_height" => format!(
            "first boundary layer {} mm thick{}",
            g(mm.unwrap_or(0.0)),
            own_unit(unit, value)
        ),
        "total_thickness" => format!(
            "boundary layers {} mm thick in all{}",
            g(mm.unwrap_or(0.0)),
            own_unit(unit, value)
        ),
        "growth" => format!(
            "each boundary layer at most {} times the one under it",
            g(value)
        ),
        _ => format!("y+ estimate of about {} at the walls", g(value)),
    }
}

rx!(in_place_rx, r"\b(wake|gap|region|zone|box|volume)\b", true);

/// `_local_words`.
pub fn local_words(
    where_: &str,
    what: &str,
    mm: Option<f64>,
    unit: &str,
    value: f64,
    cells: bool,
) -> String {
    let noun = if cells { "cells" } else { "elements" };
    let at = if in_place_rx().found(where_) {
        "in"
    } else {
        "at"
    };
    if what == "size" {
        return format!(
            "{noun} of {} mm {at} {where_}{}",
            g(mm.unwrap_or(0.0)),
            own_unit(unit, value)
        );
    }
    format!(
        "{} {noun} {at} {where_}",
        if what == "finer" { "finer" } else { "coarser" }
    )
}

/// A declared measure: the directions it can be limited in, its sane range, the unit shown, its plain name.
pub type Measure = (
    &'static [&'static str],
    (f64, f64),
    &'static str,
    &'static str,
);

/// `MEASURES`.
pub fn measure(name: &str) -> Option<Measure> {
    const MAX: &[&str] = &["max"];
    const MIN: &[&str] = &["min"];
    const BOTH: &[&str] = &["max", "min"];
    Some(match name {
        "aspect_ratio" => (MAX, (1.0, 1000.0), "", "aspect ratio"),
        "warpage" => (MAX, (0.0, 180.0), "\u{b0}", "warpage"),
        "jacobian" => (MIN, (0.0, 1.0), "", "Jacobian"),
        "skew" => (BOTH, (0.0, 90.0), "\u{b0}", "skew"),
        "taper" => (MAX, (0.0, 1.0), "", "taper"),
        "min_angle" => (MIN, (0.0, 180.0), "\u{b0}", "smallest corner angle"),
        "max_angle" => (MAX, (0.0, 180.0), "\u{b0}", "largest corner angle"),
        "non_orthogonality" => (MAX, (0.0, 90.0), "\u{b0}", "non-orthogonality"),
        "skewness" => (MAX, (0.0, 100.0), "", "skewness"),
        "determinant" => (MIN, (0.0, 1.0), "", "determinant"),
        "min_volume" => (MIN, (0.0, 1.0), " m\u{b3}", "cell volume"),
        "orthogonal_quality" => (MIN, (0.0, 1.0), "", "orthogonal quality"),
        _ => return None,
    })
}

/// Python's TypeError for `v["key"]` on what is no dict.
pub fn not_subscriptable(v: &Value) -> String {
    match ground_plane_rs::port::type_name(v) {
        "list" => "TypeError: list indices must be integers or slices, not str".into(),
        "tuple" => "TypeError: tuple indices must be integers or slices, not str".into(),
        "str" => "TypeError: string indices must be integers, not 'str'".into(),
        "bytes" => "TypeError: byte indices must be integers or slices, not str".into(),
        kind => format!("TypeError: '{kind}' object is not subscriptable"),
    }
}

/// `float(v)` or Python's error.
fn float_or_err(v: &Value) -> R<f64> {
    turn_rs::port::number(v)
}

/// `limit_words`: one limit in plain words.
pub fn limit_said(lim: &Value, cells: bool) -> R<String> {
    let m = dict(lim).ok_or_else(|| not_subscriptable(lim))?;
    let key = m
        .get("measure")
        .ok_or_else(|| "KeyError: 'measure'".to_string())?;
    let name_key = py_str(key)?;
    let (_d, _r, unit, name) = measure(&name_key)
        .ok_or_else(|| format!("KeyError: {}", repr(&json!(name_key)).unwrap_or_default()))?;
    let mut shape = match text_of(&json!(py_str(get(lim, "shape"))?))?.as_str() {
        "quad" => "quad ",
        "tria" => "triangle ",
        "tet" => "tetrahedron ",
        "cell" => "cell ",
        _ => "",
    };
    if name.starts_with("cell ") && shape == "cell " {
        shape = "";
    }
    let of = if cells { "cells" } else { "elements" };
    let op = m.get("op").ok_or_else(|| "KeyError: 'op'".to_string())?;
    let side = if op == "<=" { "under" } else { "over" };
    let target = m
        .get("target")
        .ok_or_else(|| "KeyError: 'target'".to_string())?;
    let mut said = format!("{shape}{name} {side} {}{unit}", g(float_or_err(target)?));
    let share_v = get(lim, "share");
    let share = if truthy(share_v) {
        float_or_err(share_v)?
    } else {
        0.0
    };
    let outer = get(lim, "outer");
    if share > 0.0 && !outer.is_null() {
        let (a, b) = (float_or_err(target)?, float_or_err(outer)?);
        let (lo, hi) = if b < a { (b, a) } else { (a, b) };
        said += &format!(
            " (up to {}% of {of} between {}{unit} and {}{unit})",
            g(100.0 * share),
            g(lo),
            g(hi)
        );
    } else if share > 0.0 {
        said += &format!(" (up to {}% of {of} may be past it)", g(100.0 * share));
    }
    Ok(said)
}

/// `empty()`.
pub fn empty_set() -> Value {
    json!({"sizes": {"global_mm": null, "min_edge_mm": null, "max_edge_mm": null, "growth": null,
                     "thickness_mm": null, "near_wall_mm": null},
           "kind": {"shell": null, "tria_percent_max": null, "order": null},
           "cells": {"target": null, "ceiling": null, "floor": null},
           "layers": {"count": null, "first_mm": null, "total_mm": null, "growth": null, "y_plus": null},
           "local": [],
           "physics": {"velocity_ms": null, "length_m": null, "nu_m2s": null, "reynolds": null, "fluid": null},
           "limits": [], "rows": []})
}

// ------------------------------------------------------------------------------------------------
// NOTE-60, NOTE-14 and the told lines

/// `COUNTS_BEFORE_MARK` and `OLD_COUNTS_BEFORE_MARK` (contracts/user_notes).
const MARKS: [&str; 2] = [
    "[the application's message just before this one named these cell counts (not the user's words): ",
    "[our message just before this one named these cell counts (not the user's words): ",
];

rx!(counted_digits_rx, r"\d[\d,]*", false);

/// `counts_before_in`.
pub fn counts_before(block: &str) -> R<Vec<f64>> {
    let Some((at, mark)) = MARKS.iter().find_map(|m| block.find(m).map(|at| (at, m))) else {
        return Ok(Vec::new());
    };
    let rest = &block[at + mark.len()..];
    let line = rest.split_once(']').map_or(rest, |(a, _)| a);
    counted_digits_rx()
        .texts(line)
        .iter()
        .map(|v| {
            let t = v.replace(',', "");
            float_of(&t).ok_or_else(|| {
                format!(
                    "ValueError: could not convert string to float: {}",
                    repr(&json!(t)).unwrap_or_default()
                )
            })
        })
        .collect()
}

/// `read_by_turn_before`.
pub fn by_turn(value: Option<f64>, quote: &str, before: &[f64]) -> Option<f64> {
    let value = value?;
    if before.is_empty() {
        return None;
    }
    for q in counts(quote) {
        if q >= 1_000.0 {
            continue;
        }
        for n in before {
            for mult in [1e3, 1e6] {
                if (q * mult - n).abs() <= 1e-6 * n
                    && ((value - n).abs() <= 1e-6 * n || (value - q).abs() <= 1e-9 * q.max(1.0))
                {
                    return Some(*n);
                }
            }
        }
    }
    None
}

/// `NO_LIMIT_WORDS`.
const NO_LIMIT_WORDS: &str =
    "From your notes: your note set no limit, so nothing in the mesh changed because of it.";

/// `d[key]`, Python's KeyError where it is not there.
fn key_of(v: &Value, key: &str) -> R<Value> {
    match dict(v).and_then(|m| m.get(key)) {
        Some(x) => Ok(x.clone()),
        None if dict(v).is_some() => Err(format!("KeyError: '{key}'")),
        None => Err(not_subscriptable(v)),
    }
}

/// `_strict_members`: the indexes of the rows a strictness target names.
fn strict_members(target: &str, req: &Value) -> R<Vec<usize>> {
    use turn_rs::port::{at, items, text_at};
    let mut ops: Vec<(String, String)> = Vec::new();
    for lim in items(&at(req, "limits")?)? {
        let (id, op) = (py_str(&at(&lim, "id")?)?, text_at(&lim, "op")?);
        match ops.iter_mut().find(|(k, _)| *k == id) {
            Some(slot) => slot.1 = op,
            None => ops.push((id, op)),
        }
    }
    let mut out = Vec::new();
    for (i, r) in items(&at(req, "rows")?)?.iter().enumerate() {
        let fl = text_at(r, "field")?;
        let lim = fl.strip_prefix("limit:").unwrap_or("");
        let size = matches!(
            fl.as_str(),
            "global" | "min_edge" | "max_edge" | "near_wall"
        );
        let cells = fl.starts_with("cells:");
        if !(size || !lim.is_empty() || cells) {
            continue;
        }
        let id = py_str(&at(r, "id")?)?;
        let op = ops.iter().find(|(k, _)| *k == id).map(|(_, o)| o.as_str());
        let lower = fl == "min_edge" || fl == "cells:floor" || op == Some(">=");
        let upper = fl == "max_edge" || fl == "cells:ceiling" || op == Some("<=");
        let angle = matches!(lim, "min_angle" | "max_angle" | "skew" | "warpage");
        if target == fl
            || (!lim.is_empty() && target == lim)
            || (target == "count" && cells)
            || (target == "minimums" && lower)
            || (target == "maximums" && upper)
            || (target == "sizes" && size)
            || (target == "quality" && !lim.is_empty())
            || (target == "angles" && angle)
            || (target == "counts" && cells)
            || target == "all"
        {
            out.push(i);
        }
    }
    Ok(out)
}

fn list_mut<'a>(req: &'a mut Value, key: &str) -> Option<&'a mut Vec<Value>> {
    req.as_object_mut()?.get_mut(key)?.as_array_mut()
}

/// `apply_strictness`: each strictness on the rows it names; the entries that named none.
pub fn strictness_applied(req: &mut Value) -> R<Vec<Value>> {
    use turn_rs::port::{at, items, text_at};
    for r in items(&at(req, "rows")?)? {
        if dict(&r).is_none() {
            return Err(format!(
                "AttributeError: '{}' object has no attribute 'pop'",
                ground_plane_rs::port::type_name(&r)
            ));
        }
    }
    if let Some(rows) = list_mut(req, "rows") {
        for r in rows.iter_mut().filter_map(Value::as_object_mut) {
            r.shift_remove("strictness");
            r.shift_remove("strictness_quote");
        }
    }
    let mut unmatched = Vec::new();
    for (n, e) in items(&at(req, "strictness")?)?.iter().enumerate() {
        let mut hits = strict_members(&text_at(e, "target")?, req)?;
        let rows = items(&at(req, "rows")?)?;
        let nums = numbers(&text_at(e, "quote")?);
        if !nums.is_empty() {
            let mut kept = Vec::new();
            for i in hits {
                if numbers(&text_at(&rows[i], "quote")?)
                    .iter()
                    .any(|v| in_quote(*v, &nums))
                {
                    kept.push(i);
                }
            }
            hits = kept;
        }
        if hits.is_empty() {
            let q = squash(&text_at(e, "quote")?);
            for (i, r) in rows.iter().enumerate() {
                if q.is_empty() || squash(&text_at(r, "quote")?).is_empty() {
                    continue;
                }
                let rq = squash(&py_str(&at(r, "quote")?)?);
                if rq.contains(&q) || q.contains(&rq) {
                    hits.push(i);
                }
            }
        }
        let mut ids = Vec::new();
        if !hits.is_empty() {
            let strictness = py_str(&key_of(e, "strictness")?)?;
            let quote = py_str(&key_of(e, "quote")?)?;
            for &i in &hits {
                if let Some(r) = list_mut(req, "rows").and_then(|rs| rs[i].as_object_mut()) {
                    r.insert("strictness".into(), json!(strictness));
                    r.insert("strictness_quote".into(), json!(quote));
                }
            }
            for &i in &hits {
                ids.push(json!(py_str(&key_of(&rows[i], "id")?)?));
            }
        }
        if let Some(m) = list_mut(req, "strictness").and_then(|es| es[n].as_object_mut()) {
            m.insert("rows".into(), Value::Array(ids));
        }
        if hits.is_empty() {
            unmatched.push(list_mut(req, "strictness").map_or(Value::Null, |es| es[n].clone()));
        }
    }
    Ok(unmatched)
}

/// `strictness_words`.
pub fn strictness_said(req: &Value) -> R<Vec<String>> {
    use turn_rs::port::{at, at_or, items, text_at};
    let mut out: Vec<String> = Vec::new();
    let rows = items(&at_or(req, "rows")?)?;
    let mut by_id: Vec<(String, &Value)> = Vec::new();
    for r in &rows {
        let id = py_str(&at(r, "id")?)?;
        match by_id.iter_mut().find(|(k, _)| *k == id) {
            Some(slot) => slot.1 = r,
            None => by_id.push((id, r)),
        }
    }
    for e in items(&at_or(req, "strictness")?)? {
        let from_settings = at(&e, "from")? == "settings";
        let lead = if from_settings {
            "From your settings"
        } else {
            "From your notes"
        };
        let mut mine = Vec::new();
        for i in items(&at(&e, "rows")?)? {
            let id = i.as_str();
            let Some((_, r)) = id.and_then(|id| by_id.iter().find(|(k, _)| k == id)) else {
                continue;
            };
            if turn_rs::port::equal(&at(r, "strictness_quote")?, &at(&e, "quote")?) {
                mine.push(*r);
            }
        }
        let mut named = Vec::new();
        for r in &mine {
            if !text_at(r, "field")?.starts_with("cells:") {
                named.push(py_str(&key_of(r, "asked")?)?);
            }
        }
        if !mine.is_empty() && named.is_empty() {
            continue;
        }
        if !named.is_empty() {
            let how = if key_of(&e, "strictness")? == "flexible" {
                "a loose limit: the mesh may go past it in places, and the result says how many"
            } else {
                "a hard limit: held before anything else"
            };
            out.push(format!("{lead}: {} - {how}.", named.join(", ")));
        } else if !from_settings && !out.iter().any(|o| o == NO_LIMIT_WORDS) {
            out.push(NO_LIMIT_WORDS.into());
        }
    }
    Ok(out)
}

rx!(note_marks_rx, r"\[n\d+\]\s*\([^)\n]*\)|<<<|>>>", false);

/// `_unmarked`.
pub fn unmarked(t: &str) -> String {
    note_marks_rx().sub(t, |_| "\n".into())
}

/// `NOT_MESH_LEAD`: how a line that is no mesh setting starts.
pub const NOT_MESH_LEAD: &str = "Not a mesh setting";
/// `NO_SETTING_MATCHES`.
const NO_SETTING_MATCHES: &str = "no mesh setting matches it";

/// `not_applied_line`.
pub fn not_applied_said(quote: &Value) -> R<String> {
    Ok(format!(
        "Not applied: \"{}\" - {NO_SETTING_MATCHES}.",
        short(&py_str(quote)?)
    ))
}

/// `not_mesh_words`.
pub fn not_mesh_said(entries: &Value) -> R<Vec<String>> {
    let mut out = Vec::new();
    if !truthy(entries) {
        return Ok(out);
    }
    for e in ground_plane_rs::port::iterate(entries)? {
        if dict(&e).is_none() {
            continue;
        }
        let q = short(&turn_rs::port::text_at(&e, "quote")?);
        let instead = &turn_rs::port::at(&e, "instead")?;
        let instead = if truthy(instead) {
            py_str(instead)?
        } else {
            NOT_MESH_DEFAULT.into()
        };
        out.push(format!("{NOT_MESH_LEAD}: \"{q}\" - {instead}."));
    }
    Ok(out)
}

/// `section`.
pub fn section_of(
    status: Value,
    requirements: &Value,
    dropped: &Value,
    not_applied: &Value,
    note: Value,
    key: Value,
    source: Value,
) -> R<Value> {
    let req = if truthy(requirements) {
        turn_rs::port::dicts::dict_value(turn_rs::port::dicts::py_dict(&Some(
            requirements.clone(),
        ))?)
    } else {
        empty_set()
    };
    let list = |v: &Value| -> R<Value> {
        if truthy(v) {
            Ok(Value::Array(ground_plane_rs::port::iterate(v)?))
        } else {
            Ok(json!([]))
        }
    };
    Ok(
        json!({"status": status, "requirements": req, "dropped": list(dropped)?, "not_applied": list(not_applied)?,
              "note": note, "key": key, "source": source}),
    )
}

/// `notes_text`: the user's own words (cad/part_words.notes_text).
pub fn notes_of(state: &Value) -> R<String> {
    let notes = turn_rs::port::dicts::get_in(state, "user_notes")?;
    let notes = if truthy(&notes) { notes } else { json!([]) };
    let own = user_notes_rs::port::own_notes_plain(notes)?;
    user_notes_rs::port::render_plain(Value::Array(own), None)
}

pub fn s(v: &Value) -> R<String> {
    text_of(v)
}
