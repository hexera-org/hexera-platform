//! The Rust port of `src/meshpipeline/application/brief_card.py`: the plan card's brief as plain data (before its checks
//! and labels) - the session's columns and what build_brief read for it made into the card's fields: the purpose,
//! engine and input, the boundaries and why (geometry-declaration-rs), what the check said, the shell or mix the part is
//! meshed as (`shell_check.card_mesh_as`, `card_elements`, `card_engine_settings`, ported here), the repair choice and
//! its plan, the user's notes (user-notes-rs) and the mesh rows (`mesh_plan_of`).

#![forbid(unsafe_code)]

use display_names_rs::port::{lower, py_space};
use num_bigint::BigInt;
use serde_json::{Map, Value, json};
use turn_rs::port::dicts::{dict_value, items_of, iterate, py_dict, py_type};
use turn_rs::port::{equal, int, number, py_int, py_str};
use unicode_general_category::{GeneralCategory as G, get_general_category};
use vocabulary_rs::port::truthy;

type R<T> = Result<T, String>;

/// `engines/fea_review.FEA_PURPOSE`.
const FEA_PURPOSE: &str = "structural";
/// `contracts/flow_conditions.DEFAULT_WORDS`: why a size is the one the plan chose.
const DEFAULT_WORDS: &str = "the default";
/// `model_spec.READING_WORDS`.
const READING_WORDS: &str = "Reading your notes…";
/// `contracts/plan_words.PLAN_HEX_ELEMENTS`.
const PLAN_HEX_ELEMENTS: &str =
    "8-node hexahedra where the part sweeps; tetrahedra where it does not";
/// `UPDATING`: the base row while a typed ask is costed.
const UPDATING: &str = " - updating for what you typed";
/// `_TET_WORDS`, `_SHELL_WORDS`, `_TRIA_WORDS` and the flow engines `_FLOW_WORDS` names (their one value).
const TET_WORDS: [(i64, &str); 2] = [(1, "4-node tets"), (2, "10-node tets")];
const SHELL_WORDS: &str = "4-node quads, a few triangles";
const TRIA_WORDS: &str = "3-node triangles";
const FLOW_ENGINES: [&str; 3] = ["snappy", "snappyhexmesh", "cfmesh"];
const FLOW_WORDS: &str = "hex-dominant cells";
/// `_REPAIR_LABELS`.
const REPAIR_LABELS: [(&str, &str); 3] = [
    ("meshing", "Repair + mesh"),
    ("standalone", "Repair CAD only"),
    ("off", "Mesh only"),
];
/// `cad/repair/limits.AUTO_ACCEPT_MM`.
const AUTO_ACCEPT_MM: f64 = 0.1;
/// `geometry_confirmation.REPAIR_BYPASS_WORDS`.
const REPAIR_BYPASS_WORDS: &str = "Repairs are accepted without review (auto_accept_repairs).";
/// `shell_check.CARD_LABELS` (`purpose_map.MESH_SHELL`, `MESH_MIXED`) and the declaration heads that settle them.
const SHELL_LABEL: &str = "Shell (mid-surface, plate elements)";
const MIXED_LABEL: &str = "Shell + solid (thin walls shell, thick regions solid)";
const SHELL_HEAD: &str = "Meshed as: a shell - the mid-surface with plate elements, each with its wall thickness, in \
                          Nastran, CalculiX, Abaqus and Ansys files.";
const MIXED_HEAD: &str = "Meshed as: shell where thin, solid where thick - plate elements on the thin walls joined to \
                          tetrahedra in the thick regions, in Nastran, CalculiX, Abaqus and Ansys files. The solid mesh \
                          is made beside it, as before.";
const SURFACE_HEAD: &str = "Meshed as: a shell - plate elements on the surface as given, in Nastran, CalculiX, Abaqus and Ansys files.";
/// `shell_check.SHELL_ELEMENTS`, `MIXED_ELEMENTS`, `TRIA_ELEMENTS`, `TRIA_MIXED_ELEMENTS`.
const SHELL_ELEMENTS: &str = "Shell: linear plates (4-node quads, a few 3-node triangles)";
const MIXED_ELEMENTS: &str = "Thin walls: linear plates (4-node quads, a few 3-node triangles)";
const TRIA_ELEMENTS: &str = "Shell: linear plates (3-node triangles)";
const TRIA_MIXED_ELEMENTS: &str = "Thin walls: linear plates (3-node triangles)";
/// `gap_sizing.NARROW_GAPS_PARAM`, `WITHIN_LIMIT`, `FULL_RULE`.
const NARROW_GAPS_PARAM: &str = "narrow_gaps";
const WITHIN_LIMIT: &str = "within_limit";
const FULL_RULE: &str = "full";

