//! The Rust port of `src/meshpipeline/application/review_rerun.py`: the directives a parked repair run's re-run is
//! dispatched with - the park's kept operations replayed, each answered item's directive (a group fill split into one
//! fill per hole), and the held repair a change review names (`repair_held.reference`).
//!
//! Review items cross as dicts of their columns and are read as the route reads its rows, by attribute
//! (`SimpleNamespace(**item)`): a missing column is Python's AttributeError where the original first reads it. And
//! `settled_direction_of`: what an engineer settled on in a review group's sample, for the decision's apply-all.

#![forbid(unsafe_code)]

use serde_json::{Map, Value};
use turn_rs::port::dicts::{dict_value, get_in, hashable, items_of as dict, py_type};
use turn_rs::port::{equal, py_str, str_or_empty};
use vocabulary_rs::port::truthy;

type R<T> = Result<T, String>;
type Dict = Vec<(Value, Value)>;

/// `pipeline/repair_result.REVIEW_ORIGIN`.
const REVIEW_ORIGIN: &str = "change_review";
/// `repair_held.REF_KEYS`; a reference must hold the first four.
const REF_KEYS: [&str; 5] = [
    "step_key",
    "step_sha256",
    "record_key",
    "record_sha256",
    "suffix",
];
/// `operations.FILL_OPS`: the planar and the non-planar fill.
const FILL_OPS: [&str; 2] = ["fill_planar_hole", "fill_nonplanar_hole"];

// ------------------------------------------------------------------------------------------------ Python's values

/// `d.get(key, default)` of a dict's items.
fn get_or(d: &[(Value, Value)], key: &str, default: Value) -> Value {
    d.iter()
        .find(|(k, _)| k.as_str() == Some(key))
        .map_or(default, |(_, x)| x.clone())
}

/// `d.get(key)`.
fn get(d: &[(Value, Value)], key: &str) -> Value {
    get_or(d, key, Value::Null)
}

/// `d[key] = x` (a key already there keeps its place).
fn set(d: &mut Dict, key: &str, x: Value) {
    match d.iter_mut().find(|(k, _)| k.as_str() == Some(key)) {
        Some(slot) => slot.1 = x,
        None => d.push((key.into(), x)),
    }
}

/// `iter(v)`, or Python's TypeError.
fn iterate(v: &Value) -> R<Vec<Value>> {
    turn_rs::port::dicts::iterate(v)
        .ok_or_else(|| format!("TypeError: '{}' object is not iterable", py_type(v)))
}

/// `[t for t in v or () if t]`.
fn truthy_items(v: &Value) -> R<Vec<Value>> {
    let all = if truthy(v) { iterate(v)? } else { Vec::new() };
    Ok(all.into_iter().filter(truthy).collect())
}

/// `v == text`.
fn is_text(v: &Value, text: &str) -> bool {
    v.as_str() == Some(text)
}

/// One review item as `SimpleNamespace(**item)` holds it.
struct Row(Map<String, Value>);

impl Row {
    /// `SimpleNamespace(**v)`, with Python's TypeError for what is no mapping or holds a key that is no str.
    fn of(v: &Value) -> R<Self> {
        let d = dict(v).ok_or_else(|| {
            format!(
                "TypeError: types.SimpleNamespace() argument after ** must be a mapping, not {}",
                py_type(v)
            )
        })?;
        let entry = |(k, x): (Value, Value)| match k {
            Value::String(k) => Ok((k, x)),
            _ => Err("TypeError: keywords must be strings".to_owned()),
        };
        Ok(Self(d.into_iter().map(entry).collect::<R<_>>()?))
    }

    /// `row.name`, or Python's AttributeError.
    fn attr(&self, name: &str) -> R<&Value> {
        self.0.get(name).ok_or_else(|| {
            format!("AttributeError: 'types.SimpleNamespace' object has no attribute '{name}'")
        })
    }
}

/// `_rows`: `[SimpleNamespace(**item) for item in items]`.
fn rows(items: &Value) -> R<Vec<Row>> {
    iterate(items)?.iter().map(Row::of).collect()
}

// ------------------------------------------------------------------------------------------------ the exports

/// Port of `_replay_directives`: each kept operation that names an operation and a target, replayed (an operation the
/// engineer approved with its item replays as the engineer's).
pub fn _replay_directives(kept: serde_json::Value) -> Result<Vec<serde_json::Value>, String> {
    let mut out = Vec::new();
    for op in if truthy(&kept) {
        iterate(&kept)?
    } else {
        Vec::new()
    } {
        let Some(op) = dict(&op) else { continue };
        let name = Some(get(&op, "name"))
            .filter(truthy)
            .unwrap_or_else(|| get(&op, "op"));
        let targets = truthy_items(&get(&op, "targets"))?;
        if !truthy(&name) || targets.is_empty() {
            continue;
        }
        let engineer = is_text(&get(&op, "source"), "engineer") && truthy(&get(&op, "item_id"));
        let item_id = if engineer {
            py_str(&get(&op, "item_id"))?
        } else {
            String::new()
        };
        let first = targets[0].clone();
        out.push(dict_value(vec![
            ("op".into(), name),
            ("targets".into(), Value::Array(targets)),
            ("defect_code".into(), get_or(&op, "defect_code", "".into())),
            ("defect_fingerprint".into(), first),
            (
                "source".into(),
                if engineer { "engineer" } else { "replay" }.into(),
            ),
            ("item_id".into(), item_id.into()),
        ]));
    }
    Ok(out)
}

