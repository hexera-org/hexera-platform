//! The Rust port of `src/meshpipeline/agents/intake/unit_clarification.py`: the unit question for a file that does
//! not state its unit, and the readings of the user's reply. The enum-facing functions stay Python; their
//! `*_data`/`*_value` adapters are ported here. The module's regexes run on lowered text as CPython 3.12's `re`
//! runs them: `\d`, `\w`/`\b`/`\W` kept to Unicode 15.0, `\s` as `str.isspace`.

#![forbid(unsafe_code)]

use std::sync::OnceLock;

use fancy_regex::Regex;
use serde_json::{Map, Value, json};
use unicode_general_category::{GeneralCategory as G, get_general_category};

const QUESTION: &str = concat!(
    "Meshing needs to know what one unit in your geometry means, and this file does not state it. ",
    "Are the coordinates in millimetres, centimetres, metres, or inches?"
);
const UNIT_WORD: &str =
    r"(?:millimet(?:er|re)s?|mm|centimet(?:er|re)s?|cm|met(?:er|re)s?|inch(?:es)?)";
const UNIT_SPELLINGS: [&str; 14] = [
    "millimetres",
    "millimeters",
    "millimetre",
    "millimeter",
    "centimetres",
    "centimeters",
    "centimetre",
    "centimeter",
    "metres",
    "meters",
    "metre",
    "meter",
    "inches",
    "inch",
];
const NOT_UNITS: [&str; 8] = [
    "inched", "matters", "meteors", "centres", "centred", "metes", "meres", "mites",
];
const ASSENT: [&str; 21] = [
    "ok",
    "okay",
    "yes",
    "yep",
    "yeah",
    "sure",
    "fine",
    "correct",
    "right",
    "that's right",
    "thats right",
    "go on",
    "go ahead",
    "confirmed",
    "confirm",
    "yes please",
    "ok go",
    "sounds right",
    "looks right",
    "agreed",
    "y",
];
const SUBJECT: &str = r"(?:file|geometry|model|cad|step|stl|obj|vtp|iges|part|drawing|coordinates?|numbers|dimensions|sizes|units?|scale|it|everything|this|that|they)";
const FILE_SUBJECT: &str = r"(?:file|geometry|model|cad|step|stl|obj|vtp|iges|part|drawing|coordinates?|numbers|it|everything|this|that|they)";
const FILLER: &str =
    r"(?:all|actually|really|definitely|drawn|modell?ed|exported|saved|given|written|made)";
const REPLY_FILLER: &str = "no nope not sorry oh ah actually really it it's its is in the all they're theyre are that's thats \
    wait i mean meant rather than instead of definitely yes ok";
const SENTENCE_WORDS: &str = "file geometry model cad step part drawing coordinate coordinates numbers dimensions sizes \
    unit units scale everything this that they was were uses used drawn modelled modeled exported saved given written \
    made ecxml a an please just think says say thanks thank you cheers fyi btw hi hello";
const DIGIT: &str = r"[\p{Nd}&&\p{age:15.0}]";
const WORD: &str = r"[\p{L}\p{N}_&&\p{age:15.0}]";
const NOT_WORD: &str = r"(?:[^\p{L}\p{N}_]|[\p{L}\p{N}--\p{age:15.0}])";

// ------------------------------------------------------------------------------------------------
// Python's text rules (CPython 3.12, Unicode 15.0)

/// A Python pattern (the subset this module writes) as a fancy-regex one with Python's classes.
fn translate(pattern: &str) -> String {
    let mut out = String::new();
    let mut chars = pattern.chars();
    while let Some(c) = chars.next() {
        if c != '\\' {
            out.push(c);
            continue;
        }
        match chars.next() {
            Some('d') => out.push_str(DIGIT),
            Some('s') => out.push_str(r"[\s\x{1C}-\x{1F}]"),
            Some('W') => out.push_str(NOT_WORD),
            Some('b') => out.push_str(&format!("(?:(?<={WORD})(?!{WORD})|(?<!{WORD})(?={WORD}))")),
            Some(e) => {
                out.push('\\');
                out.push(e);
            }
            None => out.push('\\'),
        }
    }
    out
}

