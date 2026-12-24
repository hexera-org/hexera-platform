//! The Rust port of `src/meshpipeline/engines/notes_acted.py` (NOTE-15): what the user's notes asked that the product
//! acted on outside the requirements reading - the engine the notes name, the flow conditions confirmed, the kind of
//! mesh, the unit of the notes' own numbers, the wall treatment, the part's treatment the model sets - taken out of
//! the reading's "not applied" lists and told by the act's own line.
//!
//! The few words of engines/notes_rules it reads (`_unmarked`, `_short`, `not_applied_line`, `not_mesh_words`,
//! `empty`) are written here as they are there: notes-rules-rs would take this crate past the checker's 20 path
//! crates beside engine-selection-rs.

#![forbid(unsafe_code)]

use std::sync::OnceLock;

use engine_text_rs::port::{compile, found, translate};
use fancy_regex::Regex;
use serde_json::{Map, Value, json};
use turn_rs::port::dicts::{dict_value, hashable, items_of, py_dict};
use turn_rs::port::{at, equal, is_mapping, items, joined, number, py_str, str_or_empty, text_at};
use vocabulary_rs::port::truthy;

type R<T> = Result<T, String>;

/// `KEY`, `ENGINE_FIELD`.
const KEY: &str = "acted";
const ENGINE_FIELD: &str = "engine";

const FILLER: &str = "a an the it its this that these those please use used using uses with by via for of to in on \
    as is are be been we i id i'd im i'm you your our my me us want wanted wants would like should must need needs let \
    lets just only also and or so all mesh meshed meshing mesher engine run case part model geometry here make made do \
    go kindly can could will shall try ok okay";
const KIND_INTERNAL: &str = "internal inside interior through duct ducts pipe pipes passage passages channel bore flow fluid cfd volume 3d";
const KIND_EXTERNAL: &str = "external outside exterior around aero aerodynamic aerodynamics freestream wind tunnel \
    flow fluid cfd volume 3d";
const KIND_FEA: &str = "fea structural stress static";
const KIND_CORE: &str = "internal inside interior through external outside exterior around aero aerodynamic \
    aerodynamics freestream fea structural cfd";
const UNIT_WORDS: &str = "units unit dimensions dimension lengths length numbers number values sizes given mm \
    millimetre millimetres millimeter millimeters cm centimetre centimetres centimeter centimeters m metre metres \
    meter meters in inch inches um micron microns";
const UNIT_LEAD: &str = "units unit dimensions dimension lengths length numbers number values";
const UNIT_NAME: &str = "mm millimetre millimetres millimeter millimeters cm centimetre centimetres centimeter \
    centimeters m metre metres meter meters in inch inches um micron microns";
const FLOW_WORDS: &str = "flow fluid speed velocity inlet at conditions condition wall walls functions function \
    resolved treatment y y+ yplus m/s s m km h kph mph knots knot l min lpm kg";
const HEX_WORDS: &str = "hex hexa hexes hexahedral hexahedra hexahedron hexahedrons hexahedrals brick bricks element \
    elements solid swept sweep structured mapped 8 node nodes noded all fully pure only";
const WALL_WORDS: &str = "resolve resolved resolving wall walls boundary layer layers near functions function no \
    without low re reynolds fine good y yplus around about approximately roughly at on";
/// a y+ at or under this is a resolved wall, at or over the other wall functions (CFDREQ-8)
const RESOLVED_YPLUS: f64 = 5.0;
const WALL_FN_YPLUS: f64 = 20.0;
/// engines/notes_rules: `NOT_MESH_LEAD`, `NOT_MESH_DEFAULT`, `NO_SETTING_MATCHES`.
const NOT_MESH_LEAD: &str = "Not a mesh setting";
const NOT_MESH_DEFAULT: &str = "it asks nothing of the mesh, so the mesh does not change for it";
const NO_SETTING_MATCHES: &str = "no mesh setting matches it";
/// contracts/element_words `HEX_WORDS` (a part named "hex" is no element).
const PART_AFTER: &str = concat!(
    r"(?![- ]?(?:nuts?|bolts?|heads?|keys?|sockets?|screws?|bars?|stock|shafts?|standoffs?|spacers?|caps?|",
    r"drives?|wrench\w*|bits?|holes?|pockets?|bosses|boss|recess\w*|walls?|work|layers?|patterns?|",
    r"houses?|buildings?|paving|pavers?|cores?)\b)"
);

macro_rules! pattern {
    ($name:ident, $ic:expr, $make:expr) => {
        fn $name() -> &'static Regex {
            static R: OnceLock<Regex> = OnceLock::new();
            R.get_or_init(|| compile(&translate(&$make, $ic)))
        }
    };
}

