//! The Rust port of `src/meshpipeline/application/engineer_state.py`: what the engineer chat's stored state means
//! (a reply slot's and the latest view's status, the worker's line of turns, the card's requirement rows), given the
//! values engineer_chat.py read and the clock. Chat text may hold a lone surrogate (half an emoji): every value is
//! carried through `turn_rs::port::carry`.

#![forbid(unsafe_code)]

use display_names_rs::port::{capitalize, known_case, lower, py_space};
use ground_plane_rs::port::{iterate, type_name};
use serde_json::{Value, json};
use turn_rs::port::carry::{answer, unlone};
use turn_rs::port::dicts::{dict_value, hashable, items_of, py_dict};
use turn_rs::port::{at, dumps_sorted, equal, is_mapping, items, number, py_str};
use vocabulary_rs::port::truthy;

type R<T> = Result<T, String>;

/// A turn's own clock, and how long after it was asked a thinking turn counts as lost.
const TURN_STOP_S: f64 = 900.0;
const OVERDUE_S: f64 = TURN_STOP_S + 120.0;
const FIRST_ASK: &str = "[The user just set up this job. Their words so far are above. Reply with your plan, as targets.]";
/// A slot's statuses.
pub const QUEUED: &str = "queued";
pub const RUNNING: &str = "thinking";
pub const DONE: &str = "done";
pub const STOPPED: &str = "stopped";
const GOING: [&str; 2] = [QUEUED, RUNNING];
const ENDED: [&str; 3] = [DONE, "failed", STOPPED];
/// card_state's values.
const UP: &str = "up";
const THINKING: &str = "thinking";
const FAILED: &str = "failed";
const ANSWERED: &str = "answered";
const UNKNOWN: &str = "unknown";
/// What a command sets, as a card row's label when it applies to no place.
const OP_WORDS: &[(&str, &str)] = &[
    ("quality_limits", "Quality limits"),
    ("growth", "Growth"),
    ("elements", "Elements"),
    ("exports", "Export"),
    ("joints", "Joints"),
    ("flow", "Flow"),
    ("domain", "Domain"),
    ("engine", "Mesher"),
    ("layers", "Layers"),
    ("auto_refinement", "Refinement"),
    ("optimise", "Shape pass"),
    ("ground", "Ground"),
];

/// `s in (a, b, ...)` for a str.
fn among(s: &str, all: &[&str]) -> bool {
    all.contains(&s)
}

/// `str(v or "")`.
fn text_or_empty(v: &Value) -> R<String> {
    if truthy(v) {
        py_str(v)
    } else {
        Ok(String::new())
    }
}

/// `v.get(key) or w.get(...)`: the first truthy of `v.get(key)` for each key, else the last one read.
fn first_of(v: &Value, keys: &[&str]) -> R<Value> {
    let mut got = Value::Null;
    for k in keys {
        got = at(v, k)?;
        if truthy(&got) {
            break;
        }
    }
    Ok(got)
}

/// `v[key]`, with Python's errors.
fn subscript(v: &Value, key: &str) -> R<Value> {
    if is_mapping(v) {
        let items = items_of(v).unwrap_or_default();
        let found = items.into_iter().find(|(k, _)| k.as_str() == Some(key));
        return found
            .map(|(_, x)| x)
            .ok_or_else(|| format!("KeyError: '{key}'"));
    }
    Err(match type_name(v) {
        "list" | "tuple" => format!(
            "TypeError: {} indices must be integers or slices, not str",
            type_name(v)
        ),
        "str" => "TypeError: string indices must be integers, not 'str'".into(),
        kind => format!("TypeError: '{kind}' object is not subscriptable"),
    })
}

/// `{**a, **b, ...}`: Python's TypeError for what is no mapping.
fn merged(all: &[&Value]) -> R<Vec<(Value, Value)>> {
    let mut pairs = Vec::new();
    for v in all {
        let items = items_of(v)
            .ok_or_else(|| format!("TypeError: '{}' object is not a mapping", type_name(v)))?;
        pairs.extend(items.into_iter().map(|(k, x)| json!({ "$tuple": [k, x] })));
    }
    py_dict(&Some(Value::Array(pairs)))
}

/// `d[key] = value` on a dict's items.
fn set(d: &mut Vec<(Value, Value)>, key: &str, value: Value) {
    match d.iter_mut().find(|(k, _)| k.as_str() == Some(key)) {
        Some(slot) => slot.1 = value,
        None => d.push((json!(key), value)),
    }
}