/// `_engineer_directive`: the directive an answered item sends, None for an item that sends none.
fn engineer_directive(item: &Row) -> R<Option<Dict>> {
    if is_text(item.attr("state")?, "redirected") {
        let directive = get_in(item.attr("decision")?, "directive")?;
        return Ok(dict(&directive).map(|mut d| {
            set(&mut d, "source", "engineer".into());
            d
        }));
    }
    let proposal = match dict(item.attr("proposal")?) {
        Some(p) if truthy(&get(&p, "op")) => Some(p),
        _ => dict(&get_in(item.attr("decision")?, "proposal")?),
    };
    let op = proposal.map(|p| get(&p, "op")).filter(truthy);
    let (true, Some(op)) = (is_text(item.attr("state")?, "accepted"), op) else {
        return Ok(None);
    };
    let own = dict(item.attr("proposal")?).unwrap_or_default();
    let targets = match get(&own, "targets") {
        t if truthy(&t) => iterate(&t)?,
        _ => Some(item.attr("fingerprint")?.clone())
            .filter(truthy)
            .into_iter()
            .collect(),
    };
    let mut out = vec![
        ("op".into(), op),
        ("targets".into(), Value::Array(targets)),
        ("defect_code".into(), item.attr("defect_code")?.clone()),
        (
            "defect_fingerprint".into(),
            item.attr("fingerprint")?.clone(),
        ),
        ("source".into(), "engineer".into()),
        ("item_id".into(), py_str(item.attr("id")?)?.into()),
    ];
    if let Some(candidate) = dict(&get(&own, "candidate")) {
        out.push(("candidate".into(), dict_value(candidate)));
    }
    Ok(Some(out))
}

/// `_engineer_directives`: the directives an item's answer sends - one, except a group fill, one per hole.
fn engineer_directives(item: &Row, items: &[Row]) -> R<Vec<Value>> {
    let Some(mut directive) = engineer_directive(item)? else {
        return Ok(Vec::new());
    };
    let targets = truthy_items(&get(&directive, "targets"))?;
    let redirected = is_text(item.attr("state")?, "redirected");
    let grouped = redirected && is_text(&get_in(item.attr("decision")?, "scope")?, "group");
    let fill = |op: Value| hashable(&op).map(|()| FILL_OPS.iter().any(|f| is_text(&op, f)));
    if !redirected || !fill(get(&directive, "op"))? || targets.len() < 2 {
        if grouped {
            set(&mut directive, "group", true.into());
        }
        return Ok(vec![dict_value(directive)]);
    }
    // `{m.fingerprint: m for m in items if ...}`, then the item itself: a later one of the same key takes its place
    let mut owners: Vec<(Value, &Row)> = Vec::new();
    let mut own = |key: &Value, row| -> R<()> {
        hashable(key)?;
        match owners.iter_mut().find(|(k, _)| equal(k, key)) {
            Some(slot) => slot.1 = row,
            None => owners.push((key.clone(), row)),
        }
        Ok(())
    };
    for m in items {
        let fp = m.attr("fingerprint")?;
        if truthy(fp)
            && is_text(
                &get_in(m.attr("decision")?, "covered_by")?,
                &py_str(item.attr("id")?)?,
            )
        {
            own(fp, m)?;
        }
    }
    let fp = item.attr("fingerprint")?;
    if truthy(fp) {
        own(fp, item)?;
    }
    let mut out = Vec::new();
    for fp in targets {
        hashable(&fp)?;
        let owner = owners
            .iter()
            .find(|(k, _)| equal(k, &fp))
            .map_or(item, |(_, m)| *m);
        let code = Some(owner.attr("defect_code")?.clone())
            .filter(truthy)
            .unwrap_or_else(|| get_or(&directive, "defect_code", "".into()));
        let mut d = directive.clone();
        set(&mut d, "targets", Value::Array(vec![fp.clone()]));
        set(&mut d, "defect_fingerprint", fp);
        set(&mut d, "defect_code", code);
        set(&mut d, "item_id", py_str(owner.attr("id")?)?.into());
        set(&mut d, "group", true.into());
        out.push(dict_value(d));
    }
    Ok(out)
}

