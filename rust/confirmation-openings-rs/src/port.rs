//! The Rust port of `src/meshpipeline/application/confirmation_openings.py`: the confirmed openings as values - their
//! names kept apart, the reason the file gave for their roles, the patches the intake is declared, where each port is,
//! the holes and the leaks a stored confirmation closes, and a stored confirmation read as a body. The `*_data`
//! adapters take an opening or a confirmation as a dict of its fields; `py` holds Python's value rules the
//! confirmation crates share.

#![forbid(unsafe_code)]

pub mod py;

use num_bigint::BigInt;
use py::{
    Obj, R, dict_of, fields, fv, keywords, list, num_or_none, py_len, round_to, show, strip,
    subscript,
};
use serde_json::{Map, Value, json};
use turn_rs::port::carry::{answer, call, unlone};
use turn_rs::port::dicts::{dict_value, items_of, py_type};
use turn_rs::port::{at, at_or, equal, is_mapping, items, number, py_int};
use vocabulary_rs::port::truthy;

/// The one wall an internal flow's confirmation declares for every surface that is not an opening.
pub const BUILT_IN_WALL: &str = "wall";
const LEAK_RULE: &str = "INS-8";
/// `_RECORD_ONLY`: a stored confirmation's fields that are not the user's body.
pub const RECORD_ONLY: [&str; 5] = ["confirmed_at", "owner_id", "message", "patches", "reread"];
/// `_OPENING_DEFAULTS`' keys, which are `_OPENING_LENGTHS` too.
pub const OPENING_DEFAULTS: [&str; 6] = [
    "centroid_mm",
    "diameter_mm",
    "width_mm",
    "height_mm",
    "inner_diameter_mm",
    "flow_area_mm2",
];

/// `_BODY_DEFAULTS`.
fn body_defaults() -> Vec<(&'static str, Value)> {
    let none = ["seed_point_mm", "size_mm"].map(|k| (k, Value::Null));
    let mut out = vec![("openings", json!([]))];
    out.extend(none);
    out.push(("part", json!("")));
    out.extend(["flow_axis", "reference_length_mm", "extents"].map(|k| (k, Value::Null)));
    out.push(("grounded", json!(false)));
    out.extend(["up_axis", "scale_to_m", "unit"].map(|k| (k, Value::Null)));
    out.extend([
        ("unit_fixed", json!(false)),
        ("unit_fixed_reason", json!("")),
    ]);
    out.extend([("regions", Value::Null), ("openings_reason", json!(""))]);
    out.extend([("check_mode", json!("")), ("detail", Value::Null)]);
    out
}

/// A confirmation as `body_of` makes it: its fields, its openings as objects of their own.
#[derive(Clone, Debug)]
pub struct Body {
    pub obj: Obj,
    pub openings: Vec<Obj>,
}

impl Body {
    pub fn attr(&self, name: &str) -> R<Value> {
        self.obj.attr(name)
    }

    pub fn get(&self, name: &str) -> Value {
        self.obj.get(name)
    }
}

/// `{**a, **b}` for str-keyed defaults and any pairs.
fn merged(defaults: Vec<(&str, Value)>, pairs: Vec<(Value, Value)>) -> Vec<(Value, Value)> {
    let mut out: Vec<(Value, Value)> = defaults.into_iter().map(|(k, x)| (json!(k), x)).collect();
    for (k, x) in pairs {
        match out.iter_mut().find(|(have, _)| *have == k && k.is_string()) {
            Some(slot) => slot.1 = x,
            None => out.push((k, x)),
        }
    }
    out
}

