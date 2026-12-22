//! The Rust port of `src/meshpipeline/application/engineer_owner.py`: who owns the part - Opus or an older route -
//! and the order in which the card's Proceed is held back, given what engineer_chat.py and card_press.py read: the
//! session's columns as a dict, the geometry source row's `suffix_hint` / `original_filename` (None: no upload), the
//! stage's settled shell-or-solid choice and its `(mesh_as, settled)` pair; the session's "analysis" is what the plan's
//! one record says the part is meshed for. The helpers the original calls are read from their own ports (purpose-map-rs
//! `opus_route_data` / `set_route_of_data`, intake-formats-rs); `fea_driver.applies`, `cfd_engineer.applies` /
//! `engineer_upload` / `internal_flow` on the state the original builds and `plan_record.RUN_PURPOSE` are spelled out
//! here. Chat text may hold a lone surrogate (half an emoji): a value turned into text is carried through
//! `turn_rs::port::carry`, and the messages go to purpose-map-rs as the bindings sent them.

#![forbid(unsafe_code)]

use card_rules_rs::port::APPROVED;
use card_view_rs::port::{
    OPUS_ANSWERING, OPUS_MISSED, READING_FIRST, RUN_GOING, STUDY_GOING, UNIT_FIRST, UNIT_TO_OPUS,
};
use display_names_rs::port::{lower, py_space};
use ground_plane_rs::port::{iterate, type_name};
use intake_formats_rs::port::{accepts, generic_check, is_cad, is_surface};
use purpose_map_rs::port::{opus_route_data, set_route_of_data};
use serde_json::{Value, json};
use turn_rs::port::carry::{answer, unlone};
use turn_rs::port::dicts::items_of;
use turn_rs::port::{at, equal, lone, number, py_int, py_str};
use vocabulary_rs::port::truthy;

type R<T> = Result<T, String>;

const EARLY_FEA: &str = "fea";
const EARLY_CFD: &str = "cfd";
const EARLY_UNSAID: &str = "";
/// purpose_map's names: what opus_route says and the routes of its reading.
const OPUS_FEA: &str = "fea";
const OPUS_CFD: &str = "cfd";
const OPUS_NOT: &str = "off";
const ROUTE_FLOW: &str = "flow";
const MESH_SOLID: &str = "solid";
/// `plan_record.RUN_PURPOSE`: the run's purpose of each analysis the record holds (a flow not said yet has none).
const RUN_PURPOSE: [(&str, &str); 3] = [
    ("fea", "structural"),
    ("external_cfd", "external_cfd"),
    ("internal_cfd", "internal_cfd"),
];
/// The stage's choices that are not a solid.
const SHELL_KINDS: [&str; 2] = ["shell", "mixed"];

// ------------------------------------------------------------------------------------------------ Python's values

/// Python's type name, a str holding a lone surrogate included.
fn ty(v: &Value) -> &'static str {
    if lone(v).is_some() {
        "str"
    } else {
        type_name(v)
    }
}

/// `v.get(key)`, Python's AttributeError for what is no mapping.
fn get(v: &Value, key: &str) -> R<Value> {
    if lone(v).is_some() {
        return Err("AttributeError: 'str' object has no attribute 'get'".into());
    }
    at(v, key)
}

/// `str(v or "")`.
fn text(v: &Value) -> R<String> {
    if truthy(v) {
        py_str(&unlone(v.clone())?)
    } else {
        Ok(String::new())
    }
}

/// `str(v or "").strip()`.
fn stripped(v: &Value) -> R<String> {
    Ok(text(v)?.trim_matches(py_space).to_owned())
}

/// `list(v or [])`, with Python's TypeError for what cannot be iterated.
fn listed(v: &Value) -> R<Vec<Value>> {
    if !truthy(v) {
        return Ok(Vec::new());
    }
    if let Some(points) = lone(v) {
        return Ok(points.iter().map(|p| json!(p.to_string())).collect());
    }
    iterate(v)
}

