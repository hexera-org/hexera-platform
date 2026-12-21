//! The Rust port of `src/meshpipeline/agents/intake/vocabulary.py`: the one vocabulary the intake speaks and its
//! keys. Python's text rules it rests on are kept as CPython 3.12 (Unicode 15.0) applies them: `str.lower`,
//! `str.isalnum`, `\w`/`\s` on a str, `str.strip`, and `str()`/`repr()` of the values a tool call carries.

#![forbid(unsafe_code)]

use display_names_rs::port::{self as dn, MESH_ENGINE_ALIASES, VOCABULARIES};
use serde_json::{Map, Value, json};
use unicode_general_category::{GeneralCategory as G, get_general_category};

const PURPOSE: &str = "purpose";
const INPUT_KIND: &str = "input_kind";
const ENGINE: &str = "mesh_engine";
const ENGINE_ARGS: [&str; 3] = ["engine", "mesh_engine", "selected_engine"];
/// `_PURPOSE_ALIASES`: short names for a purpose, folded, each `alias=key`.
const PURPOSE_ALIASES: &str = "fea=structural cht=conjugate_heat_transfer externalflow=external_cfd internalflow=internal_cfd";
/// `_DESCRIPTIVE`: an alias that is also a plain description, read with care (`|` between them).
const DESCRIPTIVE: &str = "body-fitted|body fitted|cube mesh|cube mesh, one per region|cube mesh, one per part|tube mesh|\
    tetrahedral or shell mesh|tetrahedral mesh with wall layers";

// ------------------------------------------------------------------------------------------------
// Python's text rules (CPython 3.12, Unicode 15.0)

fn category(c: char) -> G {
    get_general_category(c)
}

/// `str.isalnum`: a letter or a number (every L* and N* category, and only those, is named so).
fn alnum(c: char) -> bool {
    let name = format!("{:?}", category(c));
    name.ends_with("Letter") || name.ends_with("Number")
}

/// `\w` on a str.
fn word(c: char) -> bool {
    c == '_' || alnum(c)
}

/// `\s` on a str, and `str.strip`'s whitespace.
fn space(c: char) -> bool {
    c.is_whitespace() || ('\u{1C}'..='\u{1F}').contains(&c)
}

fn strip(s: &str) -> &str {
    s.trim_matches(space)
}

/// `str.lower`. A character Unicode 15.0 has not assigned keeps itself; sigma's final form is never told apart
/// here, as nothing this module compares or reads holds a sigma.
fn lower(s: &str) -> String {
    s.chars()
        .flat_map(|c| match category(c) {
            G::Unassigned => vec![c],
            _ => c.to_lowercase().collect(),
        })
        .collect()
}

/// `_fold`: lower case, letters and digits only.
fn fold(s: &str) -> String {
    lower(s).chars().filter(|c| alnum(*c)).collect()
}

/// `str.isprintable` for one character: not a control, format, surrogate, private, unassigned or separator one
/// (the space excepted).
fn printable(c: char) -> bool {
    let name = format!("{:?}", category(c));
    let hidden = ["Control", "Format", "Surrogate", "PrivateUse", "Unassigned"];
    c == ' ' || !(name.ends_with("Separator") || hidden.contains(&name.as_str()))
}

/// `repr(str)`.
fn repr_str(s: &str) -> String {
    let q = if s.contains('\'') && !s.contains('"') {
        '"'
    } else {
        '\''
    };
    let mut out = String::from(q);
    for c in s.chars() {
        match c {
            '\\' => out.push_str("\\\\"),
            '\t' => out.push_str("\\t"),
            '\n' => out.push_str("\\n"),
            '\r' => out.push_str("\\r"),
            c if c == q => out.extend(['\\', c]),
            c if printable(c) => out.push(c),
            c if (c as u32) < 0x100 => out.push_str(&format!("\\x{:02x}", c as u32)),
            c if (c as u32) < 0x10000 => out.push_str(&format!("\\u{:04x}", c as u32)),
            c => out.push_str(&format!("\\U{:08x}", c as u32)),
        }
    }
    out.push(q);
    out
}

