//! The Rust port of `src/meshpipeline/engines/standard_lines.py`: the team's meshing standard as its lines - its
//! section from one answer of the model, checked by the reader's rules (`checked`, over notes-rules-rs), and the
//! settings page's confirmation of what was understood (`understood`).
//!
//! `lines` is ported as `understood` calls it: for the settings page, with no route, no kind of mesh and the notes'
//! own section "none" (`not_on_route` then only knows a row typed with a pick and placed nowhere; the route's own
//! reasons are engines/fea_requirements' and shell_requirements', which the page never asks).

#![forbid(unsafe_code)]

pub mod app;

use notes_rules_rs::port::check::{check, check_raw, loads};
use notes_rules_rs::port::rules::{
    NOT_MESH_DEFAULT, R, dict, export, get, py_str, quoted, section_of, short, squash,
    strictness_said, text_of, truthy,
};
use notes_rules_rs::port::text::{first, strip, words};
use notes_rules_rs::rx;
use serde_json::{Value, json};
use turn_rs::port::{at, equal, items, text_at};

/// `GUIDANCE_WORDS` (engines/mesh_requirements).
const GUIDANCE_WORDS: &str = "kept as guidance for the mesh planning";
/// `ELSEWHERE_WORDS`.
const ELSEWHERE_WORDS: &str = "put sizes for one part, or shell or solid, in a run's notes";
/// `NOT_PLACED` and `NOT_PLACED_WHY` (engines/mesh_requirements, NOTE-34).
const NOT_PLACED: &str = "not_placed:";
const NOT_PLACED_WHY: &str = concat!(
    "this mesh cannot set that on some faces only, so it was not applied - and not applied to the whole ",
    "mesh either, since you asked for it on those faces"
);

fn guidance_lead() -> String {
    format!("From your settings, {GUIDANCE_WORDS}")
}

/// `words_read`: the standard as the model is shown it (one note of the settings' own source).
fn read(text: &str) -> R<String> {
    notes_rules_rs::port::rules::notes_of(
        &json!({"user_notes": [{"text": text, "source": "settings"}], "user_id": ""}),
    )
}

rx!(mm_said, r"\bmm\b|millimet", true);
rx!(cm_said, r"\bcm\b|centimet", true);
rx!(
    m_said,
    r"\bmetres?\b|\bmeters?\b|\bunits?\s*[:=]?\s*m\b",
    true
);
rx!(in_said, r"\binch|\binches\b|\bunits?\s*[:=]?\s*in\b", true);
rx!(um_said, "\\bum\\b|\u{b5}m|\u{3bc}m|micron", true);

/// `_UNIT_SAID[unit]` and `_UNIT_NAME[unit]`.
fn unit_said(unit: &str) -> Option<(&'static notes_rules_rs::port::text::Rx, &'static str)> {
    Some(match unit {
        "mm" => (mm_said(), "millimetres"),
        "cm" => (cm_said(), "centimetres"),
        "m" => (m_said(), "metres"),
        "in" => (in_said(), "inches"),
        "um" => (um_said(), "microns"),
        _ => return None,
    })
}

/// `str(raw.get("stated_unit") or "none").strip().lower()`.
fn stated_of(raw: &Value) -> R<String> {
    let v = get(raw, "stated_unit");
    let t = if truthy(v) { py_str(v)? } else { "none".into() };
    Ok(strip(&t).to_lowercase())
}

/// `_stated_unit`: the unit the standard gives once for all its numbers, when it also says it in words.
fn stated_unit(raw: Option<&Value>, text: &str) -> R<Option<String>> {
    let Some(raw) = raw else { return Ok(None) };
    let unit = if dict(raw).is_some() {
        stated_of(raw)?
    } else {
        "none".into()
    };
    Ok(unit_said(&unit)
        .filter(|(rx, _)| rx.found(text))
        .map(|_| unit))
}

/// `_elsewhere`: the standard's words for one part or for shell or solid, told back as not applied.
fn elsewhere(raw: Option<&Value>, text: &str) -> R<Vec<String>> {
    let Some(raw) = raw else {
        return Ok(Vec::new());
    };
    let said = read(text)?;
    let (norm, squashed) = (notes_rules_rs::port::rules::norm(&said), squash(&said));
    let mut out: Vec<String> = Vec::new();
    if let Value::Array(other) = get(raw, "other") {
        for e in other {
            if dict(e).is_none() || py_str(get(e, "kind"))? != "elsewhere" {
                continue;
            }
            let quote = first(&words(&text_of(get(e, "quote"))?).join(" "), 400).to_owned();
            if !quote.is_empty() && quoted(&quote, &norm, &squashed) && !out.contains(&quote) {
                out.push(quote);
            }
        }
    }
    out.truncate(20);
    Ok(out)
}

