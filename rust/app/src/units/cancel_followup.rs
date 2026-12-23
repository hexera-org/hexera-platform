//! `engineer_followup.after_run` past its "over" mark, for the cancel of a job of a part (`job_end.rs`): the messages
//! sent during the run that no build took up (`engineer/record.leftovers`), each claimed once (`claim_midrun`: the
//! store's create-only write), and on a part whose route has no Opus path, put on the part's card as they were sent
//! (`card_rule.put_up` with `followup_card.card_of`: rust/followup-card-rs) with the line the user reads kept in the
//! chat (`agents/intake/message.keep_change_request`).
//!
//! Rust takes it when `plan` reads, before the cancel is counted and again under the row lock, that it does every step
//! exactly: the part keeps no engineer record (its record's untaken notes are read only as far as `job_end::claimable`
//! reads them: a record with a message left is Python's), each slot and its kept answer is JSON read as Python reads
//! it, with no picture, and no value the store or the database would hold otherwise; a message to claim is on a part
//! that is not Opus's by its session row nor by the run (`engineer_chat.owns`, `opus_run.owns`), or on a part whose row
//! is gone with a run of Opus's (the claims alone); the card in front is one Python's reader reads as this side does,
//! no card or study waits that the new one would replace, and the conversation's messages are a list.
//!
//! Python's alone: asking Opus (`engineer_chat.ask` / `_ask_unasked`, through opus_turn.rs, which another unit holds),
//! a record with a message left (`restore`: the archive, `repoint`, `_take_midrun`), a slot or answer with pictures, a
//! card or study replaced (the Replaced push, the study's retirement).
//!
//! Known races (logged): a message kept, a claim made, the part changing hands or the card changing between the
//! decision and these writes is not handed to Python (the cancel is committed by then).

use std::collections::HashSet;

use serde_json::{Value, json};
use sha2::{Digest, Sha256};

use crate::stored_json;
use crate::validation::py_json;

/// `engineer/record.MAX_SLOTS` is a backstop never reached; past this many slots the follow-up is left to Python.
const SLOTS_READ: usize = 10_000;

/// What `after_run` does with the part's leftover messages, read before it is done.
pub(super) enum Plan {
    /// Nothing to claim (none left, all claimed, or `leftovers` raises): the two marks alone.
    Nothing,
    /// These messages claimed, then nothing more: the part's row is gone and the run is Opus's.
    Claims(Vec<Value>),
    /// These messages claimed and put on the card, the line kept in the chat when the row is there.
    Card(Vec<Value>),
    /// Opus is asked, or something read here is not as Python reads it.
    Python,
}

/// What a stored JSON document is to `_get_json` (`json.loads(read_text("utf-8"))`).
enum Got {
    Value(Value),
    Raises,
    Python,
}

fn json_of(raw: &[u8]) -> Got {
    let Ok(text) = std::str::from_utf8(raw) else {
        return Got::Raises;
    };
    // (a BOM or a NUL: `json.loads` of the text refuses both; of the bytes it would read other encodings)
    if text.starts_with('\u{feff}') || text.contains('\0') {
        return Got::Raises;
    }
    match stored_json::loads(text.as_bytes()) {
        Some(v) if plain(&v) => Got::Value(v),
        Some(_) => Got::Python,
        None => match py_json::loads(text.as_bytes()) {
            py_json::Loaded::Invalid { .. } => Got::Raises,
            _ => Got::Python,
        },
    }
}

/// A value of plain JSON, read the same by both sides: no marker for a number past 64 bits, a non-finite float or half
/// of a surrogate pair, no float of 2**63 or more, no dict whose keys read like a marker.
fn plain(v: &Value) -> bool {
    match v {
        Value::Array(items) => items.iter().all(plain),
        Value::Object(m) => {
            m.keys().all(|k| !k.starts_with('$') || m.len() > 1) && m.values().all(plain)
        }
        Value::Number(n) => !n.is_f64() || n.as_f64().is_some_and(|x| x.abs() < 2f64.powi(63)),
        _ => true,
    }
}

fn truthy(v: &Value) -> bool {
    py_compat::truthy(v)
}

/// `str(v)`.
fn py_str(v: &Value) -> Result<String, String> {
    turn_rs::port::py_str(v)
}

