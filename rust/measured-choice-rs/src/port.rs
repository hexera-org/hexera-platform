//! The Rust port of `src/meshpipeline/agents/intake/choice_facts.py`: the plain-data inputs of the intake's measured
//! recommendation - the part check's first-pick facts, the engines that can take the file, the upload's own format
//! and the engines that read it themselves.

#![forbid(unsafe_code)]

use admission_rules_rs::port::spec;
use display_names_rs::port::lower;
use num_bigint::BigInt;
use serde_json::{Value, json};
use turn_rs::port::dicts::{iterate, marker, py_type};
use turn_rs::port::{at, is_mapping, lone, py_int};
use validation_rs::port::preview_admission;
use vocabulary_rs::port::{str_or_empty, truthy};

/// The original's module, as its TypeError names the function.
const MODULE: &str = "meshpipeline.agents.intake.choice_facts";

/// `str.strip`'s whitespace.
fn space(c: char) -> bool {
    c.is_whitespace() || ('\u{1C}'..='\u{1F}').contains(&c)
}

/// `_n(v.get(key)) > 0`, `_n` being `int(v or 0)` with 0 where `int` raises a TypeError or ValueError.
fn some(v: &Value, key: &str) -> Result<bool, String> {
    let got = at(v, key)?;
    match py_int(&got) {
        Ok(n) => Ok(truthy(&got) && n > BigInt::from(0)),
        Err(e) if !truthy(&got) || e.starts_with("TypeError") || e.starts_with("ValueError") => {
            Ok(false)
        }
        Err(e) => Err(e),
    }
}

/// Port of `facts_from_check`: `{"closed": False}` when the part check counted faces in no solid, or open or branching
/// edges on a triangle file; `{}` with nothing to say.
pub fn facts_from_check(facts: Option<Value>) -> Result<Value, String> {
    let f = facts.filter(is_mapping).unwrap_or_else(|| json!({}));
    let mapping = |key| at(&f, key).map(|v| if is_mapping(&v) { v } else { json!({}) });
    let (loose, health) = (mapping("loose_faces")?, mapping("edge_health")?);
    let closed = some(&loose, "loose")? || some(&health, "loose_faces")?;
    let mesh = at(&f, "read_as")? == "mesh";
    let open = closed || mesh && (some(&health, "open")? || some(&health, "branching")?);
    Ok(if open {
        json!({ "closed": false })
    } else {
        json!({})
    })
}

/// `(v or "")` read as a str for `.strip()`: Python's AttributeError for any other value (a str holding half a
/// surrogate pair names nothing here: it is read as U+FFFD, which no name or key holds either).
fn name(v: &Value) -> Result<String, String> {
    match (truthy(v), v, lone(v)) {
        (false, ..) => Ok(String::new()),
        (_, Value::String(s), _) => Ok(s.clone()),
        (.., Some(_)) => Ok("\u{FFFD}".into()),
        _ => Err(format!(
            "AttributeError: '{}' object has no attribute 'strip'",
            py_type(v)
        )),
    }
}

/// Port of `able_engines`: the engines whose admission preview, at the case's dimensionality, is not "impossible".
pub fn able_engines(
    engines: Value,
    purpose: Value,
    input_kind: Value,
    form: Value,
    dimensionality: Option<Value>,
) -> Result<Vec<Value>, String> {
    let d = dimensionality.unwrap_or_default();
    let d = name(&d)
        .or_else(|_| str_or_empty(&d))?
        .trim_matches(space)
        .to_uppercase();
    let d = Some(if d == "2D" { d } else { "3D".into() });
    // `form or None`: a form that is no str is one no engine is designed for
    let g = truthy(&form)
        .then(|| name(&form).or_else(|_| str_or_empty(&form)))
        .transpose()?;
    let mut out = Vec::new();
    for e in ground_plane_rs::port::iterate(&engines)? {
        let (p, k) = (Some(name(&purpose)), Some(name(&input_kind)));
        let (n, p, k) = (name(&e)?, p.transpose()?, k.transpose()?);
        let v = preview_admission(Some(n), p, k, d.clone(), None, None, None, g.clone(), None)?;
        if at(&v, "verdict")? != "impossible" {
            out.push(e);
        }
    }
    Ok(out)
}

/// Port of `own_format_engines`: those of `engines` whose spec reads `source_format` itself (`fitness.reads_own_format`;
/// an engine the registry does not know, or a name that is no str, reads nothing).
pub fn own_format_engines(engines: Value, source_format: Value) -> Result<Vec<Value>, String> {
    let format = source_format.as_str().filter(|f| !f.is_empty());
    let reads = |e: &Value| {
        let found = name(e).ok().and_then(|n| spec(&n).ok());
        format.is_some_and(|f| found.is_some_and(|s| s.reads_formats.contains(&f)))
    };
    let all = ground_plane_rs::port::iterate(&engines)?;
    Ok(all.into_iter().filter(reads).collect())
}

/// `PurePosixPath(text).suffix` (Python 3.12): the name's final `.xxx`, "" when its only dot leads or ends it.
fn suffix(text: &str) -> &str {
    let name = text
        .split('/')
        .rfind(|p| !p.is_empty() && *p != ".")
        .unwrap_or("");
    match name.rfind('.') {
        Some(i) if i > 0 && i < name.len() - 1 => &name[i..],
        _ => "",
    }
}

/// `str(name or "")`; a path as `str(PurePosixPath(p))` gives it: a leading "//" kept, empty and "." parts dropped.
fn text_of(name: &Value) -> Result<String, String> {
    let Some(("$path", Value::String(p))) = marker(name) else {
        return str_or_empty(name);
    };
    let lead = p.len() - p.trim_start_matches('/').len();
    let parts: Vec<&str> = p
        .split('/')
        .filter(|x| !x.is_empty() && *x != ".")
        .collect();
    let out = ["", "/", "//"][lead.min(1) + usize::from(lead == 2)].to_owned() + &parts.join("/");
    Ok(if out.is_empty() { ".".into() } else { out })
}

/// Port of `source_format_of_names`: `source_format_of(*names)` - the format key of the first name that names one
/// (`format_for_suffix(...).key`), "" when none does; `names` unpacked as Python unpacks it.
pub fn source_format_of_names(names: Value) -> Result<String, String> {
    let all = iterate(&names).ok_or_else(|| {
        let kind = if marker(&names).is_some_and(|m| m.0 == "$path") {
            "PosixPath"
        } else {
            py_type(&names)
        };
        format!("TypeError: {MODULE}.source_format_of() argument after * must be an iterable, not {kind}")
    })?;
    let payload = intake_formats_rs::port::capability_payload()?;
    for name in &all {
        let held = text_of(name)?;
        let text = held.trim_matches(space);
        let dotted = text.starts_with('.') && !text.contains('/');
        let s = json!(lower(&lower(if dotted { text } else { suffix(text) })));
        let mut formats = payload["formats"].as_array().into_iter().flatten();
        let found = formats
            .find(|f| !text.is_empty() && f["suffixes"].as_array().is_some_and(|a| a.contains(&s)));
        if let Some(key) = found.and_then(|f| f["key"].as_str()) {
            return Ok(key.to_owned());
        }
    }
    Ok(String::new())
}
