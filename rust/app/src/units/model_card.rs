//! The "Your model" card of a part no Opus path owns, for the units that write the intake's replies and lines: the card
//! as it stands (`application/model_spec.view`, `reply_writer.card_view`), its read of the user's newest words made at
//! most once per change of them (`application/card_read.read_shared` -> `model_spec.read_now` -> `_read_into` ->
//! `agents/intake/model_spec_reader.read_sync`: the said-kind reader's one call, `contracts/said_kind.read`, then the
//! brief reader's calls, `agents/intake/brief_reader.read`, both over rust/model-inference's `call_intake_model` as
//! Python makes them: prompt, route, purpose, caller, telemetry and decision cache), `reply_writer.read_card`,
//! `card_now` (the read capped, carrying on past the cap as Python's thread does), `card_sets_nothing`, `model_plan`
//! and `card_read.first_read_pending`, `model_spec.plan_kinds` / `plan_sizes`.
//!
//! The pure steps are ported crates: model-spec-view-rs (application/model_spec_view.py: the spec with the user's edits,
//! the panel, the words' key, what a held reading sets, the record kept after a reading), brief-spec-rs
//! (agents/intake/brief_spec.py: which words are typed, one section's answer kept, the retry, the sections' rows made
//! into a spec, the reading finished from the model's spec or the word rules), brief-prompt-rs, brief-rows-rs,
//! said-kind-rs, spec-rules-rs, reply-did-rs, plan-talk-rs, user-notes-rs, model-spec-facts-rs, reply-reads-rs.
//! `model_spec.words_of` and its `only_starts_the_run` are chained here (plan-talk-rs `exact_go`, `plain_go`).
//!
//! Every read is made from Rust; a stored document only Python's `json.loads` reads, a value the ports do not carry
//! (U+10F800..U+10FFFF) or a part check `dict()` would read its own way (a list) is `Fail::Python`, for the caller to
//! hand the request over before counting. Once the reading's marker is written nothing is handed over: what follows is
//! decided as Python's own `except` clauses decide it. Differences left: the said-kind reader's memory of readings is
//! this process's own; a reading Rust makes is not remembered by the Python process, whose intake loop then reads
//! those words by code (`said_kind.of` -> `by_code`) where it would have used the model's kind, and Rust asks the
//! model again for words Python had read. With more than one section the sections answer in the order the provider
//! answers them, as in Python; an exception escaping one section is raised once every section has ended (Python's
//! `gather` raises it at once and `asyncio.run` cancels the rest: the same reading, more provider calls here).

use std::collections::HashMap;
use std::sync::{Arc, Mutex as StdMutex, OnceLock};

use model_inference::router::RoundRequest;
use serde_json::{Map, Value, json};
use sqlx::Row;
use turn_rs::port::{at, equal, is_mapping, py_str, text_at};
use vocabulary_rs::port::truthy;

use crate::storage::{self, ReadError};
use crate::stored_json;
use crate::validation::py_json;

/// What a step met: an exception Python's own `except` catches (`Raised`), or what only Python reads, so the request is
/// Python's (`Python`; decided before anything is written).
#[derive(Debug, Clone, PartialEq)]
pub(in crate::units) enum Fail {
    Raised(String),
    Python(String),
}

pub(in crate::units) type F<T> = Result<T, Fail>;

/// A port's refusal of a value it does not carry (turn-rs `carry`) is Python's; any other error is the exception.
fn port<T>(got: Result<T, String>) -> F<T> {
    got.map_err(|e| {
        if e.contains("is not read by this port") {
            Fail::Python(e)
        } else {
            Fail::Raised(e)
        }
    })
}

/// After a write: an error is the exception whatever it is (nothing can be handed over any more).
fn raised<T>(got: F<T>) -> Result<T, String> {
    got.map_err(|f| match f {
        Fail::Raised(e) | Fail::Python(e) => e,
    })
}

fn now() -> f64 {
    std::time::SystemTime::now()
        .duration_since(std::time::UNIX_EPOCH)
        .map_or(0.0, |d| d.as_secs_f64())
}

fn strip(s: &str) -> &str {
    py_compat::strip(s)
}

/// `type(exc).__name__` and `str(exc)` of a port's error ("KeyError: 'x'").
fn class_text(e: &str) -> (&str, &str) {
    e.split_once(": ").unwrap_or((e, ""))
}

/// `s[:n]` (code points).
fn head(s: &str, n: usize) -> String {
    s.chars().take(n).collect()
}

/// `geometry_check.check_object_key`.
fn check_key(sid: &str, name: &str) -> String {
    format!("sessions/{sid}/geometry_check/{name}")
}

/// model_spec.SPEC_FILE, card_read.MARK: the kept reading and the in-flight marker beside it.
const SPEC_FILE: &str = "model_spec.json";
const MARK: &str = "model_spec_reading.json";
/// card_read.MARK_STALE_S, WAIT_POLL_S.
const MARK_STALE_S: f64 = 90.0;
const WAIT_POLL_S: f64 = 0.5;
/// reply_writer.CARD_READ_CAP_S, CARD_STALE.
#[expect(
    dead_code,
    reason = "for plan_reply.say's card (reply_writer.card_now), wired by the owed reply's agent"
)]
pub(in crate::units) const CARD_READ_CAP_S: f64 = 25.0;
const CARD_STALE: &str = "stale";
/// model_spec.ROUTE_FEA, ROUTE_FLOW (fea_check.STAGE_FEA, STAGE_FLOW).
const ROUTE_FEA: &str = "fea";
const ROUTE_FLOW: &str = "flow";
/// agents/intake/approval.APPROVED, DISPATCHED.
const APPROVED: &str = "approved";
const DISPATCHED: &str = "dispatched";
/// contracts/user_notes.SOURCE_CONSOLE.
const SOURCE_CONSOLE: &str = "console";
/// said_kind.TIMEOUT_S, MAX_ITEMS, _KNOWN_MAX; brief_reader.MODEL_NAME, PARALLEL, MAX_SPLITS.
const SAID_KIND_TIMEOUT_S: f64 = 6.0;
const SAID_KIND_MAX_ITEMS: usize = 60;
const KNOWN_MAX: usize = 4000;
const BRIEF_MODEL: &str = "ModelBrief";
const SAID_KIND_MODEL: &str = "SaidKind";
const PARALLEL: usize = 3;
const MAX_SPLITS: i64 = 2;

/// The session's columns the card reads.
#[derive(Clone, Debug, PartialEq)]
pub(in crate::units) struct CardSession {
    pub(in crate::units) id: String,
    pub(in crate::units) messages: Value,
    pub(in crate::units) user_notes: Value,
    pub(in crate::units) intake_gate: Value,
    /// None or the run's id (as text)
    pub(in crate::units) job_id: Value,
    pub(in crate::units) owner_id: String,
}