rx!(
    not_a_file,
    r"check|limit|quality|criteri|warp|aspect|jacobian|angle|skew|taper",
    true
);
rx!(nastran, r"\bnastran\b|\bbdf\b", true);
rx!(abaqus, r"\babaqus\b", true);
rx!(calculix, r"\bcalculix\b|\bccx\b", true);
rx!(ansys, r"\bansys\b|\bmapdl\b|\bcdb\b", true);

/// `_solver_files`: each solver file a short line names, as "Name (.ext)".
fn solver_files(q: &str) -> Vec<String> {
    if words(q).len() > 6 || not_a_file().found(q) {
        return Vec::new();
    }
    let all = [
        ("Nastran", nastran(), ".bdf"),
        ("Abaqus", abaqus(), ".inp"),
        ("CalculiX", calculix(), ".inp"),
        ("Ansys", ansys(), ".cdb"),
    ];
    all.iter()
        .filter(|(_, rx, _)| rx.found(q))
        .map(|(name, _, ext)| format!("{name} ({ext})"))
        .collect()
}

/// `x in kinds` for a list's items.
fn has(kinds: &[Value], x: &str) -> bool {
    kinds.iter().any(|k| equal(k, &json!(x)))
}

/// `_fits`: whether words for `kinds` of mesh apply to this run's.
fn fits(kinds: &[Value], route: &str, here: &str) -> R<bool> {
    if has(kinds, "any") || (route != "flow" && route != "fea") {
        return Ok(true);
    }
    if route == "flow" {
        return Ok(has(kinds, "cfd"));
    }
    for k in kinds {
        turn_rs::port::dicts::hashable(k)?;
    }
    let built: &[&str] = match here {
        "shell" => &["shell"],
        "solid" => &["solid"],
        _ => &["shell", "solid"],
    };
    Ok(built.iter().any(|b| has(kinds, b)))
}

/// `list(v or ["any"])`.
fn kinds_list(v: &Value) -> R<Vec<Value>> {
    if truthy(v) {
        ground_plane_rs::port::iterate(v)
    } else {
        Ok(vec![json!("any")])
    }
}

/// `_kinds_of`: the kinds of mesh a standard's row speaks to.
fn kinds_of(row: &Value, req: &Value) -> R<Vec<Value>> {
    let tag = at(req, "applies_to")?;
    let tag = if turn_rs::port::is_mapping(&tag) {
        tag
    } else {
        json!({})
    };
    let rq = squash(&text_at(row, "quote")?);
    for ln in items(&at(&tag, "lines")?)? {
        let lq = squash(&text_at(&ln, "quote")?);
        if !lq.is_empty() && !rq.is_empty() && (rq.contains(&lq) || lq.contains(&rq)) {
            return kinds_list(&at(&ln, "kinds")?);
        }
    }
    kinds_list(&at(&tag, "whole")?)
}

/// What `_for_route` hands the reader: the answer as given, or as it is with the lines for other kinds set aside.
enum Answer<'a> {
    Given(&'a str),
    Kept(Value),
}