/// Port of `body_of`: a stored confirmation as the body the words and patches are made from.
pub fn body_of(record: &Value) -> R<Body> {
    let all = items_of(record).ok_or_else(|| {
        format!(
            "AttributeError: '{}' object has no attribute 'items'",
            py_type(record)
        )
    })?;
    let plain = all
        .into_iter()
        .filter(|(k, _)| !k.as_str().is_some_and(|k| RECORD_ONLY.contains(&k)));
    let body = merged(body_defaults(), plain.collect());
    let held = body.iter().find(|(k, _)| k == "openings").map(|(_, x)| x);
    let mut openings = Vec::new();
    for o in items(held.unwrap_or(&Value::Null))? {
        let defaults = OPENING_DEFAULTS.map(|k| (k, Value::Null)).to_vec();
        let map = keywords(merged(defaults, dict_of(&o)?))?;
        openings.push(Obj {
            kind: "types.SimpleNamespace",
            map,
        });
    }
    let mut map = keywords(body)?;
    map.insert(
        "openings".into(),
        Value::Array(openings.iter().map(Obj::value).collect()),
    );
    let obj = Obj {
        kind: "types.SimpleNamespace",
        map,
    };
    Ok(Body { obj, openings })
}

/// Port of `_centre_body_mm`: the diameter of the centre body in a round opening's bore, or None.
pub fn centre_body_mm(o: &Obj) -> R<Option<f64>> {
    if truthy(&o.attr("width_mm")?) && truthy(&o.attr("height_mm")?) {
        return Ok(None);
    }
    let inner = num_or_none(&o.get("inner_diameter_mm"))?;
    let bore = num_or_none(&o.attr("diameter_mm")?)?;
    Ok(match (inner, bore) {
        (Some(i), Some(b)) if i < b => Some(i),
        _ => None,
    })
}

/// `float(v)` as the bindings carry it.
fn float_value(v: &Value) -> R<Value> {
    Ok(fv(number(v)?))
}

/// Port of `patches_from`: the session's declared patches.
pub fn patches_from(body: &Body) -> R<Vec<Value>> {
    let mut patches: Vec<Map<String, Value>> = Vec::new();
    let flow = body.attr("flow")?;
    if flow == "external" {
        return Ok(Vec::new());
    }
    for o in &body.openings {
        if o.attr("role")? == "not_an_opening" {
            continue;
        }
        let mut entry = Map::new();
        entry.insert("name".into(), o.attr("name")?);
        entry.insert("type".into(), o.attr("role")?);
        let inner = centre_body_mm(o)?;
        let flow_area = num_or_none(&o.get("flow_area_mm2"))?;
        let sides = |o: &Obj| -> R<bool> {
            Ok(truthy(&o.attr("width_mm")?) && truthy(&o.attr("height_mm")?))
        };
        if let Some(inner) = inner {
            entry.insert("diameter_mm".into(), float_value(&o.attr("diameter_mm")?)?);
            entry.insert("inner_diameter_mm".into(), json!(inner));
        } else if flow_area.is_some() && sides(o)? {
            entry.insert("area_mm2".into(), json!(flow_area));
        } else if sides(o)? {
            let w = float_value(&o.attr("width_mm")?)?;
            let h = float_value(&o.attr("height_mm")?)?;
            entry.insert("width_mm".into(), w);
            entry.insert("height_mm".into(), h);
        } else if truthy(&o.attr("diameter_mm")?) {
            entry.insert("diameter_mm".into(), float_value(&o.attr("diameter_mm")?)?);
        }
        let c = o.attr("centroid_mm")?;
        if truthy(&c) && py_len(&c)? == 3 {
            let near = list(&c)?.iter().map(float_value).collect::<R<Vec<_>>>()?;
            entry.insert("near_mm".into(), Value::Array(near));
        }
        patches.push(entry);
    }
    let mut out: Vec<Value> = patches.into_iter().map(Value::Object).collect();
    if flow == "internal" && !out.is_empty() {
        let (mut wall, mut n) = (BUILT_IN_WALL.to_owned(), 2);
        while taken(&wall, &out)? {
            (wall, n) = (format!("{BUILT_IN_WALL}_{n}"), n + 1);
        }
        out.push(json!({"name": wall, "type": "wall"}));
    }
    Ok(out)
}

