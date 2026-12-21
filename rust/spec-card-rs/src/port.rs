//! The Rust port of `src/meshpipeline/contracts/spec_card.py`: what a model spec asks of a run, each setting as a plain
//! row with what became of it, the panel's bodies, and the lines saying what the solver file will carry.

#![forbid(unsafe_code)]

use std::sync::OnceLock;

use body_names_rs::port as names_of;
use engine_text_rs::port::{compile, sub, translate};
use fancy_regex::Regex;
use ground_plane_rs::port::{iterate, type_name};
use num_bigint::BigInt;
use serde_json::{Map, Value, json};
use spec_edits_rs::port::get_at;
use spec_fields_rs::port::{CARRIED_BY_NOTES, STATUSES, TREATMENTS, is_option, steps};
use turn_rs::port::{
    at, capitalize, equal, general, is_mapping, items, mappings, number, py_int, py_str, text_at,
};
use unit_clarification_rs::port::{dict_value, lower, py_dict};
use vocabulary_rs::port::{str_or_empty, truthy};

type R<T> = Result<T, String>;
type Pairs = Vec<(Value, Value)>;

const BODY_KEYS: [&str; 5] = [
    "treatment",
    "thickness_mm",
    "material",
    "element_order",
    "size_mm",
];
/// `DECK_WRITTEN`: the pieces the deck writer writes into the delivered file.
const DECK_WRITTEN: [&str; 5] = ["bolts", "supports", "gravity", "analysis", "materials"];
const NOT_BUILT_WHY: &str = "not in the solver file: the analysis model is written when your model has bolts, supports or a \
    load - the file holds the mesh only";
const NOT_JOINED: &str =
    "not in the solver file yet - it holds the mesh only, so these parts are not joined in it";
const NOT_LOADED: &str =
    "not in the solver file yet - it holds the mesh only; add the load before you solve";
/// `NOT_IN_FILE`: why a piece is not in the file yet.
const NOT_IN_FILE: [(&str, &str); 8] = [
    ("bolts", NOT_JOINED),
    ("contact", NOT_JOINED),
    (
        "supports",
        "not in the solver file yet - it holds the mesh only; add the supports before you solve",
    ),
    ("gravity", NOT_LOADED),
    ("forces", NOT_LOADED),
    ("loads", NOT_LOADED),
    (
        "analysis",
        "not in the solver file yet - it holds the mesh only; add the solution cards before you solve",
    ),
    (
        "materials",
        "not in the solver file yet - each part names a material number for you to fill in",
    ),
];
const NOT_IN_FILE_LINE: &str = " - not in the file yet";
const NO_SETTING_WHY: &str = "no setting for this in the model yet - kept with your notes";
const ACROSS_FEATURE_WHY: &str = "kept in your model's settings; the mesher has no count for one feature yet, so the size there \
    comes from your other sizes";
const HEX_ORDER_NEXT_BEST: &str = "swept as 8-node hexahedra (CHEXA) - the hex mesh is first order";
const SHELL_ORDER_NEXT_BEST: &str =
    "written as first-order shells (CQUAD4 / CTRIA3) - second-order shells are not written yet";
const SOLID_ORDER_NEXT_BEST: &str =
    "meshed with 10-node tetrahedra - 4-node ones are too stiff to trust";
const LEAVE_OUT_ON_SOLID: &str = "a solid mesh keeps every body - it is meshed with the rest";

/// Each analysis: its words, and its Nastran solution.
const ANALYSES: [(&str, &str, &str); 6] = [
    ("modal", "Modal", "SOL 103"),
    ("static", "Static", "SOL 101"),
    ("buckling", "Buckling", "SOL 105"),
    ("frequency_response", "Frequency response", "SOL 111"),
    ("random", "Random vibration", "SOL 111 + RANDPS"),
    ("thermal", "Thermal", "SOL 153"),
];
const MATERIALS: [(&str, &str); 7] = [
    ("aluminium", "Aluminium"),
    ("steel", "Steel"),
    ("stainless_steel", "Stainless steel"),
    ("titanium", "Titanium"),
    ("copper", "Copper"),
    ("cfrp", "Carbon fibre"),
    ("plastic", "Plastic"),
];
/// Each option (`spec_fields.ACTIONS`): its row on the card, and its line in the solver file.
const OPTIONS: [(&str, &str, &str); 8] = [
    ("modes", "First {} modes", "EIGRL: the first {} modes"),
    (
        "freq_max_hz",
        "Modes up to {} Hz",
        "EIGRL: modes up to {} Hz",
    ),
    (
        "global_size_mm",
        "Elements about {} mm",
        "mesh: elements about {} mm",
    ),
    (
        "wall_elements",
        "At least {} elements through the thickness",
        "mesh: at least {} elements through each wall",
    ),
    (
        "elements_across",
        "At least {} elements across the named feature",
        "mesh: at least {} elements across the named feature (asked)",
    ),
    (
        "cells_across",
        "{} cells across the passage",
        "mesh: {} cells across",
    ),
    ("layers", "{} boundary layers", "mesh: {} boundary layers"),
    (
        "first_layer_mm",
        "First layer {} mm",
        "mesh: first layer {} mm",
    ),
];
/// A body's field, the key its row goes by, and the control that changes it.
const FIELDS: [(&str, &str, &str); 5] = [
    ("treatment", "treatment", "treatment"),
    ("material", "material", "material"),
    ("thickness_mm", "thickness", "thickness"),
    ("element_order", "element_order", "order"),
    ("size_mm", "size", "size"),
];

// ------------------------------------------------------------------------------------- Python's values
macro_rules! pattern {
    ($name:ident, $text:expr) => {
        fn $name() -> &'static Regex {
            static HELD: OnceLock<Regex> = OnceLock::new();
            HELD.get_or_init(|| compile(&translate($text, false)))
        }
    };
}
pattern!(part_id, r"\bPart_\d+\b");
pattern!(whole_part_id, r"^Part_(\d+)(?:\n?\z)");
pattern!(
    hole_place,
    r"^(central_node_of|bolts_of|holes_of):([^\n]+)(?:\n?\z)"
);

/// Python's error for a key that is not there, or that no dict could hold.
fn no_key(key: &Value) -> R<String> {
    if let kind @ ("list" | "dict" | "set") = type_name(key) {
        return Ok(format!("TypeError: unhashable type: '{kind}'"));
    }
    let said = py_str(&json!([key]))?;
    Ok(format!("KeyError: {}", &said[1..said.len() - 1]))
}

fn dict(v: &Value) -> R<Pairs> {
    py_dict(&Some(v.clone()))
}

/// `(v or {}).<method>()`, as pairs.
fn pairs(v: &Value, method: &str) -> R<Pairs> {
    if truthy(v) && !is_mapping(v) {
        let kind = type_name(v);
        return Err(format!(
            "AttributeError: '{kind}' object has no attribute '{method}'"
        ));
    }
    dict(v)
}

/// `v or {}`.
fn or_empty(v: Value) -> Value {
    if truthy(&v) { v } else { json!({}) }
}

/// `(spec or {})[key] or {}`.
fn part_of(spec: &Value, key: &str) -> R<Value> {
    Ok(or_empty(at(spec, key)?))
}

/// `held.get(key)` where a key held with None is told from a key that is not there.
fn held(d: &Pairs, key: &str) -> Option<Value> {
    d.iter().find(|(k, _)| k == key).map(|(_, v)| v.clone())
}

/// `{**d, key: v}`.
fn with(d: &Value, more: &[(&str, Value)]) -> R<Value> {
    let mut all = dict(d)?;
    for (key, v) in more {
        match all.iter_mut().find(|(k, _)| k == key) {
            Some(slot) => slot.1 = v.clone(),
            None => all.push((json!(key), v.clone())),
        }
    }
    Ok(dict_value(all))
}

/// Whether a value was said: `v not in (None, "")`.
fn given(v: &Value) -> bool {
    !v.is_null() && v != ""
}

/// Whether a value is this whole number.
fn is(v: &Value, n: i64) -> bool {
    equal(v, &json!(n))
}