impl CardSession {
    /// The session's row as `get_for_owner` holds it (the caller's scope checked by the caller); None when there is no
    /// such session; Err for a JSON column only Python reads.
    #[expect(
        dead_code,
        reason = "for plan_reply.say's card (reply_writer.card_now), wired by the owed reply's agent"
    )]
    pub(in crate::units) async fn read(sid: uuid::Uuid) -> Result<Option<CardSession>, String> {
        let pool = crate::db::pool().ok_or("database settings unreadable")?;
        let row = sqlx::query(
            "SELECT messages::text AS messages, intake_gate::text AS intake_gate, user_notes::text AS user_notes, \
             job_id, owner_id FROM chat_sessions WHERE chat_sessions.id = $1",
        )
        .bind(sid)
        .fetch_optional(pool)
        .await
        .map_err(|e| e.to_string())?;
        let Some(r) = row else { return Ok(None) };
        Ok(Some(Self::of_row(sid, &r)?))
    }

    /// The columns of a row read with `messages`, `intake_gate`, `user_notes` as text, `job_id` and `owner_id`.
    pub(in crate::units) fn of_row(
        sid: uuid::Uuid,
        r: &sqlx::postgres::PgRow,
    ) -> Result<CardSession, String> {
        let col = |e: sqlx::Error| e.to_string();
        let doc = |name: &str| -> Result<Value, String> {
            match r.try_get::<Option<String>, _>(name).map_err(col)? {
                None => Ok(Value::Null),
                Some(raw) => stored_json::loads_for_ports(raw.as_bytes())
                    .ok_or_else(|| format!("{name}: not JSON as stored")),
            }
        };
        let job: Option<uuid::Uuid> = r.try_get("job_id").map_err(col)?;
        Ok(CardSession {
            id: sid.hyphenated().to_string(),
            messages: doc("messages")?,
            user_notes: doc("user_notes")?,
            intake_gate: doc("intake_gate")?,
            job_id: job.map_or(Value::Null, |j| json!(j.hyphenated().to_string())),
            owner_id: r.try_get("owner_id").map_err(col)?,
        })
    }
}

// ------------------------------------------------------------------------------------------------ the store

/// A stored object as `json.loads(get_bytes(key))` meets it.
enum Doc {
    /// `ObjectNotFound`
    Missing,
    /// any other failure: the store's, or bytes `json.loads` refuses
    Raises,
    Got(Value),
}

async fn doc(key: &str) -> F<Doc> {
    match storage::read_object(key).await {
        Err(ReadError::NotFound) => Ok(Doc::Missing),
        Err(ReadError::Storage) => Ok(Doc::Raises),
        Ok(raw) => match stored_json::loads_for_ports(&raw) {
            Some(v) => Ok(Doc::Got(v)),
            None => match py_json::loads(&raw) {
                py_json::Loaded::Invalid { .. } => Ok(Doc::Raises),
                _ => Err(Fail::Python(format!("{key}: a document only Python reads"))),
            },
        },
    }
}

/// `geometry_check.read_check`: None when there is none; a store or JSON failure raises.
async fn read_check(sid: &str) -> F<Option<Value>> {
    match doc(&check_key(sid, "scout.json")).await? {
        Doc::Missing => Ok(None),
        Doc::Raises => Err(Fail::Raised(
            "the part check could not be read (json.loads)".into(),
        )),
        Doc::Got(v) => Ok(Some(v)),
    }
}

/// `model_spec.load` / `card_read._mark`: the stored dict, {} for any failure or no dict.
async fn dict_at(sid: &str, name: &str) -> F<Value> {
    Ok(match doc(&check_key(sid, name)).await? {
        Doc::Got(v) if is_mapping(&v) => v,
        _ => json!({}),
    })
}

/// `model_spec.load(sid)`.
pub(in crate::units) async fn load(sid: &str) -> F<Value> {
    dict_at(sid, SPEC_FILE).await
}

/// `geometry_check._store_json(key, record)` (`json.dump`, `upload_file` with no content type).
async fn store_json(sid: &str, name: &str, record: &Value) -> Result<(), String> {
    let written = stored_json::dumps(&stored_json::from_port(record.clone()));
    storage::put_bytes(
        &check_key(sid, name),
        written.into_bytes(),
        "application/octet-stream",
    )
    .await
}

/// `model_spec._facts(sid)`: `facts_of(read_check(sid), json.loads(model_bytes(sid)))` - the parts table's measured
/// bodies (`facts_seen`), else the check's proposal (`proposal_facts`); None before the parts are measured.
pub(in crate::units) async fn facts(sid: &str) -> F<Option<Value>> {
    let check = read_check(sid).await?;
    // `model_bytes` (any failure None) read by `json.loads` (a ValueError None)
    let model = match doc(&check_key(sid, "parts/model.json")).await? {
        Doc::Got(v) => Some(v),
        Doc::Missing | Doc::Raises => None,
    };
    match port(part_matches_notes_rs::port::parts_seen(check.clone()))? {
        Some(seen) => port(model_spec_facts_rs::port::facts_seen(seen, check, model)).map(Some),
        None => port(reply_reads_rs::port::proposal_facts(check)),
    }
}

/// `model_spec._route(session, check)`: "fea" or "flow" once the words settle the purpose, else "".
fn route(session: &CardSession, check: &Option<Value>) -> F<&'static str> {
    // `dict(check or {})`
    let base = match check {
        None => json!({}),
        Some(v) if !truthy(v) => json!({}),
        Some(v) if is_mapping(v) => v.clone(),
        Some(Value::Array(_)) => {
            return Err(Fail::Python(
                "a part check that dict() reads its own way".into(),
            ));
        }
        Some(_) => {
            return Err(Fail::Raised("TypeError: the part check is no dict".into()));
        }
    };
    let got = port(fea_check_rs::port::stage_route(
        Some(base),
        session.messages.clone(),
        None,
    ))?;
    Ok(match got.as_str() {
        Some(ROUTE_FEA) => ROUTE_FEA,
        Some(ROUTE_FLOW) => ROUTE_FLOW,
        _ => "",
    })
}

// ------------------------------------------------------------------------------------------------ the words

/// `model_spec.only_starts_the_run(text)`: a message that only starts the run adds no ask (plan-talk-rs `exact_go`,
/// `plain_go`).
fn only_starts_the_run(text: &str) -> F<bool> {
    if strip(text).is_empty()
        || text.contains('?')
        || port(plan_talk_rs::port::requirement_content(
            text.to_owned(),
            false,
        ))?
    {
        return Ok(false);
    }
    Ok(port(plan_talk_rs::port::exact_go(text.to_owned()))? || plan_talk_rs::port::plain_go(text))
}

/// `for x in v or []` over a JSON value: a dict's keys, a string's characters, a list's items; a number raises.
fn iterated(v: &Value) -> F<Vec<Value>> {
    port(turn_rs::port::items(v))
}

