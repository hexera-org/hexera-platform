//! The Rust port of `src/meshpipeline/application/build_slots.py`: which mesh of its family or study a build is, which
//! try at it, its name and a rebuild's reason, read from the family's plan and the study's rounds.

#![forbid(unsafe_code)]

use std::collections::BTreeMap;
use std::sync::OnceLock;

use engine_text_rs::port::{compile, sub, translate};
use fancy_regex::Regex;
use ground_plane_rs::port::{iterate, type_name};
use num_bigint::BigInt;
use said_kind_rs::port::{capital, get};
use serde_json::{Map, Value, json};
use turn_rs::port::{equal, int, number as float, py_int, py_str};
use unit_clarification_rs::port::py_dict;
use vocabulary_rs::port::{str_or_empty, truthy};

/// `FIELDS`: what is added to a build row.
const FIELDS: [&str; 5] = ["slot", "try", "slot_name", "study_kind", "why"];

/// `v.get(key)`, None where the key is not there.
fn at(v: &Value, key: &str) -> Result<Value, String> {
    let held = get(v, key).ok_or_else(|| {
        format!(
            "AttributeError: '{}' object has no attribute 'get'",
            type_name(v)
        )
    })?;
    Ok(held.cloned().unwrap_or_default())
}

/// `v or []`, as the items `for` gives.
fn items(v: &Value) -> Result<Vec<Value>, String> {
    if truthy(v) {
        iterate(v)
    } else {
        Ok(Vec::new())
    }
}

/// `dict(b)`: a build row, its keys words.
fn row(b: &Value) -> Result<Map<String, Value>, String> {
    if b.is_null()
        || !truthy(b)
            && !matches!(
                type_name(b),
                "dict" | "list" | "tuple" | "str" | "set" | "bytes"
            )
    {
        return Err(format!(
            "TypeError: '{}' object is not iterable",
            type_name(b)
        ));
    }
    let pairs = py_dict(&Some(b.clone()))?;
    pairs
        .into_iter()
        .map(|(k, v)| Ok((py_str(&k)?, v)))
        .collect()
}

/// `row["number"]` as an int.
fn number(row: &Map<String, Value>) -> Result<BigInt, String> {
    py_int(row.get("number").ok_or("KeyError: 'number'")?)
}

/// `_round_whys`: the reason of each round.
fn round_whys(study: &Value) -> Result<BTreeMap<BigInt, String>, String> {
    let mut out = BTreeMap::new();
    for r in items(&at(study, "rounds")?)? {
        let n = at(&r, "n")?;
        if !n.is_null() {
            out.insert(py_int(&n)?, str_or_empty(&at(&r, "why")?)?);
        }
    }
    Ok(out)
}

/// Each build a family's plan names: its mesh, its try and the mesh's name.
fn planned(plan: &Value) -> Result<BTreeMap<BigInt, (usize, usize, String)>, String> {
    let mut out = BTreeMap::new();
    for (i, m) in iterate(plan)?.iter().enumerate() {
        let earlier = at(m, "earlier")?;
        // `[*earlier, …]` names the value it cannot unpack in its own words
        let refused = |_| {
            format!(
                "TypeError: Value after * must be an iterable, not {}",
                type_name(&earlier)
            )
        };
        let mut tries = items(&earlier).map_err(refused)?;
        tries.push(at(m, "build")?);
        tries.retain(truthy);
        for (k, n) in tries.iter().enumerate() {
            out.insert(py_int(n)?, (i, k + 1, str_or_empty(&at(m, "role")?)?));
        }
    }
    Ok(out)
}