/// `any(same_patch_name(name, p["name"]) for p in patches)`.
fn taken(name: &str, patches: &[Value]) -> R<bool> {
    for p in patches {
        if same(json!(name), subscript(p, "name")?)? {
            return Ok(true);
        }
    }
    Ok(false)
}

fn same(a: Value, b: Value) -> R<bool> {
    patch_names_rs::port::same_patch_name(a, b)
}

/// Port of `declared_reason_kept`.
fn reason_kept(facts: &Value, openings: &[Obj]) -> R<String> {
    let reason = strip(&py::str_or(&at_or(facts, "openings_reason")?)?).to_owned();
    if reason.is_empty() {
        return Ok(String::new());
    }
    let mut declared: Vec<(BigInt, Value)> = Vec::new();
    for o in items(&at(facts, "openings")?)? {
        let has_id = items_of(&o).is_some_and(|p| p.iter().any(|(k, _)| k == "id"));
        if is_mapping(&o) && has_id {
            let id = py_int(&subscript(&o, "id")?)?;
            put(&mut declared, id, at(&o, "role")?);
        }
    }
    let mut confirmed: Vec<(BigInt, Value)> = Vec::new();
    for o in openings {
        let id = o.map.get("id").cloned().unwrap_or(json!(-1));
        put(&mut confirmed, py_int(&id)?, o.get("role"));
    }
    let same = confirmed.len() == declared.len()
        && confirmed
            .iter()
            .all(|(k, v)| declared.iter().any(|(l, w)| k == l && equal(v, w)));
    Ok(if !declared.is_empty() && same {
        reason
    } else {
        String::new()
    })
}

/// `d[k] = v`, the key keeping its first place.
fn put(d: &mut Vec<(BigInt, Value)>, k: BigInt, v: Value) {
    match d.iter_mut().find(|(have, _)| *have == k) {
        Some(slot) => slot.1 = v,
        None => d.push((k, v)),
    }
}

/// Port of `renamed_openings_sentence`.
fn renamed(before: &[Obj], after: &[Obj]) -> R<String> {
    let mut moved = Vec::new();
    for (b, a) in before.iter().zip(after) {
        if !equal(&a.attr("name")?, &b.attr("name")?) {
            moved.push(format!(
                "opening {} is called {}",
                show(&a.attr("id")?)?,
                show(&a.attr("name")?)?
            ));
        }
    }
    if moved.is_empty() {
        return Ok(String::new());
    }
    let said = moved.join(", ");
    Ok(format!(
        concat!(
            "Openings shared a name (with each other or with the walls), so {}; any of them ",
            "can be renamed on the picture."
        ),
        said
    ))
}

/// Port of `distinct_opening_names`.
fn distinct(openings: Vec<Obj>) -> R<Vec<Obj>> {
    const LONGEST: usize = 40;
    let mut out = Vec::new();
    let mut kept = vec![BUILT_IN_WALL.to_owned()];
    let clashes = |name: &str, kept: &[String]| -> R<bool> {
        for k in kept {
            if same(json!(name), json!(k))? {
                return Ok(true);
            }
        }
        Ok(false)
    };
    for mut o in openings {
        if o.get("role") == "not_an_opening" {
            out.push(o);
            continue;
        }
        let mut name = show(&o.attr("name")?)?;
        if clashes(&name, &kept)? {
            let mut n = 2;
            let candidate = loop {
                let suffix = format!("_{n}");
                let head: String = name
                    .chars()
                    .take(LONGEST.saturating_sub(suffix.chars().count()))
                    .collect();
                let candidate = format!("{head}{suffix}");
                if !clashes(&candidate, &kept)? {
                    break candidate;
                }
                n += 1;
            };
            o.map.insert("name".into(), json!(candidate));
            name = candidate;
        }
        kept.push(name);
        out.push(o);
    }
    Ok(out)
}

