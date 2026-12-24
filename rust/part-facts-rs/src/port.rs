//! The Rust port of `src/meshpipeline/agents/intake/part_facts.py`: the part's facts for a reply - each body trimmed
//! for a reply, the reply's part facts put together, and what the stored check measured of the shape (its features by
//! kind, the panel's thinnest wall with its face, through reply-note-rs `face_words`).

#![forbid(unsafe_code)]

use num_bigint::BigInt;
use serde_json::{Value, json};
use turn_rs::port::carry::{call, out_err, relone, unlone};
use turn_rs::port::dicts::{dict_value, items_of, iterate, py_type};
use turn_rs::port::{at, either, int, is_mapping, items, number, py_int, py_str};
use vocabulary_rs::port::truthy;

type R<T> = Result<T, String>;

/// cad/fea_measure.FACT_KEY: the FEA measurement on the check's facts.
const MEASURE: &str = "fea_measure";

/// An export's answer: its arguments' lone surrogates carried, its value and error handed back as Python's.
fn go(f: impl FnOnce() -> R<Value>) -> Result<Value, String> {
    let _call = call();
    f().map(relone).map_err(out_err)
}

/// A float as the bindings carry it (NaN and the infinities as markers).
fn fv(x: f64) -> Value {
    if x.is_nan() {
        json!({"$num": "NaN"})
    } else if x.is_infinite() {
        json!({"$num": if x > 0.0 { "Infinity" } else { "-Infinity" }})
    } else {
        json!(x)
    }
}

/// `round(x, n)` of a float: the correctly rounded decimal, halves to even, read back.
fn round_to(x: f64, n: usize) -> f64 {
    if x.is_finite() {
        format!("{x:.n$}").parse().unwrap_or(x)
    } else {
        x
    }
}

/// `v[key]` for a str key.
fn item(v: &Value, key: &str) -> R<Value> {
    if let Some(items) = items_of(v) {
        let found = items.into_iter().find(|(k, _)| k.as_str() == Some(key));
        return found
            .map(|(_, x)| x)
            .ok_or_else(|| format!("KeyError: '{key}'"));
    }
    Err(match py_type(v) {
        kind @ ("list" | "tuple") => {
            format!("TypeError: {kind} indices must be integers or slices, not str")
        }
        "str" => "TypeError: string indices must be integers, not 'str'".into(),
        "bytes" => "TypeError: byte indices must be integers or slices, not str".into(),
        kind => format!("TypeError: '{kind}' object is not subscriptable"),
    })
}

/// `key in v` for a str key.
fn holds(v: &Value, key: &str) -> R<bool> {
    if let Some(items) = items_of(v) {
        return Ok(items.iter().any(|(k, _)| k.as_str() == Some(key)));
    }
    match (turn_rs::port::dicts::marker(v), v) {
        (Some(("$tuple" | "$set", Value::Array(a))), _) | (None, Value::Array(a)) => {
            Ok(a.iter().any(|x| x.as_str() == Some(key)))
        }
        (None, Value::String(s)) => Ok(s.contains(key)),
        _ => Err(format!(
            "TypeError: argument of type '{}' is not iterable",
            py_type(v)
        )),
    }
}

/// `isinstance(v, (int, float))`.
fn is_number(v: &Value) -> bool {
    matches!(py_type(v), "int" | "float" | "bool")
}

/// `min(xs)` of floats as Python takes it: the first unless a later one compares less.
fn py_min(xs: &[f64]) -> f64 {
    xs.iter().fold(xs[0], |m, &x| if x < m { x } else { m })
}

/// One body of `fact_bodies`.
fn body_row(b: &Value) -> R<Value> {
    let mut row = vec![(json!("name"), json!(either(b, "name", "id")?))];
    let mut sizes: Option<Vec<f64>> = None;
    if truthy(&at(b, "size_mm")?) {
        let mut got = Vec::new();
        for v in items(&item(b, "size_mm")?)? {
            if is_number(&v) {
                got.push(round_to(number(&v)?, 2));
            }
        }
        let shown = got.iter().map(|x| fv(*x)).collect();
        row.push((json!("size_mm"), Value::Array(shown)));
        sizes = Some(got);
    }
    if truthy(&at(b, "thickness_mm")?) {
        match number(&item(b, "thickness_mm")?) {
            Ok(t) => {
                let wall = round_to(t, 3);
                let thin = match &sizes {
                    Some(s) if !s.is_empty() => wall < 0.999 * py_min(s),
                    _ => true,
                };
                if thin {
                    row.push((json!("typical_wall_mm"), fv(wall)));
                }
            }
            Err(e) if e.starts_with("TypeError: ") || e.starts_with("ValueError: ") => {}
            Err(e) => return Err(e),
        }
    }
    if truthy(&at(b, "thin_axis")?) {
        row.push((json!("thin_along"), item(b, "thin_axis")?));
    }
    let mut holes = Vec::new();
    for h in items(&at(b, "holes")?)? {
        if is_mapping(&h) && truthy(&at(&h, "diameter_mm")?) {
            holes.push(json!({"diameter_mm": at(&h, "diameter_mm")?, "count": at(&h, "count")?}));
        }
    }
    if !holes.is_empty() {
        holes.truncate(8);
        row.push((json!("holes"), Value::Array(holes)));
    }
    if truthy(&at(b, "bore_diameters_mm")?) {
        let mut bores = ground_plane_rs::port::iterate(&item(b, "bore_diameters_mm")?)?;
        bores.truncate(8);
        row.push((json!("bores_mm"), Value::Array(bores)));
    }
    Ok(dict_value(row))
}

