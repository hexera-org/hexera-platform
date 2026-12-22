//! The Rust port of `src/meshpipeline/application/confirmation_records.py`: the stored confirmation as values - what a
//! confirm records and fills in, what the run reads back of a stored one (the check's lines, the air region, the
//! repair choice, which way is up, a typed reference length, the openings), and one re-read without sizes.

#![forbid(unsafe_code)]

use confirmation_openings_rs::port::py::{
    R, dict_of, fv, list, py_len, round_to, show, str_or, strip, subscript,
};
use confirmation_openings_rs::port::{OPENING_DEFAULTS, RECORD_ONLY, body_of, patches_from};
use display_names_rs::port::lower;
use serde_json::{Value, json};
use turn_rs::port::carry::{answer, call, out_err, unlone};
use turn_rs::port::dicts::{dict_value, items_of, py_type};
use turn_rs::port::{at, at_or, equal, is_mapping, items, number};
use vocabulary_rs::port::truthy;

const CHECK_MARK: &str = "The check told the user:";
const UP_AXES: [&str; 6] = ["+z", "-z", "+y", "-y", "+x", "-x"];
const BODY_LENGTHS: [&str; 3] = ["seed_point_mm", "size_mm", "reference_length_mm"];

/// `CHECK_RE.search(text)`'s group: the mark, then one or more ` "<no quote>"`, then a full stop.
fn check_group(text: &str) -> Option<&str> {
    let mut from = 0;
    while let Some(i) = text[from..].find(CHECK_MARK) {
        let start = from + i + CHECK_MARK.len();
        let (mut end, mut reps) = (start, 0);
        while let Some(rest) = text[end..].strip_prefix(" \"") {
            let Some(close) = rest.find('"').filter(|c| *c > 0) else {
                break;
            };
            end += 2 + close + 1;
            reps += 1;
        }
        if reps > 0 && text[end..].starts_with('.') {
            return Some(&text[start..end]);
        }
        from += i + 1;
    }
    None
}

/// `re.findall(r"\"([^\"]+)\"", text)`.
fn quoted(text: &str) -> Vec<String> {
    let mut out = Vec::new();
    let mut rest = text;
    while let Some(open) = rest.find('"') {
        let after = &rest[open + 1..];
        match after.find('"') {
            Some(0) => rest = after,
            Some(close) => {
                out.push(after[..close].to_owned());
                rest = &after[close + 1..];
            }
            None => break,
        }
    }
    out
}

/// Port of `check_said_lines`.
fn check_lines(record: &Value) -> R<Vec<String>> {
    let said = if is_mapping(record) {
        str_or(&at_or(record, "check_said")?)?
    } else {
        String::new()
    };
    Ok(check_group(&said).map(quoted).unwrap_or_default())
}

/// Port of `air_region_said`.
fn air_said(record: &Value) -> R<Option<bool>> {
    let said = if is_mapping(record) {
        at(record, "air_region")?
    } else {
        Value::Null
    };
    if !said.is_null() {
        return Ok(Some(truthy(&said)));
    }
    if is_mapping(record) {
        let flow = at(record, "flow")?;
        if !flow.is_null() && flow != "external" {
            return Ok(Some(false));
        }
    }
    Ok(None)
}

/// Port of `air_region_found`.
fn air_found(scout: &Value) -> R<bool> {
    if !is_mapping(scout) {
        return Ok(false);
    }
    let facts = at_or(scout, "facts")?;
    let air = at_or(&facts, "air_region")?;
    Ok(is_mapping(&air) && truthy(&at(&air, "found")?))
}

/// Port of `repair_goal_of`.
fn repair_goal(record: &Value) -> R<Value> {
    if !is_mapping(record) {
        return Ok(json!({}));
    }
    let goal = at(record, "repair_goal")?;
    let bypass = at(record, "repair_auto_accept")? == Value::Bool(true);
    let goal = ["meshing", "standalone", "off"]
        .into_iter()
        .find(|g| goal == *g);
    if goal.is_none() && !bypass {
        return Ok(json!({}));
    }
    let mut out = json!({"goal": goal.unwrap_or("meshing")});
    if bypass && goal != Some("off") {
        out["auto_accept_repairs"] = json!(true);
    }
    Ok(out)
}