/// `repr(float)`: the shortest digits that read back, fixed between 1e-4 and 1e16, otherwise exponent form.
fn repr_float(x: f64) -> String {
    // the shortest digits, a tie between two spellings rounded to even as Python does (Rust rounds it up)
    let shortest = format!("{:e}", x.abs());
    let n = shortest.find('e').map_or(0, |e| e.saturating_sub(2));
    let sci = format!("{x:.n$e}");
    let (mant, exp) = sci.split_once('e').unwrap_or((&sci, "0"));
    let exp: i32 = exp.parse().unwrap_or(0);
    if x != 0.0 && !(-4..16).contains(&exp) {
        return format!("{mant}e{}{:02}", if exp < 0 { '-' } else { '+' }, exp.abs());
    }
    // Rust's shortest digits, written out: Python's too, with ".0" on a whole number
    let fixed = format!("{x:.*}", usize::try_from(n as i32 - exp).unwrap_or(0));
    if fixed.contains('.') {
        fixed
    } else {
        format!("{fixed}.0")
    }
}

/// The names of the bindings' one-key markers for what JSON cannot hold; any other `{"$x": ...}` is a plain dict, and a
/// dict that reads like a marker crosses as `{"$object": {...}}`.
const MARKERS: &str = "$bytes $codepoints $complex $cycle $date $datetime $decimal $dict $float $fraction $int $num \
    $numpy $object $path $range $repr $set $time $timedelta $tuple $undefined $utf16 $uuid";

/// The marker an object is, if it is one.
pub fn marker(m: &Map<String, Value>) -> Option<(&str, &Value)> {
    let (k, x) = m.iter().next().filter(|_| m.len() == 1)?;
    let named = MARKERS.split(' ').any(|n| n == k);
    named.then_some((k.as_str(), x))
}

/// `repr(value)` (or `str(value)` when `top` and it is a str).
fn repr(v: &Value, top: bool) -> Result<String, String> {
    let join = |items: &[Value], by: &str| -> Result<String, String> {
        let all: Result<Vec<String>, String> = items.iter().map(|i| repr(i, false)).collect();
        Ok(all?.join(by))
    };
    let dict = |pairs: Vec<Value>| -> Result<String, String> {
        let pairs = pairs.iter().filter_map(Value::as_array);
        let all: Result<Vec<String>, String> = pairs.map(|p| join(p, ": ")).collect();
        Ok(format!("{{{}}}", all?.join(", ")))
    };
    Ok(match v {
        Value::Null => "None".into(),
        Value::Bool(b) => (if *b { "True" } else { "False" }).into(),
        Value::Number(n) if n.is_f64() => repr_float(n.as_f64().unwrap_or(0.0)),
        Value::Number(n) => n.to_string(),
        Value::String(s) if top => s.clone(),
        Value::String(s) => repr_str(s),
        Value::Array(a) => format!("[{}]", join(a, ", ")?),
        Value::Object(m) => match marker(m) {
            None => dict(m.iter().map(|(k, x)| json!([k, x])).collect())?,
            Some(("$object", Value::Object(m))) => {
                dict(m.iter().map(|(k, x)| json!([k, x])).collect())?
            }
            Some(("$dict", Value::Array(pairs))) => dict(pairs.clone())?,
            Some(("$tuple", Value::Array(t))) if t.len() == 1 => format!("({},)", join(t, "")?),
            Some(("$tuple", Value::Array(t))) => format!("({})", join(t, ", ")?),
            Some(("$int", Value::String(n))) => n.clone(),
            Some(("$num", Value::String(n))) => match n.as_str() {
                "-0" => "-0.0".into(),
                n => lower(n).replace("inity", ""),
            },
            _ => return Err(format!("TypeError: a value the port does not read: {v}")),
        },
    })
}

/// Python truthiness of a value.
pub fn truthy(v: &Value) -> bool {
    match v {
        Value::Null => false,
        Value::Bool(b) => *b,
        Value::Number(n) => n.as_f64() != Some(0.0),
        Value::String(s) => !s.is_empty(),
        Value::Array(a) => !a.is_empty(),
        Value::Object(m) => match marker(m) {
            Some(("$num", n)) => n != "-0",
            Some((_, Value::Array(t))) => !t.is_empty(),
            _ => !m.is_empty(),
        },
    }
}

/// `str(value or "")`, for the modules built on this one.
pub fn str_or_empty(v: &Value) -> Result<String, String> {
    if truthy(v) {
        repr(v, true)
    } else {
        Ok(String::new())
    }
}

/// `str(value or "").strip()`.
fn raw_text(v: &Value) -> Result<String, String> {
    Ok(strip(&str_or_empty(v)?).to_owned())
}

// ------------------------------------------------------------------------------------------------
// the tables

