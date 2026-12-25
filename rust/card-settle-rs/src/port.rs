//! The Rust port of `src/meshpipeline/application/card_settle.py`: the record `card_part.settle_record` keeps for a
//! part from before its record kept the analysis - what the session was planned for, and the openings, direction and
//! length it was confirmed with. The openings' places are `stage_inputs.place_of`'s, a length `_positive`'s.

#![forbid(unsafe_code)]

use b64_buffers_rs::port::float_value;
use serde_json::Value;
use turn_rs::port::carry;
use turn_rs::port::dicts::{dict_value, items_of, py_dict, py_type};
use turn_rs::port::{at, items, number, py_str};
use vocabulary_rs::port::truthy;

type R<T> = Result<T, String>;
/// A Python dict as its items, in order.
type Dict = Vec<(Value, Value)>;

/// `stage_inputs.INPUTS`
const INPUTS: &str = "inputs";
/// `stage_inputs.ROLES`
const ROLES: [&str; 3] = ["inlet", "outlet", "not_an_opening"];
/// `stage_inputs._GEOMETRY`: an opening's measured geometry.
const GEOMETRY: [&str; 9] = [
    "shape",
    "kind",
    "centroid_mm",
    "normal",
    "diameter_mm",
    "width_mm",
    "height_mm",
    "inner_diameter_mm",
    "flow_area_mm2",
];
/// The longest name an opening keeps (`str(o["name"])[:40]`).
const NAME_MOST: usize = 40;

/// `d.get(key)` of a dict held as its items (only a str key can equal a str).
fn get<'a>(d: &'a Dict, key: &str) -> Option<&'a Value> {
    d.iter()
        .find(|(k, _)| k.as_str() == Some(key))
        .map(|(_, v)| v)
}

/// `d[key] = value`: in place when the key is there, else last.
fn set(d: &mut Dict, key: &str, value: Value) {
    match d.iter_mut().find(|(k, _)| k.as_str() == Some(key)) {
        Some(slot) => slot.1 = value,
        None => d.push((Value::String(key.to_owned()), value)),
    }
}

/// `stage_inputs._positive`: `float(v)` when finite and above 0; None when `float()` refuses it (its TypeError or
/// ValueError; an int too large for a float is raised).
fn positive(v: &Value) -> R<Option<f64>> {
    match number(v) {
        Ok(x) => Ok((x.is_finite() && x > 0.0).then_some(x)),
        Err(e) if e.starts_with("TypeError") || e.starts_with("ValueError") => Ok(None),
        Err(e) => Err(e),
    }
}

/// `stage_inputs._across`: `max(float(o.get(k) or 0) for k in (diameter, width, height))`, the first of the largest
/// kept as `max` keeps it (a NaN is never larger, nor anything larger than it).
fn across(o: &Value) -> R<f64> {
    let mut most: Option<f64> = None;
    for k in ["diameter_mm", "width_mm", "height_mm"] {
        let v = at(o, k)?;
        let x = if truthy(&v) { number(&v)? } else { 0.0 };
        // (`x > m` alone replaces: false whenever either is NaN)
        most = Some(match most {
            Some(m) if x.partial_cmp(&m) != Some(std::cmp::Ordering::Greater) => m,
            _ => x,
        });
    }
    Ok(most.unwrap_or(0.0))
}

/// `stage_inputs.place_of`: an opening's measured geometry with the scale its millimetres were read in.
fn place_of(o: &Value, scale: &Value) -> R<Value> {
    let mut out: Dict = Vec::new();
    for k in GEOMETRY {
        let v = at(o, k)?;
        if !v.is_null() {
            set(&mut out, k, v);
        }
    }
    let scale = positive(scale)?.map_or(Value::Null, float_value);
    set(&mut out, "scale_to_m", scale);
    let given = at(o, "across_mm")?;
    let wide = if truthy(&given) {
        given
    } else {
        float_value(across(o)?)
    };
    set(&mut out, "across_mm", wide);
    Ok(dict_value(out))
}

/// `PLAN.analysis(record)` of a record whose own analysis is falsy: its older flow as the analysis, "" else.
fn of_flow(v: Option<&Value>) -> &'static str {
    match v.and_then(Value::as_str) {
        Some("external") => "external_cfd",
        Some("internal") => "internal_cfd",
        _ => "",
    }
}

/// `PLAN.ANALYSES[to][1]`: the flow of an analysis.
fn flow_of(to: &str) -> &'static str {
    match to {
        "external_cfd" => "external",
        "internal_cfd" => "internal",
        _ => "",
    }
}