/// Port of `up_axis_of`.
fn up_axis(record: &Value) -> R<String> {
    let up = if is_mapping(record) {
        lower(strip(&str_or(&at_or(record, "up_axis")?)?))
    } else {
        String::new()
    };
    Ok(if UP_AXES.contains(&up.as_str()) {
        up
    } else {
        String::new()
    })
}

/// Port of `opening_names_of`.
fn opening_names(record: &Value) -> R<Value> {
    let mut out = Vec::new();
    for o in items(&at(record, "openings")?)? {
        if is_mapping(&o) && truthy(&at(&o, "name")?) && at(&o, "role")? != "not_an_opening" {
            out.push(json!(show(&at(&o, "name")?)?));
        }
    }
    Ok(json!({ "$tuple": out }))
}

/// Port of `port_locations_of`.
fn port_locations(record: &Value) -> R<Vec<Value>> {
    let mut out = Vec::new();
    for o in items(&at(record, "openings")?)? {
        let c = if is_mapping(&o) {
            at(&o, "centroid_mm")?
        } else {
            Value::Null
        };
        let role = at(&o, "role")?;
        if !(role == "inlet" || role == "outlet")
            || !truthy(&at(&o, "name")?)
            || !matches!(py_type(&c), "list" | "tuple")
            || py_len(&c)? != 3
        {
            continue;
        }
        let mut finite = true;
        for v in list(&c)? {
            if !(matches!(py_type(&v), "int" | "float" | "bool") && number(&v)?.is_finite()) {
                finite = false;
                break;
            }
        }
        if !finite {
            continue;
        }
        let near = list(&c)?
            .iter()
            .map(|v| Ok(fv(round_to(number(v)?, 3) + 0.0)))
            .collect::<R<Vec<_>>>()?;
        out.push(json!({
            "name": show(&subscript(&o, "name")?)?,
            "type": show(&subscript(&o, "role")?)?,
            "near_mm": near,
        }));
    }
    Ok(out)
}

/// `d[key] = v` on a dict's pairs, the key keeping its place.
fn set(pairs: &mut Vec<(Value, Value)>, key: &str, v: Value) {
    match pairs.iter_mut().find(|(k, _)| k == key) {
        Some(slot) => slot.1 = v,
        None => pairs.push((json!(key), v)),
    }
}

/// `record.items()`, Python's AttributeError for what is no dict.
fn pairs_of(record: &Value) -> R<Vec<(Value, Value)>> {
    items_of(record).ok_or_else(|| {
        format!(
            "AttributeError: '{}' object has no attribute 'items'",
            py_type(record)
        )
    })
}

fn named(k: &Value, names: &[&str]) -> bool {
    k.as_str().is_some_and(|k| names.contains(&k))
}

/// Port of `sizeless_record`.
fn sizeless(record: &Value, scale: &Value, unit: Value) -> R<Value> {
    let mut plain: Vec<(Value, Value)> = pairs_of(record)?
        .into_iter()
        .filter(|(k, _)| !named(k, &RECORD_ONLY) && !named(k, &BODY_LENGTHS))
        .collect();
    let held = plain
        .iter()
        .find(|(k, _)| k == "openings")
        .map_or(Value::Null, |(_, x)| x.clone());
    let mut openings = Vec::new();
    for o in items(&held)? {
        let kept = dict_of(&o)?
            .into_iter()
            .filter(|(k, _)| !named(k, &OPENING_DEFAULTS));
        openings.push(dict_value(kept.collect()));
    }
    set(&mut plain, "openings", Value::Array(openings));
    set(&mut plain, "scale_to_m", fv(number(scale)?));
    set(&mut plain, "unit", unit);
    let body = body_of(&dict_value(plain.clone()))?;
    let message = confirmation_words_rs::port::message(&body)?
        + concat!(
            " The sizes confirmed on the picture could not be carried over to the new unit: ask ",
            "the user for each opening's size and the reference length, in that unit."
        );
    let mut out = Vec::new();
    let all = pairs_of(record)?;
    for key in ["confirmed_at", "owner_id"] {
        if let Some((_, x)) = all.iter().find(|(k, _)| k == key) {
            out.push((json!(key), x.clone()));
        }
    }
    out.extend(plain);
    out.push((json!("message"), json!(message)));
    out.push((json!("patches"), Value::Array(patches_from(&body)?)));
    out.push((json!("reread"), json!({"sizes_dropped": true})));
    Ok(dict_value(out))
}

