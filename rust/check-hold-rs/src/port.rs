//! The Rust port of `src/meshpipeline/application/check_hold.py`: the part check as it should be reported now
//! (`time_boxed`, with the limits a step runs under - `limits_of`, `step_limits` - and the preview it keeps,
//! `kept_preview`, as far as either can raise), the chat's hold on it (`hold_decision`, `_can_check_again`), the step a
//! retry runs and the one that runs again by itself (`retry_step`, `rerun_due`), and the bookkeeping on a part Opus owns
//! before the plan step composed from them (`hold_now`, `bookkeeping_due`). What the module imports is read as it reads
//! it: the workers' heartbeats (`geometry_progress.beating`), a sizing that will never end (`fea_check.sizing_now`, as
//! far as it can raise). Values arrive as the bindings carry them (turn-rs): a dict that reads like a marker as
//! `{"$object": ...}`, a text holding half of a surrogate pair as `$utf16` / `$codepoints`, an int past 64 bits as
//! `$int`, NaN and the infinities as `$num`.

#![forbid(unsafe_code)]

use ground_plane_rs::port::type_name;
use serde_json::{Value, json};
use turn_rs::port::carry;
use turn_rs::port::dicts::items_of;
use turn_rs::port::{at, is_mapping, lone, number, py_str};
use vocabulary_rs::port::truthy;

type R<T> = Result<T, String>;

/// The check's statuses and the retry steps (application/reading_stop_rules).
const STATUS_PENDING: &str = "pending";
const STATUS_SCOUTED: &str = "scouted";
const STATUS_READY: &str = "ready";
const STATUS_FAILED: &str = "failed";
const RETRY_SCOUT: &str = "scout";
const RETRY_NAMING: &str = "naming";
const PREVIEW_RUNNING: &str = "running";
/// The plain reasons a time-boxed check reports.
const SCOUT_TOO_LONG: &str = "the drawing took too long";
const NAMING_TOO_LONG: &str = "the naming step did not answer";
const SCOUT_STOPPED: &str = "the worker drawing your part stopped";
const NAMING_STOPPED: &str = "the worker naming your part stopped";
/// `STALE_MARGIN_S`: how long past its hard limit a step is still believed to be running.
const STALE_MARGIN_S: f64 = 120.0;
/// `SCOUT_SOFT_LIMIT_S, SCOUT_HARD_LIMIT_S`, `NAMING_SOFT_LIMIT_S, NAMING_HARD_LIMIT_S`, `LIMIT_CEILING_S`.
const SCOUT_LIMITS: (i64, i64) = (900, 1200);
const NAMING_LIMITS: (i64, i64) = (600, 900);
const LIMIT_CEILING_S: i64 = 6 * 3600;
/// geometry_progress.BEAT_STALE_S.
const BEAT_STALE_S: f64 = 300.0;
/// `WAIT_GRACE_S` and `_NOT_STARTED`.
const WAIT_GRACE_S: f64 = 180.0;
const NOT_STARTED: &str = "the geometry check could not be started";

/// Python's type name; a text holding half of a surrogate pair is a `str`.
fn kind(v: &Value) -> &'static str {
    if lone(v).is_some() {
        "str"
    } else {
        type_name(v)
    }
}

/// `v.get(key)`, with Python's AttributeError for what is no dict.
fn get(v: &Value, key: &str) -> R<Value> {
    if lone(v).is_some() {
        return Err(format!(
            "AttributeError: '{}' object has no attribute 'get'",
            kind(v)
        ));
    }
    at(v, key)
}

/// `v == text` of a value and a str.
fn is(v: &Value, text: &str) -> bool {
    v.as_str() == Some(text)
}

/// `float(v)`, or Python's error.
fn float(v: &Value) -> R<f64> {
    if lone(v).is_some() {
        // (a text holding half of a surrogate pair: read with the half carried, its repr written as Python writes it)
        let _call = carry::call();
        return number(&carry::unlone(v.clone())?).map_err(|e| carry::reprs_back(&e));
    }
    number(v)
}

/// `float(v or 0.0)`.
fn float_or_zero(v: &Value) -> R<f64> {
    if truthy(v) { float(v) } else { Ok(0.0) }
}