/// `f"{v:g} mm"`.
fn mm(v: &Value) -> R<String> {
    Ok(format!("{} mm", general(&json!(number(v)?))?))
}

/// The words a table has for a key, else the key's own.
fn words<'a>(table: &[(&str, &'a str)], key: &str) -> Option<&'a str> {
    table.iter().find(|(k, _)| *k == key).map(|(_, w)| *w)
}

fn analysis_words(a: &str) -> String {
    let row = ANALYSES.iter().find(|(k, ..)| *k == a);
    row.map_or(a, |(_, words, _)| words).to_owned()
}

fn solution(a: &str) -> String {
    let row = ANALYSES.iter().find(|(k, ..)| *k == a);
    row.map_or(a, |(.., sol)| sol).to_owned()
}

fn material_words(m: &str) -> String {
    words(&MATERIALS, m).map_or_else(|| capitalize(m), str::to_owned)
}

/// An option's row or line with its value in it.
fn option_words(key: &str, v: &Value, line: bool) -> R<Option<String>> {
    let Some((_, row, deck)) = OPTIONS.iter().find(|(k, ..)| *k == key) else {
        return Ok(None);
    };
    let said = match key {
        "freq_max_hz" | "global_size_mm" | "first_layer_mm" => general(v)?,
        _ => py_str(v)?,
    };
    Ok(Some(if line { deck } else { row }.replace("{}", &said)))
}

/// Python's ", ".join of the axes, in capitals.
fn axes_said(axes: &[Value]) -> R<String> {
    let all: R<Vec<String>> = axes.iter().map(|a| Ok(py_str(a)?.to_uppercase())).collect();
    Ok(all?.join(", "))
}

// ------------------------------------------------------------------------------------- what the solver file carries
/// Port of `builds_model`: whether the run builds the analysis model.
pub fn builds_model(spec: Option<Value>) -> Result<bool, String> {
    let Some(spec) = spec.filter(is_mapping) else {
        return Ok(false);
    };
    for key in ["connections", "constraints", "loads"] {
        if truthy(&at(&spec, key)?) {
            return Ok(true);
        }
    }
    Ok(treated(&spec)?.iter().any(|(_, t)| t == "solid_hex"))
}

/// Port of `in_file`: whether the delivered solver file carries this piece.
pub fn in_file(piece: Option<String>, spec: Option<Value>) -> Result<bool, String> {
    let Some(piece) = piece else {
        return Ok(true);
    };
    let written = DECK_WRITTEN.contains(&piece.as_str());
    Ok(written && (spec.is_none() || builds_model(spec)?))
}

/// Port of `pieces_of`: the deck pieces one setting asks for.
pub fn pieces_of(path: String, value: Option<Value>) -> Result<Vec<String>, String> {
    let value = value.unwrap_or_default();
    let rows = match &value {
        Value::Array(rows) => rows.clone(),
        one if is_mapping(one) => vec![one.clone()],
        _ => Vec::new(),
    };
    let mut kinds = Vec::new();
    for r in rows.iter().filter(|r| is_mapping(r)) {
        kinds.push(py_str(&at(r, "kind")?)?);
    }
    let some = |here: bool, piece: &str| if here { vec![piece.to_owned()] } else { vec![] };
    Ok(match steps(&path)[..] {
        ["connections"] => {
            let has = |kind: &str| kinds.iter().any(|k| k == kind);
            [some(has("bolt"), "bolts"), some(has("contact"), "contact")].concat()
        }
        ["connections", ..] => some(true, "bolts"),
        ["constraints", ref rest @ ..] => some(!rows.is_empty() || !rest.is_empty(), "supports"),
        ["loads", ref rest @ ..] => {
            let has = |f: &dyn Fn(&str) -> bool| kinds.iter().any(|k| f(k));
            let named = [
                some(has(&|k| k == "force"), "forces"),
                some(has(&|k| k == "grav"), "gravity"),
                some(has(&|k| k != "grav" && k != "force"), "loads"),
            ]
            .concat();
            if named.is_empty() {
                some(!rest.is_empty(), "loads")
            } else {
                named
            }
        }
        ["analysis", ..] => some(truthy(&value), "analysis"),
        ["options", "modes" | "freq_max_hz"] => some(true, "analysis"),
        ["bodies", _, "material"] => some(given(&value), "materials"),
        _ => Vec::new(),
    })
}

/// Port of `asked_of_file`: `pieces_of`, where naming the analysis alone asks nothing of the file.
pub fn asked_of_file(
    path: String,
    value: Value,
    spec: Option<Value>,
) -> Result<Vec<String>, String> {
    if steps(&path) == ["analysis"] && !builds_model(spec)? {
        return Ok(Vec::new());
    }
    pieces_of(path, Some(value))
}

/// Port of `not_in_file`: the plain reason a row is not in the file yet.
pub fn not_in_file(pieces: Vec<String>, spec: Option<Value>) -> Result<String, String> {
    for piece in pieces {
        if !in_file(Some(piece.clone()), spec.clone())? {
            if DECK_WRITTEN.contains(&piece.as_str()) {
                return Ok(NOT_BUILT_WHY.into());
            }
            let why = words(&NOT_IN_FILE, &piece);
            return why.map_or_else(|| Err(no_key(&json!(piece))?), |why| Ok(why.into()));
        }
    }
    Ok(String::new())
}

/// `_deck_status`: "not possible yet", saying so, when a piece is not in the file.
fn deck_status(pieces: Vec<String>, spec: &Value) -> R<(&'static str, String)> {
    let why = not_in_file(pieces, Some(spec.clone()))?;
    let status = if why.is_empty() {
        "applied"
    } else {
        "not_possible"
    };
    Ok((status, why))
}

// ------------------------------------------------------------------------------------- what it asks of a run
/// Port of `said_anything`: whether the spec asks anything of the mesh or the deck.
pub fn said_anything(spec: Option<Value>) -> Result<bool, String> {
    let Some(spec) = spec.filter(is_mapping) else {
        return Ok(false);
    };
    let bodies = part_of(&spec, "bodies")?;
    let keys = "analysis faces connections constraints loads shell_elements options";
    for key in keys.split(' ') {
        if truthy(&at(&spec, key)?) {
            return Ok(true);
        }
    }
    for (_, b) in pairs(&bodies, "values")? {
        if pairs(&b, "items")?
            .iter()
            .any(|(k, v)| k != "name" && given(v))
        {
            return Ok(true);
        }
    }
    Ok(false)
}

/// `((spec or {}).get(key) or {}).items()`, those that are mappings, with their ids as words.
fn rows_of(spec: &Value, key: &str) -> R<Vec<(String, Value)>> {
    let rows = at(&or_empty(spec.clone()), key)?;
    let rows = pairs(&rows, "items")?;
    let rows = rows.into_iter().filter(|(_, v)| is_mapping(v));
    rows.map(|(k, v)| Ok((py_str(&k)?, v))).collect()
}

fn as_dict<T: Into<Value>>(rows: Vec<(String, T)>) -> Value {
    let mut out = Map::new();
    for (k, v) in rows {
        out.insert(k, v.into());
    }
    dict_value(out.into_iter().map(|(k, v)| (json!(k), v)).collect())
}

/// `treatments(spec).items()`.
fn treated(spec: &Value) -> R<Vec<(String, String)>> {
    let mut out = Vec::new();
    for (id, b) in rows_of(spec, "bodies")? {
        let t = at(&b, "treatment")?;
        if let Some(t) = TREATMENTS.iter().find(|known| t == **known) {
            out.push((id, (*t).to_owned()));
        }
    }
    Ok(out)
}

/// Port of `treatments`: body id -> the treatment said for it.
pub fn treatments(spec: Option<Value>) -> Result<Value, String> {
    Ok(as_dict(treated(&spec.unwrap_or_default())?))
}

fn meshed_as(spec: &Value) -> R<&'static str> {
    let all = treated(spec)?;
    let has = |kind: &str| all.iter().any(|(_, t)| t == kind);
    Ok(match () {
        () if has("shell") => "shell",
        () if has("solid") || has("solid_hex") => "solid",
        () => "",
    })
}