// ------------------------------------------------------------------------------------------------ Python's values

/// A dict's items in order, when the value is one.
fn dict_of(v: &Value) -> Option<Vec<(Value, Value)>> {
    items_of(v)
}

/// `d.get(key)` of a str key.
fn get<'a>(d: &'a [(Value, Value)], key: &str) -> &'a Value {
    d.iter()
        .find(|(k, _)| k.as_str() == Some(key))
        .map_or(&Value::Null, |(_, v)| v)
}

/// `v.get(key)` where `v` must be a dict (AttributeError otherwise).
fn at(v: &Value, key: &str) -> R<Value> {
    dict_of(v)
        .map(|d| get(&d, key).clone())
        .ok_or_else(|| no_get(v))
}

fn no_get(v: &Value) -> String {
    format!(
        "AttributeError: '{}' object has no attribute 'get'",
        py_type(v)
    )
}

/// `str(v)`, or "" for a falsy value: `str(v or "")`.
fn text_or_empty(v: &Value) -> R<String> {
    if truthy(v) {
        py_str(v)
    } else {
        Ok(String::new())
    }
}

fn strip(s: &str) -> &str {
    s.trim_matches(py_space)
}

/// `for x in v` with Python's error for what is not iterable.
fn each(v: &Value) -> R<Vec<Value>> {
    iterate(v).ok_or_else(|| format!("TypeError: '{}' object is not iterable", py_type(v)))
}

/// `set(v or ())`'s strs; Err as `set` raises on an item it cannot hold.
fn str_set(v: &Value) -> R<Vec<String>> {
    if !truthy(v) {
        return Ok(Vec::new());
    }
    let mut out = Vec::new();
    for item in each(v)? {
        if matches!(py_type(&item), "list" | "dict" | "set") {
            return Err(format!("TypeError: unhashable type: '{}'", py_type(&item)));
        }
        if let Value::String(s) = item {
            out.push(s);
        }
    }
    Ok(out)
}

/// `_clean(value)`: a str stripped (None when empty), an empty list or dict None, anything else as it is.
fn clean(v: &Value) -> R<Value> {
    Ok(match v {
        Value::String(s) => {
            let t = strip(s);
            if t.is_empty() { Value::Null } else { json!(t) }
        }
        Value::Array(a) if a.is_empty() => Value::Null,
        Value::Object(_) if py_type(v) == "dict" => {
            if dict_of(v).is_some_and(|d| d.is_empty()) {
                Value::Null
            } else {
                v.clone()
            }
        }
        _ => v.clone(),
    })
}

/// `_is_fea(purpose)`.
fn is_fea(purpose: &Value) -> R<bool> {
    Ok(strip(&text_or_empty(purpose)?) == FEA_PURPOSE)
}

/// `float(f"{f:.3g}")`.
fn three_figures(f: f64) -> f64 {
    let said = measured_setup_rs::port::g(f, 3);
    said.parse().unwrap_or(f)
}

/// `_mm(v)`: a positive size to three figures, None for what `float` refuses (TypeError, ValueError) or is not positive;
/// an OverflowError is raised.
fn mm(v: &Value) -> R<Option<f64>> {
    let f = match number(v) {
        Ok(f) => f,
        Err(e) if e.starts_with("TypeError") || e.starts_with("ValueError") => return Ok(None),
        Err(e) => return Err(e),
    };
    Ok((f > 0.0).then(|| three_figures(f)))
}

/// A float as the bindings carry it (an infinite one as Python's `inf`).
fn float_value(f: f64) -> Value {
    if f.is_finite() {
        json!(f)
    } else {
        json!({"$num": if f > 0.0 { "Infinity" } else { "-Infinity" }})
    }
}

fn opt_float(f: Option<f64>) -> Value {
    f.map_or(Value::Null, float_value)
}

/// `int(v or 0)`.
fn int_or_zero(v: &Value) -> R<BigInt> {
    if truthy(v) {
        py_int(v)
    } else {
        Ok(BigInt::from(0))
    }
}