fn re(cell: &'static OnceLock<Regex>, pattern: impl FnOnce() -> String) -> &'static Regex {
    // no step limit: Python's `re` has none, and a long message must still be read whole
    cell.get_or_init(|| {
        fancy_regex::RegexBuilder::new(&translate(&pattern()))
            .backtrack_limit(usize::MAX)
            .build()
            .unwrap_or_else(|e| unreachable!("{e}"))
    })
}

macro_rules! pattern {
    ($name:ident, $make:expr) => {
        fn $name() -> &'static Regex {
            static R: OnceLock<Regex> = OnceLock::new();
            re(&R, || $make)
        }
    };
}

pattern!(unit_anywhere, format!(r"\b({UNIT_WORD})\b"));
pattern!(size_before, format!(r"\d\s*{UNIT_WORD}\b"));
pattern!(
    negated_before,
    format!(
        r"\b(?:not|no|isn'?t|aren'?t|never|nor|rather than|instead of)\s+(?:in\s+|the\s+)?{UNIT_WORD}\b"
    )
);
pattern!(
    rejecting,
    format!(
        r"\b(?:not|no|isn'?t|aren'?t|never|rather than|instead of)\s+(?:in\s+|the\s+)?({UNIT_WORD})\b"
    )
);
pattern!(long_word, r"[a-z]{4,}".to_owned());
pattern!(word_re, r"[a-z0-9']+".to_owned());
pattern!(unit_only, format!(r"^{UNIT_WORD}$"));
pattern!(per_re, format!(r"\b{UNIT_WORD}\s*(?:per\b|/)"));
pattern!(
    states,
    format!(
        r"\b{SUBJECT}(?:'s|'re|\s+(?:is|are|was|were|uses|used))?\s+(?:{FILLER}\s+)*(?:in\s+)?(?:the\s+)?({UNIT_WORD})\b(?!\s*(?:per\b|/))"
    )
);
pattern!(
    file_states,
    format!(
        r"\b{FILE_SUBJECT}(?:'s|'re|\s+(?:is|are|was|were|uses|used))?\s+(?:{FILLER}\s+)*(?:in\s+)?(?:the\s+)?({UNIT_WORD})\b(?!\s*(?:per\b|/))"
    )
);
pattern!(asks, r"^\W*(?:is|are|was|were|am|do|does|did|can|could|should|would|will|shall|may|might|has|have|what|which|how|why|where|when|who|isn'?t|aren'?t|wasn'?t|doesn'?t|don'?t)\b".to_owned());
pattern!(unsure, concat!(
    r"^\W*if\b|\b(?:not sure|unsure|maybe|perhaps|probably not|might be|could be|whether|wonder|don'?t know|no idea)\b",
    r"|\bif\s+(?:that'?s|that\s+is|this\s+is|it'?s|it\s+is)\s+(?:correct|right|ok|okay|true|the\s+case|possible|fine|allowed)\b",
    r"|\bif\s+i'?m\s+(?:not\s+)?(?:mistaken|right|correct|wrong|remembering)\b",
    r"|\bif\s+i\s+(?:remember|recall)\b|\bi\s+(?:guess|suppose)\b"
).to_owned());
pattern!(file_wrong, r"\b(?:wrong|incorrect|mis-?labell?ed)\b|\b(?:says?|states?|declares?|claims?|is\s+marked|is\s+labell?ed)\b[^.?!]*\bbut\b".to_owned());

fn space(c: char) -> bool {
    c.is_whitespace() || ('\u{1C}'..='\u{1F}').contains(&c)
}

/// `str.lower()`: sigma's final form decided in context (Rust's rule, the same one), with a character Unicode 15.0
/// has not assigned kept as it is and, like NUL, neither cased nor case-ignorable there.
pub fn lower(s: &str) -> String {
    let unassigned = |c: char| get_general_category(c) == G::Unassigned;
    let neutral: String = s
        .chars()
        .map(|c| if unassigned(c) { '\0' } else { c })
        .collect();
    let whole: Vec<char> = neutral.to_lowercase().chars().collect();
    let mut out = String::new();
    let mut at = 0;
    for (c, n) in s.chars().zip(neutral.chars()) {
        let len = n.to_lowercase().count();
        if unassigned(c) {
            out.push(c)
        } else {
            out.extend(&whole[at..at + len])
        }
        at += len;
    }
    out
}