/// `float(...)` inside `except (TypeError, ValueError)`: None for those two, an OverflowError raised on.
fn float_caught(v: &Value) -> R<Option<f64>> {
    match float(v) {
        Ok(x) => Ok(Some(x)),
        Err(e) if e.starts_with("TypeError") || e.starts_with("ValueError") => Ok(None),
        Err(e) => Err(e),
    }
}

/// `step_limits(step, None)`: the small-file (soft, hard) limits.
fn step_limits(step: &str) -> (i64, i64) {
    let (soft0, hard0) = if step == RETRY_NAMING {
        NAMING_LIMITS
    } else {
        SCOUT_LIMITS
    };
    let soft = soft0.min(LIMIT_CEILING_S - (hard0 - soft0));
    (soft, soft + (hard0 - soft0))
}

/// `limits_of(stored, step)[1]`: the hard limit the record runs under.
fn hard_limit(stored: &Value, step: &str) -> R<f64> {
    let (soft0, hard0) = step_limits(step);
    let prefix = if step == RETRY_NAMING { "naming_" } else { "" };
    let or_default = |key: &str, default: i64| -> R<Value> {
        let got = if truthy(stored) {
            get(stored, key)?
        } else {
            Value::Null
        };
        Ok(if truthy(&got) { got } else { json!(default) })
    };
    let soft = float_caught(&or_default(&format!("{prefix}soft_limit_s"), soft0)?)?;
    if soft.is_none() {
        return Ok(hard0 as f64);
    }
    let hard = float_caught(&or_default(&format!("{prefix}hard_limit_s"), hard0)?)?;
    Ok(hard.unwrap_or(hard0 as f64))
}

/// `geometry_progress._this_attempt(part, written_at)`.
fn this_attempt(part: &Value, written_at: f64) -> R<bool> {
    let marker = get(part, "marker")?;
    if !marker.is_null() {
        return Ok((float(&marker)? - written_at).abs() < 1e-3);
    }
    Ok(float_or_zero(&get(part, "picked_at")?)? >= written_at - 1.0)
}

/// `geometry_progress.beating(part, now, marker=marker)`.
fn beating(part: &Value, now: f64, marker: Option<f64>) -> R<Option<bool>> {
    if !is_mapping(part) {
        return Ok(None);
    }
    if let Some(m) = marker
        && !this_attempt(part, m)?
    {
        return Ok(None);
    }
    if !get(part, "ended_at")?.is_null() {
        return Ok(Some(false));
    }
    let beat = get(part, "beat_at")?;
    if beat.is_null() {
        return Ok(None);
    }
    Ok(float_caught(&beat)?.map(|b| now - b <= BEAT_STALE_S))
}

/// `rec.get(name) if isinstance(rec.get(name), dict) else None` of the progress record (`rec`: it when a dict, else
/// {}).
fn phase(progress: &Value, name: &str) -> R<Option<Value>> {
    if !is_mapping(progress) {
        return Ok(None);
    }
    let got = get(progress, name)?;
    Ok(is_mapping(&got).then_some(got))
}

/// `is_preview(stored)` of a dict.
fn is_preview(stored: &Value) -> R<bool> {
    Ok(truthy(stored) && is(&get(stored, "preview")?, PREVIEW_RUNNING))
}

/// `naming_pending(requested)`.
fn naming_pending(requested: &Value) -> R<bool> {
    Ok(!requested.is_null() && !truthy(&get(requested, "withdrawn")?))
}

/// `str` of a text as its code points (half of a surrogate pair kept); None for what is no str.
fn points(v: &Value) -> Option<Vec<u32>> {
    match v {
        Value::String(s) => Some(s.chars().map(u32::from).collect()),
        _ => lone(v),
    }
}