/// Python's `\w` in a `str` pattern: a letter, a number or `_` (Unicode 15, as CPython 3.12).
fn word_char(c: char) -> bool {
    use G::{
        DecimalNumber, LetterNumber, LowercaseLetter, ModifierLetter, OtherLetter, OtherNumber,
        TitlecaseLetter, UppercaseLetter,
    };
    c == '_'
        || matches!(
            get_general_category(c),
            UppercaseLetter
                | LowercaseLetter
                | TitlecaseLetter
                | ModifierLetter
                | OtherLetter
                | DecimalNumber
                | LetterNumber
                | OtherNumber
        )
}

/// The ordered dict `brief` is built in: `d[key] = v` keeps an existing key's place.
#[derive(Default)]
struct Dict(Map<String, Value>);

impl Dict {
    fn set(&mut self, key: &str, v: Value) {
        self.0.insert(key.into(), v);
    }
    fn get(&self, key: &str) -> &Value {
        self.0.get(key).unwrap_or(&Value::Null)
    }
    fn pop(&mut self, key: &str) {
        self.0.shift_remove(key);
    }
}

// ------------------------------------------------------------------------------------------------ the shell's rows

/// `shell_check.card_mesh_as(declaration)`.
fn card_mesh_as(text: &str) -> &'static str {
    if text.contains(MIXED_HEAD) {
        MIXED_LABEL
    } else if text.contains(SHELL_HEAD) || text.contains(SURFACE_HEAD) {
        SHELL_LABEL
    } else {
        ""
    }
}

/// `shell_check.card_elements(declaration)`: "triangles" where `\bElements: triangles\b` is found.
fn card_elements(text: &str) -> &'static str {
    let lead = "Elements: triangles";
    let found = text.match_indices(lead).any(|(at, _)| {
        let before = text[..at].chars().next_back();
        let after = text[at + lead.len()..].chars().next();
        !before.is_some_and(word_char) && !after.is_some_and(word_char)
    });
    if found { "triangles" } else { "" }
}

/// `shell_check.card_engine_settings(mesh_as_label, params, elements=...)`.
fn card_engine_settings(label: &str, params: &Value, elements: &str) -> R<String> {
    let mixed = label == MIXED_LABEL;
    if !mixed && label != SHELL_LABEL {
        return Ok(String::new());
    }
    let mut p = py_dict(&Some(params.clone()))?;
    let at = p
        .iter()
        .position(|(k, _)| k.as_str() == Some("element_order"));
    let order = at.map_or(Value::Null, |i| p.remove(i).1);
    let tria = elements == "triangles";
    let mut parts = vec![
        match (mixed, tria) {
            (false, true) => TRIA_ELEMENTS,
            (false, false) => SHELL_ELEMENTS,
            (true, true) => TRIA_MIXED_ELEMENTS,
            (true, false) => MIXED_ELEMENTS,
        }
        .to_owned(),
    ];
    if !order.is_null() && !equal(&order, &json!("")) && mixed {
        parts.push(format!(
            "thick regions and the solid mesh made beside it: element order {}",
            py_str(&order)?
        ));
    }
    for (k, v) in &p {
        parts.push(format!("{}: {}", py_str(k)?.replace('_', " "), py_str(v)?));
    }
    Ok(parts.join("; "))
}

/// `_params_words(params)`: the engine settings in words when the cell-limit answer is among them; None otherwise.
fn params_words(params: &Value) -> R<Option<String>> {
    let Some(d) = dict_of(params) else {
        return Ok(None);
    };
    if !d.iter().any(|(k, _)| k.as_str() == Some(NARROW_GAPS_PARAM)) {
        return Ok(None);
    }
    let mut out = Vec::new();
    for (k, v) in &d {
        if k.as_str() == Some(NARROW_GAPS_PARAM) {
            out.push(match py_str(v)?.as_str() {
                WITHIN_LIMIT => "Narrow gaps: kept within the cell limit".to_owned(),
                FULL_RULE => "Narrow gaps: full detail".to_owned(),
                _ => format!("Narrow gaps: {}", py_str(v)?),
            });
        } else {
            out.push(format!("{}: {}", py_str(k)?.replace('_', " "), py_str(v)?));
        }
    }
    Ok(Some(out.join(", ")))
}

// ------------------------------------------------------------------------------------------------ the session's words

/// `reversed(messages or [])`.
fn reversed(messages: &Value) -> R<Vec<Value>> {
    if !truthy(messages) {
        return Ok(Vec::new());
    }
    // (a dict is reversed by its keys)
    match py_type(messages) {
        "list" | "tuple" | "str" | "dict" => {
            let mut all = each(messages)?;
            all.reverse();
            Ok(all)
        }
        kind => Err(format!("TypeError: '{kind}' object is not reversible")),
    }
}