/// `len(v)`.
fn py_len(v: &Value) -> R<usize> {
    iterate(v)
        .map(|all| all.len())
        .map_err(|_| format!("TypeError: object of type '{}' has no len()", type_name(v)))
}

/// `str(v).strip()` is not empty.
fn has_words(text: &str) -> bool {
    text.chars().any(|c| !py_space(c))
}

fn unworded_of(images: &Value, picks: &Value) -> R<String> {
    let mut sent = Vec::new();
    if truthy(images) {
        let n = py_len(images)?;
        sent.push(format!("{n} picture{}", if n != 1 { "s" } else { "" }));
    }
    if truthy(picks) {
        sent.push("faces they picked".to_owned());
    }
    if !sent.is_empty() {
        return Ok(format!(
            "[The user sent {} with no words. Look at what they sent and answer it.]",
            sent.join(" and ")
        ));
    }
    Ok(FIRST_ASK.to_owned())
}

fn has_card_of(row: &Value) -> R<bool> {
    if truthy(&at(row, "card")?) || truthy(&at(row, "plan")?) {
        return Ok(true);
    }
    Ok(equal(&at(row, "status")?, &json!(DONE)) && truthy(&at(row, "proceed")?))
}

fn overdue(row: &Value, now: f64) -> R<bool> {
    let since = first_of(row, &["began", "since"])?;
    let since = if truthy(&since) { number(&since)? } else { 0.0 };
    Ok(now - since > OVERDUE_S)
}

fn status_of(row: &Value) -> R<String> {
    text_or_empty(&at(row, "status")?)
}

fn going(row: &Value, now: f64) -> R<bool> {
    Ok(!row.is_null() && truthy(row) && among(&status_of(row)?, &GOING) && !overdue(row, now)?)
}

fn slot(key: &Value, own: Value, old: &Value) -> R<Value> {
    if !own.is_null() {
        return Ok(own);
    }
    let old = if truthy(old) { old.clone() } else { json!({}) };
    let mine = equal(&at(&old, "key")?, key) && truthy(&at(&old, "status")?);
    Ok(if mine { old } else { Value::Null })
}

fn latest(pointer: &Value, own: &Value, plan: &Value) -> R<Value> {
    let key = text_or_empty(&at(pointer, "key")?)?;
    let own = if truthy(own) { own.clone() } else { json!({}) };
    let mut out = merged(&[pointer, &own])?;
    if truthy(plan) {
        let view = dict_value(out.clone());
        let newer = !equal(&at(plan, "key")?, &json!(key)) && {
            let (at_, ended) = (at(plan, "at")?, at(&view, "ended")?);
            let at_ = if truthy(&at_) { number(&at_)? } else { 0.0 };
            let ended = if truthy(&ended) { number(&ended)? } else { 0.0 };
            at_ > ended
        };
        let said = at(plan, "plan")?;
        if truthy(&said) && (text_or_empty(&at(&view, "plan")?)?.is_empty() || newer) {
            set(&mut out, "plan", json!(py_str(&subscript(plan, "plan")?)?));
            if newer {
                set(&mut out, "proceed", json!(truthy(&at(plan, "proceed")?)));
            }
        }
        if truthy(&at(plan, "card")?) {
            set(&mut out, "card", json!(true));
        }
    }
    Ok(dict_value(out))
}

fn superseded(now: &Value, key: &Value) -> R<bool> {
    Ok(truthy(&at(now, "key")?)
        && py_str(&subscript(now, "key")?)? != py_str(key)?
        && among(&status_of(now)?, &ENDED))
}

fn card_state(row: &Value, now: f64) -> R<&'static str> {
    if !is_mapping(row) {
        return Ok(UNKNOWN);
    }
    if has_card_of(row)? {
        return Ok(UP);
    }
    let status = status_of(row)?;
    if among(&status, &GOING) {
        return Ok(if overdue(row, now)? { FAILED } else { THINKING });
    }
    Ok(if status == "failed" { FAILED } else { ANSWERED })
}

fn turns(got: &Value) -> R<Value> {
    let got = if truthy(got) { got.clone() } else { json!({}) };
    let mut kept = Vec::new();
    for t in items(&at(&got, "turns")?)? {
        if is_mapping(&t) && truthy(&at(&t, "key")?) {
            kept.push(t);
        }
    }
    let running = at(&got, "running")?;
    let running = if truthy(&running) {
        running
    } else {
        Value::Null
    };
    Ok(json!({"turns": kept, "running": running}))
}