/// `said in notes` for the note kept_preview adds, or Python's TypeError for what cannot hold it.
fn holds(notes: &Value, said: &str) -> R<bool> {
    let want: Vec<u32> = said.chars().map(u32::from).collect();
    if let Some(text) = points(notes) {
        return Ok(text.windows(want.len()).any(|w| w == want.as_slice()));
    }
    if let Some(items) = items_of(notes) {
        return Ok(items.iter().any(|(k, _)| is(k, said)));
    }
    match (
        notes,
        notes.as_object().and_then(vocabulary_rs::port::marker),
    ) {
        (Value::Array(items), _) | (_, Some(("$tuple" | "$set", Value::Array(items)))) => {
            Ok(items.iter().any(|x| is(x, said)))
        }
        (_, Some(("$bytes", _))) => {
            Err("TypeError: a bytes-like object is required, not 'str'".to_owned())
        }
        _ => Err(format!(
            "TypeError: argument of type '{}' is not iterable",
            kind(notes)
        )),
    }
}

/// `_plain(reason)` of the two reasons a preview is kept for (no ": " in either).
fn plain(reason: &str) -> &str {
    let text = reason.trim_end_matches([' ', '.']);
    if text.is_empty() { "it stopped" } else { text }
}

/// `kept_preview(record, reason)` as far as it can raise: the notes added on the facts and the
/// proposal (each a dict, its notes something `in` and `append` take). Its record is a scouted check, kept.
fn kept_preview(record: &Value, reason: &str) -> R<()> {
    // (the pieces as the original spells them)
    let said = [
        "The full check did not finish (",
        plain(reason),
        "): the part is shown from its quick ",
        "drawing and goes on with it - say in the chat if its size or unit is wrong. It is measured again when ",
        "it is meshed.",
    ]
    .concat();
    let holder_of = |key: &str| -> R<Value> {
        let items = items_of(record).unwrap_or_default();
        Ok(items
            .into_iter()
            .find(|(k, _)| is(k, key))
            .map_or_else(|| json!({}), |(_, v)| v))
    };
    for holder in [holder_of("facts")?, holder_of("proposal")?] {
        if !is_mapping(&holder) {
            return Err(format!(
                "AttributeError: '{}' object has no attribute 'setdefault'",
                kind(&holder)
            ));
        }
        let notes = match items_of(&holder)
            .unwrap_or_default()
            .into_iter()
            .find(|(k, _)| is(k, "notes"))
        {
            Some((_, v)) => v,
            None => json!([]),
        };
        if !holds(&notes, &said)? && !matches!(notes, Value::Array(_)) {
            return Err(format!(
                "AttributeError: '{}' object has no attribute 'append'",
                kind(&notes)
            ));
        }
    }
    Ok(())
}

/// The check as `time_boxed` reports it, as far as the hold reads it.
enum Reported<'a> {
    None,
    /// the record as stored
    Stored(&'a Value),
    /// a failed step: its reason and the step a retry runs
    Failed(&'static str, &'static str),
    /// a preview kept as the check's result (scouted)
    Kept,
}

/// `time_boxed(stored, requested, now=now, progress=progress)`.
fn time_boxed<'a>(
    stored: &'a Value,
    requested: &Value,
    now: f64,
    progress: &Value,
) -> R<Reported<'a>> {
    if stored.is_null() {
        return Ok(Reported::None);
    }
    let status = get(stored, "status")?;
    if is(&status, STATUS_PENDING) {
        let since = float_or_zero(&get(stored, "written_at")?)?;
        let beat = match phase(progress, "scout")? {
            Some(scout) => beating(&scout, now, Some(since))?,
            None => None,
        };
        if beat == Some(false) {
            return Ok(Reported::Failed(SCOUT_STOPPED, RETRY_SCOUT));
        }
        if beat.is_none() && now - since > hard_limit(stored, RETRY_SCOUT)? + STALE_MARGIN_S {
            return Ok(Reported::Failed(SCOUT_TOO_LONG, RETRY_SCOUT));
        }
    } else if is(&status, STATUS_SCOUTED) && is_preview(stored)? {
        let beat = match phase(progress, "scout")? {
            Some(scout) => beating(&scout, now, None)?,
            None => None,
        };
        let since = float_or_zero(&get(stored, "written_at")?)?;
        if beat == Some(false) {
            kept_preview(stored, SCOUT_STOPPED)?;
            return Ok(Reported::Kept);
        }
        if beat.is_none() && now - since > hard_limit(stored, RETRY_SCOUT)? + STALE_MARGIN_S {
            kept_preview(stored, SCOUT_TOO_LONG)?;
            return Ok(Reported::Kept);
        }
    } else if is(&status, STATUS_SCOUTED) && naming_pending(requested)? {
        let asked = float_or_zero(&get(requested, "requested_at")?)?;
        let mut naming = phase(progress, "naming")?;
        if let Some(n) = &naming
            && float_or_zero(&get(n, "picked_at")?)? < asked - 30.0
        {
            naming = None; // (an earlier naming's record)
        }
        let beat = match &naming {
            Some(n) => beating(n, now, None)?,
            None => None,
        };
        if beat == Some(false) {
            return Ok(Reported::Failed(NAMING_STOPPED, RETRY_NAMING));
        }
        if beat.is_none() && now - asked > hard_limit(requested, RETRY_NAMING)? + STALE_MARGIN_S {
            return Ok(Reported::Failed(NAMING_TOO_LONG, RETRY_NAMING));
        }
    } else if is(&status, STATUS_READY) {
        let facts = get(stored, "facts")?;
        if is_mapping(&facts) {
            sizing_now(&facts, phase(progress, "naming")?, now)?;
        }
    }
    Ok(Reported::Stored(stored))
}