/// Port of `mesh_as`: what kind of FEA mesh the spec asks.
pub fn mesh_as(spec: Option<Value>) -> Result<String, String> {
    meshed_as(&spec.unwrap_or_default()).map(str::to_owned)
}

/// Port of `kept_solid`: the bodies the shell route keeps 3D.
pub fn kept_solid(spec: Option<Value>) -> Result<Value, String> {
    let mut all = treated(&spec.unwrap_or_default())?;
    all.retain(|(_, t)| t == "solid" || t == "solid_hex");
    Ok(as_dict(all))
}

/// `_order`: the numbered bodies by their number, any other after them by its name.
fn order(id: &str) -> R<(BigInt, String)> {
    let number = whole_part_id().captures(id).ok().flatten();
    match number.and_then(|c| c.get(1).map(|n| n.as_str().to_owned())) {
        Some(n) => Ok((py_int(&json!(n))?, String::new())),
        None => Ok((BigInt::from(1_000_000_000), id.to_owned())),
    }
}

fn in_order(ids: Vec<String>) -> R<Vec<String>> {
    let mut keyed = Vec::new();
    for id in ids {
        keyed.push((order(&id)?, id));
    }
    keyed.sort_by(|a, b| a.0.cmp(&b.0));
    Ok(keyed.into_iter().map(|(_, id)| id).collect())
}

/// Port of `left_out`: the bodies left out of the mesh, in their order.
pub fn left_out(spec: Option<Value>) -> Result<Vec<String>, String> {
    let mut all = treated(&spec.unwrap_or_default())?;
    all.retain(|(_, t)| t == "leave_out");
    let mut ids: Vec<String> = Vec::new();
    for (id, _) in all {
        if !ids.contains(&id) {
            ids.push(id);
        }
    }
    in_order(ids)
}

/// Port of `per_body`: body id -> one field said for it.
pub fn per_body(spec: Option<Value>, key: String) -> Result<Value, String> {
    let mut out = Vec::new();
    for (id, b) in rows_of(&spec.unwrap_or_default(), "bodies")? {
        let v = at(&b, &key)?;
        if given(&v) {
            out.push((id, v));
        }
    }
    Ok(as_dict(out))
}

/// Port of `face_sizes`: face id -> the size said for it.
pub fn face_sizes(spec: Option<Value>) -> Result<Value, String> {
    let mut out = Vec::new();
    for (id, f) in rows_of(&spec.unwrap_or_default(), "faces")? {
        let size = at(&f, "size_mm")?;
        if !size.is_null() {
            out.push((id, float(number(&size)?)));
        }
    }
    Ok(as_dict(out))
}

/// A float as the bindings carry it.
fn float(x: f64) -> Value {
    match x {
        _ if x.is_nan() => json!({"$num": "NaN"}),
        _ if x.is_infinite() => json!({"$num": if x > 0.0 { "Infinity" } else { "-Infinity" }}),
        _ => json!(x),
    }
}

// ------------------------------------------------------------------------------------- plain words
/// Port of `body_line`: what one body becomes, the parts said only.
pub fn body_line(bid: String, b: Value) -> Result<String, String> {
    let _ = bid;
    let get = |k: &str| at(&b, k);
    let treatment = get("treatment")?;
    let kinds = [
        ("shell", "Shell"),
        ("solid", "Solid"),
        ("solid_hex", "Solid (hex)"),
        ("leave_out", "Left out"),
    ];
    let kind = treatment.as_str().and_then(|t| words(&kinds, t));
    let mut bits = vec![kind.unwrap_or("Auto").to_owned()];
    if !get("thickness_mm")?.is_null() {
        bits.push(mm(&get("thickness_mm")?)?);
    }
    if truthy(&get("material")?) {
        bits.push(material_words(&py_str(&get("material")?)?));
    }
    let o = get("element_order")?;
    if is(&o, 1) || is(&o, 2) {
        bits.push(if is(&o, 1) { "1st order" } else { "2nd order" }.into());
    }
    if !get("size_mm")?.is_null() {
        bits.push(format!("{} elements", mm(&get("size_mm")?)?));
    }
    Ok(bits.join(" · "))
}

/// Port of `name_of`: a body by its spec name, else as the Parts list says it.
pub fn name_of(bid: String, spec: Value, names: Option<Value>) -> Result<String, String> {
    let b = names_of::name_in(bid.clone(), Some(part_of(&spec, "bodies")?))?;
    if is_mapping(&b) && truthy(&b) {
        let own = text_at(&b, "name")?;
        if !own.is_empty() && !names_of::is_id_said(json!(own))? {
            return Ok(own);
        }
    }
    names_of::said(bid, names, false)
}

/// The spec and the names its lines say the bodies by.
#[derive(Clone, Copy)]
struct Say<'a> {
    spec: &'a Value,
    names: Option<&'a Value>,
}

impl Say<'_> {
    fn body(self, id: &str) -> R<String> {
        name_of(id.to_owned(), self.spec.clone(), self.names.cloned())
    }

    /// `_named`: the body ids in a place's words read as the bodies' names.
    fn named(self, text: &str) -> R<String> {
        let failed = std::cell::RefCell::new(None);
        let out = sub(part_id(), text, |m| {
            let id = m.get(0).map_or("", |m| m.as_str());
            self.body(id).unwrap_or_else(|e| {
                failed.borrow_mut().get_or_insert(e);
                String::new()
            })
        });
        failed.into_inner().map_or(Ok(out), Err)
    }

    /// `_where`: a place in words.
    fn place(self, place: &Value) -> R<String> {
        if let Value::Array(all) = place {
            let s = if all.len() == 1 { "" } else { "s" };
            return Ok(format!("{} place{s}", all.len()));
        }
        let said = str_or_empty(place)?;
        for (lead, words) in [
            ("bolts_of:", "the bolts of "),
            ("central_node_of:", "a central node of "),
            ("holes_of:", "the holes of "),
        ] {
            if let Some(rest) = said.strip_prefix(lead) {
                return Ok(format!("{words}{}", self.named(rest)?));
            }
        }
        if said == "holes" {
            return Ok("the bolt holes".into());
        }
        self.named(&said)
    }

    fn connection(self, c: &Value) -> R<String> {
        let between = Some(at(c, "between")?).filter(truthy);
        let between = between.unwrap_or_else(|| json!(["?", "?"]));
        let mut said = Vec::new();
        for x in items(&between)?.iter().take(2) {
            said.push(self.body(&py_str(x)?)?);
        }
        let [a, b] = &said[..] else {
            let n = said.len();
            return Err(format!(
                "ValueError: not enough values to unpack (expected 2, got {n})"
            ));
        };
        let kind = join_words(&at(c, "kind")?)?;
        let place = self.place(&at(c, "at")?)?;
        let element = at(c, "element")?;
        let element = if truthy(&element) {
            format!(" · {}", py_str(&element)?)
        } else {
            String::new()
        };
        Ok(format!("{kind}: {a} – {b} at {place}{element}"))
    }

    fn constraint(self, c: &Value) -> R<String> {
        let via = match at(c, "via")?.as_str() {
            Some("rbe2") => " through one RBE2",
            Some("rbe3") => " through one RBE3",
            _ => "",
        };
        let place = self.place(&at(c, "at")?)?;
        Ok(format!("SPC {} at {place}{via}", dofs_said(c)?))
    }
}

/// How a join is said, by its kind.
fn join_words(kind: &Value) -> R<&'static str> {
    Ok(match py_str(kind)?.as_str() {
        "bolt" => "Bolted",
        "bonded" => "Bonded",
        "contact" => "Contact",
        _ => "Joined",
    })
}

fn dofs_said(c: &Value) -> R<String> {
    let dofs = at(c, "dofs")?;
    if dofs == "123456" {
        return Ok("all 6 DOF".into());
    }
    Ok(format!("DOF {}", py_str(&dofs)?))
}

/// Port of `connection_line`.
pub fn connection_line(c: Value, spec: Value, names: Option<Value>) -> Result<String, String> {
    let say = Say {
        spec: &spec,
        names: names.as_ref(),
    };
    say.connection(&c)
}

