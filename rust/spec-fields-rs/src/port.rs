//! The Rust port of `src/meshpipeline/contracts/spec_fields.py`: what a model spec holds, and the check of a spec from
//! anywhere (a model's answer, a stored file, an edit) field by field.

#![forbid(unsafe_code)]

use std::sync::OnceLock;

use display_names_rs::port::lower;
use engine_text_rs::port::{compile, found, translate};
use fancy_regex::Regex;
use said_kind_rs::port::get;
use serde_json::{Map, Value, json};
use turn_rs::port::dicts::py_dict;
use turn_rs::port::{at, equal, general, int, is_mapping, items, number, py_int, py_str, text_at};
use vocabulary_rs::port::{str_or_empty, truthy};

type R<T> = Result<T, String>;

pub const TREATMENTS: [&str; 4] = ["shell", "solid", "solid_hex", "leave_out"];
pub const ANALYSES: [&str; 6] = [
    "modal",
    "static",
    "buckling",
    "frequency_response",
    "random",
    "thermal",
];
pub const SHELL_ELEMENTS: [&str; 2] = ["quads", "triangles"];
pub const STATUSES: [&str; 3] = ["applied", "next_best", "not_possible"];
const ELEMENTS: [&str; 8] = [
    "CBUSH", "RBE2", "RBE3", "CBAR", "CBEAM", "CELAS", "MPC", "CONTACT",
];
const AXES: [&str; 3] = ["x", "y", "z"];
const PLACE_KEYS: [&str; 9] = [
    "name",
    "part",
    "count",
    "diameter_mm",
    "ring",
    "ring_diameter_mm",
    "centre_mm",
    "centres_mm",
    "faces",
];
/// The least and the most a size or a thickness may be (mm).
const MIN_MM: f64 = 1e-3;
const MAX_MM: f64 = 10_000.0;
const MAX_TEXT: usize = 400;
const MAX_SAID: usize = 60;
const MAX_BRIEF: usize = 80;
/// A material as it may be said, and the family it is kept as.
const MATERIALS: &str = "aluminum=aluminium|al=aluminium|alu=aluminium|steel=steel|stainless=stainless_steel|\
    titanium=titanium|ti=titanium|copper=copper|carbon fibre=cfrp|carbon fiber=cfrp|cfrp=cfrp|plastic=plastic";
const MATERIAL_KEYS: &str = "aluminium steel stainless_steel titanium copper cfrp plastic";
const PART_SET_WHY: &str =
    "only part of it is a setting the model takes - the rest is kept with your notes";
pub const CARRIED_BY_NOTES: &str = "notes";

// ------------------------------------------------------------------------------------- the options
/// The values an option takes: a whole number, or a length or a frequency, from the least to the most.
#[derive(Clone, Copy)]
enum Check {
    Whole(i64, i64),
    Number(f64, f64),
}
use Check::{Number, Whole};