/// Port of `place`: the rows with `FIELDS` set, each a new dict in the order given.
pub fn place(builds: Value, studies: Value, plans: Value) -> Result<Value, String> {
    let mut rows = Vec::new();
    for b in iterate(&builds)? {
        rows.push(row(&b)?);
    }
    let mut by_id = BTreeMap::new();
    for s in items(&studies)? {
        by_id.insert(py_str(&at(&s, "id")?)?, s);
    }
    let mut in_study: Vec<(String, Vec<usize>)> = Vec::new();
    for (i, r) in rows.iter_mut().enumerate() {
        for k in FIELDS {
            r.entry(k).or_insert(Value::Null);
        }
        let Some(study) = r.get("study_id").filter(|s| truthy(s)) else {
            continue;
        };
        let sid = py_str(study)?;
        match in_study.iter_mut().find(|(s, _)| *s == sid) {
            Some((_, mine)) => mine.push(i),
            None => in_study.push((sid, vec![i])),
        }
    }
    for (sid, mine) in in_study {
        let plan = get(&plans, &sid).flatten().cloned();
        let study = match (by_id.remove(&sid), &plan) {
            // its record was not read: unplaced, never guessed
            (None, None) => continue,
            (st, _) => st.unwrap_or_else(|| json!({})),
        };
        let mut kind = str_or_empty(&at(&study, "kind")?)?;
        if kind.is_empty() {
            kind = if plan.is_some() { "family" } else { "study" }.into();
        }
        let whys = round_whys(&study)?;
        for &i in &mine {
            rows[i].insert("study_kind".into(), json!(kind));
        }
        if kind != "family" {
            let mut order = Vec::new();
            for &i in &mine {
                order.push((number(&rows[i])?, i));
            }
            order.sort();
            for (slot, (_, i)) in order.into_iter().enumerate() {
                rows[i].insert("slot".into(), json!(slot));
                rows[i].insert("try".into(), json!(1));
            }
            continue;
        }
        let Some(plan) = plan.filter(truthy) else {
            continue;
        };
        let named = planned(&plan)?;
        for i in mine {
            let Some((slot, nth, name)) = named.get(&number(&rows[i])?) else {
                continue;
            };
            rows[i].insert("slot".into(), json!(slot));
            rows[i].insert("try".into(), json!(nth));
            rows[i].insert("slot_name".into(), json!(name));
            let round = rows[i].get("round").filter(|r| *nth > 1 && !r.is_null());
            if let Some(round) = round {
                let why = whys.get(&py_int(round)?).filter(|w| !w.is_empty());
                rows[i].insert("why".into(), json!(why));
            }
        }
    }
    Ok(rows.into_iter().map(Value::Object).collect())
}

// ------------------------------------------------------------------------------------------- the picker's names
/// `_int`: a whole number, however it is held.
fn whole(v: &Value) -> Result<Option<BigInt>, String> {
    let held = match type_name(v) {
        "int" => true,
        "float" => float(v).is_ok_and(|x| x.is_finite() && x.fract() == 0.0),
        _ => false,
    };
    held.then(|| py_int(v)).transpose()
}

/// `_num`: a number, 0 for what is none.
fn num(v: &Value) -> Result<f64, String> {
    match float(v) {
        _ if matches!(type_name(v), "bool" | "NoneType") => Ok(0.0),
        Err(e) if e.starts_with("OverflowError") => Err(e),
        x => Ok(x.unwrap_or(0.0)),
    }
}

/// One mesh's tries, oldest first, each with its number.
type Tries = Vec<(BigInt, Value)>;