/// Port of `constraint_line`.
pub fn constraint_line(c: Value, spec: Value, names: Option<Value>) -> Result<String, String> {
    let say = Say {
        spec: &spec,
        names: names.as_ref(),
    };
    say.constraint(&c)
}

/// A load's gravity as it is said: `f"{float(load.get('g') or 1.0):g}"`.
fn gravity(load: &Value) -> R<String> {
    let g = Some(at(load, "g")?).filter(truthy).unwrap_or(json!(1.0));
    general(&float(number(&g)?))
}

/// Port of `load_line`.
pub fn load_line(load: Value) -> Result<String, String> {
    let kind = at(&load, "kind")?;
    if kind != "grav" {
        let value = held(&dict(&load)?, "value").map_or(Ok(String::new()), |v| py_str(&v))?;
        let said = format!("{} {value}", capitalize(&py_str(&kind)?));
        let space = |c: char| c.is_whitespace() || ('\u{1c}'..='\u{1f}').contains(&c);
        return Ok(said.trim_matches(space).to_owned());
    }
    let axes = items(&at(&load, "axes")?)?;
    let each = axes_said(&axes)?;
    let cases = if truthy(&at(&load, "separate_subcases")?) && axes.len() > 1 {
        format!(", {} subcases", axes.len())
    } else {
        String::new()
    };
    Ok(format!("Gravity {} g in {each}{cases}", gravity(&load)?))
}

/// The analyses asked, each by its key.
fn analyses(spec: &Value) -> R<Vec<String>> {
    items(&at(spec, "analysis")?)?.iter().map(py_str).collect()
}

/// Port of `analysis_line`.
pub fn analysis_line(spec: Value) -> Result<String, String> {
    let all: Vec<String> = analyses(&spec)?.iter().map(|a| analysis_words(a)).collect();
    Ok(all.join(" + "))
}

/// Port of `deck_lines`: what the Nastran file carries beyond the mesh, one plain line each.
pub fn deck_lines(spec: Value, names: Option<Value>) -> Result<Vec<String>, String> {
    let say = Say {
        spec: &spec,
        names: names.as_ref(),
    };
    let mut out = Vec::new();
    let mut line = |text: String, pieces: Vec<String>| -> R<()> {
        let (status, _) = deck_status(pieces, &spec)?;
        let end = if status == "applied" {
            ""
        } else {
            NOT_IN_FILE_LINE
        };
        out.push(text + end);
        Ok(())
    };
    let mut bolts = 0;
    for c in items(&at(&spec, "connections")?)? {
        bolts += usize::from(at(&c, "element")? == "CBUSH");
    }
    if bolts > 0 {
        let s = if bolts == 1 { "" } else { "s" };
        let text = format!(
            "CBUSH spring at each bolt hole on {bolts} join{s} (forces and moments read per bolt)"
        );
        line(text, vec!["bolts".into()])?;
    }
    for c in items(&at(&spec, "constraints")?)? {
        let dofs = py_str(&at(&c, "dofs")?)?;
        let text = if at(&c, "via")? == "rbe2" {
            format!("RBE2 from the bolt holes to one central node, SPC {dofs} there")
        } else {
            format!("SPC {dofs} at {}", say.place(&at(&c, "at")?)?)
        };
        line(text, vec!["supports".into()])?;
    }
    for load in items(&at(&spec, "loads")?)? {
        if at(&load, "kind")? == "grav" {
            let axes = items(&at(&load, "axes")?)?;
            let mut text = format!("GRAV {} g along {}", gravity(&load)?, axes_said(&axes)?);
            if truthy(&at(&load, "separate_subcases")?) && axes.len() > 1 {
                text += " - one subcase each";
            }
            line(text, vec!["gravity".into()])?;
        }
    }
    for a in analyses(&spec)? {
        let text = format!("{} ({})", solution(&a), lower(&analysis_words(&a)));
        line(text, vec!["analysis".into()])?;
    }
    for (key, v) in pairs(&at(&spec, "options")?, "items")? {
        let key = key.as_str().unwrap_or_default();
        if let Some(text) = option_words(key, &v, true)? {
            line(text, pieces_of(format!("options.{key}"), Some(v))?)?;
        }
    }
    let mut materials = Vec::new();
    for (_, b) in pairs(&at(&spec, "bodies")?, "values")? {
        let m = at(&b, "material")?;
        if truthy(&m) {
            materials.push(py_str(&m)?);
        }
    }
    materials.sort();
    materials.dedup();
    if !materials.is_empty() {
        let said = |m: &String| words(&MATERIALS, m).map_or(m.clone(), str::to_owned);
        let all: Vec<String> = materials.iter().map(said).collect();
        line(format!("MAT1 {}", all.join(", ")), vec!["materials".into()])?;
    }
    Ok(out)
}

// ------------------------------------------------------------------------------------- the card's rows
/// What the card knows beside the spec: the parts, their names, what the user set, where each part is.
struct Card {
    parts: Value,
    names: Option<Value>,
    edited: Vec<String>,
    centres: R<Pairs>,
    boxes: R<Pairs>,
}

/// One setting, as `add` takes it.
struct New {
    kind: &'static str,
    ids: Vec<String>,
    what: String,
    key: Value,
    status: String,
    why: String,
    source: &'static str,
    edit: Value,
    remove: Value,
    name: Option<String>,
}

impl New {
    /// A setting of the whole model, said and applied.
    fn model(what: String, key: &str) -> Self {
        Self {
            kind: "model",
            ids: Vec::new(),
            what,
            key: json!(key),
            status: "applied".into(),
            why: String::new(),
            source: "said",
            edit: Value::Null,
            remove: Value::Null,
            name: None,
        }
    }
}

/// The edits that take a row away.
fn undo(path: &str, value: Value) -> Value {
    json!({"edits": [{"path": path, "value": value}]})
}

/// `name.get(id, other)`, as the words of a row hold it.
fn name_in(names: &Pairs, id: &str, other: &str) -> Value {
    held(names, id).unwrap_or_else(|| json!(other))
}

/// `", ".join(ids[:3])`, and how many more.
fn several(names: &Pairs, ids: &[String], other: impl Fn(&str) -> String) -> R<String> {
    let mut said = Vec::new();
    for (i, id) in ids.iter().take(3).enumerate() {
        match name_in(names, id, &other(id)) {
            Value::String(name) => said.push(name),
            v => {
                let kind = type_name(&v);
                return Err(format!(
                    "TypeError: sequence item {i}: expected str instance, {kind} found"
                ));
            }
        }
    }
    let more = if ids.len() > 3 {
        format!(" and {} more", ids.len() - 3)
    } else {
        String::new()
    };
    Ok(said.join(", ") + &more)
}

fn same_ids(a: &[String], b: &[String]) -> bool {
    a.iter().all(|x| b.contains(x)) && b.iter().all(|x| a.contains(x))
}

impl Card {
    fn new(
        parts: Option<Value>,
        names: Option<Value>,
        edited: Option<Vec<String>>,
        centres: Option<Value>,
        boxes: Option<Value>,
    ) -> Self {
        Self {
            parts: parts.unwrap_or_else(|| json!([])),
            names,
            edited: edited.unwrap_or_default(),
            centres: py_dict(&centres),
            boxes: py_dict(&boxes),
        }
    }

    fn say<'a>(&'a self, spec: &'a Value) -> Say<'a> {
        let names = self.names.as_ref();
        Say { spec, names }
    }

    /// The parts' ids, the hole groups' too when `features`.
    fn ids(&self, features: bool) -> R<Vec<String>> {
        let mut out = Vec::new();
        for p in iterate(&self.parts)? {
            let id = at(&p, "id")?;
            if truthy(&id) {
                let id = py_str(&id)?;
                if features || !id.starts_with("Feature_") {
                    out.push(id);
                }
            }
        }
        Ok(out)
    }

    /// `names.items()`.
    fn given_names(&self) -> R<Pairs> {
        pairs(&self.names.clone().unwrap_or_default(), "items")
    }

    fn at_mm(&self, ids: &[String]) -> Value {
        let mut found = ids
            .iter()
            .filter_map(|i| held(self.centres.as_ref().ok()?, i));
        found.next().unwrap_or_default()
    }