/// Port of `confirmed_record`.
fn record_of(head: [(&str, Value); 4], body: &Value, scale: &Value, source: &Value) -> R<Value> {
    let mut out: Vec<(Value, Value)> = head.into_iter().map(|(k, x)| (json!(k), x)).collect();
    let more = items_of(body)
        .ok_or_else(|| format!("TypeError: '{}' object is not a mapping", py_type(body)))?;
    for (k, x) in more {
        match out
            .iter_mut()
            .find(|(have, _)| equal(have, &k) && have.is_string() == k.is_string())
        {
            Some(slot) => slot.1 = x,
            None => out.push((k, x)),
        }
    }
    set(&mut out, "scale_to_m", fv(number(scale)?));
    set(&mut out, "source_id", json!(str_or(source)?));
    Ok(dict_value(out))
}

/// Port of `thermal_fields`.
fn thermal(part: &Value, size: &Value, scale: &Value, stored: &Value) -> R<Value> {
    let held = at(stored, "proposal")?;
    let proposed = if truthy(&held) { held } else { json!({}) };
    let part = if truthy(part) {
        part.clone()
    } else {
        let all = str_or(&at(&proposed, "part")?)?;
        json!(all.chars().take(80).collect::<String>())
    };
    let or = |v: &Value, key: &str| -> R<Value> {
        if truthy(v) {
            Ok(v.clone())
        } else {
            at(&proposed, key)
        }
    };
    let size = or(size, "size_mm")?;
    let scale = or(scale, "scale_to_m")?;
    Ok(
        json!({"input_kind": "solid-assembly", "flow": "internal", "part": part, "size_mm": size,
              "scale_to_m": scale}),
    )
}

/// Port of `source_regions`.
fn regions(facts: &Value) -> R<Vec<String>> {
    let mut out = Vec::new();
    for n in items(&at(facts, "source_regions")?)? {
        let s = show(&n)?;
        if !strip(&s).is_empty() {
            out.push(s);
        }
    }
    Ok(out)
}

/// Port of `parts_apart`.
fn apart(asm: &Value) -> R<bool> {
    Ok(truthy(asm)
        && truthy(&at(asm, "measured")?)
        && truthy(&at(asm, "parts")?)
        && !truthy(&at(asm, "interfaces")?))
}

/// Port of `unit_corrected`.
fn corrected(interpretation: &Value, unit: Value) -> R<Value> {
    let current = if truthy(interpretation) {
        json!(show(&at(interpretation, "unit")?)?)
    } else {
        Value::Null
    };
    Ok(if truthy(&unit) && !equal(&unit, &current) {
        unit
    } else {
        Value::Null
    })
}

/// Port of `unit_in_force`.
fn in_force(corrected: Value, interpretation: &Value) -> R<Value> {
    if truthy(&corrected) {
        return Ok(corrected);
    }
    Ok(if truthy(interpretation) {
        json!(show(&subscript(interpretation, "unit")?)?)
    } else {
        Value::Null
    })
}

fn opt(v: Option<Value>) -> R<Value> {
    unlone(v.unwrap_or(Value::Null))
}

fn strings(got: R<Vec<String>>) -> Result<Value, String> {
    answer(got.map(|v| json!(v)))
}

/// Port of `check_said_lines` (`src/meshpipeline/application/confirmation_records.py:21`).
pub fn check_said_lines(record: serde_json::Value) -> Result<serde_json::Value, String> {
    let _call = call();
    strings(unlone(record).and_then(|r| check_lines(&r)))
}

/// `f(v)` for the bindings: lone surrogates carried in, Python's error out.
fn go<T>(v: Value, f: impl Fn(&Value) -> R<T>) -> Result<T, String> {
    unlone(v).and_then(|v| f(&v)).map_err(out_err)
}

/// Port of `air_region_said` (`src/meshpipeline/application/confirmation_records.py:29`).
pub fn air_region_said(record: serde_json::Value) -> Result<Option<bool>, String> {
    go(record, air_said)
}

/// Port of `air_region_found` (`src/meshpipeline/application/confirmation_records.py:41`).
pub fn air_region_found(scout: serde_json::Value) -> Result<bool, String> {
    go(scout, air_found)
}

/// Port of `repair_goal_of` (`src/meshpipeline/application/confirmation_records.py:47`).
pub fn repair_goal_of(record: serde_json::Value) -> Result<serde_json::Value, String> {
    answer(unlone(record).and_then(|r| repair_goal(&r)))
}

