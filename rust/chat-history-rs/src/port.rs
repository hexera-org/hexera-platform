//! The Rust port of `src/meshpipeline/application/chat_history.py`: what GET /api/v1/chat/history decides - which
//! owed and unasked replies are kept and how, what a collected reply says, the messages the browser is shown, the
//! conversation's latest run (CPython's `uuid.UUID(str)` included), whether the part check is open again, and the
//! answer. Chat text may hold a lone surrogate (half an emoji): every value is carried through `turn_rs::port::carry`,
//! and the ports this one calls are given their values back as the bindings send them.

#![forbid(unsafe_code)]

use engineer_state_rs::port::{DONE, QUEUED, RUNNING, STOPPED};
use ground_plane_rs::port::{digit, iterate, type_name};
use serde_json::{Value, json};
use turn_rs::port::carry::{answer, call, relone, unlone};
use turn_rs::port::dicts::{dict_value, get_in, hashable, items_of, py_dict};
use turn_rs::port::{at, at_or, equal, is_mapping, items, py_str, str_or_empty};
use vocabulary_rs::port::truthy;

type R<T> = Result<T, String>;

/// said when a talk turn could not be answered (the plan still stands; the user may send again or Proceed)
pub const NO_ANSWER: &str = concat!(
    "Opus could not answer that just now. Send the message again, or press Proceed to build the plan as it ",
    "stands."
);
/// the same before any plan was given: there is nothing to press Proceed on
pub const NO_PLAN_YET: &str = "Opus could not finish that just now, so there is no plan yet. The next message asks Opus again.";
/// the kept message of a turn stopped before it wrote anything
pub const STOPPED_WORD: &str = "Stopped.";
/// card_rule's and route_set's request states
const ASKED: &str = "asked";
const FAILED: &str = "failed";

// ------------------------------------------------------------------------------------------------ Python's values

/// Every argument with its lone surrogates carried.
fn carried<const N: usize>(args: [Value; N]) -> R<[Value; N]> {
    let all: Vec<Value> = args.into_iter().map(unlone).collect::<R<_>>()?;
    all.try_into()
        .map_err(|_| "SystemError: an argument was lost".to_owned())
}

/// `v[key]` for a str key, with Python's errors.
fn subscript(v: &Value, key: &str) -> R<Value> {
    if is_mapping(v) {
        return at(v, key)
            .ok()
            .filter(|_| items_of(v).is_some_and(|i| i.iter().any(|(k, _)| k == key)))
            .ok_or_else(|| format!("KeyError: '{key}'"));
    }
    Err(match type_name(v) {
        "list" => "TypeError: list indices must be integers or slices, not str".into(),
        "tuple" => "TypeError: tuple indices must be integers or slices, not str".into(),
        "str" => "TypeError: string indices must be integers, not 'str'".into(),
        "bytes" => "TypeError: byte indices must be integers or slices, not str".into(),
        kind => format!("TypeError: '{kind}' object is not subscriptable"),
    })
}

/// `{**v}`: a mapping's items, Python's TypeError for anything else.
fn spread(v: &Value) -> R<Vec<(Value, Value)>> {
    items_of(v).ok_or_else(|| format!("TypeError: '{}' object is not a mapping", type_name(v)))
}

/// `d[key] = value` on a dict's items (a str key replaces the same str key where it stands).
fn put(d: &mut Vec<(Value, Value)>, key: &str, value: Value) {
    match d.iter_mut().find(|(k, _)| k == key) {
        Some(slot) => slot.1 = value,
        None => d.push((json!(key), value)),
    }
}

/// `{**a, **b}` of two item lists.
fn merged(mut d: Vec<(Value, Value)>, more: Vec<(Value, Value)>) -> Vec<(Value, Value)> {
    for (k, x) in more {
        match d
            .iter_mut()
            .find(|(have, _)| have.is_string() && *have == k)
        {
            Some(slot) => slot.1 = x,
            None => d.push((k, x)),
        }
    }
    d
}

/// `v == text`.
fn is(v: &Value, text: &str) -> bool {
    equal(v, &json!(text))
}

/// `{str(m.get("reply_key")) for m in messages or [] if isinstance(m, dict) and m.get("reply_key")}`.
fn reply_keys(messages: &Value) -> R<Vec<String>> {
    let mut have = Vec::new();
    for m in items(messages)? {
        if is_mapping(&m) {
            let key = at(&m, "reply_key")?;
            if truthy(&key) {
                have.push(py_str(&key)?);
            }
        }
    }
    Ok(have)
}

