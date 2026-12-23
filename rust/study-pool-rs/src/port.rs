//! The Rust port of `src/meshpipeline/application/study_pool.py`: the study engine's pure parts - the contract's
//! Worker and Study shapes from the rows, a round's briefs read and held to the cell ceiling, each worker's row, the
//! pool's fair share, a worker marked as sent, and which start of its build a worker is on.

#![forbid(unsafe_code)]

use ground_plane_rs::port::{iterate, type_name};
use num_bigint::BigInt;
use num_traits::FromPrimitive;
use serde_json::{Value, json};
use turn_rs::port::dicts::{dict_value, hashable, items_of, py_dict};
use turn_rs::port::{at, commas, equal, int, items, number, py_int, py_str};
use vocabulary_rs::port::truthy;

/// `settings/study.WORKER_MODES`.
const WORKER_MODES: [&str; 3] = ["as_set", "fix", "free"];

/// `v[key]` with a str key, or Python's error.
fn index(v: &Value, key: &str) -> Result<Value, String> {
    if let Some(items) = items_of(v) {
        return items
            .into_iter()
            .find_map(|(k, x)| (k.as_str() == Some(key)).then_some(x))
            .ok_or_else(|| format!("KeyError: '{key}'"));
    }
    Err(match type_name(v) {
        "list" => "TypeError: list indices must be integers or slices, not str".to_owned(),
        "tuple" => "TypeError: tuple indices must be integers or slices, not str".to_owned(),
        "str" => "TypeError: string indices must be integers, not 'str'".to_owned(),
        "bytes" => "TypeError: byte indices must be integers or slices, not str".to_owned(),
        t => format!("TypeError: '{t}' object is not subscriptable"),
    })
}

/// `v.get(key) or default`.
fn at_or(v: &Value, key: &str, default: Value) -> Result<Value, String> {
    let got = at(v, key)?;
    Ok(if truthy(&got) { got } else { default })
}

/// A float as the bindings carry it back.
fn float_value(x: f64) -> Value {
    match x {
        _ if x.is_nan() => json!({"$num": "NaN"}),
        _ if x.is_infinite() => json!({"$num": if x > 0.0 { "Infinity" } else { "-Infinity" }}),
        _ if x == 0.0 && x.is_sign_negative() => json!({"$num": "-0"}),
        _ => json!(x),
    }
}

/// A dict's items with one key set (kept in place when it is there, else added last).
fn set(items: &mut Vec<(Value, Value)>, key: &str, v: Value) {
    match items.iter_mut().find(|(k, _)| k.as_str() == Some(key)) {
        Some(slot) => slot.1 = v,
        None => items.push((json!(key), v)),
    }
}

/// `items.get(key)` of a dict held as its items.
fn get(items: &[(Value, Value)], key: &str) -> Value {
    let found = items
        .iter()
        .find_map(|(k, x)| (k.as_str() == Some(key)).then_some(x));
    found.cloned().unwrap_or_default()
}

fn is_number(v: &Value) -> bool {
    matches!(type_name(v), "int" | "float" | "bool")
}

/// A number's exact place: (its floor, whether it has a fraction), or its float when it is a NaN or an infinity.
fn place(v: &Value) -> Result<Result<(BigInt, bool), f64>, String> {
    if type_name(v) != "float" {
        return Ok(Ok((py_int(v)?, false)));
    }
    let x = number(v)?;
    Ok(BigInt::from_f64(x.floor())
        .map(|f| (f, x.fract() != 0.0))
        .ok_or(x))
}

/// `a < b` of two values Python orders (str by code point, numbers exactly, tuples item by item), or its TypeError.
fn lt(a: &Value, b: &Value) -> Result<bool, String> {
    match (a, b, a.get("$tuple"), b.get("$tuple")) {
        (Value::String(x), Value::String(y), _, _) => Ok(x.chars().lt(y.chars())),
        _ if is_number(a) && is_number(b) => Ok(match (place(a)?, place(b)?) {
            (Ok(x), Ok(y)) => x < y,
            _ => number(a)? < number(b)?,
        }),
        (Value::Array(x), Value::Array(y), _, _)
        | (_, _, Some(Value::Array(x)), Some(Value::Array(y))) => seq_lt(x, y),
        _ => Err(format!(
            "TypeError: '<' not supported between instances of '{}' and '{}'",
            type_name(a),
            type_name(b)
        )),
    }
}