/// `str(message.get("content") if isinstance(message, dict) else message or "")`.
fn message_text(m: &Value) -> R<String> {
    match dict_of(m) {
        Some(d) if py_type(m) == "dict" => py_str(get(&d, "content")),
        _ => text_or_empty(m),
    }
}

/// `repair_goal_of(session)`: the intake's repair choice, else the declaration's, else "meshing".
fn repair_goal_of(gate: &Value, messages: &Value) -> R<&'static str> {
    let gate = dict_of(gate).unwrap_or_default();
    for key in ["approval", "pending"] {
        let snap = dict_of(get(&gate, key)).unwrap_or_default();
        let payload = dict_of(get(&snap, "payload")).unwrap_or_default();
        let said = lower(strip(&text_or_empty(get(&payload, "repair_goal"))?));
        if let Some((goal, _)) = REPAIR_LABELS.iter().find(|(g, _)| *g == said) {
            return Ok(goal);
        }
    }
    for m in reversed(messages)? {
        let text = message_text(&m)?;
        // `re.findall(r"\(repair_goal (standalone|off)\)", text)[-1]`
        let mut last = None;
        for (at, _) in text.match_indices("(repair_goal ") {
            let rest = &text[at + "(repair_goal ".len()..];
            if rest.starts_with("standalone)") {
                last = Some("standalone");
            } else if rest.starts_with("off)") {
                last = Some("off");
            }
        }
        if let Some(goal) = last {
            return Ok(goal);
        }
    }
    Ok("meshing")
}

/// `auto_accept_of(session)`.
fn auto_accept_of(messages: &Value) -> R<bool> {
    for m in reversed(messages)? {
        let text = message_text(&m)?;
        if text.contains("(repair_goal ") || text.contains(REPAIR_BYPASS_WORDS) {
            return Ok(text.contains(REPAIR_BYPASS_WORDS));
        }
    }
    Ok(false)
}

/// `repair_plan_rows(auto_accept=...)`.
fn repair_plan_rows(auto_accept: bool) -> Value {
    let review = if auto_accept {
        "Repairs are applied without asking - you chose to accept them automatically.".to_owned()
    } else {
        format!(
            "Changes over {} mm wait for your approval before we apply them.",
            measured_setup_rs::port::g(AUTO_ACCEPT_MM, 6)
        )
    };
    json!([
        {"label": "What we'll check",
         "text": "Your CAD, for problems that stop it meshing: thin gaps, holes or open surfaces, overlapping parts, \
                  intersecting surfaces, tiny or sliver features, damaged geometry and seam problems."},
        {"label": "What we may change", "text": "Only what fixes those problems. Your original file is kept."},
        {"label": "Review", "text": review},
        {"label": "You get", "text": "A repaired STEP file and a repair report. No mesh is made."},
    ])
}

/// `_fea_declaration(messages)`: the latest geometry declaration's words, "" with none.
fn fea_declaration(messages: &Value) -> R<String> {
    let mut all = each(messages)?;
    all.reverse();
    for m in all {
        if py_type(&m) == "dict" && geometry_declaration_rs::port::is_declaration(m.clone())? {
            return text_or_empty(&at(&m, "content")?);
        }
    }
    Ok(String::new())
}

/// `_patches(session)`: the boundaries as [{name, role}], None with none.
fn patches(raw: &Value) -> R<Value> {
    if !truthy(raw) {
        return Ok(Value::Null);
    }
    let mut out = Vec::new();
    for p in each(raw)? {
        let Some(d) = dict_of(&p).filter(|_| py_type(&p) == "dict") else {
            continue;
        };
        let name = strip(&text_or_empty(get(&d, "name"))?).to_owned();
        let role = match get(&d, "type") {
            v if truthy(v) => py_str(v)?,
            _ => text_or_empty(get(&d, "role"))?,
        };
        if !name.is_empty() {
            out.push(json!({"name": name, "role": strip(&role)}));
        }
    }
    Ok(if out.is_empty() {
        Value::Null
    } else {
        Value::Array(out)
    })
}

// ------------------------------------------------------------------------------------------------ the mesh rows