/// `n.get(key)` of a plain dict (None for a key it does not hold).
fn get<'a>(n: &'a Value, key: &str) -> Option<&'a Value> {
    n.as_object().and_then(|m| m.get(key))
}

fn midrun(sid: &str, name: String) -> Result<String, String> {
    artifact_keys_rs::port::engineer_midrun_key(sid.to_owned(), name)
}

/// `str(note.get("id"))` for the ids Rust takes; None for any other.
fn note_id(note: &Value) -> Option<String> {
    match get(note, "id") {
        None | Some(Value::Null) => Some("None".into()),
        Some(Value::String(s)) => Some(s.clone()),
        Some(Value::Bool(b)) => Some(if *b { "True" } else { "False" }.into()),
        Some(Value::Number(n)) if n.is_i64() || n.is_u64() => Some(n.to_string()),
        Some(_) => None,
    }
}

/// The midrun key of a message's file (`claim/<id>.json`, `answer/<id>.json`), None where the store refuses the key
/// (`normalize_key`: the call raises there).
fn note_key(sid: &str, kind: &str, id: &str) -> Result<Option<String>, String> {
    let key = midrun(sid, format!("{kind}/{id}.json"))?;
    Ok(crate::storage::normalize_key(&key).ok())
}

/// `_with_answer(store, session_id, note)`: the note with the answer the engineer gave it once that is kept; None where
/// it is Python's (pictures, an id this side does not spell).
async fn with_answer(sid: &str, note: Value) -> Result<Option<Value>, String> {
    let Some(m) = note.as_object() else {
        return Ok(Some(note));
    };
    let bare = |k: &str| m.get(k).is_none_or(|v| !truthy(v));
    if !bare("taken") || !bare("answer") || bare("id") {
        return Ok(Some(note));
    }
    let Some(id) = note_id(&note) else {
        return Ok(None);
    };
    // (inside its `try`: a key the store refuses, or an answer that cannot be read, leaves the note as it is)
    let Some(key) = note_key(sid, "answer", &id)? else {
        return Ok(Some(note));
    };
    if !matches!(crate::storage::exists(&key).await, Ok(true)) {
        return Ok(Some(note));
    }
    let Ok(raw) = crate::storage::get_bytes(&key).await else {
        return Ok(Some(note));
    };
    let got = match json_of(&raw) {
        Got::Value(got) => got,
        Got::Raises => return Ok(Some(note)),
        Got::Python => return Ok(None),
    };
    let Some(g) = got.as_object() else {
        return Ok(Some(note));
    };
    // `list(note.get("pictures") or [])` and the answer's: pictures are Python's
    if m.get("pictures").is_some_and(truthy) || g.get("pictures").is_some_and(truthy) {
        return Ok(None);
    }
    let text = |v: Option<&Value>| match v.filter(|v| truthy(v)) {
        Some(v) => py_str(v),
        None => Ok(String::new()),
    };
    let chat = [g.get("chat"), m.get("chat")]
        .into_iter()
        .flatten()
        .find(|v| truthy(v))
        .cloned()
        .unwrap_or_else(|| json!([]));
    let mut out = m.clone();
    out.insert("answer".into(), json!(text(g.get("answer"))?));
    out.insert("chat".into(), chat);
    out.insert("pictures".into(), json!([]));
    out.insert("about".into(), json!(text(g.get("about"))?));
    Ok(Some(Value::Object(out)))
}

/// What `REC.leftovers(sid)` comes to.
enum Left {
    Notes(Vec<Value>),
    /// It raises (a slot that is no JSON, or no dict): `after_run` logs it and takes nothing up.
    Raises,
    Python,
}