/// `model_spec.words_of(session)`: the user's own words in order - every message they typed (with the faces it picked)
/// and every note from the console's box, the documents they attached; "Proceed" and its like left out.
pub(in crate::units) fn words_of(session: &CardSession) -> F<Vec<Value>> {
    let mut out: Vec<Value> = Vec::new();
    let mut docs: Vec<String> = Vec::new();
    let documents = |row: &Value, out: &mut Vec<Value>, docs: &mut Vec<String>| -> F<()> {
        let carried = port(user_notes_rs::port::carried(row.clone()))?;
        for a in iterated(&port(at(&carried, "attachments"))?)? {
            let text = port(text_at(&a, "text"))?;
            let id = port(text_at(&a, "id"))?;
            let key = if id.is_empty() { head(&text, 200) } else { id };
            if !strip(&text).is_empty() && !docs.contains(&key) {
                docs.push(key);
                let name = port(at(&a, "name"))?;
                let name = if truthy(&name) {
                    port(py_str(&name))?
                } else {
                    "attached file".to_owned()
                };
                out.push(json!({"text": text, "source": format!("document: {name}")}));
            }
        }
        Ok(())
    };
    for m in iterated(&session.messages)? {
        if !is_mapping(&m)
            || truthy(&port(at(&m, "_synthetic"))?)
            || !equal(&port(at(&m, "role"))?, &json!("user"))
        {
            continue;
        }
        let text = port(text_at(&m, "content"))?;
        if port(user_notes_rs::port::system_written(json!(text)))? {
            continue;
        }
        let carried = port(user_notes_rs::port::carried(m.clone()))?;
        let faces = port(at(&carried, "faces"))?;
        let faces = if truthy(&faces) { faces } else { json!([]) };
        if !truthy(&faces)
            && !truthy(&port(at(&carried, "attachments"))?)
            && only_starts_the_run(&text)?
        {
            continue;
        }
        if !strip(&text).is_empty() || truthy(&faces) {
            let mut w = Map::new();
            w.insert("text".into(), json!(text));
            if truthy(&faces) {
                w.insert("faces".into(), faces);
            }
            out.push(Value::Object(w));
        }
        documents(&m, &mut out, &mut docs)?;
    }
    let seen: Vec<String> = out
        .iter()
        .map(|w| text_at(w, "text").map(|t| strip(&t).to_owned()))
        .collect::<Result<_, _>>()
        .map_err(Fail::Raised)?;
    for n in port(user_notes_rs::port::clean(session.user_notes.clone()))? {
        let text = port(text_at(&n, "text"))?;
        if !equal(&port(at(&n, "source"))?, &json!(SOURCE_CONSOLE))
            || seen.iter().any(|s| s == strip(&text))
        {
            documents(&n, &mut out, &mut docs)?;
            continue;
        }
        let carried = port(user_notes_rs::port::carried(n.clone()))?;
        let faces = port(at(&carried, "faces"))?;
        let faces = if truthy(&faces) { faces } else { json!([]) };
        if !truthy(&faces)
            && !truthy(&port(at(&carried, "attachments"))?)
            && only_starts_the_run(&text)?
        {
            continue;
        }
        let mut w = Map::new();
        w.insert("text".into(), json!(text));
        if truthy(&faces) {
            w.insert("faces".into(), faces);
        }
        out.push(Value::Object(w));
        documents(&n, &mut out, &mut docs)?;
    }
    Ok(out)
}

/// `model_spec.key_of(words, facts)`.
fn key_of(words: &[Value], facts: &Value) -> F<String> {
    port(model_spec_view_rs::port::key_of(
        json!(words),
        Some(facts.clone()),
    ))
}

/// `card_read.current_key(session)`: the key of the words as they stand with the part's facts; None before the parts
/// are measured.
async fn current_key(session: &CardSession) -> F<Option<String>> {
    let Some(facts) = facts(&session.id).await? else {
        return Ok(None);
    };
    key_of(&words_of(session)?, &facts).map(Some)
}

// ------------------------------------------------------------------------------------------------ the card

/// `model_spec._view(record, facts, status=...)`.
fn view_of(record: &Value, facts: &Value, status: &str) -> F<Value> {
    port(model_spec_view_rs::port::_view(
        record.clone(),
        Some(facts.clone()),
        status.to_owned(),
    ))
}

fn status_of(card: &Value) -> String {
    text_at(card, "status").unwrap_or_default()
}

/// `model_spec.view(session)` (and `reply_writer.card_view`, which reads it): {"status": "none"} off the FEA route,
/// "waiting" until the parts are measured, else "ready" (or "stale" while the newest words are not read) with the rows.
/// Never Raised.
pub(in crate::units) async fn view(session: &CardSession) -> F<Value> {
    let got: F<Value> = async {
        let check = read_check(&session.id).await?;
        if route(session, &check)? != ROUTE_FEA {
            return Ok(json!({"status": "none"}));
        }
        let Some(facts) = facts(&session.id).await? else {
            return Ok(json!({"status": "waiting"}));
        };
        let record = load(&session.id).await?;
        let words = words_of(session)?;
        let stale = !equal(&port(at(&record, "key"))?, &json!(key_of(&words, &facts)?));
        let status = if stale && !words.is_empty() {
            CARD_STALE
        } else {
            "ready"
        };
        view_of(&record, &facts, status)
    }
    .await;
    match got {
        Err(Fail::Raised(e)) => {
            eprintln!("model spec: the panel was not drawn ({e})");
            Ok(json!({"status": "none"}))
        }
        got => got,
    }
}

/// `model_spec.proceeded(session, record)`: the run exists, the words were marked for it, or the plan was approved.
fn proceeded(session: &CardSession, record: &Value) -> bool {
    let read = || -> Result<bool, String> {
        if !session.job_id.is_null() || truthy(&turn_rs::port::at_or(record, "for_run")?) {
            return Ok(true);
        }
        let gate = turn_rs::port::at_or(&session.intake_gate, "approval")?;
        let approval = if truthy(&gate) { gate } else { json!({}) };
        let status = text_at(&approval, "status")?;
        Ok(status == APPROVED || status == DISPATCHED)
    };
    read().unwrap_or(false)
}

// ------------------------------------------------------------------------------------------------ the reading

/// One lock per session in this process (`card_read._lock`).
fn session_lock(sid: &str) -> Arc<tokio::sync::Mutex<()>> {
    static LOCKS: OnceLock<StdMutex<HashMap<String, Arc<tokio::sync::Mutex<()>>>>> =
        OnceLock::new();
    let all = LOCKS.get_or_init(|| StdMutex::new(HashMap::new()));
    let mut all = all
        .lock()
        .unwrap_or_else(std::sync::PoisonError::into_inner);
    all.entry(sid.to_owned()).or_default().clone()
}