fn running_key(line: &Value, now: f64) -> R<Value> {
    let run = at(line, "running")?;
    let run = if truthy(&run) { run } else { json!({}) };
    if !truthy(&at(&run, "key")?) {
        return Ok(json!(""));
    }
    let began = at(&run, "at")?;
    let began = if truthy(&began) { number(&began)? } else { 0.0 };
    if now - began > TURN_STOP_S + 120.0 {
        return Ok(json!(""));
    }
    Ok(json!(py_str(&subscript(&run, "key")?)?))
}

fn turn_keys(line: &Value, pointer: &Value) -> R<Value> {
    let mut keys: Vec<String> = Vec::new();
    for t in iterate(&subscript(line, "turns")?)? {
        if !truthy(&at(&t, "kind")?) {
            keys.push(py_str(&subscript(&t, "key")?)?);
        }
    }
    let pointer = if truthy(pointer) {
        pointer.clone()
    } else {
        json!({})
    };
    for k in items(&at(&pointer, "asked")?)? {
        if truthy(&k) {
            keys.push(py_str(&k)?);
        }
    }
    let mut once: Vec<String> = Vec::new();
    for k in keys {
        if !once.contains(&k) {
            once.push(k);
        }
    }
    Ok(json!(once))
}

fn last_answered(line: &Value) -> R<Value> {
    let mut last = Value::Null;
    for t in iterate(&subscript(line, "turns")?)? {
        if truthy(&at(&t, "ended")?) {
            last = t;
        }
    }
    Ok(last)
}

fn through_confirmed(patches: &Value, input_kind: &Value) -> R<bool> {
    let mut kinds = Vec::new();
    for p in items(patches)? {
        if is_mapping(&p) {
            kinds.push(text_or_empty(&at(&p, "type")?)?);
        }
    }
    let both = ["inlet", "outlet"]
        .iter()
        .all(|k| kinds.iter().any(|x| x == k));
    Ok(both && has_words(&text_or_empty(input_kind)?))
}

fn followup(messages: &Value, job: &Value, note: &Value) -> R<Value> {
    for m in items(messages)?.iter().rev() {
        if !is_mapping(m) || !equal(&at(m, "role")?, &json!("assistant")) {
            continue;
        }
        if !equal(&json!(text_or_empty(&at(m, "followup_of")?)?), job) {
            continue;
        }
        let mut said = Vec::new();
        for i in items(&at(m, "followup")?)? {
            said.push(json!(py_str(&i)?));
        }
        if !said.iter().any(|s| equal(note, s)) {
            continue;
        }
        let or_none = |v: Value| if truthy(&v) { v } else { Value::Null };
        return Ok(json!({
            "line": text_or_empty(&at(m, "content")?)?,
            "job_id": or_none(at(m, "job_id")?),
            "change_of": or_none(at(m, "change_of")?),
        }));
    }
    Ok(Value::Null)
}

/// `[*(v or [])]`, with Python's error for what is no iterable.
fn unpacked(v: &Value) -> R<Vec<Value>> {
    if !truthy(v) {
        return Ok(Vec::new());
    }
    iterate(v).map_err(|_| {
        format!(
            "TypeError: Value after * must be an iterable, not {}",
            type_name(v)
        )
    })
}

/// `_user_quotes`: the user's own words a command's numbers came from.
fn user_quotes(command: &Value) -> R<Vec<String>> {
    let src = at(command, "sources")?;
    let found = if is_mapping(&src) {
        let items = items_of(&src).unwrap_or_default();
        if items.iter().any(|(k, _)| k.as_str() == Some("from")) {
            vec![src.clone()]
        } else {
            items.into_iter().map(|(_, x)| x).collect()
        }
    } else {
        Vec::new()
    };
    let mut out: Vec<String> = Vec::new();
    for s in &found {
        if !is_mapping(s) || !equal(&at(s, "from")?, &json!("user")) {
            continue;
        }
        if !has_words(&text_or_empty(&at(s, "quote")?)?) {
            continue;
        }
        let quote = py_str(&at(s, "quote")?)?;
        let quote = quote.trim_matches(py_space).to_owned();
        if !out.contains(&quote) {
            out.push(quote);
        }
    }
    Ok(out)
}