fn all<'t>(r: &Regex, t: &'t str) -> Vec<fancy_regex::Captures<'t>> {
    r.captures_iter(t).filter_map(Result::ok).collect()
}

fn found(r: &Regex, t: &str) -> bool {
    r.is_match(t).unwrap_or(false)
}

/// `parse_unit(word)`: the unit's value, or its UnitResolutionError.
fn parse(word: &str) -> Result<String, String> {
    geometry_units_rs::port::parse_unit_value(word.to_owned())
}

fn slip(w: &str, u: &str) -> Result<bool, String> {
    let (wc, uc): (Vec<char>, Vec<char>) = (w.chars().collect(), u.chars().collect());
    let one = || consent_rs::port::one_slip(w.to_owned(), u.to_owned());
    if wc.len() == uc.len() + 1 {
        return Ok((1..wc.len())
            .any(|i| wc[..i].iter().chain(&wc[i + 1..]).eq(uc.iter()) && wc[i] == wc[i - 1]));
    }
    let mut sw = wc.clone();
    let mut su = uc.clone();
    sw.sort_unstable();
    su.sort_unstable();
    if wc.len() == uc.len() && sw == su {
        return one();
    }
    let real = NOT_UNITS.contains(&w);
    if wc.len() + 1 == uc.len() {
        return Ok(wc.len() >= 5 && one()? && !real);
    }
    Ok(wc.len() >= 6 && one()? && !real)
}

/// `_respelled`: each word one slip from a unit spelling written as that spelling.
fn respelled(low: &str) -> Result<String, String> {
    let mut out = String::new();
    let mut last = 0;
    for m in long_word().find_iter(low).filter_map(Result::ok) {
        out.push_str(&low[last..m.start()]);
        let w = m.as_str();
        let mut fixed = w.to_owned();
        if !UNIT_SPELLINGS.contains(&w) {
            for u in UNIT_SPELLINGS.iter().filter(|u| u.len() >= 5) {
                if slip(w, u)? {
                    fixed = (*u).to_owned();
                    break;
                }
            }
        }
        out.push_str(&fixed);
        last = m.end();
    }
    out.push_str(&low[last..]);
    Ok(out)
}

fn low_of(message: &str) -> Result<String, String> {
    respelled(&lower(message))
}

fn words_of(unit: &str) -> &'static str {
    match unit {
        "mm" => "millimetres",
        "cm" => "centimetres",
        "m" => "metres",
        _ => "inches",
    }
}

/// `LengthUnit(value)`: the value, or Enum's ValueError for one that is no unit.
fn unit_of(value: &str) -> Result<&str, String> {
    if ["m", "mm", "cm", "in"].contains(&value) {
        return Ok(value);
    }
    let list = vocabulary_rs::port::str_or_empty(&json!([value]))?;
    Err(format!(
        "ValueError: {} is not a valid LengthUnit",
        &list[1..list.len() - 1]
    ))
}

fn opt_unit(value: &Option<String>) -> Result<Option<&str>, String> {
    value.as_deref().map(unit_of).transpose()
}

fn py_max(xs: &[f64]) -> Result<f64, String> {
    let (first, rest) = xs
        .split_first()
        .ok_or("ValueError: max() iterable argument is empty")?;
    Ok(rest.iter().fold(*first, |m, x| if *x > m { *x } else { m }))
}

fn num(x: f64) -> Value {
    match x {
        x if x.is_nan() => json!({ "$num": "NaN" }),
        x if x.is_infinite() => json!({ "$num": if x > 0.0 { "Infinity" } else { "-Infinity" } }),
        x if x == 0.0 && x.is_sign_negative() => json!({ "$num": "-0" }),
        x => json!(x),
    }
}

