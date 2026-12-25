//! The Rust port of `src/meshpipeline/application/model_spec_view.py`: the "Your model" panel drawn from a kept
//! reading and the part's facts - the spec with the user's edits on top and its bodies named as the Parts list names
//! them, each row's point and outline on the part, the key of the words a reading was made for, what the plan takes
//! from a held reading, and the record kept when the words are read.

#![forbid(unsafe_code)]

use body_names_rs::port as names;
use display_names_rs::port::lower;
use ground_plane_rs::port::type_name;
use num_bigint::BigInt;
use num_traits::ToPrimitive;
use serde_json::{Map, Value, json};
use sha2::{Digest, Sha256};
use turn_rs::port::dicts::{dict_value, hashable, items_of, marker, py_dict};
use turn_rs::port::{
    as_float, at, at_or, dumps_sorted, equal, is_mapping, items, joined, number, py_str,
    str_or_empty,
};
use vocabulary_rs::port::truthy;

type R<T> = Result<T, String>;

/// `v[key]` of a mapping, with Python's errors.
fn index(v: &Value, key: &str) -> R<Value> {
    let found = items_of(v).ok_or_else(|| match type_name(v) {
        "str" => "TypeError: string indices must be integers, not 'str'".to_owned(),
        t @ ("list" | "tuple") => {
            format!("TypeError: {t} indices must be integers or slices, not str")
        }
        t => format!("TypeError: '{t}' object is not subscriptable"),
    })?;
    match found.into_iter().find(|(k, _)| k.as_str() == Some(key)) {
        Some((_, x)) => Ok(x),
        None => Err(format!("KeyError: '{key}'")),
    }
}

/// `iter(v)`, Python's TypeError for what is not iterable.
fn iterated(v: &Value) -> R<Vec<Value>> {
    let t = type_name(v);
    turn_rs::port::dicts::iterate(v)
        .ok_or_else(|| format!("TypeError: '{t}' object is not iterable"))
}

/// `d[key] = x` on a dict (its other items kept in order).
fn with_item(d: &Value, key: &str, x: Value) -> R<Value> {
    let all = py_dict(&Some(d.clone()))?;
    Ok(dict_value(merged(all, vec![(json!(key), x)])))
}

/// `{**a, **b}`: b's items over a's, a's order first.
fn merged(mut out: Vec<(Value, Value)>, b: Vec<(Value, Value)>) -> Vec<(Value, Value)> {
    for (k, v) in b {
        match out.iter_mut().find(|(x, _)| *x == k) {
            Some(slot) => slot.1 = v,
            None => out.push((k, v)),
        }
    }
    out
}

/// `.items()` of a value that must be a dict.
fn pairs(v: &Value) -> R<Vec<(Value, Value)>> {
    let t = type_name(v);
    items_of(v).ok_or_else(|| format!("AttributeError: '{t}' object has no attribute 'items'"))
}

/// A float as the bindings carry it (NaN and the infinities as markers).
fn float_value(x: f64) -> Value {
    match x {
        _ if x.is_finite() => json!(x),
        _ if x.is_nan() => json!({ "$num": "NaN" }),
        _ => json!({ "$num": if x > 0.0 { "Infinity" } else { "-Infinity" } }),
    }
}

/// A number as Python holds it: an int (a bool too) or a float.
fn num(v: &Value) -> Option<Result<BigInt, f64>> {
    match (marker(v), v) {
        (None, Value::Bool(b)) => Some(Ok(BigInt::from(u8::from(*b)))),
        (None, Value::Number(n)) if n.is_f64() => n.as_f64().map(Err),
        (None, Value::Number(n)) => Some(Ok(n
            .as_i64()
            .map_or_else(|| n.as_u64().unwrap_or(0).into(), BigInt::from))),
        (Some(("$int", Value::String(s))), _) => s.parse().ok().map(Ok),
        (Some(("$num" | "$float", _)), _) => number(v).ok().map(Err),
        _ => None,
    }
}