/// `_for_route` (STD-5): the entries whose own line is tagged for other kinds of mesh set aside first.
fn for_route<'a>(arguments: &'a str, route: &str, here: &str) -> R<(Answer<'a>, Vec<String>)> {
    let given = || Ok((Answer::Given(arguments), Vec::new()));
    if route != "flow" && route != "fea" {
        return given();
    }
    let Some(mut raw) = loads(arguments)? else {
        return given();
    };
    let tag = if dict(&raw).is_some() {
        get(&raw, "applies_to").clone()
    } else {
        Value::Null
    };
    let lines = if turn_rs::port::is_mapping(&tag) {
        at(&tag, "lines")?
    } else {
        Value::Null
    };
    if !truthy(&lines) {
        return given();
    }
    let line_kinds = |quote: &str| -> R<Option<Vec<Value>>> {
        let rq = squash(quote);
        for ln in ground_plane_rs::port::iterate(&lines)? {
            let lq = if turn_rs::port::is_mapping(&ln) {
                squash(&text_at(&ln, "quote")?)
            } else {
                String::new()
            };
            if !lq.is_empty() && !rq.is_empty() && (rq.contains(&lq) || lq.contains(&rq)) {
                return kinds_list(&at(&ln, "kinds")?).map(Some);
            }
        }
        Ok(None)
    };
    let mut gone: Vec<String> = Vec::new();
    let keys: Vec<String> = dict(&raw)
        .map(|m| m.keys().cloned().collect())
        .unwrap_or_default();
    for k in keys {
        if matches!(k.as_str(), "other" | "strictness" | "applies_to") {
            continue;
        }
        let Some(Value::Array(v)) = dict(&raw).and_then(|m| m.get(&k)).cloned() else {
            continue;
        };
        let mut kept = Vec::new();
        for e in v {
            let q = if turn_rs::port::is_mapping(&e) {
                text_at(&e, "quote")?
            } else {
                String::new()
            };
            let kinds = if q.is_empty() { None } else { line_kinds(&q)? };
            if let Some(kinds) = kinds
                && !fits(&kinds, route, here)?
            {
                if !gone.contains(&q) {
                    gone.push(q);
                }
                continue;
            }
            kept.push(e);
        }
        if let Some(m) = raw.as_object_mut() {
            m.insert(k, Value::Array(kept));
        }
    }
    if gone.is_empty() {
        given()
    } else {
        Ok((Answer::Kept(raw), gone))
    }
}

/// `_drop_row`: a row and the value it set taken out of a set.
fn drop_row(req: &mut Value, row: &Value) -> R<()> {
    let field = text_at(row, "field")?;
    let rid = at(row, "id")?;
    let Some(m) = req.as_object_mut() else {
        return Ok(());
    };
    for (k, v) in m.iter_mut() {
        if let Value::Array(list) = v {
            // a row by its id; an entry of another list when it is a dict of that id
            list.retain(|e| !((k == "rows" || dict(e).is_some()) && equal(get(e, "id"), &rid)));
        }
    }
    let slot = |part: &str, key: &str, m: &mut serde_json::Map<String, Value>| {
        if let Some(Value::Object(p)) = m.get_mut(part) {
            p.insert(key.into(), Value::Null);
        }
    };
    match field.as_str() {
        "global" => slot("sizes", "global_mm", m),
        "min_edge" => slot("sizes", "min_edge_mm", m),
        "max_edge" => slot("sizes", "max_edge_mm", m),
        "thickness" => slot("sizes", "thickness_mm", m),
        "near_wall" => slot("sizes", "near_wall_mm", m),
        "layers:count" => slot("layers", "count", m),
        "layers:first_height" => slot("layers", "first_mm", m),
        "layers:total_thickness" => slot("layers", "total_mm", m),
        "layers:growth" => slot("layers", "growth", m),
        "layers:y_plus" => slot("layers", "y_plus", m),
        f if f.starts_with("cells:") => slot("cells", &f["cells:".len()..], m),
        "growth" => slot("sizes", "growth", m),
        "quads_only" | "triangles_only" => slot("kind", "shell", m),
        "max_triangle_percent" => slot("kind", "tria_percent_max", m),
        "linear" | "quadratic" => slot("kind", "order", m),
        "free_mesh" | "no_washers" | "structured" => slot("kind", "structure", m),
        _ => {}
    }
    Ok(())
}