/// Port of `fact_bodies`: what the geometry check measured of each of the model's first six bodies, for a reply.
pub fn fact_bodies(got: Value) -> Result<Value, String> {
    go(|| {
        let all = items(&at(&unlone(got)?, "bodies")?)?;
        let bodies = all.iter().take(6).filter(|b| is_mapping(b)).map(body_row);
        Ok(Value::Array(bodies.collect::<R<_>>()?))
    })
}

/// `{**a, **b}` for the merge's second mapping: its items, or Python's TypeError.
fn spread(v: &Value) -> R<Vec<(Value, Value)>> {
    items_of(v).ok_or_else(|| format!("TypeError: '{}' object is not a mapping", py_type(v)))
}

/// `d[key] = v` (a str key already there keeps its place; the merged mapping's other keys are its own).
fn put(d: &mut Vec<(Value, Value)>, key: Value, v: Value) {
    let slot = key
        .as_str()
        .and_then(|s| d.iter_mut().find(|(k, _)| k.as_str() == Some(s)));
    match slot {
        Some(slot) => slot.1 = v,
        None => d.push((key, v)),
    }
}

/// Port of `part_facts_from`: the reply's part facts put together.
pub fn part_facts_from(
    got: Value,
    bodies: Value,
    extra: Value,
    seen: Option<Value>,
) -> Result<Value, String> {
    go(|| {
        let (got, bodies, extra) = (unlone(got)?, unlone(bodies)?, unlone(extra)?);
        let seen = unlone(seen.unwrap_or_default())?;
        if !truthy(&bodies) {
            let mut out = Vec::new();
            if truthy(&seen) {
                out.push((json!("seen"), seen));
            }
            for k in ["the_file", "mostly_loose_surfaces", "edges_and_loose_faces"] {
                if truthy(&at(&extra, k)?) {
                    put(&mut out, json!(k), item(&extra, k)?);
                }
            }
            return Ok(dict_value(out));
        }
        let all = at(&got, "bodies")?;
        let no_len = |_| format!("TypeError: object of type '{}' has no len()", py_type(&all));
        let count = items(&all).map_err(no_len)?.len();
        let mut out = vec![
            (json!("bodies"), bodies.clone()),
            (json!("body_count"), json!(count)),
        ];
        let mut typical = false;
        for b in iterate(&bodies)
            .ok_or_else(|| format!("TypeError: '{}' object is not iterable", py_type(&bodies)))?
        {
            if holds(&b, "typical_wall_mm")? {
                typical = true;
                break;
            }
        }
        if typical {
            out.push((
                json!("typical_wall_is"),
                json!("the body's typical (middle) wall thickness - not its thinnest"),
            ));
        }
        if truthy(&seen) {
            out.push((json!("seen"), seen));
        }
        for (k, v) in spread(&extra)? {
            put(&mut out, k, v);
        }
        Ok(dict_value(out))
    })
}

/// Port of `measured_facts`: the stored check's features by kind with their names, and the panel's thinnest wall.
pub fn measured_facts(check: Value, seen: Option<Value>) -> Result<Value, String> {
    go(|| {
        let check = unlone(check)?;
        let seen = unlone(seen.unwrap_or_default())?;
        let mut out = Vec::new();
        let mut kinds: Vec<(String, BigInt)> = Vec::new();
        let mut names = Vec::new();
        let table = if truthy(&seen) {
            at(&seen, "table")?
        } else {
            Value::Null
        };
        for r in items(&table)? {
            if is_mapping(&r) && truthy(&at(&r, "feature")?) {
                let kind = at(&r, "kind")?;
                let k = if truthy(&kind) {
                    py_str(&kind)?
                } else {
                    "feature".to_owned()
                };
                let c = at(&r, "count")?;
                let n = if truthy(&c) {
                    py_int(&c)?
                } else {
                    BigInt::from(1)
                };
                match kinds.iter_mut().find(|(have, _)| *have == k) {
                    Some(slot) => slot.1 += n,
                    None => kinds.push((k, n)),
                }
                if truthy(&at(&r, "name")?) && names.len() < 12 {
                    names.push(json!(py_str(&item(&r, "name")?)?));
                }
            }
        }
        if !kinds.is_empty() {
            let by_kind = kinds.iter().map(|(k, n)| (json!(k), int(n))).collect();
            out.push((json!("features_by_kind"), dict_value(by_kind)));
            out.push((json!("feature_names"), Value::Array(names)));
        }
        let facts = at(&check, "facts")?;
        let facts = if truthy(&facts) { facts } else { json!({}) };
        let rec = at(&facts, MEASURE)?;
        if is_mapping(&rec) {
            let got = at(&rec, "thickness")?;
            let thick = if is_mapping(&got) { got } else { json!({}) };
            if !at(&thick, "min_mm")?.is_null() {
                let mut wall = vec![(
                    json!("mm"),
                    fv(round_to(number(&item(&thick, "min_mm")?)?, 2)),
                )];
                if truthy(&at(&thick, "face")?) {
                    let face = py_str(&item(&thick, "face")?)?;
                    wall.push((
                        json!("where"),
                        json!(reply_note_rs::port::face_words(face)?),
                    ));
                }
                wall.push((
                    json!("measured"),
                    json!("the part check's wall measurement, as the part panel shows it"),
                ));
                out.push((json!("thinnest_wall"), dict_value(wall)));
            }
        }
        Ok(dict_value(out))
    })
}
