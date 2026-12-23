//! The Rust port of `src/meshpipeline/application/build_check_rules.py`: a build's check list worked out from what it
//! carries - Hexera's default limits, the route of a build, each check spec judged on the build's facts, Opus's list
//! made into specs, the build's own study-limit checks judged again, and what the ledger stores for the list.

#![forbid(unsafe_code)]

use build_ledger_record_rs::port::STEP_NAMES;
use display_names_rs::port::{lower, py_space};
use ground_plane_rs::port::{iterate, type_name};
use serde_json::{Value, json};
use turn_rs::port::carry::{answer, call, out_err, point, unlone};
use turn_rs::port::dicts::{dict_value, hashable, items_of, py_dict};
use turn_rs::port::{
    at, commas, equal, int, is_mapping, items, number, py_int, py_str, str_or_empty,
};
use vocabulary_rs::port::truthy;

type R<T> = Result<T, String>;

/// An export's call with Python's lone-surrogate strs (half an emoji, which `json.loads` takes) carried in and back.
fn carried(args: Vec<Value>, f: impl FnOnce(Vec<Value>) -> R<Value>) -> R<Value> {
    let _call = call();
    answer(
        args.into_iter()
            .map(unlone)
            .collect::<R<Vec<_>>>()
            .and_then(f),
    )
}

/// The same for an export whose answer is no value.
fn carried_as<T>(args: Vec<Value>, f: impl FnOnce(Vec<Value>) -> R<T>) -> R<T> {
    let _call = call();
    let got = args
        .into_iter()
        .map(unlone)
        .collect::<R<Vec<_>>>()
        .and_then(f);
    got.map_err(out_err)
}

/// The two arguments of a carried call (a call of one argument: Null, then it).
fn two(mut a: Vec<Value>) -> (Value, Value) {
    let second = a.pop().unwrap_or_default();
    (a.pop().unwrap_or_default(), second)
}
/// One of Hexera's own limits: (field, op, limit, which routes, where the number comes from).
type Limit = (&'static str, &'static str, Value, &'static str, String);

/// `OPS`.
const OPS: [&str; 5] = ["<=", ">=", "<", ">", "=="];
/// `AT_LIMIT`: a value this close to its limit (relative) is AT the limit.
const AT_LIMIT: f64 = 1e-9;
/// `FIELDS`: key -> (name, viewer measure that shows it or None); the unit is never read here.
const FIELDS: [(&str, &str, Option<&str>); 16] = [
    ("cells", "Cells", None),
    ("nodes", "Nodes", None),
    ("worst_shape", "Worst shape", None),
    ("under_floor", "Cells under the shape floor", None),
    ("base_size_mm", "Base size", Some("size")),
    ("growth", "Growth", None),
    ("layers", "Layers", Some("layers")),
    ("first_layer_mm", "First layer", Some("first_layer_mm")),
    ("size_min_mm", "Smallest cell", Some("size")),
    ("size_median_mm", "Median cell", Some("size")),
    ("size_max_mm", "Largest cell", Some("size")),
    ("layer_cover_pct", "Layer cover on walls", Some("layers")),
    ("y_plus_est_max", "Highest y+ estimate", Some("y_plus_est")),
    ("cad_gap_max_mm", "Distance to CAD", Some("cad_gap_mm")),
    (
        "cells_across_min",
        "Cells across the narrowest passage",
        None,
    ),
    ("seconds", "Build time", None),
];
/// `FEA_ENGINES`: the engines whose builds are FEA or shell meshes, by name prefix.
const FEA_ENGINES: [&str; 5] = ["gmsh", "fea", "shell", "netgen_fea", "tetwild"];
/// `STUDY_LIMIT`: the name a study's own limit carries as a check.
const STUDY_LIMIT: &str = " (study limit)";
/// contracts/workspace `Check`'s fields, in their order, and its `CheckResult` words.
const CHECK_FIELDS: [&str; 7] = ["name", "field", "op", "limit", "value", "result", "measure"];
const RESULTS: [&str; 3] = ["passed", "failed", "not_measured"];
/// settings/policy.CELL_BUILD_WITHOUT_ASKING: its variable and its default (settings/inventory).
const CELL_SETTING: &str = "CELL_BUILD_WITHOUT_ASKING";
const CELL_DEFAULT: &str = "20000000";

/// `FIELDS.get(f, (f,))[0]`.
fn field_name(f: &str) -> String {
    FIELDS
        .iter()
        .find(|(k, _, _)| *k == f)
        .map_or_else(|| f.to_owned(), |(_, name, _)| (*name).to_owned())
}

/// `FIELDS.get(f, (0, 0, None))[2]`.
fn field_measure(f: &str) -> Value {
    let found = FIELDS.iter().find(|(k, _, _)| *k == f);
    found
        .and_then(|(_, _, m)| *m)
        .map_or(Value::Null, |m| json!(m))
}

/// `_num`: a finite int or float as a float, else None (an int past a float's range raises in `math.isfinite`).
fn num(v: &Value) -> R<Option<f64>> {
    match type_name(v) {
        "int" => number(v).map(Some),
        "float" => Ok(Some(number(v)?).filter(|x| x.is_finite())),
        _ => Ok(None),
    }
}

/// `_get(obj, key)`: a mapping's `get`, else the attribute, which no JSON value carries.
fn get(obj: &Value, key: &str) -> R<Value> {
    if is_mapping(obj) {
        at(obj, key)
    } else {
        Ok(Value::Null)
    }
}

/// `x or {}` / `x or ()`.
fn or_empty(v: Value, empty: Value) -> Value {
    if truthy(&v) { v } else { empty }
}

/// `int(x) if float(x).is_integer() and abs(x) < 2**53 else x`.
fn whole(x: f64) -> Value {
    if x.fract() == 0.0 && x.abs() < 2f64.powi(53) {
        #[expect(
            clippy::cast_possible_truncation,
            reason = "a whole number under 2**53"
        )]
        let n = x as i64;
        json!(n)
    } else {
        json!(x)
    }
}