/// `a, b = v`.
fn unpack2(v: &Value) -> R<(Value, Value)> {
    let items = match (v, lone(v)) {
        (_, Some(points)) => points.iter().map(|p| json!(p.to_string())).collect(),
        (Value::Null | Value::Bool(_) | Value::Number(_), _) => {
            return Err(format!(
                "TypeError: cannot unpack non-iterable {} object",
                ty(v)
            ));
        }
        _ => iterate(v)
            .map_err(|_| format!("TypeError: cannot unpack non-iterable {} object", ty(v)))?,
    };
    match <[Value; 2]>::try_from(items) {
        Ok([a, b]) => Ok((a, b)),
        Err(items) if items.len() < 2 => Err(format!(
            "ValueError: not enough values to unpack (expected 2, got {})",
            items.len()
        )),
        Err(_) => Err("ValueError: too many values to unpack (expected 2)".into()),
    }
}

/// `x in (a, b, ...)` for strs.
fn among(v: &Value, all: &[&str]) -> bool {
    all.iter().any(|s| equal(v, &json!(s)))
}

/// `PurePath(name).suffix` (Python 3.12, a POSIX path).
fn path_suffix(name: &str) -> &str {
    let last = name
        .split('/')
        .rfind(|p| !p.is_empty() && *p != ".")
        .unwrap_or_default();
    match last.rfind('.') {
        Some(i) if i > 0 && i + 1 < last.len() => &last[i..],
        _ => "",
    }
}

// ------------------------------------------------------------------------------------------------ the helpers read

/// `route_read_data`: `pm.set_route_of` of the session's "analysis" once it is set, else
/// `pm.opus_route(list(session.get("messages") or []))` - (its kind, the reading as its fields).
fn route_read(session: &Value) -> R<(String, Value)> {
    let to = text(&get(session, "analysis")?)?;
    let got = if to.is_empty() {
        // (purpose-map-rs reads a lone surrogate as its carried stand-in)
        opus_route_data(unlone(Value::Array(listed(&get(session, "messages")?)?))?)?
    } else {
        set_route_of_data(to)?
    };
    let pair = got
        .get("$tuple")
        .and_then(Value::as_array)
        .cloned()
        .unwrap_or_default();
    let kind = pair.first().map_or(Ok(String::new()), text)?;
    Ok((kind, pair.get(1).cloned().unwrap_or_default()))
}

/// A field of a reading (`reading.route`, `reading.topology`): a str.
fn field(reading: &Value, key: &str) -> R<String> {
    reading.get(key).map_or(Ok(String::new()), text)
}

/// Port of `route_read_fields`: what the part is meshed for, as `purpose_map.opus_route` says it - its kind and the
/// reading as its fields.
pub fn route_read_fields(session: Value) -> Result<Value, String> {
    let (kind, reading) = route_read(&session).map_err(answer_err)?;
    answer(Ok(json!({ "$tuple": [kind, reading] })))
}

/// `route_state_data`: the purpose and dimensionality the part is on - the record's, else the session's own columns.
fn route_state(session: &Value) -> R<(Value, Value)> {
    let to = text(&get(session, "analysis")?)?;
    if let Some((_, purpose)) = RUN_PURPOSE.iter().find(|(key, _)| *key == to) {
        return Ok((json!(purpose), json!("3D")));
    }
    let or_empty = |v: Value| if truthy(&v) { v } else { json!("") };
    Ok((
        or_empty(get(session, "purpose")?),
        or_empty(get(session, "dimensionality")?),
    ))
}

/// Port of `route_state_data`.
pub fn route_state_data(session: Value) -> Result<Value, String> {
    let got = route_state(&session).map(
        |(purpose, dimensionality)| json!({"purpose": purpose, "dimensionality": dimensionality}),
    );
    answer(got)
}

/// `str(s.get(...) or "").strip().upper() == "2D"`.
fn two_d(dimensionality: &Value) -> R<bool> {
    Ok(stripped(dimensionality)?.to_uppercase() == "2D")
}

/// `fea_driver.applies` on `{"purpose", "dimensionality", "intake_patches"}`: no model spec and no stored shell, so
/// `mesh_as_of` is "solid" there.
fn fea_applies(purpose: &Value, dimensionality: &Value) -> R<bool> {
    if stripped(purpose)? != "structural" {
        return Ok(false);
    }
    Ok(!two_d(dimensionality)?)
}

