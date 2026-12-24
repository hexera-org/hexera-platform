//! `engineer_followup.after_run` past its "over" mark, for the cancel of a job of a part (`job_end.rs`): the messages
//! sent during the run that no build took up (`engineer/record.leftovers`: a stored record's untaken notes once
//! `restore` has taken its unread slots in, cancel_restore.rs, else every slot that is not taken, each with its answer
//! and pictures read in by record-merge-rs's `answered`), each claimed once (`claim_midrun`: the store's create-only
//! write, `storage::create_if_absent`), and on a part whose route has no Opus path, put on the part's card as they were
//! sent (`card_rule.put_up` with `followup_card.card_of`: rust/followup-card-rs; an older card waiting is replaced, its
//! `Replaced` push sent through `ws_registry.emit_card` and kept loose by the `card_emitted` hook) with the line the user
//! reads kept in the chat (`agents/intake/message.keep_change_request`). On a part Opus owns by its session row, or by the
//! run when the row is there (`opus_run.owns`), Opus is asked about them (`_ask_opus`): the turn nobody typed
//! (`engineer_chat.ask(row, kind=RUN_ENDED_KIND, text=...)` -> `_ask_unasked`: opus_turn.rs `ask_unasked`, the early
//! marker, the turn's own slot and the conversation's list, the talk line and the engineer_talk task), its words
//! rust/run-ended-rs's `ended_text`, asked twice when it could not be queued; then the turn's key kept with the messages'
//! ids (`_keep_asked`: `midrun/asked/<job>.json`), or, asked twice in vain, `OPUS_NOT_ASKED` kept in the chat.
//!
//! Rust takes it when `plan` reads, before the cancel is counted and again under the row lock, that it does every step
//! exactly: the record, the slots, the answers and the pictures read as Python reads them (cancel_restore.rs says what it
//! leaves to Python), with no value the store or the database would hold otherwise; a message to claim is on a part that
//! is not Opus's by its session row nor by the run (`engineer_chat.owns`, `opus_run.owns`), or on a part whose row is gone
//! with a run of Opus's (the claims alone), or on a part Opus is asked about whose turn reads only what opus_turn.rs
//! reads (send_back.rs `turn_reads`: the latest view, the question asked last, the list of turns nobody typed, the
//! purpose, the named faces, an older flow - a flow through the part on the plan's record is read from its stage - and
//! an upload `GeometrySourceRef` takes); the card in front is one Python's reader reads as this side does, a card it
//! replaces is pushed as the `Card` model shapes it, each study or family waiting that the new one stops
//! (`card_rule._retire` -> `study_lead.retire`: its lead state closed and replaced, the engine's `stop_study`, its hooks,
//! the pool's pump) is one units/study_engine.rs `foresee_stop` makes here, and the conversation's messages are a list.
//!
//! Python's alone: a part whose owner `engineer_owner` cannot read as data (`owns`' fallback), an Opus turn whose reads
//! `turn_reads` leaves to Python (a flow through the part read from its stage, an upload `GeometrySourceRef` refuses: its
//! raise ends Python's follow-up), and a study or family the new card would stop whose stop is Python's (a study the
//! Study model refuses, a worker a hook's read would reap, a started family whose set the `study_ended` hook saves, a
//! launcher other than Celery, rows of shapes read otherwise there).
//!
//! The `card_emitted` hook runs in Python only once the workspace's hooks are loaded in its process (`ws_registry.load_all`,
//! done by the first job end, cancel or study settle a process handles); here the replaced card is always kept loose, as
//! a process with its hooks loaded keeps it (as units/card_press's study round card does), and no turn of the part runs
//! in this process (`chat_extras.current`).
//!
//! Known races (logged): a message kept, a claim made, the part changing hands or the card changing between the
//! decision and these writes is not handed to Python (the cancel is committed by then).

use std::collections::HashSet;

use serde_json::{Value, json};

use crate::stored_json;
use crate::units::card_view::{self, Owner, Session};
use crate::units::message_runs::{opus_turn, send_back};
use crate::validation::py_json;