/// `float(n)` of a number.
fn float_of(n: &Result<BigInt, f64>) -> R<f64> {
    match n {
        Ok(i) => as_float(i),
        Err(f) => Ok(*f),
    }
}

/// `sum(xs)` (CPython 3.12): exact while the items are ints, then floats with Neumaier's compensation (ints within a C
/// long added plainly; past one, plain float additions on), the compensation added when finite and not zero.
fn py_sum(xs: &[Value]) -> R<Result<BigInt, f64>> {
    let (mut whole, mut sum, mut c, mut plain) = (BigInt::from(0), None::<f64>, 0.0f64, false);
    for x in xs {
        let (left, t) = (if sum.is_some() { "float" } else { "int" }, type_name(x));
        let no = || format!("TypeError: unsupported operand type(s) for +: '{left}' and '{t}'");
        match (num(x).ok_or_else(no)?, sum.as_mut()) {
            (Ok(i), None) => whole += i,
            (Err(y), None) => sum = Some(as_float(&whole)? + y),
            (Err(y), Some(s)) if !plain => {
                let t = *s + y;
                c += if s.abs() >= y.abs() {
                    (*s - t) + y
                } else {
                    (y - t) + *s
                };
                *s = t;
            }
            (Err(y), Some(s)) => *s += y,
            (Ok(i), Some(s)) => {
                if i.to_i64().is_none() && !plain && c != 0.0 && c.is_finite() {
                    *s += c;
                }
                plain |= i.to_i64().is_none();
                *s += as_float(&i)?;
            }
        }
    }
    let add = !plain && c != 0.0 && c.is_finite();
    Ok(sum.map_or(Ok(whole), |s| Err(if add { s + c } else { s })))
}

/// `round(x, 3)` of a float (correctly rounded, halves to even on the exact value).
fn round3(x: f64) -> Value {
    let r = format!("{x:.3}").parse().unwrap_or(x);
    float_value(if x.is_finite() { r } else { x })
}

/// `min(xs)` / `max(xs)`: a later value wins only when it compares less (greater); numbers by value, texts by code
/// point, anything else Python's TypeError.
fn extreme(xs: &[Value], greater: bool) -> R<Value> {
    let lt = |a: &Value, b: &Value| -> R<bool> {
        match (num(a), num(b), a, b) {
            (Some(Ok(x)), Some(Ok(y)), _, _) => Ok(x < y),
            (Some(x), Some(y), _, _) => Ok(float_of(&x)? < float_of(&y)?),
            (_, _, Value::String(x), Value::String(y)) => Ok(x.chars().lt(y.chars())),
            _ => Err(String::new()),
        }
    };
    let op = if greater { '>' } else { '<' };
    let what = if greater { "max" } else { "min" };
    let mut best = xs
        .first()
        .ok_or(format!("ValueError: {what}() iterable argument is empty"))?;
    for x in &xs[1..] {
        let wins = if greater { lt(best, x) } else { lt(x, best) };
        let wins = wins.map_err(|_| {
            let (a, b) = (type_name(x), type_name(best));
            format!("TypeError: '{op}' not supported between instances of '{a}' and '{b}'")
        })?;
        best = if wins { x } else { best };
    }
    Ok(best.clone())
}

/// `n - r` / `n + r` of a value and a float, rounded to 3 places.
fn shifted(n: &Value, r: f64, op: char) -> R<Value> {
    let t = type_name(n);
    let no = || format!("TypeError: unsupported operand type(s) for {op}: '{t}' and 'float'");
    let x = float_of(&num(n).ok_or_else(no)?)?;
    Ok(round3(if op == '-' { x - r } else { x + r }))
}