/// `str(v or "")`: a falsy value's text is never a unit, a confidence or words, so it stands for `str(v)` here.
fn text(v: &Value) -> Result<String, String> {
    vocabulary_rs::port::str_or_empty(v)
}

fn truthy(v: &Value) -> Result<bool, String> {
    Ok(vocabulary_rs::port::truthy(v))
}

/// The bindings' single-key marker an object is, if it is one (`{"$tuple": [...]}`, `{"$num": "NaN"}`, ...).
pub fn marker(v: &Value) -> Option<(&str, &Value)> {
    v.as_object().and_then(vocabulary_rs::port::marker)
}

/// Python's type name for a value as the bindings send it.
pub fn py_type(v: &Value) -> &'static str {
    ground_plane_rs::port::type_name(v)
}

/// A dict's items, in order, when the value is one (a dict with other keys than str crosses as `{"$dict": pairs}`).
pub fn items_of(v: &Value) -> Option<Vec<(Value, Value)>> {
    let str_keyed = |m: &Map<String, Value>| m.iter().map(|(k, x)| (json!(k), x.clone())).collect();
    match (marker(v), v) {
        (Some(("$object", Value::Object(m))), _) => Some(str_keyed(m)),
        (Some(("$dict", Value::Array(ps))), _) => Some(
            ps.iter()
                .filter_map(Value::as_array)
                .filter(|p| p.len() == 2)
                .map(|p| (p[0].clone(), p[1].clone()))
                .collect(),
        ),
        (Some(_), _) => None,
        (None, Value::Object(m)) => Some(str_keyed(m)),
        _ => None,
    }
}

/// `iter(v)` for the values the bindings send: a list's or tuple's items, a str's characters, a dict's keys.
pub fn iterate(v: &Value) -> Option<Vec<Value>> {
    if let Some(items) = items_of(v) {
        return Some(items.into_iter().map(|(k, _)| k).collect());
    }
    match (marker(v), v) {
        (Some(("$tuple" | "$set" | "$bytes", Value::Array(a))), _) | (None, Value::Array(a)) => {
            Some(a.clone())
        }
        (None, Value::String(s)) => Some(s.chars().map(|c| json!(c.to_string())).collect()),
        _ => None,
    }
}

/// `hash(k)` raising for what cannot be a key.
pub fn hashable(k: &Value) -> Result<(), String> {
    match marker(k) {
        Some(("$tuple", Value::Array(a))) => a.iter().try_for_each(hashable),
        Some(("$set", _)) => Err("TypeError: unhashable type: 'set'".into()),
        Some(_) => Ok(()),
        None if k.is_array() || k.is_object() => {
            Err(format!("TypeError: unhashable type: '{}'", py_type(k)))
        }
        None => Ok(()),
    }
}

/// A number's value for key equality (`1 == 1.0 == True`); NaN equals nothing.
fn number(v: &Value) -> Option<f64> {
    match (marker(v), v) {
        (None, Value::Bool(b)) => Some(f64::from(u8::from(*b))),
        (None, Value::Number(n)) => n.as_f64(),
        (Some(("$num", Value::String(s))), _) => match s.as_str() {
            "Infinity" => Some(f64::INFINITY),
            "-Infinity" => Some(f64::NEG_INFINITY),
            "-0" => Some(0.0),
            _ => None,
        },
        (Some(("$int", Value::String(s))), _) => s.parse().ok(),
        _ => None,
    }
}

/// `a == b` for two dict keys.
fn key_eq(a: &Value, b: &Value) -> bool {
    match (number(a), number(b), marker(a), marker(b)) {
        (Some(x), Some(y), _, _) => x == y,
        (_, _, Some(("$tuple", Value::Array(x))), Some(("$tuple", Value::Array(y)))) => {
            x.len() == y.len() && x.iter().zip(y).all(|(p, q)| key_eq(p, q))
        }
        _ => {
            number(a).is_none()
                && number(b).is_none()
                && !matches!(marker(a), Some(("$num", _)))
                && a == b
        }
    }
}