/// `card_read._set_mark(sid, key, done=...)`: a marker the store refuses is logged (the lock here still holds).
async fn set_mark(sid: &str, key: &str, done: bool) {
    let mark = json!({"key": key, "at": now(), "done": done});
    if let Err(e) = store_json(sid, MARK, &mark).await {
        eprintln!("card read: the in-flight marker not written ({e})");
    }
}

/// `float(mark.get("at") or 0)`.
fn mark_at(mark: &Value) -> F<f64> {
    let at = port(at(mark, "at"))?;
    if truthy(&at) {
        port(turn_rs::port::number(&at))
    } else {
        Ok(0.0)
    }
}

/// Whether the marker is another caller's read of these words still in flight.
fn in_flight(mark: &Value, key: &str) -> F<bool> {
    Ok(equal(&port(at(mark, "key"))?, &json!(key))
        && !truthy(&port(at(mark, "done"))?)
        && now() - mark_at(mark)? < MARK_STALE_S)
}

/// `card_read.read_shared(session)`: the stored reading when it is current, another caller's read of the same words
/// waited for (up to `MARK_STALE_S`), else the read made here with the marker around it.
async fn read_shared(session: &CardSession, owner_id: &str) -> F<Value> {
    let sid = session.id.clone();
    let lock = session_lock(&sid);
    let _held = lock.lock().await;
    let got: F<Value> = async {
        let key = current_key(session).await?;
        let who = if owner_id.is_empty() {
            session.owner_id.clone()
        } else {
            owner_id.to_owned()
        };
        let Some(key) = key else {
            return read_now(session, &who).await;
        };
        if equal(&port(at(&load(&sid).await?, "key"))?, &json!(key)) {
            return view(session).await;
        }
        let mark = dict_at(&sid, MARK).await?;
        if in_flight(&mark, &key)? {
            let end = now() + MARK_STALE_S;
            while now() < end {
                if equal(&port(at(&load(&sid).await?, "key"))?, &json!(key)) {
                    eprintln!(
                        "card read: another process read these words - session={sid} (CHAT-llm12)"
                    );
                    return view(session).await;
                }
                tokio::time::sleep(std::time::Duration::from_secs_f64(WAIT_POLL_S)).await;
            }
            return view(session).await;
        }
        set_mark(&sid, &key, false).await;
        let got = read_now(session, &who).await;
        set_mark(&sid, &key, true).await;
        got
    }
    .await;
    match got {
        Err(Fail::Raised(e)) => {
            eprintln!("card read: not read ({e}) - session={sid}");
            match view(session).await {
                Err(Fail::Raised(_)) => Ok(json!({"status": "none", "failed": true})),
                got => got,
            }
        }
        got => got,
    }
}

/// `model_spec.read_now(session, owner_id=...)` on a part Opus does not own (the caller's foresight): the words read
/// into the spec when their key moved on, the overtaken edits dropped, kept, and the panel answered with the one
/// question the first time it comes up.
async fn read_now(session: &CardSession, owner_id: &str) -> F<Value> {
    let sid = session.id.clone();
    eprintln!("model spec: read_now on a kept part - session={sid}");
    let got: F<Value> = async {
        let check = read_check(&sid).await?;
        let route = route(session, &check)?;
        if route.is_empty() {
            return Ok(json!({"status": "none"}));
        }
        let Some(facts) = facts(&sid).await? else {
            return Ok(json!({"status": "waiting"}));
        };
        let words = words_of(session)?;
        let key = key_of(&words, &facts)?;
        let record = load(&sid).await?;
        if equal(&port(at(&record, "key"))?, &json!(key)) {
            return view_of(&record, &facts, "ready");
        }
        let went = proceeded(session, &record);
        let (record, mut ask) = read_into(&sid, &record, words, &facts, &key, route, owner_id)
            .await
            .map_err(Fail::Raised)?;
        let mut out = raised(view_of(&record, &facts, "ready")).map_err(Fail::Raised)?;
        if !ask.is_empty() && went {
            eprintln!("model spec: a question after Proceed not asked - session={sid}");
            ask.clear();
        }
        if !ask.is_empty()
            && let Value::Object(m) = &mut out
        {
            m.insert("ask".into(), json!(ask));
        }
        Ok(out)
    }
    .await;
    match got {
        Err(Fail::Raised(e)) => {
            eprintln!("model spec: the words were not read ({e}) - session={sid}");
            Ok(json!({"status": "none", "failed": true}))
        }
        got => got,
    }
}

/// `model_spec._read_into`: the words read (`read_sync`), the record made (`read_record`) and kept; Err with the
/// exception that escapes it (a store that refuses the record, the rules raising).
async fn read_into(
    sid: &str,
    record: &Value,
    words: Vec<Value>,
    facts: &Value,
    key: &str,
    route: &str,
    owner_id: &str,
) -> Result<(Value, String), String> {
    let got = read_sync(words, facts, sid, owner_id).await?;
    let made = raised(port(model_spec_view_rs::port::read_record(
        record.clone(),
        got,
        key.to_owned(),
        route.to_owned(),
        json!(now()),
    )))?;
    let (out, ask) = match made {
        Value::Object(m) if m.contains_key("$tuple") => {
            let pair = m["$tuple"].as_array().cloned().unwrap_or_default();
            (
                pair.first().cloned().unwrap_or_default(),
                pair.get(1)
                    .and_then(Value::as_str)
                    .unwrap_or_default()
                    .to_owned(),
            )
        }
        Value::Array(pair) => (
            pair.first().cloned().unwrap_or_default(),
            pair.get(1)
                .and_then(Value::as_str)
                .unwrap_or_default()
                .to_owned(),
        ),
        other => return Err(format!("read_record answered {other}")),
    };
    store_json(sid, SPEC_FILE, &out).await?;
    Ok((out, ask))
}

/// `model_spec_reader.read_sync(words, facts, ...)`: `read`, and the word rules over the words as given when it raises.
async fn read_sync(
    words: Vec<Value>,
    facts: &Value,
    sid: &str,
    owner_id: &str,
) -> Result<Value, String> {
    match read(words.clone(), facts, sid, owner_id).await {
        Ok(spec) => Ok(spec),
        Err(e) => {
            eprintln!("model spec: not read ({})", class_text(&e).0);
            raised(port(spec_rules_rs::port::rules_read(
                json!(words),
                facts.clone(),
            )))
        }
    }
}