/// `{display_name(vocabulary, k): k for k in keys}`: names in first-seen order, a repeated name taking the later key.
fn named(vocabulary: &str, keys: &[String]) -> Result<Vec<(String, String)>, String> {
    let mut out: Vec<(String, String)> = Vec::new();
    for k in keys {
        let name = dn::display_name(vocabulary.to_owned(), k.clone())?;
        match out.iter_mut().find(|(n, _)| *n == name) {
            Some(pair) => pair.1 = k.clone(),
            None => out.push((name, k.clone())),
        }
    }
    Ok(out)
}

fn keys_of(vocabulary: &str) -> Result<Option<Vec<String>>, String> {
    Ok(Some(match vocabulary {
        PURPOSE => {
            let keys = purposes_rs::port::purpose_keys()?;
            keys["$tuple"]
                .as_array()
                .into_iter()
                .flatten()
                .filter_map(|k| k.as_str().map(str::to_owned))
                .collect()
        }
        INPUT_KIND => dn::INPUT_KINDS
            .iter()
            .map(|(k, _)| (*k).to_owned())
            .collect(),
        ENGINE => registry_rs::port::engine_names()?,
        _ => return Ok(None),
    }))
}

/// The vocabulary's table, or Python's KeyError for one there is not.
fn table(vocabulary: &str) -> Result<Vec<(String, String)>, String> {
    let keys = keys_of(vocabulary)?.ok_or_else(|| format!("KeyError: {}", repr_str(vocabulary)))?;
    named(vocabulary, &keys)
}

fn choices(vocabulary: &str) -> Result<Vec<String>, String> {
    Ok(table(vocabulary)?.into_iter().map(|(n, _)| n).collect())
}

fn tuple(items: Vec<String>) -> Value {
    json!({ "$tuple": items })
}

/// Port of `purpose_choices`.
pub fn purpose_choices() -> Result<Value, String> {
    Ok(tuple(choices(PURPOSE)?))
}

/// Port of `input_kind_choices`.
pub fn input_kind_choices() -> Result<Value, String> {
    Ok(tuple(choices(INPUT_KIND)?))
}

/// Port of `engine_choices`.
pub fn engine_choices() -> Result<Value, String> {
    Ok(tuple(choices(ENGINE)?))
}

/// Port of `to_key`: a value in any spelling as its key; one that is no value of the vocabulary as written.
pub fn to_key(vocabulary: String, value: Value) -> Result<String, String> {
    let raw = raw_text(&value)?;
    if raw.is_empty() {
        return Ok(raw);
    }
    let table = table(&vocabulary)?;
    if let Some((_, k)) = table.iter().find(|(n, _)| *n == raw) {
        return Ok(k.clone());
    }
    let low = lower(&raw);
    if let Some((_, k)) = table.iter().rev().find(|(n, _)| lower(n) == low) {
        return Ok(k.clone());
    }
    // `folded`: keys, then names, then aliases, a later entry taking a repeated fold
    let mut folded: Vec<(String, String)> =
        table.iter().map(|(_, k)| (fold(k), k.clone())).collect();
    folded.extend(table.iter().map(|(n, k)| (fold(n), k.clone())));
    if vocabulary == PURPOSE {
        let aliases = PURPOSE_ALIASES.split(' ').filter_map(|p| p.split_once('='));
        folded.extend(aliases.map(|(a, k)| (a.to_owned(), k.to_owned())));
    }
    if vocabulary == ENGINE {
        for (key, names) in MESH_ENGINE_ALIASES {
            if table.iter().any(|(_, k)| k == key) {
                folded.extend(names.iter().map(|a| (fold(a), (*key).to_owned())));
            }
        }
    }
    let f = fold(&raw);
    Ok(folded
        .iter()
        .rev()
        .find(|(a, _)| *a == f)
        .map_or(raw, |(_, k)| k.clone()))
}

/// Port of `dimensionality_key`: "3d", "3-D", "3D mesh"... as "3D" (likewise 2D); anything else as written.
pub fn dimensionality_key(value: Value) -> Result<Value, String> {
    let Value::String(s) = &value else {
        return Ok(value);
    };
    let f = fold(s);
    let f = f.strip_suffix("mesh").unwrap_or(&f);
    let f = f.strip_suffix("al").unwrap_or(f);
    for (want, words) in [
        ("3D", ["3d", "3", "threed", "threedimension", "3dimension"]),
        ("2D", ["2d", "2", "twod", "twodimension", "2dimension"]),
    ] {
        if words.contains(&f) {
            return Ok(json!(want));
        }
    }
    Ok(json!(strip(s)))
}