/// The generic kinds of `ACTIONS`: the option, the words that ask for it, the values it takes, and how it is said.
const OPTIONS: [(&str, &str, Check, &str); 8] = [
    (
        "modes",
        r"\b(?:first|lowest)\s+(\d{1,4})\s+(?:eigen)?(?:modes?|frequencies)\b|\b(\d{1,4})\s+(?:eigen)?modes\b",
        Whole(1, 10_000),
        "first {} modes",
    ),
    (
        "freq_max_hz",
        r"\b(?:up to|below|under|to|max(?:imum)?(?: of)?)\s*(\d+(?:\.\d+)?)\s*hz\b",
        Number(1e-3, 1e7),
        "modes up to {} Hz",
    ),
    (
        "global_size_mm",
        concat!(
            r"\b(?:mesh|element)\s+size\b[^.;\d]{0,40}?(\d+(?:\.\d+)?)\s*mm\b|(\d+(?:\.\d+)?)\s*mm\b",
            r"[^.;\d]{0,24}\b(?:elsewhere|everywhere|overall|globally)\b|\b(?:elsewhere|everywhere|",
            r"overall|globally)\b[^.;\d]{0,24}?(\d+(?:\.\d+)?)\s*mm\b",
            r"|(\d+(?:\.\d+)?)\s*mm\b[^.;\d]{0,24}\b(?:the|all of the)\s+(?:whole|entire)\s+",
            r"(?:part|model|mesh|assembly|thing)\b|\b(?:the|all of the)\s+(?:whole|entire)\s+",
            r"(?:part|model|mesh|assembly|thing)\b[^.;\d]{0,24}?(\d+(?:\.\d+)?)\s*mm\b"
        ),
        Number(MIN_MM, MAX_MM),
        "elements about {} mm",
    ),
    (
        "wall_elements",
        concat!(
            r"(\d{1,2})\s+(?:\w+\s+)?elements?\s+(?:through|across)\s+(?:the\s+|each\s+|every\s+|its\s+)?",
            r"(?:\w+\s+)?(?:walls?|thickness)\b"
        ),
        Whole(1, 20),
        "at least {} elements through the thickness",
    ),
    (
        "elements_across",
        concat!(
            r"(\d{1,2})\s+(?:\w+\s+)?elements?\s+across\s+(?:the\s+|each\s+|every\s+)?",
            r"(?!(?:\w+\s+)?(?:walls?|thickness)\b)"
        ),
        Whole(1, 50),
        "at least {} elements across (kept; no per-feature count in the mesher yet)",
    ),
    (
        "cells_across",
        r"(\d{1,3})\s+cells?\s+across\b",
        Whole(4, 200),
        "{} cells across the passage",
    ),
    (
        "layers",
        concat!(
            r"(\d{1,2})\s+(?:boundary|prism|inflation)[- ]?layers?\b|\b(?:boundary|prism|inflation)[- ]?",
            r"layers?\s*[:=]?\s*(\d{1,2})\b(?!\s*(?:\.\d|mm|um|µm))"
        ),
        Whole(1, 60),
        "{} boundary layers",
    ),
    (
        "first_layer_mm",
        concat!(
            r"\bfirst\s+(?:cell|layer)(?:\s+(?:height|thickness))?\s*(?:of|=|:|at)?\s*(?:around|about|",
            r"~|approx\.?|roughly)?\s*(\d+(?:\.\d+)?)\s*mm\b"
        ),
        Number(1e-5, 100.0),
        "first layer {} mm",
    ),
];

/// `OPTION_ACTIONS[key]["check"](v)`: the value as the spec keeps it. None for no option, or a value it does not take.
pub fn option(key: &str, v: &Value) -> R<Option<Value>> {
    match OPTIONS.iter().find(|(k, ..)| *k == key) {
        Some((_, _, Whole(lo, hi), _)) => whole(v, *lo, *hi),
        Some((_, _, Number(lo, hi), _)) => within(v, *lo, *hi),
        None => Ok(None),
    }
}

/// Whether the model knows the option.
pub fn is_option(key: &str) -> bool {
    OPTIONS.iter().any(|(k, ..)| *k == key)
}

/// `float(v)`, None for what is no number. (A whole number past every float is Python's OverflowError.)
fn float(v: &Value) -> R<Option<f64>> {
    match number(v) {
        Ok(x) => Ok(Some(x)),
        Err(e) if e.starts_with("OverflowError") => Err(e),
        Err(_) => Ok(None),
    }
}

/// `_whole(lo, hi)`: `int(float(v))` when it is in the range.
fn whole(v: &Value, lo: i64, hi: i64) -> R<Option<Value>> {
    let Some(x) = float(v)?.filter(|x| !x.is_nan()) else {
        return Ok(None);
    };
    if x.is_infinite() {
        return Err("OverflowError: cannot convert float infinity to integer".into());
    }
    let inside = lo as f64 <= x.trunc() && x.trunc() <= hi as f64;
    Ok(inside.then(|| json!(x.trunc() as i64)))
}

/// `_num(v, lo, hi)`: a number in the range, to six decimals.
fn within(v: &Value, lo: f64, hi: f64) -> R<Option<Value>> {
    let x = float(v)?.filter(|x| lo <= *x && *x <= hi);
    Ok(x.and_then(|x| format!("{x:.6}").parse().ok())
        .map(|x: f64| json!(x)))
}