/// `model_spec_reader.read(words, facts, session_id=sid, owner_id=...)`: the words typed (`labelled`), the model's
/// reading (`brief_reader.read`) finished, else the fixed word rules over the asks, with why.
async fn read(
    words: Vec<Value>,
    facts: &Value,
    sid: &str,
    owner_id: &str,
) -> Result<Value, String> {
    let mut why = String::new();
    let words = labelled(words, sid, owner_id).await?;
    let any = words
        .iter()
        .map(|w| text_at(w, "text").map(|t| !strip(&t).is_empty()))
        .collect::<Result<Vec<_>, _>>()?
        .into_iter()
        .any(|x| x);
    if any {
        let mut report = String::new();
        let spec = match brief_read(&words, facts, sid, owner_id, &mut report).await {
            Ok(spec) => spec,
            Err(e) => {
                let (class, text) = class_text(&e);
                report = format!("the reader failed ({class}: {})", head(text, 120));
                None
            }
        };
        if let Some(spec) = spec {
            let mut spec = spec;
            return raised(port(brief_spec_rs::port::model_reading(
                &mut spec,
                json!(words),
                facts.clone(),
            )));
        }
        why = if report.is_empty() {
            "the model gave no reading".to_owned()
        } else {
            report
        };
        eprintln!(
            "model spec: the model gave no reading ({why}) - the simple word rules read the words"
        );
    }
    raised(port(brief_spec_rs::port::rules_reading(
        json!(words),
        facts.clone(),
        json!(why),
    )))
}

/// `model_spec_reader.labelled(words, ...)`: each word typed by nobody yet given its kind (`said_kind.read`, the code's
/// reading when that raises).
async fn labelled(words: Vec<Value>, sid: &str, owner_id: &str) -> Result<Vec<Value>, String> {
    let mut out: Vec<Value> = words
        .into_iter()
        .map(|w| reply_did_rs::port::own_dict(&w).map(Value::Object))
        .collect::<Result<_, _>>()?;
    let typed = raised(port(brief_spec_rs::port::unlabelled(json!(out))))?;
    if typed.is_empty() {
        return Ok(out);
    }
    let picked: Vec<usize> = typed
        .iter()
        .map(|&i| usize::try_from(i).map_err(|e| e.to_string()))
        .collect::<Result<_, _>>()?;
    let items: Vec<Value> = picked.iter().map(|&i| out[i].clone()).collect();
    let kinds = match said_kinds(&items, sid, owner_id).await {
        Ok(kinds) => kinds,
        Err(_) => items
            .iter()
            .map(|w| said_kind_rs::port::by_code(at(w, "text")?))
            .collect::<Result<_, _>>()?,
    };
    for (i, k) in picked.into_iter().zip(kinds) {
        if let Value::Object(m) = &mut out[i] {
            m.insert("kind".into(), json!(k));
        }
    }
    Ok(out)
}

/// said_kind's memory of the model's readings in this process (`_KNOWN`, cleared at `_KNOWN_MAX`).
fn known_readings() -> &'static StdMutex<HashMap<String, String>> {
    static KNOWN: OnceLock<StdMutex<HashMap<String, String>>> = OnceLock::new();
    KNOWN.get_or_init(|| StdMutex::new(HashMap::new()))
}

/// `said_kind._key(text)`: `" ".join(str(text or "").split()).casefold()`.
fn said_key(text: &str) -> String {
    patch_names_rs::port::casefold(&turn_rs::port::joined(text))
}

/// `said_kind.read(items, session_id=sid, user_id=owner_id)`: each message's kind - remembered, else the model's in one
/// call (6 s in all), else the code's. Err only where Python's would raise (the code's reading).
async fn said_kinds(items: &[Value], sid: &str, owner_id: &str) -> Result<Vec<String>, String> {
    let texts: Vec<String> = items
        .iter()
        .map(|w| text_at(w, "text"))
        .collect::<Result<_, _>>()?;
    let mut out: Vec<String> = {
        let known = known_readings()
            .lock()
            .unwrap_or_else(std::sync::PoisonError::into_inner);
        texts
            .iter()
            .map(|t| known.get(&said_key(t)).cloned().unwrap_or_default())
            .collect()
    };
    let todo: Vec<usize> = (0..items.len())
        .filter(|&i| out[i].is_empty() && !strip(&texts[i]).is_empty())
        .take(SAID_KIND_MAX_ITEMS)
        .collect();
    if !todo.is_empty() {
        let asked = async {
            let rows: Vec<Value> = todo.iter().map(|&i| items[i].clone()).collect();
            let messages = said_kind_rs::port::messages_for(json!(rows))?;
            let mut r = RoundRequest::new(messages);
            r.job_id = sid.to_owned();
            r.user_id = owner_id.to_owned();
            r.name = Some(SAID_KIND_MODEL.to_owned());
            let got = match model_inference::router::call_intake_model(r).await {
                Err(e) => return Err(format!("{}: {}", e.class, e.text)),
                Ok(got) if !got.ok() => {
                    return Err(format!("RuntimeError: {}", got.failure_marker));
                }
                Ok(got) => got.assistant_text,
            };
            said_kind_rs::port::parse(got, i64::try_from(todo.len()).unwrap_or(i64::MAX))
        };
        let kinds = match tokio::time::timeout(
            std::time::Duration::from_secs_f64(SAID_KIND_TIMEOUT_S),
            asked,
        )
        .await
        {
            Ok(Ok(kinds)) => kinds,
            Ok(Err(e)) => {
                eprintln!(
                    "said kind: the model gave no reading ({e}) - the code reads them (NOTE-53)"
                );
                None
            }
            Err(_) => {
                eprintln!(
                    "said kind: the model gave no reading (TimeoutError) - the code reads them (NOTE-53)"
                );
                None
            }
        };
        if let Some(kinds) = kinds {
            let mut known = known_readings()
                .lock()
                .unwrap_or_else(std::sync::PoisonError::into_inner);
            for (&i, k) in todo.iter().zip(kinds) {
                // `remember(text, kind)`
                let key = said_key(&texts[i]);
                if ["ask", "question", "chat"].contains(&k.as_str()) && !key.is_empty() {
                    if known.len() >= KNOWN_MAX {
                        known.clear();
                    }
                    known.insert(key, k.clone());
                }
                out[i] = k;
            }
        }
    }
    out.into_iter()
        .zip(items)
        .map(|(k, w)| {
            if k.is_empty() {
                said_kind_rs::port::by_code(at(w, "text")?)
            } else {
                Ok(k)
            }
        })
        .collect()
}

/// One answer of the brief's model (`brief_rows.Reply`).
struct Reply {
    text: String,
    cut: bool,
    tokens: i64,
}

/// `brief_reader._allowance()`: the intake settings' brief allowance, the shipped default when they cannot be read.
fn allowance() -> i64 {
    crate::python_api::int_env("INTAKE_BRIEF_MAX_TOKENS", "12000").unwrap_or(12_000)
}

/// What one call left: the answer, or why there is none in words and whether a smaller part might do better.
type Asked = (Option<Reply>, String, bool);

/// The brief reader's shared state across its sections (`done`, `whys`).
struct Brief<'a> {
    facts: &'a Value,
    sid: &'a str,
    owner_id: &'a str,
    gate: tokio::sync::Semaphore,
    done: StdMutex<Vec<Value>>,
    whys: StdMutex<Vec<String>>,
}