/// The hole group's centres: each a list of three.
fn centres_in(h: &Value) -> R<Vec<Vec<Value>>> {
    let three = |c: Value| c.as_array().filter(|a| a.len() == 3).cloned();
    Ok(items(&at(h, "centres_mm")?)?
        .into_iter()
        .filter_map(three)
        .collect())
}

/// Port of `key_of` (`src/meshpipeline/application/model_spec_view.py:20`).
pub fn key_of(words: Value, facts: Option<Value>) -> Result<String, String> {
    let both = json!({"w": words, "f": facts.unwrap_or(Value::Null)});
    let digest = Sha256::digest(dumps_sorted(&both, true)?.as_bytes());
    let hex: String = digest.iter().map(|b| format!("{b:02x}")).collect();
    Ok(hex[..20].to_owned())
}

/// Port of `_ids` (`src/meshpipeline/application/model_spec_view.py:24`).
pub fn _ids(facts: Option<Value>) -> Result<Vec<String>, String> {
    bodies_of(facts)?
        .iter()
        .map(|b| py_str(&index(b, "id")?))
        .collect()
}

/// Port of `spec_of` (`src/meshpipeline/application/model_spec_view.py:28`).
pub fn spec_of(record: Value, facts: Option<Value>) -> Result<Value, String> {
    let read = at(&record, "read")?;
    let edits = or_list(at(&record, "edits")?);
    let facts = facts.filter(truthy);
    let bodies = facts.clone().map(|f| _ids(Some(f))).transpose()?;
    let spec = spec_edits_rs::port::with_edits(Some(read), edits, bodies, None)?;
    match facts {
        Some(f) => with_body_names(spec, Some(f)),
        None => Ok(spec),
    }
}

/// Port of `file_names` (`src/meshpipeline/application/model_spec_view.py:36`).
pub fn file_names(facts: Option<Value>) -> Result<Value, String> {
    let rows = names::of_rows(Some(at_or(&facts.unwrap_or_default(), "bodies")?))?;
    let mut out = Map::new();
    for (k, v) in items_of(&rows).unwrap_or_default() {
        let n = names::readable(v)?;
        if !n.is_empty() {
            out.insert(py_str(&k)?, json!(n));
        }
    }
    Ok(Value::Object(out))
}

/// Port of `with_body_names` (`src/meshpipeline/application/model_spec_view.py:41`).
pub fn with_body_names(spec: Value, facts: Option<Value>) -> Result<Value, String> {
    let names_ = items_of(&file_names(facts)?).unwrap_or_default();
    if matches!(spec, Value::Null | Value::Bool(_) | Value::Number(_)) {
        return Err(format!(
            "TypeError: '{}' object is not iterable",
            type_name(&spec)
        ));
    }
    let mut out = dict_value(py_dict(&Some(spec))?);
    if names_.is_empty() {
        return Ok(out);
    }
    let named = |id: &str| {
        names_
            .iter()
            .find(|p| p.0.as_str() == Some(id))
            .map(|p| p.1.clone())
    };
    let bodies = at(&out, "bodies")?;
    if truthy(&bodies) {
        let mut kept = Vec::new();
        for (bid, mut b) in pairs(&bodies)? {
            if is_dict(&b)
                && let Some(n) = named(&py_str(&bid)?)
                && names::is_id_said(at(&b, "name")?)?
            {
                b = with_item(&b, "name", n)?;
            }
            kept.push((bid, b));
        }
        out = with_item(&out, "bodies", dict_value(kept))?;
    }
    let of_spec = items_of(&names::of_spec(Some(out.clone()))?).unwrap_or_default();
    let known = dict_value(merged(names_.clone(), of_spec));
    let brief = at(&out, "brief")?;
    let (mut rows, mut changed) = (items(&brief)?, false);
    for r in &mut rows {
        let about = if is_dict(r) {
            at(r, "about")?
        } else {
            Value::Null
        };
        if !is_dict(&about)
            || !equal(&at(&about, "kind")?, &json!("part"))
            || !truthy(&at(&about, "ids")?)
            || !names::is_id_said(at(&about, "name")?)?
        {
            continue;
        }
        let ids = strs(&iterated(&index(&about, "ids")?)?)?;
        let said = json!(names::listed(ids, Some(known.clone()), false)?);
        *r = with_item(r, "about", with_item(&about, "name", said)?)?;
        changed = true;
    }
    if changed {
        let tuple = matches!(marker(&brief), Some(("$tuple", _)));
        let rows = if tuple {
            json!({ "$tuple": rows })
        } else {
            json!(rows)
        };
        out = with_item(&out, "brief", rows)?;
    }
    Ok(out)
}