/// `(v or {}).get(key)`: Python's AttributeError for a truthy value that is no dict.
pub fn get_in(v: &Value, key: &str) -> Result<Value, String> {
    if !truthy(v)? {
        return Ok(Value::Null);
    }
    let items = items_of(v).ok_or_else(|| {
        format!(
            "AttributeError: '{}' object has no attribute 'get'",
            py_type(v)
        )
    })?;
    Ok(items
        .into_iter()
        .find(|(k, _)| k.as_str() == Some(key))
        .map_or(Value::Null, |(_, x)| x))
}

/// `dict(v or {})`, with Python's errors for a value that is neither a mapping nor a sequence of pairs.
pub fn py_dict(v: &Option<Value>) -> Result<Vec<(Value, Value)>, String> {
    let v = v.clone().unwrap_or(Value::Null);
    if !truthy(&v)? {
        return Ok(Vec::new());
    }
    if let Some(items) = items_of(&v) {
        return Ok(items);
    }
    let seq = iterate(&v)
        .ok_or_else(|| format!("TypeError: '{}' object is not iterable", py_type(&v)))?;
    let mut out: Vec<(Value, Value)> = Vec::new();
    for (i, el) in seq.iter().enumerate() {
        let pair = iterate(el).ok_or_else(|| {
            format!(
                "TypeError: cannot convert dictionary update sequence element #{i} to a sequence"
            )
        })?;
        if pair.len() != 2 {
            let n = pair.len();
            return Err(format!(
                "ValueError: dictionary update sequence element #{i} has length {n}; 2 is required"
            ));
        }
        hashable(&pair[0])?;
        match out.iter_mut().find(|(k, _)| key_eq(k, &pair[0])) {
            Some(slot) => slot.1 = pair[1].clone(),
            None => out.push((pair[0].clone(), pair[1].clone())),
        }
    }
    Ok(out)
}

/// A dict as the bindings carry it back: one that reads like a marker goes as `{"$object": {...}}`.
pub fn dict_value(items: Vec<(Value, Value)>) -> Value {
    if items.iter().any(|(k, _)| !k.is_string()) {
        return json!({ "$dict": items.into_iter().map(|(k, x)| json!([k, x])).collect::<Vec<_>>() });
    }
    let m: Map<String, Value> = items
        .into_iter()
        .map(|(k, x)| (k.as_str().unwrap_or_default().to_owned(), x))
        .collect();
    let plain = Value::Object(m);
    if marker(&plain).is_some() {
        json!({ "$object": plain })
    } else {
        plain
    }
}

fn holds_key(k: &Value) -> bool {
    k.as_str() == Some("unit_question")
}

// ------------------------------------------------------------------------------------------------

/// Port of `size_hint`: the part's longest side in each candidate unit.
pub fn size_hint(size_mm: Vec<f64>) -> Result<String, String> {
    let longest = py_max(&size_mm)?;
    let mut parts = Vec::new();
    for u in ["mm", "cm", "m", "in"] {
        let scale = geometry_units_rs::port::scale_to_metres(json!(u))?;
        let words = unit_plausibility_rs::port::length_words(num(longest * scale))?;
        parts.push(format!("{words} if {}", words_of(u)));
    }
    Ok(format!("Its longest side would be {}.", parts.join(", ")))
}

fn mentions(low: &str) -> bool {
    found(unit_anywhere(), low)
}

/// Port of `mentions_unit`: whether the message names any unit at all.
pub fn mentions_unit(message: String) -> Result<bool, String> {
    Ok(mentions(&low_of(&message)?))
}

/// Port of `holds_check`.
pub fn holds_check(intake_gate: Option<Value>) -> Result<bool, String> {
    let gate = intake_gate.unwrap_or(Value::Null);
    truthy(&get_in(&get_in(&gate, "unit_question")?, "holds")?)
}

/// Port of `already_asked`.
pub fn already_asked(intake_gate: Option<Value>) -> Result<bool, String> {
    truthy(&get_in(
        &intake_gate.unwrap_or(Value::Null),
        "unit_question",
    )?)
}