    fn boxes_mm(&self, ids: &[String]) -> Vec<Value> {
        ids.iter()
            .filter_map(|i| held(self.boxes.as_ref().ok()?, i))
            .collect()
    }

    /// Whether the places given can be read (asked where the original reads them: after the parts' names).
    fn placed(&self) -> R<()> {
        self.centres
            .as_ref()
            .and(self.boxes.as_ref())
            .map(drop)
            .map_err(Clone::clone)
    }

    /// Whether the user set this field on the card.
    fn clicked(&self, path: &str) -> &'static str {
        if self.edited.iter().any(|e| e == path) {
            "clicked"
        } else {
            "said"
        }
    }

    /// Whether the user set anything of this top field on the card.
    fn clicked_in(&self, top: &str) -> &'static str {
        if self.edited.iter().any(|e| e.split('.').next() == Some(top)) {
            "clicked"
        } else {
            "said"
        }
    }

    /// `add`: a setting as a row.
    fn row(&self, new: New, order: &[String], names: &Pairs) -> R<Value> {
        let New {
            kind,
            ids,
            what,
            key,
            status,
            why,
            source,
            edit,
            remove,
            name,
        } = new;
        let label = match (name.filter(|n| !n.is_empty()), ids.as_slice()) {
            (Some(name), _) => json!(name),
            _ if kind == "model" => json!("Whole model"),
            (_, [one]) => name_in(names, one, one),
            _ if !order.is_empty() && same_ids(&ids, order) => json!("All parts"),
            _ => json!(several(names, &ids, str::to_owned)?),
        };
        let kind = if ids.len() > 1 && kind == "body" {
            "bodies"
        } else {
            kind
        };
        let key_row = source != "proposed" || status != "applied";
        Ok(json!({
            "target": {"kind": kind, "ids": ids, "name": label}, "what": what, "status": status, "why": why,
            "source": source, "key": key, "edit": edit, "remove": remove, "at_mm": self.at_mm(&ids),
            "boxes_mm": self.boxes_mm(&ids), "key_row": key_row,
        }))
    }
}

/// `_without`: the rows but these.
fn without(rows: &[Value], drop: &[usize]) -> Vec<Value> {
    let left = rows.iter().enumerate().filter(|(i, _)| !drop.contains(i));
    left.map(|(_, r)| r.clone()).collect()
}

/// The settings of the whole model: the analyses, the options, the loads, the shells' shape, the joins.
fn model_rows(spec: &Value, card: &Card) -> R<Vec<New>> {
    let mut out = Vec::new();
    let checked = |mut new: New, pieces: Vec<String>, source: &'static str, remove: Value| {
        let (status, why) = deck_status(pieces, spec)?;
        (new.status, new.why) = (status.into(), why);
        (new.source, new.remove) = (source, remove);
        Ok::<New, String>(new)
    };
    let all = items(&at(spec, "analysis")?)?;
    for a in &all {
        let left: Vec<&Value> = all.iter().filter(|x| !equal(x, a)).collect();
        let a = py_str(a)?;
        let what = format!("{} analysis ({})", analysis_words(&a), solution(&a));
        let pieces = asked_of_file("analysis".into(), json!(all), Some(spec.clone()))?;
        let remove = undo("analysis", json!(left));
        let new = New::model(what, "analysis");
        out.push(checked(new, pieces, card.clicked_in("analysis"), remove)?);
    }
    for (key, v) in pairs(&at(spec, "options")?, "items")? {
        let key = key.as_str().filter(|k| is_option(k)).unwrap_or_default();
        let Some(what) = option_words(key, &v, false)? else {
            continue;
        };
        let path = format!("options.{key}");
        let (source, remove) = (card.clicked(&path), undo(&path, Value::Null));
        let pieces = pieces_of(path, Some(v))?;
        let mut new = checked(New::model(what, key), pieces, source, remove)?;
        if key == "elements_across" {
            (new.status, new.why) = ("next_best".into(), ACROSS_FEATURE_WHY.into());
        }
        out.push(new);
    }
    let loads = items(&at(spec, "loads")?)?;
    for (i, load) in loads.iter().enumerate() {
        let new = New::model(load_line(load.clone())?, "loads");
        let pieces = pieces_of("loads".into(), Some(json!([load])))?;
        let remove = undo("loads", json!(without(&loads, &[i])));
        out.push(checked(new, pieces, card.clicked_in("loads"), remove)?);
    }
    let shape = at(spec, "shell_elements")?;
    if truthy(&shape) {
        let what = if shape == "quads" {
            "Quad shells"
        } else {
            "Triangle shells"
        };
        let mut new = New::model(what.into(), "shell_elements");
        new.source = card.clicked_in("shell_elements");
        new.edit = json!({"kind": "shell_elements", "paths": ["shell_elements"], "value": shape});
        out.push(new);
    }
    let joins = items(&at(spec, "connections")?)?;
    let mut groups: Vec<((Value, Value), Vec<usize>)> = Vec::new();
    for (i, c) in joins.iter().enumerate() {
        let key = (at(c, "kind")?, at(c, "element")?);
        let same = |(k, _): &&mut ((Value, Value), _)| equal(&k.0, &key.0) && equal(&k.1, &key.1);
        match groups.iter_mut().find(same) {
            Some((_, held)) => held.push(i),
            None => groups.push((key, vec![i])),
        }
    }
    for ((kind, element), held) in groups {
        let how = match py_str(&element)?.as_str() {
            "CBUSH" => ", each bolt a CBUSH spring".into(),
            "RBE2" => ", each joint an RBE2".into(),
            "MPC" => ", tied".into(),
            other if truthy(&element) => format!(", {other}"),
            _ => String::new(),
        };
        let (word, n) = (join_words(&kind)?, held.len());
        let what = format!("{word} joins between touching parts: {n}{how}");
        let these: Vec<&Value> = held.iter().map(|i| &joins[*i]).collect();
        let pieces = pieces_of("connections".into(), Some(json!(these)))?;
        let remove = undo("connections", json!(without(&joins, &held)));
        let new = New::model(what, "connections");
        out.push(checked(
            new,
            pieces,
            card.clicked_in("connections"),
            remove,
        )?);
    }
    Ok(out)
}

/// The places held: each constraint, and the two ways a bolt circle may be held.
fn held_rows(spec: &Value, card: &Card, names: &Pairs) -> R<Vec<New>> {
    let (all, places) = (items(&at(spec, "constraints")?)?, part_of(spec, "places")?);
    let known = dict_value(names.clone());
    let say = Say {
        spec,
        names: Some(&known),
    };
    let mut out = Vec::new();
    for (i, c) in all.iter().enumerate() {
        let place = text_at(c, "at")?;
        let holes = hole_place().captures(&place).ok().flatten();
        let group = |n: usize| holes.as_ref().and_then(|h| h.get(n)).map(|g| g.as_str());
        let (lead, place) = (group(1), group(2).unwrap_or(&place).to_owned());
        let kind = match () {
            () if place.starts_with("Feature_") => "feature",
            () if place.contains("_Face_") || place.starts_with("Face_") => "face",
            () => "body",
        };
        let held_at = part_of(&places, &place)?;
        let (name, part) = (at(&held_at, "name")?, at(&held_at, "part")?);
        let mut label = None;
        if kind == "feature" {
            let on = match held(names, &py_str(&part)?) {
                Some(name) => py_str(&name)?,
                None => py_str(&part)?,
            };
            let ring = truthy(&at(&held_at, "ring")?);
            label = match (ring, truthy(&part)) {
                (true, true) => Some(format!("Bolt circle on {on}")),
                (true, false) => Some("Bolt circle".into()),
                (false, true) if truthy(&name) => Some(format!("{} on {on}", py_str(&name)?)),
                _ => None,
            };
        }
        let mut edit = Value::Null;
        if let Some(lead @ ("central_node_of" | "bolts_of")) = lead {
            let one_way = |lead: &str, via: Value| -> R<Vec<Value>> {
                let mut rows = all.clone();
                rows[i] = with(c, &[("at", json!(format!("{lead}:{place}"))), ("via", via)])?;
                Ok(rows)
            };
            let now = if lead == "bolts_of" {
                "bolts"
            } else {
                "centre"
            };
            edit = json!({
                "kind": "ways", "paths": ["constraints"], "now": now,
                "centre": one_way("central_node_of", json!("rbe2"))?, "bolts": one_way("bolts_of", Value::Null)?,
            });
        }
        let dofs = dofs_said(c)?;
        let what = match lead {
            Some(_) if at(c, "via")? == "rbe2" => {
                format!("Held ({dofs}) at one centre node, RBE2 to the bolts")
            }
            Some("bolts_of") => format!("Held ({dofs}) at each bolt"),
            _ => say.constraint(c)?,
        };
        let (status, why) = deck_status(vec!["supports".into()], spec)?;
        out.push(New {
            kind,
            ids: vec![place],
            status: status.into(),
            why,
            source: card.clicked_in("constraints"),
            edit,
            remove: undo("constraints", json!(without(&all, &[i]))),
            name: label,
            ..New::model(what, "constraints")
        });
    }
    Ok(out)
}