/// `k in have` for a set of str: Python's TypeError for what cannot be hashed.
fn among(k: &Value, have: &[String]) -> R<bool> {
    // (a set is looked up as the frozenset of its items: set.__contains__ does that)
    if type_name(k) != "set" {
        hashable(k)?;
    }
    Ok(k.as_str().is_some_and(|s| have.iter().any(|h| h == s)))
}

/// `for a, b in collected`: one item unpacked into two, with Python's errors.
fn pair(v: &Value) -> R<(Value, Value)> {
    let got = iterate(v).map_err(|_| {
        format!(
            "TypeError: cannot unpack non-iterable {} object",
            type_name(v)
        )
    })?;
    match got.as_slice() {
        [a, b] => Ok((a.clone(), b.clone())),
        [] | [_] => Err(format!(
            "ValueError: not enough values to unpack (expected 2, got {})",
            got.len()
        )),
        _ => Err("ValueError: too many values to unpack (expected 2)".into()),
    }
}

/// A value from the bindings' Option (`None` arrives as either).
fn given(v: Option<Value>) -> Value {
    v.unwrap_or(Value::Null)
}

// ----------------------------------------------------------------------------------- CPython's uuid.UUID(str)

/// `int(text, 16)` of a str of at most 32 characters, None for its ValueError: a str with any character past ASCII
/// has its spaces and decimal digits read as ASCII first (anything else there is no digit); then ASCII spaces around,
/// a sign, a `0x` prefix with one optional `_` after it, and digits with single underscores between them.
fn hex_int(text: &str) -> Option<u128> {
    let ascii = text.is_ascii();
    let one = |c: char| match digit(c) {
        _ if ascii || c < '\u{7F}' => c,
        Some(d) => char::from(b'0' + d),
        None if c.is_whitespace() => ' ',
        None => '?',
    };
    let text: String = text.chars().map(one).collect();
    let body = text.trim_matches([' ', '\t', '\n', '\r', '\u{b}', '\u{c}']);
    let unsigned = body.strip_prefix(['+', '-']).unwrap_or(body);
    let digits = match unsigned
        .strip_prefix("0x")
        .or_else(|| unsigned.strip_prefix("0X"))
    {
        Some(rest) => rest.strip_prefix('_').unwrap_or(rest),
        None => unsigned,
    };
    let groups: Vec<&str> = digits.split('_').collect();
    if groups
        .iter()
        .any(|g| g.is_empty() || !g.bytes().all(|b| b.is_ascii_hexdigit()))
    {
        return None;
    }
    let n = u128::from_str_radix(&groups.concat(), 16).ok()?;
    // (a minus sign is never left: uuid.UUID drops every '-' first; -0 is 0)
    (!body.starts_with('-') || n == 0).then_some(n)
}

/// `str(uuid.UUID(text))`, None for its ValueError.
fn uuid_text(text: &str) -> Option<String> {
    let hex = text.replace("urn:", "").replace("uuid:", "");
    let hex = hex.trim_matches(['{', '}']).replace('-', "");
    if hex.chars().count() != 32 {
        return None;
    }
    let h = format!("{:032x}", hex_int(&hex)?);
    Some(format!(
        "{}-{}-{}-{}-{}",
        &h[..8],
        &h[8..12],
        &h[12..16],
        &h[16..20],
        &h[20..]
    ))
}

// ------------------------------------------------------------------------------------------------ the answer

fn waits_of(card: &Value) -> R<bool> {
    Ok(truthy(card)
        && is(&subscript(card, "kind")?, "plan")
        && truthy(&subscript(card, "can_approve")?))
}

/// Port of `waits` (`src/meshpipeline/application/chat_history.py:41`).
pub fn waits(card: Option<Value>) -> Result<bool, String> {
    let _call = call();
    waits_of(&unlone(given(card))?).map_err(turn_rs::port::carry::out_err)
}

/// Port of `opus_brief` (`src/meshpipeline/application/chat_history.py:49`).
pub fn opus_brief() -> Result<Value, String> {
    Ok(json!({"mesh_plan": {"engineer": true}}))
}