/// The one default limit: (field, op, limit, routes, why), the limit read from the setting at each call.
fn limits() -> R<Vec<Limit>> {
    let raw = std::env::var(CELL_SETTING).unwrap_or_else(|_| CELL_DEFAULT.to_owned());
    let most = py_int(&json!(raw))?;
    let why = format!(
        "a flow mesh is built up to {} cells without asking the user ({CELL_SETTING})",
        commas(&most)
    );
    Ok(vec![("cells", "<=", int(&most), "cfd", why)])
}

/// Port of `default_limits` (`src/meshpipeline/application/build_check_rules.py:37`).
pub fn default_limits() -> Result<Value, String> {
    let rows = limits()?.into_iter();
    let rows = rows.map(|(f, op, lim, routes, why)| json!({"$tuple": [f, op, lim, routes, why]}));
    Ok(json!({ "$tuple": rows.collect::<Vec<_>>() }))
}

/// Port of `route_of` (`src/meshpipeline/application/build_check_rules.py:62`).
///
/// `flow` defaults to `False` in the source.
pub fn route_of(engine: Value, flow: bool) -> Result<String, String> {
    carried_as(vec![engine], |a| route(&two(a).1, flow))
}

fn route(engine: &Value, flow: bool) -> R<String> {
    let e = lower(&str_or_empty(engine)?);
    Ok(if e.is_empty() {
        ""
    } else if flow {
        "cfd"
    } else if FEA_ENGINES.iter().any(|f| e.starts_with(f)) {
        "fea"
    } else {
        "cfd"
    }
    .to_owned())
}

/// Port of `is_flow_build` (`src/meshpipeline/application/build_check_rules.py:73`).
pub fn is_flow_build(build: Value) -> Result<bool, String> {
    carried_as(vec![build], |a| flow_build(&two(a).1))
}

fn flow_build(build: &Value) -> R<bool> {
    let layers = STEP_NAMES
        .iter()
        .find(|(k, _)| *k == "layers")
        .map(|(_, n)| *n);
    for st in items(&get(build, "steps")?)? {
        if Some(str_or_empty(&get(&st, "name")?)?.as_str()) == layers {
            return Ok(true);
        }
    }
    Ok(false)
}

/// Port of `defaults_for` (`src/meshpipeline/application/build_check_rules.py:81`).
///
/// `flow` defaults to `False` in the source.
pub fn defaults_for(engine: Value, flow: bool) -> Result<Value, String> {
    carried(vec![engine], |a| defaults(&two(a).1, flow))
}