/// Port of `closed_holes_of`: the holes a stored confirmation marks as not an opening.
fn closed_holes(record: &Value) -> R<Vec<Value>> {
    if !is_mapping(record) || at(record, "flow")? != "internal" {
        return Ok(Vec::new());
    }
    let mut out: Vec<Value> = Vec::new();
    for o in items(&at(record, "openings")?)? {
        if !is_mapping(&o) || at(&o, "role")? != "not_an_opening" {
            continue;
        }
        let c = at(&o, "centroid_mm")?;
        if !(matches!(py_type(&c), "list" | "tuple") && py_len(&c)? == 3) {
            continue;
        }
        let mut near = Vec::new();
        for v in list(&c)? {
            match number(&v) {
                Ok(x) => near.push(fv(round_to(x, 3) + 0.0)),
                Err(e) if py::is(&e, &["TypeError", "ValueError"]) => break,
                Err(e) => return Err(e),
            }
        }
        if near.len() < 3 {
            continue;
        }
        let name = at(&o, "name")?;
        let name = if truthy(&name) {
            show(&name)?
        } else {
            format!("hole_{}", out.len() + 1)
        };
        let mut h = vec![
            (json!("name"), json!(name)),
            (json!("near_mm"), json!(near)),
        ];
        let (w, ht) = (
            num_or_none(&at(&o, "width_mm")?)?,
            num_or_none(&at(&o, "height_mm")?)?,
        );
        let d = num_or_none(&at(&o, "diameter_mm")?)?;
        match (w, ht, d) {
            (Some(w), Some(ht), _) => {
                h.extend([
                    (json!("width_mm"), json!(w)),
                    (json!("height_mm"), json!(ht)),
                ]);
            }
            (_, _, Some(d)) => h.push((json!("diameter_mm"), json!(d))),
            _ => continue,
        }
        out.push(dict_value(h));
    }
    Ok(out)
}

/// Port of `leak_closing_of`.
fn leak_closing(record: &Value) -> R<Option<Value>> {
    if !is_mapping(record) || at(record, "flow")? != "internal" {
        return Ok(None);
    }
    let held = at(record, "close_leaks_mm")?;
    let size_mm = if truthy(&held) {
        match py::float_or_none(&held)? {
            Some(x) => x,
            None => return Ok(None),
        }
    } else {
        0.0
    };
    if !(0.0 < size_mm && size_mm < f64::INFINITY) {
        return Ok(None);
    }
    Ok(Some(
        json!({"close_up_to_m": size_mm / 1000.0, "rule": LEAK_RULE}),
    ))
}

/// `str(p.get(key) or "").strip()`.
fn kind_of(p: &Value, key: &str) -> R<String> {
    Ok(strip(&py::str_or(&at(p, key)?)?).to_owned())
}

/// Port of `with_locations`.
fn located(patches: &[Value], places: &Value) -> R<Vec<Value>> {
    let port = |p: &Value| -> R<bool> {
        Ok(is_mapping(p) && ["inlet", "outlet"].contains(&kind_of(p, "type")?.as_str()))
    };
    let mut ports = Vec::new();
    for p in patches {
        if port(p)? {
            ports.push(p.clone());
        }
    }
    let (mut out, mut changed) = (Vec::new(), false);
    for p in patches {
        let mut p = p.clone();
        if port(&p)? && at(&p, "near_mm")?.is_null() {
            let role = kind_of(&p, "type")?;
            let located = list(places)?;
            let mut hit = None;
            for o in &located {
                if same(json!(py::str_or(&at(&p, "name")?)?), subscript(o, "name")?)? {
                    hit = Some(o.clone());
                    break;
                }
            }
            if hit.is_none() {
                let mut same_role = Vec::new();
                for o in &located {
                    if subscript(o, "type")? == role.as_str() {
                        same_role.push(o.clone());
                    }
                }
                let mut alike = 0;
                for q in &ports {
                    alike += usize::from(kind_of(q, "type")? == role);
                }
                if same_role.len() == 1 && alike == 1 {
                    hit = same_role.pop();
                }
            }
            if let Some(hit) = hit
                && subscript(&hit, "type")? == role.as_str()
            {
                let mut pairs = items_of(&p).unwrap_or_default();
                let near = Value::Array(list(&subscript(&hit, "near_mm")?)?);
                match pairs.iter_mut().find(|(k, _)| k == "near_mm") {
                    Some(slot) => slot.1 = near,
                    None => pairs.push((json!("near_mm"), near)),
                }
                p = dict_value(pairs);
                changed = true;
            }
        }
        out.push(p);
    }
    Ok(if changed { out } else { patches.to_vec() })
}