/// Port of `history_messages` (`src/meshpipeline/application/chat_history.py:53`): on the values as the bindings send
/// them, as user-notes-rs takes them.
pub fn history_messages(messages: Value) -> Result<Value, String> {
    let mut out = Vec::new();
    for m in iterate(&messages)? {
        let user = is_mapping(&m) && is(&at(&m, "role")?, "user");
        if user && user_notes_rs::port::system_written(at(&m, "content")?)? {
            continue;
        }
        out.push(user_notes_rs::port::for_browser(m)?);
    }
    Ok(Value::Array(out))
}

/// Port of `history_body` (`src/meshpipeline/application/chat_history.py:62`).
#[expect(
    clippy::too_many_arguments,
    reason = "the original's signature: one per field of the answer"
)]
pub fn history_body(
    session_id: Value,
    messages: Value,
    choices: Value,
    brief: Option<Value>,
    filename: Value,
    card: Option<Value>,
    job_id: Option<Value>,
    last_job_id: Option<Value>,
    engineer_reply: Option<Value>,
    restage: Value,
    opus: Value,
) -> Result<Value, String> {
    let args = [
        session_id,
        messages,
        choices,
        given(brief),
        filename,
        given(card),
        given(job_id),
        given(last_job_id),
        given(engineer_reply),
        restage,
        opus,
    ];
    let body = |[s, m, c, b, f, card, j, l, e, r, o]: [Value; 11]| -> R<Value> {
        let filename = str_or_empty(&f)?;
        let waits = waits_of(&card)?;
        Ok(json!({
            "session_id": s, "messages": m, "choices": c, "brief": b, "geometry_filename": filename,
            "card": card, "awaiting_confirmation": waits, "job_id": j, "last_job_id": l,
            "engineer_reply": e, "restage": r, "opus": o,
        }))
    };
    answer(carried(args).and_then(body))
}

fn last_job(job_id: &Value, messages: &Value, gate: &Value) -> R<Value> {
    if truthy(job_id) {
        return Ok(json!(py_str(job_id)?));
    }
    let listed = if truthy(messages) {
        relone(messages.clone())
    } else {
        json!([])
    };
    let marked = message_runs_rs::port::marked_runs(listed)?;
    if let Some(last) = marked.last() {
        return unlone(last.clone());
    }
    let gate = py_dict(&Some(gate.clone()))?;
    let approval = gate
        .into_iter()
        .find(|(k, _)| k == "approval")
        .map_or(Value::Null, |(_, x)| x);
    let raw = get_in(&approval, "job_id")?;
    if !truthy(&raw) {
        return Ok(Value::Null);
    }
    Ok(uuid_text(&py_str(&raw)?).map_or(Value::Null, Value::String))
}

/// Port of `last_job_of` (`src/meshpipeline/application/chat_history.py:96`).
pub fn last_job_of(job_id: Value, messages: Value, gate: Value) -> Result<Value, String> {
    answer(carried([job_id, messages, gate]).and_then(|[j, m, g]| last_job(&j, &m, &g)))
}

/// Port of `open_again` (`src/meshpipeline/application/chat_history.py:108`).
pub fn open_again(row: Option<Value>, declared: Value) -> Result<bool, String> {
    let _call = call();
    let [row, declared] = carried([given(row), declared])?;
    Ok(truthy(&row) && is(&at(&row, "state")?, DONE) && !truthy(&declared))
}

// ------------------------------------------------------------------------------------- the replies kept by a read

fn owed_keys_of(owed: &Value, messages: &Value, keys: &Value) -> R<Value> {
    let latest = str_or_empty(&at_or(owed, "key")?)?;
    let have = reply_keys(messages)?;
    let mut out = Vec::new();
    for k in iterate(keys)? {
        if !is(&k, &latest) && !among(&k, &have)? {
            out.push(k);
        }
    }
    if !latest.is_empty() {
        out.push(json!(latest));
    }
    Ok(Value::Array(out))
}

/// Port of `owed_keys` (`src/meshpipeline/application/chat_history.py:115`).
pub fn owed_keys(owed: Option<Value>, messages: Value, keys: Value) -> Result<Value, String> {
    let args = carried([given(owed), messages, keys]);
    answer(args.and_then(|[o, m, k]| owed_keys_of(&o, &m, &k)))
}