/// `cfd_engineer.applies` on `{"purpose", "dimensionality"}` (no flow kind).
fn cfd_applies(purpose: &Value, dimensionality: &Value) -> R<bool> {
    if two_d(dimensionality)? {
        return Ok(false);
    }
    let purpose = stripped(purpose)?;
    Ok(["external_cfd", "internal_cfd"].contains(&purpose.as_str()))
}

/// `_ref(source)`: the row's two fields, None for no upload.
fn reference(source: &Option<Value>) -> R<Option<(Value, Value)>> {
    source
        .as_ref()
        .map(|s| Ok((get(s, "suffix_hint")?, get(s, "original_filename")?)))
        .transpose()
}

/// `cfd_engineer.engineer_upload(ref)`.
fn engineer_upload(reference: &Option<(Value, Value)>) -> R<bool> {
    let Some((hint, name)) = reference else {
        return Ok(false);
    };
    let mut suffix = text(hint)?;
    if suffix.is_empty() {
        suffix = path_suffix(&text(name)?).to_owned();
    }
    if suffix.is_empty() {
        return Ok(false);
    }
    let lowered = lower(&suffix);
    // cfd_engineer.OWN_PIPELINE_FORMATS (an ECXML thermal model) are the formats with a part check of their own
    // (intake_formats' `check_mode`), which `generic_check` tells apart
    let own_pipeline = accepts(&lowered) && !generic_check(lowered.clone(), String::new())?;
    let known = accepts(&lowered) && !own_pipeline;
    Ok(known && (is_cad(json!(suffix))? || is_surface(json!(suffix))?))
}

// ------------------------------------------------------------------------------------------------ which session

fn owns(session: &Value, source: &Option<Value>, choice: &Value, settled: &Value) -> R<bool> {
    if applies(session, source, choice, settled)?
        || early_route(session, source, choice, settled)?.is_some()
    {
        return Ok(true);
    }
    Ok(source.is_some()
        && generic(source)?
        && (solid_path(session, choice)? || cfd_path(session, source)?)
        && !handed_off(session, settled)?)
}

/// Port of `owns_data`.
pub fn owns_data(
    session: Value,
    source: Option<Value>,
    choice: Value,
    settled: Value,
) -> Result<bool, String> {
    match owns(&session, &source, &choice, &settled) {
        Ok(mine) => Ok(mine),
        Err(_) => {
            let mine = unknown_owner(&session, &source);
            get(&session, "id").map_err(answer_err)?;
            Ok(mine)
        }
    }
}

fn unknown_owner(session: &Value, source: &Option<Value>) -> bool {
    let read = || -> R<bool> {
        match source {
            None => Ok(!session.is_null() && truthy(&get(session, "geometry_source_id")?)),
            Some(_) => generic(source),
        }
    };
    read().unwrap_or(true)
}

/// Port of `unknown_owner_data`.
pub fn unknown_owner_data(session: Value, source: Option<Value>) -> Result<bool, String> {
    Ok(unknown_owner(&session, &source))
}

fn applies(session: &Value, source: &Option<Value>, choice: &Value, settled: &Value) -> R<bool> {
    if !(solid_path(session, choice)? || cfd_path(session, source)?)
        || handed_off(session, settled)?
    {
        return Ok(false);
    }
    let gate = get(session, "intake_gate")?;
    let approval = if truthy(&gate) {
        get(&gate, "approval")?
    } else {
        Value::Null
    };
    if !truthy(&approval) {
        return Ok(false);
    }
    Ok(truthy(&get(&approval, "payload")?) && !truthy(&get(&approval, "part_reopened")?))
}

/// Port of `applies_data`.
pub fn applies_data(
    session: Value,
    source: Option<Value>,
    choice: Value,
    settled: Value,
) -> Result<bool, String> {
    applies(&session, &source, &choice, &settled).map_err(answer_err)
}

fn handed_off(session: &Value, settled: &Value) -> R<bool> {
    if route_read(session)?.0 != OPUS_NOT {
        return Ok(false);
    }
    let (mesh_as, settled) = unpack2(settled)?;
    Ok(!(truthy(&settled) && equal(&mesh_as, &json!(MESH_SOLID))))
}