pattern!(tokens_rx, false, r"[a-z0-9+]+(?:\.[0-9]+)?");
pattern!(split_rx, false, r"(?<=[.;!?])\s+|\n+");
pattern!(note_marks_rx, false, r"\[n\d+\]\s*\([^)\n]*\)|<<<|>>>");
pattern!(
    named_wall_rx,
    true,
    r"\bwall\s+(?:functions?|treatment)|\bresolved\b"
);
pattern!(
    hex_rx,
    true,
    format!(
        r"\b(?:hex(?:a|es)?{PART_AFTER}|hexahedr\w*|bricks?{PART_AFTER}|chexa|c3d(?:8|20|27)\w*)\b"
    )
);
pattern!(shell_rx, true, r"\b(?:shells?|mid-?surface)\b");
pattern!(
    leave_rx,
    true,
    r"\b(?:leave|left|omit\w*|skip\w*|exclude\w*)\b"
);
pattern!(
    resolved_rx,
    true,
    concat!(
        r"\bresolv\w*\b[^.;]{0,30}?\b(?:wall|walls|boundary\s+layers?|near[- ]wall)\b",
        r"|\bwall[- ]resolv\w*|\b(?:no|without)\s+wall[- ]functions?\b|\blow[- ]re(?:ynolds)?\b"
    )
);
pattern!(functions_rx, true, r"\bwall[- ]functions?\b");

/// One of the word sets.
fn among(set: &str, w: &str) -> bool {
    set.split_whitespace().any(|x| x == w)
}

/// `rx.findall(text)` of a pattern with no groups.
fn findall(r: &Regex, text: &str) -> Vec<String> {
    r.find_iter(text)
        .filter_map(Result::ok)
        .map(|m| m.as_str().to_owned())
        .collect()
}

/// `str.lower()`.
fn lower(s: &str) -> String {
    display_names_rs::port::lower(s)
}

/// `str.isspace()` of one character.
fn space(c: char) -> bool {
    c.is_whitespace() || ('\u{1c}'..='\u{1f}').contains(&c)
}

/// `_short`: the user's words whole, on one line.
fn short(quote: &str) -> String {
    joined(quote)
}

/// `{**v, key: x}` set in place on a dict's items.
fn put(m: &mut Vec<(Value, Value)>, key: &str, x: Value) {
    match m.iter_mut().find(|(k, _)| k.as_str() == Some(key)) {
        Some(slot) => slot.1 = x,
        None => m.push((json!(key), x)),
    }
}

/// `m.get(key)` of a dict's items.
fn get(m: &[(Value, Value)], key: &str) -> Value {
    m.iter()
        .find(|(k, _)| k.as_str() == Some(key))
        .map_or(Value::Null, |(_, x)| x.clone())
}

/// `v[key]`: Python's KeyError for a key that is not there.
fn item(v: &Value, key: &str) -> R<Value> {
    match items_of(v) {
        Some(m) if m.iter().any(|(k, _)| k.as_str() == Some(key)) => Ok(get(&m, key)),
        Some(_) => Err(format!("KeyError: '{key}'")),
        None => at(v, key).and_then(|_| Err(format!("KeyError: '{key}'"))),
    }
}

/// `isinstance(v, Mapping)` and its items.
fn mapping(v: &Value) -> Option<Vec<(Value, Value)>> {
    items_of(v).filter(|_| is_mapping(v))
}

// ------------------------------------------------------------------------------------------------
// the engine the notes name

/// A float as the bindings carry it (`inf` and `nan` as their markers).
fn float(x: f64) -> Value {
    match x {
        _ if x.is_nan() => json!({"$num": "NaN"}),
        _ if x.is_infinite() => json!({"$num": if x > 0.0 { "Infinity" } else { "-Infinity" }}),
        _ if x == 0.0 && x.is_sign_negative() => json!({"$num": "-0"}),
        _ => json!(x),
    }
}

/// `_label(engine, article)`.
fn label(engine: &str, article: &str) -> R<String> {
    registry_rs::port::engine_label(engine.to_owned(), false, article.to_owned())
}

/// engines/notes_rules `_unmarked`.
fn unmarked(text: &str) -> String {
    engine_text_rs::port::sub(note_marks_rx(), text, |_| "\n".into())
}

/// `s.strip(" \t.;!")`.
fn trimmed(s: &str) -> &str {
    s.trim_matches([' ', '\t', '.', ';', '!'])
}

/// Port of `sentences` (`src/meshpipeline/engines/notes_acted.py:82`).
pub fn sentences(notes: String) -> Result<Vec<String>, String> {
    let text = unmarked(&notes);
    let mut out = Vec::new();
    let mut last = 0;
    let mut cut = |piece: &str| {
        let s = trimmed(piece);
        if !s.is_empty() {
            out.push(s.to_owned());
        }
    };
    for m in split_rx().find_iter(&text).filter_map(Result::ok) {
        cut(&text[last..m.start()]);
        last = m.end();
    }
    cut(&text[last..]);
    Ok(out)
}

fn asked_of(notes: &str) -> R<(String, String)> {
    let mut got = (String::new(), String::new());
    for s in sentences(notes.to_owned())? {
        let engine = engine_selection_rs::port::engine_chosen_in(s.clone(), true)?;
        if !engine.is_empty() {
            got = (engine, s);
        }
    }
    Ok(got)
}

/// Port of `engine_asked` (`src/meshpipeline/engines/notes_acted.py:88`).
pub fn engine_asked(notes: String) -> Result<Value, String> {
    let (engine, s) = asked_of(&notes)?;
    Ok(json!({"$tuple": [engine, s]}))
}