/// One field of a body, said or proposed.
struct Field {
    field: &'static str,
    what: String,
    value: Value,
    status: String,
    why: String,
    source: &'static str,
}

/// What one body is to be: a row for each of its settings, and the ones we propose.
fn body_fields(id: &str, b: &Value, spec: &Value, card: &Card, made: &Value) -> R<Vec<Field>> {
    let (route, get) = (meshed_as(spec)?, |k: &str| at(b, k));
    let mut out = Vec::new();
    let mut add =
        |field: &'static str, what: String, value: Value, source, told: (&str, String)| {
            let (status, why) = (told.0.to_owned(), told.1);
            out.push(Field {
                field,
                what,
                value,
                status,
                why,
                source,
            });
        };
    let own = |f: &str| card.clicked(&format!("bodies.{id}.{f}"));
    let applied = || ("applied", String::new());
    let t = get("treatment")?;
    let mut kind = route.to_owned();
    if truthy(&t) {
        kind = py_str(&t)?;
        let what = match kind.as_str() {
            "shell" => "Shell (mid-surface)",
            "solid" => "3D solid",
            "solid_hex" => "3D solid, hex (swept hexahedra)",
            "leave_out" => "Left out of the mesh",
            _ => {
                return Err(no_key(&t)?);
            }
        };
        let mut told = applied();
        if kind == "leave_out" && route == "solid" {
            told = ("next_best", LEAVE_OUT_ON_SOLID.into());
        }
        let got = part_of(made, id)?;
        let status = at(&got, "status")?;
        if let Some(status) = STATUSES.iter().find(|s| status == **s)
            && at(&got, "treatment")? == t
        {
            told = (status, text_at(&got, "why")?);
        }
        add("treatment", what.into(), t, own("treatment"), told);
    } else if !route.is_empty() {
        let what = if route == "shell" {
            "Shell (mid-surface)"
        } else {
            "3D solid"
        };
        add(
            "treatment",
            what.into(),
            json!(route),
            "proposed",
            applied(),
        );
    }
    let m = get("material")?;
    if truthy(&m) {
        let pieces = pieces_of(format!("bodies.{id}.material"), Some(m.clone()))?;
        let what = material_words(&py_str(&m)?);
        add(
            "material",
            what,
            m,
            own("material"),
            deck_status(pieces, spec)?,
        );
    }
    let thick = get("thickness_mm")?;
    if !thick.is_null() {
        let what = format!("Wall {}", mm(&thick)?);
        add("thickness_mm", what, thick, own("thickness_mm"), applied());
    }
    let o = get("element_order")?;
    let (first, second) = (is(&o, 1), is(&o, 2));
    if first || second {
        let told = match kind.as_str() {
            "shell" if second => ("next_best", SHELL_ORDER_NEXT_BEST.into()),
            "solid_hex" if second => ("next_best", HEX_ORDER_NEXT_BEST.into()),
            "solid" if first => ("next_best", SOLID_ORDER_NEXT_BEST.into()),
            _ => applied(),
        };
        let what = if first {
            "1st-order elements"
        } else {
            "2nd-order elements"
        };
        add("element_order", what.into(), o, own("element_order"), told);
    } else {
        let ours = match kind.as_str() {
            "shell" => Some(("1st-order shells (CQUAD4 / CTRIA3)", 1)),
            "solid_hex" => Some(("8-node hexahedra (CHEXA)", 1)),
            "solid" => Some(("10-node tetrahedra", 2)),
            _ => None,
        };
        if let Some((what, n)) = ours {
            add(
                "element_order",
                what.into(),
                json!(n),
                "proposed",
                applied(),
            );
        }
    }
    let size = get("size_mm")?;
    if !size.is_null() {
        let what = format!("Elements {}", mm(&size)?);
        add("size_mm", what, size, own("size_mm"), applied());
    }
    Ok(out)
}

/// The bodies' settings, one shared by several bodies as one row.
fn body_rows(order: &[String], spec: &Value, card: &Card, made: &Value) -> R<Vec<New>> {
    let bodies = part_of(spec, "bodies")?;
    let mut shared: Vec<(Field, Vec<String>)> = Vec::new();
    for id in order {
        for f in body_fields(id, &part_of(&bodies, id)?, spec, card, made)? {
            let same = |(g, _): &&mut (Field, _)| {
                (g.field, &g.what, &g.value, &g.status, g.source)
                    == (f.field, &f.what, &f.value, &f.status, f.source)
            };
            match shared.iter_mut().find(same) {
                Some((_, ids)) => ids.push(id.clone()),
                None => shared.push((f, vec![id.clone()])),
            }
        }
    }
    let mut out = Vec::new();
    for (f, ids) in shared {
        let row = FIELDS.iter().find(|(field, ..)| *field == f.field);
        let (field, key, control) = row.ok_or("a field with no control")?;
        let path = |id: &String| format!("bodies.{id}.{field}");
        let paths: Vec<String> = ids.iter().map(path).collect();
        let clear = |p: &String| json!({"path": p, "value": null});
        let mut remove = Value::Null;
        if f.source != "proposed" {
            remove = json!({"edits": paths.iter().map(clear).collect::<Vec<_>>()});
        }
        out.push(New {
            kind: "body",
            ids,
            status: f.status,
            why: f.why,
            source: f.source,
            edit: json!({"kind": control, "paths": paths, "value": f.value}),
            remove,
            ..New::model(f.what, key)
        });
    }
    Ok(out)
}

/// The faces picked on the part, each with its size.
fn face_rows(order: &[String], spec: &Value, card: &Card) -> R<Vec<Value>> {
    let mut out = Vec::new();
    for (id, f) in pairs(&at(spec, "faces")?, "items")? {
        let (id, size) = (py_str(&id)?, at(&f, "size_mm")?);
        if size.is_null() {
            continue;
        }
        let first = order.first().map_or("", String::as_str);
        let part = id.rsplit_once("_Face_").map_or(first, |(part, _)| part);
        let edit = json!({"kind": "size", "paths": [format!("faces.{id}.size_mm")], "value": size});
        out.push(json!({
            "target": {"kind": "face", "ids": [id], "name": id.replace('_', " ")},
            "what": format!("Elements {}", mm(&size)?), "status": "applied", "why": "", "source": "clicked", "key": "size",
            "edit": edit, "remove": undo(&format!("faces.{id}"), Value::Null), "at_mm": card.at_mm(&[part.to_owned()]),
            "key_row": true,
        }));
    }
    Ok(out)
}

/// A row's target: its kind, and where the first of its parts stands in the list.
fn target(row: &Value, order: &[String]) -> (String, usize, usize) {
    let ids = row["target"]["ids"].as_array().cloned();
    let ids = ids.unwrap_or_default();
    let place = |id: &Value| order.iter().rposition(|o| *id == *o).unwrap_or(1_000_000);
    let kind = row["target"]["kind"].as_str().unwrap_or_default();
    let first = ids.iter().map(place).min().unwrap_or(0);
    (kind.to_owned(), first, ids.len())
}