/// `x < y` of two sequences (lists or tuples), as Python compares them.
fn seq_lt(x: &[Value], y: &[Value]) -> Result<bool, String> {
    for (a, b) in x.iter().zip(y) {
        if !equal(a, b) {
            return lt(a, b);
        }
    }
    Ok(x.len() < y.len())
}

/// `sorted(items, key=...)` of keys already made, as CPython 3.12's list sort orders a short list (a run, then binary
/// insertion: the same pairs compared, so a key that cannot be compared raises where Python's does).
fn sorted_by<T: Clone>(items: &[T], keys: &[Value]) -> Result<Vec<T>, String> {
    let mut xs: Vec<(Value, T)> = keys.iter().cloned().zip(items.iter().cloned()).collect();
    let n = xs.len();
    let mut run = n.min(2);
    let down = n > 1 && lt(&xs[1].0, &xs[0].0)?;
    while run < n && lt(&xs[run].0, &xs[run - 1].0)? == down {
        run += 1;
    }
    if down {
        xs[..run].reverse();
    }
    for start in run..n {
        let (mut l, mut r) = (0, start);
        while l < r {
            let p = l + (r - l) / 2;
            if lt(&xs[start].0, &xs[p].0)? {
                r = p;
            } else {
                l = p + 1;
            }
        }
        xs[l..=start].rotate_right(1);
    }
    Ok(xs.into_iter().map(|(_, t)| t).collect())
}

/// Port of `public_worker`: the contract's Worker (8.4) from the round's row: no brief, no internal marks.
pub fn public_worker(w: Value) -> Result<Value, String> {
    let build = at(&w, "build")?;
    let state = at_or(&w, "state", json!("waiting"))?;
    let doing = at_or(&w, "doing", json!(""))?;
    let step = at(&w, "step")?;
    let of = at(&w, "of")?;
    let status = at(&w, "status")?;
    let numbers = dict_value(py_dict(&Some(at(&w, "numbers")?))?);
    let since = at(&w, "since")?;
    Ok(
        json!({"build": build, "state": state, "doing": doing, "step": step, "of": of, "status": status,
              "numbers": numbers, "since": since}),
    )
}

/// Port of `_study_dict`: the study's row and its rounds as the Study contract takes them.
pub fn _study_dict(st: Value, rounds: Value) -> Result<Value, String> {
    let est = at(&st, "estimate")?;
    let id = index(&st, "id")?;
    let kind = index(&st, "kind")?;
    let name = at_or(&st, "name", json!(""))?;
    let status = index(&st, "status")?;
    let aim = at(&st, "aim")?;
    let limits = items(&at(&st, "limits")?)?;
    let vary = items(&at(&st, "vary")?)?;
    let worker_mode = index(&st, "worker_mode")?;
    let plan = at_or(&st, "plan", json!(""))?;
    let builds = int(&py_int(&index(&st, "budget_builds")?)?);
    let used = int(&py_int(&at_or(&st, "used_builds", json!(0))?)?);
    let estimate = match items_of(&est) {
        Some(_) if !at(&est, "seconds")?.is_null() => {
            json!({"seconds": index(&est, "seconds")?, "at_once": index(&est, "at_once")?})
        }
        _ => Value::Null,
    };
    let card_numbers = items(&at(&st, "card_numbers")?)?;
    let best = at(&st, "best")?;
    let mut shaped = Vec::new();
    for r in &iterate(&rounds)? {
        let n = index(r, "n")?;
        let why = at_or(r, "why", json!(""))?;
        let workers = iterate(&index(r, "workers")?)?
            .into_iter()
            .map(public_worker)
            .collect::<Result<Vec<_>, _>>()?;
        shaped.push(json!({"n": n, "why": why, "workers": workers}));
    }
    let started_at = at(&st, "started_at")?;
    let ended_at = at(&st, "ended_at")?;
    Ok(
        json!({"id": id, "kind": kind, "name": name, "status": status, "aim": aim, "limits": limits, "vary": vary,
              "worker_mode": worker_mode, "plan": plan, "budget": {"builds": builds, "used": used},
              "estimate": estimate, "card_numbers": card_numbers, "best": best, "rounds": shaped,
              "started_at": started_at, "ended_at": ended_at}),
    )
}

/// Port of `_held`: the brief's commands with every element count held to the ceiling, and a line for each one held.
pub fn _held(commands: Value, ceiling: i64) -> Result<Value, String> {
    let (out, said) = held_of(&commands, ceiling)?;
    Ok(json!({"$tuple": [out, said]}))
}