/// Port of `same_engine` (`src/meshpipeline/engines/notes_acted.py:106`).
pub fn same_engine(asked: String, used: String) -> Result<bool, String> {
    if asked.is_empty() || used.is_empty() {
        return Ok(false);
    }
    if asked == used {
        return Ok(true);
    }
    let siblings = engine_selection_rs::port::short_siblings(used)?;
    Ok(items(&siblings)?.iter().any(|s| s.as_str() == Some(&asked)))
}

/// `_KIND_SAID[topology]`.
fn kind_said(topology: &str) -> Option<&'static str> {
    match topology {
        "internal" => Some("an internal flow mesh"),
        "external" => Some("an external flow mesh"),
        "fea" => Some("a structural (FEA) mesh"),
        _ => None,
    }
}

/// Port of `why_not` (`src/meshpipeline/engines/notes_acted.py:117`).
pub fn why_not(asked: String, used: String, facts: Value) -> Result<String, String> {
    let _ = &used;
    let label = label(&asked, "the")?;
    let topo = text_at(&facts, "topology")?;
    if let ("internal" | "external", Some(said)) = (topo.as_str(), kind_said(&topo)) {
        let makers = registry_rs::port::engines_producing_topology(topo.clone())?;
        if !makers.contains(&asked) {
            return Ok(format!("{label} cannot make {said}"));
        }
    }
    for a in items(&at(&facts, "attempts")?)? {
        if text_at(&a, "engine")? == asked && text_at(&a, "kind")? != "passed" {
            return Ok(format!("{label} did not make a usable mesh"));
        }
    }
    Ok(format!(
        "{label} was not the engine this run was set to use"
    ))
}

/// `_engine_entry`.
fn engine_entry_of(asked: &str, quote: &str, facts: &Value) -> R<Vec<(Value, Value)>> {
    let used = text_at(facts, "engine")?;
    let label = label(asked, "a")?;
    let mut e = vec![
        (json!("act"), json!("engine")),
        (json!("engine"), json!(asked)),
        (json!("used"), json!(used)),
        (json!("quotes"), json!([quote])),
        (json!("asked"), json!(format!("meshed with {label}"))),
    ];
    if used.is_empty() || same_engine(asked.to_owned(), used.clone())? {
        let shown = if used.is_empty() {
            label
        } else {
            self::label(&used, "a")?
        };
        put(
            &mut e,
            "met",
            if used.is_empty() {
                Value::Null
            } else {
                json!(true)
            },
        );
        put(
            &mut e,
            "line",
            json!(format!(
                "From your notes: meshed with {shown}, as you asked."
            )),
        );
        put(&mut e, "delivered", json!(""));
    } else {
        let why = why_not(asked.to_owned(), used.clone(), facts.clone())?;
        let made = self::label(&used, "a")?;
        put(&mut e, "met", json!(false));
        put(&mut e, "why", json!(why));
        let line = format!(
            "From your notes: you asked for {label}; {why}, so this mesh was made with {made}."
        );
        put(&mut e, "line", json!(line));
        put(
            &mut e,
            "delivered",
            json!(format!("{why}, so it was made with {made}")),
        );
    }
    Ok(e)
}

// ------------------------------------------------------------------------------------------------
// is a quote only one of the acts?

/// `sorted({...}, key=len, reverse=True)`: the longest first (the set's own order for one length: first seen).
fn longest_first(mut texts: Vec<String>) -> Vec<String> {
    let mut seen = Vec::new();
    texts.retain(|t| {
        let new = !seen.contains(t);
        if new {
            seen.push(t.clone());
        }
        new
    });
    texts.sort_by_key(|t| std::cmp::Reverse(t.chars().count()));
    texts
}

/// `_rest`: the words of `quote` left once the act's own words, what a row holds and the small words are out.
fn rest(quote: &str, spellings: &[String], covered: &[String]) -> Vec<String> {
    let mut text = format!(" {} ", joined(&lower(quote)));
    let cs: Vec<String> = covered
        .iter()
        .filter(|c| !c.trim_matches(space).is_empty())
        .map(|c| joined(&lower(c)))
        .collect();
    for c in longest_first(cs) {
        if !c.is_empty() && c != text.trim_matches(space) {
            text = text.replace(&c, " ");
        }
    }
    let ss: Vec<String> = spellings
        .iter()
        .filter(|s| !s.trim_matches(space).is_empty())
        .map(|s| lower(s))
        .collect();
    for s in longest_first(ss) {
        text = text.replace(&s, " ");
    }
    let text = text.replace("m/s", " ").replace("y+", " yplus ");
    findall(tokens_rx(), &text)
        .into_iter()
        .filter(|t| !among(FILLER, t))
        .collect()
}

/// `_engine_spellings`: the engine's names, its label and the tool's own aliases.
fn engine_spellings(engine: &str) -> R<Vec<String>> {
    let lab = label(engine, "")?;
    let mut all = vec![engine.to_owned(), lab.clone(), lab.replace(' ', "")];
    for s in items(&vocabulary_rs::port::engine_spellings(engine.to_owned())?)? {
        all.push(py_str(&s)?);
    }
    let mut out: Vec<String> = Vec::new();
    for s in all {
        if !out.contains(&s) {
            out.push(s);
        }
    }
    Ok(out)
}