fn numbered(mut rows: Vec<Value>) -> Vec<Value> {
    for (k, r) in rows.iter_mut().enumerate() {
        r["id"] = json!(format!("R{}", k + 1));
    }
    rows
}

/// The rows of the typed fields (`requirements` of a spec with no brief).
fn typed_rows(spec: &Value, card: &Card, outcome: Option<Value>) -> R<Vec<Value>> {
    let made = part_of(
        &outcome.filter(truthy).unwrap_or_else(|| json!({})),
        "bodies",
    )?;
    let made = dict_value(dict(&made)?);
    let mut order = card.ids(false)?;
    let mut more = Vec::new();
    for id in iterate(&part_of(spec, "bodies")?)? {
        let id = py_str(&id)?;
        if !order.contains(&id) {
            more.push(id);
        }
    }
    order.extend(in_order(more)?);
    let mut names: Pairs = Vec::new();
    for id in &order {
        if held(&names, id).is_none() {
            names.push((json!(id), json!(card.say(spec).body(id)?)));
        }
    }
    for (id, name) in card.given_names()? {
        if !names.iter().any(|(k, _)| *k == id) {
            names.push((id, name));
        }
    }
    card.placed()?;
    let mut rows = Vec::new();
    let mut settings = model_rows(spec, card)?;
    settings.extend(held_rows(spec, card, &names)?);
    settings.extend(body_rows(&order, spec, card, &made)?);
    for new in settings {
        rows.push(card.row(new, &order, &names)?);
    }
    rows.extend(face_rows(&order, spec, card)?);
    for s in items(&at(spec, "said")?)? {
        let status = at(&s, "status")?;
        let lost = status == "next_best" && !truthy(&at(&s, "applied_as")?);
        if status == "not_possible" || lost {
            let mut new = New::model(text_at(&s, "text")?, "");
            let why = text_at(&s, "why")?;
            (new.key, new.status) = (Value::Null, py_str(&status)?);
            new.why = if why.is_empty() {
                "not a setting the model knows yet".into()
            } else {
                why
            };
            rows.push(card.row(new, &order, &names)?);
        }
    }
    rows.sort_by_key(|r| {
        let (kind, first, n) = target(r, &order);
        let rank = match kind.as_str() {
            "model" => 0,
            "feature" => 1,
            "face" => 3,
            _ => 2,
        };
        let whole = kind == "bodies" && n == order.len();
        (rank, first as i64 - if whole { 1000 } else { 0 })
    });
    Ok(numbered(rows))
}

/// `_gap`: what the platform cannot do yet of a row's settings.
fn gap(spec: &Value, sets: &[Value]) -> R<String> {
    let route = meshed_as(spec)?;
    let mut pieces = Vec::new();
    for s in sets {
        let (path, v) = (text_at(s, "path")?, at(s, "value")?);
        if let ["bodies", id, field] = steps(&path)[..] {
            let body = held(&dict(&part_of(spec, "bodies")?)?, id);
            let t = at(&body.unwrap_or_else(|| json!({})), "treatment")?;
            let t = if truthy(&t) { t } else { json!(route) };
            let why = match (field, t.as_str().unwrap_or_default()) {
                ("treatment", _) if v == "leave_out" && route == "solid" => LEAVE_OUT_ON_SOLID,
                ("element_order", "shell") if is(&v, 2) => SHELL_ORDER_NEXT_BEST,
                ("element_order", "solid") if is(&v, 1) => SOLID_ORDER_NEXT_BEST,
                ("element_order", "solid_hex") if is(&v, 2) => HEX_ORDER_NEXT_BEST,
                _ => "",
            };
            if !why.is_empty() {
                return Ok(why.into());
            }
        }
    }
    for s in sets {
        let (path, v) = (text_at(s, "path")?, at(s, "value")?);
        pieces.extend(asked_of_file(path, v, Some(spec.clone()))?);
    }
    not_in_file(pieces, Some(spec.clone()))
}

/// `_brief_edit`: the one control a brief row gets on the card.
fn brief_edit(spec: &Value, sets: &[Value]) -> R<Value> {
    let paths: R<Vec<String>> = sets.iter().map(|s| text_at(s, "path")).collect();
    let paths = paths?;
    let field = |p: &String| match steps(p)[..] {
        ["bodies", _, f] => FIELDS.iter().find(|(field, ..)| *field == f),
        _ => None,
    };
    let Some(first) = paths.first() else {
        return Ok(Value::Null);
    };
    if let Some((name, _, control)) = field(first)
        && paths
            .iter()
            .all(|p| field(p).is_some_and(|(f, ..)| f == name))
    {
        let value = get_at(spec.clone(), first.clone())?;
        return Ok(json!({"kind": control, "paths": paths, "value": value}));
    }
    if paths == ["shell_elements"] {
        let value = at(spec, "shell_elements")?;
        return Ok(json!({"kind": "shell_elements", "paths": paths, "value": value}));
    }
    Ok(Value::Null)
}

/// A brief row's target on the card: its kind, its parts and its words.
fn brief_target(
    r: &Value,
    order: &[String],
    names: &Pairs,
) -> R<(&'static str, Vec<String>, String)> {
    let about = part_of(r, "about")?;
    let kind = text_at(&about, "kind")?;
    let ids: R<Vec<String>> = items(&at(&about, "ids")?)?.iter().map(py_str).collect();
    let (ids, name) = (ids?, at(&about, "name")?);
    let target = match (kind.as_str(), ids.len()) {
        ("part" | "feature" | "face", 0) => "unplaced",
        ("part", 1) => "body",
        ("part", _) => "bodies",
        ("general", _) => "general",
        ("feature", _) => "feature",
        ("face", _) => "face",
        _ => "model",
    };
    let said = str_or_empty(&name)?;
    let carried = at(r, "carried")? == CARRIED_BY_NOTES && !said.is_empty();
    let label = match target {
        "model" => "Whole model".into(),
        "general" => "General".into(),
        "unplaced" if said.is_empty() => "Not found yet: a part you named".into(),
        "unplaced" => format!("Not found yet: {said}"),
        "bodies" if !order.is_empty() && same_ids(&ids, order) => "All parts".into(),
        "face" if said.ends_with("you picked") => said,
        "feature" if carried => said,
        _ => several(names, &ids, |id| id.replace('_', " "))?,
    };
    Ok((target, ids, label))
}