impl Brief<'_> {
    /// `asked(msgs)`: one call through the gate. Err with the exception that escapes (`_failed_words` formatting a
    /// timeout with no limit of the reader's own: its TypeError).
    async fn asked(&self, msgs: Vec<Value>) -> Result<Asked, String> {
        let _permit = self
            .gate
            .acquire()
            .await
            .map_err(|e| format!("RuntimeError: {e}"))?;
        let mut r = RoundRequest::new(msgs);
        r.job_id = format!("brief-{}", self.sid);
        r.user_id = self.owner_id.to_owned();
        r.name = Some(BRIEF_MODEL.to_owned());
        r.max_tokens = Some(allowance());
        match model_inference::router::call_intake_model(r).await {
            Err(e) if e.class == "TimeoutError" => {
                Err("TypeError: unsupported format string passed to NoneType.__format__".into())
            }
            Err(e) => Ok((
                None,
                format!("the call failed ({}: {})", e.class, head(&e.text, 120)),
                false,
            )),
            Ok(got) if !got.ok() => {
                // `ModelFailed(str(failure_marker or "no answer"))`
                let marker = if got.failure_marker.is_empty() {
                    "no answer".to_owned()
                } else {
                    got.failure_marker
                };
                let low = display_names_rs::port::lower(&marker);
                let late = low.contains("timeout") || low.contains("deadline");
                let why = if late {
                    format!("the model route timed out ({marker})")
                } else {
                    format!("the model route gave no answer ({marker})")
                };
                Ok((None, why, late))
            }
            Ok(got) => {
                let finish = display_names_rs::port::lower(&got.finish_reason);
                Ok((
                    Some(Reply {
                        text: got.assistant_text,
                        cut: matches!(
                            finish.as_str(),
                            "length" | "max_tokens" | "max_output_tokens"
                        ),
                        tokens: got.output_tokens,
                    }),
                    String::new(),
                    false,
                ))
            }
        }
    }

    /// `keep(sec, got)`.
    fn keep(&self, sec: &Value, got: Value) -> Result<(), String> {
        let kept = raised(port(brief_spec_rs::port::answer_kept(
            sec.clone(),
            got,
            self.facts.clone(),
        )))?;
        self.done
            .lock()
            .unwrap_or_else(std::sync::PoisonError::into_inner)
            .push(kept);
        Ok(())
    }

    /// `one(sec, label, depth)`: a section asked, its answer read (asked again once when it is not JSON), kept; a part
    /// cut off or late read again in halves; what came through of a cut answer kept; why it was not read in full.
    fn one<'s>(
        &'s self,
        sec: Value,
        label: String,
        depth: i64,
    ) -> std::pin::Pin<Box<dyn std::future::Future<Output = Result<(), String>> + Send + 's>> {
        Box::pin(async move {
            let msgs = raised(port(brief_prompt_rs::port::messages_for(
                sec.clone(),
                self.facts.clone(),
                label.clone(),
            )))?;
            let (mut reply, mut why, mut smaller) = self.asked(msgs.clone()).await?;
            if let Some(r) = reply.as_ref().filter(|r| !r.cut) {
                let (mut got, err) = parsed(&r.text)?;
                if got.is_none() {
                    eprintln!(
                        "brief reader: {} - {err}; asked again once",
                        if label.is_empty() { "the text" } else { &label }
                    );
                    let again = raised(port(brief_spec_rs::port::asked_again(
                        json!(msgs),
                        r.text.clone(),
                        err.clone(),
                    )))?;
                    (reply, why, smaller) = self.asked(again).await?;
                    if let Some(r2) = reply.as_ref().filter(|r| !r.cut) {
                        let (got2, err2) = parsed(&r2.text)?;
                        got = got2;
                        why = if got.is_some() {
                            String::new()
                        } else {
                            format!("{err}; again after one retry: {err2}")
                        };
                    }
                }
                if let Some(got) = got {
                    return self.keep(&sec, got);
                }
            }
            if let Some(r) = reply.as_ref().filter(|r| r.cut) {
                let tokens = if r.tokens != 0 { r.tokens } else { allowance() };
                why = format!("the answer was cut off at {tokens} tokens");
                smaller = true;
            }
            let parts = if smaller && depth < MAX_SPLITS {
                raised(port(brief_rows_rs::port::halves(sec.clone())))?
            } else {
                None
            };
            if let Some(parts) = parts.filter(|p| !p.is_empty()) {
                eprintln!(
                    "brief reader: {} - {why}; read again in two halves",
                    if label.is_empty() { "the text" } else { &label }
                );
                let lead = if label.is_empty() {
                    String::new()
                } else {
                    format!("{label}, ")
                };
                let runs = parts.into_iter().enumerate().map(|(i, p)| {
                    self.one(
                        json!(p),
                        format!("{lead}half {} of 2 of a longer text", i + 1),
                        depth + 1,
                    )
                });
                for got in futures_util::future::join_all(runs).await {
                    got?;
                }
                return Ok(());
            }
            let rescued = match reply.as_ref().filter(|r| r.cut) {
                Some(r) => raised(port(brief_rows_rs::port::salvage(r.text.clone())))?,
                None => Vec::new(),
            };
            if !rescued.is_empty() {
                let n = rescued.len();
                self.keep(&sec, json!({"rows": rescued, "question": ""}))?;
                why.push_str(&format!(
                    " - the first {n} points that came through whole are kept"
                ));
            }
            let said = if label.is_empty() {
                why.clone()
            } else {
                format!("{label}: {why}")
            };
            eprintln!(
                "brief reader: {} not read in full - {why}",
                if label.is_empty() { "the text" } else { &label }
            );
            self.whys
                .lock()
                .unwrap_or_else(std::sync::PoisonError::into_inner)
                .push(said);
            Ok(())
        })
    }
}

/// `brief_rows.parse(text)`: (the answer, "") or (None, why it cannot be read).
fn parsed(text: &str) -> Result<(Option<Value>, String), String> {
    let got = raised(port(brief_rows_rs::port::parse(text.to_owned())))?;
    let pair = match &got {
        Value::Object(m) if m.contains_key("$tuple") => m["$tuple"].clone(),
        other => other.clone(),
    };
    let pair = pair.as_array().cloned().unwrap_or_default();
    let answer = pair.first().cloned().unwrap_or_default();
    let err = pair
        .get(1)
        .and_then(Value::as_str)
        .unwrap_or_default()
        .to_owned();
    Ok((Some(answer).filter(|a| !a.is_null()), err))
}