/// `_shell_numbers(facts, stage_plan)`.
fn shell_numbers(facts: &Value, stage_plan: &Value, out: &mut Dict) -> R<()> {
    if let Some(f) = dict_of(facts).filter(|_| py_type(facts) == "dict")
        && truthy(get(&f, "shell"))
        && int_or_zero(get(&f, "elements"))? > BigInt::from(0)
    {
        out.set("planned", int(&py_int(get(&f, "elements"))?));
        if mm(get(&f, "base_mm"))?.is_some() {
            out.set("base_size_mm", opt_float(mm(get(&f, "base_mm"))?));
            let mine = str_set(get(&f, "from_you"))?;
            let why = if mine.iter().any(|k| k == "count" || k == "sizes") {
                "from you"
            } else {
                DEFAULT_WORDS
            };
            out.set("base_size_why", json!(why));
        }
        return Ok(());
    }
    let held = match dict_of(stage_plan).filter(|_| py_type(stage_plan) == "dict") {
        Some(s) if truthy(stage_plan) => get(&s, "shell").clone(),
        Some(_) => Value::Null,
        None => Value::Null,
    };
    if let Some(h) = dict_of(&held).filter(|_| py_type(&held) == "dict")
        && int_or_zero(get(&h, "elements"))? > BigInt::from(0)
    {
        out.set("planned", int(&py_int(get(&h, "elements"))?));
    }
    Ok(())
}

/// `_whole_ask_mm(part_matches)`: the size the notes set for the whole mesh, mm.
fn whole_ask_mm(part_matches: &Value) -> R<Option<f64>> {
    let Some(pm) = dict_of(part_matches).filter(|_| py_type(part_matches) == "dict") else {
        return Ok(None);
    };
    let asks = get(&pm, "asks");
    if !truthy(asks) {
        return Ok(None);
    }
    for a in each(asks)? {
        let Some(d) = dict_of(&a).filter(|_| py_type(&a) == "dict") else {
            continue;
        };
        if equal(get(&d, "field"), &json!("global"))
            && equal(get(&d, "how"), &json!("set"))
            && mm(get(&d, "mm"))?.is_some()
        {
            return mm(get(&d, "mm"));
        }
    }
    Ok(None)
}

/// `costing_now(part_matches, typed)`.
fn costing_now(part_matches: &Value, typed: bool) -> bool {
    let pm = dict_of(part_matches)
        .filter(|_| py_type(part_matches) == "dict")
        .unwrap_or_default();
    let status = get(&pm, "status");
    typed
        && (truthy(get(&pm, "cost_pending"))
            || equal(status, &json!("reading"))
            || equal(status, &json!("ready"))
            || truthy(get(&pm, "stale")))
}

/// `_TET_WORDS.get(held)` for `held in _TET_WORDS` (an unhashable `held` raises).
fn tet_words(held: &Value) -> R<Option<&'static str>> {
    if matches!(py_type(held), "list" | "dict" | "set") {
        return Err(format!("TypeError: unhashable type: '{}'", py_type(held)));
    }
    Ok(TET_WORDS
        .iter()
        .find(|(k, _)| equal(&json!(k), held))
        .map(|(_, w)| *w))
}

