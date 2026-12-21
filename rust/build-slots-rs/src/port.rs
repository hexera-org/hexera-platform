//! The Rust port of `src/meshpipeline/application/build_slots.py`: which mesh of its family or study a build is, which
//! try at it, its name and a rebuild's reason, read from the family's plan and the study's rounds.

#![forbid(unsafe_code)]

use std::collections::BTreeMap;

use ground_plane_rs::port::{iterate, type_name};
use num_bigint::BigInt;
use said_kind_rs::port::get;
use serde_json::{Map, Value, json};
use turn_rs::port::{py_int, py_str};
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
}
