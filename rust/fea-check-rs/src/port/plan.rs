//! `plan_view`: the stage's sizing of the full-rules mesh in one plain line (PLAN-fea-22), with the words of
//! engines/fea_plan_options (a run's time) and contracts/mesh_machine (where it runs).

use num_bigint::BigInt;
use serde_json::{Map, Value, json};
use turn_rs::port::dicts::{hashable, items_of, py_type};
use turn_rs::port::{as_float, at, commas, is_mapping, py_int};
use vocabulary_rs::port::truthy;

use super::py::{R, count, first_up, get, list_or, shown};

/// The VMs (contracts/mesh_machine MACHINES and SPEED_MACHINE): name and vCPUs.
const MACHINES: [(&str, u32); 6] = [
    ("n2-highmem-8", 8),
    ("n2-highmem-16", 16),
    ("n2-highmem-32", 32),
    ("n2-highmem-64", 64),
    ("m1-ultramem-40", 40),
    ("c2d-standard-32", 32),
];
/// The Cloud Run mesh job's CPUs.
const CLOUD_RUN_CPUS: u32 = 8;
const STAND_KEYS: [&str; 10] = [
    "elements",
    "at_least",
    "where",
    "machine",
    "cpus",
    "cores",
    "memory_gib",
    "standard",
    "minutes",
    "usual_minutes",
];

/// `_elements_words`.
fn elements_words(n: &BigInt, at_least: bool) -> R<String> {
    let said = if *n >= BigInt::from(1_000_000) {
        format!("{:.1} million", as_float(n)? / 1e6)
    } else {
        commas(n)
    };
    Ok(format!(
        "{} {said} elements",
        if at_least { "at least" } else { "about" }
    ))
}

/// `int(v)` where a TypeError or ValueError is "no value".
fn whole(v: &Value) -> R<Option<BigInt>> {
    match py_int(v) {
        Err(e) if e.starts_with("TypeError") || e.starts_with("ValueError") => Ok(None),
        got => got.map(Some),
    }
}

/// fea_plan_options.minutes_words' `one`.
fn one(m: &BigInt) -> R<String> {
    let m = m.clone().max(BigInt::from(1));
    if m < BigInt::from(90) {
        return Ok(if m == BigInt::from(1) {
            "1 minute".into()
        } else {
            format!("{m} minutes")
        });
    }
    Ok(format!("{:.1} hours", as_float(&m)? / 60.0))
}

/// `_time_words`: what a mesh usually takes and its upper end; "" without a time.
fn time_words(minutes: &Value, usual: &Value) -> R<String> {
    let Some(upper) = whole(minutes)? else {
        return Ok(String::new());
    };
    let usual = if usual.is_null() { None } else { whole(usual)? };
    if upper == BigInt::from(0) {
        return Ok(String::new());
    }
    match usual {
        Some(u) if u != BigInt::from(0) && u < upper => Ok(format!(
            "usually about {}, up to {}",
            one(&u)?,
            one(&upper)?
        )),
        _ => Ok(format!("up to about {}", one(&upper)?)),
    }
}

/// `isinstance(v, int) and v > 0` (a bool is an int).
fn positive_int(v: &Value) -> R<bool> {
    Ok(matches!(py_type(v), "int" | "bool") && py_int(v)? > BigInt::from(0))
}

/// contracts/mesh_machine.phrase: where a run meshes, as the user is told it.
fn phrase(d: &Value) -> R<String> {
    if at(d, "where")? != "gce" {
        return Ok("the standard machine".into());
    }
    let named = at(d, "machine")?;
    let listed = MACHINES.iter().find(|m| named == m.0);
    let n = match listed {
        Some(m) => BigInt::from((m.1 / 2).max(1)),
        None => {
            let given = at(d, "cpus")?;
            let cpus = if truthy(&given) {
                whole(&given)?
            } else {
                Some(BigInt::from(CLOUD_RUN_CPUS))
            };
            let cpus = cpus.map_or(BigInt::from(CLOUD_RUN_CPUS), |c| c.max(BigInt::from(1)));
            (cpus / BigInt::from(2)).max(BigInt::from(1))
        }
    };
    let why = at(d, "why")?;
    hashable(&why)?;
    if why == "speed" || why == "speed_fallback" {
        return Ok(format!("a faster machine ({n} cores)"));
    }
    let text = n.to_string();
    let an = text.starts_with('8') || n == BigInt::from(11) || n == BigInt::from(18);
    Ok(format!("{} {n}-core machine", if an { "an" } else { "a" }))
}

/// `_machine_words`.
fn machine_words(row: &Value) -> R<String> {
    if truthy(&at(row, "standard")?) {
        return Ok("the standard machine".into());
    }
    if positive_int(&at(row, "cores")?)? {
        return phrase(row);
    }
    let cpus = at(row, "cpus")?;
    if positive_int(&cpus)? {
        return Ok(format!("a {}-core machine", shown(&cpus)?));
    }
    let gib = at(row, "memory_gib")?;
    if matches!(py_type(&gib), "int" | "float" | "bool") && truthy(&gib) {
        let x = turn_rs::port::number(&gib)?;
        return Ok(format!(
            "a {} GiB machine",
            measured_setup_rs::port::g(x, 6)
        ));
    }
    Ok("a bigger machine".into())
}