/// `fea_check.PLAN_FACT_KEY`.
const PLAN_FACT_KEY: &str = "fea_plan";

/// `fea_check.sizing_now(facts, naming, now)` as far as it can raise: it settles a sizing that will never end on the
/// facts (the status stays "ready"), and only an int past a float's range raises there (an OverflowError its
/// `except (TypeError, ValueError)` lets through).
fn sizing_now(facts: &Value, naming: Option<Value>, now: f64) -> R<()> {
    let got = if truthy(facts) {
        get(facts, PLAN_FACT_KEY)?
    } else {
        Value::Null
    };
    if !is_mapping(&got) || !truthy(&get(&got, "sizing")?) {
        return Ok(());
    }
    let until = float_caught(&{
        let u = get(&got, "until")?;
        if truthy(&u) { u } else { json!(0.0) }
    })?
    .unwrap_or(0.0);
    if until != 0.0 && now > until {
        return Ok(()); // (the clock)
    }
    if truthy(&get(&got, "where")?) {
        return Ok(());
    }
    if let Some(naming) = naming {
        let ended = get(&naming, "ended_at")?;
        if ended.is_null() {
            beating(&naming, now, None)?;
        } else {
            // (`now - float(ended) > SIZING_END_GRACE_S`: only the conversion can raise)
            float_caught(&ended)?;
        }
    }
    Ok(())
}

/// The reported record's status.
fn status_of(reported: &Reported) -> R<Value> {
    Ok(match reported {
        Reported::None => Value::Null,
        Reported::Stored(v) => get(v, "status")?,
        Reported::Failed(..) => json!(STATUS_FAILED),
        Reported::Kept => json!(STATUS_SCOUTED),
    })
}

/// `retry_step(reported)` of a failed check.
fn retry_step(reported: &Reported) -> R<String> {
    match reported {
        Reported::Failed(_, retry) => Ok((*retry).to_owned()),
        Reported::Stored(v) => {
            let retry = get(v, "retry")?;
            if is(&retry, RETRY_SCOUT) || is(&retry, RETRY_NAMING) {
                return py_str(&retry);
            }
            let naming = is(&get(v, "step")?, RETRY_NAMING) || truthy(&get(v, "facts")?);
            Ok(if naming { RETRY_NAMING } else { RETRY_SCOUT }.to_owned())
        }
        Reported::None | Reported::Kept => Err("retry_step: no failed check".to_owned()),
    }
}

/// `str(reported.get("reason") or "")`.
fn reason_of(reported: &Reported) -> R<Value> {
    match reported {
        Reported::Failed(reason, _) => Ok(json!(reason)),
        Reported::Stored(v) => get(v, "reason"),
        Reported::None | Reported::Kept => Ok(Value::Null),
    }
}

/// `_can_check_again(reported)` of a failed check (its retry step is never None).
fn can_check_again(reported: &Reported) -> R<bool> {
    let reason = reason_of(reported)?;
    if !truthy(&reason) {
        return Ok(true);
    }
    let text = match lone(&reason) {
        Some(p) => p,
        None => py_str(&reason)?.chars().map(u32::from).collect(),
    };
    let prefix: Vec<u32> = NOT_STARTED.chars().map(u32::from).collect();
    Ok(!text.starts_with(&prefix))
}