/// `[fields(o) for o in v or ()]`.
fn objs(v: Value) -> R<Vec<Obj>> {
    items(&unlone(v)?)?.iter().map(fields).collect()
}

fn listed(got: R<Vec<Value>>) -> Result<Vec<Value>, String> {
    let got = answer(got.map(Value::Array))?;
    Ok(got.as_array().cloned().unwrap_or_default())
}

/// Port of `closed_holes_of` (`src/meshpipeline/application/confirmation_openings.py:82`).
pub fn closed_holes_of(record: serde_json::Value) -> Result<Vec<serde_json::Value>, String> {
    let _call = call();
    listed(unlone(record).and_then(|r| closed_holes(&r)))
}

/// Port of `leak_closing_of` (`src/meshpipeline/application/confirmation_openings.py:110`).
pub fn leak_closing_of(record: serde_json::Value) -> Result<Option<serde_json::Value>, String> {
    let got = unlone(record).and_then(|r| leak_closing(&r));
    answer(got.map(|x| x.unwrap_or(Value::Null))).map(|x| Some(x).filter(|x| !x.is_null()))
}

/// Port of `with_locations` (`src/meshpipeline/application/confirmation_openings.py:124`).
pub fn with_locations(
    patches: serde_json::Value,
    located: serde_json::Value,
) -> Result<serde_json::Value, String> {
    let (patches, places) = (unlone(patches), unlone(located));
    answer(patches.and_then(|p| {
        let places = places?;
        if !truthy(&places) || py_type(&p) != "list" {
            return Ok(p);
        }
        let all = list(&p)?;
        Ok(Value::Array(self::located(&all, &places)?))
    }))
}

/// Port of `declared_reason_kept_data` (`src/meshpipeline/application/confirmation_openings.py:249`).
pub fn declared_reason_kept_data(
    facts: serde_json::Value,
    openings: serde_json::Value,
) -> Result<serde_json::Value, String> {
    let got = objs(openings).and_then(|o| reason_kept(&unlone(facts)?, &o));
    answer(got.map(Value::String))
}

/// Port of `renamed_openings_sentence_data` (`src/meshpipeline/application/confirmation_openings.py:254`).
pub fn renamed_openings_sentence_data(
    before: serde_json::Value,
    after: serde_json::Value,
) -> Result<serde_json::Value, String> {
    let got = objs(before).and_then(|b| renamed(&b, &objs(after)?));
    answer(got.map(Value::String))
}

/// Port of `distinct_opening_names_data` (`src/meshpipeline/application/confirmation_openings.py:259`).
pub fn distinct_opening_names_data(
    openings: serde_json::Value,
) -> Result<Vec<serde_json::Value>, String> {
    listed(objs(openings).and_then(|o| Ok(distinct(o)?.iter().map(Obj::value).collect())))
}

/// Port of `patches_from_data` (`src/meshpipeline/application/confirmation_openings.py:264`).
pub fn patches_from_data(body: serde_json::Value) -> Result<Vec<serde_json::Value>, String> {
    let _call = call();
    listed(unlone(body).and_then(|b| patches_from(&body_of(&b)?)))
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn nothing_carried_outlives_the_call() {
        let opening = json!({"id": 0, "name": {"$utf16": [0xD83D, 105, 110]}, "role": "inlet"});
        let record = json!({"flow": "Internal", "openings": [opening], "close_leaks_mm": 0.5});
        assert_eq!(closed_holes_of(record), Ok(vec![]));
        assert!(!turn_rs::port::carry::carrying());
    }
}