/// `isinstance(v, dict)`.
fn is_dict(v: &Value) -> bool {
    items_of(v).is_some()
}

/// `[str(x) for x in xs]`.
fn strs(xs: &[Value]) -> R<Vec<String>> {
    xs.iter().map(py_str).collect()
}

/// `v or []`.
fn or_list(v: Value) -> Value {
    if truthy(&v) { v } else { json!([]) }
}

/// The bodies of the facts (`(facts or {}).get("bodies") or []`).
fn bodies_of(facts: Option<Value>) -> R<Vec<Value>> {
    items(&at_or(&facts.unwrap_or_default(), "bodies")?)
}

/// The column `i` of a hole group's centres.
fn column(cs: &[Vec<Value>], i: usize) -> Vec<Value> {
    cs.iter().map(|c| c[i].clone()).collect()
}

/// Port of `centres_of` (`src/meshpipeline/application/model_spec_view.py:61`).
pub fn centres_of(facts: Option<Value>) -> Result<Value, String> {
    let mut out = Map::new();
    for b in bodies_of(facts)? {
        if let Value::Array(sides) = at(&b, "box_mm")?
            && sides.len() == 2
        {
            let (lo, hi) = (iterated(&sides[0])?, iterated(&sides[1])?);
            let mid = |(l, h): (&Value, &Value)| Ok(round3((number(l)? + number(h)?) / 2.0));
            let mid = lo.iter().zip(&hi).map(mid).collect::<R<Vec<_>>>()?;
            out.insert(py_str(&index(&b, "id")?)?, json!(mid));
        }
        for h in items(&at(&b, "holes")?)? {
            let cs = centres_in(&h)?;
            if !cs.is_empty() && truthy(&at(&h, "id")?) {
                let n = cs.len() as f64;
                let mid = (0..3).map(|i| Ok(round3(float_of(&py_sum(&column(&cs, i))?)? / n)));
                let mid = mid.collect::<R<Vec<_>>>()?;
                out.insert(py_str(&index(&h, "id")?)?, json!(mid));
            }
        }
    }
    Ok(Value::Object(out))
}

/// Port of `boxes_of` (`src/meshpipeline/application/model_spec_view.py:76`).
pub fn boxes_of(facts: Option<Value>) -> Result<Value, String> {
    let mut out = Map::new();
    let one = |x: &Value| number(x).map(float_value);
    let floats =
        |v: &Value| -> R<Value> { Ok(json!(iterated(v)?.iter().map(one).collect::<R<Vec<_>>>()?)) };
    for b in bodies_of(facts)? {
        if let Value::Array(sides) = at(&b, "box_mm")?
            && sides.len() == 2
        {
            let both = json!([floats(&sides[0])?, floats(&sides[1])?]);
            out.insert(py_str(&index(&b, "id")?)?, both);
        }
        for h in items(&at(&b, "holes")?)? {
            let cs = centres_in(&h)?;
            if !cs.is_empty() && truthy(&at(&h, "id")?) {
                let d = at(&h, "diameter_mm")?;
                let r = if truthy(&d) { number(&d)? } else { 0.0 } / 2.0;
                let lo = (0..3).map(|i| shifted(&extreme(&column(&cs, i), false)?, r, '-'));
                let lo = lo.collect::<R<Vec<_>>>()?;
                let hi = (0..3).map(|i| shifted(&extreme(&column(&cs, i), true)?, r, '+'));
                let hi = hi.collect::<R<Vec<_>>>()?;
                out.insert(py_str(&index(&h, "id")?)?, json!([lo, hi]));
            }
        }
    }
    Ok(Value::Object(out))
}