/// `hold_decision(reported, requested, confirmed, now, working=working)`.
fn hold_decision(
    reported: &Reported,
    requested: &Value,
    confirmed: bool,
    now: f64,
    working: bool,
) -> R<Option<&'static str>> {
    if matches!(reported, Reported::None) || confirmed {
        return Ok(None);
    }
    let status = status_of(reported)?;
    if is(&status, STATUS_FAILED) && can_check_again(reported)? {
        return Ok(Some("failed"));
    }
    if !(is(&status, STATUS_PENDING) || is(&status, STATUS_SCOUTED)) {
        return Ok(None);
    }
    if requested.is_null() {
        return Ok(Some("queue"));
    }
    if truthy(&get(requested, "withdrawn")?) {
        return Ok(is(&status, STATUS_SCOUTED).then_some("queue"));
    }
    let asked_at = float_or_zero(&get(requested, "requested_at")?)?;
    if working || now - asked_at <= WAIT_GRACE_S {
        return Ok(Some("wait"));
    }
    Ok(None)
}

/// `any(gp.beating(progress.get(phase), now) is True for phase in ("scout", "naming"))`.
fn working(progress: &Value, now: f64) -> R<bool> {
    for name in ["scout", "naming"] {
        if beating(&get(progress, name)?, now, None)? == Some(true) {
            return Ok(true);
        }
    }
    Ok(false)
}

/// `rerun_due(reported, stored)`.
fn rerun_due(reported: &Reported, stored: &Value) -> R<Option<String>> {
    if !is(&status_of(reported)?, STATUS_FAILED) {
        return Ok(None);
    }
    let reason = reason_of(reported)?;
    let lost = is(&reason, SCOUT_STOPPED) || is(&reason, NAMING_STOPPED);
    let rerun = if truthy(stored) {
        get(stored, "auto_rerun")?
    } else {
        Value::Null
    };
    if !lost || truthy(&rerun) {
        return Ok(None);
    }
    retry_step(reported).map(Some)
}

/// `time_boxed(stored, requested, now=now, progress=progress) or stored` as a retry of the check reads it
/// (api/v1/geometry.retry_check, through check-retry-rs `retry_decision`): the reported record's status, and for a failed
/// one the step a retry runs (`retry_step(reported)`). (null, None) for no stored check.
pub fn retry_reported(
    stored: &Value,
    requested: &Value,
    progress: &Value,
    now: f64,
) -> Result<(Value, Option<String>), String> {
    let reported = time_boxed(stored, requested, now, progress)?;
    let status = status_of(&reported)?;
    if !is(&status, STATUS_FAILED) {
        return Ok((status, None));
    }
    Ok((status, Some(retry_step(&reported)?)))
}

/// Port of `hold_now` (`src/meshpipeline/application/check_hold.py:281`).
pub fn hold_now(
    stored: serde_json::Value,
    requested: serde_json::Value,
    progress: serde_json::Value,
    confirmed: bool,
    now: f64,
) -> Result<Option<String>, String> {
    let working = working(&progress, now)?;
    let reported = time_boxed(&stored, &requested, now, &progress)?;
    Ok(hold_decision(&reported, &requested, confirmed, now, working)?.map(str::to_owned))
}

/// Port of `bookkeeping_due` (`src/meshpipeline/application/check_hold.py:293`).
pub fn bookkeeping_due(
    stored: serde_json::Value,
    requested: serde_json::Value,
    progress: serde_json::Value,
    confirmed: bool,
    now: f64,
) -> Result<String, String> {
    let decision = hold_now(
        stored.clone(),
        requested.clone(),
        progress.clone(),
        confirmed,
        now,
    )?;
    match decision.as_deref() {
        None | Some("wait") => Ok(String::new()),
        Some("failed") => {
            let reported = time_boxed(&stored, &requested, now, &progress)?;
            Ok(rerun_due(&reported, &stored)?.unwrap_or_default())
        }
        Some(_) => Ok("queue".to_owned()),
    }
}
