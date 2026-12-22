//! The Rust port of `src/meshpipeline/agents/intake/executor_engine.py`: the tool arguments as the engines read
//! them at the intake executor's boundary - the engine's own word for a parameter value, the declared patches
//! normalized for the purpose, and whether an engine can mesh a case at all (and what the model is told if not).

#![forbid(unsafe_code)]

use display_names_rs::port::{lower, py_space};
use ground_plane_rs::port::{iterate, type_name};
use serde_json::{Value, json};
use turn_rs::port::dicts::{dict_value, items_of};
use turn_rs::port::{at, equal, items, lone, number, py_int, py_str, text_at};
use unicode_general_category::get_general_category;
use vocabulary_rs::port::{to_display, truthy};

/// The tool arguments that name the engine a payload is for (the preview and the submission).
const PAYLOAD_ENGINE_ARGS: [&str; 2] = ["selected_engine", "mesh_engine"];
/// `_PARAM_WORDS`: words a model writes for an engine parameter's declared values, folded (split on the spaces).
const PARAM_WORDS: [(&str, &str); 6] = [
    ("1", "first firstorder 1st linear tet4 c3d4"),
    ("2", "second secondorder 2nd quadratic tet10 c3d10"),
    ("on", "yes true enabled enable"),
    ("off", "no false none disabled disable"),
    ("internal", "internalflow internalcfd through"),
    ("external", "externalflow externalcfd around"),
];
/// What a bool reads as.
const BOOL_WORDS: [[&str; 3]; 2] = [["off", "no", "false"], ["on", "yes", "true"]];
/// `engines/ground_plane.GROUND_PATCH`: the one name `ground_rule` gives the ground.
const GROUND_PATCH: &str = "ground";
/// `vocabulary.ENGINE`, `INPUT_KIND`, `PURPOSE`.
const ENGINE: &str = "mesh_engine";
/// A lone surrogate U+D800+k travels inside the port as U+10F800+k, which a Rust str can hold.
const CARRIED: u32 = 0x10F800;
const SHIFT: u32 = CARRIED - 0xD800;

// ------------------------------------------------------------------------------------------------
// Python's values

fn carry(p: u32) -> Option<char> {
    char::from_u32(if (0xD800..0xE000).contains(&p) {
        p + SHIFT
    } else {
        p
    })
}

/// A str as the port carries it; one holding the carried range itself is refused (the two could not be told apart).
fn own(s: String) -> Result<String, String> {
    match s.chars().any(|c| u32::from(c) >= CARRIED) {
        true => Err("ValueError: a str holding U+10F800..U+10FFFF is not read by this port".into()),
        false => Ok(s),
    }
}

/// A value from the bindings with every str holding a lone surrogate carried.
fn carried(v: Value) -> Result<Value, String> {
    if let Some(points) = lone(&v) {
        return Ok(Value::String(
            points.into_iter().filter_map(carry).collect(),
        ));
    }
    let pair = |(k, x): (String, Value)| -> Result<_, String> { Ok((own(k)?, carried(x)?)) };
    Ok(match v {
        Value::String(s) => Value::String(own(s)?),
        Value::Array(a) => Value::Array(a.into_iter().map(carried).collect::<Result<_, _>>()?),
        Value::Object(m) => Value::Object(m.into_iter().map(pair).collect::<Result<_, String>>()?),
        other => other,
    })
}

/// A value for the bindings: every carried lone surrogate back as Python's own (`$codepoints`).
fn back(v: Value) -> Value {
    let point = |c: char| u32::from(c) - if u32::from(c) >= CARRIED { SHIFT } else { 0 };
    let held = |s: &str| s.chars().any(|c| u32::from(c) >= CARRIED);
    let keyed = |p: &Vec<(Value, Value)>| p.iter().any(|(k, _)| k.as_str().is_some_and(held));
    match v {
        Value::String(s) if held(&s) => {
            json!({ "$codepoints": s.chars().map(point).collect::<Vec<_>>() })
        }
        Value::Array(a) => Value::Array(a.into_iter().map(back).collect()),
        Value::Object(m) => match items_of(&Value::Object(m.clone())).filter(keyed) {
            Some(p) => {
                json!({ "$dict": p.into_iter().map(|(k, x)| [back(k), back(x)]).collect::<Vec<_>>() })
            }
            None => Value::Object(m.into_iter().map(|(k, x)| (k, back(x))).collect()),
        },
        other => other,
    }
}

/// `str.isalnum` for one character: a letter or a number (every L* category and every N* one, and only those).
fn alnum(c: char) -> bool {
    let category = format!("{:?}", get_general_category(c));
    category.ends_with("Letter") || category.ends_with("Number")
}

