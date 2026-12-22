//! The Rust port of `src/meshpipeline/application/build_details.py`: what an engineer needs about one mesh selected in
//! Compare - its elements, each measure's worst value, limit, share past it and small histogram, its sizes, its time,
//! its mesher, the settings that differ from the other compared builds, the verdict and its files - from real data only.

#![forbid(unsafe_code)]

use build_ledger_data_rs::port::{field_info, setting_keys};
use final_result_rs::port::{review_concerns_of, review_notes_of};
use ground_plane_rs::port::{iterate, type_name};
use serde_json::{Map, Value, json};
use turn_rs::port::{at, equal, int, is_mapping, items, number, py_int, py_str, text_at};
use vocabulary_rs::port::truthy;

type R<T> = Result<T, String>;

/// `MAX_BARS`: the most bars of one measure's histogram in the panel.
const MAX_BARS: usize = 24;

/// `_num`: an int or a finite float as it is, else None.
fn num(v: &Value) -> R<Option<Value>> {
    match type_name(v) {
        "int" if v.is_number() => Ok(Some(v.clone())),
        "int" => {
            let f = number(v)?;
            if f.is_infinite() {
                return Err("OverflowError: int too large to convert to float".into());
            }
            Ok(Some(v.clone()))
        }
        "float" => Ok(number(v)?.is_finite().then(|| v.clone())),
        _ => Ok(None),
    }
}

/// `_put`: `v` under `key` unless it is None, "", [] or {}.
fn put(out: &mut Map<String, Value>, key: &str, v: Value) {
    let empty = match &v {
        Value::Null => true,
        Value::String(s) => s.is_empty(),
        Value::Array(a) => a.is_empty(),
        Value::Object(m) => m.is_empty(),
        _ => false,
    };
    if !empty {
        out.insert(key.into(), v);
    }
}

fn put_some(out: &mut Map<String, Value>, key: &str, v: Option<Value>) {
    put(out, key, v.unwrap_or_default());
}

/// `int(v or 0)`.
fn int_or0(v: &Value) -> R<num_bigint::BigInt> {
    if truthy(v) { py_int(v) } else { Ok(0.into()) }
}

/// `_bars`: the spread's bars, merged pairwise until there are at most `MAX_BARS`.
fn bars(bins: &Value) -> R<Vec<Value>> {
    let mut out: Vec<(f64, f64, num_bigint::BigInt, num_bigint::BigInt)> = Vec::new();
    for b in items(bins)? {
        if !is_mapping(&b) || num(&at(&b, "from")?)?.is_none() || num(&at(&b, "to")?)?.is_none() {
            continue;
        }
        let (from, to) = (number(&at(&b, "from")?)?, number(&at(&b, "to")?)?);
        out.push((
            from,
            to,
            int_or0(&at(&b, "count")?)?,
            int_or0(&at(&b, "past")?)?,
        ));
    }
    while out.len() > MAX_BARS {
        let mut merged = Vec::new();
        for pair in out.chunks(2) {
            let (first, last) = (&pair[0], &pair[pair.len() - 1]);
            let count = pair.iter().map(|b| b.2.clone()).sum();
            let past = pair.iter().map(|b| b.3.clone()).sum();
            merged.push((first.0, last.1, count, past));
        }
        out = merged;
    }
    Ok(out
        .into_iter()
        .map(|(f, t, c, p)| json!({"from": f, "to": t, "count": int(&c), "past": int(&p)}))
        .collect())
}

/// `_worst`: the worst value over the mesh from a colour-by measure's own range.
fn worst(metric: &Value) -> R<Option<Value>> {
    if !truthy(metric) {
        return Ok(None);
    }
    let range = at(metric, "range")?;
    if !is_mapping(&range) {
        return Ok(None);
    }
    match at(metric, "better")?.as_str() {
        Some("high") => num(&at(&range, "min")?),
        Some("low") => num(&at(&range, "max")?),
        _ => Ok(None),
    }
}

/// `x or y`, then `str()`.
fn text_or(first: &Value, then: &Value, last: &str) -> R<String> {
    for v in [first, then] {
        if truthy(v) {
            return py_str(v);
        }
    }
    Ok(last.to_owned())
}

