//! The Rust port of `src/meshpipeline/application/size_reads.py`: what the plan step's numbers are read from - the
//! check's facts as `fea_check.planned_sizes` reads them through the check's time box (`boxed_facts`: whether
//! `check_hold.time_boxed` raises is check-hold-rs's `retry_reported`; a sizing that will never end is settled as
//! `fea_check.sizing_now` settles it, with `geometry_progress.beating` and `out_of_time_words`) and the bodies'
//! treatments of a mix (`mix_in`: spec-card-rs `mesh_as`, `engines/body_treatment.plan` over spec-file-rs
//! `treatments`). Neither raises in Python: what raises inside them is their default here too. Values arrive as the
//! bindings carry them (turn-rs). Refused (the caller hands the request to Python): a check read with no clock whose
//! time box turns with it, a body id holding half of a surrogate pair.

#![forbid(unsafe_code)]

use std::cmp::Ordering;

use serde_json::{Value, json};
use turn_rs::port::dicts::hashable;
use turn_rs::port::{at, equal, is_mapping, number};
use vocabulary_rs::port::truthy;

type R<T> = Result<T, String>;

/// What a refusal says (the caller's `port` reads it as Python's).
const REFUSED: &str = "is not read by this port";
/// What raises inside a function whose own `except` answers its default (no words needed).
const RAISED: &str = "raised";

/// `fea_check.PLAN_FACT_KEY`, `SIZING_END_GRACE_S`, `SIZING_RULE`, `SIZING_WORKER_GONE`, `SIZING_OUT_OF_TIME` (in its
/// two pieces); `engines/fea_plan_options.BUDGET_S`; `geometry_progress.BEAT_STALE_S`.
const PLAN_FACT_KEY: &str = "fea_plan";
const SIZING_END_GRACE_S: f64 = 30.0;
const SIZING_RULE: &str = "TIME-11";
const SIZING_WORKER_GONE: &str = "The worker sizing the mesh stopped before it finished";
const SIZING_OUT_OF_TIME: (&str, &str) = ("Sizing the mesh did not finish in ", " minutes");
const BUDGET_S: f64 = 1800.0;
const BEAT_STALE_S: f64 = 300.0;
/// How far from now a check given no clock is read (seconds).
const FAR_S: f64 = 1e300;

fn refused(what: &str) -> String {
    format!("{what} {REFUSED}")
}

/// The function's answer: its default for what raised inside it, a refusal passed on.
fn answer<T>(got: R<T>, default: impl FnOnce() -> T) -> R<T> {
    match got {
        Err(e) if !e.contains(REFUSED) => Ok(default()),
        got => got,
    }
}

/// `float(v)` inside `except (TypeError, ValueError)`: None for those two, an OverflowError raised on.
fn float_caught(v: &Value) -> R<Option<f64>> {
    match number(v) {
        Ok(x) => Ok(Some(x)),
        Err(e) if e.starts_with("TypeError") || e.starts_with("ValueError") => Ok(None),
        Err(e) => Err(e),
    }
}

/// `(facts or {}).get(PLAN_FACT_KEY)`.
fn plan_fact(facts: &Value) -> R<Value> {
    if truthy(facts) {
        at(facts, PLAN_FACT_KEY)
    } else {
        Ok(Value::Null)
    }
}

// ------------------------------------------------------------------------------------------------ boxed_facts

/// `fea_check.out_of_time_words()`.
fn out_of_time_words() -> String {
    let minutes = (BUDGET_S / 60.0).round_ties_even().max(1.0);
    format!("{}{minutes}{}", SIZING_OUT_OF_TIME.0, SIZING_OUT_OF_TIME.1)
}

/// The sizing fact `fea_check.sizing_now(facts, naming, now)` leaves on a dict of facts: settled as "not sized" when
/// nothing will ever end it.
fn sizing_now(facts: &Value, naming: &Value, now: f64) -> R<Value> {
    let got = plan_fact(facts)?;
    if !is_mapping(&got) || !truthy(&at(&got, "sizing")?) {
        return Ok(got);
    }
    let until = at(&got, "until")?;
    let until = if truthy(&until) {
        float_caught(&until)?.unwrap_or(0.0)
    } else {
        0.0
    };
    let stopped = if until != 0.0 && now > until {
        "clock"
    } else if truthy(&at(&got, "where")?) || !is_mapping(naming) {
        ""
    } else {
        let ended = at(naming, "ended_at")?;
        let gone = if ended.is_null() {
            // (`geometry_progress.beating(naming, now) is False` of a record not ended: `now - beat <= BEAT_STALE_S`
            // false, NaN included)
            let beat = at(naming, "beat_at")?;
            let fresh = |b: f64| {
                matches!(
                    (now - b).partial_cmp(&BEAT_STALE_S),
                    Some(Ordering::Less | Ordering::Equal)
                )
            };
            !beat.is_null() && float_caught(&beat)?.is_some_and(|b| !fresh(b))
        } else {
            float_caught(&ended)?.is_some_and(|e| now - e > SIZING_END_GRACE_S)
        };
        if gone { "worker" } else { "" }
    };
    if stopped.is_empty() {
        return Ok(got);
    }
    let why = if stopped == "clock" {
        out_of_time_words()
    } else {
        SIZING_WORKER_GONE.to_owned()
    };
    Ok(json!({"sized": false, "why": why, "stopped": stopped, "rule": SIZING_RULE}))
}