fn defaults(engine: &Value, flow: bool) -> R<Value> {
    let r = route(engine, flow)?;
    let mut out = Vec::new();
    for (f, op, lim, routes, _why) in limits()? {
        if !r.is_empty() && routes.split(',').any(|x| x == r) {
            out.push(
                json!({"name": field_name(f), "field": f, "op": op, "limit": lim,
                            "measure": field_measure(f)}),
            );
        }
    }
    Ok(Value::Array(out))
}

/// Port of `default_facts` (`src/meshpipeline/application/build_check_rules.py:89`).
pub fn default_facts() -> Result<Value, String> {
    let rows = limits()?.into_iter();
    let rows = rows.map(|(f, op, lim, routes, why)| {
        json!({"field": f, "op": op, "limit": lim, "routes": routes, "why": why})
    });
    Ok(Value::Array(rows.collect()))
}

/// `_passes`.
fn passes(value: f64, op: &str, limit: f64) -> bool {
    let at = (value - limit).abs() <= AT_LIMIT * limit.abs().max(1.0);
    match op {
        "<=" => value <= limit || at,
        ">=" => value >= limit || at,
        "<" => value < limit && !at,
        ">" => value > limit && !at,
        _ => at,
    }
}

/// `evaluate`'s rows.
fn evaluate_rows(specs: &Value, facts: &Value) -> R<Vec<Value>> {
    let facts = or_empty(facts.clone(), json!({}));
    let mut out = Vec::new();
    for s in iterate(specs)? {
        let field = str_or_empty(&at(&s, "field")?)?;
        let op = str_or_empty(&at(&s, "op")?)?;
        let limit = num(&at(&s, "limit")?)?;
        let Some(limit) = limit.filter(|_| !field.is_empty() && OPS.contains(&op.as_str())) else {
            continue;
        };
        let value = num(&at(&facts, &field)?)?;
        let result = match value {
            None => "not_measured",
            Some(v) if passes(v, &op, limit) => "passed",
            Some(_) => "failed",
        };
        let name = at(&s, "name")?;
        let name = if truthy(&name) {
            str_or_empty(&name)?
        } else {
            field_name(&field)
        };
        let measure = at(&s, "measure")?;
        let measure = if measure.is_null() {
            field_measure(&field)
        } else {
            measure
        };
        out.push(json!({"name": name, "field": field, "op": op, "limit": whole(limit),
                        "value": value.map_or(Value::Null, whole), "result": result, "measure": measure}));
    }
    Ok(out)
}

/// Port of `evaluate` (`src/meshpipeline/application/build_check_rules.py:108`).
pub fn evaluate(specs: Value, facts: Value) -> Result<Value, String> {
    carried(vec![specs, facts], |a| {
        let (specs, facts) = two(a);
        evaluate_rows(&specs, &facts).map(Value::Array)
    })
}

/// Port of `clean_specs` (`src/meshpipeline/application/build_check_rules.py:129`).
///
/// `known` defaults to `()` in the source.
pub fn clean_specs(raw: Value, known: Option<Value>) -> Result<Value, String> {
    let given = known.is_some();
    carried(vec![raw, known.unwrap_or_default()], |a| {
        let (raw, known) = two(a);
        clean(&raw, given.then_some(known))
    })
}

fn clean(raw: &Value, known: Option<Value>) -> R<Value> {
    let mut ok_fields: Vec<String> = FIELDS.iter().map(|(k, _, _)| (*k).to_owned()).collect();
    for k in known.map_or(Ok(Vec::new()), |k| iterate(&k))? {
        ok_fields.push(py_str(&k)?);
    }
    // `sorted(set)`: by code point, a carried lone surrogate as the surrogate it stands for
    ok_fields.sort_by_cached_key(|f| f.chars().map(point).collect::<Vec<_>>());
    ok_fields.dedup();
    let (mut kept, mut said) = (Vec::new(), Vec::new());
    let all = raw.as_array().cloned().unwrap_or_default();
    for (i, c) in all.iter().enumerate() {
        if !is_mapping(c) {
            said.push(format!("check {} is not a check", i + 1));
            continue;
        }
        let field = str_or_empty(&at(c, "field")?)?;
        let op = str_or_empty(&at(c, "op")?)?;
        let limit = num(&at(c, "limit")?)?;
        if !ok_fields.contains(&field) {
            let all: Vec<&str> = ok_fields.iter().map(String::as_str).collect();
            said.push(format!(
                "no build carries '{field}': use one of {}",
                all.join(", ")
            ));
            continue;
        }
        if !OPS.contains(&op.as_str()) {
            said.push(format!(
                "'{op}' is not a comparison: use one of {}",
                OPS.join(" ")
            ));
            continue;
        }
        let Some(limit) = limit else {
            said.push(format!("the check on {field} has no number for its limit"));
            continue;
        };
        let given = str_or_empty(&at(c, "name")?)?;
        let name = given.trim_matches(py_space);
        let name = if name.is_empty() {
            field_name(&field)
        } else {
            name.to_owned()
        };
        let measure = at(c, "measure")?;
        let measure = match &measure {
            Value::String(m) if !m.is_empty() => measure,
            _ => field_measure(&field),
        };
        let name: String = name.chars().take(80).collect();
        kept.push(
            json!({"name": name, "field": field, "op": op, "limit": limit, "measure": measure}),
        );
    }
    Ok(json!({ "$tuple": [kept, said] }))
}