/// `REC.leftovers(sid)` for a part with no engineer record: every slot from the first that is not taken.
async fn leftovers(sid: &str) -> Result<Left, String> {
    let record = artifact_keys_rs::port::engineer_record_key(sid.to_owned())?;
    if crate::storage::exists(&record).await? {
        // (`restore`: read here only as far as `claimable`; a record with a message left is Python's)
        return Ok(if super::claimable(sid).await? {
            Left::Python
        } else {
            Left::Notes(Vec::new())
        });
    }
    let mut out = Vec::new();
    for n in 0..=SLOTS_READ {
        if n == SLOTS_READ {
            return Ok(Left::Python);
        }
        let key = midrun(sid, format!("slot/{n:06}.json"))?;
        if !crate::storage::exists(&key).await? {
            break;
        }
        let note = match json_of(&crate::storage::get_bytes(&key).await?) {
            Got::Value(v) => v,
            Got::Raises => return Ok(Left::Raises),
            Got::Python => return Ok(Left::Python),
        };
        let Some(note) = with_answer(sid, note).await? else {
            return Ok(Left::Python);
        };
        // `n.get("taken")`: AttributeError for a note that is no dict
        let Some(m) = note.as_object() else {
            return Ok(Left::Raises);
        };
        if !m.get("taken").is_some_and(truthy) {
            out.push(note);
        }
    }
    Ok(Left::Notes(out))
}

/// The leftover messages `after_run` would claim (`left_of`, then each claim that would be written: its id's claim
/// absent, the first message of that id), and those it takes up.
async fn claimable_of(sid: &str, notes: Vec<Value>) -> Result<Option<(Vec<Value>, bool)>, String> {
    let left = followup_card_rs::port::left_of(Value::Array(notes))?;
    let mut seen = HashSet::new();
    let mut any = false;
    for n in &left {
        let Some(id) = note_id(n) else {
            return Ok(None);
        };
        let Some(key) = note_key(sid, "claim", &id)? else {
            return Ok(None);
        };
        if seen.insert(id) && !crate::storage::exists(&key).await? {
            any = true;
        }
    }
    Ok(Some((left, any)))
}

/// Whose the part is, as `after_run` reads it once a message is claimed: Some(true) on a route with no Opus path, Some(false)
/// when its row is gone and the run is Opus's (the claims alone), None where Opus is asked or the owner is not read here.
async fn kept_route(sid: &str, payload: &Value) -> Result<Option<bool>, String> {
    let part = uuid::Uuid::parse_str(sid).map_err(|e| e.to_string())?;
    let run_opus = run_owner_rs::port::owns(Some(payload.clone()))?;
    match crate::units::card_view::session_of(part).await? {
        None => Ok(Some(!run_opus)),
        Some(session) => {
            let owner = crate::units::card_view::owner_of(&session, sid).await?;
            Ok((owner.opus == Some(false) && !run_opus).then_some(true))
        }
    }
}

/// The card `put_up` would replace or the study it would stop (Python's), or a card in front only Python reads.
async fn card_held(pool: &sqlx::PgPool, sid: &str, job: &str) -> Result<bool, String> {
    let part = uuid::Uuid::parse_str(sid).map_err(|e| e.to_string())?;
    let waiting: bool = sqlx::query_scalar(
        "SELECT EXISTS (SELECT 1 FROM studies WHERE studies.session_id = $1 AND studies.status::text = 'waiting_proceed')",
    )
    .bind(part)
    .fetch_one(pool)
    .await
    .map_err(|e| e.to_string())?;
    if waiting {
        return Ok(true);
    }
    // `json.loads(get_bytes(...))` of the card's record: one only Python's reader reads is Python's
    let key = artifact_keys_rs::port::engineer_chat_key(sid.to_owned(), "front_card.json".into())?;
    if let Ok(raw) = crate::storage::get_bytes(&key).await
        && stored_json::loads_for_ports(&raw).is_none()
        && !matches!(py_json::loads(&raw), py_json::Loaded::Invalid { .. })
    {
        return Ok(true);
    }
    let prev = super::front(sid).await?;
    let prev = (!prev.is_null()).then_some(prev);
    let replaced = card_rules_rs::port::put_replaced(prev, json!("change"), json!(job))?;
    Ok(replaced.as_array().is_none_or(|r| !r.is_empty()))
}

/// The conversation's messages as `append_message` reads them: a list (or none) of plain values; None otherwise.
fn messages_in(raw: Option<String>) -> Option<Vec<Value>> {
    match raw.map(|r| stored_json::loads(r.as_bytes())) {
        None | Some(Some(Value::Null)) => Some(Vec::new()),
        Some(Some(Value::Array(m))) if m.iter().all(plain) => Some(m),
        _ => None,
    }
}