fn owed_of(collected: &Value) -> R<Value> {
    let (mut kept, mut going) = (false, Vec::new());
    for one in iterate(collected)? {
        let (key, status) = pair(&one)?;
        kept = kept || ["done", "failed", "stopped"].iter().any(|s| is(&status, s));
        if is(&status, "queued") || is(&status, "thinking") {
            going.push((status, key));
        }
    }
    let running = going
        .iter()
        .find(|(st, _)| is(st, "thinking"))
        .map_or(Value::Null, |(_, k)| k.clone());
    let first = going.first().map_or(Value::Null, |(_, k)| k.clone());
    let key = if truthy(&running) { running } else { first };
    Ok(json!({"$tuple": [key, kept]}))
}

/// Port of `owed_result` (`src/meshpipeline/application/chat_history.py:123`).
pub fn owed_result(collected: Value) -> Result<Value, String> {
    answer(unlone(collected).and_then(|c| owed_of(&c)))
}

fn unasked_of(done: &Value, messages: &Value) -> R<Value> {
    let have = reply_keys(messages)?;
    let mut out = Vec::new();
    for row in iterate(done)? {
        let key = subscript(&row, "key")?;
        if among(&key, &have)? || !truthy(&at(&row, "reply")?) {
            continue;
        }
        let reply = py_str(&subscript(&row, "reply")?)?;
        let stopped = is(&at(&row, "status")?, STOPPED);
        let extra = if stopped {
            json!({"stopped": true})
        } else {
            Value::Null
        };
        out.push(json!({"key": key, "reply": reply, "extra": extra}));
    }
    Ok(Value::Array(out))
}

/// Port of `unasked_kept` (`src/meshpipeline/application/chat_history.py:136`).
pub fn unasked_kept(done: Value, messages: Value) -> Result<Value, String> {
    answer(carried([done, messages]).and_then(|[d, m]| unasked_of(&d, &m)))
}

/// Port of `reply_kept` (`src/meshpipeline/application/chat_history.py:149`).
pub fn reply_kept(messages: Value, key: Value) -> Result<bool, String> {
    let _call = call();
    let [messages, key] = carried([messages, key])?;
    for m in items(&messages)? {
        if is_mapping(&m) && equal(&at(&m, "reply_key")?, &key) {
            return Ok(true);
        }
    }
    Ok(false)
}

// ----------------------------------------------------------------------------------------- one reply collected

fn doing(got: &Value, key: &Value) -> R<Value> {
    if is_mapping(got) && equal(&at(got, "key")?, key) {
        return Ok(json!(str_or_empty(&at(got, "doing")?)?));
    }
    Ok(json!(""))
}

/// Port of `doing_of` (`src/meshpipeline/application/chat_history.py:155`).
pub fn doing_of(got: Value, key: Value) -> Result<Value, String> {
    answer(carried([got, key]).and_then(|[g, k]| doing(&g, &k)))
}

fn step(key: Value, got: Value, un: Value, now: f64) -> R<Value> {
    let got = if got.is_null() {
        if un.is_null() {
            return Ok(json!({"answer": {"status": "gone"}, "doing": false}));
        }
        if !truthy(&at(&un, "reply")?) {
            return Ok(json!({"answer": {"status": RUNNING}, "doing": true}));
        }
        let mut row = spread(&un)?;
        put(&mut row, "key", key);
        put(&mut row, "plan", json!(""));
        put(&mut row, "card", json!(true));
        dict_value(row)
    } else {
        got
    };
    let status = str_or_empty(&at(&got, "status")?)?;
    if status == QUEUED || status == RUNNING {
        if engineer_state_rs::port::overdue_at(relone(got.clone()), now)? {
            let mut row = spread(&got)?;
            put(&mut row, "reply", json!(NO_ANSWER));
            return Ok(json!({"status": "failed", "row": dict_value(row)}));
        }
        let going = status == RUNNING;
        return Ok(json!({"answer": {"status": status}, "doing": going}));
    }
    Ok(json!({"status": status, "row": got}))
}

/// Port of `collect_step` (`src/meshpipeline/application/chat_history.py:160`).
pub fn collect_step(
    key: Value,
    got: Option<Value>,
    un: Option<Value>,
    now: f64,
) -> Result<Value, String> {
    let args = carried([key, given(got), given(un)]);
    answer(args.and_then(|[k, g, u]| step(k, g, u, now)))
}