/// `mesh_plan_of(brief, part_matches, stage_plan, triangles=..., costing=...)`.
fn mesh_plan(
    brief: &Value,
    part_matches: &Value,
    stage_plan: &Value,
    triangles: bool,
    costing: bool,
) -> R<Value> {
    let purpose = at(brief, "purpose")?;
    if !is_fea(&purpose)? {
        let engine = lower(&text_or_empty(&at(brief, "engine")?)?).replace(['_', '-'], "");
        return Ok(if FLOW_ENGINES.contains(&engine.as_str()) {
            json!({"elements": FLOW_WORDS, "noun": "cells"})
        } else {
            Value::Null
        });
    }
    if truthy(&at(brief, "model_reading")?) {
        return Ok(json!({"elements": READING_WORDS, "noun": "elements"}));
    }
    let mesh_as = text_or_empty(&at(brief, "mesh_as")?)?;
    let pm = dict_of(part_matches).filter(|_| py_type(part_matches) == "dict");
    let got = match &pm {
        Some(pm) if truthy(part_matches) => {
            let cost = get(pm, "cost");
            if truthy(cost) {
                at(cost, "after")?
            } else {
                Value::Null
            }
        }
        _ => Value::Null,
    };
    let after = dict_of(&got)
        .filter(|_| py_type(&got) == "dict")
        .unwrap_or_default();
    let facts = get(&after, "plan").clone();
    let kinds_v = at(brief, "model_kinds")?;
    if !mesh_as.is_empty() {
        let plates = if triangles { TRIA_WORDS } else { SHELL_WORDS };
        if mesh_as == MIXED_LABEL {
            return Ok(
                json!({"elements": format!("{plates}; tets where it is thick"), "noun": "elements"}),
            );
        }
        if mesh_as != SHELL_LABEL {
            let kinds = str_set(&kinds_v)?;
            let has = |k: &str| kinds.iter().any(|x| x == k);
            let solid = if truthy(&kinds_v) && !kinds_is_empty(&kinds_v)? {
                format!(
                    "{}{}",
                    if has("solid_hex") {
                        "; hexahedra on the hex parts"
                    } else {
                        ""
                    },
                    if has("solid") {
                        "; tets on the solid parts"
                    } else {
                        ""
                    }
                )
            } else if lower(&mesh_as).contains("solid") {
                "; tets on the solid parts".to_owned()
            } else {
                String::new()
            };
            return Ok(
                json!({"elements": format!("{plates} on the shell parts{solid}"), "noun": "elements"}),
            );
        }
        let mut out = Dict::default();
        out.set("elements", json!(plates));
        out.set("noun", json!("shell elements"));
        shell_numbers(&facts, stage_plan, &mut out)?;
        return Ok(Value::Object(out.0));
    }
    let mut out = Dict::default();
    out.set("noun", json!("elements"));
    let fd = dict_of(&facts).filter(|_| py_type(&facts) == "dict");
    let stage = dict_of(stage_plan).filter(|_| py_type(stage_plan) == "dict");
    if let Some(f) = fd.as_ref().filter(|f| truthy(get(f, "base_mm"))) {
        let element = text_or_empty(get(f, "element"))?;
        let order = if element.starts_with("4-node") { 1 } else { 2 };
        out.set("elements", json!(TET_WORDS[order - 1].1));
        out.set("base_size_mm", opt_float(mm(get(f, "base_mm"))?));
        let mine = str_set(get(f, "from_you"))?;
        let why = if mine.iter().any(|k| k == "count" || k == "sizes") {
            "from you"
        } else {
            DEFAULT_WORDS
        };
        out.set("base_size_why", json!(why));
        let mut fine: Vec<f64> = Vec::new();
        fine.extend(mm(get(f, "finest_mm"))?);
        let edges = get(f, "edges_mm");
        if truthy(edges) {
            for e in each(edges)? {
                fine.extend(mm(&e)?);
            }
        }
        // (`min(fine)`: the first of the smallest)
        if let Some(least) = fine
            .iter()
            .copied()
            .reduce(|m, x| if x < m { x } else { m })
        {
            out.set("finest_size_mm", float_value(least));
        }
        let n_from = match get(f, "elements") {
            v if truthy(v) => v.clone(),
            _ => get(&after, "elements").clone(),
        };
        let n = int_or_zero(&n_from)?;
        if n != BigInt::from(0) {
            out.set("planned", int(&n));
        }
        let card = get(f, "thin_walls_card");
        let walls = get(f, "thin_walls");
        if truthy(card) || truthy(walls) {
            out.set(
                "thin_walls",
                json!(py_str(if truthy(card) { card } else { walls })?),
            );
        }
        if costing {
            let why = format!("{}{UPDATING}", py_str(out.get("base_size_why"))?);
            out.set("base_size_why", json!(why));
            out.pop("planned");
            out.pop("thin_walls");
        }
    } else if let Some(s) = stage.as_ref().filter(|s| truthy(get(s, "known"))) {
        if let Some(words) = tet_words(get(s, "element_order"))? {
            out.set("elements", json!(words));
        }
        if mm(get(s, "coarsest_mm"))?.is_some() {
            out.set("base_size_mm", opt_float(mm(get(s, "coarsest_mm"))?));
            out.set("base_size_why", json!(DEFAULT_WORDS));
        }
        if mm(get(s, "finest_mm"))?.is_some() {
            out.set("finest_size_mm", opt_float(mm(get(s, "finest_mm"))?));
        }
        if int_or_zero(get(s, "planned"))? != BigInt::from(0) {
            out.set("planned", int(&py_int(get(s, "planned"))?));
        }
        if costing && truthy(out.get("base_size_why")) {
            let why = format!("{}{UPDATING}", py_str(out.get("base_size_why"))?);
            out.set("base_size_why", json!(why));
            out.pop("planned");
        }
    }
    let kinds = str_set(&kinds_v)?;
    if kinds.iter().any(|k| k == "solid_hex") {
        let others = if kinds.iter().any(|k| k == "solid") {
            "; tetrahedra on the other solid parts"
        } else {
            ""
        };
        out.set("elements", json!(format!("{PLAN_HEX_ELEMENTS}{others}")));
        out.pop("planned");
        out.pop("finest_size_mm");
        let held = at(brief, "model_sizes")?;
        let mut held_mm: Vec<f64> = Vec::new();
        if let Some(sizes) = dict_of(&held).filter(|_| py_type(&held) == "dict") {
            for (_, s) in &sizes {
                held_mm.extend(mm(s)?);
            }
        }
        held_mm.sort_by(f64::total_cmp);
        let typed = match &fd {
            Some(f) => str_set(get(f, "from_you"))?.iter().any(|k| k == "sizes"),
            None => false,
        };
        let asked = whole_ask_mm(part_matches)?;
        if let (Some(least), Some(most)) = (held_mm.first(), held_mm.last()) {
            out.set("base_size_mm", float_value(*most));
            out.set("base_size_why", json!("from you"));
            if least < most {
                out.set("finest_size_mm", float_value(*least));
            }
        } else if let Some(asked) = asked {
            out.set("base_size_mm", float_value(asked));
            out.set("base_size_why", json!("from you"));
        } else if !typed {
            out.pop("base_size_mm");
            out.pop("base_size_why");
        }
    }
    Ok(if out.0.len() > 1 {
        Value::Object(out.0)
    } else {
        Value::Null
    })
}