/// Port of `to_display`: a key as the name a user reads; anything else as written.
pub fn to_display(vocabulary: String, value: Value) -> Result<String, String> {
    let raw = raw_text(&value)?;
    if raw.is_empty() {
        return Ok(raw);
    }
    Ok(table(&vocabulary)?
        .into_iter()
        .find(|(_, k)| *k == raw)
        .map_or(raw, |(n, _)| n))
}

/// Every non-overlapping `(?<![\w-])needle` from the left whose `after` lookahead holds, replaced by what `with`
/// gives for its start in `text` (`re.sub` with a pattern and a function, on a str).
fn sub(
    text: &[char],
    needle: &[char],
    after: impl Fn(&[char], usize) -> bool,
    with: impl Fn(usize) -> Vec<char>,
) -> Vec<char> {
    let mut out = Vec::new();
    let mut i = 0;
    while i < text.len() {
        let fits = text[i..].starts_with(needle)
            && (i == 0 || !(word(text[i - 1]) || text[i - 1] == '-'))
            && after(text, i + needle.len());
        if fits {
            out.extend(with(i));
            i += needle.len();
        } else {
            out.push(text[i]);
            i += 1;
        }
    }
    out
}

/// `(?![\w-])` at `at`.
fn ends_word(text: &[char], at: usize) -> bool {
    text.get(at).is_none_or(|c| !(word(*c) || *c == '-'))
}

/// Port of `humanize`: the keys in prose as their names, longest first and never inside a word.
pub fn humanize(text: String) -> Result<String, String> {
    if text.is_empty() {
        return Ok(text);
    }
    let mut pairs: Vec<(&str, &str)> = VOCABULARIES
        .iter()
        .flat_map(|(_, t)| t.iter().copied())
        .collect();
    pairs.sort_by_key(|(k, _)| std::cmp::Reverse(k.chars().count()));
    let mut out: Vec<char> = text.chars().collect();
    for (key, name) in pairs {
        let needle: Vec<char> = key.chars().collect();
        let before = out.clone();
        out = sub(&before, &needle, ends_word, |start| {
            // a plain name opening a sentence after another takes its capital there
            let mut k = start;
            while k > 0 && before[k - 1] == ' ' {
                k -= 1;
            }
            let opens = k > 0 && ".!?\n".contains(before[k - 1]);
            let mut chars: Vec<char> = name.chars().collect();
            if opens && chars.first().is_some_and(char::is_ascii_lowercase) {
                chars[0] = chars[0].to_ascii_uppercase();
            }
            chars
        });
    }
    Ok(out.into_iter().collect())
}

/// Port of `vocabulary_of`: which vocabulary a declared field's value is named in, or "".
pub fn vocabulary_of(field: String) -> Result<String, String> {
    let name = strip(&field);
    Ok(if name == PURPOSE || name == INPUT_KIND {
        name.to_owned()
    } else if ENGINE_ARGS.contains(&name) {
        ENGINE.to_owned()
    } else {
        String::new()
    })
}

/// `(?=\s+(?:mesher|engine|route|one)\b|\s*(?:[.,;:!?)]|$))` at `at`.
fn names_an_engine_here(text: &[char], at: usize) -> bool {
    let run = text[at.min(text.len())..]
        .iter()
        .take_while(|c| space(**c))
        .count();
    let next = at + run;
    let named = run > 0
        && ["mesher", "engine", "route", "one"].iter().any(|w| {
            let w: Vec<char> = w.chars().collect();
            text[next..].starts_with(&w) && text.get(next + w.len()).is_none_or(|c| !word(*c))
        });
    named || text.get(next).is_none_or(|c| ".,;:!?)".contains(*c))
}

/// Port of `engines_named_in`: the engines a text names, by key, the selected one left out (longest spelling first,
/// each match used up).
pub fn engines_named_in(text: String, selected: String) -> Result<Vec<String>, String> {
    let mut scan: Vec<char> = lower(&text).chars().collect();
    let mut spellings: Vec<(String, String)> = Vec::new();
    for key in registry_rs::port::engine_names()? {
        for s in spellings_of(&key)? {
            spellings.push((lower(&s), key.clone()));
        }
    }
    spellings.sort_by_key(|(s, _)| std::cmp::Reverse(s.chars().count()));
    let mut found: Vec<String> = Vec::new();
    let space_only = |_: usize| vec![' '];
    for (spelling, key) in spellings {
        let needle: Vec<char> = spelling.chars().collect();
        if needle.is_empty() {
            continue;
        }
        if DESCRIPTIVE.split('|').any(|d| d == spelling) {
            let named = sub(&scan, &needle, names_an_engine_here, space_only);
            if named != scan {
                found.push(key.clone());
                scan = named;
            }
            scan = sub(&scan, &needle, ends_word, space_only);
            continue;
        }
        let as_text: String = scan.iter().collect();
        if as_text.contains(&spelling) {
            found.push(key);
            scan = as_text.replace(&spelling, " ").chars().collect();
        }
    }
    found.retain(|k| *k != selected);
    found.sort();
    found.dedup();
    Ok(found)
}