fn doing_too(answer: &Value, words: Value) -> R<Value> {
    let mut out = spread(answer)?;
    if truthy(&words) {
        out = merged(out, vec![(json!("doing"), words)]);
    }
    Ok(dict_value(out))
}

/// Port of `with_doing` (`src/meshpipeline/application/chat_history.py:181`).
pub fn with_doing(answer: Value, words: Value) -> Result<Value, String> {
    turn_rs::port::carry::answer(carried([answer, words]).and_then(|[a, w]| doing_too(&a, w)))
}

fn ended(status: &Value, got: &Value) -> R<Value> {
    let stopped = is(status, STOPPED);
    let mut reply = str_or_empty(&at(got, "reply")?)?;
    if reply.is_empty() {
        reply = (if stopped { STOPPED_WORD } else { NO_ANSWER }).to_owned();
    }
    let plan = reply == NO_ANSWER && !engineer_state_rs::port::has_card(relone(got.clone()))?;
    Ok(json!({"reply": reply, "plan": plan, "stopped": stopped}))
}

/// Port of `ended_reply` (`src/meshpipeline/application/chat_history.py:186`).
pub fn ended_reply(status: Value, got: Value) -> Result<Value, String> {
    answer(carried([status, got]).and_then(|[s, g]| ended(&s, &g)))
}

/// Port of `planless_reply` (`src/meshpipeline/application/chat_history.py:194`).
pub fn planless_reply(reply: Value, plan: Value) -> Result<Value, String> {
    let _call = call();
    if engineer_state_rs::port::has_card(plan)? {
        Ok(reply)
    } else {
        Ok(json!(NO_PLAN_YET))
    }
}

fn answered(status: &Value, reply: Value, got: &Value, extras: &Value) -> R<Value> {
    let stopped = is(status, STOPPED);
    let ended = if is(status, DONE) || stopped {
        status.clone()
    } else {
        json!("failed")
    };
    let plan = str_or_empty(&at(got, "plan")?)?;
    let mut out = vec![
        (json!("status"), ended),
        (json!("reply"), reply),
        (json!("plan"), json!(plan)),
    ];
    out = merged(out, spread(extras)?);
    if stopped {
        out = merged(out, vec![(json!("stopped"), json!(true))]);
    }
    if truthy(&at(got, "corrected")?) {
        out = merged(out, vec![(json!("corrected"), json!(true))]);
    }
    Ok(dict_value(out))
}

/// Port of `collect_answer` (`src/meshpipeline/application/chat_history.py:199`).
pub fn collect_answer(
    status: Value,
    reply: Value,
    got: Value,
    extras: Value,
) -> Result<Value, String> {
    let args = carried([status, reply, got, extras]);
    answer(args.and_then(|[s, r, g, e]| answered(&s, r, &g, &e)))
}

/// Port of `answer_asked` (`src/meshpipeline/application/chat_history.py:211`).
pub fn answer_asked(rec: Value) -> Result<bool, String> {
    let _call = call();
    let rec = unlone(rec)?;
    let asked = at(&rec, "asked")?;
    Ok(turn_rs::port::dicts::py_type(&asked) == "dict" && truthy(&at(&asked, "question")?))
}

// ---------------------------------------------------------------------- what a collected reply set going (peeks)

/// Port of `again_due` (`src/meshpipeline/application/chat_history.py:218`).
pub fn again_due(row: Option<Value>) -> Result<String, String> {
    let _call = call();
    let row = unlone(given(row))?;
    if row.is_null() {
        return Ok(String::new());
    }
    let state = at(&row, "state")?;
    Ok(if is(&state, FAILED) {
        ""
    } else if is(&state, DONE) {
        "done"
    } else {
        "open"
    }
    .to_owned())
}

fn pending(row: Value, key: &Value) -> R<Value> {
    if !truthy(&row) || !is(&at(&row, "state")?, ASKED) || !truthy(&at(&row, "key")?) {
        return Ok(Value::Null);
    }
    if key.is_null() || py_str(&at(&row, "key")?)? == py_str(key)? {
        return Ok(row);
    }
    Ok(Value::Null)
}