/// Port of `handed_off_data`.
pub fn handed_off_data(session: Value, settled: Value) -> Result<bool, String> {
    handed_off(&session, &settled).map_err(answer_err)
}

fn solid_path(session: &Value, choice: &Value) -> R<bool> {
    if session.is_null() || !truthy(&get(session, "id")?) {
        return Ok(false);
    }
    let (purpose, dimensionality) = route_state(session)?;
    listed(&get(session, "intake_patches")?)?;
    Ok(fea_applies(&purpose, &dimensionality)? && stage_says(choice))
}

/// Port of `solid_path_data`.
pub fn solid_path_data(session: Value, choice: Value) -> Result<bool, String> {
    solid_path(&session, &choice).map_err(answer_err)
}

fn cfd_path(session: &Value, source: &Option<Value>) -> R<bool> {
    if session.is_null() || !truthy(&get(session, "id")?) {
        return Ok(false);
    }
    let (purpose, dimensionality) = route_state(session)?;
    let applies = cfd_applies(&purpose, &dimensionality)?;
    Ok(applies && engineer_upload(&reference(source)?)?)
}

/// Port of `cfd_path_data`.
pub fn cfd_path_data(session: Value, source: Option<Value>) -> Result<bool, String> {
    cfd_path(&session, &source).map_err(answer_err)
}

/// Port of `flow_through_data`: the flow goes through the part - as it is set, else as the session's last plan was
/// (`cfd_engineer.internal_flow` of its purpose alone). Never raises.
pub fn flow_through_data(session: Value) -> Result<bool, String> {
    if session.is_null() {
        return Ok(false);
    }
    let through = || -> R<bool> {
        let (_, reading) = route_read(&session)?;
        let route = field(&reading, "route")?;
        if !route.is_empty() {
            return Ok(route == ROUTE_FLOW && field(&reading, "topology")? == "internal");
        }
        Ok(stripped(&get(&session, "purpose")?)? == "internal_cfd")
    };
    Ok(through().unwrap_or(false))
}

/// Port of `purpose_of_data`.
pub fn purpose_of_data(
    session: Value,
    source: Option<Value>,
    choice: Value,
    settled: Value,
) -> Result<String, String> {
    let early = early_route(&session, &source, &choice, &settled).unwrap_or(None);
    let cfd = match early {
        Some(early) => early == EARLY_CFD,
        None => cfd_path(&session, &source).map_err(answer_err)?,
    };
    Ok(if cfd { EARLY_CFD } else { EARLY_FEA }.to_owned())
}

fn generic(source: &Option<Value>) -> R<bool> {
    let (hint, name) = reference(source)?.unwrap_or_default();
    generic_check(text(&hint)?, text(&name)?)
}

/// Port of `generic_upload`.
pub fn generic_upload(source: Option<Value>) -> Result<bool, String> {
    generic(&source).map_err(answer_err)
}

fn stage_says(choice: &Value) -> bool {
    !among(choice, &SHELL_KINDS)
}

/// Port of `stage_says_solid`.
pub fn stage_says_solid(choice: Value) -> Result<bool, String> {
    Ok(stage_says(&choice))
}

fn early_route(
    session: &Value,
    source: &Option<Value>,
    choice: &Value,
    settled: &Value,
) -> R<Option<&'static str>> {
    if session.is_null() || !truthy(&get(session, "id")?) || truthy(&get(session, "job_id")?) {
        return Ok(None);
    }
    if source.is_none() || !generic(source)? || applies(session, source, choice, settled)? {
        return Ok(None);
    }
    let (kind, reading) = route_read(session)?;
    let route = field(&reading, "route")?;
    if kind == OPUS_NOT {
        return Ok(None);
    }
    if route.is_empty() && !text(&get(session, "purpose")?)?.is_empty() {
        if cfd_path(session, source)? {
            return Ok(Some(EARLY_CFD));
        }
        return Ok(solid_path(session, choice)?.then_some(EARLY_FEA));
    }
    if kind == OPUS_FEA {
        return Ok(stage_says(choice).then_some(EARLY_FEA));
    }
    if route == ROUTE_FLOW && !engineer_upload(&reference(source)?)? {
        return Ok(None);
    }
    Ok(Some(if kind == OPUS_CFD {
        EARLY_CFD
    } else {
        EARLY_UNSAID
    }))
}