fn rest_words(low: &str, kept: &str) -> Vec<String> {
    let kept: Vec<&str> = kept.split_whitespace().collect();
    word_re()
        .find_iter(low)
        .filter_map(Result::ok)
        .map(|m| m.as_str().to_owned())
        .filter(|w| !kept.contains(&w.as_str()) && !found(unit_only(), w))
        .collect()
}

/// Port of `only_states_unit`: whether the message says what unit the file is in and nothing else.
pub fn only_states_unit(message: String) -> Result<bool, String> {
    let low = low_of(&message)?;
    let reply_and_sentence = format!("{REPLY_FILLER} {SENTENCE_WORDS}");
    Ok(rest_words(&low, &reply_and_sentence).is_empty() && mentions(&low))
}

/// Port of `answered`: the gate without its unit question.
pub fn answered(intake_gate: Option<Value>) -> Result<Value, String> {
    let mut gate = py_dict(&intake_gate)?;
    gate.retain(|(k, _)| !holds_key(k));
    Ok(dict_value(gate))
}

fn believable(
    size_mm: &Option<Vec<f64>>,
    unit: &str,
    words: Option<String>,
) -> Result<bool, String> {
    let Some(size) = size_mm.as_ref().filter(|s| !s.is_empty()) else {
        return Ok(true);
    };
    let expected = unit_plausibility_rs::port::expected_from_words_data(json!(words))?;
    let got = unit_plausibility_rs::port::suggest_data(
        num(py_max(size)?),
        json!(unit),
        json!(true),
        expected,
    )?;
    Ok(got.is_none())
}

/// Port of `believable_data`: whether the part is believable in `unit`.
pub fn believable_data(
    size_mm: Option<Vec<f64>>,
    unit: String,
    words: Option<String>,
) -> Result<bool, String> {
    let unit = unit_of(&unit)?;
    believable(&size_mm, unit, words)
}

/// Port of `proposal_for_value`: the unit the question proposes for a measured part.
pub fn proposal_for_value(
    size_mm: Option<Vec<f64>>,
    words: Option<String>,
    inference: Option<Value>,
) -> Result<String, String> {
    let unit = text(&get_in(&inference.unwrap_or(Value::Null), "unit")?)?;
    if unit_of(&unit).is_ok() {
        return Ok(unit);
    }
    let Some(size) = size_mm.filter(|s| !s.is_empty()) else {
        return Ok("mm".into());
    };
    let expected = unit_plausibility_rs::port::expected_from_words_data(json!(words))?;
    let got = unit_plausibility_rs::port::proposed_unit_data(num(py_max(&size)?), expected)?;
    Ok(got)
}

/// The check's reading before the sizes, when it reads the unit proposed: its words (and, with `sure`, how sure).
fn reading(inference: &Option<Value>, take: &str, sure: bool) -> Result<String, String> {
    let inf = inference.clone().unwrap_or(Value::Null);
    if !truthy(&inf)? || text(&get_in(&inf, "unit")?)? != take || !truthy(&get_in(&inf, "words")?)?
    {
        return Ok(String::new());
    }
    let words = text(&get_in(&inf, "words")?)?;
    if !sure {
        return Ok(format!("{words} "));
    }
    let how = match text(&get_in(&inf, "confidence")?)?.as_str() {
        "medium" => " That reading is fairly, not fully, sure.",
        "low" => " The shape alone does not settle it, so please check.",
        _ => "",
    };
    Ok(format!("{words}{how} "))
}

fn question(
    size_mm: &Option<Vec<f64>>,
    proposal: Option<&str>,
    inference: &Option<Value>,
) -> Result<String, String> {
    let Some(size) = size_mm.as_ref().filter(|s| !s.is_empty()) else {
        return Ok(QUESTION.into());
    };
    let take = proposal.unwrap_or("mm");
    // the units a user can mean, the proposed one left out
    let others = ["mm", "cm", "m", "in"].into_iter().filter(|u| *u != take);
    let mut others: Vec<&str> = others.map(words_of).collect();
    let last = others.pop().unwrap_or_default();
    Ok([
        "This file does not say what one unit of its coordinates means, and meshing needs it. ",
        &reading(inference, take, true)?,
        &size_hint(size.clone())?,
        &format!(" The proposal is {}: is it that, or ", words_of(take)),
        &format!("{} or {last}?", others.join(", ")),
    ]
    .concat())
}