/// Port of `pending_of` (`src/meshpipeline/application/chat_history.py:226`).
///
/// `key` defaults to `None` in the source.
pub fn pending_of(row: Option<Value>, key: Option<Value>) -> Result<Value, String> {
    let args = carried([given(row), given(key)]);
    answer(args.and_then(|[r, k]| pending(r, &k)))
}

// -------------------------------------------------------- the reply's poll (GET /chat/engineer/{session_id}/{key})

/// how long after its run ended a message's follow-up is waited for when the run's end never said it was dealt with
pub const FOLLOWUP_GIVE_UP_S: f64 = 15.0 * 60.0;
/// persistence/job_state.TERMINAL_STATES, as their values
const TERMINAL: [&str; 3] = ["succeeded", FAILED, "cancelled"];

fn again_of(row: &Value) -> R<Value> {
    let mut out = vec![(json!("restage"), json!(true))];
    if truthy(&at(row, "reply")?) {
        let reply = subscript(row, "reply")?;
        out.push((json!("then"), json!({"reply": reply, "choices": []})));
    }
    Ok(dict_value(out))
}

/// Port of `again_answer` (`src/meshpipeline/application/chat_history.py`).
pub fn again_answer(row: Value) -> Result<Value, String> {
    answer(unlone(row).and_then(|r| again_of(&r)))
}

/// `{**(v or {})}`.
fn spread_or_empty(v: &Value) -> R<Vec<(Value, Value)>> {
    if truthy(v) { spread(v) } else { Ok(Vec::new()) }
}

/// Port of `after_reply_of` (`src/meshpipeline/application/chat_history.py`).
pub fn after_reply_of(route: Option<Value>, again: Option<Value>) -> Result<Value, String> {
    let args = carried([given(route), given(again)]);
    answer(args.and_then(|[r, a]| {
        Ok(dict_value(merged(
            spread_or_empty(&r)?,
            spread_or_empty(&a)?,
        )))
    }))
}

/// Port of `with_more` (`src/meshpipeline/application/chat_history.py`).
pub fn with_more(got: Value, more: Value) -> Result<Value, String> {
    answer(carried([got, more]).and_then(|[g, m]| Ok(dict_value(merged(spread(&g)?, spread(&m)?)))))
}

/// Port of `reply_ended` (`src/meshpipeline/application/chat_history.py`).
pub fn reply_ended(got: Value) -> Result<bool, String> {
    let _call = call();
    let status = at(&unlone(got)?, "status")?;
    Ok([DONE, FAILED, STOPPED].iter().any(|s| is(&status, s)))
}

fn head(got: &Value, brief: Value, card: Value) -> R<Value> {
    let out = spread(got)?;
    let raw = at(got, "reply")?;
    let text = if truthy(&raw) {
        py_str(&raw)?
    } else {
        String::new()
    };
    let reply = engine_text_rs::port::without_tool_names(text)?;
    let awaiting = !truthy(&at(got, "restage")?) && waits_of(&card)?;
    let more = vec![
        (json!("reply"), json!(reply)),
        (json!("brief"), brief),
        (json!("card"), card),
        (json!("awaiting_confirmation"), json!(awaiting)),
    ];
    Ok(dict_value(merged(out, more)))
}

/// Port of `reply_head` (`src/meshpipeline/application/chat_history.py`).
pub fn reply_head(got: Value, brief: Option<Value>, card: Option<Value>) -> Result<Value, String> {
    let args = carried([got, given(brief), given(card)]);
    answer(args.and_then(|[g, b, c]| head(&g, b, c)))
}

fn start(got: &Value, messages: Value) -> R<Value> {
    if !truthy(&at(got, "job_id")?) {
        return Ok(json!({"answer": null}));
    }
    let status = str_or_empty(&at(got, "status")?)?;
    if status == QUEUED || status == RUNNING {
        return Ok(json!({"answer": "waiting"}));
    }
    let note = str_or_empty(&at(got, "note")?)?;
    let job = py_str(&at(got, "job_id")?)?;
    if note.is_empty() {
        return Ok(json!({"answer": null}));
    }
    let line = engineer_state_rs::port::followup_line(
        relone(messages),
        relone(json!(job)),
        relone(json!(note)),
    )
    .and_then(unlone)?;
    if !line.is_null() {
        return Ok(json!({"answer": line}));
    }
    Ok(json!({"note": note, "job": job}))
}