/// `_held`'s two lists.
fn held_of(commands: &Value, ceiling: i64) -> Result<(Vec<Value>, Vec<Value>), String> {
    let (mut out, mut said) = (Vec::new(), Vec::new());
    for c in items(commands)? {
        if items_of(&c).is_none() {
            continue;
        }
        let mut c = py_dict(&Some(c))?;
        let elements = get(&c, "elements");
        if get(&c, "op") == json!("count_target")
            && is_number(&elements)
            && lt(&json!(ceiling), &elements)?
        {
            let n = py_int(&elements)?;
            said.push(json!(format!(
                "count target {} held to {} cells (no count was typed past it)",
                commas(&n),
                commas(&BigInt::from(ceiling))
            )));
            set(&mut c, "elements", json!(ceiling));
        }
        out.push(dict_value(c));
    }
    Ok((out, said))
}

/// Port of `_engine_of`.
pub fn _engine_of(commands: Value) -> Result<Option<String>, String> {
    for c in &iterate(&commands)? {
        if at(c, "op")? == json!("engine") && truthy(&at(c, "engine")?) {
            return py_str(&index(c, "engine")?).map(Some);
        }
    }
    Ok(None)
}

/// How many workers of these rounds are out (sent, waiting on a slot, or working).
fn out_of(rounds: &[Value]) -> Result<i64, String> {
    let mut n = 0;
    for w in rounds
        .iter()
        .map(|r| iterate(&index(r, "workers")?))
        .collect::<Result<Vec<_>, _>>()?
        .concat()
    {
        if truthy(&at(&w, "dispatched")?) {
            let state = at(&w, "state")?;
            n += i64::from(state == json!("waiting") || state == json!("working"));
        }
    }
    Ok(n)
}

/// Port of `pick`: THE FAIR SHARE (spec 6.5): each free place in the pool goes to the running study with the fewest
/// workers out (ties: the study started first).
pub fn pick(active: Value, rounds: Value, pool: i64) -> Result<Vec<Value>, String> {
    let rounds = iterate(&rounds)?;
    let busy = out_of(&rounds)?;
    let mut free = (pool - busy).max(0);
    let mut running = Vec::new();
    for s in &iterate(&active)? {
        if at(s, "status")? == json!("running") {
            running.push(s.clone());
        }
    }
    let key = |s: &Value| -> Result<Value, String> {
        let started = at_or(s, "started_at", json!(""))?;
        let created = at_or(s, "created_at", json!(""))?;
        Ok(json!({"$tuple": [started, created, index(s, "id")?]}))
    };
    let keys = running.iter().map(key).collect::<Result<Vec<_>, _>>()?;
    let order = sorted_by(&running, &keys)?;
    // the dicts keyed by study id: (id, held, queue), in the order their keys were first set
    let mut queues: Vec<(Value, i64, Vec<Value>)> = Vec::new();
    for s in &order {
        let sid = index(s, "id")?;
        let mut mine = Vec::new();
        for r in &rounds {
            if equal(&index(r, "study_id")?, &sid) {
                mine.push(r.clone());
            }
        }
        let n_keys = mine
            .iter()
            .map(|r| index(r, "n"))
            .collect::<Result<Vec<_>, _>>()?;
        let mine = sorted_by(&mine, &n_keys)?;
        let held = out_of(&mine)?;
        hashable(&sid)?;
        let mut queue = Vec::new();
        for r in &mine {
            let ws = iterate(&index(r, "workers")?)?;
            let builds = ws
                .iter()
                .map(|w| Ok(int(&py_int(&index(w, "build")?)?)))
                .collect::<Result<Vec<_>, String>>()?;
            let n = index(r, "n")?;
            for (w, b) in sorted_by(
                &ws.into_iter().zip(builds.clone()).collect::<Vec<_>>(),
                &builds,
            )? {
                if at(&w, "state")? == json!("waiting") && !truthy(&at(&w, "dispatched")?) {
                    queue.push(json!({"$tuple": [sid.clone(), n.clone(), b]}));
                }
            }
        }
        match queues.iter_mut().find(|(k, _, _)| equal(k, &sid)) {
            Some(slot) => (slot.1, slot.2) = (held, queue),
            None => queues.push((sid, held, queue)),
        }
    }
    let rank = |sid: &Value| {
        order
            .iter()
            .rposition(|s| index(s, "id").is_ok_and(|i| equal(&i, sid)))
    };
    let mut chosen = Vec::new();
    while free > 0 {
        let mut best: Option<(usize, (i64, usize))> = None;
        for (i, (sid, held, queue)) in queues.iter().enumerate() {
            if queue.is_empty() {
                continue;
            }
            let k = (*held, rank(sid).unwrap_or_default());
            if best.is_none_or(|(_, b)| k < b) {
                best = Some((i, k));
            }
        }
        let Some((i, _)) = best else { break };
        let slot = &mut queues[i];
        chosen.push(slot.2.remove(0));
        slot.1 += 1;
        free -= 1;
    }
    Ok(chosen)
}