/// Port of `question_for_data`: the unit question, proposing a unit when the part was measured.
pub fn question_for_data(
    size_mm: Option<Vec<f64>>,
    proposal: Option<String>,
    inference: Option<Value>,
) -> Result<String, String> {
    question(&size_mm, opt_unit(&proposal)?, &inference)
}

/// Port of `before_run_data`: the question once more, when the user approves a run while it is still open.
pub fn before_run_data(
    size_mm: Option<Vec<f64>>,
    proposal: Option<String>,
    inference: Option<Value>,
) -> Result<String, String> {
    let take = opt_unit(&proposal)?;
    let mut body = question(&size_mm, take, &inference)?;
    if size_mm.as_ref().is_none_or(Vec::is_empty)
        && let Some(p) = take
    {
        body.push_str(&format!(" The proposal is {}.", words_of(p)));
    }
    Ok(format!("One thing is open before the run starts. {body}"))
}

/// Port of `holding_data`: the question when the unit is the one thing the part check waits for.
pub fn holding_data(
    size_mm: Option<Vec<f64>>,
    proposal: Option<String>,
    inference: Option<Value>,
) -> Result<String, String> {
    let take = opt_unit(&proposal)?.unwrap_or("mm");
    let Some(size) = size_mm.filter(|s| !s.is_empty()) else {
        return Ok(concat!(
            "Your part is measured. One thing is open before the check goes on: what unit is the file in - ",
            "millimetres, centimetres, metres, or inches?"
        )
        .into());
    };
    // the original's own literal pieces
    Ok([
        "Your part is measured. One thing is open before the check goes on: what unit the file is in, because it ",
        "does not say. ",
        &reading(&inference, take, false)?,
        &size_hint(size)?,
        &format!(" The proposal is {}: is it that, or ", words_of(take)),
        "another unit?",
    ]
    .concat())
}

/// Port of `noted_data`.
pub fn noted_data(unit: String) -> Result<String, String> {
    Ok(format!("The file is in {}.", words_of(unit_of(&unit)?)))
}

/// Port of `proposed_value`: the unit the question proposed, when it did.
pub fn proposed_value(intake_gate: Option<Value>) -> Result<Option<String>, String> {
    let v = &get_in(
        &get_in(&intake_gate.unwrap_or(Value::Null), "unit_question")?,
        "proposed",
    )?;
    Ok(v.as_str()
        .filter(|u| truthy(v).unwrap_or(false) && unit_of(u).is_ok())
        .map(str::to_owned))
}