/// Whether `set(kinds or ())` is empty (its truthiness).
fn kinds_is_empty(kinds: &Value) -> R<bool> {
    Ok(!truthy(kinds) || each(kinds)?.is_empty())
}

/// Port of `mesh_plan_of`: the plan card's mesh rows before Proceed; None when the product holds none.
pub fn mesh_plan_of(
    brief: serde_json::Value,
    part_matches: Option<serde_json::Value>,
    stage_plan: Option<serde_json::Value>,
    triangles: bool,
    costing: bool,
) -> Result<Option<serde_json::Value>, String> {
    let got = mesh_plan(
        &brief,
        &part_matches.unwrap_or_default(),
        &stage_plan.unwrap_or_default(),
        triangles,
        costing,
    )?;
    Ok((!got.is_null()).then_some(got))
}

// ------------------------------------------------------------------------------------------------ the brief

/// `SimpleNamespace(**fields)` read with `getattr(session, name, None)`.
struct Fields(Vec<(Value, Value)>);

impl Fields {
    fn of(fields: &Value) -> R<Self> {
        let Some(items) = dict_of(fields).filter(|_| py_type(fields) == "dict") else {
            return Err(format!(
                "TypeError: types.SimpleNamespace() argument after ** must be a mapping, not {}",
                py_type(fields)
            ));
        };
        if items.iter().any(|(k, _)| !k.is_string()) {
            return Err("TypeError: keywords must be strings".into());
        }
        Ok(Self(items))
    }
    fn get(&self, name: &str) -> &Value {
        get(&self.0, name)
    }
}

