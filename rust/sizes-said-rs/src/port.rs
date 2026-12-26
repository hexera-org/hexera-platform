//! The Rust port of `src/meshpipeline/application/sizes_said.py`: the numbers the product already holds about a mesh
//! before it runs, as the plan step says them (`planned_sizes_of`: the check's own sizing over its facts - as
//! size-reads-rs `boxed_facts` reads them through the check's time box -, the bodies' treatments and the plans the
//! sizing kept), with what it imports read as it reads it: `fea_check._elements_words`, `_time_words` over
//! `engines/fea_plan_options.minutes_words`, `_g`, `_ZONE_WORDS` and the sentences. It never raises in Python: what
//! raises inside it is its default here too. Values arrive as the bindings carry them (turn-rs). Refused (the caller
//! hands the request to Python): parts' sizes holding NaN (Python's sort of them depends on where each stands).

#![forbid(unsafe_code)]

use std::cmp::Ordering;

use num_bigint::BigInt;
use num_traits::Zero;
use serde_json::{Map, Value, json};
use turn_rs::port::{as_float, at, commas, equal, int, is_mapping, items, number, py_int, py_str};
use vocabulary_rs::port::truthy;

type R<T> = Result<T, String>;

/// What a refusal says (the caller's `port` reads it as Python's).
const REFUSED: &str = "is not read by this port";

/// `fea_check.PLAN_FACT_KEY`, `PLAN_FULL`; `engines/fea_part_sizes.SCALES["refine"]`, `["coarsen"]`.
const PLAN_FACT_KEY: &str = "fea_plan";
const PLAN_FULL: &str = "full";
const SCALE_REFINE: f64 = 0.5;
const SCALE_COARSEN: f64 = 2.0;
/// `fea_check.SIZES_AT_RUN`, `SIZES_BEING_PLANNED`, `SIZES_FOR_THE_MIX`.
const SIZES_AT_RUN: &str = "The overall element size is worked out from the measured part when the mesh is built; it and the element count are known once the run starts.";
const SIZES_BEING_PLANNED: &str = "The check is still sizing the mesh, so the overall element size and the element count will be on the stage in a moment.";
const SIZES_FOR_THE_MIX: &str = "The check's element count was for every part as a solid; with some parts as shells, the count for the parts as you set them is worked out now and shows on the plan card.";
/// `fea_check._ZONE_WORDS`.
const ZONE_WORDS: [(&str, &str); 11] = [
    ("wall", "the thin walls"),
    ("wall_spot", "thin spots in a wall"),
    ("taper", "the walls that thin towards an edge"),
    ("corner", "the sharp inside corners"),
    ("round", "the rounded edges"),
    ("relief", "the raised or sunk detail"),
    ("fillet", "the fillets"),
    ("hole", "the holes"),
    ("notch", "the notches"),
    ("groove", "the grooves"),
    ("area", "an area you named"),
];

/// A conversion inside `except (TypeError, ValueError)`: None for those two, an OverflowError raised on.
fn caught<T>(got: R<T>) -> R<Option<T>> {
    match got {
        Ok(x) => Ok(Some(x)),
        Err(e) if e.starts_with("TypeError") || e.starts_with("ValueError") => Ok(None),
        Err(e) => Err(e),
    }
}

/// `fea_check._elements_words(n, at_least)`.
fn elements_words(n: &BigInt, at_least: bool) -> R<String> {
    let said = if *n >= BigInt::from(1_000_000) {
        format!("{:.1} million", as_float(n)? / 1e6)
    } else {
        commas(n)
    };
    let bound = if at_least { "at least" } else { "about" };
    Ok(format!("{bound} {said} elements"))
}

/// `minutes_words`'s `one(m)`.
fn one(m: &BigInt) -> R<String> {
    let m = if *m < BigInt::from(1) {
        BigInt::from(1)
    } else {
        m.clone()
    };
    Ok(if m == BigInt::from(1) {
        "1 minute".to_owned()
    } else if m < BigInt::from(90) {
        format!("{m} minutes")
    } else {
        format!("{:.1} hours", as_float(&m)? / 60.0)
    })
}

/// `fea_check._time_words(minutes, usual)`: `minutes_words(int(usual), int(minutes))`, "" for minutes `int()` refuses.
fn time_words(minutes: &Value, usual: &Value) -> R<String> {
    let Some(upper) = caught(py_int(minutes))? else {
        return Ok(String::new());
    };
    let usual = if usual.is_null() {
        None
    } else {
        caught(py_int(usual))?
    };
    Ok(match usual {
        _ if upper.is_zero() => String::new(),
        Some(u) if !u.is_zero() && u < upper => {
            format!("usually about {}, up to {}", one(&u)?, one(&upper)?)
        }
        _ => format!("up to about {}", one(&upper)?),
    })
}

/// `fea_check._g(float(v) * 1e3)`: `float(f"{x:.3g}")`.
fn mm(v: &Value) -> R<f64> {
    let x = number(v)? * 1e3;
    Ok(measured_setup_rs::port::g(x, 3).parse().unwrap_or(x))
}