fn spellings_of(key: &str) -> Result<Vec<String>, String> {
    let mut out: Vec<String> = Vec::new();
    let aliases = MESH_ENGINE_ALIASES
        .iter()
        .find(|(k, _)| *k == key)
        .map_or(&[][..], |(_, a)| a);
    for s in [key.to_owned(), to_display(ENGINE.to_owned(), json!(key))?]
        .into_iter()
        .chain(aliases.iter().map(|a| (*a).to_owned()))
    {
        if !out.contains(&s) {
            out.push(s);
        }
    }
    Ok(out)
}

/// Port of `engine_spellings`: every way a user may write engine `key`.
pub fn engine_spellings(key: String) -> Result<Value, String> {
    Ok(tuple(spellings_of(&key)?))
}

/// Port of `normalize_tool_args`: a tool call's purpose, input kind, engines and dimensionality as their keys.
pub fn normalize_tool_args(args: Value) -> Result<Value, String> {
    let Value::Object(mut out) = args else {
        return Ok(args);
    };
    match marker(&out) {
        Some(("$dict", _)) => return Err("TypeError: a value the port does not read".into()),
        Some(_) => return Ok(Value::Object(out)),
        None => {}
    }
    let names = [(PURPOSE, PURPOSE), (INPUT_KIND, INPUT_KIND)]
        .into_iter()
        .chain(ENGINE_ARGS.iter().map(|n| (*n, ENGINE)));
    for (name, vocabulary) in names {
        if let Some(v) = out.get(name).filter(|v| truthy(v)) {
            let key = to_key(vocabulary.to_owned(), v.clone())?;
            out.insert(name.to_owned(), json!(key));
        }
    }
    if let Some(v) = out.get("dimensionality").filter(|v| truthy(v)) {
        let key = dimensionality_key(v.clone())?;
        out.insert("dimensionality".to_owned(), key);
    }
    Ok(Value::Object(out))
}

/// Port of `choices_text`.
pub fn choices_text(vocabulary: String) -> Result<String, String> {
    Ok(choices(&vocabulary)?.join(", "))
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn keys_engines_and_reprs() {
        let key = |v: &str, x: Value| to_key(v.to_owned(), x).unwrap();
        assert_eq!(key(PURPOSE, json!("External-CFD")), "external_cfd");
        assert_eq!(key(PURPOSE, json!("fea")), "structural");
        assert_eq!(key(ENGINE, json!("snappy hex mesh")), "snappy");
        assert_eq!(key(ENGINE, json!([1.5, "a"])), "[1.5, 'a']");
        assert!(
            to_key("nope".to_owned(), json!("x"))
                .unwrap_err()
                .starts_with("KeyError: 'nope'")
        );
        let named = |t: &str| engines_named_in(t.to_owned(), String::new()).unwrap();
        assert_eq!(
            named("Use snappyHexMesh multi-region here"),
            vec!["snappy_multiregion".to_owned()]
        );
        assert!(named("a cube mesh around the car").is_empty());
        assert_eq!(
            named("use the cube mesh mesher."),
            vec!["snappy".to_owned()]
        );
        // CPython 3.12's repr of each, input:repr
        let reprs = "1e16:1e+16 9999999999999998.0:9999999999999998.0 1e-4:0.0001 9.9e-5:9.9e-05 123.456:123.456 \
            -0.0:-0.0 1e15:1000000000000000.0 5e-324:5e-324 1.7976931348623157e308:1.7976931348623157e+308 \
            0.30000000000000004:0.30000000000000004 -2.5:-2.5 100.0:100.0 1.5e-5:1.5e-05";
        for (x, r) in reprs.split(' ').filter_map(|p| p.split_once(':')) {
            assert_eq!(repr_float(x.parse().unwrap()), r, "{x}");
        }
        assert_eq!(
            repr_str("a\u{0}\u{85}\u{2028}é'"),
            "\"a\\x00\\x85\\u2028é'\""
        );
    }
}