/// Port of `brief_of`: build_brief's card before its checks and display labels.
pub fn brief_of(
    fields: serde_json::Value,
    sheet: Option<String>,
    fea: Option<serde_json::Value>,
    loose: Option<serde_json::Value>,
    part_matches: Option<serde_json::Value>,
    stage_plan: Option<serde_json::Value>,
) -> Result<Option<serde_json::Value>, String> {
    let session = Fields::of(&fields)?;
    if !truthy(&clean(session.get("request_txt"))?) {
        return Ok(None);
    }
    let part_matches = part_matches.unwrap_or_default();
    let stage_plan = stage_plan.unwrap_or_default();
    let messages = session.get("messages");
    let messages_or = if truthy(messages) {
        messages.clone()
    } else {
        json!([])
    };
    let mut brief = Dict::default();
    brief.set("purpose", clean(session.get("purpose"))?);
    brief.set("engine", clean(session.get("mesh_engine"))?);
    brief.set("input_kind", clean(session.get("input_kind"))?);
    brief.set("dimensionality", clean(session.get("dimensionality"))?);
    brief.set(
        "mesh_fidelity",
        clean(session.get("requested_mesh_fidelity"))?,
    );
    brief.set("label", clean(session.get("domain"))?);
    brief.set(
        "boundary_assignments",
        patches(session.get("intake_patches"))?,
    );
    brief.set("engine_params", clean(session.get("engine_params"))?);
    brief.set("requirements_text", clean(session.get("request_txt"))?);
    brief.set("review_brief_text", clean(session.get("review_brief_txt"))?);
    let submitted = truthy(session.get("intake_submitted"));
    brief.set("submitted", json!(submitted));
    let assignments = match brief.get("boundary_assignments") {
        v if truthy(v) => v.clone(),
        _ => json!([]),
    };
    let reason = geometry_declaration_rs::port::roles_reason_of(
        Some(messages_or.clone()),
        Some(assignments),
    )?;
    brief.set("boundaries_reason", clean(&json!(reason))?);
    let said = geometry_declaration_rs::port::check_said_of(Some(messages_or.clone()))?;
    brief.set(
        "check_said",
        if said.is_empty() {
            Value::Null
        } else {
            json!(said)
        },
    );
    let mut triangles = false;
    if let Some(sheet) = &sheet {
        brief.set("check_mode", json!("thermal"));
        brief.set("job_sheet", clean(&json!(sheet))?);
    }
    if is_fea(&brief.get("purpose").clone())? {
        brief.set("mesh_fidelity", Value::Null);
        let declared = fea_declaration(&messages_or)?;
        brief.set("mesh_as", clean(&json!(card_mesh_as(&declared)))?);
        triangles = card_elements(&declared) == "triangles";
        if truthy(brief.get("mesh_as")) && truthy(brief.get("engine_params")) {
            let label = py_str(brief.get("mesh_as"))?;
            let settings =
                card_engine_settings(&label, brief.get("engine_params"), card_elements(&declared))?;
            brief.set("engine_params_label", clean(&json!(settings))?);
        }
        let model = match fea.as_ref() {
            Some(f) if truthy(f) => f.clone(),
            _ => json!({}),
        };
        let mix = clean(&at(&model, "mix")?)?;
        if truthy(&mix) {
            brief.set("mesh_as", mix);
        }
        brief.set("model_kinds", at(&model, "kinds")?);
        brief.set("model_sizes", at(&model, "sizes")?);
        brief.set("model_reading", at(&model, "reading")?);
    }
    if truthy(brief.get("engine_params")) && !truthy(brief.get("engine_params_label")) {
        let words = params_words(brief.get("engine_params"))?;
        brief.set(
            "engine_params_label",
            clean(&words.map_or(Value::Null, Value::String))?,
        );
    }
    let goal = repair_goal_of(session.get("intake_gate"), messages)?;
    brief.set("repair_goal", json!(goal));
    let label = REPAIR_LABELS
        .iter()
        .find(|(g, _)| *g == goal)
        .map_or("", |(_, l)| l);
    brief.set("repair_goal_label", json!(label));
    if goal == "standalone" {
        brief.set("repair_plan", repair_plan_rows(auto_accept_of(messages)?));
    }
    // absent stays absent: a field Intake never settled is not a blank row
    brief.0.retain(|_, v| !v.is_null());
    brief.set("submitted", json!(submitted));
    let mut notes = Vec::new();
    for n in user_notes_rs::port::clean(session.get("user_notes").clone())? {
        let mut row = Map::new();
        for k in ["id", "text", "source"] {
            let v = at(&n, k)?;
            if v.is_null() && !dict_of(&n).is_some_and(|d| d.iter().any(|(x, _)| x == k)) {
                return Err(format!("KeyError: '{k}'"));
            }
            row.insert(k.into(), v);
        }
        let shown = user_notes_rs::port::shown(n)?;
        for (k, v) in dict_of(&shown).unwrap_or_default() {
            row.insert(py_str(&k)?, v);
        }
        notes.push(Value::Object(row));
    }
    let noted = !notes.is_empty();
    brief.set("user_notes", Value::Array(notes));
    if truthy(&part_matches) {
        brief.set("part_matches", part_matches.clone());
    }
    if goal != "standalone" {
        let costing = costing_now(&part_matches, noted);
        let plan = mesh_plan(
            &Value::Object(brief.0.clone()),
            &part_matches,
            &stage_plan,
            triangles,
            costing,
        )?;
        if truthy(&plan) {
            brief.set("mesh_plan", plan);
        }
    }
    let count = loose.unwrap_or_default();
    if truthy(&count) {
        brief.set("loose_surfaces", count);
    }
    Ok(Some(dict_value(
        brief.0.into_iter().map(|(k, v)| (json!(k), v)).collect(),
    )))
}