fn only_engine(quote: &str, asked: &str, covered: &[String]) -> R<bool> {
    let named = vocabulary_rs::port::engines_named_in(quote.to_owned(), String::new())?;
    if named != [asked.to_owned()] {
        return Ok(false);
    }
    Ok(rest(quote, &engine_spellings(asked)?, covered).is_empty())
}

/// `_conditions_line`.
fn conditions_line(quote: &str, c: &Value) -> R<String> {
    Ok(format!(
        "From your notes: \"{}\" - taken as the flow conditions you confirmed ({} at {}).",
        short(quote),
        py_str(&at(c, "fluid_words")?)?,
        py_str(&at(c, "speed_words")?)?
    ))
}

/// The words of the confirmed fluid and speed (lower case), and their own tokens.
fn conditions_words(c: &Value) -> R<(String, String, Vec<String>)> {
    let fluid = lower(&text_at(c, "fluid_words")?);
    let speed = lower(&text_at(c, "speed_words")?);
    let own = findall(tokens_rx(), &format!("{fluid} {speed}"))
        .into_iter()
        .filter(|w| !among(FILLER, w))
        .collect();
    Ok((fluid, speed, own))
}

fn only_conditions(quote: &str, c: &Value, covered: &[String]) -> R<bool> {
    if !truthy(c) {
        return Ok(false);
    }
    let (fluid, speed, own) = conditions_words(c)?;
    let words = findall(tokens_rx(), &lower(quote).replace("m/s", " "));
    if !words.iter().any(|w| own.contains(w)) && !found(named_wall_rx(), quote) {
        return Ok(false);
    }
    let left = rest(quote, &[fluid, speed], covered);
    Ok(left.iter().all(|w| among(FLOW_WORDS, w) || own.contains(w)))
}

fn only_kind(quote: &str, topology: &str, covered: &[String]) -> bool {
    let vocab = match topology {
        "internal" => KIND_INTERNAL,
        "external" => KIND_EXTERNAL,
        "fea" => KIND_FEA,
        _ => return false,
    };
    let left = rest(quote, &[], covered);
    !left.is_empty()
        && left.iter().any(|w| among(KIND_CORE, w))
        && left.iter().all(|w| among(vocab, w))
}

/// `_only_treatment` (NOTE-spec25): words that only say what to mesh a part as, which the model sets.
fn only_treatment(quote: &str, model: &Value, covered: &[String]) -> R<bool> {
    let kinds_raw = turn_rs::port::at_or(model, "kinds")?;
    let kinds = items(&kinds_raw)?;
    for k in &kinds {
        hashable(k)?;
    }
    let held = |k: &str| kinds.iter().any(|x| x.as_str() == Some(k));
    let mut said = Vec::new();
    for (k, rx) in [
        ("solid_hex", hex_rx()),
        ("shell", shell_rx()),
        ("leave_out", leave_rx()),
    ] {
        if held(k) && found(rx, quote) {
            said.push(k);
        }
    }
    if said.is_empty() {
        return Ok(false);
    }
    let q = joined(&lower(quote));
    for mine in items(&turn_rs::port::at_or(model, "quotes")?)? {
        let m = joined(&lower(&py_str(&mine)?));
        if !m.is_empty() && (m.contains(&q) || q.contains(&m)) {
            return Ok(true);
        }
    }
    let left = rest(quote, &[], covered);
    Ok(said.contains(&"solid_hex") && !left.is_empty() && left.iter().all(|w| among(HEX_WORDS, w)))
}

fn only_unit(quote: &str, covered: &[String]) -> bool {
    let left = rest(quote, &[], covered);
    !left.is_empty()
        && left.iter().any(|w| among(UNIT_LEAD, w))
        && left.iter().any(|w| among(UNIT_NAME, w))
        && left.iter().all(|w| among(UNIT_WORDS, w))
}

/// `wall_said`: the wall treatment a quote names.
fn wall_said(quote: &str) -> &'static str {
    if found(resolved_rx(), quote) {
        "resolved"
    } else if found(functions_rx(), quote) {
        "functions"
    } else {
        ""
    }
}

/// `wall_built`: a y+ of the rows first, then the treatment the user chose at intake.
fn wall_built(sec: &Value, facts: &Value) -> R<String> {
    let lay = if is_mapping(sec) {
        let req = at(sec, "requirements")?;
        let req = if truthy(&req) { req } else { json!({}) };
        let lay = at(&req, "layers")?;
        if truthy(&lay) { lay } else { json!({}) }
    } else {
        json!({})
    };
    let yp = at(&lay, "y_plus")?;
    if matches!(
        ground_plane_rs::port::type_name(&yp),
        "int" | "float" | "bool"
    ) {
        // (an int past a float's range compares by its sign: Python compares it exactly)
        let y = match turn_rs::port::dicts::marker(&yp) {
            Some(("$int", Value::String(d))) if d.starts_with('-') => f64::NEG_INFINITY,
            Some(("$int", _)) => f64::INFINITY,
            _ => number(&yp)?,
        };
        return Ok(if y <= RESOLVED_YPLUS {
            "resolved"
        } else if y >= WALL_FN_YPLUS {
            "functions"
        } else {
            ""
        }
        .to_owned());
    }
    let c = if is_mapping(facts) {
        at(facts, "conditions")?
    } else {
        Value::Null
    };
    if !is_mapping(&c) {
        return Ok(String::new());
    }
    let said = match items_of(&c) {
        Some(m) if m.iter().any(|(k, _)| k.as_str() == Some("wall_said")) => {
            truthy(&get(&m, "wall_said"))
        }
        _ => true,
    };
    if said {
        text_at(&c, "wall")
    } else {
        Ok(String::new())
    }
}