/// `checked`: the standard's section from one answer, checked by the reader's rules.
fn checked_of(
    arguments: &str,
    text: &str,
    said: &str,
    route: &str,
    key: Value,
    source: Value,
    here: &str,
) -> Result<Value, String> {
    let (answer, other_kinds) = for_route(arguments, route, here)?;
    let notes = read(said)?;
    let raw = match &answer {
        Answer::Given(a) => loads(a)?,
        Answer::Kept(v) => Some(v.clone()),
    };
    let (mut req, dropped, mut not_applied) = match answer {
        Answer::Given(a) => check(a, &notes, route)?,
        Answer::Kept(v) => check_raw(v, &notes, route)?,
    };
    let unit = stated_unit(raw.as_ref(), text)?;
    if let Some((rx, _)) = unit.as_deref().and_then(unit_said) {
        not_applied.retain(|q| !(words(q).len() <= 5 && rx.found(q)));
    }
    let mut files: Vec<Value> = Vec::new();
    if route != "flow" {
        for q in not_applied.clone() {
            let got = solver_files(&q);
            if !got.is_empty() {
                files.push(json!(
                    [q.clone()].into_iter().chain(got).collect::<Vec<_>>()
                ));
                if let Some(i) = not_applied.iter().position(|x| *x == q) {
                    not_applied.remove(i);
                }
            }
        }
        let nm: Vec<Value> = match get(&req, "not_mesh") {
            v if truthy(v) => ground_plane_rs::port::iterate(v)?,
            _ => Vec::new(),
        };
        let mut left = nm.clone();
        for e in &nm {
            let got = solver_files(&text_of(get(e, "quote"))?);
            if !got.is_empty() {
                files.push(json!(
                    [py_str(get(e, "quote"))?]
                        .into_iter()
                        .chain(got)
                        .collect::<Vec<_>>()
                ));
                if let Some(i) = left.iter().position(|x| x == e) {
                    left.remove(i);
                }
            }
        }
        if let Some(m) = req.as_object_mut() {
            if left.is_empty() {
                m.shift_remove("not_mesh");
            } else if m.contains_key("not_mesh") {
                m.insert("not_mesh".into(), Value::Array(left));
            }
        }
    }
    let mut elsewhere = elsewhere(raw.as_ref(), text)?;
    if route == "fea" {
        let local: Vec<Value> = items(get(&req, "rows"))?
            .into_iter()
            .filter(|r| get(r, "field") == "local")
            .collect();
        for row in local {
            drop_row(&mut req, &row)?;
            let q = get(&row, "quote");
            if truthy(q) {
                let q = py_str(q)?;
                if !elsewhere.contains(&q) {
                    elsewhere.push(q);
                }
            }
        }
    }
    let mut sec = section_of(
        json!("used"),
        &req,
        &json!(dropped),
        &json!(not_applied),
        json!(""),
        key,
        source,
    )?;
    if let Some(m) = sec.as_object_mut() {
        m.insert(
            "stated_unit".into(),
            unit.map_or(Value::Null, Value::String),
        );
        m.insert("elsewhere".into(), json!(elsewhere));
        m.insert("solver_files".into(), Value::Array(files));
        if !other_kinds.is_empty() {
            m.insert("other_kinds".into(), json!(other_kinds));
        }
    }
    Ok(sec)
}

/// `guidance_split`: the standard's lines that are no setting, for this run's kind of mesh and for others.
fn split_of(sec: &Value, route: &str, here: &str) -> R<(Vec<Value>, Vec<String>)> {
    let s = if turn_rs::port::is_mapping(sec) {
        sec.clone()
    } else {
        json!({})
    };
    if at(&s, "status")? != "used" {
        return Ok((Vec::new(), Vec::new()));
    }
    let req = at(&s, "requirements")?;
    let req = if turn_rs::port::is_mapping(&req) {
        req
    } else {
        json!({})
    };
    let mut got: Vec<(String, String)> = Vec::new();
    for q in items(&at(&s, "not_applied")?)? {
        if !strip(&text_of(&q)?).is_empty() {
            got.push((py_str(&q)?, String::new()));
        }
    }
    for e in items(&turn_rs::port::at_or(&req, "not_mesh")?)? {
        if turn_rs::port::is_mapping(&e) && !strip(&text_at(&e, "quote")?).is_empty() {
            let hint = text_at(&e, "instead")?;
            let hint = if hint == NOT_MESH_DEFAULT {
                String::new()
            } else {
                hint
            };
            got.push((py_str(&at(&e, "quote")?)?, hint));
        }
    }
    let (mut kept, mut off): (Vec<(String, String)>, Vec<String>) = (Vec::new(), Vec::new());
    for (q, hint) in got {
        if kept.iter().any(|(k, _)| *k == q) || off.contains(&q) {
            continue;
        }
        if fits(&kinds_of(&json!({"quote": q}), &req)?, route, here)? {
            kept.push((q, hint));
        } else {
            off.push(q);
        }
    }
    Ok((
        kept.into_iter()
            .map(|(q, i)| json!({"quote": q, "instead": i}))
            .collect(),
        off,
    ))
}