/// Port of `engineer_directives_of`: `_engineer_directives(items[index], items)` over items given as dicts.
pub fn engineer_directives_of(
    index: i64,
    items: serde_json::Value,
) -> Result<Vec<serde_json::Value>, String> {
    let rows = rows(&items)?;
    let n = i64::try_from(rows.len()).map_err(|e| e.to_string())?;
    let at = if index < 0 {
        index.checked_add(n)
    } else {
        Some(index)
    };
    let item = at
        .and_then(|i| usize::try_from(i).ok())
        .and_then(|i| rows.get(i));
    engineer_directives(item.ok_or("IndexError: list index out of range")?, &rows)
}

/// `repair_held.reference`: a complete held-repair reference, or None.
fn reference(value: &Value) -> R<Option<Value>> {
    let Some(held) = dict(value) else {
        return Ok(None);
    };
    let ref_: Dict = REF_KEYS
        .iter()
        .map(|k| Ok(((*k).into(), str_or_empty(&get(&held, k))?.into())))
        .collect::<R<_>>()?;
    Ok(ref_[..4]
        .iter()
        .all(|(_, x)| x != "")
        .then(|| dict_value(ref_)))
}

/// Port of `held_ref_of`: `_held_ref(items)` over items given as dicts - the held repair the first change-review item
/// with a complete reference names.
pub fn held_ref_of(items: serde_json::Value) -> Result<Option<serde_json::Value>, String> {
    for item in rows(&items)? {
        let proposal = dict(item.attr("proposal")?).unwrap_or_default();
        // `getattr(item, "origin", "")`
        let origin = item
            .0
            .get("origin")
            .is_some_and(|o| is_text(o, REVIEW_ORIGIN));
        if origin && let Some(found) = reference(&get(&proposal, "candidate"))? {
            return Ok(Some(found));
        }
    }
    Ok(None)
}

/// `_DIRECTIONS`.
const DIRECTIONS: [(&str, &str); 3] = [
    ("accepted", "accept"),
    ("redirected", "redirect"),
    ("left", "leave"),
];

/// Port of `settled_direction_of`: `_settled_direction(items)` over items given as dicts - what the engineer settled on
/// in the group's sample (its first `CAD_REPAIR_REVIEW_SAMPLE_SIZE` members), `[direction, index]`.
pub fn settled_direction_of(items: serde_json::Value) -> Result<Vec<serde_json::Value>, String> {
    // `int(optional_env("CAD_REPAIR_REVIEW_SAMPLE_SIZE", "3"))`, read at import (a value it refuses stops the app)
    let raw = std::env::var("CAD_REPAIR_REVIEW_SAMPLE_SIZE").unwrap_or_else(|_| "3".into());
    let size: i128 = raw
        .trim()
        .replace('_', "")
        .parse()
        .map_err(|_| format!("ValueError: {raw:?}"))?;
    let rows = rows(&items)?;
    let mut answered: Dict = Vec::new();
    for (k, row) in rows
        .iter()
        .enumerate()
        .take(usize::try_from(size.max(0)).unwrap_or(usize::MAX))
    {
        let state = row.attr("state")?;
        hashable(state)?;
        if !DIRECTIONS.iter().any(|d| is_text(state, d.0)) {
            continue;
        }
        let at = row.attr("decided_at")?;
        if !at.is_null() && !truthy(&get_in(row.attr("decision")?, "covered_by")?) {
            answered.push((at.clone(), k.into()));
        }
    }
    // `sorted(..., key=decided_at)`: CPython's sort, so mixed times raise on the same pair
    turn_rs::port::sort_keys(&mut answered)?;
    let direction = |(_, k): &(Value, Value)| {
        let state = k
            .as_u64()
            .and_then(|k| rows.get(usize::try_from(k).ok()?)?.0.get("state"));
        DIRECTIONS
            .iter()
            .find(|d| state.is_some_and(|s| is_text(s, d.0)))
            .map_or("leave", |d| d.1)
    };
    let acted = answered.iter().rev().find(|a| direction(a) != "leave");
    Ok(match acted.or(answered.last()) {
        Some(a) => vec![direction(a).into(), a.1.clone()],
        None => vec![Value::Null, Value::Null],
    })
}

#[cfg(test)]
mod tests {
    use super::*;
    use serde_json::json;

    #[test]
    fn the_latest_answer_in_the_sample_that_was_not_a_leave() {
        let it =
            |s: &str, at: Value| json!({"state": s, "decided_at": at, "decision": {"action": s}});
        let got =
            |a: &str, b: &str, at: Value| settled_direction_of(json!([it(a, json!(3)), it(b, at)]));
        assert_eq!(
            got("left", "accepted", json!(1)).unwrap(),
            [json!("accept"), json!(1)]
        );
        assert_eq!(
            got("left", "left", json!(1)).unwrap(),
            [json!("leave"), json!(0)]
        );
        let mixed = "TypeError: '<' not supported between instances of 'str' and 'int'";
        assert_eq!(got("left", "left", json!("x")).unwrap_err(), mixed);
    }
}