/// `brief_reader.read(words, facts, session_id=sid, owner_id=...)`: the words read by the model, section by section
/// (three at a time), into a spec; None when no section was read, `why` then saying why. Err with what escapes.
async fn brief_read(
    words: &[Value],
    facts: &Value,
    sid: &str,
    owner_id: &str,
    why: &mut String,
) -> Result<Option<Value>, String> {
    let mut items = Vec::new();
    for w in words {
        if !strip(&text_at(w, "text")?).is_empty() || truthy(&at(w, "faces")?) {
            items.push(Value::Object(reply_did_rs::port::own_dict(w)?));
        }
    }
    if items.is_empty() {
        "nothing to read".clone_into(why);
        return Ok(None);
    }
    let sections = raised(port(brief_prompt_rs::port::sections_of(json!(items))))?;
    let brief = Brief {
        facts,
        sid,
        owner_id,
        gate: tokio::sync::Semaphore::new(PARALLEL),
        done: StdMutex::new(Vec::new()),
        whys: StdMutex::new(Vec::new()),
    };
    let n = sections.len();
    let runs = sections.iter().enumerate().map(|(k, s)| {
        let label = if n > 1 {
            format!("part {} of {n} of a longer text", k + 1)
        } else {
            String::new()
        };
        brief.one(json!(s), label, 0)
    });
    let mut first = None;
    for got in futures_util::future::join_all(runs).await {
        if let (Err(e), None) = (got, &first) {
            first = Some(e);
        }
    }
    if let Some(e) = first {
        return Err(e);
    }
    let done = brief
        .done
        .into_inner()
        .unwrap_or_else(std::sync::PoisonError::into_inner);
    let whys = brief
        .whys
        .into_inner()
        .unwrap_or_else(std::sync::PoisonError::into_inner);
    *why = whys.join("; ");
    if done.is_empty() {
        return Ok(None);
    }
    raised(port(brief_spec_rs::port::spec_from(
        json!(done),
        json!(items),
        facts.clone(),
        json!(sections),
        json!(whys),
    )))
    .map(Some)
}

// ------------------------------------------------------------------------------------------------ the reply's card

/// `reply_writer.read_card(session)`: the card's read of the words as they stand (shared), its question kept with the
/// reading; a read that failed is the card as it stands, marked failed.
pub(in crate::units) async fn read_card(session: &CardSession) -> F<Value> {
    let got: F<Value> = async {
        let mut got = read_shared(session, "").await?;
        let mut got = match got.take() {
            Value::Object(m) => m,
            v if !truthy(&v) => Map::new(),
            v => port(reply_did_rs::port::own_dict(&v))?,
        };
        got.shift_remove("ask");
        if got.get("failed").is_some_and(truthy) {
            let mut card = view(session).await?;
            if let Value::Object(m) = &mut card {
                m.insert("failed".into(), json!(true));
            }
            return Ok(card);
        }
        Ok(Value::Object(got))
    }
    .await;
    match got {
        Err(Fail::Raised(e)) => {
            eprintln!("chat reply: the card was not read ({e})");
            view(session).await
        }
        got => got,
    }
}

/// `reply_writer.card_now(session, cap_s=...)`: the card with this message - read when it is stale, within `cap_s`
/// (`CARD_READ_CAP_S` by default); a read past the cap carries on (as Python's thread does) and the card as it stands is
/// answered.
#[expect(
    dead_code,
    reason = "for plan_reply.say's card (reply_writer.card_now), wired by the owed reply's agent"
)]
pub(in crate::units) async fn card_now(session: &CardSession, cap_s: Option<f64>) -> F<Value> {
    let got = view(session).await?;
    if status_of(&got) != CARD_STALE {
        return Ok(got);
    }
    let reading = session.clone();
    let task = tokio::spawn(async move { read_card(&reading).await });
    // (`wait_for` with no bound - an infinite cap - waits for the read)
    let cap = std::time::Duration::try_from_secs_f64(cap_s.unwrap_or(CARD_READ_CAP_S).max(0.0));
    let cap = cap.unwrap_or(std::time::Duration::MAX);
    match tokio::time::timeout(cap, task).await {
        Ok(Ok(got)) => got,
        Ok(Err(e)) => {
            eprintln!(
                "chat reply: the card's read of the newest words did not finish in time ({e}) - session={}",
                session.id
            );
            view(session).await
        }
        Err(_) => {
            eprintln!(
                "chat reply: the card's read of the newest words did not finish in time (TimeoutError) - session={}",
                session.id
            );
            view(session).await
        }
    }
}

/// `reply_writer.card_sets_nothing(session, said)`: whether the card holds these words as setting nothing - Some(true)
/// / Some(false); None while it still reads them (the card's read made here when it is stale). Raised where Python's
/// raises (the did-list of the card's rows).
pub(in crate::units) async fn card_sets_nothing(
    session: &CardSession,
    said: &str,
) -> F<Option<bool>> {
    let mut card = view(session).await?;
    if status_of(&card) == CARD_STALE {
        card = read_card(session).await?;
    }
    sets_nothing(&card, said)
}

/// `card_sets_nothing`'s reading of a card already read (no read made here).
pub(in crate::units) fn sets_nothing(card: &Value, said: &str) -> F<Option<bool>> {
    let status = status_of(card);
    if status == CARD_STALE {
        return Ok(None);
    }
    if status != "ready" {
        return Ok(Some(false));
    }
    let rows = port(reply_did_rs::port::rows_of_card(Some(card.clone())))?;
    let did = port(reply_did_rs::port::did_from_card(
        json!(rows),
        said.to_owned(),
    ))?;
    let mut any = false;
    for i in &did {
        any |= port(reply_did_rs::port::sets(i))?;
    }
    Ok(Some(!did.is_empty() && !any))
}

/// Before anything is written, on a card that is stale: whether Rust can make its read of the words as they stand
/// (`read_shared` -> `read_now` up to the model's calls) - Err(Python) for what only Python reads on the way (the
/// in-flight marker, the reader's prompts); Python's own exceptions there are its own and pass.
pub(in crate::units) async fn read_foreseen(session: &CardSession) -> F<()> {
    let only = |got: F<Vec<Value>>| match got {
        Err(Fail::Python(e)) => Err(Fail::Python(e)),
        _ => Ok(()),
    };
    let sid = &session.id;
    dict_at(sid, MARK).await?;
    let facts = match facts(sid).await {
        Ok(Some(f)) => f,
        Ok(None) | Err(Fail::Raised(_)) => return Ok(()),
        Err(f) => return Err(f),
    };
    let words = match words_of(session) {
        Ok(w) => w,
        Err(Fail::Raised(_)) => return Ok(()),
        Err(f) => return Err(f),
    };
    let Ok(out) = words
        .iter()
        .map(|w| port(reply_did_rs::port::own_dict(w)).map(Value::Object))
        .collect::<F<Vec<_>>>()
    else {
        return Ok(());
    };
    if let Ok(typed) = port(brief_spec_rs::port::unlabelled(json!(out))) {
        let rows: Vec<Value> = typed
            .iter()
            .filter_map(|&i| usize::try_from(i).ok().and_then(|i| out.get(i).cloned()))
            .collect();
        only(port(said_kind_rs::port::messages_for(json!(rows))))?;
    }
    if let Ok(sections) = port(brief_prompt_rs::port::sections_of(json!(out))) {
        for s in sections {
            only(port(brief_prompt_rs::port::messages_for(
                json!(s),
                facts.clone(),
                String::new(),
            )))?;
        }
    }
    Ok(())
}