/// `chat_extras.MAX_LOOSE`.
const MAX_LOOSE: usize = 400;
/// Past this many slots the follow-up is left to Python (`engineer/record.MAX_SLOTS` is a backstop never reached).
const SLOTS_READ: usize = 10_000;
/// `engineer/record.MAX_SLOTS`: `_slots` reads no slot from this one on.
const MAX_SLOTS: i64 = 100_000;
/// `restore`: the stored record unpacked and its slots taken in, read only.
#[path = "cancel_restore.rs"]
mod restore;

/// What `after_run` does with the part's leftover messages, read before it is done.
pub(super) enum Plan {
    /// Nothing to claim (none left, all claimed, or `leftovers` raises): the two marks alone.
    Nothing,
    /// These messages claimed, then nothing more: the part's row is gone and the run is Opus's.
    Claims(Vec<Value>),
    /// These messages claimed and put on the card, the line kept in the chat when the row is there.
    Card(Vec<Value>),
    /// These messages claimed, then Opus asked about them (`_ask_opus`).
    Opus(Vec<Value>),
    /// Something read here is not as Python reads it.
    Python,
}

/// What a stored JSON document is to `_get_json` (`json.loads(read_text("utf-8"))`).
pub(super) enum Got {
    Value(Value),
    Raises,
    Python,
}

pub(super) fn json_of(raw: &[u8]) -> Got {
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
pub(super) fn plain(v: &Value) -> bool {
    match v {
        Value::Array(items) => items.iter().all(plain),
        Value::Object(m) => {
            m.keys().all(|k| !k.starts_with('$') || m.len() > 1) && m.values().all(plain)
        }
        Value::Number(n) => !n.is_f64() || n.as_f64().is_some_and(|x| x.abs() < 2f64.powi(63)),
        _ => true,
    }
}

pub(super) fn truthy(v: &Value) -> bool {
    py_compat::truthy(v)
}

/// `str(v)`.
pub(super) fn py_str(v: &Value) -> Result<String, String> {
    turn_rs::port::py_str(v)
}

/// `n.get(key)` of a plain dict (None for a key it does not hold).
fn get<'a>(n: &'a Value, key: &str) -> Option<&'a Value> {
    n.as_object().and_then(|m| m.get(key))
}

pub(super) fn midrun(sid: &str, name: String) -> Result<String, String> {
    artifact_keys_rs::port::engineer_midrun_key(sid.to_owned(), name)
}

/// `str(note.get("id"))` of a note that is a dict (Err where `str` is not this side's).
fn note_id(note: &Value) -> Result<String, String> {
    py_str(get(note, "id").unwrap_or(&Value::Null))
}

/// The midrun key of a message's file (`claim/<id>.json`, `answer/<id>.json`), None where the store refuses the key
/// (`normalize_key`: the call raises there).
pub(super) fn note_key(sid: &str, kind: &str, id: &str) -> Result<Option<String>, String> {
    let key = midrun(sid, format!("{kind}/{id}.json"))?;
    Ok(crate::storage::normalize_key(&key).ok())
}

/// What `_with_answer` makes of a note.
pub(super) enum Answered {
    Note(Value),
    /// It raises (`list(note.get("pictures") or [])` of a number, say): out of `_slots`.
    Raises,
    Python,
}

/// `_with_answer(store, session_id, note)`: the note with the answer the engineer gave it once that is kept
/// (record-merge-rs's `answered`).
pub(super) async fn with_answer(sid: &str, note: Value) -> Result<Answered, String> {
    let Some(m) = note.as_object() else {
        return Ok(Answered::Note(note));
    };
    let bare = |k: &str| m.get(k).is_none_or(|v| !truthy(v));
    if !bare("taken") || !bare("answer") || bare("id") {
        return Ok(Answered::Note(note));
    }
    // (inside its `try`: a key the store refuses, or an answer that cannot be read, leaves the note as it is)
    let Some(key) = note_key(sid, "answer", &note_id(&note)?)? else {
        return Ok(Answered::Note(note));
    };
    if !matches!(crate::storage::exists(&key).await, Ok(true)) {
        return Ok(Answered::Note(note));
    }
    let Ok(raw) = crate::storage::get_bytes(&key).await else {
        return Ok(Answered::Note(note));
    };
    let got = match json_of(&raw) {
        Got::Value(got) => got,
        Got::Raises => return Ok(Answered::Note(note)),
        Got::Python => return Ok(Answered::Python),
    };
    Ok(match record_merge_rs::port::answered(note, got) {
        Ok(v) if plain(&v) => Answered::Note(v),
        Ok(_) => Answered::Python,
        Err(_) => Answered::Raises,
    })
}