/// `guidance_line`: one line of guidance in plain words.
fn line_of(g: &Value, page: bool) -> R<String> {
    let instead = at(g, "instead")?;
    let hint = if truthy(&instead) {
        format!(" ({})", py_str(&instead)?)
    } else {
        String::new()
    };
    let lead = if page {
        capital(GUIDANCE_WORDS)
    } else {
        guidance_lead()
    };
    Ok(format!(
        "{lead}: \"{}\"{hint}.",
        short(&text_at(g, "quote")?)
    ))
}

fn capital(t: &str) -> String {
    said_kind_rs::port::capital(t)
}

rx!(token, r"[a-z0-9]+", false);

/// `kind_said_here`: the quote only names the kind of mesh this run builds.
fn said_here(quote: &str, here: &str) -> bool {
    const SHELL: &str = "shell shells midsurface mid surface surfaces 2d plate plates";
    const SOLID: &str = "solid solids tet tets tetra tetrahedra tetrahedral tetrahedron 3d volume";
    const FILLER: &str = "mesh meshes meshed meshing element elements use used using a an the please as it make made \
        only we want always with of in for be is are should must type kind model";
    let low = quote.to_lowercase();
    let toks = token().texts(&low);
    if toks.is_empty() || toks.iter().any(|t| t.chars().all(|c| c.is_ascii_digit())) {
        return false;
    }
    let among = |list: &str, t: &str| list.split_whitespace().any(|w| w == t);
    let shell = toks.iter().any(|t| among(SHELL, t));
    let solid = toks.iter().any(|t| among(SOLID, t));
    if !(shell || solid)
        || !toks
            .iter()
            .all(|t| among(FILLER, t) || among(SHELL, t) || among(SOLID, t))
    {
        return false;
    }
    match here {
        "shell" => !solid,
        "solid" => !shell,
        "mixed" => true,
        _ => false,
    }
}

/// `lines` as the settings page asks it: the standard's own section, the notes' section "none", no route.
fn page_lines(settings: &Value, merged: &Value) -> R<Vec<String>> {
    let s_used = get(settings, "status") == "used";
    let mut out: Vec<String> = Vec::new();
    if !s_used && !get(settings, "status").is_null() && get(settings, "status") != "none" {
        let note = get(settings, "note");
        out.push(if truthy(note) {
            py_str(note)?
        } else {
            "Your team's meshing settings were not applied this run: Opus, which reads them, gave no answer.".into()
        });
    }
    let rows = items(get(merged, "rows"))?;
    let unit = if s_used {
        get(settings, "stated_unit").clone()
    } else {
        Value::Null
    };
    for r in &rows {
        if get(r, "from") != "settings" {
            continue;
        }
        let asked = py_str(get(r, "asked"))?;
        if text_of(get(r, "field"))?.starts_with(NOT_PLACED) {
            out.push(format!(
                "Not for this mesh (your settings): {asked} - {NOT_PLACED_WHY}."
            ));
        } else {
            out.push(format!("From your settings: {asked}."));
        }
    }
    if truthy(&unit) {
        let name = unit_said(&py_str(&unit)?)
            .map(|(_, n)| n)
            .ok_or_else(|| format!("KeyError: {unit}"))?;
        out.push(format!(
            "From your settings: lengths with no unit are in {name}."
        ));
    }
    if s_used {
        for f in items(get(settings, "solver_files"))? {
            let all = ground_plane_rs::port::iterate(&f)?;
            let files = all.iter().skip(1).map(py_str).collect::<R<Vec<_>>>()?;
            out.push(format!(
                "From your settings: {} files - every FEA run delivers them.",
                files.join(" and ")
            ));
        }
    }
    out.extend(strictness_said(merged)?);
    if s_used && get(settings, "source") == "saved" && truthy(get(settings, "note")) {
        out.push(py_str(get(settings, "note"))?);
    }
    if s_used {
        for d in items(get(settings, "dropped"))? {
            out.push(format!("Not applied (your settings): {}.", py_str(&d)?));
        }
        for q in items(get(settings, "elsewhere"))? {
            if !said_here(&py_str(&q)?, "") {
                out.push(format!(
                    "Not applied (your settings): \"{}\" - {ELSEWHERE_WORDS}.",
                    short(&py_str(&q)?)
                ));
            }
        }
        for g in split_of(settings, "", "")?.0 {
            out.push(line_of(&g, false)?);
        }
    }
    Ok(out)
}