/// Port of `up_axis_of` (`src/meshpipeline/application/confirmation_records.py:64`).
pub fn up_axis_of(record: serde_json::Value) -> Result<String, String> {
    go(record, up_axis)
}

/// Port of `reference_length_typed_of` (`src/meshpipeline/application/confirmation_records.py:72`).
pub fn reference_length_typed_of(record: serde_json::Value) -> Result<Option<bool>, String> {
    go(record, |r| {
        let yes = is_mapping(r) && at(r, "reference_length_typed")? == Value::Bool(true);
        Ok(yes.then_some(true))
    })
}

/// Port of `opening_names_of` (`src/meshpipeline/application/confirmation_records.py:79`).
pub fn opening_names_of(record: serde_json::Value) -> Result<serde_json::Value, String> {
    answer(unlone(record).and_then(|r| opening_names(&r)))
}

/// Port of `port_locations_of` (`src/meshpipeline/application/confirmation_records.py:86`).
pub fn port_locations_of(record: serde_json::Value) -> Result<serde_json::Value, String> {
    answer(
        unlone(record)
            .and_then(|r| port_locations(&r))
            .map(Value::Array),
    )
}

/// Port of `sizeless_record` (`src/meshpipeline/application/confirmation_records.py:102`).
pub fn sizeless_record(
    record: serde_json::Value,
    scale_to_metres: serde_json::Value,
    unit: serde_json::Value,
) -> Result<serde_json::Value, String> {
    let scale = unlone(scale_to_metres);
    answer((|| sizeless(&unlone(record)?, &scale?, unlone(unit)?))())
}

/// Port of `confirmed_record` (`src/meshpipeline/application/confirmation_records.py:121`).
pub fn confirmed_record(
    confirmed_at: serde_json::Value,
    owner_id: serde_json::Value,
    message: serde_json::Value,
    patches: serde_json::Value,
    body: serde_json::Value,
    scale: serde_json::Value,
    source_id: serde_json::Value,
) -> Result<serde_json::Value, String> {
    answer((|| {
        let head = [
            ("confirmed_at", unlone(confirmed_at)?),
            ("owner_id", unlone(owner_id)?),
            ("message", unlone(message)?),
            ("patches", unlone(patches)?),
        ];
        record_of(head, &unlone(body)?, &unlone(scale)?, &unlone(source_id)?)
    })())
}

/// Port of `thermal_fields` (`src/meshpipeline/application/confirmation_records.py:131`).
pub fn thermal_fields(
    part: serde_json::Value,
    size_mm: Option<serde_json::Value>,
    scale_to_m: Option<serde_json::Value>,
    stored_check: serde_json::Value,
) -> Result<serde_json::Value, String> {
    answer((|| {
        let (part, size, scale) = (unlone(part)?, opt(size_mm)?, opt(scale_to_m)?);
        thermal(&part, &size, &scale, &unlone(stored_check)?)
    })())
}

/// Port of `source_regions` (`src/meshpipeline/application/confirmation_records.py:143`).
pub fn source_regions(facts: serde_json::Value) -> Result<serde_json::Value, String> {
    let _call = call();
    strings(unlone(facts).and_then(|f| regions(&f)))
}

/// Port of `parts_apart` (`src/meshpipeline/application/confirmation_records.py:149`).
pub fn parts_apart(asm: Option<serde_json::Value>) -> Result<bool, String> {
    go(asm.unwrap_or_default(), apart)
}

/// Port of `unit_corrected` (`src/meshpipeline/application/confirmation_records.py:155`).
pub fn unit_corrected(
    interpretation: Option<serde_json::Value>,
    unit: Option<serde_json::Value>,
) -> Result<serde_json::Value, String> {
    answer((|| corrected(&opt(interpretation)?, opt(unit)?))())
}

/// Port of `unit_in_force` (`src/meshpipeline/application/confirmation_records.py:162`).
pub fn unit_in_force(
    corrected: Option<serde_json::Value>,
    interpretation: Option<serde_json::Value>,
) -> Result<serde_json::Value, String> {
    answer((|| in_force(opt(corrected)?, &opt(interpretation)?))())
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn nothing_carried_outlives_the_call() {
        let facts = json!({"source_regions": ["Board", "  ", {"$utf16": [70, 0xD83D]}]});
        let regions = source_regions(facts);
        assert_eq!(regions, Ok(json!(["Board", {"$codepoints": [70, 0xD83D]}])));
        assert!(!turn_rs::port::carry::carrying());
    }
}