/// Port of `early_route_data`.
pub fn early_route_data(
    session: Value,
    source: Option<Value>,
    choice: Value,
    settled: Value,
) -> Result<Option<String>, String> {
    let got = early_route(&session, &source, &choice, &settled).map_err(answer_err)?;
    Ok(got.map(str::to_owned))
}

// ------------------------------------------------------------------------------------------ what the card lacks

/// `key in facts`.
fn holds(facts: &Value, key: &str) -> R<bool> {
    if let Some(items) = items_of(facts) {
        return Ok(items.iter().any(|(k, _)| k.as_str() == Some(key)));
    }
    if let Some(points) = lone(facts) {
        let chars: String = points
            .iter()
            .map(|p| char::from_u32(*p).unwrap_or('\u{fffd}'))
            .collect();
        return Ok(chars.contains(key));
    }
    match facts {
        Value::String(s) => Ok(s.contains(key)),
        _ if ty(facts) == "bytes" => {
            Err("TypeError: a bytes-like object is required, not 'str'".into())
        }
        Value::Null | Value::Bool(_) | Value::Number(_) => Err(format!(
            "TypeError: argument of type '{}' is not iterable",
            ty(facts)
        )),
        _ => Ok(iterate(facts)
            .map_err(|_| {
                format!(
                    "TypeError: argument of type '{}' is not iterable",
                    ty(facts)
                )
            })?
            .iter()
            .any(|x| equal(x, &json!(key)))),
    }
}

/// `v[key]` for a str key.
fn item(v: &Value, key: &str) -> R<Value> {
    if let Some(items) = items_of(v) {
        return items
            .into_iter()
            .find(|(k, _)| k.as_str() == Some(key))
            .map(|(_, x)| x)
            .ok_or_else(|| format!("KeyError: '{key}'"));
    }
    Err(match ty(v) {
        "str" => "TypeError: string indices must be integers, not 'str'".into(),
        kind @ ("list" | "tuple") => {
            format!("TypeError: {kind} indices must be integers or slices, not str")
        }
        "bytes" => "TypeError: byte indices must be integers or slices, not str".into(),
        kind => format!("TypeError: '{kind}' object is not subscriptable"),
    })
}