/// A float as the bindings carry it.
fn float(x: f64) -> Value {
    match x {
        x if x.is_nan() => json!({"$num": "NaN"}),
        x if x.is_infinite() => json!({"$num": if x > 0.0 { "Infinity" } else { "-Infinity" }}),
        x => json!(x),
    }
}

/// `planned_sizes_of` past its `out` and its `try`.
fn sizes(out: &mut Map<String, Value>, facts: &Value, mix: &Value, plans: &Value) -> R<()> {
    let got = if truthy(facts) {
        at(facts, PLAN_FACT_KEY)?
    } else {
        Value::Null
    };
    if !is_mapping(&got) || !truthy(&at(&got, "sized")?) {
        if is_mapping(&got) && truthy(&at(&got, "sizing")?) {
            out.insert("why".into(), json!(SIZES_BEING_PLANNED));
        }
        return Ok(());
    }
    if !mix.is_null() {
        out.insert("why".into(), json!(SIZES_FOR_THE_MIX));
        return Ok(());
    }
    let dict_or_empty = |v: Value| if is_mapping(&v) { v } else { json!({}) };
    let row = dict_or_empty(at(&got, PLAN_FULL)?);
    let plan = dict_or_empty(at(plans, PLAN_FULL)?);
    let elements = at(&row, "elements")?;
    let n = if truthy(&elements) {
        py_int(&elements)?
    } else {
        BigInt::zero()
    };
    if !n.is_zero() {
        let words = elements_words(&n, truthy(&at(&row, "at_least")?))?;
        out.insert("elements".into(), json!(words));
        out.insert("planned".into(), int(&n));
    }
    let element = at(&plan, "element")?;
    let order = if is_mapping(&element) && truthy(&element) {
        at(&element, "order")?
    } else {
        Value::Null
    };
    if truthy(&order) {
        out.insert("element_order".into(), int(&py_int(&order)?));
    }
    let t = time_words(&at(&row, "minutes")?, &at(&row, "usual_minutes")?)?;
    if !t.is_empty() {
        out.insert("time".into(), json!(t));
    }
    let base = at(&plan, "base_size_m")?;
    if truthy(&base) {
        out.insert("coarsest_mm".into(), float(mm(&base)?));
    }
    let mut zones = Vec::new();
    for z in items(&at(&plan, "zones")?)? {
        if is_mapping(&z) && truthy(&at(&z, "size_m")?) {
            zones.push((equal(&at(&z, "kind")?, &json!("part")), z));
        }
    }
    let mut parts = Vec::new();
    for (_, z) in zones.iter().filter(|(part, _)| *part) {
        parts.push(mm(&at(z, "size_m")?)?);
    }
    if parts.iter().any(|p| p.is_nan()) {
        return Err(format!("parts' sizes holding NaN {REFUSED}"));
    }
    // (`sorted`: stable, equal sizes - a zero and a minus zero - kept in their order)
    parts.sort_by(|a, b| a.partial_cmp(b).unwrap_or(Ordering::Equal));
    if let [first, .., last] = parts.as_slice() {
        out.insert("parts_mm".into(), json!([float(*first), float(*last)]));
    }
    // `min(..., key=float(z["size_m"]), default=None)`: the first no later one is below
    let mut fine: Option<(f64, &Value)> = None;
    for (_, z) in zones.iter().filter(|(part, _)| !*part) {
        let key = number(&at(z, "size_m")?)?;
        if fine.is_none_or(|(best, _)| key < best) {
            fine = Some((key, z));
        }
    }
    if let Some((_, z)) = fine {
        out.insert("finest_mm".into(), float(mm(&at(z, "size_m")?)?));
        let kind = at(z, "kind")?;
        let name = if truthy(&kind) {
            py_str(&kind)?
        } else {
            String::new()
        };
        let said = match ZONE_WORDS.iter().find(|(k, _)| *k == name) {
            Some((_, w)) => (*w).to_owned(),
            None => format!("the {}s", py_str(&kind)?),
        };
        out.insert("finest_where".into(), json!(said));
    }
    if out.contains_key("elements") || out.contains_key("coarsest_mm") {
        out.insert("known".into(), json!(true));
        out.insert("before_requirements".into(), json!(true));
        out.shift_remove("why");
    }
    Ok(())
}

/// Port of `planned_sizes_of` (`src/meshpipeline/application/sizes_said.py`).
pub fn planned_sizes_of(facts: Option<Value>, mix: Value, plans: Value) -> Result<Value, String> {
    let step = json!({"finer": SCALE_REFINE, "coarser": SCALE_COARSEN});
    let mut out = Map::new();
    out.insert("known".into(), json!(false));
    out.insert("step".into(), step.clone());
    out.insert("why".into(), json!(SIZES_AT_RUN));
    match sizes(&mut out, &facts.unwrap_or_default(), &mix, &plans) {
        Ok(()) => Ok(Value::Object(out)),
        Err(e) if e.contains(REFUSED) => Err(e),
        Err(_) => Ok(json!({"known": false, "step": step, "why": SIZES_AT_RUN})),
    }
}