/// The job's dispatch payload as `after_run` reads it: the dict, or `{}`.
async fn payload_of(pool: &sqlx::PgPool, job_id: uuid::Uuid) -> Result<Value, String> {
    let raw: Option<Option<String>> = sqlx::query_scalar(
        "SELECT simulation_jobs.dispatch_payload::text FROM simulation_jobs WHERE simulation_jobs.id = $1",
    )
    .bind(job_id)
    .fetch_optional(pool)
    .await
    .map_err(|e| e.to_string())?;
    let payload = raw
        .flatten()
        .and_then(|t| stored_json::loads_for_ports(t.as_bytes()));
    Ok(payload
        .filter(|p| turn_rs::port::dicts::items_of(p).is_some())
        .unwrap_or_else(|| json!({})))
}

/// What `after_run` does with this part's leftover messages (the module's head); `payload` is the job's dispatch
/// payload as `after_run` reads it (a dict, or `{}`).
pub(super) async fn plan(
    pool: &sqlx::PgPool,
    job_id: uuid::Uuid,
    sid: &str,
) -> Result<Plan, String> {
    let notes = match leftovers(sid).await? {
        Left::Notes(n) => n,
        Left::Raises => return Ok(Plan::Nothing),
        Left::Python => return Ok(Plan::Python),
    };
    let Some((left, any)) = claimable_of(sid, notes).await? else {
        return Ok(Plan::Python);
    };
    if !any {
        return Ok(Plan::Nothing);
    }
    let job = job_id.hyphenated().to_string();
    match kept_route(sid, &payload_of(pool, job_id).await?).await? {
        None => Ok(Plan::Python),
        Some(false) => Ok(Plan::Claims(left)),
        Some(true) => {
            if card_held(pool, sid, &job).await? {
                return Ok(Plan::Python);
            }
            // the card's row as put_up makes it (put_row raises on a card it cannot read: Python's)
            let card = followup_card_rs::port::card_of(
                json!(job),
                Value::Array(left.clone()),
                json!(false),
            )?;
            drop(card_row(sid, &card, 0.0, "c_000000000000").await?);
            let part = uuid::Uuid::parse_str(sid).map_err(|e| e.to_string())?;
            let raw: Option<Option<String>> = sqlx::query_scalar(
                "SELECT chat_sessions.messages::text FROM chat_sessions WHERE chat_sessions.id = $1",
            )
            .bind(part)
            .fetch_optional(pool)
            .await
            .map_err(|e| e.to_string())?;
            Ok(match raw.map(messages_in) {
                Some(None) => Plan::Python,
                _ => Plan::Card(left),
            })
        }
    }
}