/// `_brief_requirements`: the brief's rows, then the user's own settings on the card and our proposed defaults.
fn brief_requirements(spec: &Value, card: &Card) -> R<Vec<Value>> {
    let mut plain = dict(spec)?;
    plain.retain(|(k, _)| k != "brief" && k != "said");
    let typed = typed_rows(&dict_value(plain), card, None)?;
    let brief = mappings(&at(spec, "brief")?)?;
    let mut from_brief = Vec::new();
    for r in &brief {
        for s in items(&at(r, "set")?)? {
            from_brief.push(json!(py_str(&at(&s, "path")?)?));
        }
    }
    let order = card.ids(true)?;
    let mut names: Pairs = Vec::new();
    let mut put = |id: Value, name: Value| match names.iter_mut().find(|(k, _)| *k == id) {
        Some(slot) => slot.1 = name,
        None => names.push((id, name)),
    };
    let mut bodies = Vec::new();
    for id in &order {
        bodies.push((json!(id), json!(card.say(spec).body(id)?)));
    }
    for (id, name) in &bodies {
        put(id.clone(), name.clone());
    }
    let mut places: Pairs = Vec::new();
    for (id, p) in pairs(&at(spec, "places")?, "items")? {
        let part = text_at(&p, "part")?;
        let on = held(&places, &part).or_else(|| held(&bodies, &part));
        let on = on.filter(truthy).map(|on| py_str(&on)).transpose()?;
        let name = at(&p, "name")?;
        let name = py_str(if truthy(&name) { &name } else { &id })?;
        let name = on.map_or(name.clone(), |on| format!("{name} on {on}"));
        places.push((id.clone(), json!(name)));
        put(id, json!(name));
    }
    for (id, name) in card.given_names()? {
        put(id, name);
    }
    let mut rows = Vec::new();
    for r in &brief {
        let (kind, ids, name) = brief_target(r, &order, &names)?;
        let mut status = text_at(r, "status")?;
        if status.is_empty() {
            status = "noted".into();
        }
        let (mut why, sets) = (text_at(r, "why")?, items(&at(r, "set")?)?);
        let not_done = if status == "applied" {
            gap(spec, &sets)?
        } else {
            String::new()
        };
        if !not_done.is_empty() {
            let file = not_done == NOT_BUILT_WHY || NOT_IN_FILE.iter().any(|(_, w)| *w == not_done);
            status = if file { "not_possible" } else { "next_best" }.into();
            why = not_done;
        }
        if status == "applied" && sets.is_empty() && at(r, "carried")? != CARRIED_BY_NOTES {
            (status, why) = ("not_possible".into(), NO_SETTING_WHY.into());
        }
        if matches!(status.as_str(), "next_best" | "not_possible") && why.is_empty() {
            why = NO_SETTING_WHY.into();
        }
        let weight = at(r, "weight")?;
        let key = match sets.first() {
            Some(s) => {
                let path = py_str(&at(s, "path")?)?;
                json!(
                    steps(&path)
                        .first()
                        .ok_or("IndexError: list index out of range")?
                )
            }
            None => Value::Null,
        };
        let id = at(r, "id")?;
        rows.push(json!({
            "target": {"kind": kind, "ids": ids, "name": name}, "what": text_at(r, "point")?, "status": status,
            "why": why, "source": "said", "weight": if truthy(&weight) { weight.clone() } else { json!("stated") },
            "quote": text_at(r, "quote")?, "from": text_at(r, "source")?, "key": key, "edit": brief_edit(spec, &sets)?,
            "remove": undo(&format!("brief.{}", py_str(&id)?), Value::Null), "at_mm": card.at_mm(&ids),
            "boxes_mm": card.boxes_mm(&ids), "key_row": weight != "passing", "brief": str_or_empty(&id)?,
        }));
    }
    for t in typed {
        let paths = t["edit"]["paths"].as_array();
        let theirs = paths.is_some_and(|all| all.iter().any(|p| from_brief.contains(p)));
        if t["source"] == "proposed" || (t["source"] == "clicked" && !theirs) {
            rows.push(t);
        }
    }
    rows.sort_by_key(|r| {
        let (kind, first, _) = target(r, &order);
        let ranks = "model general feature body face unplaced";
        let kind = kind.replace("bodies", "body");
        let rank = ranks.split(' ').position(|k| k == kind);
        let weight = match r["weight"].as_str() {
            Some("stressed") => 0,
            Some("passing") => 2,
            _ => 1,
        };
        (rank, first, weight, r["source"] == "proposed")
    });
    Ok(numbered(rows))
}

fn rows(spec: &Value, card: &Card, outcome: Option<Value>) -> R<Vec<Value>> {
    if truthy(&at(spec, "brief")?) {
        return brief_requirements(spec, card);
    }
    typed_rows(spec, card, outcome)
}

/// Port of `requirements`: every setting the spec holds as a row of the card.
pub fn requirements(
    spec: Value,
    parts: Option<Value>,
    names: Option<Value>,
    edited: Option<Vec<String>>,
    centres: Option<Value>,
    boxes: Option<Value>,
    outcome: Option<Value>,
) -> Result<Vec<Value>, String> {
    let card = Card::new(parts, names, edited, centres, boxes);
    rows(&spec, &card, outcome)
}

/// Port of `view`: the panel's rows, every body listed, said or not.
pub fn view(
    spec: Value,
    parts: Option<Value>,
    names: Option<Value>,
    edited: Option<Vec<String>>,
    centres: Option<Value>,
    boxes: Option<Value>,
    outcome: Option<Value>,
) -> Result<Value, String> {
    let card = Card::new(parts, names, edited, centres, boxes);
    let bodies = part_of(&spec, "bodies")?;
    let (mut listed, mut seen) = (Vec::new(), Vec::new());
    let mut list = |id: String, b: Value, other: Value| -> R<()> {
        let name = Some(at(&b, "name")?).filter(truthy);
        let name = name.or(Some(other).filter(truthy));
        let name = name.map_or(Ok(id.clone()), |n| py_str(&n))?;
        let mut row = Map::new();
        row.insert("id".into(), json!(id));
        row.insert("name".into(), json!(name));
        for k in BODY_KEYS {
            row.insert(k.into(), at(&b, k)?);
        }
        row.insert("line".into(), json!(body_line(id, b)?));
        listed.push(Value::Object(row));
        Ok(())
    };
    for p in iterate(&card.parts)? {
        let id = text_at(&p, "id")?;
        if !id.is_empty() && !id.starts_with("Feature_") {
            list(id.clone(), part_of(&bodies, &id)?, at(&p, "name")?)?;
            seen.push(id);
        }
    }
    let mut more = Vec::new();
    for id in iterate(&bodies)? {
        more.extend(Some(py_str(&id)?).filter(|id| !seen.contains(id)));
    }
    for id in in_order(more)? {
        let b = at(&bodies, &id)?;
        list(id, dict_value(dict(&b)?), Value::Null)?;
    }
    let mut known: Vec<(&str, Value)> = Vec::new();
    for r in &listed {
        known.push((r["id"].as_str().unwrap_or_default(), r["name"].clone()));
    }
    let known = with(&json!({}), &known)?;
    let given: Vec<(String, Value)> = card
        .given_names()?
        .into_iter()
        .map(|(k, v)| Ok((py_str(&k)?, v)))
        .collect::<R<_>>()?;
    let given: Vec<(&str, Value)> = given.iter().map(|(k, v)| (k.as_str(), v.clone())).collect();
    let known = with(&known, &given)?;
    let say = Say {
        spec: &spec,
        names: Some(&known),
    };
    let lined = |key: &str, line: &dyn Fn(&Value) -> R<String>| -> R<Vec<Value>> {
        let mut out = Vec::new();
        for x in items(&at(&spec, key)?)? {
            out.push(with(&x, &[("line", json!(line(&x)?))])?);
        }
        Ok(out)
    };
    let mut faces = Vec::new();
    for (id, f) in pairs(&at(&spec, "faces")?, "items")? {
        let mut row = vec![(json!("id"), id)];
        for (k, v) in dict(&f)? {
            match row.iter_mut().find(|(have, _)| *have == k) {
                Some(slot) => slot.1 = v,
                None => row.push((k, v)),
            }
        }
        faces.push(dict_value(row));
    }
    Ok(json!({
        "rows": rows(&spec, &card, outcome)?, "bodies": listed, "faces": faces,
        "shell_elements": at(&spec, "shell_elements")?, "connections": lined("connections", &|c| say.connection(c))?,
        "constraints": lined("constraints", &|c| say.constraint(c))?, "loads": lined("loads", &|l| load_line(l.clone()))?,
        "analysis": items(&at(&spec, "analysis")?)?, "analysis_line": analysis_line(spec.clone())?,
        "deck": deck_lines(spec.clone(), Some(known.clone()))?, "said": items(&at(&spec, "said")?)?,
        "question": text_at(&spec, "question")?,
    }))
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn a_bolt_is_in_the_file_of_a_model_the_run_builds() {
        let bolts = || Some("bolts".to_owned());
        let joined = json!({"connections": [{"kind": "bolt"}]});
        assert_eq!(in_file(bolts(), Some(joined)), Ok(true));
        assert_eq!(in_file(bolts(), Some(json!({}))), Ok(false));
        assert_eq!(
            not_in_file(vec!["bolts".into()], Some(json!({}))),
            Ok(NOT_BUILT_WHY.into())
        );
    }

    #[test]
    fn a_setting_two_bodies_share_is_one_row() {
        let spec =
            json!({"bodies": {"Part_1": {"treatment": "shell"}, "Part_2": {"treatment": "shell"}}});
        let got = requirements(spec, None, None, None, None, None, None).expect("rows");
        assert_eq!(got[0]["target"]["ids"], json!(["Part_1", "Part_2"]));
        assert_eq!(got[0]["target"]["name"], "All parts");
    }
}