/// `_slots`: a family's or study's meshes by name; a mesh is its last try.
fn slots(mut rows: Tries, family: bool) -> Result<Vec<(String, Tries)>, String> {
    rows.sort_by(|a, b| a.0.cmp(&b.0));
    let mut by_slot: BTreeMap<BigInt, Tries> = BTreeMap::new();
    let mut loose = Vec::new();
    for (n, r) in rows {
        match whole(&at(&r, "slot")?)? {
            Some(slot) => by_slot.entry(slot).or_default().push((n, r)),
            None => loose.push((n, r)),
        }
    }
    // a family's mesh its plan has not placed is not shown, beside one that is placed
    if !family || by_slot.is_empty() {
        let last = by_slot.last_key_value().map(|(slot, _)| slot + 1);
        let from = last.unwrap_or_default();
        for (i, one) in loose.into_iter().enumerate() {
            by_slot.insert(&from + i, vec![one]);
        }
    }
    let mut out = Vec::new();
    for (i, tries) in by_slot.into_values().enumerate() {
        let mut keyed = Vec::new();
        for (n, r) in tries {
            keyed.push((num(&at(&r, "try")?)?, n, r));
        }
        keyed.sort_by(|a, b| {
            a.0.partial_cmp(&b.0)
                .unwrap_or(std::cmp::Ordering::Equal)
                .then(a.1.cmp(&b.1))
        });
        let mut named = String::new();
        for (_, _, r) in &keyed {
            if named.is_empty() {
                named = capital(&str_or_empty(&at(r, "slot_name")?)?);
            }
        }
        if !family || named.is_empty() {
            named = format!("Mesh {}", i + 1);
        }
        out.push((named, keyed.into_iter().map(|(_, n, r)| (n, r)).collect()));
    }
    Ok(out)
}

/// The builds made together: a single mesh, or a family's or study's meshes.
struct Group {
    /// The study's id, none for a single mesh.
    study: Option<Value>,
    family: bool,
    rows: Tries,
}

/// Port of `picker_names`: the build picker's name of every build row, by its ledger number.
pub fn picker_names(rows: Value, studies: Option<Value>) -> Result<Value, String> {
    let mut kinds = BTreeMap::new();
    for s in items(&studies.unwrap_or_default())?
        .iter()
        .filter(|s| truthy(s))
    {
        kinds.insert(py_str(&at(s, "id")?)?, at(s, "kind")?);
    }
    let mut groups: Vec<Group> = Vec::new();
    for r in items(&rows)?.into_iter().filter(truthy) {
        let Some(n) = whole(&at(&r, "number")?)? else {
            continue;
        };
        let (study, said) = (at(&r, "study_id")?, at(&r, "study_kind")?);
        if !truthy(&study) {
            let rows = vec![(n, r)];
            groups.push(Group {
                study: None,
                family: false,
                rows,
            });
            continue;
        }
        if let kind @ ("list" | "dict" | "set") = type_name(&study) {
            return Err(format!("TypeError: unhashable type: '{kind}'"));
        }
        let same = |g: &&mut Group| g.study.as_ref().is_some_and(|s| equal(s, &study));
        match groups.iter_mut().find(same) {
            Some(g) => {
                g.rows.push((n, r));
                if truthy(&said) {
                    g.family = said == "family";
                }
            }
            None => {
                let known = kinds.get(&py_str(&study)?).cloned().unwrap_or_default();
                let family = if truthy(&said) { said } else { known } == "family";
                groups.push(Group {
                    study: Some(study),
                    family,
                    rows: vec![(n, r)],
                });
            }
        }
    }
    groups.sort_by_key(|g| g.rows.iter().map(|(n, _)| n.clone()).min());
    let mut names: Vec<(BigInt, Value)> = Vec::new();
    let mut name = |(n, r): &(BigInt, Value), said: String| -> Result<(), String> {
        if !names.iter().any(|(k, _)| k == n) {
            names.push((n.clone(), json!([at(r, "number")?, said])));
        }
        Ok(())
    };
    for (k, g) in groups.into_iter().enumerate() {
        let base = format!("Build {}", k + 1);
        if g.study.is_none() {
            name(&g.rows[0], base)?;
            continue;
        }
        for (mesh, tries) in slots(g.rows, g.family)? {
            let Some((last, earlier)) = tries.split_last() else {
                continue;
            };
            name(last, format!("{base} · {mesh}"))?;
            for (i, t) in earlier.iter().enumerate() {
                let nth = py_int(&json!(num(&at(&t.1, "try")?)?))?;
                let nth = if nth == BigInt::ZERO {
                    BigInt::from(i + 1)
                } else {
                    nth
                };
                name(t, format!("{base} · {mesh}, try {nth}"))?;
            }
        }
    }
    let pairs: Vec<Value> = names.into_iter().map(|(_, pair)| pair).collect();
    Ok(if pairs.is_empty() {
        json!({})
    } else {
        json!({ "$dict": pairs })
    })
}