/// `_place`: where a command applies, in the user's terms.
fn place(r#where: &Value, names: &[(String, String)]) -> R<String> {
    let all = if matches!(type_name(r#where), "list" | "tuple") {
        iterate(r#where)?
    } else if truthy(r#where) {
        vec![r#where.clone()]
    } else {
        Vec::new()
    };
    let mut said: Vec<Value> = Vec::new();
    for w in all {
        let w = if is_mapping(&w) {
            first_of(&w, &["name", "label"]).map(|v| if truthy(&v) { v } else { json!("") })?
        } else {
            json!(py_str(&w)?)
        };
        let word = if equal(&w, &json!("all")) {
            json!("the whole part")
        } else {
            hashable(&w)?;
            match w.as_str().and_then(|s| names.iter().find(|(k, _)| k == s)) {
                Some((_, name)) => json!(name),
                None => w,
            }
        };
        if truthy(&word) && !said.iter().any(|s| equal(s, &word)) {
            said.push(word);
        }
    }
    let mut parts = Vec::new();
    for (i, s) in said.iter().enumerate() {
        match s.as_str() {
            Some(s) => parts.push(s.to_owned()),
            None => {
                return Err(format!(
                    "TypeError: sequence item {i}: expected str instance, {} found",
                    type_name(s)
                ));
            }
        }
    }
    let text = parts.join(", ");
    let mut chars = text.chars();
    Ok(match chars.next() {
        Some(c) => known_case(c, c.to_uppercase().collect()) + chars.as_str(),
        None => String::new(),
    })
}

/// `_op_label`: a command's row label when it applies to no place.
fn op_label(op: &str, purpose: &Value) -> R<String> {
    if op == "count_target" {
        let cells = lower(&text_or_empty(purpose)?).starts_with("cfd");
        return Ok(if cells {
            "Cell target"
        } else {
            "Element target"
        }
        .to_owned());
    }
    Ok(match OP_WORDS.iter().find(|(k, _)| *k == op) {
        Some((_, words)) => (*words).to_owned(),
        None => capitalize(&op.replace('_', " ")),
    })
}

fn requirements(controls: &Value, purpose: &Value) -> R<Value> {
    let controls: Vec<Value> = items(controls)?.into_iter().filter(is_mapping).collect();
    let mut names: Vec<(String, String)> = Vec::new();
    for c in &controls {
        if !equal(&at(c, "op")?, &json!("group")) || !truthy(&at(c, "name")?) {
            continue;
        }
        let mut all = unpacked(&at(c, "faces")?)?;
        all.extend(unpacked(&at(c, "parts")?)?);
        for f in all {
            let (f, name) = (py_str(&f)?, py_str(&subscript(c, "name")?)?);
            match names.iter_mut().find(|(k, _)| *k == f) {
                Some(slot) => slot.1 = name,
                None => names.push((f, name)),
            }
        }
    }
    let mut rows: Vec<(String, Value)> = Vec::new();
    for c in &controls {
        let quotes = user_quotes(c)?;
        if equal(&at(c, "op")?, &json!("group")) || quotes.is_empty() {
            continue;
        }
        let r#where = first_of(c, &["where", "faces", "parts"])?;
        let mut label = place(&r#where, &names)?;
        if label.is_empty() {
            label = op_label(&text_or_empty(&at(c, "op")?)?, purpose)?;
        }
        let key = dumps_sorted(&json!([at(c, "op")?, r#where]), true)?;
        let said: String = quotes.join("; ").chars().take(200).collect();
        let row = json!([label, said]);
        match rows.iter_mut().find(|(k, _)| *k == key) {
            Some(slot) => slot.1 = row,
            None => rows.push((key, row)),
        }
    }
    Ok(Value::Array(rows.into_iter().map(|(_, r)| r).collect()))
}

/// Port of `unworded` (`src/meshpipeline/application/engineer_state.py:20`).
pub fn unworded(images: Value, picks: Value) -> Result<String, String> {
    let got = unworded_of(&unlone(images)?, &unlone(picks)?);
    answer(got.map(Value::String)).map(|v| v.as_str().unwrap_or_default().to_owned())
}

/// Port of `has_card` (`src/meshpipeline/application/engineer_state.py:46`).
pub fn has_card(row: Value) -> Result<bool, String> {
    answer(unlone(row).and_then(|r| has_card_of(&r).map(Value::Bool)))
        .map(|v| v == Value::Bool(true))
}

/// Port of `image_rows` (`src/meshpipeline/application/engineer_state.py:56`).
pub fn image_rows(images: Value) -> Result<Value, String> {
    let rows = |images: Value| -> R<Value> {
        let mut out = Vec::new();
        for r in items(&images)? {
            if !is_mapping(&r) || !equal(&at(&r, "kind")?, &json!("image")) {
                continue;
            }
            let mut row = Vec::new();
            for k in ["id", "kind", "mime", "name"] {
                row.push((json!(k), at(&r, k)?));
            }
            out.push(dict_value(row));
        }
        Ok(Value::Array(out))
    };
    answer(unlone(images).and_then(rows))
}

/// Port of `overdue_at` (`src/meshpipeline/application/engineer_state.py:61`).
pub fn overdue_at(row: Value, now: f64) -> Result<bool, String> {
    answer(unlone(row).and_then(|r| overdue(&r, now).map(Value::Bool)))
        .map(|v| v == Value::Bool(true))
}

/// Port of `going_at` (`src/meshpipeline/application/engineer_state.py:67`).
pub fn going_at(row: Option<Value>, now: f64) -> Result<bool, String> {
    let row = row.unwrap_or(Value::Null);
    answer(unlone(row).and_then(|r| going(&r, now).map(Value::Bool)))
        .map(|v| v == Value::Bool(true))
}

/// Port of `slot_of` (`src/meshpipeline/application/engineer_state.py:72`).
pub fn slot_of(key: Value, own: Option<Value>, old: Option<Value>) -> Result<Value, String> {
    let (own, old) = (own.unwrap_or(Value::Null), old.unwrap_or(Value::Null));
    answer((|| slot(&unlone(key)?, unlone(own)?, &unlone(old)?))())
}

/// Port of `latest_of` (`src/meshpipeline/application/engineer_state.py:82`).
pub fn latest_of(pointer: Value, own: Option<Value>, plan: Value) -> Result<Value, String> {
    let own = own.unwrap_or(Value::Null);
    answer((|| {
        latest(&unlone(pointer)?, &unlone(own)?, &unlone(plan)?)
    })())
}

/// Port of `superseded_of` (`src/meshpipeline/application/engineer_state.py:99`).
pub fn superseded_of(now: Value, key: Value) -> Result<bool, String> {
    answer((|| {
        superseded(&unlone(now)?, &unlone(key)?).map(Value::Bool)
    })())
    .map(|v| v == Value::Bool(true))
}

/// Port of `card_state_of` (`src/meshpipeline/application/engineer_state.py:104`).
pub fn card_state_of(row: Value, now: f64) -> Result<String, String> {
    answer(unlone(row).and_then(|r| card_state(&r, now).map(|s| json!(s))))
        .map(|v| v.as_str().unwrap_or_default().to_owned())
}

/// Port of `turns_of` (`src/meshpipeline/application/engineer_state.py:116`).
pub fn turns_of(got: Option<Value>) -> Result<Value, String> {
    answer(unlone(got.unwrap_or(Value::Null)).and_then(|g| turns(&g)))
}

/// Port of `running_key_of` (`src/meshpipeline/application/engineer_state.py:123`).
pub fn running_key_of(line: Value, now: f64) -> Result<Value, String> {
    answer(unlone(line).and_then(|l| running_key(&l, now)))
}

/// Port of `turn_keys_of` (`src/meshpipeline/application/engineer_state.py:131`).
pub fn turn_keys_of(line: Value, pointer: Option<Value>) -> Result<Value, String> {
    let pointer = pointer.unwrap_or(Value::Null);
    answer((|| turn_keys(&unlone(line)?, &unlone(pointer)?))())
}

/// Port of `last_answered_of` (`src/meshpipeline/application/engineer_state.py:139`).
pub fn last_answered_of(line: Value) -> Result<Value, String> {
    answer(unlone(line).and_then(|l| last_answered(&l)))
}

/// Port of `through_confirmed_data` (`src/meshpipeline/application/engineer_state.py:145`).
pub fn through_confirmed_data(intake_patches: Value, input_kind: Value) -> Result<bool, String> {
    let got = (|| through_confirmed(&unlone(intake_patches)?, &unlone(input_kind)?))();
    answer(got.map(Value::Bool)).map(|v| v == Value::Bool(true))
}

/// Port of `followup_line` (`src/meshpipeline/application/engineer_state.py:151`).
pub fn followup_line(messages: Value, job: Value, note: Value) -> Result<Value, String> {
    answer((|| {
        followup(&unlone(messages)?, &unlone(job)?, &unlone(note)?)
    })())
}

/// Port of `requirement_rows` (`src/meshpipeline/application/engineer_state.py:204`).
///
/// `purpose` defaults to `"fea"` in the source.
pub fn requirement_rows(controls: Option<Value>, purpose: Option<Value>) -> Result<Value, String> {
    let controls = controls.unwrap_or(Value::Null);
    let purpose = purpose.unwrap_or_else(|| json!("fea"));
    answer((|| requirements(&unlone(controls)?, &unlone(purpose)?))())
}
