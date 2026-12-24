//! The Rust port of `src/meshpipeline/agents/intake/check_facts.py`: what else the stored check says of the part for a
//! reply - the stress raisers it found, the plan's own thinnest wall when it is thinner than the panel's, a file with
//! no closed solid (surface-chat-rs), surfaces in no solid and a model mostly of them (loose-chat-rs), the edges and
//! loose faces the Health view counts (edge-health-rs), whether the CAD was found clean and the check's own reading.

#![forbid(unsafe_code)]

use fea_check_rs::port::py::{contains, subscript};
use serde_json::{Value, json};
use turn_rs::port::carry::{call, out_err, relone, unlone};
use turn_rs::port::dicts::{dict_value, items_of, iterate, py_type};
use turn_rs::port::{at, is_mapping, number, py_int, py_str};
use vocabulary_rs::port::truthy;

type R<T> = Result<T, String>;

/// cad/fea_measure.FACT_KEY and cad/edge_health.FACT_KEY: where the measurement and the Health counts sit on the facts.
const MEASURE: &str = "fea_measure";
const EDGE_HEALTH: &str = "edge_health";

/// An export's answer: its arguments' lone surrogates carried, its value and error handed back as Python's.
fn go(f: impl FnOnce() -> R<Value>) -> Result<Value, String> {
    let _call = call();
    f().map(relone).map_err(out_err)
}

/// Another port's export called with carried values: handed over as the bindings send them, read back carried.
fn via(got: Result<Value, String>) -> R<Value> {
    unlone(got?)
}

/// `dict(v)`: a mapping's items, a sequence of pairs, or Python's error.
fn dict_of(v: &Value) -> R<Vec<(Value, Value)>> {
    if let Some(items) = items_of(v) {
        return Ok(items);
    }
    if iterate(v).is_none() {
        return Err(format!(
            "TypeError: '{}' object is not iterable",
            py_type(v)
        ));
    }
    turn_rs::port::dicts::py_dict(&Some(v.clone()))
}

/// `d[key] = v` for a str key.
fn set(d: &mut Vec<(Value, Value)>, key: &str, v: Value) {
    match d.iter_mut().find(|(k, _)| k.as_str() == Some(key)) {
        Some(slot) => slot.1 = v,
        None => d.push((json!(key), v)),
    }
}

/// `d.get(key)` of the facts so far.
fn get(d: &[(Value, Value)], key: &str) -> Value {
    d.iter()
        .find(|(k, _)| k.as_str() == Some(key))
        .map_or(Value::Null, |(_, v)| v.clone())
}

/// `v or {}`.
fn or_empty(v: Value) -> Value {
    if truthy(&v) { v } else { json!({}) }
}

/// Port of `raisers_of`: the facts so far, with the stress raisers the check's FEA measurement found.
pub fn raisers_of(check: Value, so_far: Value) -> Result<Value, String> {
    go(|| {
        let (check, out) = (unlone(check)?, unlone(so_far)?);
        let mut out = dict_of(&out)?;
        let rec = at(&or_empty(at(&check, "facts")?), MEASURE)?;
        if is_mapping(&rec) {
            let mut counts = Vec::new();
            let held = or_empty(at(&rec, "counts")?);
            let pairs = items_of(&held).ok_or_else(|| {
                format!(
                    "AttributeError: '{}' object has no attribute 'items'",
                    py_type(&held)
                )
            })?;
            for (k, v) in pairs {
                if truthy(&v) {
                    let n = turn_rs::port::int(&py_int(&v)?);
                    set(&mut counts, &py_str(&k)?, n);
                }
            }
            if !counts.is_empty() {
                let words = fea_check_rs::port::hot_spot_words(relone(dict_value(counts)))?;
                set(&mut out, "stress_raisers_found", unlone(words)?);
            }
        }
        Ok(dict_value(out))
    })
}

/// Port of `file_facts`: the facts so far, with the plan's own thinnest wall and what the check read of the file.
pub fn file_facts(check: Value, so_far: Value, planned: Value) -> Result<Value, String> {
    go(|| {
        let (check, out, planned) = (unlone(check)?, unlone(so_far)?, unlone(planned)?);
        let mut out = dict_of(&out)?;
        let rays = or_empty(get(&out, "thinnest_wall"));
        if truthy(&at(&planned, "mm")?)
            && (!truthy(&at(&rays, "mm")?)
                || number(&subscript(&planned, "mm")?)? < number(&subscript(&rays, "mm")?)? - 0.005)
        {
            if truthy(&rays) {
                set(&mut out, "wall_rays_thinnest", rays);
            }
            set(&mut out, "thinnest_wall", planned);
        }
        let facts = or_empty(at(&check, "facts")?);
        let live = fea_check_rs::port::check_live(Some(relone(check.clone())))?;
        let file_fact = via(surface_chat_rs::port::chat_fact(
            Some(relone(facts.clone())),
            None,
            Some(live),
        ))?;
        if truthy(&file_fact) {
            set(&mut out, "the_file", file_fact);
        }
        let loose = via(loose_chat_rs::port::chat_fact(Some(relone(facts.clone()))))?;
        if truthy(&loose) {
            set(&mut out, "surfaces_in_no_solid", loose);
        }
        let mostly = via(loose_chat_rs::port::chat_count_fact(Some(relone(
            facts.clone(),
        ))))?;
        if truthy(&mostly) {
            set(&mut out, "mostly_loose_surfaces", mostly);
        }
        let edges = edge_health_rs::port::words(Some(at(&facts, EDGE_HEALTH)?))?;
        if !edges.is_empty() {
            set(&mut out, "edges_and_loose_faces", json!(edges));
        }
        let prop = or_empty(at(&check, "proposal")?);
        if contains(&prop, "defect_code")? {
            set(
                &mut out,
                "cad_clean",
                json!(!truthy(&at(&prop, "defect_code")?)),
            );
        }
        let said = at(&prop, "understanding")?;
        if let Some(s) = said.as_str() {
            let n = s.chars().count();
            if 0 < n && n <= 300 {
                set(&mut out, "check_reads_it_as", said.clone());
            }
        }
        Ok(dict_value(out))
    })
}