fn no_items(v: &Value) -> String {
    format!(
        "AttributeError: '{}' object has no attribute 'items'",
        py_type(v)
    )
}

fn settled(record: &Value, route: &str, topology: &str, purpose: &Value, was: &Value) -> R<Value> {
    if truthy(&at(record, "analysis")?) {
        return Ok(Value::Null);
    }
    let kept = items_of(record).ok_or_else(|| "AttributeError: no items".to_owned())?;
    let mut to = of_flow(get(&kept, "flow"));
    if to.is_empty() {
        to = match route {
            "fea" => "fea",
            "flow" => of_flow(Some(&Value::String(topology.to_owned()))),
            _ => "",
        };
    }
    if to.is_empty() {
        // `next(a for a, p in RUN_PURPOSE.items() if p == str(purpose or ""))`
        to = match purpose.as_str() {
            Some("structural") => "fea",
            Some("external_cfd") => "external_cfd",
            Some("internal_cfd") => "internal_cfd",
            _ => "",
        };
    }
    if to.is_empty() {
        return Ok(Value::Null);
    }
    let mut inputs = py_dict(&Some(at(record, INPUTS)?))?;
    let flow = at(was, "flow")?;
    if truthy(&flow) && flow.as_str() == Some(flow_of(to)) {
        let scale = at(was, "scale_to_m")?;
        let openings = get(&inputs, "openings").cloned().unwrap_or(Value::Null);
        let mut edits: Vec<(String, Dict)> = Vec::new();
        if truthy(&openings) {
            for (k, v) in items_of(&openings).ok_or_else(|| no_items(&openings))? {
                if let Some(inner) = items_of(&v) {
                    let k = py_str(&k)?;
                    match edits.iter_mut().find(|(e, _)| *e == k) {
                        Some(slot) => slot.1 = inner,
                        None => edits.push((k, inner)),
                    }
                }
            }
        }
        for o in items(&at(was, "openings")?)? {
            if items_of(&o).is_none() {
                continue;
            }
            let role = at(&o, "role")?;
            if at(&o, "id")?.is_null() || !role.as_str().is_some_and(|r| ROLES.contains(&r)) {
                continue;
            }
            let id = py_str(&at(&o, "id")?)?;
            let mut edit = edits
                .iter()
                .find(|(e, _)| *e == id)
                .map(|(_, d)| d.clone())
                .unwrap_or_default();
            set(&mut edit, "role", role);
            set(&mut edit, "at", place_of(&o, &scale)?);
            let name = at(&o, "name")?;
            if truthy(&name) {
                let name: String = py_str(&name)?.chars().take(NAME_MOST).collect();
                set(&mut edit, "name", Value::String(name));
            }
            match edits.iter_mut().find(|(e, _)| *e == id) {
                Some(slot) => slot.1 = edit,
                None => edits.push((id, edit)),
            }
        }
        if !edits.is_empty() && to == "internal_cfd" {
            let edits = edits
                .into_iter()
                .map(|(k, d)| (Value::String(k), dict_value(d)))
                .collect();
            set(&mut inputs, "openings", dict_value(edits));
        }
        let kind = at(was, "input_kind")?;
        if truthy(&kind) && get(&inputs, "input_kind").is_none() {
            set(&mut inputs, "input_kind", kind);
        }
        if truthy(&at(was, "reference_length_typed")?)
            && let Some(length) = positive(&at(was, "reference_length_mm")?)?
            && get(&inputs, "reference_length_mm").is_none()
        {
            set(&mut inputs, "reference_length_mm", float_value(length));
        }
    }
    let mut out = kept;
    set(&mut out, "analysis", Value::String(to.to_owned()));
    set(&mut out, "flow", Value::String(flow_of(to).to_owned()));
    if !inputs.is_empty() {
        set(&mut out, INPUTS, dict_value(inputs));
    }
    Ok(dict_value(out))
}

/// Port of `settled_record` (`src/meshpipeline/application/card_settle.py:16`): the record to keep, None when nothing
/// is settled.
pub fn settled_record(
    record: serde_json::Value,
    route: String,
    topology: String,
    purpose: serde_json::Value,
    was: serde_json::Value,
) -> Result<Option<serde_json::Value>, String> {
    let _call = carry::call();
    let got = carry::unlone(record)
        .and_then(|r| Ok((r, carry::unlone(was)?)))
        .and_then(|(r, w)| settled(&r, &route, &topology, &purpose, &w));
    Ok(Some(carry::answer(got)?).filter(|v| !v.is_null()))
}