/// What `REC.leftovers(sid)` comes to.
enum Left {
    Notes(Vec<Value>),
    /// It raises (a slot that is no JSON, or no dict): `after_run` logs it and takes nothing up.
    Raises,
    Python,
}

/// `REC.leftovers(sid)`: a stored record's untaken notes once `restore` has taken its slots in (cancel_restore.rs),
/// else every slot from the first that is not taken.
async fn leftovers(sid: &str) -> Result<Left, String> {
    let record = artifact_keys_rs::port::engineer_record_key(sid.to_owned())?;
    if crate::storage::exists(&record).await? {
        match restore::restore(sid, &record).await? {
            restore::Restored::Python => return Ok(Left::Python),
            restore::Restored::No => {}
            restore::Restored::Session(s) => {
                return Ok(match record_merge_rs::port::untaken(s) {
                    Ok(notes) if notes.iter().all(plain) => Left::Notes(notes),
                    Ok(_) => Left::Python,
                    Err(_) => Left::Raises,
                });
            }
        }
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
        let note = match with_answer(sid, note).await? {
            Answered::Note(note) => note,
            Answered::Raises => return Ok(Left::Raises),
            Answered::Python => return Ok(Left::Python),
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
        let id = note_id(n)?;
        let Some(key) = note_key(sid, "claim", &id)? else {
            return Ok(None);
        };
        if seen.insert(id) && !crate::storage::exists(&key).await? {
            any = true;
        }
    }
    Ok(Some((left, any)))
}

/// Whose the part is, as `after_run` reads it once a message is claimed.
enum Route {
    /// A route with no Opus path: the card.
    Card,
    /// The row is gone and the run is Opus's: the claims alone.
    Claims,
    /// Opus is asked, in the conversation of this row: Opus's by the row (`owns`), or by the run (`opus_run.owns`).
    Opus(Box<(Session, Owner)>),
    /// The owner is not read here as Python reads it.
    Python,
}

/// `after_run`'s `_opus_session`, `_session_row` and `opus_run.owns(payload)`, in its order of deciding.
async fn route(sid: &str, payload: &Value) -> Result<Route, String> {
    let part = uuid::Uuid::parse_str(sid).map_err(|e| e.to_string())?;
    let run_opus = run_owner_rs::port::owns(Some(payload.clone()))?;
    let Some(session) = card_view::session_of(part).await? else {
        return Ok(if run_opus { Route::Claims } else { Route::Card });
    };
    let owner = card_view::owner_of(&session, sid).await?;
    Ok(match owner.opus {
        Some(true) => Route::Opus(Box::new((session, owner))),
        // A RUN RECORDED AS OPUS'S IS OPUS'S: the part moved to a kept route after the run started
        Some(false) if run_opus => Route::Opus(Box::new((session, owner))),
        Some(false) => Route::Card,
        None => Route::Python,
    })
}

/// `contracts/workspace.CardKind`: the kinds a `card` push may carry (`emit_card` sends no other).
const CARD_KINDS: [&str; 9] = [
    "build", "step", "compare", "version", "study", "plot", "family", "plan", "picture",
];

/// `ws_registry.emit_card`'s shaping of a replaced card's push (`replaced_push`): Ok(Some(the card as the `Card`
/// model dumps it)), Ok(None) when the model refuses it (a kind it does not know: logged, not sent), Err where its
/// `ref` is one this side does not validate as pydantic does.
fn replaced_card(r: &Value) -> Result<Option<Value>, String> {
    let push = card_rules_rs::port::replaced_push(r.clone())?;
    let kind_ok = push
        .get("kind")
        .and_then(Value::as_str)
        .is_some_and(|k| CARD_KINDS.contains(&k));
    if !kind_ok {
        return Ok(None);
    }
    let ref_ok = match push.get("ref") {
        None | Some(Value::Null | Value::String(_)) => true,
        Some(Value::Number(n)) => n.is_i64(),
        Some(Value::Array(a)) => a
            .iter()
            .all(|x| x.as_number().is_some_and(serde_json::Number::is_i64)),
        Some(_) => false,
    };
    if !ref_ok || !push.get("title").is_some_and(Value::is_string) || !plain(&push) {
        return Err("a replaced card's ref is not validated here".into());
    }
    // (the model's field order; `pictures`, `round` and `builds` are left unset and so are not dumped)
    let mut card = serde_json::Map::new();
    for k in ["kind", "ref", "title", "rows", "more", "buttons", "state"] {
        card.insert(k.into(), push.get(k).cloned().unwrap_or(Value::Null));
    }
    Ok(Some(Value::Object(card)))
}

/// The studies and families `put_up` stops (`_waiting_studies`: every study of the part through the Study model, those
/// waiting for their Proceed), each with its `replaced` entry; Err where it is Python's: a study the model refuses (Python
/// then stops none), or one whose stop (`study_lead.retire`: closed and replaced, then the engine's `stop_study`) units/
/// study_engine.rs does not foresee as made here exactly.
async fn waiting_studies(sid: &str) -> Result<Vec<(String, Value)>, String> {
    use crate::units::study_engine as engine;
    let part = uuid::Uuid::parse_str(sid).map_err(|e| e.to_string())?;
    let mut conn = engine::pool()?.acquire().await.map_err(engine::col)?;
    let ids: Vec<String> = sqlx::query_scalar(
        "SELECT studies.id FROM studies WHERE studies.session_id = $1 ORDER BY studies.created_at, studies.id",
    )
    .bind(part)
    .fetch_all(&mut *conn)
    .await
    .map_err(|e| e.to_string())?;
    let mut out = Vec::new();
    for id in ids {
        let st = engine::study_row(&mut conn, &id, false)
            .await?
            .ok_or("a study went away")?;
        let rounds = engine::rounds_of(&mut conn, &id)
            .await?
            .ok_or("a study's rounds are not read here")?;
        let study = engine::study_dump(&st, &rounds)?;
        if study.get("status").and_then(Value::as_str) != Some("waiting_proceed") {
            continue;
        }
        let kind = if study.get("kind").and_then(Value::as_str) == Some("family") {
            "family"
        } else {
            "study"
        };
        let name = match study.get("name") {
            Some(v) if truthy(v) => v.clone(),
            _ => json!(""),
        };
        let meta = engine::read_lead(&id)
            .await
            .ok_or("a study's lead state is not read here")?;
        if !matches!(
            engine::foresee_stop(&mut conn, &st, &rounds, &engine::retired_meta(&meta)).await?,
            engine::Foreseen::Stop
        ) {
            return Err("a waiting study's stop is Python's".into());
        }
        let title = card_rules_rs::port::title(kind.into(), Some(name))?;
        out.push((id.clone(), json!({"kind": kind, "ref": id, "title": title})));
    }
    Ok(out)
}

/// `card_rule._same(row, kind, ref)`.
fn same(row: &Value, kind: &str, r#ref: &str) -> Result<bool, String> {
    if !truthy(row) {
        return Ok(false);
    }
    let said = match row.get("ref") {
        Some(v) if truthy(v) => py_str(v)?,
        _ => String::new(),
    };
    Ok(row.get("kind").and_then(Value::as_str) == Some(kind) && said == r#ref)
}

/// The older cards `put_up` would replace (`put_replaced`, then each study or family it stops), each as `emit_card`
/// would push it (None: not sent), and the studies it stops; Err where it is Python's: a study it stops that
/// `waiting_studies` leaves to Python, a card in front only Python reads, or a push this side does not shape exactly.
async fn replaced(
    sid: &str,
    job: &str,
    stopped: &[(String, Value)],
) -> Result<(Vec<Option<Value>>, Vec<String>), String> {
    // `json.loads(get_bytes(...))` of the card's record: one only Python's reader reads is Python's
    let key = artifact_keys_rs::port::engineer_chat_key(sid.to_owned(), "front_card.json".into())?;
    if let Ok(raw) = crate::storage::get_bytes(&key).await
        && stored_json::loads_for_ports(&raw).is_none()
        && !matches!(py_json::loads(&raw), py_json::Loaded::Invalid { .. })
    {
        return Err("the card in front is not read here".into());
    }
    let prev = super::front(sid).await?;
    let prev = (!prev.is_null()).then_some(prev);
    let replaced = card_rules_rs::port::put_replaced(prev, json!("change"), json!(job))?;
    let Value::Array(mut replaced) = replaced else {
        return Err("put_replaced gave no list".into());
    };
    for (id, entry) in stopped {
        let kind = entry
            .get("kind")
            .and_then(Value::as_str)
            .unwrap_or_default();
        let mut there = false;
        for r in &replaced {
            there |= same(r, kind, id)?;
        }
        if !there {
            replaced.push(entry.clone());
        }
    }
    let pushes: Vec<Option<Value>> = replaced
        .iter()
        .map(replaced_card)
        .collect::<Result<_, _>>()?;
    // the card_emitted hook's loose cards (`json.loads` of the bytes): a list only Python's reader reads is Python's
    if pushes.iter().any(Option::is_some) {
        let key =
            artifact_keys_rs::port::engineer_chat_key(sid.to_owned(), "extras/loose.json".into())?;
        if let Ok(raw) = crate::storage::get_bytes(&key).await {
            match stored_json::loads_for_ports(&raw) {
                Some(v) if plain(&v) => {}
                None if matches!(py_json::loads(&raw), py_json::Loaded::Invalid { .. }) => {}
                _ => return Err("the loose cards are not read here".into()),
            }
        }
    }
    Ok((pushes, stopped.iter().map(|(id, _)| id.clone()).collect()))
}

/// `ws_registry.emit_card(sid, card)` of a shaped card: the `card` push, then the `card_emitted` hook
/// (`chat_extras.keep_card`, as a process with the workspace's hooks loaded and no turn of this part running keeps it:
/// loose, anchored to the turn owed).
async fn emit_card(sid: &str, card: Value) {
    super::publish(sid, "card", json!({ "card": card.clone() })).await;
    let got = match chat_extras_view_rs::port::clean_card(card) {
        Ok(Value::Null) => return eprintln!("chat extras: not a card, not kept - session={sid}"),
        Ok(got) => stored_json::from_port(got),
        Err(e) => {
            return eprintln!("ws_registry: the card_emitted hook failed - session={sid}: {e}");
        }
    };
    let anchor = async {
        let owed = crate::units::engineer_state::owed(sid).await?;
        let text = |k: &str| match owed.get(k) {
            Some(v) if truthy(v) => py_str(v),
            _ => Ok(String::new()),
        };
        let status = text("status")?;
        Ok::<Value, String>(
            json!({"key": text("key")?, "running": status == "queued" || status == "thinking"}),
        )
    };
    let anchor = match anchor.await {
        Ok(a) => a,
        Err(e) => {
            return eprintln!("ws_registry: the card_emitted hook failed - session={sid}: {e}");
        }
    };
    let key =
        match artifact_keys_rs::port::engineer_chat_key(sid.to_owned(), "extras/loose.json".into())
        {
            Ok(k) => k,
            Err(e) => {
                return eprintln!("ws_registry: the card_emitted hook failed - session={sid}: {e}");
            }
        };
    let mut loose = match crate::storage::get_bytes(&key).await {
        Ok(raw) => match stored_json::loads_for_ports(&raw) {
            Some(Value::Array(items)) => items.into_iter().map(stored_json::from_port).collect(),
            _ => Vec::new(),
        },
        Err(_) => Vec::new(),
    };
    let now = std::time::SystemTime::now()
        .duration_since(std::time::UNIX_EPOCH)
        .map_or(0.0, |d| d.as_secs_f64());
    // (`round(time.time(), 3)`: the nearest of three decimals to the float itself)
    let at: f64 = format!("{now:.3}").parse().unwrap_or_default();
    loose.push(json!({"card": got, "anchor": anchor, "at": at}));
    let from = loose.len().saturating_sub(MAX_LOOSE);
    let body = stored_json::dumps(&Value::Array(loose.split_off(from)));
    if let Err(e) = crate::storage::put_bytes(&key, body.into_bytes(), "application/json").await {
        eprintln!("chat extras: a loose card was not kept - session={sid}: {e}");
    }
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
    match route(sid, &payload_of(pool, job_id).await?).await? {
        Route::Python => Ok(Plan::Python),
        Route::Claims => Ok(Plan::Claims(left)),
        Route::Opus(held) => {
            let (session, owner) = *held;
            // the turn reads only what opus_turn.rs reads, and the line kept when Opus cannot be asked finds a list
            if !send_back::turn_reads(&session, &owner, sid, true).await?
                || messages_of(pool, sid).await?.is_none()
            {
                return Ok(Plan::Python);
            }
            Ok(Plan::Opus(left))
        }
        Route::Card => {
            // the card as take_up will make it: the messages this run claims now or claimed before
            let mut ours = Vec::new();
            for n in &left {
                let id = note_id(n)?;
                let free = match note_key(sid, "claim", &id)? {
                    Some(key) => !crate::storage::exists(&key).await?,
                    None => false,
                };
                if free || claimed_by(sid, &id).await == job {
                    ours.push(n.clone());
                }
            }
            let card =
                followup_card_rs::port::card_of(json!(job), Value::Array(ours), json!(false))?;
            // its row as put_up makes it (put_row raises on a card it cannot read: Python's); only a card that changes
            // replaces an older one (`put_same` returns first)
            if card_row(sid, &card, 0.0, "c_000000000000").await?.is_ok()
                && match waiting_studies(sid).await {
                    Ok(stopped) => replaced(sid, &job, &stopped).await.is_err(),
                    Err(_) => true,
                }
            {
                return Ok(Plan::Python);
            }
            Ok(match messages_of(pool, sid).await? {
                None => Plan::Python,
                Some(()) => Plan::Card(left),
            })
        }
    }
}

/// Whether `keep` reads the conversation's messages as Python reads them: Some for a list (or none, or no row), None
/// otherwise.
async fn messages_of(pool: &sqlx::PgPool, sid: &str) -> Result<Option<()>, String> {
    let part = uuid::Uuid::parse_str(sid).map_err(|e| e.to_string())?;
    let raw: Option<Option<String>> = sqlx::query_scalar(
        "SELECT chat_sessions.messages::text FROM chat_sessions WHERE chat_sessions.id = $1",
    )
    .bind(part)
    .fetch_optional(pool)
    .await
    .map_err(|e| e.to_string())?;
    Ok(match raw.map(messages_in) {
        Some(None) => None,
        _ => Some(()),
    })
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
async fn put_up(sid: &str, job: &str, card: &Value) -> Result<(), String> {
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
    // (a waiting study whose stop became Python's since the plan - a race - is left waiting, logged: the card still
    // goes up, as Python's own card always does)
    let waiting = waiting_studies(sid).await.unwrap_or_else(|e| {
        eprintln!(
            "card rule: the part's waiting studies are not stopped here - session={sid}: {e}"
        );
        Vec::new()
    });
    let (older, stopped) = replaced(sid, job, &waiting).await?;
    // `_retire` of each waiting study or family, in the part's order (a failure is logged; the card still goes up)
    for id in &stopped {
        if let Err(e) = crate::units::study_engine::retire(id).await {
            eprintln!("card rule: study {id} was not stopped: {e}");
        }
    }
    let pushes = older.len();
    write_card(sid, &row).await;
    for card in older {
        match card {
            Some(card) => emit_card(sid, card).await,
            None => eprintln!(
                "ws_registry: a card push was not sent (not the contract's shape) - session={sid}"
            ),
        }
    }
    super::push_changed(sid).await;
    eprintln!(
        "card rule: card {} revision {} is change, in place of {} older card(s) - session={sid}",
        py_compat::to_str(&row["id"]),
        py_compat::to_str(&row["revision"]),
        pushes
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
    if !crate::storage::create_if_absent(&key, body.into_bytes(), "application/json").await? {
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
    status: &str,
    began: chrono::DateTime<chrono::Utc>,
) {
    let job = job_id.hyphenated().to_string();
    let (left, then) = match plan(pool, job_id, sid).await {
        Ok(Plan::Nothing) => return,
        Ok(Plan::Claims(left)) => (left, Then::Claims),
        Ok(Plan::Card(left)) => (left, Then::Card),
        Ok(Plan::Opus(left)) => (left, Then::Opus),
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
    match then {
        Then::Card => {}
        Then::Claims => {
            return eprintln!(
                "engineer followup: job {job}'s session row is gone and the run is Opus's - no kept card for its \
                 messages - session={sid}"
            );
        }
        Then::Opus => return ask_opus(pool, job_id, sid, owner_id, status, &mine, began).await,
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
        put_up(sid, &job, &card).await?;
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

/// What follows the claims (the plan's own branch).
enum Then {
    Claims,
    Card,
    Opus,
}

/// `_ask_opus(row, status)` and what follows it in `after_run`: the session row read again after the claims, still
/// Opus's by the row or by the run; the turn nobody typed asked (twice when it could not be queued) with the row's owner;
/// then the turn's key kept with the messages' ids (`_keep_asked`), or `OPUS_NOT_ASKED` kept in the chat as the run's
/// own owner's line. A raise in the ask (only a write made since the decision leads there: its reads were foreseen) ends
/// the follow-up there, logged, as Python's `try` ends it.
async fn ask_opus(
    pool: &sqlx::PgPool,
    job_id: uuid::Uuid,
    sid: &str,
    job_owner: &str,
    status: &str,
    mine: &[Value],
    began: chrono::DateTime<chrono::Utc>,
) {
    let job = job_id.hyphenated().to_string();
    let ids: Vec<String> = mine
        .iter()
        .map(|n| note_id(n).unwrap_or_default())
        .collect();
    let asked = async {
        let Route::Opus(held) = route(sid, &payload_of(pool, job_id).await?).await? else {
            return Err("the part changed hands since the cancel was decided".to_owned());
        };
        let (session, owner) = *held;
        // (read again after the claims: a record that became one only Python reads since the decision is not asked
        // about here, and no line is said in its place)
        if !send_back::turn_reads(&session, &owner, sid, true).await? {
            return Err("the turn's records changed since the cancel was decided".to_owned());
        }
        // `owner_id=str(row.owner_id)`: the conversation's owner, not the caller (only its owner is read by the ask)
        let part = uuid::Uuid::parse_str(sid).map_err(|e| e.to_string())?;
        let row_owner: Option<String> = sqlx::query_scalar(
            "SELECT chat_sessions.owner_id FROM chat_sessions WHERE chat_sessions.id = $1",
        )
        .bind(part)
        .fetch_optional(pool)
        .await
        .map_err(|e| e.to_string())?;
        let asker = crate::auth::Principal {
            owner_id: row_owner.ok_or("the session row went away")?,
            organization_id: String::new(),
        };
        let text = run_ended_rs::port::ended_text(json!(status))?;
        let mut key = String::new();
        for _ in 0..2 {
            key = opus_turn::ask_unasked(
                &asker,
                sid,
                &session,
                &owner,
                &text,
                run_ended_rs::port::RUN_ENDED_KIND,
            )
            .await?;
            if !key.is_empty() {
                break;
            }
        }
        Ok(key)
    };
    let key = match asked.await {
        Ok(key) => key,
        Err(e) => {
            return eprintln!(
                "engineer followup: the messages sent during job {job} were not taken up ({e})"
            );
        }
    };
    if !key.is_empty() {
        // `_keep_asked`: the turn and the messages it was asked about (the console waits for its reply)
        let kept = async {
            let at = midrun(sid, format!("asked/{job}.json"))?;
            let body = stored_json::dumps(&json!({"key": key, "notes": ids, "at": now()}));
            crate::storage::put_bytes(&at, body.into_bytes(), "application/json").await
        };
        if let Err(e) = kept.await {
            eprintln!(
                "engineer followup: the messages sent during job {job} were not taken up ({e})"
            );
        }
        return;
    }
    eprintln!(
        "engineer followup: Opus could not be asked about job {job}'s messages - session={sid}"
    );
    let line = run_ended_rs::port::OPUS_NOT_ASKED;
    let marks = json!({"followup_of": job, "followup": ids});
    if let Err(e) = keep(pool, sid, job_owner, line, marks, began).await {
        eprintln!("engineer followup: the messages sent during job {job} were not taken up ({e})");
    }
}

/// `time.time()`.
fn now() -> f64 {
    std::time::SystemTime::now()
        .duration_since(std::time::UNIX_EPOCH)
        .map_or(0.0, |d| d.as_secs_f64())
}