/// Port of `said`: a ledger row's name in a sentence, "the build" when it has none.
pub fn said(names: Value, n: Value, start: bool) -> Result<String, String> {
    let mut k = whole(&n)?;
    if k.is_none() {
        k = match py_int(&n) {
            Err(e) if e.starts_with("OverflowError") => return Err(e),
            k => k.ok(),
        };
    }
    if let Some(k) = k {
        // (its own error for what is no mapping)
        at(&names, "")?;
        let held = py_dict(&Some(names))?;
        let name = held.into_iter().find(|(have, _)| equal(&int(&k), have));
        if let Some((_, name)) = name.filter(|(_, name)| truthy(name)) {
            return py_str(&name);
        }
    }
    Ok(if start { "The build" } else { "the build" }.into())
}

/// Port of `this_build`: a reason that names a build by its ledger number, fit for the window that shows it.
pub fn this_build(text: Value, say: String) -> Result<String, String> {
    static LEDGER_REF: OnceLock<Regex> = OnceLock::new();
    let named = LEDGER_REF.get_or_init(|| compile(&translate(r"\b([Bb])uild #\d+\b", false)));
    Ok(sub(named, &str_or_empty(&text)?, |m| {
        if m.get(1).is_some_and(|b| b.as_str() == "B") {
            capital(&say)
        } else {
            say.clone()
        }
    }))
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn a_familys_rebuild_is_the_second_try_at_its_mesh() {
        let builds = json!([{ "number": 5, "study_id": "f", "round": 2 }, { "number": 2, "study_id": "f", "round": 1 }]);
        let studies = json!([{ "id": "f", "kind": "family", "rounds": [{ "n": 2, "why": "a step was off" }] }]);
        let plans = json!({ "f": [{ "role": "coarse", "build": 5, "earlier": [2] }] });
        let rows = place(builds, studies, plans).unwrap();
        assert_eq!(
            (&rows[0]["slot"], &rows[0]["try"], &rows[0]["why"]),
            (&json!(0), &json!(2), &json!("a step was off"))
        );
        assert_eq!(
            (&rows[1]["try"], &rows[1]["why"]),
            (&json!(1), &Value::Null)
        );
        assert_eq!(rows[1]["slot_name"], "coarse");
    }

    #[test]
    fn a_studys_builds_are_its_meshes_in_number_order_and_an_unread_study_places_none() {
        let builds = json!([{ "number": 9, "study_id": "s" }, { "number": 4, "study_id": "s" }, { "number": 1, "study_id": "x" }]);
        let rows = place(builds, json!([{ "id": "s" }]), json!({})).unwrap();
        assert_eq!((&rows[0]["slot"], &rows[1]["slot"]), (&json!(1), &json!(0)));
        assert_eq!(rows[0]["study_kind"], "study");
        assert_eq!(rows[2]["study_kind"], Value::Null);
    }

    #[test]
    fn a_replaced_try_is_named_by_its_mesh() {
        let row = |n: i64, nth: i64| json!({ "number": n, "study_id": "f", "study_kind": "family", "slot": 0, "try": nth, "slot_name": "medium" });
        let rows = json!([{ "number": 1 }, row(2, 1), row(3, 2)]);
        let names = picker_names(rows, None).unwrap();
        assert_eq!(names["$dict"][2], json!([2, "Build 2 · Medium, try 1"]));
        assert_eq!(said(names, json!(3), true).unwrap(), "Build 2 · Medium");
    }
}