// ------------------------------------------------------------------------------------------------ the plan

/// `card_read.first_read_pending(session)`: whether the user's words are still to be read for the first time - words
/// said, the parts measured, no reading held, Proceed not pressed, and the read in flight or not tried yet.
pub(in crate::units) async fn first_read_pending(session: &CardSession) -> F<bool> {
    let got: F<bool> = async {
        if session.id.is_empty() || words_of(session)?.is_empty() {
            return Ok(false);
        }
        let Some(key) = current_key(session).await? else {
            return Ok(false);
        };
        let record = load(&session.id).await?;
        if port(model_spec_view_rs::port::_held(Some(record.clone())))?
            || proceeded(session, &record)
        {
            return Ok(false);
        }
        let mark = dict_at(&session.id, MARK).await?;
        if !equal(&port(at(&mark, "key"))?, &json!(key)) {
            return Ok(true);
        }
        Ok(!truthy(&port(at(&mark, "done"))?) && now() - mark_at(&mark)? < MARK_STALE_S)
    }
    .await;
    match got {
        Err(Fail::Raised(e)) => {
            eprintln!("card read: the first read's state not known ({e})");
            Ok(false)
        }
        got => got,
    }
}

/// The record and facts `plan_kinds` / `plan_sizes` read: None when nothing is held (no record, a flow route's, the
/// parts not measured, no reading held).
async fn held_record(session: &CardSession) -> F<Option<(Value, Value)>> {
    let record = if session.id.is_empty() {
        json!({})
    } else {
        load(&session.id).await?
    };
    if !truthy(&record) || equal(&port(at(&record, "route"))?, &json!(ROUTE_FLOW)) {
        return Ok(None);
    }
    let Some(facts) = facts(&session.id).await? else {
        return Ok(None);
    };
    if !port(model_spec_view_rs::port::_held(Some(record.clone())))? {
        return Ok(None);
    }
    Ok(Some((record, facts)))
}

/// `model_spec.plan_kinds(session)`: the treatments the model sets, as last read; [] when nothing is held.
pub(in crate::units) async fn plan_kinds(session: &CardSession) -> F<Vec<String>> {
    let got: F<Vec<String>> = async {
        let Some((record, facts)) = held_record(session).await? else {
            return Ok(Vec::new());
        };
        port(model_spec_view_rs::port::treatments_held(
            record,
            Some(facts),
        ))
    }
    .await;
    match got {
        Err(Fail::Raised(e)) => {
            eprintln!("model spec: the plan's treatments were not read ({e})");
            Ok(Vec::new())
        }
        got => got,
    }
}

/// `model_spec.plan_sizes(session)`: the element size the model sets on each meshed solid body, mm; {} when none.
pub(in crate::units) async fn plan_sizes(session: &CardSession) -> F<Value> {
    let got: F<Value> = async {
        let Some((record, facts)) = held_record(session).await? else {
            return Ok(json!({}));
        };
        port(model_spec_view_rs::port::sizes_held(record, Some(facts)))
    }
    .await;
    match got {
        Err(Fail::Raised(e)) => {
            eprintln!("model spec: the plan's sizes were not read ({e})");
            Ok(json!({}))
        }
        got => got,
    }
}

/// `reply_writer.model_plan(session, view)`: what the user's model sets for the plan ({"kinds", "sizes", "whole_mm"}),
/// {"reading": true} while the words are read for the first time, {} when it sets nothing the stage's plan does not
/// say. `view` is `part_matches.view`'s answer (None: none, whose asks are none).
pub(in crate::units) async fn model_plan(session: &CardSession, view: Option<&Value>) -> F<Value> {
    let got: F<Value> = async {
        let kinds = plan_kinds(session).await?;
        if port(plan_words_rs::port::plan_engine_words(Some(kinds.clone())))?.is_empty() {
            return Ok(if kinds.is_empty() && first_read_pending(session).await? {
                json!({"reading": true})
            } else {
                json!({})
            });
        }
        let mut out = Map::new();
        out.insert("kinds".into(), json!(kinds));
        out.insert("sizes".into(), plan_sizes(session).await?);
        let asks = match view {
            Some(v) if is_mapping(v) => port(turn_rs::port::at_or(v, "asks"))?,
            _ => Value::Null,
        };
        for a in iterated(&asks)? {
            if is_mapping(&a)
                && equal(&port(at(&a, "field"))?, &json!("global"))
                && equal(&port(at(&a, "how"))?, &json!("set"))
            {
                let mm = port(at(&a, "mm"))?;
                let mm = if truthy(&mm) {
                    match turn_rs::port::number(&mm) {
                        Ok(f) => f,
                        Err(e) if e.starts_with("OverflowError") => return Err(Fail::Raised(e)),
                        Err(_) => 0.0,
                    }
                } else {
                    0.0
                };
                if mm > 0.0 {
                    out.insert("whole_mm".into(), json!(mm));
                    break;
                }
            }
        }
        Ok(Value::Object(out))
    }
    .await;
    match got {
        Err(Fail::Raised(e)) => {
            eprintln!("chat reply: the model's plan was not read ({e})");
            Ok(json!({}))
        }
        got => got,
    }
}

/// `plan_reply.costing_not_the_plan(session, view)`: the user's model makes hexahedra or shells, or its engine is still
/// being read.
pub(in crate::units) async fn costing_not_the_plan(
    session: &CardSession,
    view: Option<&Value>,
) -> F<bool> {
    let model = model_plan(session, view).await?;
    Ok(truthy(&at(&model, "kinds").unwrap_or_default())
        || truthy(&at(&model, "reading").unwrap_or_default()))
}

#[cfg(test)]
mod tests {
    use super::{only_starts_the_run, said_key};

    #[test]
    fn a_go_alone_adds_no_ask_and_a_mesh_question_that_may_be_one_is_pythons() {
        assert_eq!(only_starts_the_run("Proceed"), Ok(true));
        assert_eq!(only_starts_the_run("ok go"), Ok(true));
        assert_eq!(only_starts_the_run("go, 2 mm"), Ok(false));
        assert_eq!(only_starts_the_run("proceed?"), Ok(false));
        assert_eq!(only_starts_the_run("  "), Ok(false));
        assert_eq!(only_starts_the_run("We're set"), Ok(true));
        assert_eq!(only_starts_the_run("will it take long"), Ok(false));
    }

    #[test]
    fn the_said_kind_memory_is_keyed_as_python_keys_it() {
        assert_eq!(said_key("  Use\t2 MM \n please "), "use 2 mm please");
        assert_eq!(said_key("STRASSE straße"), "strasse strasse");
    }
}