/// `_study_specs`: the build's study-limit checks as specs, one the rows already check the same way not repeated.
fn study_specs(build: &Value, rows: &[Value]) -> R<Vec<Value>> {
    let mut have: Vec<(Value, Value, f64)> = Vec::new();
    for r in rows {
        let limit = at(r, "limit")?;
        if matches!(type_name(&limit), "int" | "float") {
            have.push((at(r, "field")?, at(r, "op")?, number(&limit)?));
        }
    }
    let mut out = Vec::new();
    for c in items(&or_empty(get(build, "checks")?, json!([])))? {
        let [name, field, op, limit] = ["name", "field", "op", "limit"].map(|k| get(&c, k));
        let (name, field, op, limit) = (name?, field?, op?, limit?);
        let named = str_or_empty(&name)?.ends_with(STUDY_LIMIT);
        let op_ok = op.as_str().is_some_and(|o| OPS.contains(&o));
        if !(named && truthy(&field) && op_ok && matches!(type_name(&limit), "int" | "float")) {
            continue;
        }
        let key = (field, op, number(&limit)?);
        hashable(&key.0)?;
        let same = |h: &(Value, Value, f64)| equal(&h.0, &key.0) && h.1 == key.1 && h.2 == key.2;
        if have.iter().any(same) {
            continue;
        }
        out.push(
            json!({"name": py_str(&name)?, "field": py_str(&key.0)?, "op": py_str(&key.1)?,
                        "limit": limit, "measure": get(&c, "measure")?}),
        );
        have.push(key);
    }
    Ok(out)
}

/// Port of `check_rows` (`src/meshpipeline/application/build_check_rules.py:189`).
pub fn check_rows(build: Value, own: Value) -> Result<Value, String> {
    carried(vec![build, own], |a| {
        let (build, own) = two(a);
        rows_of(&build, own)
    })
}

fn rows_of(build: &Value, own: Value) -> R<Value> {
    let engine = get(build, "engine")?;
    let flow = flow_build(build)?;
    let specs = if truthy(&own) {
        own
    } else {
        defaults(&engine, flow)?
    };
    let facts = or_empty(get(build, "facts")?, json!({}));
    let mut rows = evaluate_rows(&specs, &facts)?;
    let study = study_specs(build, &rows)?;
    rows.extend(evaluate_rows(&Value::Array(study), &facts)?);
    Ok(Value::Array(rows))
}

/// A `Number` field of `Check` as pydantic's lax int | float reads it: `Refused`, or `Unread` for a str, whose number
/// parsing (pydantic-core's) this port does not carry.
enum Number {
    Kept(Value),
    Refused,
    Unread,
}

fn check_number(v: &Value) -> Number {
    match type_name(v) {
        "bool" => Number::Kept(json!(u8::from(truthy(v)))),
        "int" | "float" => Number::Kept(v.clone()),
        "str" => Number::Unread,
        _ => Number::Refused,
    }
}