/// engines/notes_rules `empty()`: the set with nothing asked.
fn empty() -> Value {
    json!({"sizes": {"global_mm": null, "min_edge_mm": null, "max_edge_mm": null, "growth": null,
                     "thickness_mm": null, "near_wall_mm": null},
           "kind": {"shell": null, "tria_percent_max": null, "order": null},
           "cells": {"target": null, "ceiling": null, "floor": null},
           "layers": {"count": null, "first_mm": null, "total_mm": null, "growth": null, "y_plus": null},
           "local": [],
           "physics": {"velocity_ms": null, "length_m": null, "nu_m2s": null, "reynolds": null, "fluid": null},
           "limits": [], "rows": []})
}

/// `d.setdefault(key, {})` of a dict's items, the value as a dict to change; Python's TypeError for one that is no
/// dict (a `[...] = ...` on it).
fn sub_dict(m: &mut Vec<(Value, Value)>, key: &str) -> R<Vec<(Value, Value)>> {
    if !m.iter().any(|(k, _)| k.as_str() == Some(key)) {
        m.push((json!(key), json!({})));
    }
    let v = get(m, key);
    mapping(&v).ok_or_else(|| {
        let kind = ground_plane_rs::port::type_name(&v);
        format!("TypeError: '{kind}' object does not support item assignment")
    })
}

/// `_wall_act`: words that only name the wall treatment are the same ask as the y+ that builds it.
fn wall_act(quote: &str, sec: &mut Vec<(Value, Value)>, facts: &Value) -> R<bool> {
    let said = wall_said(quote);
    if said.is_empty() {
        return Ok(false);
    }
    let words = findall(tokens_rx(), &lower(quote).replace("y+", " yplus "));
    let numeric = |w: &str| w.chars().all(|c| c.is_ascii_digit() || c == '.');
    if words
        .iter()
        .any(|w| !among(FILLER, w) && !among(WALL_WORDS, w) && !numeric(w))
    {
        return Ok(false);
    }
    let sec_v = dict_value(sec.clone());
    let built = wall_built(&sec_v, facts)?;
    if !built.is_empty() {
        return Ok(built == said);
    }
    if said != "resolved" || get(sec, "status") != "used" {
        return Ok(false);
    }
    let req = get(sec, "requirements");
    let req = if truthy(&req) { req } else { empty() };
    let mut req = py_dict(&Some(req))?;
    let mut layers = sub_dict(&mut req, "layers")?;
    put(&mut layers, "y_plus", json!(1.0));
    put(&mut req, "layers", dict_value(layers));
    let mut ph = sub_dict_get(&mut req, "physics")?;
    let c = if is_mapping(facts) {
        at(facts, "conditions")?
    } else {
        Value::Null
    };
    if let Some(cm) = mapping(&c) {
        let ph_items = ph.as_mut();
        if let Some(phm) = ph_items {
            if get(phm, "velocity_ms").is_null() && !get(&cm, "velocity_ms").is_null() {
                let v = number(&get(&cm, "velocity_ms"))?;
                put(phm, "velocity_ms", float(v));
            }
            if get(phm, "fluid").is_null() {
                let fluid = get(&cm, "fluid");
                hashable(&fluid)?;
                if matches!(fluid.as_str(), Some("air" | "water")) {
                    put(phm, "fluid", fluid);
                }
            }
        } else {
            // `ph.get(...)` on what is no dict
            let v = get(&req, "physics");
            return Err(format!(
                "AttributeError: '{}' object has no attribute 'get'",
                ground_plane_rs::port::type_name(&v)
            ));
        }
    }
    if let Some(phm) = ph.take() {
        put(&mut req, "physics", dict_value(phm));
    }
    if !req.iter().any(|(k, _)| k.as_str() == Some("rows")) {
        req.push((json!("rows"), json!([])));
    }
    let mut rows = match get(&req, "rows") {
        Value::Array(rows) => rows,
        other => {
            let kind = ground_plane_rs::port::type_name(&other);
            return Err(format!(
                "AttributeError: '{kind}' object has no attribute 'append'"
            ));
        }
    };
    rows.push(
        json!({"id": "w1", "field": "layers:y_plus", "quote": joined(quote),
                     "asked": "y+ estimate of about 1 at the walls (a resolved wall)"}),
    );
    put(&mut req, "rows", Value::Array(rows));
    put(sec, "requirements", dict_value(req));
    Ok(true)
}