/// The next fact or the answer: `Ok(Err(name))` asks for a fact not read yet.
fn fact(facts: &Value, key: &'static str) -> R<Result<Value, &'static str>> {
    if holds(facts, key)? {
        Ok(Ok(item(facts, key)?))
    } else {
        Ok(Err(key))
    }
}

fn say(text: &str) -> R<Value> {
    Ok(json!({ "say": text }))
}

/// `a > x` for a float `x`: a number exactly by value (a bool is one), Python's TypeError for anything else.
fn greater(a: &Value, x: f64) -> R<bool> {
    match ty(a) {
        "float" => Ok(number(a)? > x),
        "int" | "bool" if x.is_nan() => Ok(false),
        "int" | "bool" if x.is_infinite() => Ok(x < 0.0),
        // (an int is above a float when it is above the float's floor)
        "int" | "bool" => Ok(py_int(a)? > py_int(&json!(x.floor()))?),
        kind => Err(format!(
            "TypeError: '>' not supported between instances of '{kind}' and 'float'"
        )),
    }
}

fn decide(row: &Option<Value>, facts: &Value) -> R<Value> {
    macro_rules! read {
        ($key:literal) => {
            match fact(facts, $key)? {
                Ok(v) => v,
                Err(name) => return Ok(json!({ "read": name })),
            }
        };
    }
    let Some(row) = row.as_ref().filter(|r| !r.is_null()) else {
        return say("");
    };
    if equal(&get(row, "state")?, &json!(APPROVED)) {
        return say("");
    }
    let kind = get(row, "kind")?;
    let opus = read!("opus");
    if truthy(&opus) {
        if truthy(&read!("answering")) {
            return say(OPUS_ANSWERING);
        }
        let missed = read!("missed");
        let at = get(row, "at")?;
        let at = if truthy(&at) {
            number(&unlone(at)?)?
        } else {
            0.0
        };
        if greater(&missed, at)? {
            return say(OPUS_MISSED);
        }
    }
    if among(&kind, &["plan", "study", "family"]) {
        let reading = read!("reading");
        if !reading.is_null() && equal(&item(&reading, "state")?, &json!("running")) {
            return say(READING_FIRST);
        }
        let lacks = read!("lacks");
        if truthy(&lacks) {
            return Ok(json!({ "say": lacks }));
        }
    }
    if !among(&kind, &["plan", "change"]) {
        return say("");
    }
    if truthy(&read!("run")) {
        return say(RUN_GOING);
    }
    let going = read!("study");
    if truthy(&going) {
        let name = py_str(&unlone(going)?)?;
        return say(&STUDY_GOING.replace("{name}", &name));
    }
    if equal(&kind, &json!("plan")) && truthy(&read!("unit")) {
        return say(if truthy(&opus) {
            UNIT_TO_OPUS
        } else {
            UNIT_FIRST
        });
    }
    say("")
}

/// Port of `missing_of`: `{"say": text}` once decided, `{"read": fact}` for the next fact it needs.
pub fn missing_of(row: Option<Value>, facts: Value) -> Result<Value, String> {
    answer(decide(&row, &facts))
}

/// An error for the bindings, a lone surrogate in it as Python's own.
fn answer_err(e: String) -> String {
    turn_rs::port::carry::out_err(e)
}

#[cfg(test)]
mod tests {
    use super::*;

    fn session(messages: Value, purpose: &str) -> Value {
        json!({"id": "s1", "job_id": null, "purpose": purpose, "dimensionality": "3D", "messages": messages,
               "intake_gate": null, "intake_patches": null, "geometry_source_id": "g1"})
    }

    #[test]
    fn a_step_upload_with_fea_set_is_opuss_early() {
        let messages = json!([{"role": "user", "content": "stress it", "analysis_set": "fea"}]);
        let step = Some(json!({"suffix_hint": ".step", "original_filename": "a.step"}));
        let got = early_route_data(
            session(messages, ""),
            step,
            json!("solid"),
            json!(["solid", false]),
        );
        assert_eq!(got, Ok(Some(EARLY_FEA.to_owned())));
    }

    #[test]
    fn an_ecxml_model_is_not_the_engineers() {
        let ecxml = Some(json!({"suffix_hint": ".ecxml", "original_filename": "b.ecxml"}));
        assert_eq!(engineer_upload(&reference(&ecxml).unwrap()), Ok(false));
        assert_eq!(generic_upload(ecxml), Ok(false));
        let stl = Some(json!({"suffix_hint": "", "original_filename": "duct.stl"}));
        assert_eq!(engineer_upload(&reference(&stl).unwrap()), Ok(true));
    }

    #[test]
    fn unpacking_says_what_python_says() {
        assert_eq!(
            unpack2(&json!(null)),
            Err("TypeError: cannot unpack non-iterable NoneType object".to_owned())
        );
        assert!(unpack2(&json!("ab")).is_ok());
        assert_eq!(
            unpack2(&json!([1, 2, 3])),
            Err("ValueError: too many values to unpack (expected 2)".to_owned())
        );
    }

    #[test]
    fn the_card_asks_for_its_facts_in_order() {
        let row = Some(json!({"state": "waiting", "kind": "plan"}));
        assert_eq!(
            missing_of(row.clone(), json!({})),
            Ok(json!({"read": "opus"}))
        );
        let facts =
            json!({"opus": false, "reading": null, "lacks": "", "run": false, "study": "S"});
        let said = missing_of(row, facts).unwrap();
        assert_eq!(said["say"], json!(STUDY_GOING.replace("{name}", "S")));
    }

    #[test]
    fn path_suffixes_are_pathlibs() {
        assert_eq!(path_suffix("dir/part.step/"), ".step");
        assert_eq!(path_suffix(".step"), "");
        assert_eq!(path_suffix("part.step."), "");
        assert_eq!(path_suffix("a.b/c"), "");
    }
}