/// `case[i]`, with Python's errors.
fn index(case: &Value, i: usize) -> Result<Value, String> {
    let kind = type_name(case);
    if let Some(pairs) = items_of(case) {
        let key = |k: &Value| {
            matches!(type_name(k), "int" | "float" | "bool") && number(k) == Ok(i as f64)
        };
        let found = pairs.into_iter().find(|(k, _)| key(k));
        return found.map(|(_, v)| v).ok_or(format!("KeyError: {i}"));
    }
    let what = match kind {
        "str" => "string ",
        "bytes" => "",
        "list" | "tuple" => &format!("{kind} "),
        _ => return Err(format!("TypeError: '{kind}' object is not subscriptable")),
    };
    iterate(case)?
        .get(i)
        .cloned()
        .ok_or(format!("IndexError: {what}index out of range"))
}

/// `(v or "")` handed on where `.strip()` is called on it: None for nothing, Python's error for what is no str.
fn text(v: &Value) -> Result<Option<String>, String> {
    let kind = type_name(v);
    match v {
        _ if !truthy(v) => Ok(None),
        Value::String(s) => Ok(Some(s.clone())),
        _ => Err(format!(
            "AttributeError: '{kind}' object has no attribute 'strip'"
        )),
    }
}

/// `preview_admission(e, p, k, dimensionality="3D", geometry_form=f)`, and whether it says "impossible".
fn impossible(e: &Value, p: &Value, k: &Value, f: &Value) -> Result<(bool, Value), String> {
    let (e, p, k, d3, f) = (text(e)?, text(p)?, text(k)?, Some("3D".into()), text(f)?);
    let verdict = validation_rs::port::preview_admission(e, p, k, d3, None, None, None, f, None)?;
    Ok((verdict["verdict"] == "impossible", verdict))
}

// ------------------------------------------------------------------------------------------------
// the exports

/// Port of `cannot_mesh`: whether `engine` cannot mesh the case at all (the admission's impossible verdict).
pub fn cannot_mesh(engine: Value, case: Option<Value>, form: Value) -> Result<bool, String> {
    let (engine, form) = (carried(engine)?, carried(form)?);
    let case = carried(case.unwrap_or_default())?;
    if !truthy(&engine) || !truthy(&case) || !truthy(&index(&case, 0)?) {
        return Ok(false);
    }
    let (purpose, kind) = (index(&case, 0)?, index(&case, 1)?);
    Ok(impossible(&engine, &purpose, &kind, &form)?.0)
}

/// `purpose, kind = case`.
fn unpack(case: &Value) -> Result<[Value; 2], String> {
    let kind = type_name(case);
    let all = iterate(case)
        .map_err(|_| format!("TypeError: cannot unpack non-iterable {kind} object"))?;
    <[Value; 2]>::try_from(all).map_err(|p| match p.len() {
        n @ 0..2 => format!("ValueError: not enough values to unpack (expected 2, got {n})"),
        _ => "ValueError: too many values to unpack (expected 2)".into(),
    })
}

/// Port of `unable_note`: what the model is told when an engine the user did not name cannot mesh the case.
pub fn unable_note(
    eng: Value,
    engines: Value,
    case: Value,
    form: Value,
    declared_case: Value,
) -> Result<Value, String> {
    let (eng, engines, case, form) = (
        carried(eng)?,
        carried(engines)?,
        carried(case)?,
        carried(form)?,
    );
    let [purpose, kind] = unpack(&case)?;
    let (refused, verdict) = impossible(&eng, &purpose, &kind, &form)?;
    if !refused {
        return Ok(json!(""));
    }
    let mut names = Vec::new();
    for e in iterate(&engines)? {
        if !impossible(&e, &purpose, &kind, &form)?.0 {
            names.push(e);
        }
    }
    let shown = to_display(ENGINE.into(), eng)?;
    let note = if names.is_empty() {
        let reason = at(&verdict, "capability_reason")?;
        let ways = items(&at(&verdict, "what_would_pass")?)?.into_iter();
        let ways = ways
            .map(|w| py_str(&w))
            .collect::<Result<Vec<_>, _>>()?
            .join(" ");
        let reason = truthy(&reason).then(|| py_str(&reason)).transpose()?;
        let reason = reason.unwrap_or_else(|| format!("{shown} cannot mesh this."));
        format!(
            "Not proposed: {reason} No engine here can mesh what the user confirmed from the file they \
             uploaded, so do not propose any engine. Tell the user plainly, in one or two sentences, and \
             give them the way on: {ways}"
        )
    } else {
        let names = names.into_iter().map(|e| to_display(ENGINE.into(), e));
        let names = names.collect::<Result<Vec<_>, _>>()?.join(", ");
        let declared = items(&carried(declared_case)?)?;
        let same = type_name(&case) == "tuple" && declared.len() == 2;
        let same = same && equal(&declared[0], &purpose) && equal(&declared[1], &kind);
        let whose = ["asked for", "confirmed on the geometry stage"][usize::from(same)];
        let kind = to_display("input_kind".into(), kind)?;
        let purpose = to_display("purpose".into(), purpose)?;
        format!(
            "Not proposed: {shown} cannot mesh what the user {whose} ({kind}, {purpose}) from the file they \
             uploaded, and the user did not ask for it. Engines that can: {names}. Propose one of those \
             instead; never ask the user to change the geometry they confirmed to suit an engine they did \
             not choose."
        )
    };
    Ok(back(json!(note)))
}