/// `d.setdefault(key, {})` read as a dict (None when the value is there and no dict: `ph.get` raises only when the
/// conditions are read).
fn sub_dict_get(m: &mut Vec<(Value, Value)>, key: &str) -> R<Option<Vec<(Value, Value)>>> {
    if !m.iter().any(|(k, _)| k.as_str() == Some(key)) {
        m.push((json!(key), json!({})));
    }
    Ok(mapping(&get(m, key)))
}

/// `_acts_together`: several acts said in one breath are still only those acts.
fn acts_together(quote: &str, sec: &Value, facts: &Value, covered: &[String]) -> R<bool> {
    let said = wall_said(quote);
    if said.is_empty() || wall_built(sec, facts)? != said {
        return Ok(false);
    }
    let c = if is_mapping(facts) {
        at(facts, "conditions")?
    } else {
        Value::Null
    };
    let (fluid, speed, own) = if is_mapping(&c) {
        conditions_words(&c)?
    } else {
        (String::new(), String::new(), Vec::new())
    };
    let left = rest(quote, &[fluid, speed], covered);
    Ok(left
        .iter()
        .all(|w| among(FLOW_WORDS, w) || among(WALL_WORDS, w) || own.contains(w)))
}

/// `_stem`.
fn stem(word: &str) -> String {
    if word.chars().count() <= 4 {
        return word.to_owned();
    }
    // (the longest of the endings is the leftmost match)
    for end in ["ing", "ed", "es", "e", "s"] {
        if let Some(head) = word.strip_suffix(end) {
            return head.to_owned();
        }
    }
    word.to_owned()
}

/// The stems of a text's tokens (the small words out, when `filler`).
fn stems(text: &str, filler: bool) -> Vec<String> {
    let mut out: Vec<String> = Vec::new();
    for w in findall(tokens_rx(), &lower(text)) {
        if filler && among(FILLER, &w) {
            continue;
        }
        let s = stem(&w);
        if !out.contains(&s) {
            out.push(s);
        }
    }
    out
}

/// `_covered_by_rows`: words whose every word an applied row already holds mean that row's ask.
fn covered_by_rows(quote: &str, sec: &Value) -> R<bool> {
    let words = stems(quote, true);
    if words.is_empty() {
        return Ok(false);
    }
    let rows = if is_mapping(sec) {
        let req = at(sec, "requirements")?;
        let req = if truthy(&req) { req } else { json!({}) };
        items(&at(&req, "rows")?)?
    } else {
        Vec::new()
    };
    for r in rows {
        if !is_mapping(&r) {
            continue;
        }
        let meant = stems(&text_at(&r, "asked")?, true);
        let mut held = meant.clone();
        held.extend(stems(&text_at(&r, "quote")?, false));
        if words.iter().all(|w| held.contains(w)) && words.iter().any(|w| meant.contains(w)) {
            return Ok(true);
        }
    }
    Ok(false)
}

/// `_act_of`: the act a quote is only one of, with its line.
fn act_of(quote: &str, facts: &Value, covered: &[String], asked: &str) -> R<(String, String)> {
    if !asked.is_empty() && only_engine(quote, asked, covered)? {
        return Ok(("engine".into(), String::new()));
    }
    if only_conditions(quote, &at(facts, "conditions")?, covered)? {
        let line = conditions_line(quote, &item(facts, "conditions")?)?;
        return Ok(("conditions".into(), line));
    }
    let topo = text_at(facts, "topology")?;
    if only_kind(quote, &topo, covered)
        && let Some(said) = kind_said(&topo)
    {
        let line = format!(
            "From your notes: \"{}\" - meshed as {said}, as you said.",
            short(quote)
        );
        return Ok(("kind".into(), line));
    }
    if only_unit(quote, covered) {
        let line = format!(
            "From your notes: \"{}\" - read as the unit of the lengths in your notes.",
            short(quote)
        );
        return Ok(("unit".into(), line));
    }
    Ok((String::new(), String::new()))
}

// ------------------------------------------------------------------------------------------------
// the section, corrected

/// `_covered`: the quotes of the reading's rows.
fn covered_of(sec: &[(Value, Value)]) -> R<Vec<String>> {
    let req = get(sec, "requirements");
    let req = if is_mapping(&req) && truthy(&req) {
        req
    } else {
        json!({})
    };
    let mut out = Vec::new();
    for r in items(&at(&req, "rows")?)? {
        if is_mapping(&r) {
            out.push(text_at(&r, "quote")?);
        }
    }
    Ok(out)
}

/// `_dropped_quote`: the user's words of an ask the checks set aside.
fn dropped_quote(d: &str) -> String {
    let head = d.split_once(": ").map_or(d, |(h, _)| h).trim_matches(space);
    if head.starts_with('"') {
        head.trim_matches('"').to_owned()
    } else {
        head.to_owned()
    }
}

/// What `_apply`'s `absorbed` keeps between calls.
struct Acts {
    entries: Vec<Vec<(Value, Value)>>,
    /// where the engine's own entry is among them
    engine: Option<usize>,
    asked: String,
    covered: Vec<String>,
}