/// Port of `_view` (`src/meshpipeline/application/model_spec_view.py:93`).
pub fn _view(record: Value, facts: Option<Value>, status: String) -> Result<Value, String> {
    let spec = spec_of(record.clone(), facts.clone())?;
    let mut parts = Vec::new();
    for b in bodies_of(facts.clone())? {
        let (id, name) = (index(&b, "id")?, at(&b, "name")?);
        parts.push(json!({"id": id, "name": if truthy(&name) { name } else { json!("") }}));
    }
    let edits = items(&at(&record, "edits")?)?;
    let edited = edits
        .iter()
        .filter(|e| is_mapping(e))
        .map(|e| str_or_empty(&at(e, "path")?));
    let edited = edited.collect::<R<Vec<_>>>()?;
    let (centres, boxes) = (centres_of(facts.clone())?, boxes_of(facts)?);
    let (p, e, c, b) = (Some(json!(parts)), Some(edited), Some(centres), Some(boxes));
    let panel = spec_card_rs::port::view(spec.clone(), p, None, e, c, b, None)?;
    let said = spec_card_rs::port::said_anything(Some(spec))?;
    let read = at(&record, "read")?;
    let by = str_or_empty(&at_or(&read, "by")?)?;
    let by_why = str_or_empty(&at_or(&read, "by_why")?)?;
    let head = merged(
        vec![(json!("status"), json!(status))],
        py_dict(&Some(panel))?,
    );
    let tail = vec![
        (json!("said_anything"), json!(said)),
        (json!("by"), json!(by)),
    ];
    let tail = [tail, vec![(json!("by_why"), json!(by_why))]].concat();
    Ok(dict_value(merged(head, tail)))
}

/// Port of `_held` (`src/meshpipeline/application/model_spec_view.py:105`).
pub fn _held(record: Option<Value>) -> Result<bool, String> {
    let record = record.unwrap_or_default();
    Ok(truthy(&record) && is_mapping(&at(&record, "read")?) && truthy(&at(&record, "key")?))
}

/// Port of `treatments_held` (`src/meshpipeline/application/model_spec_view.py:112`).
pub fn treatments_held(record: Value, facts: Option<Value>) -> Result<Vec<String>, String> {
    let kinds = spec_file_rs::port::treatments(Some(spec_of(record, facts)?))?;
    let mut out: Vec<String> = Vec::new();
    for (_, v) in items_of(&kinds).unwrap_or_default() {
        let v = py_str(&v)?;
        if v != "leave_out" && !out.contains(&v) {
            out.push(v);
        }
    }
    out.sort();
    Ok(out)
}

/// Port of `sizes_held` (`src/meshpipeline/application/model_spec_view.py:117`).
pub fn sizes_held(record: Value, facts: Option<Value>) -> Result<Value, String> {
    let spec = spec_of(record, facts)?;
    let kinds = spec_file_rs::port::treatments(Some(spec.clone()))?;
    let bodies = at(&spec, "bodies")?;
    let mut out = Map::new();
    let all = if truthy(&bodies) {
        pairs(&bodies)?
    } else {
        Vec::new()
    };
    for (bid, b) in all {
        let id = py_str(&bid)?;
        let kind = at(&kinds, &id).unwrap_or_default();
        if !is_mapping(&b) || !(equal(&kind, &json!("solid")) || equal(&kind, &json!("solid_hex")))
        {
            continue;
        }
        let size = at(&b, "size_mm")?;
        let size = if truthy(&size) {
            number(&size)
        } else {
            Ok(0.0)
        };
        let v = match size {
            Err(e) if e.starts_with("TypeError") || e.starts_with("ValueError") => continue,
            got => got?,
        };
        if v > 0.0 {
            out.insert(id, float_value(v));
        }
    }
    Ok(Value::Object(out))
}