/// `_fold`: lower case, letters and digits only.
fn fold(value: &Value) -> Result<String, String> {
    Ok(lower(&py_str(value)?)
        .chars()
        .filter(|c| alnum(*c))
        .collect())
}

/// `_param_value`: the engine's own word for a value, else the value (an integral float as an int).
fn param_value(value: &Value, allowed: &[&str]) -> Result<Value, String> {
    if let Value::Bool(b) = value {
        let words = BOOL_WORDS[usize::from(*b)];
        let found = allowed.iter().find(|a| words.contains(a));
        return Ok(found.map_or_else(|| value.clone(), |a| json!(a)));
    }
    let whole = |f: f64| f.is_finite() && f.fract() == 0.0;
    let value = match type_name(value) == "float" && number(value).is_ok_and(whole) {
        true => turn_rs::port::int(&py_int(value)?),
        false => value.clone(),
    };
    let folded = fold(&value)?;
    for a in allowed {
        let words = PARAM_WORDS
            .iter()
            .find(|(w, _)| w == a)
            .map_or("", |(_, w)| w);
        if folded == fold(&json!(a))? || words.split_whitespace().any(|w| w == folded) {
            return Ok(json!(a));
        }
    }
    Ok(value)
}

/// Port of `engine_param_words`: the engine's own word for a parameter value the model wrote another way.
pub fn engine_param_words(given: Value) -> Result<Value, String> {
    let args = carried(given.clone())?;
    let params = if is_dict(&args) {
        at(&args, "engine_params")?
    } else {
        Value::Null
    };
    let (Some(mut pairs), Some(params)) = (items_of(&args), items_of(&params)) else {
        return Ok(given);
    };
    let mut eng = String::new();
    for name in PAYLOAD_ENGINE_ARGS {
        if eng.is_empty() {
            eng = lower(text_at(&args, name)?.trim_matches(py_space));
        }
    }
    if !registry_rs::port::engine_names()?.contains(&eng) {
        return Ok(given);
    }
    let specs = admission_rules_rs::port::spec(&eng)?.params;
    let (mut changed, mut fixed) = (false, Vec::new());
    for (k, v) in params {
        let new = match specs.iter().find(|p| k.as_str() == Some(p.0)) {
            Some(p) => param_value(&v, p.2)?,
            None => v.clone(),
        };
        changed |= new.is_string() && new.as_str() != v.as_str();
        fixed.push((k, new));
    }
    if !changed {
        return Ok(given);
    }
    if let Some(slot) = pairs
        .iter_mut()
        .find(|(k, _)| k.as_str() == Some("engine_params"))
    {
        slot.1 = dict_value(fixed);
    }
    Ok(back(dict_value(pairs)))
}

fn is_dict(v: &Value) -> bool {
    items_of(v).is_some()
}

/// Port of `normalize_declared_patches_data`: the declared patches as every later layer reads them, for the purpose.
pub fn normalize_declared_patches_data(args: Value) -> Result<Value, String> {
    let args = carried(args)?;
    let purpose = text_at(&args, "purpose")?.trim_matches(py_space).to_owned();
    let row = admission_rules_rs::port::purpose_row(&purpose);
    let patches = at(&args, "patches")?;
    let allowed = row.map(|p| json!({ "$tuple": p.4 }));
    let external = row.is_some() && purposes_rs::port::topology_of(purpose)? == "external";
    let ground = external.then(|| GROUND_PATCH.to_owned());
    patch_names_rs::port::normalize_declaration_data(patches, allowed, ground).map(back)
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn a_model_word_becomes_the_engine_word() {
        assert_eq!(param_value(&json!("Tet10"), &["1", "2"]), Ok(json!("2")));
        assert_eq!(param_value(&json!(2.0), &["1", "3"]), Ok(json!(2)));
        assert_eq!(index(&json!({"a": 1}), 0), Err("KeyError: 0".into()));
        let lone = json!({"$utf16": [104, 55357]});
        assert_eq!(
            carried(lone).map(back),
            Ok(json!({"$codepoints": [104, 55357]}))
        );
    }
}