impl Acts {
    fn absorbed(
        &mut self,
        q: &str,
        engine_only: bool,
        sec: &mut Vec<(Value, Value)>,
        facts: &Value,
    ) -> R<bool> {
        if !engine_only {
            let together = wall_act(q, sec, facts)? || {
                let now = dict_value(sec.clone());
                covered_by_rows(q, &now)? || acts_together(q, &now, facts, &self.covered)?
            };
            if together {
                self.entries.push(vec![
                    (json!("act"), json!("covered")),
                    (json!("quotes"), json!([q])),
                    (json!("line"), json!("")),
                ]);
                return Ok(true);
            }
            if only_treatment(q, &at(facts, "model")?, &self.covered)? {
                self.entries.push(vec![
                    (json!("act"), json!("treatment")),
                    (json!("quotes"), json!([q])),
                    (json!("line"), json!("")),
                ]);
                return Ok(true);
            }
        }
        let (act, line) = if engine_only {
            if !self.asked.is_empty() && only_engine(q, &self.asked, &self.covered)? {
                ("engine".to_owned(), String::new())
            } else {
                (String::new(), String::new())
            }
        } else {
            act_of(q, facts, &self.covered, &self.asked)?
        };
        if act.is_empty() {
            return Ok(false);
        }
        if let (true, Some(i)) = (act == "engine", self.engine) {
            let mut quotes = match get(&self.entries[i], "quotes") {
                Value::Array(qs) => qs,
                _ => Vec::new(),
            };
            if !quotes.iter().any(|x| x.as_str() == Some(q)) {
                quotes.push(json!(q));
            }
            put(&mut self.entries[i], "quotes", Value::Array(quotes));
        } else if !self
            .entries
            .iter()
            .any(|e| get(e, "line").as_str() == Some(line.as_str()))
        {
            self.entries.push(vec![
                (json!("act"), json!(act)),
                (json!("quotes"), json!([q])),
                (json!("line"), json!(line)),
            ]);
        }
        Ok(true)
    }
}

/// `_apply`: the section with each quote that is only an act taken out of its lists, and the acts said.
fn apply_to(mut sec: Vec<(Value, Value)>, notes: &str, facts: &Value) -> R<Value> {
    if get(&sec, "status") == "none" || notes.trim_matches(space).is_empty() {
        return Ok(dict_value(sec));
    }
    let (asked, quote) = asked_of(notes)?;
    let mut acts = Acts {
        entries: Vec::new(),
        engine: None,
        asked: asked.clone(),
        covered: Vec::new(),
    };
    if !asked.is_empty() {
        acts.entries.push(engine_entry_of(&asked, &quote, facts)?);
        acts.engine = Some(0);
    }
    acts.covered = covered_of(&sec)?;
    let mut gone: Vec<String> = Vec::new();
    let (mut kept_not, mut kept_drop, mut kept_mesh) = (Vec::new(), Vec::new(), Vec::new());
    for q in items(&get(&sec, "not_applied"))? {
        if acts.absorbed(&py_str(&q)?, false, &mut sec, facts)? {
            gone.push(format!(
                "Not applied: \"{}\" - {NO_SETTING_MATCHES}.",
                short(&py_str(&q)?)
            ));
        } else {
            kept_not.push(q);
        }
    }
    for d in items(&get(&sec, "dropped"))? {
        if acts.absorbed(&dropped_quote(&py_str(&d)?), true, &mut sec, facts)? {
            gone.push(format!("Not applied: {}.", py_str(&d)?));
        } else {
            kept_drop.push(d);
        }
    }
    let req = get(&sec, "requirements");
    let req = mapping(&req).map(|_| req);
    let mesh = match &req {
        Some(r) if truthy(r) => at(r, "not_mesh")?,
        _ => Value::Null,
    };
    for e in items(&mesh)? {
        if is_mapping(&e) && acts.absorbed(&text_at(&e, "quote")?, false, &mut sec, facts)? {
            let q = short(&text_at(&e, "quote")?);
            let instead = at(&e, "instead")?;
            let instead = if truthy(&instead) {
                py_str(&instead)?
            } else {
                NOT_MESH_DEFAULT.to_owned()
            };
            gone.push(format!("{NOT_MESH_LEAD}: \"{q}\" - {instead}."));
        } else {
            kept_mesh.push(e);
        }
    }
    if acts.entries.is_empty() {
        return Ok(dict_value(sec));
    }
    put(&mut sec, "not_applied", Value::Array(kept_not));
    put(&mut sec, "dropped", Value::Array(kept_drop));
    if let Some(r) = req.filter(|r| at(r, "not_mesh").is_ok_and(|m| !m.is_null())) {
        let now = get(&sec, "requirements");
        let mut new = py_dict(&Some(if truthy(&now) { now } else { r }))?;
        if kept_mesh.is_empty() {
            new.retain(|(k, _)| k.as_str() != Some("not_mesh"));
        } else {
            put(&mut new, "not_mesh", Value::Array(kept_mesh));
        }
        put(&mut sec, "requirements", dict_value(new));
    }
    let entries: Vec<Value> = acts.entries.iter().cloned().map(dict_value).collect();
    put(&mut sec, KEY, Value::Array(entries.clone()));
    if let Value::Array(lines) = get(&sec, "lines") {
        let kept: Vec<Value> = lines
            .into_iter()
            .filter(|w| !gone.iter().any(|g| equal(w, &json!(g))))
            .collect();
        let mut cut = kept.len();
        for (i, w) in kept.iter().enumerate() {
            let w = py_str(w)?;
            if w.starts_with("Not applied") || w.starts_with(NOT_MESH_LEAD) {
                cut = i;
                break;
            }
        }
        let mut all: Vec<Value> = kept[..cut].to_vec();
        for e in &entries {
            all.push(item(e, "line")?);
        }
        all.extend_from_slice(&kept[cut..]);
        put(&mut sec, "lines", Value::Array(all.clone()));
        if get(&sec, "status") != "used" {
            let mut words = Vec::new();
            for w in &all {
                match w {
                    Value::String(s) => words.push(s.clone()),
                    other => {
                        let kind = ground_plane_rs::port::type_name(other);
                        return Err(format!(
                            "TypeError: sequence item {}: expected str instance, {kind} found",
                            words.len()
                        ));
                    }
                }
            }
            put(&mut sec, "note", json!(words.join(" ")));
        }
    }
    Ok(dict_value(sec))
}