/// Port of `measures_of`: each measure the mesh was counted on.
pub fn measures_of(spreads: Option<Value>, metrics: Option<Value>) -> Result<Vec<Value>, String> {
    let mut by_key: Vec<(String, Value)> = Vec::new();
    for m in items(&metrics.unwrap_or_default())? {
        if is_mapping(&m) && truthy(&at(&m, "key")?) {
            let k = py_str(&at(&m, "key")?)?;
            by_key.retain(|(x, _)| *x != k);
            by_key.push((k, m));
        }
    }
    let spreads = spreads.filter(truthy).unwrap_or_else(|| json!({}));
    let mut out = Vec::new();
    for r in items(&at(&spreads, "measures")?)? {
        if !is_mapping(&r) || !truthy(&at(&r, "measure")?) {
            continue;
        }
        let key = py_str(&at(&r, "measure")?)?;
        let n = int_or0(&at(&r, "n")?)?;
        if n <= 0.into() {
            continue;
        }
        let m = by_key
            .iter()
            .find(|(k, _)| *k == key)
            .map(|(_, m)| m.clone());
        let mm = m.clone().filter(truthy).unwrap_or_else(|| json!({}));
        let mut rec = Map::new();
        rec.insert("key".into(), json!(key));
        rec.insert(
            "label".into(),
            json!(text_or(&at(&r, "label")?, &at(&mm, "label")?, &key)?),
        );
        rec.insert(
            "unit".into(),
            json!(text_or(&at(&r, "unit")?, &at(&mm, "unit")?, "")?),
        );
        rec.insert("n".into(), int(&n));
        put_some(&mut rec, "worst", worst(&m.clone().unwrap_or_default())?);
        let mut limit = num(&at(&r, "limit")?)?;
        if limit.is_none() && m.as_ref().is_some_and(truthy) {
            limit = num(&at(&mm, "limit")?)?;
        }
        if let Some(limit) = limit {
            let past = int_or0(&at(&r, "past")?)?;
            let share = number(&int(&past))? / number(&int(&n))?;
            rec.insert("limit".into(), limit);
            rec.insert("past".into(), int(&past));
            rec.insert("past_share".into(), json!(share));
            put(&mut rec, "past_side", at(&mm, "past")?);
        }
        put(
            &mut rec,
            "bins",
            json!(bars(
                &Some(at(&r, "bins")?).filter(truthy).unwrap_or_default()
            )?),
        );
        out.push(Value::Object(rec));
    }
    Ok(out)
}

/// `(v.get("facts") or {})`.
fn facts_of(v: &Value) -> R<Value> {
    Ok(Some(at(v, "facts")?)
        .filter(truthy)
        .unwrap_or_else(|| json!({})))
}

/// Port of `settings_differ`: the settings `build` recorded whose value differs from another compared build's.
pub fn settings_differ(build: Value, others: Value) -> Result<Vec<Value>, String> {
    let facts = facts_of(&build)?;
    let mut out = Vec::new();
    for k in setting_keys() {
        let mine = at(&facts, k)?;
        if mine.is_null() {
            continue;
        }
        let mut theirs: Vec<(num_bigint::BigInt, Value)> = Vec::new();
        for o in &iterate(&others)? {
            let v = at(&facts_of(o)?, k)?;
            if v.is_null() {
                continue;
            }
            if !iterate(o)?.contains(&json!("number")) {
                return Err("KeyError: 'number'".into());
            }
            let n = py_int(&at(o, "number")?)?;
            match theirs.iter_mut().find(|(x, _)| *x == n) {
                Some(slot) => slot.1 = v,
                None => theirs.push((n, v)),
            }
        }
        if theirs.is_empty() || theirs.iter().all(|(_, v)| equal(v, &mine)) {
            continue;
        }
        theirs.sort_by(|a, b| a.0.cmp(&b.0));
        let info = field_info(k.to_owned())?;
        let others: Map<String, Value> = theirs
            .into_iter()
            .map(|(n, v)| (n.to_string(), v))
            .collect();
        out.push(json!({"key": k, "label": info["label"], "unit": info["unit"], "value": mine, "others": others}));
    }
    Ok(out)
}