/// The sizing fact the check reports through its time box at the clock reading `now`; Err for what the time box
/// raises.
fn boxed_at(stored: &Value, requested: &Value, progress: &Value, now: f64) -> R<Value> {
    // (whether the time box raises: check-hold-rs, the same rule)
    if let Err(e) = check_hold_rs::port::retry_reported(stored, requested, progress, now) {
        return Err(if e.contains(REFUSED) {
            e
        } else {
            RAISED.into()
        });
    }
    let facts = at(stored, "facts")?;
    if equal(&at(stored, "status")?, &json!("ready")) && is_mapping(&facts) {
        // (`rec.get("naming") if isinstance(rec.get("naming"), dict) else None`)
        let naming = if is_mapping(progress) {
            at(progress, "naming")?
        } else {
            Value::Null
        };
        return sizing_now(&facts, &naming, now);
    }
    // (a preview kept as the check's result keeps its facts' sizing as it was: only notes are added)
    plan_fact(&facts)
}

/// `boxed_facts` past its `try`: the sizing fact (null for none).
fn boxed(stored: &Value, requested: &Value, progress: &Value, now: Option<f64>) -> R<Value> {
    if stored.is_null() {
        return Ok(Value::Null);
    }
    if let Some(now) = now {
        return boxed_at(stored, requested, progress, now);
    }
    // No clock given: the time box reads its own. Each of its rules turns once with the clock and stays turned (a step
    // past its limit, a heartbeat gone quiet, a sizing past its own clock), so a check it reports the same way long
    // before and long after now is reported that way now; one it does not is refused.
    let early = boxed_at(stored, requested, progress, -FAR_S);
    let late = boxed_at(stored, requested, progress, FAR_S);
    match (early, late) {
        (Ok(a), Ok(b)) if a == b => Ok(a),
        (Err(a), Err(b)) if !a.contains(REFUSED) && !b.contains(REFUSED) => Err(RAISED.into()),
        _ => Err(refused(
            "a check whose time box turns with the clock, read with no clock",
        )),
    }
}

/// Port of `boxed_facts` (`src/meshpipeline/application/size_reads.py`).
pub fn boxed_facts(
    stored: Value,
    requested: Value,
    progress: Value,
    now: Option<f64>,
) -> Result<Value, String> {
    let got = answer(boxed(&stored, &requested, &progress, now), || Value::Null)?;
    Ok(if got.is_null() {
        json!({})
    } else {
        json!({ PLAN_FACT_KEY: got })
    })
}

// ------------------------------------------------------------------------------------------------ mix_in

/// `mix_in` past its `try`.
fn mix(spec: &Value, ids: &Value) -> R<Option<Value>> {
    let spec = (!spec.is_null()).then(|| spec.clone());
    let ids = turn_rs::port::dicts::iterate(ids).ok_or(RAISED)?;
    if spec_card_rs::port::mesh_as(spec.clone())? != "shell" || ids.len() <= 1 {
        return Ok(None);
    }
    // `body_treatment.plan(spec, ids)`
    let t = spec_file_rs::port::treatments(spec)?;
    let (mut shell, mut solid, mut out) = (Vec::new(), Vec::new(), Vec::new());
    for pid in ids {
        hashable(&pid)?;
        if turn_rs::port::lone(&pid).is_some() {
            return Err(refused("a body id holding half of a surrogate pair"));
        }
        let v = match &pid {
            Value::String(s) => at(&t, s)?,
            _ => Value::Null,
        };
        match v.as_str().unwrap_or("shell") {
            "leave_out" => out.push(pid),
            "solid" | "solid_hex" => solid.push(pid),
            _ => shell.push(pid),
        }
    }
    if shell.is_empty() || solid.is_empty() {
        return Ok(None);
    }
    Ok(Some(json!({"shell": shell, "solid": solid, "out": out})))
}

/// Port of `mix_in` (`src/meshpipeline/application/size_reads.py`).
pub fn mix_in(session_id: String, spec: Value, ids: Value) -> Result<Option<Value>, String> {
    let _ = session_id; // (named in the log line only)
    answer(mix(&spec, &ids), || None)
}