/// `put_up`'s reading of the card in front: Ok(None) when it says this already (`put_same`; with the refreshed row
/// to keep, if any, in `Err`), else the row it keeps.
async fn card_row(
    sid: &str,
    card: &Value,
    now: f64,
    new_id: &str,
) -> Result<Result<Value, Option<Value>>, String> {
    let at = |k: &str| card.get(k).cloned().unwrap_or_default();
    let (kind, r#ref, title, data, what) = (
        at("kind"),
        at("ref"),
        at("card_title"),
        at("data"),
        at("what"),
    );
    let rows = card_rules_rs::port::put_rows(Some(at("rows")))?;
    let mark = card_rules_rs::port::finger_of(json!([kind, r#ref, title, rows, what]))?;
    let prev = super::front(sid).await?;
    let prev = (!prev.is_null()).then_some(prev);
    if card_rules_rs::port::put_same(prev.clone(), mark.clone(), None)? == json!(true) {
        let again = card_rules_rs::port::put_refresh(prev.unwrap_or_default(), None, Some(data))?;
        return Ok(Err((!again.is_null()).then_some(again)));
    }
    let row = card_rules_rs::port::put_row(
        prev,
        kind,
        r#ref,
        title,
        rows,
        mark,
        Some(json!("")),
        Some(data),
        Some(Value::Null),
        Some(Value::Null),
        Some(what),
        json!(now),
        json!(new_id),
        Some(Value::Null),
    )?;
    Ok(Ok(row))
}

/// `card_rule._write(sid, row)`: the card's record kept; Python logs a write that fails.
async fn write_card(sid: &str, row: &Value) -> bool {
    let kept =
        match artifact_keys_rs::port::engineer_chat_key(sid.to_owned(), "front_card.json".into()) {
            Ok(key) => {
                let body = stored_json::dumps(&stored_json::from_port(row.clone()));
                crate::storage::put_bytes(&key, body.into_bytes(), "application/json").await
            }
            Err(e) => Err(e),
        };
    if let Err(e) = &kept {
        eprintln!("card rule: front_card.json was not kept - session={sid}: {e}");
    }
    kept.is_ok()
}

/// `card_rule.put_up(sid, **card_of(...))` for a card `plan` read as one this side puts up.
async fn put_up(sid: &str, card: &Value) -> Result<(), String> {
    let now = std::time::SystemTime::now()
        .duration_since(std::time::UNIX_EPOCH)
        .map_or(0.0, |d| d.as_secs_f64());
    let new_id = format!("c_{}", &uuid::Uuid::new_v4().simple().to_string()[..12]);
    let row = match card_row(sid, card, now, &new_id).await? {
        Err(again) => {
            if let Some(again) = again {
                write_card(sid, &again).await;
            }
            return Ok(());
        }
        Ok(row) => row,
    };
    write_card(sid, &row).await;
    super::push_changed(sid).await;
    eprintln!(
        "card rule: card {} revision {} is change, in place of nothing - session={sid}",
        py_compat::to_str(&row["id"]),
        py_compat::to_str(&row["revision"])
    );
    Ok(())
}

/// `keep_in_chat` -> `message.keep_change_request(sid, owner, said="", reply=line, job_id="", also=marks)`: under the
/// session's row lock, the line appended as the assistant's turn with its marks; nothing when the row is gone or is
/// another owner's.
async fn keep(
    pool: &sqlx::PgPool,
    sid: &str,
    owner_id: &str,
    line: &str,
    marks: Value,
    began: chrono::DateTime<chrono::Utc>,
) -> Result<(), String> {
    let reply = py_compat::strip(line);
    if reply.is_empty() {
        return Ok(());
    }
    let part = uuid::Uuid::parse_str(sid).map_err(|e| e.to_string())?;
    let mut tx = pool.begin().await.map_err(|e| e.to_string())?;
    let row: Option<(String, Option<String>)> = sqlx::query_as(
        "SELECT chat_sessions.owner_id, chat_sessions.messages::text FROM chat_sessions WHERE chat_sessions.id = $1 \
         FOR UPDATE",
    )
    .bind(part)
    .fetch_optional(&mut *tx)
    .await
    .map_err(|e| e.to_string())?;
    let Some((_, raw)) = row.filter(|(owner, _)| owner == owner_id) else {
        return tx.commit().await.map_err(|e| e.to_string());
    };
    let mut messages =
        messages_in(raw).ok_or("the conversation's messages are not a list as read here")?;
    let mut turn = serde_json::Map::new();
    turn.insert("role".into(), json!("assistant"));
    turn.insert(
        "content".into(),
        json!(engine_text_rs::port::without_tool_names(reply.to_owned())?),
    );
    if let Value::Object(m) = marks {
        turn.extend(m);
    }
    messages.push(Value::Object(turn));
    sqlx::query("UPDATE chat_sessions SET messages = $2::jsonb, updated_at = $3 WHERE chat_sessions.id = $1")
        .bind(part)
        .bind(stored_json::dumps(&Value::Array(messages)))
        .bind(began)
        .execute(&mut *tx)
        .await
        .map_err(|e| e.to_string())?;
    tx.commit().await.map_err(|e| e.to_string())
}

/// `REC.claimer(sid, note_id)["by"]` as `after_run` compares it ("" when nobody claimed it or it cannot be read).
async fn claimed_by(sid: &str, id: &str) -> String {
    let Ok(Some(key)) = note_key(sid, "claim", id) else {
        return String::new();
    };
    if !matches!(crate::storage::exists(&key).await, Ok(true)) {
        return String::new();
    }
    let Ok(raw) = crate::storage::get_bytes(&key).await else {
        return String::new();
    };
    match json_of(&raw) {
        Got::Value(got) => match get(&got, "by").filter(|v| truthy(v)) {
            Some(by) if got.is_object() => py_str(by).unwrap_or_default(),
            _ => String::new(),
        },
        _ => String::new(),
    }
}

/// `claim_midrun(sid, note_id, job)`: Ok(true) when this call wrote the claim and reads it back as this job's.
async fn claim(sid: &str, id: &str, job: &str) -> Result<bool, String> {
    let key = midrun(sid, format!("claim/{id}.json"))?;
    let body = stored_json::dumps(&json!({"id": id, "by": job, "delivered": false}));
    if !create_once(&key, body.into_bytes(), "application/json").await? {
        return Ok(false);
    }
    // `str((_get_json(store, key) or {}).get("by")) == by`
    match json_of(&crate::storage::get_bytes(&key).await?) {
        Got::Value(got) if !truthy(&got) => Ok(false),
        Got::Value(Value::Object(m)) => Ok(py_str(m.get("by").unwrap_or(&Value::Null))? == job),
        _ => Err(format!("the claim {key} is not read back as written")),
    }
}

/// After the "over" mark, for a job `job_end::decide` took: the leftover messages read again and dealt with as
/// `after_run` deals with them. Never fails: a step that fails is logged, as Python logs it.
pub(super) async fn take_up(
    pool: &sqlx::PgPool,
    job_id: uuid::Uuid,
    sid: &str,
    owner_id: &str,
    began: chrono::DateTime<chrono::Utc>,
) {
    let job = job_id.hyphenated().to_string();
    let (left, card) = match plan(pool, job_id, sid).await {
        Ok(Plan::Nothing) => return,
        Ok(Plan::Claims(left)) => (left, false),
        Ok(Plan::Card(left)) => (left, true),
        Ok(Plan::Python) | Err(_) => {
            return eprintln!(
                "engineer followup: a message sent during job {job} may have arrived after the cancel was decided and was \
                 not taken up here - session={sid}"
            );
        }
    };
    let mut mine = Vec::new();
    for n in &left {
        let id = note_id(n).unwrap_or_default();
        match claim(sid, &id, &job).await {
            Ok(true) => mine.push(n.clone()),
            Ok(false) => {}
            Err(e) => {
                return eprintln!(
                    "engineer followup: the messages sent during job {job} were not taken up ({e})"
                );
            }
        }
    }
    if mine.is_empty() {
        return;
    }
    if !card {
        return eprintln!(
            "engineer followup: job {job}'s session row is gone and the run is Opus's - no kept card for its messages \
             - session={sid}"
        );
    }
    // A ROUTE WITH NO OPUS PATH: every message of this run still to be built, one put there a moment ago included
    let mut ours = Vec::new();
    for n in &left {
        if mine
            .iter()
            .any(|m| crate::units::version_service::py_eq(n, m))
            || claimed_by(sid, &note_id(n).unwrap_or_default()).await == job
        {
            ours.push(n.clone());
        }
    }
    let done = async {
        let card = followup_card_rs::port::card_of(json!(job), Value::Array(ours), json!(false))?;
        put_up(sid, &card).await?;
        let line = followup_card_rs::port::ended_line(
            json!(true),
            json!(false),
            Value::Array(mine.clone()),
        )?;
        let ids: Vec<String> = mine
            .iter()
            .map(|n| note_id(n).unwrap_or_default())
            .collect();
        keep(
            pool,
            sid,
            owner_id,
            &line,
            json!({"followup_of": job, "followup": ids}),
            began,
        )
        .await
    };
    if let Err(e) = done.await {
        eprintln!("engineer followup: the messages sent during job {job} were not taken up ({e})");
    }
}

// ------------------------------------------------------------------------------------------------ the create-only write

/// `urllib.parse.quote(path, safe="/~")`.
fn quoted_path(path: &str) -> String {
    path.bytes()
        .map(|b| match b {
            b'A'..=b'Z' | b'a'..=b'z' | b'0'..=b'9' | b'_' | b'.' | b'-' | b'~' | b'/' => {
                char::from(b).to_string()
            }
            _ => format!("%{b:02X}"),
        })
        .collect()
}

/// `MinioStore.create_object_if_absent`: the object written only if nothing is at the key, by the store's own
/// precondition (`If-None-Match: *`, then `x-goog-if-generation-match: 0` where the store refuses the first; on Google
/// Cloud Storage only the second, signed GCS's own way, `_goog4_create`). Ok(true) written, Ok(false) already there.
async fn create_once(key: &str, body: Vec<u8>, content_type: &str) -> Result<bool, String> {
    let key = crate::storage::normalize_key(key)?;
    let env = crate::python_api::optional_env;
    let endpoint = env("MINIO_ENDPOINT", "localhost:9000");
    let google = endpoint
        .split(':')
        .next()
        .unwrap_or_default()
        .to_lowercase()
        .ends_with("googleapis.com");
    let secure = env("MINIO_SECURE", "false").trim().to_lowercase() == "true";
    let region = env("MINIO_REGION", "us-east-1");
    let path = format!("/{}/{key}", env("MINIO_BUCKET", "mesh-artifacts"));
    let url = format!(
        "{}://{endpoint}{}",
        if secure { "https" } else { "http" },
        quoted_path(&path)
    );
    let conditions: &[(&str, &str)] = if google {
        &[("x-goog-if-generation-match", "0")]
    } else {
        &[("If-None-Match", "*"), ("x-goog-if-generation-match", "0")]
    };
    let mut last = String::new();
    for (name, value) in conditions {
        let mut headers = serde_json::Map::new();
        headers.insert("Content-Type".into(), json!(content_type));
        let (scheme, region, payload_hash) = if google {
            use base64::Engine as _;
            use md5::Digest as _;
            headers.insert("Content-Length".into(), json!(body.len().to_string()));
            let md5 = base64::engine::general_purpose::STANDARD.encode(md5::Md5::digest(&body));
            headers.insert("Content-MD5".into(), json!(md5));
            (
                "GOOG4",
                if region.is_empty() {
                    "auto".to_owned()
                } else {
                    region.clone()
                },
                None,
            )
        } else {
            let hash: String = Sha256::digest(&body)
                .iter()
                .map(|b| format!("{b:02x}"))
                .collect();
            ("AWS4", region.clone(), Some(hash))
        };
        headers.insert((*name).into(), json!(value));
        let now = chrono::Utc::now()
            .format("%Y-%m-%dT%H:%M:%S%.6f+00:00")
            .to_string();
        let signed = goog4_rs::port::sign(
            "PUT".into(),
            endpoint.clone(),
            path.clone(),
            region,
            env("MINIO_ACCESS_KEY", "minioadmin"),
            env("MINIO_SECRET_KEY", "minioadmin"),
            Value::Object(headers),
            json!({ "$datetime": now }),
            scheme.into(),
            payload_hash,
            String::new(),
        )?;
        let client = reqwest::Client::builder()
            .timeout(std::time::Duration::from_secs(60))
            .build()
            .map_err(|e| e.to_string())?;
        let mut req = client.put(&url).body(body.clone());
        for (k, v) in signed.as_object().into_iter().flatten() {
            req = req.header(k.as_str(), v.as_str().unwrap_or_default());
        }
        // (the client's own retries: a refused connection or a 5xx gateway answer is asked again, twice)
        let mut tries = 0;
        let res = loop {
            let sent = req
                .try_clone()
                .ok_or("the request body cannot be sent again")?
                .send()
                .await;
            tries += 1;
            match sent {
                Ok(res) if tries < 3 && matches!(res.status().as_u16(), 500 | 502 | 503 | 504) => {}
                Err(_) if tries < 3 => {}
                Ok(res) => break res,
                Err(e) => return Err(format!("minio conditional create failed for {key}: {e}")),
            }
        };
        let status = res.status().as_u16();
        if matches!(status, 200 | 201) || (!google && (200..300).contains(&status)) {
            return Ok(true);
        }
        if matches!(status, 409 | 412) {
            return Ok(false);
        }
        let text = res.text().await.unwrap_or_default();
        let code = text
            .split_once("<Code>")
            .and_then(|(_, rest)| rest.split_once("</Code>"))
            .map(|(c, _)| c.to_owned())
            .unwrap_or_default();
        // (minio-py's S3Error code; the GCS request answers by its status alone)
        if !google
            && matches!(
                code.as_str(),
                "PreconditionFailed" | "ConditionalRequestConflict"
            )
        {
            return Ok(false);
        }
        last = format!("{status} {code}");
        if !google
            && matches!(
                code.as_str(),
                "NotImplemented" | "InvalidArgument" | "InvalidRequest"
            )
        {
            eprintln!(
                "MinioStore: the store refused the {name} precondition ({code}) - asking with the other"
            );
            continue;
        }
        break;
    }
    Err(format!("minio conditional create failed for {key}: {last}"))
}