/// `_num(v)`: a believable length.
pub fn length(v: &Value) -> R<Option<Value>> {
    within(v, MIN_MM, MAX_MM)
}

/// Port of `read_options`: the generic kinds one ask states.
pub fn read_options(ask: String) -> Result<Vec<Value>, String> {
    static HINTS: OnceLock<Vec<Regex>> = OnceLock::new();
    let hint = |(_, hint, ..): &(&str, &str, Check, &str)| compile(&translate(hint, false));
    let hints = HINTS.get_or_init(|| OPTIONS.iter().map(hint).collect());
    let low = lower(&ask);
    let mut out = Vec::new();
    for ((key, _, _, said), hint) in OPTIONS.iter().zip(hints) {
        let Some(m) = hint.captures(&low).ok().flatten() else {
            continue;
        };
        let raw = m.iter().skip(1).flatten().next();
        let raw = raw.map_or(Value::Null, |g| json!(g.as_str()));
        if let Some(v) = option(key, &raw)? {
            let words = said.replace("{}", &general(&v)?);
            out.push(json!({ "$tuple": [key, v, words] }));
        }
    }
    Ok(out)
}

/// `_options`: the options the model knows, each checked.
fn options(raw: &Value) -> R<Value> {
    let mut out = Map::new();
    if is_mapping(raw) {
        for (k, v) in dict(raw)? {
            let k = py_str(&k)?;
            if let Some(v) = option(&k, &v)? {
                out.insert(k, v);
            }
        }
    }
    Ok(Value::Object(out))
}

// ------------------------------------------------------------------------------------- one value
fn dict(v: &Value) -> R<Vec<(Value, Value)>> {
    py_dict(&Some(v.clone()))
}

/// `v[:n]`.
fn first(v: &str, n: usize) -> String {
    v.chars().take(n).collect()
}

/// `_text`: a value as words on one line, at most `n` characters.
fn text(v: &Value, n: usize) -> R<String> {
    let space = |c: char| c.is_whitespace() || ('\u{1c}'..='\u{1f}').contains(&c);
    let said = str_or_empty(v)?;
    let words: Vec<&str> = said.split(space).filter(|w| !w.is_empty()).collect();
    Ok(first(&words.join(" "), n))
}

/// `_text(raw.get(key), n)`.
fn text_of(raw: &Value, key: &str, n: usize) -> R<String> {
    text(&at(raw, key)?, n)
}

fn strip(text: &str) -> &str {
    text.trim_matches(|c: char| c.is_whitespace() || ('\u{1c}'..='\u{1f}').contains(&c))
}