/// Port of `read_record` (`src/meshpipeline/application/model_spec_view.py:134`).
pub fn read_record(
    record: Value,
    got: Value,
    key: String,
    route: String,
    at: Value,
) -> Result<Value, String> {
    let get = turn_rs::port::at;
    let edits = or_list(get(&record, "edits")?);
    let before = Some(get(&record, "read")?).filter(|r| !r.is_null());
    let edits = spec_edits_rs::port::edits_overtaken(edits, before, Some(got.clone()))?;
    let mut asked = items(&get(&record, "asked")?)?;
    let question = str_or_empty(&get(&got, "question")?)?;
    let mut about: Vec<String> = Vec::new();
    let brief = items(&get(&got, "brief")?)?;
    for r in brief.iter().filter(|r| is_mapping(r)) {
        let kind = at_or(&get(r, "about")?, "kind")?;
        let place = ["part", "feature", "face"]
            .iter()
            .any(|k| equal(&kind, &json!(k)));
        if !place || truthy(&at_or(&get(r, "about")?, "ids")?) || !truthy(&get(r, "quote")?) {
            continue;
        }
        let q = joined(&lower(&str_or_empty(&get(r, "quote")?)?));
        if !about.contains(&q) {
            about.push(q);
        }
    }
    about.sort();
    let mut asked_about = items(&get(&record, "asked_about")?)?;
    let among = |x: &str, xs: &[Value]| xs.iter().any(|y| equal(&json!(x), y));
    let new = !question.is_empty()
        && !among(&question, &asked)
        && !(!about.is_empty() && {
            asked_about.iter().try_for_each(hashable)?;
            about.iter().all(|a| among(a, &asked_about))
        });
    let ask = if new { question } else { String::new() };
    if new {
        asked.push(json!(ask));
        let more: Vec<Value> = about
            .iter()
            .filter(|a| !among(a, &asked_about))
            .map(|a| json!(a))
            .collect();
        asked_about.extend(more);
    }
    let tail = |xs: &[Value], n: usize| json!(xs[xs.len().saturating_sub(n)..]);
    let asked = tail(&asked, 20);
    let mut out =
        json!({"key": key, "read": got, "edits": edits, "asked": asked, "at": at, "route": route});
    if !asked_about.is_empty() {
        out["asked_about"] = tail(&asked_about, 40);
    }
    Ok(json!({ "$tuple": [out, ask] }))
}

/// model_spec_view._MIX_WORDS, RUN_HEX_WHY, RUN_MIX_WHY.
const MIX_WORDS: [(&str, &str); 4] = [
    ("shell", "shell"),
    ("solid", "solid"),
    ("solid_hex", "solid (hex)"),
    ("leave_out", "left out"),
];
const RUN_WHY: [&str; 2] = [
    "you asked for hexahedra; a part that cannot be hexahedra is meshed with tetrahedra",
    "each part is meshed the way your model sets it",
];