/// Port of `verdict_of`: the build's status, the ledger's summary, and the review's own notes and open points.
pub fn verdict_of(build: Value, final_result: Option<Value>) -> Result<Value, String> {
    let mut out = Map::new();
    for (key, field) in [
        ("status", "status"),
        ("words", "status_words"),
        ("summary", "summary"),
    ] {
        put(&mut out, key, json!(text_at(&build, field)?));
    }
    if let Some(fr) = final_result.filter(is_mapping) {
        let said = |all: Vec<String>| {
            json!(
                all.into_iter()
                    .filter(|s| !s.is_empty())
                    .collect::<Vec<_>>()
            )
        };
        put(&mut out, "notes", said(review_notes_of(Some(fr.clone()))?));
        put(&mut out, "concerns", said(review_concerns_of(Some(fr))?));
    }
    Ok(Value::Object(out))
}

/// Port of `details_of`: the panel's record of one build; every section left out when its data is not there.
pub fn details_of(
    build: Value,
    others: Option<Value>,
    spreads: Option<Value>,
    metrics: Option<Value>,
    outputs: Option<Value>,
    final_result: Option<Value>,
) -> Result<Value, String> {
    let facts = facts_of(&build)?;
    if !iterate(&build)?.contains(&json!("number")) {
        return Err("KeyError: 'number'".into());
    }
    let mut out = Map::new();
    out.insert("build".into(), int(&py_int(&at(&build, "number")?)?));
    put(&mut out, "status", json!(text_at(&build, "status")?));
    let mut el = Map::new();
    put(&mut el, "kind", at(&facts, "element_kind")?);
    put(&mut el, "order", at(&facts, "element_order")?);
    put_some(&mut el, "count", num(&at(&facts, "cells")?)?);
    put_some(&mut el, "nodes", num(&at(&facts, "nodes")?)?);
    put(&mut out, "elements", Value::Object(el));
    put(&mut out, "measures", json!(measures_of(spreads, metrics)?));
    let mut size = Map::new();
    for (k, name) in [
        ("size_min_mm", "min_mm"),
        ("size_median_mm", "median_mm"),
        ("size_max_mm", "max_mm"),
    ] {
        put_some(&mut size, name, num(&at(&facts, k)?)?);
    }
    put(&mut out, "size", Value::Object(size));
    let mut time = Map::new();
    put_some(&mut time, "seconds", num(&at(&build, "seconds")?)?);
    let mut steps = Vec::new();
    for s in items(&at(&build, "steps")?)? {
        if is_mapping(&s)
            && truthy(&at(&s, "name")?)
            && let Some(secs) = num(&at(&s, "seconds")?)?
        {
            steps.push(json!({"name": py_str(&at(&s, "name")?)?, "seconds": secs}));
        }
    }
    put(&mut time, "steps", json!(steps));
    put(&mut out, "time", Value::Object(time));
    let mut mesher = Map::new();
    put(&mut mesher, "engine", json!(text_at(&build, "engine")?));
    put(&mut mesher, "volume_mesher", at(&facts, "volume_mesher")?);
    put(&mut out, "mesher", Value::Object(mesher));
    if let Some(others) = others.filter(truthy) {
        put(
            &mut out,
            "differs",
            json!(settings_differ(build.clone(), others)?),
        );
    }
    put(&mut out, "verdict", verdict_of(build, final_result)?);
    let mut files = Vec::new();
    for o in items(&outputs.unwrap_or_default())? {
        if is_mapping(&o) && truthy(&at(&o, "url")?) {
            let mut f = Map::new();
            for k in ["kind", "label", "bytes", "url"] {
                let v = at(&o, k)?;
                if !v.is_null() {
                    f.insert(k.into(), v);
                }
            }
            files.push(Value::Object(f));
        }
    }
    put(&mut out, "files", json!(files));
    Ok(Value::Object(out))
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn a_record_leaves_out_what_is_not_there() {
        let b = json!({"number": 3, "status": "done", "facts": {"cells": 1200, "nodes": 300.0, "size_min_mm": f64::NAN}});
        let got = details_of(b, None, None, None, None, None).unwrap();
        assert_eq!(
            got,
            json!({"build": 3, "status": "done", "elements": {"count": 1200, "nodes": 300.0},
                               "verdict": {"status": "done"}})
        );
        let bins: Vec<Value> = (0..30)
            .map(|i| json!({"from": i, "to": i + 1, "count": 1}))
            .collect();
        assert_eq!(bars(&json!(bins)).unwrap().len(), 15);
    }
}