/// `_pick`: the one of the allowed words a value is.
fn pick(v: &Value, allowed: &[&'static str]) -> R<Option<&'static str>> {
    let said = lower(strip(&str_or_empty(v)?)).replace([' ', '-'], "_");
    Ok(allowed.iter().copied().find(|a| *a == said))
}

/// `_pick(raw.get(key), allowed)`.
fn pick_of(raw: &Value, key: &str, allowed: &[&'static str]) -> R<Option<&'static str>> {
    pick(&at(raw, key)?, allowed)
}

/// Port of `material_of`: a material as the spec keeps it.
pub fn material_of(v: Value) -> Result<Option<String>, String> {
    static ALLOY: OnceLock<Regex> = OnceLock::new();
    let said = lower(&text(&v, 60)?);
    if said.is_empty() {
        return Ok(None);
    }
    let key = said.replace([' ', '-'], "_");
    if MATERIAL_KEYS.split(' ').any(|k| k == key) {
        return Ok(Some(key));
    }
    let spaced = said.replace('_', " ");
    let letter = |c: Option<char>| c.is_some_and(|c| c.is_ascii_lowercase());
    let alone = |(at, word): (usize, &str)| {
        let (before, after) = (&spaced[..at], &spaced[at + word.len()..]);
        !letter(before.chars().next_back()) && !letter(after.chars().next())
    };
    for (word, kept) in MATERIALS.split('|').filter_map(|m| m.split_once('=')) {
        if spaced.match_indices(word).any(alone) {
            return Ok(Some(kept.into()));
        }
    }
    let alloy = ALLOY.get_or_init(|| compile(&translate(r"\b(?:20|50|60|70)\d\d\b", false)));
    Ok(Some(if found(alloy, &said) {
        "aluminium".into()
    } else {
        said
    }))
}

// ------------------------------------------------------------------------------------- one row
/// `_body`.
fn body(raw: &Value) -> R<Value> {
    let empty = json!({});
    let r = if is_mapping(raw) { raw } else { &empty };
    let order = match py_int(&at(r, "element_order")?) {
        Ok(n) => Some(int(&n)).filter(|n| *n == 1 || *n == 2),
        Err(e) if e.starts_with("OverflowError") => return Err(e),
        Err(_) => None,
    };
    Ok(json!({
        "name": text_of(r, "name", 120)?, "treatment": pick_of(r, "treatment", &TREATMENTS)?,
        "thickness_mm": length(&at(r, "thickness_mm")?)?, "material": material_of(at(r, "material")?)?,
        "element_order": order, "size_mm": length(&at(r, "size_mm")?)?,
    }))
}

/// `_axes`, all three when none is named.
fn axes(v: &Value) -> R<Vec<&'static str>> {
    let mut said = Vec::new();
    if let Value::String(s) = v {
        said.extend(lower(s).chars().map(String::from));
    } else {
        for x in items(v)? {
            said.push(lower(strip(&py_str(&x)?)));
        }
    }
    let named: Vec<&str> = AXES
        .into_iter()
        .filter(|a| said.iter().any(|s| s == a))
        .collect();
    Ok(if named.is_empty() {
        AXES.to_vec()
    } else {
        named
    })
}

/// Whether a value is a list or a tuple.
fn is_list(v: &Value) -> bool {
    matches!(ground_plane_rs::port::type_name(v), "list" | "tuple")
}

/// `_at`: a place in words, or a list of them.
fn place(v: &Value) -> R<Value> {
    if !is_list(v) {
        let said = text(v, 160)?;
        return Ok(json!(if said.is_empty() { "holes" } else { &said }));
    }
    let mut out = Vec::new();
    for x in items(v)? {
        out.extend(Some(text(&x, 80)?).filter(|x| !x.is_empty()));
    }
    out.truncate(200);
    Ok(json!(out))
}

/// `_connection`: a join between two bodies.
fn connection(raw: &Value, bodies: Option<&[String]>) -> R<Option<Value>> {
    let kind = pick_of(raw, "kind", &["bolt", "bonded", "contact"])?;
    let mut between = Vec::new();
    for b in items(&at(raw, "between")?)? {
        let b = py_str(&b)?;
        if !b.is_empty() && bodies.is_none_or(|known| known.contains(&b)) {
            between.push(b);
        }
    }
    let Some(kind) = kind.filter(|_| between.len() >= 2) else {
        return Ok(None);
    };
    between.truncate(2);
    let said = strip(&text_at(raw, "element")?).to_uppercase();
    let element = ELEMENTS.into_iter().find(|e| *e == said);
    let stiffness = Some(at(raw, "stiffness")?).filter(|s| is_mapping(s) && truthy(s));
    Ok(Some(json!({
        "kind": kind, "between": between, "at": place(&at(raw, "at")?)?,
        "element": element.or((kind == "bolt").then_some("CBUSH")), "stiffness": stiffness,
    })))
}

/// `_constraint`: a place held.
fn constraint(raw: &Value) -> R<Option<Value>> {
    let kind = pick_of(raw, "kind", &["spc", "fixed", "pinned", "symmetry"])?;
    let place = text_of(raw, "at", 200)?;
    if place.is_empty() {
        return Ok(None);
    }
    let via = pick_of(raw, "via", &["rbe2", "rbe3"])?;
    let said = Some(at(raw, "dofs")?).filter(|d| !d.is_null());
    let said = said.map_or(Ok(String::new()), |d| py_str(&d))?;
    let mut dofs: String = ('1'..='6').filter(|c| said.contains(*c)).collect();
    if dofs.is_empty() {
        dofs = "123456".into();
    }
    let kind = kind.unwrap_or("spc");
    Ok(Some(
        json!({"kind": kind, "at": place, "dofs": dofs, "via": via}),
    ))
}

/// `_load`: gravity with its axes, or another load with what was said of it.
fn load(raw: &Value) -> R<Option<Value>> {
    let kinds = ["grav", "force", "pressure", "moment", "temperature"];
    let Some(kind) = pick_of(raw, "kind", &kinds)? else {
        return Ok(None);
    };
    let given = |k: &str| get(raw, k).flatten();
    if kind == "grav" {
        let g = given("g").map_or(Ok(None), |g| within(g, 1e-6, 1e4))?;
        let axes = axes(&at(raw, "axes")?)?;
        let each = given("separate_subcases").is_none_or(truthy);
        let g = g.unwrap_or(json!(1.0));
        return Ok(Some(
            json!({"kind": kind, "g": g, "axes": axes, "separate_subcases": each}),
        ));
    }
    let mut out = Map::new();
    out.insert("kind".into(), json!(kind));
    for k in ["value", "at", "direction", "unit"] {
        if let Some(v) = given(k).filter(|v| !v.is_null() && *v != "") {
            let kept = if v.is_string() {
                json!(text(v, 120)?)
            } else {
                v.clone()
            };
            out.insert(k.into(), kept);
        }
    }
    Ok(Some(Value::Object(out)))
}

/// `_said`: an ask in the user's words and what became of it.
fn said(raw: &Value) -> R<Option<Value>> {
    let words = text_of(raw, "text", MAX_TEXT)?;
    if words.is_empty() {
        return Ok(None);
    }
    let status = pick_of(raw, "status", &STATUSES)?.unwrap_or("applied");
    let applied = text_of(raw, "applied_as", MAX_TEXT)?;
    let why = text_of(raw, "why", MAX_TEXT)?;
    Ok(Some(
        json!({"text": words, "applied_as": applied, "status": status, "why": why}),
    ))
}

/// The rows of a list that are mappings and pass their check, at most `n`.
fn rows(raw: &Value, n: usize, one: impl Fn(&Value) -> R<Option<Value>>) -> R<Vec<Value>> {
    let mut out = Vec::new();
    for x in items(raw)?.iter().filter(|x| is_mapping(x)) {
        out.extend(one(x)?);
    }
    out.truncate(n);
    Ok(out)
}

/// `_places`: hole group id -> what a deck writer finds it by.
fn places(raw: &Value) -> R<Map<String, Value>> {
    let mut out = Map::new();
    if is_mapping(raw) {
        for (k, v) in dict(raw)?.iter().take(200).filter(|(_, v)| is_mapping(v)) {
            let held = PLACE_KEYS.iter().filter_map(|key| {
                let x = get(v, key).flatten()?;
                Some(((*key).to_owned(), x.clone()))
            });
            out.insert(py_str(k)?, Value::Object(held.collect()));
        }
    }
    Ok(out)
}

/// Port of `empty`: a spec nobody has said anything into.
pub fn empty() -> Result<Value, String> {
    Ok(json!({
        "version": 1, "analysis": [], "bodies": {}, "faces": {}, "shell_elements": null, "connections": [],
        "constraints": [], "loads": [], "options": {}, "said": [], "question": "",
    }))
}

/// `(raw.get(key) or {}).items()` with the ids as words; those the geometry does not have go to `dropped`.
fn known(
    r: &Value,
    key: &str,
    ids: Option<&[String]>,
    dropped: &mut Vec<String>,
) -> R<Vec<(String, Value)>> {
    let (rows, mut out) = (at(r, key)?, Vec::new());
    if is_mapping(&rows) {
        for (id, v) in dict(&rows)? {
            let id = py_str(&id)?;
            if ids.is_none_or(|ids| ids.contains(&id)) {
                out.push((id, v));
            } else {
                dropped.push(id);
            }
        }
    }
    Ok(out)
}

/// Port of `clean`: a spec checked field by field.
pub fn clean(
    raw: Value,
    bodies: Option<Vec<String>>,
    faces: Option<Vec<String>>,
) -> Result<Value, String> {
    let r = if is_mapping(&raw) { raw } else { json!({}) };
    let (mut out, mut dropped) = (empty()?, Vec::new());
    let get = |k: &str| at(&r, k);
    let mut named = Vec::new();
    for x in items(&get("analysis")?)? {
        named.extend(pick(&x, &ANALYSES)?);
    }
    out["analysis"] = ANALYSES
        .into_iter()
        .filter(|a| named.contains(a))
        .collect::<Value>();
    for (id, b) in known(&r, "bodies", bodies.as_deref(), &mut dropped)? {
        out["bodies"][id] = body(&b)?;
    }
    for (id, f) in known(&r, "faces", faces.as_deref(), &mut dropped)? {
        if is_mapping(&f) {
            let (size, role) = (length(&at(&f, "size_mm")?)?, text_of(&f, "role", 80)?);
            if size.is_some() || !role.is_empty() {
                out["faces"][id] = json!({"size_mm": size, "role": role});
            }
        }
    }
    out["shell_elements"] = json!(pick_of(&r, "shell_elements", &SHELL_ELEMENTS)?);
    let joins = rows(&get("connections")?, 500, |x| {
        connection(x, bodies.as_deref())
    });
    out["connections"] = json!(joins?);
    out["constraints"] = json!(rows(&get("constraints")?, 50, constraint)?);
    out["loads"] = json!(rows(&get("loads")?, 50, load)?);
    out["options"] = options(&get("options")?)?;
    let mut told = rows(&get("said")?, MAX_SAID, said)?;
    if !dropped.is_empty() {
        dropped.truncate(8);
        let why = "not a body or face of this model";
        told.push(json!({"text": dropped.join(", "), "applied_as": "", "status": "not_possible", "why": why}));
    }
    out["said"] = json!(told);
    out["question"] = json!(text_of(&r, "question", 240)?);
    let brief = brief_rows(get("brief")?)?;
    if !brief.is_empty() {
        out["brief"] = json!(brief);
    }
    let places = places(&get("places")?)?;
    if !places.is_empty() {
        out["places"] = Value::Object(places);
    }
    let by = get("by")?;
    if by == "rules" || by == "model" {
        out["by"] = by;
    }
    let why = text_of(&r, "by_why", MAX_TEXT)?;
    if !why.is_empty() {
        out["by_why"] = json!(why);
    }
    Ok(out)
}

// ------------------------------------------------------------------------------------- the brief
/// `_path`: a dotted path's names.
pub fn steps(path: &str) -> Vec<&str> {
    path.split('.').filter(|p| !p.is_empty()).collect()
}

/// Port of `edit_ok`: whether the path names a setting the panel may set, and the value is one it takes.
pub fn edit_ok(path: String, value: Value) -> Result<bool, String> {
    Ok(match steps(&path)[..] {
        [
            "bodies",
            _,
            "treatment" | "element_order" | "material" | "thickness_mm" | "size_mm",
        ] if value.is_null() => true,
        ["bodies", _, "thickness_mm" | "size_mm"] => length(&value)?.is_some(),
        ["bodies", _, "material"] => !strip(&py_str(&value)?).is_empty(),
        ["bodies", _, "treatment"] => TREATMENTS.iter().any(|t| value == *t),
        ["bodies", _, "element_order"] => equal(&value, &json!(1)) || equal(&value, &json!(2)),
        ["faces", _] | ["faces", _, _] => true,
        [
            "analysis" | "loads" | "connections" | "constraints",
            ref rest @ ..,
        ] => rest.len() <= 2,
        ["options", key] if is_option(key) => value.is_null() || option(key, &value)?.is_some(),
        ["brief", _] => value.is_null(),
        ["shell_elements"] => value.is_null() || SHELL_ELEMENTS.iter().any(|s| value == *s),
        _ => false,
    })
}

/// `_brief_row`: what one row says and where it came from, what it is about, and the settings it carries.
fn brief_row(raw: &Value, k: usize) -> R<Option<Value>> {
    let (point, quote) = (
        text_of(raw, "point", 200)?,
        text_of(raw, "quote", MAX_TEXT)?,
    );
    if point.is_empty() || quote.is_empty() {
        return Ok(None);
    }
    let about = Some(at(raw, "about")?).filter(is_mapping);
    let about = about.unwrap_or_else(|| json!({}));
    let kinds = ["model", "part", "feature", "face", "general"];
    let kind = pick_of(&about, "kind", &kinds)?.unwrap_or("model");
    let mut ids = Vec::new();
    if matches!(kind, "part" | "feature" | "face") {
        for i in items(&at(&about, "ids")?)? {
            ids.extend(Some(py_str(&i)?).filter(|i| !strip(i).is_empty()));
        }
        ids.truncate(40);
    }
    let (mut sets, mut asked) = (Vec::new(), 0);
    for s in items(&at(raw, "set")?)?.iter().filter(|s| is_mapping(s)) {
        let (path, value) = (at(s, "path")?, at(s, "value")?);
        if truthy(&path) {
            asked += 1;
            let path = py_str(&path)?;
            if edit_ok(path.clone(), value.clone())? && !path.starts_with("brief") {
                sets.push(json!({"path": path, "value": value}));
            }
        }
    }
    sets.truncate(20);
    let statuses = ["applied", "next_best", "not_possible", "noted"];
    let mut status = pick_of(raw, "status", &statuses)?.unwrap_or("noted");
    let mut why = text_of(raw, "why", MAX_TEXT)?;
    if status == "applied" && !sets.is_empty() && sets.len() < asked {
        status = "next_best";
        if why.is_empty() {
            why = PART_SET_WHY.into();
        }
    }
    if !matches!(status, "applied" | "next_best") {
        sets.clear();
    }
    let id = Some(text_of(raw, "id", 12)?).filter(|id| !id.is_empty());
    let about = json!({"kind": kind, "ids": ids, "name": text_of(&about, "name", 120)?});
    let weight = pick_of(raw, "weight", &["stressed", "stated", "passing"])?;
    let mut out = json!({
        "id": id.unwrap_or_else(|| format!("B{}", k + 1)), "about": about, "point": point,
        "weight": weight.unwrap_or("stated"), "quote": quote, "source": text_of(raw, "source", 120)?,
        "status": status, "why": why, "set": sets,
    });
    if at(raw, "carried")? == CARRIED_BY_NOTES && kind == "feature" && !ids.is_empty() {
        out["carried"] = json!(CARRIED_BY_NOTES);
    }
    Ok(Some(out))
}

/// Port of `brief_rows`: the brief's rows checked, each with an id of its own.
pub fn brief_rows(raw: Value) -> Result<Vec<Value>, String> {
    let mut out: Vec<Value> = Vec::new();
    if !is_list(&raw) {
        return Ok(out);
    }
    for (k, r) in items(&raw)?.iter().enumerate() {
        let Some(mut row) = Some(r)
            .filter(|r| is_mapping(r))
            .map_or(Ok(None), |r| brief_row(r, k))?
        else {
            continue;
        };
        let taken = |id: &Value| out.iter().any(|r| r["id"] == *id);
        if taken(&row["id"]) {
            let mut n = out.len() + k + 1;
            while taken(&json!(format!("B{n}"))) {
                n += 1;
            }
            row["id"] = json!(format!("B{n}"));
        }
        out.push(row);
        if out.len() >= MAX_BRIEF {
            break;
        }
    }
    Ok(out)
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn a_material_is_kept_as_its_family() {
        let kept = |m: &str| material_of(json!(m)).expect("a word");
        assert_eq!(kept("Al 7075").as_deref(), Some("aluminium"));
        assert_eq!(kept("PEEK").as_deref(), Some("peek"));
        assert_eq!(kept("metal").as_deref(), Some("metal"));
        assert_eq!(kept("  "), None);
    }

    #[test]
    fn a_body_the_model_does_not_have_is_told() {
        let raw = json!({"bodies": {"Part_9": {"treatment": "shell"}}});
        let got = clean(raw, Some(vec!["Part_1".into()]), None).expect("a spec");
        assert_eq!(got["bodies"], json!({}));
        assert_eq!(got["said"][0]["text"], "Part_9");
    }
}