/// `Check(**r).model_dump(mode="json")`, or None where the contract refuses the row.
fn as_check(r: &Value) -> R<Option<Value>> {
    let Some(pairs) = items_of(r) else {
        return Ok(None);
    };
    let known = |k: &Value| k.as_str().is_some_and(|k| CHECK_FIELDS.contains(&k));
    if !pairs.iter().all(|(k, _)| known(k)) {
        return Ok(None);
    }
    let given = |name: &str| pairs.iter().find(|(k, _)| k == name).map(|(_, v)| v);
    let text = |name: &str| given(name).filter(|v| v.is_string()).cloned();
    let word = |name: &str, words: &[&str]| {
        text(name).filter(|v| v.as_str().is_some_and(|w| words.contains(&w)))
    };
    let limit = given("limit").map_or(Number::Refused, check_number);
    let value = match given("value") {
        None => Number::Refused,
        Some(Value::Null) => Number::Kept(Value::Null),
        Some(v) => check_number(v),
    };
    let measure = match given("measure") {
        None | Some(Value::Null) => Some(Value::Null),
        Some(m @ Value::String(_)) => Some(m.clone()),
        Some(_) => None,
    };
    let fields = (
        text("name"),
        text("field"),
        word("op", &OPS),
        word("result", &RESULTS),
        measure,
    );
    let (Some(name), Some(field), Some(op), Some(result), Some(measure)) = fields else {
        return Ok(None);
    };
    match (limit, value) {
        (Number::Kept(limit), Number::Kept(value)) => Ok(Some(json!({"name": name, "field": field, "op": op,
            "limit": limit, "value": value, "result": result, "measure": measure}))),
        (Number::Refused, _) | (_, Number::Refused) => Ok(None),
        _ => Err("NotImplementedError: a str limit or value is read by pydantic-core's number parsing, which this \
                  port does not carry"
            .into()),
    }
}

/// `dict(c)`.
fn as_dict(c: &Value) -> R<Value> {
    if matches!(type_name(c), "NoneType" | "bool" | "int" | "float") {
        return Err(format!(
            "TypeError: '{}' object is not iterable",
            type_name(c)
        ));
    }
    Ok(dict_value(py_dict(&Some(c.clone()))?))
}

/// Port of `stored_checks` (`src/meshpipeline/application/build_check_rules.py:201`).
pub fn stored_checks(rows: Value) -> Result<Value, String> {
    carried(vec![rows], |a| stored(&two(a).1))
}

fn stored(rows: &Value) -> R<Value> {
    let all = iterate(rows)?;
    let mut checks = Vec::new();
    for r in &all {
        match as_check(r)? {
            Some(c) => checks.push(c),
            None => {
                return all
                    .iter()
                    .map(as_dict)
                    .collect::<R<Vec<_>>>()
                    .map(Value::Array);
            }
        }
    }
    Ok(Value::Array(checks))
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn a_value_at_its_limit_is_inside_it() {
        assert!(passes(1.0 + 1e-12, "<=", 1.0));
        assert!(!passes(1.0 + 1e-12, ">", 1.0));
        assert!(passes(5.0, "==", 5.0));
        assert!(!passes(5.1, "==", 5.0));
    }

    #[test]
    fn the_route_reads_the_engine_and_the_flow() {
        assert_eq!(route_of(json!("Gmsh"), false).unwrap(), "fea");
        assert_eq!(route_of(json!("gmsh"), true).unwrap(), "cfd");
        assert_eq!(route_of(json!(" gmsh"), false).unwrap(), "cfd");
        assert_eq!(route_of(Value::Null, true).unwrap(), "");
    }

    #[test]
    fn whole_numbers_under_two_to_the_53_come_back_as_ints() {
        assert_eq!(whole(3.0), json!(3));
        assert_eq!(whole(-0.0), json!(0));
        assert_eq!(whole(1.5), json!(1.5));
        assert!(whole(1e16).is_f64());
    }

    #[test]
    fn a_row_the_contract_refuses_leaves_every_row_a_dict() {
        let good = json!({"name": "Cells", "field": "cells", "op": "<=", "limit": 1, "value": true,
                          "result": "passed"});
        let bad = json!({"name": "Cells", "field": "cells", "op": "<=", "limit": 1, "value": 2,
                         "result": "passed", "measure": 5});
        let stored = stored_checks(json!([good.clone()])).unwrap();
        assert_eq!(stored[0]["value"], json!(1));
        assert_eq!(stored[0]["measure"], Value::Null);
        assert_eq!(
            stored_checks(json!([good.clone(), bad.clone()])).unwrap(),
            json!([good, bad])
        );
    }
}