fn group1(caps: &[fancy_regex::Captures<'_>]) -> Vec<String> {
    caps.iter()
        .filter_map(|c| c.get(1).map(|m| m.as_str().to_owned()))
        .collect()
}

/// `{parse_unit(w) for w in words}`, in first-seen order.
fn units_in(words: Vec<String>) -> Result<Vec<String>, String> {
    let mut out: Vec<String> = Vec::new();
    for w in words {
        let u = parse(&w)?;
        if !out.contains(&u) {
            out.push(u);
        }
    }
    Ok(out)
}

/// Port of `classify_value`: the unit the message names, or the proposed one for a plain assent to it.
pub fn classify_value(message: String, proposal: Option<String>) -> Result<Option<String>, String> {
    let proposal = opt_unit(&proposal)?;
    let text = message.trim_matches(space);
    if let Ok(u) = parse(text) {
        return Ok(Some(u));
    }
    let low = low_of(text)?;
    if let Ok(u) = parse(&low) {
        return Ok(Some(u));
    }
    let named = units_in(group1(&all(unit_anywhere(), &low)))?;
    if named.len() == 1 && !found(size_before(), &low) && !found(negated_before(), &low) {
        return Ok(named.into_iter().next());
    }
    let plain = low
        .replace(',', " ")
        .split(space)
        .filter(|w| !w.is_empty())
        .collect::<Vec<_>>()
        .join(" ");
    if let Some(p) = proposal
        && ASSENT.contains(&plain.trim_matches([' ', '.', '!']))
    {
        return Ok(Some(p.to_owned()));
    }
    Ok(None)
}

/// Port of `stated_unit_value`: the unit the user says the file is in, when nobody asked.
pub fn stated_unit_value(message: String) -> Result<Option<String>, String> {
    let text = message.trim_matches(space);
    let low = low_of(text)?;
    if text.is_empty() || text.contains('?') || found(asks(), &low) || found(unsure(), &low) {
        return Ok(None);
    }
    if let Ok(u) = parse(&low) {
        return Ok(Some(u));
    }
    let rejected = units_in(group1(&all(rejecting(), &low)))?;
    let stated: Vec<String> = units_in(group1(&all(states(), &low)))?
        .into_iter()
        .filter(|u| !rejected.contains(u))
        .collect();
    if stated.len() == 1 {
        return Ok(stated.into_iter().next());
    }
    if !stated.is_empty() {
        return Ok(None);
    }
    let named: Vec<String> = units_in(group1(&all(unit_anywhere(), &low)))?
        .into_iter()
        .filter(|u| !rejected.contains(u))
        .collect();
    if rest_words(&low, REPLY_FILLER).is_empty() && named.len() == 1 && !found(per_re(), &low) {
        return Ok(named.into_iter().next());
    }
    Ok(None)
}

/// Port of `says_file_unit_wrong_data`: whether the message says the file's own unit is not the one it states.
pub fn says_file_unit_wrong_data(message: String, file_unit: String) -> Result<bool, String> {
    let file_unit = unit_of(&file_unit)?;
    let low = low_of(&message)?;
    if low.trim_matches(space).is_empty() {
        return Ok(false);
    }
    if units_in(group1(&all(rejecting(), &low)))?
        .iter()
        .any(|u| u == file_unit)
    {
        return Ok(true);
    }
    for w in group1(&all(file_states(), &low)) {
        if parse(&w)? != file_unit {
            return Ok(true);
        }
    }
    Ok(found(file_wrong(), &low) && mentions(&low_of(&low)?))
}

/// Port of `asked_data`: the gate with its unit question recorded.
pub fn asked_data(
    intake_gate: Option<Value>,
    proposal: Option<String>,
    holds: bool,
) -> Result<Value, String> {
    let proposal = opt_unit(&proposal)?;
    let mut gate = py_dict(&intake_gate)?;
    let mut q = Map::new();
    q.insert("asked".into(), json!(true));
    if let Some(p) = proposal {
        q.insert("proposed".into(), json!(p));
    }
    if holds {
        q.insert("holds".into(), json!(true));
    }
    match gate.iter_mut().find(|(k, _)| holds_key(k)) {
        Some(slot) => slot.1 = Value::Object(q),
        None => gate.push((json!("unit_question"), Value::Object(q))),
    }
    Ok(dict_value(gate))
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn readings_of_a_reply() {
        let c = |m: &str, p: Option<&str>| classify_value(m.into(), p.map(str::to_owned)).unwrap();
        assert_eq!(c("metrse", None).as_deref(), Some("m"));
        assert_eq!(
            c("the coordinates are in millimetres", None).as_deref(),
            Some("mm")
        );
        assert_eq!(c("about 2 metres long", None), None);
        assert_eq!(c("Yes.", Some("cm")).as_deref(), Some("cm"));
        let s = |m: &str| stated_unit_value(m.into()).unwrap();
        assert_eq!(s("the file is in metres").as_deref(), Some("m"));
        assert_eq!(s("is the file in metres").as_deref(), None);
        assert_eq!(s("no, metres, not mm").as_deref(), Some("m"));
        assert!(
            says_file_unit_wrong_data("the model was drawn in inches".into(), "mm".into()).unwrap()
        );
        assert!(only_states_unit("The file is in metres, thanks".into()).unwrap());
        assert!(
            noted_data("ft".into())
                .unwrap_err()
                .contains("'ft' is not a valid LengthUnit")
        );
    }
}