/// Port of `followup_start` (`src/meshpipeline/application/chat_history.py`).
pub fn followup_start(got: Value, messages: Value) -> Result<Value, String> {
    answer(carried([got, messages]).and_then(|[g, m]| start(&g, m)))
}

fn asked_of(opus: &Value, note: &Value) -> R<Value> {
    if !truthy(opus) {
        return Ok(json!({}));
    }
    let notes: Vec<String> = items(&at(opus, "notes")?)?
        .iter()
        .map(py_str)
        .collect::<R<_>>()?;
    if !notes.iter().any(|n| is(note, n)) {
        return Ok(json!({}));
    }
    let key = py_str(&subscript(opus, "key")?)?;
    Ok(json!({"answer": {"line": "", "reply_key": key, "job_id": null, "change_of": null}}))
}

/// Port of `followup_asked` (`src/meshpipeline/application/chat_history.py`).
pub fn followup_asked(opus: Option<Value>, note: Value) -> Result<Value, String> {
    answer(carried([given(opus), note]).and_then(|[o, n]| asked_of(&o, &n)))
}

/// Port of `followup_ended` (`src/meshpipeline/application/chat_history.py`).
pub fn followup_ended(status: Value, at: Option<f64>, now: f64) -> Result<Value, String> {
    let _call = call();
    let status = unlone(status)?;
    let terminal: Vec<String> = TERMINAL.iter().map(|s| (*s).to_owned()).collect();
    let ended = among(&status, &terminal)?;
    if ended && at.is_some_and(|at| now - at > FOLLOWUP_GIVE_UP_S) {
        return Ok(Value::Null);
    }
    Ok(json!("waiting"))
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn uuids_read_as_cpython_reads_them() {
        let a = "a".repeat(31);
        assert_eq!(
            uuid_text(&format!(" {a}")).as_deref(),
            Some("0aaaaaaa-aaaa-aaaa-aaaa-aaaaaaaaaaaa")
        );
        assert_eq!(uuid_text(&format!("\u{1c}{a}")), None);
        assert_eq!(uuid_text(&format!("_{a}")), None);
        assert_eq!(
            uuid_text(&"\u{ff10}".repeat(32)).as_deref(),
            Some("00000000-0000-0000-0000-000000000000")
        );
        assert_eq!(uuid_text(&"\u{ff41}".repeat(32)), None);
        assert!(uuid_text(&format!("0x_{}", "b".repeat(29))).is_some());
    }

    #[test]
    fn a_turn_still_going_says_so() {
        let got = step(
            json!("k1"),
            json!({"status": "queued", "since": 1.0}),
            Value::Null,
            2.0,
        );
        assert_eq!(
            got,
            Ok(json!({"answer": {"status": "queued"}, "doing": false}))
        );
        let gone = step(json!("k1"), Value::Null, Value::Null, 2.0);
        assert_eq!(
            gone,
            Ok(json!({"answer": {"status": "gone"}, "doing": false}))
        );
    }

    #[test]
    fn unpacking_errors_are_pythons() {
        assert_eq!(
            owed_of(&json!([[1]])),
            Err("ValueError: not enough values to unpack (expected 2, got 1)".into())
        );
        assert_eq!(
            owed_of(&json!([3])),
            Err("TypeError: cannot unpack non-iterable int object".into())
        );
        assert_eq!(
            owed_of(&json!([["a", "thinking"], ["b", "done"]])),
            Ok(json!({"$tuple": ["a", true]}))
        );
    }

    #[test]
    fn a_followup_reads_its_slot_then_the_run() {
        let job = "4b8e2f8a-9c1d-4e5f-8a7b-0c1d2e3f4a5b";
        let going = json!({"status": "thinking", "job_id": job, "note": "m7"});
        assert_eq!(start(&going, json!([])), Ok(json!({"answer": "waiting"})));
        let ended = json!({"status": "done", "job_id": job, "note": "m7"});
        assert_eq!(
            start(&ended, json!([])),
            Ok(json!({"note": "m7", "job": job}))
        );
        let asked = json!({"key": "t-9", "notes": ["m7"]});
        assert_eq!(
            asked_of(&asked, &json!("m7")),
            Ok(
                json!({"answer": {"line": "", "reply_key": "t-9", "job_id": null, "change_of": null}})
            )
        );
        assert_eq!(asked_of(&asked, &json!("m8")), Ok(json!({})));
    }
}