/// Port of `attempt_of`: which start of its build the worker row is on.
pub fn attempt_of(w: Value) -> Result<Value, String> {
    Ok(int(&py_int(&at_or(&w, "attempt", json!(1))?)?))
}

/// Port of `_find`: the round's worker of this build.
pub fn _find(rnd: Value, build: i64) -> Result<Option<Value>, String> {
    for w in iterate(&index(&rnd, "workers")?)? {
        if py_int(&at_or(&w, "build", json!(0))?)? == BigInt::from(build) {
            return Ok(Some(w));
        }
    }
    Ok(None)
}

/// Port of `round_brief`: one brief of a round as start_round reads it before its build number is reserved.
pub fn round_brief(b: Value, worker_mode: Value, ceiling: i64) -> Result<Value, String> {
    let b = py_dict(&Some(b))?;
    let asked = get(&b, "mode");
    let mode = if WORKER_MODES.iter().any(|m| asked == json!(m)) {
        asked
    } else {
        worker_mode
    };
    let (out, said) = held_of(&json!(items(&get(&b, "commands"))?), ceiling)?;
    let engine = _engine_of(json!(out))?;
    Ok(json!({"$tuple": [dict_value(b), mode, out, said, engine]}))
}

/// Port of `round_worker`: the round's row for one worker (waiting for a place).
#[expect(clippy::too_many_arguments, reason = "the original's own signature")]
pub fn round_worker(
    b: Value,
    mode: Value,
    commands: Value,
    held: Value,
    engine: Value,
    ceiling: i64,
    number: i64,
    stamp: String,
) -> Result<Value, String> {
    let report = items(&at(&b, "report")?)?
        .iter()
        .map(|k| py_str(k).map(Value::String))
        .collect::<Result<Vec<_>, _>>()?;
    let parent = at(&b, "parent")?;
    let rework_of = at(&b, "rework_of")?;
    let note = py_str(&at_or(&b, "note", json!(""))?)?;
    let mut brief = json!({"commands": commands, "mode": mode, "report": report, "parent": parent,
                           "rework_of": rework_of, "note": note, "held": held, "cell_ceiling": ceiling});
    if truthy(&at(&b, "family_cells")?) {
        // (a mesh family's level: its planned count, the band its worker keeps to - engineer/session)
        brief["family_cells"] = int(&py_int(&index(&b, "family_cells")?)?);
        if truthy(&at(&b, "family_band")?) {
            brief["family_band"] = float_value(turn_rs::port::number(&index(&b, "family_band")?)?);
        }
    }
    if truthy(&engine) {
        brief["engine"] = engine;
    }
    Ok(
        json!({"build": number, "state": "waiting", "doing": "Waiting for a place", "step": null, "of": null,
              "status": null, "numbers": {}, "since": stamp, "brief": brief, "dispatched": false}),
    )
}

/// Port of `marked`: `mark_worker`'s change, on a copy of the row.
pub fn marked(w: Value, stamp: String) -> Result<Value, String> {
    if !truthy(&w) && matches!(type_name(&w), "NoneType" | "int" | "float" | "bool") {
        return Err(format!(
            "TypeError: '{}' object is not iterable",
            type_name(&w)
        ));
    }
    let mut out = py_dict(&Some(w))?;
    set(&mut out, "dispatched", json!(true));
    set(&mut out, "dispatched_at", json!(stamp));
    let doing = get(&out, "doing");
    let keep = truthy(&get(&out, "lost")) && truthy(&doing);
    set(
        &mut out,
        "doing",
        if keep { doing } else { json!("Starting") },
    );
    Ok(dict_value(out))
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn numbers_and_tuples_compare_as_python_compares_them() {
        assert!(lt(&json!(2), &json!(2.5)).unwrap() && !lt(&json!(3.0), &json!(3)).unwrap());
        assert!(lt(&json!({"$tuple": ["a", 2]}), &json!({"$tuple": ["a", 3]})).unwrap());
        assert!(lt(&json!("a"), &json!(1)).is_err());
    }
}