/// `int(row.get("elements") or 0)` and `bool(row.get("at_least"))`.
fn elements_of(row: &Value) -> R<(BigInt, bool)> {
    Ok((count(&at(row, "elements")?)?, truthy(&at(row, "at_least")?)))
}

/// `_option`: the full-rules mesh as one option.
fn option(row: &Value) -> R<Value> {
    let (n, at_least) = elements_of(row)?;
    let bits = [
        elements_words(&n, at_least)?,
        machine_words(row)?,
        time_words(&at(row, "minutes")?, &at(row, "usual_minutes")?)?,
    ];
    let words: Vec<&str> = bits
        .iter()
        .map(String::as_str)
        .filter(|b| !b.is_empty())
        .collect();
    let short: Vec<Value> = list_or(&at(row, "short")?)?.into_iter().take(6).collect();
    Ok(
        json!({ "key": "full", "label": "Full accuracy", "words": words.join(" · "), "recommended": true,
               "short": short, "short_kinds": list_or(&at(row, "short_kinds")?)? }),
    )
}

/// `{**v}`: a mapping's items, or Python's TypeError.
fn spread(v: &Value) -> R<Vec<(Value, Value)>> {
    items_of(v).ok_or_else(|| format!("TypeError: '{}' object is not a mapping", py_type(v)))
}

/// `why + ": ..."` for a why that may be no str.
fn concat(why: &Value, rest: &str) -> R<String> {
    match (why, py_type(why)) {
        (Value::String(s), _) => Ok(format!("{s}{rest}")),
        (_, kind @ ("list" | "tuple")) => Err(format!(
            "TypeError: can only concatenate {kind} (not \"str\") to {kind}"
        )),
        (_, kind) => Err(format!(
            "TypeError: unsupported operand type(s) for +: '{kind}' and 'str'"
        )),
    }
}

/// Port of `plan_view`: the stage's sizing as the stage shows it; None before the check started sizing.
pub fn plan_view(facts: &Value) -> R<Option<Value>> {
    let got = get(facts, "fea_plan")?;
    if !is_mapping(&got) {
        return Ok(None);
    }
    if truthy(&at(&got, "sizing")?) {
        let words = "Sizing the mesh... You need not wait: if you proceed first, the run sizes the mesh itself.";
        return Ok(Some(json!({ "state": "sizing", "words": words })));
    }
    if !truthy(&at(&got, "sized")?) {
        let why = at(&got, "why")?;
        let why = if truthy(&why) {
            why
        } else {
            json!("The mesh is sized when it runs")
        };
        let words = concat(
            &why,
            ": the run sizes the mesh itself, without waiting for you.",
        )?;
        return Ok(Some(json!({ "state": "not_sized", "words": words })));
    }
    let full = at(&got, "full")?;
    let mut full = if truthy(&full) { full } else { json!({}) };
    let stand = at(&got, "stand")?;
    if is_mapping(&stand) && truthy(&stand) {
        let mut all = spread(&full)?;
        for (k, v) in spread(&stand)? {
            if !k.as_str().is_some_and(|k| STAND_KEYS.contains(&k)) {
                continue;
            }
            match all.iter_mut().find(|(x, _)| turn_rs::port::equal(x, &k)) {
                Some(slot) => slot.1 = v,
                None => all.push((k, v)),
            }
        }
        if at(&stand, "source")? == "asked" {
            all.retain(|(k, _)| k != "minutes" && k != "usual_minutes");
            let mode = at(&stand, "mode")?;
            let mode = if truthy(&mode) {
                shown(&mode)?
            } else {
                "about".into()
            };
            match all.iter_mut().find(|(k, _)| k == "asked") {
                Some(slot) => slot.1 = json!(mode),
                None => all.push((json!("asked"), json!(mode))),
            }
        }
        full = turn_rs::port::dicts::dict_value(all);
    }
    let options = vec![option(&full)?];
    let (n, at_least) = elements_of(&full)?;
    let mut count = elements_words(&n, at_least)?;
    let asked = at(&full, "asked")?;
    if truthy(&asked) {
        let bound = match shown(&asked)?.as_str() {
            "at_most" => "at most",
            "at_least" => "at least",
            _ => "about",
        };
        let rest = count.split_once(' ').map_or("", |(_, r)| r);
        count = format!("{bound} {rest}, as you asked");
    }
    let standard = full_get(&full, "standard")?.unwrap_or(Value::Bool(true));
    let place = if truthy(&standard) {
        String::new()
    } else {
        format!(" on {}", machine_words(&full)?)
    };
    let when = time_words(&at(&full, "minutes")?, &at(&full, "usual_minutes")?)?;
    let when = if when.is_empty() {
        when
    } else {
        format!(", {when}")
    };
    let words = format!("{}{place}{when}.", first_up(&count));
    let mut out = Map::new();
    for (k, v) in [
        ("state", json!("sized")),
        ("choice", json!(false)),
        ("recommended", json!("full")),
        ("why", json!("")),
        ("options", json!(options)),
        ("words", json!(words)),
    ] {
        out.insert(k.into(), v);
    }
    Ok(Some(Value::Object(out)))
}

/// `full.get(key)` telling a missing key from a None.
fn full_get(full: &Value, key: &str) -> R<Option<Value>> {
    let items = items_of(full).ok_or_else(|| {
        format!(
            "AttributeError: '{}' object has no attribute 'get'",
            py_type(full)
        )
    })?;
    Ok(items.into_iter().find(|(k, _)| k == key).map(|(_, v)| v))
}