/// Port of `apply` (`src/meshpipeline/engines/notes_acted.py:376`).
pub fn apply(sec: Option<Value>, notes: String, facts: Option<Value>) -> Result<Value, String> {
    let sec = sec.unwrap_or_default();
    let Some(own) = mapping(&sec) else {
        return Ok(sec);
    };
    let facts = facts.filter(truthy).unwrap_or_else(|| json!({}));
    // (the reading as it was, whatever goes wrong)
    Ok(apply_to(own.clone(), &notes, &facts).unwrap_or_else(|_| dict_value(own)))
}

/// Port of `engine_entry` (`src/meshpipeline/engines/notes_acted.py:467`).
pub fn engine_entry(sec: Option<Value>) -> Result<Option<Value>, String> {
    let sec = sec.unwrap_or_default();
    let base = if truthy(&sec) { sec } else { json!({}) };
    for e in items(&at(&base, KEY)?)? {
        if let Some(m) = mapping(&e)
            && get(&m, "act") == "engine"
        {
            return Ok(Some(dict_value(m)));
        }
    }
    Ok(None)
}

/// `(v or [""])[0]`.
fn first_of(v: &Value) -> R<Value> {
    let v = if truthy(v) { v.clone() } else { json!([""]) };
    if is_mapping(&v) {
        return Err("KeyError: 0".into());
    }
    if let Some(("$set", _)) = turn_rs::port::dicts::marker(&v) {
        return Err("TypeError: 'set' object is not subscriptable".into());
    }
    match turn_rs::port::dicts::iterate(&v) {
        Some(all) => Ok(all.into_iter().next().unwrap_or_default()),
        None => Err(format!(
            "TypeError: '{}' object is not subscriptable",
            ground_plane_rs::port::type_name(&v)
        )),
    }
}

/// Port of `report_row` (`src/meshpipeline/engines/notes_acted.py:475`).
pub fn report_row(sec: Option<Value>, engine: String) -> Result<Option<Value>, String> {
    let Some(mut e) = engine_entry(sec)? else {
        return Ok(None);
    };
    let named = if engine.is_empty() {
        text_at(&e, "used")?
    } else {
        engine
    };
    let used = lower(named.trim_matches(space));
    if !used.is_empty() && !equal(&json!(used), &at(&e, "used")?) {
        let asked = py_str(&item(&e, "engine")?)?;
        let quote = py_str(&first_of(&at(&e, "quotes")?)?)?;
        e = dict_value(engine_entry_of(&asked, &quote, &json!({"engine": used}))?);
    }
    let met = at(&e, "met")?;
    let mut row = Map::new();
    row.insert("id".into(), json!("e1"));
    row.insert("field".into(), json!(ENGINE_FIELD));
    row.insert("asked".into(), item(&e, "asked")?);
    row.insert("applied".into(), json!(true));
    let excess = i32::from(met == json!(false));
    row.insert("met".into(), if met.is_null() { json!(true) } else { met });
    row.insert("excess".into(), json!(excess));
    row.insert(
        "delivered".into(),
        json!(str_or_empty(&at(&e, "delivered")?)?),
    );
    Ok(Some(Value::Object(row)))
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn a_stem_loses_its_longest_ending() {
        assert_eq!(stem("meshing"), "mesh");
        assert_eq!(stem("cases"), "cas");
        assert_eq!(stem("walls"), "wall");
        assert_eq!(stem("wall"), "wall");
        assert_eq!(stem("refined"), "refin");
    }

    #[test]
    fn sentences_split_after_a_stop() {
        let got = sentences("Use snappy. 2 mm cells!\nkeep it\n\n".into()).unwrap();
        assert_eq!(got, vec!["Use snappy", "2 mm cells", "keep it"]);
    }

    #[test]
    fn the_wall_said() {
        assert_eq!(wall_said("resolve the wall please"), "resolved");
        assert_eq!(wall_said("wall functions are fine"), "functions");
        assert_eq!(wall_said("nothing"), "");
    }

    #[test]
    fn a_quote_set_aside() {
        assert_eq!(
            dropped_quote("\"5 layers\": too many: not applied"),
            "5 layers"
        );
    }
}