/// `understood`: the settings page's confirmation of what the reader understood.
fn understood_of(text: &str, reading: &Value) -> R<Vec<String>> {
    let t = strip(text);
    let args = if turn_rs::port::is_mapping(reading) {
        at(reading, "arguments")?
    } else {
        Value::Null
    };
    let Value::String(args) = args else {
        return Ok(Vec::new());
    };
    if t.is_empty() {
        return Ok(Vec::new());
    }
    let key = turn_rs::port::str_or_empty(&turn_rs::port::at_or(reading, "key")?)?;
    let sec = checked_of(&args, t, t, "", json!(key), json!("kept"), "")?;
    let mut merged = get(&sec, "requirements").clone();
    if let Some(rows) = merged.get_mut("rows").and_then(Value::as_array_mut) {
        for r in rows.iter_mut().filter_map(Value::as_object_mut) {
            r.insert("from".into(), json!("settings"));
        }
    }
    let lead_g = guidance_lead();
    let mut out = Vec::new();
    for line in page_lines(&sec, &merged)? {
        if let Some(rest) = line.strip_prefix(&lead_g) {
            out.push(capital(GUIDANCE_WORDS) + rest);
            continue;
        }
        let mut line = line;
        for lead in [
            "From your settings: ",
            "Not applied (your settings): ",
            "Not a mesh setting (your settings): ",
        ] {
            if let Some(rest) = line.strip_prefix(lead) {
                line = if lead.starts_with("From") {
                    capital(rest)
                } else if lead.starts_with("Not applied") {
                    format!("Not applied: {rest}")
                } else {
                    format!("Not a mesh setting: {rest}")
                };
            }
        }
        out.push(line);
    }
    Ok(out)
}

// ------------------------------------------------------------------------------------------------
// the exports

/// Port of `words_read`.
pub fn words_read(text: Value) -> Result<Value, String> {
    export([text], |[t]| Ok(json!(read(&py_str(&t)?)?)))
}

/// Port of `checked`.
///
/// `route`, `key`, `source` and `here` default to `""` in the source.
pub fn checked(
    arguments: Value,
    text: Value,
    route: Option<Value>,
    key: Option<Value>,
    source: Option<Value>,
    here: Option<Value>,
) -> Result<Value, String> {
    let blank = || json!("");
    let args = [
        arguments,
        text,
        route.unwrap_or_else(blank),
        key.unwrap_or_else(blank),
        source.unwrap_or_else(blank),
        here.unwrap_or_else(blank),
    ];
    export(args, |[a, t, route, key, source, here]| {
        // `words_read(text)` reads `str(text)`, `_stated_unit` `str(text or "")`
        let (a, said, t) = (text_of(&a)?, py_str(&t)?, text_of(&t)?);
        checked_of(
            &a,
            &t,
            &said,
            &py_str(&route)?,
            key,
            source,
            &py_str(&here)?,
        )
    })
}

/// Port of `guidance_split`.
///
/// `here` defaults to `""` in the source.
pub fn guidance_split(
    sec: Option<Value>,
    route: Value,
    here: Option<Value>,
) -> Result<Value, String> {
    export(
        [
            sec.unwrap_or_default(),
            route,
            here.unwrap_or_else(|| json!("")),
        ],
        |[s, route, here]| {
            let (kept, off) = split_of(&s, &py_str(&route)?, &py_str(&here)?)?;
            Ok(json!({"$tuple": [kept, off]}))
        },
    )
}

/// Port of `guidance_line`.
///
/// `page` defaults to `False` in the source.
pub fn guidance_line(g: Value, page: bool) -> Result<Value, String> {
    export([g], |[g]| Ok(json!(line_of(&g, page)?)))
}

/// Port of `kind_said_here`.
pub fn kind_said_here(quote: Value, here: Value) -> Result<Value, String> {
    export([quote, here], |[q, h]| {
        Ok(json!(said_here(&text_of(&q)?, &text_of(&h)?)))
    })
}

/// Port of `understood`.
pub fn understood(text: Value, reading: Option<Value>) -> Result<Value, String> {
    export([text, reading.unwrap_or_default()], |[t, r]| {
        Ok(json!(understood_of(&text_of(&t)?, &r)?))
    })
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn kind_only_lines() {
        assert!(said_here("Shell mesh.", "shell"));
        assert!(!said_here("Shell mesh.", ""));
        assert!(!said_here("Shell mesh 2 mm", "shell"));
        assert_eq!(
            solver_files("Nastran BDF output"),
            vec!["Nastran (.bdf)".to_owned()]
        );
    }
}