/// Port of `for_flow_run` (`src/meshpipeline/application/model_spec_view.py:142`).
pub fn for_flow_run(spec: Option<Value>) -> Result<Option<Value>, String> {
    let Some(spec) = spec.filter(is_mapping) else {
        return Ok(None);
    };
    let left = spec_card_rs::port::left_out(Some(spec.clone()))?;
    let options = at(&spec, "options")?;
    if !truthy(&options) && left.is_empty() {
        return Ok(None);
    }
    let mut out = spec_fields_rs::port::empty()?;
    if truthy(&options) {
        let options = dict_value(py_dict(&Some(index(&spec, "options")?))?);
        out = with_item(&out, "options", options)?;
    }
    if truthy(&at(&spec, "brief")?) {
        out = with_item(&out, "brief", json!(iterated(&index(&spec, "brief")?)?))?;
    }
    if !left.is_empty() {
        let bodies = at(&spec, "bodies")?;
        let bodies = if truthy(&bodies) { bodies } else { json!({}) };
        let mut kept = Map::new();
        for pid in left {
            let name = at_or(&at(&bodies, &pid)?, "name")?;
            kept.insert(pid, json!({"name": name, "treatment": "leave_out"}));
        }
        out = with_item(&out, "bodies", Value::Object(kept))?;
    }
    Ok(Some(out))
}

/// Port of `_named` (`src/meshpipeline/application/model_spec_view.py:199`).
pub fn _named(ids: Value, names: Value) -> Result<String, String> {
    let t = type_name(&ids);
    let all =
        iterated(&ids).map_err(|_| format!("TypeError: object of type '{t}' has no len()"))?;
    if all.len() > 2 {
        return Ok(format!("{} parts", all.len()));
    }
    names::listed(strs(&all)?, Some(names), false)
}

/// Port of `mix_words` (`src/meshpipeline/application/model_spec_view.py:206`).
pub fn mix_words(spec: Option<Value>, facts: Option<Value>) -> Result<String, String> {
    let said = spec_file_rs::port::treated(&spec.unwrap_or_default())?;
    let mut kinds: Vec<&String> = said.iter().map(|(_, t)| t).collect();
    kinds.sort();
    kinds.dedup();
    if !said.iter().any(|(_, t)| t == "shell") || kinds.len() < 2 {
        return Ok(String::new());
    }
    let mut names = Map::new();
    for b in bodies_of(facts)? {
        let name = str_or_empty(&at(&b, "name")?)?;
        names.insert(py_str(&index(&b, "id")?)?, json!(name));
    }
    let kind_of = |i: &str| said.iter().find(|(x, _)| x == i).map(|(_, t)| t.as_str());
    let mut order: Vec<&str> = names
        .keys()
        .map(String::as_str)
        .filter(|i| kind_of(i).is_some())
        .collect();
    order.extend(
        said.iter()
            .map(|(i, _)| i.as_str())
            .filter(|i| !names.contains_key(*i)),
    );
    let mut rows = Vec::new();
    for (kind, word) in MIX_WORDS {
        let ids: Vec<&str> = order
            .iter()
            .copied()
            .filter(|i| kind_of(i) == Some(kind))
            .collect();
        if !ids.is_empty() {
            rows.push(format!(
                "{word}: {}",
                _named(json!(ids), Value::Object(names.clone()))?
            ));
        }
    }
    let text = rows.join("; ");
    Ok(text
        .chars()
        .take(1)
        .flat_map(char::to_uppercase)
        .chain(text.chars().skip(1))
        .collect())
}

/// Port of `run_engine_line` (`src/meshpipeline/application/model_spec_view.py:226`).
pub fn run_engine_line(spec: Option<Value>) -> Result<String, String> {
    let mut kinds: Vec<String> = spec_file_rs::port::treated(&spec.unwrap_or_default())?
        .into_iter()
        .map(|(_, t)| t)
        .filter(|t| t != "leave_out")
        .collect();
    kinds.sort();
    kinds.dedup();
    let words = plan_words_rs::port::plan_engine_words(Some(kinds.clone()))?;
    if words.is_empty() {
        return Ok(String::new());
    }
    let hex = kinds.iter().all(|k| k == "solid_hex" || k == "solid");
    let first: String = words.chars().take(1).flat_map(char::to_uppercase).collect();
    let rest: String = words.chars().skip(1).collect();
    Ok(format!(
        "Mesh engine: {first}{rest} - {}",
        RUN_WHY[usize::from(!hex)]
    ))
}
