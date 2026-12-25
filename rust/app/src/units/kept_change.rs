//! `POST /api/v1/simulation/{job_id}/dispute` on a part no Opus path owns (the kept routes: a shell, shell + solid,
//! ECXML, a drawing, electronics; `_to_opus` answers None): `send_change` goes on to the older path, and Rust takes the
//! outcomes that need no model call and no new run:
//!
//! - the run's conversation gone (no session by the run, no `session_id` in its payload): `_second_look` (the "good
//!   enough" box, `mode` accept, or a rebuild that would end the same either way) refuses with `_finished_parent`'s
//!   409 (`DISPUTE_MESH_GONE`: a workspace purged with no kept seed) or `_on_the_card`'s 409 (`CHAT_GONE`: no
//!   conversation to put the card in); a rebuild whose change path (`_change_request`: `UPLOAD_GONE` first) and
//!   second-look path (`DISPUTE_MESH_GONE` first) would end the same - neither the upload nor the mesh gone - is the
//!   same `CHAT_GONE` whichever `asks_change` picks;
//! - the conversation kept, `mode` accept: the second look goes on the part's card (`_on_the_card(about=...)` ->
//!   `card_rule.put_up("change", ...)`: the card in front refreshed when it says this already, else a new card or the
//!   next revision, its `what` the operation's key, dispute-key-rs `operation_key`; the page told, `push_changed`),
//!   the reply is `ACCEPT_REPLY` with `ON_THE_CARD`, the request and its reply are kept in the conversation
//!   (`message.keep_change_request`, under the row lock, nothing when the row is another owner's or already ends with
//!   the same pair), and the answer carries the part's card (`_card_of`: `card_press.current` in the caller's own scope,
//!   card_view.rs `kept_current`).
//!
//! Python's, decided before anything is counted (`foresee`, reads only): a failed run (`_finished_parent` reads the
//! viewer for a reviewed mesh); a rebuild with marks, or with the conversation kept (`asks_change` picks the change or
//! the second look; both ask the change reply's model, `change_reply.written`); a rebuild with no conversation whose two
//! paths would answer differently; a run whose payload names a session it does not find (the card would go up under
//! that name); a payload whose session id is spelled otherwise than the session's own; a run whose own payload is gone
//! and whose `_rerun_base` reads an interpretation or an upload `GeometrySourceRef` refuses; a card in front only
//! Python's `json.loads` reads, or one whose `put_up` would replace another card or stop a study; a part whose card read
//! (`sync_plan`) would put the plan's card up or take it back once the change card is in front; messages that are no
//! list. After counting, the same is decided again from fresh reads; when it differs nothing is written, the count is
//! given back and Python answers. Race-only: the conversation's row or the card changing between that second reading
//! and the writes (the card is written before the row is locked, as in Python).

use serde_json::{Map, Value, json};
use sqlx::Row;

use super::super::super::card_view::{self, Session};
use super::super::opus_turn;
use crate::auth::Principal;
use crate::stored_json;
use crate::validation::py_json;

type R<T> = Result<T, String>;

/// `application/job_service.DISPUTE_MESH_GONE` (with `failure_cause.GO_AGAIN`).
const DISPUTE_MESH_GONE: &str = "That mesh cannot be looked at again: it is no longer kept, so there is nothing to \
                                 check. To go again, say so in this chat, with anything to change first; the new run \
                                 starts when you press Proceed on its card.";
/// `api/v1/simulation.CHAT_GONE`.
const CHAT_GONE: &str = "This run's conversation is no longer kept, so the change can't be started from here. \
                         A new run of this part starts from a new upload.";
/// `change_request.ACCEPT_REPLY`.
const ACCEPT_REPLY: &str = "On Proceed the same mesh is checked again against what you said is good enough for your \
                            study, and the result says what the check finds. Nothing is rebuilt.";
/// `change_request.ON_THE_CARD`.
const ON_THE_CARD: &str = "It's on the card: press Proceed to start it";
/// `_second_look`'s `about` for the "good enough" box.
const ACCEPT_ABOUT: &str = "the same mesh again, against what you said is good enough";
/// `_on_the_card`'s card title words for a check of the same mesh.
const CHECK_AGAIN: &str = "check the same mesh again";
/// `change_request.KIND_REVIEW`.
const KIND_REVIEW: &str = "review";
/// `review_seed.SEED_LOGICAL_KEY`.
const SEED_LOGICAL_KEY: &str = "review_seed";
/// How far on the card read after the writes is foreseen (a starting card's window closing meanwhile).
const CARD_AHEAD_S: f64 = 5.0;

fn pool() -> R<&'static sqlx::PgPool> {
    crate::db::pool().ok_or_else(|| "database settings unreadable".to_owned())
}

fn now() -> f64 {
    std::time::SystemTime::now()
        .duration_since(std::time::UNIX_EPOCH)
        .map_or(0.0, |d| d.as_secs_f64())
}

/// The request as the outcomes here read it.
pub(in crate::units) struct Asked<'a> {
    /// `[f.model_dump(exclude_none=True) for f in body.flags]`
    pub(in crate::units) flags: &'a [Value],
    pub(in crate::units) comment: &'a str,
    /// `body.mode if body.mode in ("rebuild", "accept") else "rebuild"` (accept is the body's own `mode`, as sent)
    pub(in crate::units) mode: &'a str,
}

/// What the older path does with the request, when Rust answers it.
pub(in crate::units) enum Kept {
    /// A 409 with this detail, nothing written.
    Refused(&'static str),
    /// The second look of the "good enough" box on the part's card (`Card`).
    OnTheCard(Box<Card>),
}

/// The second look put on the card: everything the writes need, read before counting and again after.
#[derive(PartialEq)]
pub(in crate::units) struct Card {
    sid: uuid::Uuid,
    /// `CARD.put_up(...)`'s arguments past the session: its rows, `what` and `data`.
    rows: Value,
    what: String,
    data: Value,
    /// The card in front as `put_up` reads it, and whether it says this already (`put_same`).
    prev: Option<Value>,
    same: bool,
    /// `keep_change_request` writes (the row the caller's own) and the card is read (`_card_of`).
    owned: bool,
    /// The person's side as the conversation keeps it (`CR.said_in_chat`).
    said: String,
    minutes: Option<i64>,
}

/// The run's columns `_finished_parent`, `_rerun_base` and `upload_gone` read.
struct Run {
    status: String,
    purged: bool,
    seed: bool,
    upload_gone: bool,
    source: Option<uuid::Uuid>,
    interpretation: bool,
    times: (Option<i64>, Option<i64>, Option<i64>),
}

async fn run_of(job_id: uuid::Uuid) -> R<Option<Run>> {
    let row = sqlx::query(
        "SELECT simulation_jobs.status::text AS status, simulation_jobs.workspace_purged, \
         simulation_jobs.geometry_source_id, simulation_jobs.geometry_interpretation_id IS NOT NULL AS interpreted, \
         simulation_jobs.created_at, simulation_jobs.started_at, simulation_jobs.ended_at, \
         EXISTS (SELECT 1 FROM artifacts WHERE artifacts.job_id = simulation_jobs.id AND artifacts.logical_key = $2) \
         AS seed, \
         EXISTS (SELECT 1 FROM geometry_sources WHERE geometry_sources.id = simulation_jobs.geometry_source_id \
         AND geometry_sources.purged_at IS NOT NULL) AS upload_gone \
         FROM simulation_jobs WHERE simulation_jobs.id = $1",
    )
    .bind(job_id)
    .bind(SEED_LOGICAL_KEY)
    .fetch_optional(pool()?)
    .await
    .map_err(|e| e.to_string())?;
    let Some(r) = row else { return Ok(None) };
    let col = |e: sqlx::Error| e.to_string();
    let at = |name: &str| -> R<Option<i64>> {
        let t: Option<chrono::DateTime<chrono::Utc>> = r.try_get(name).map_err(col)?;
        Ok(t.map(|t| t.timestamp_micros()))
    };
    Ok(Some(Run {
        status: r.try_get("status").map_err(col)?,
        purged: r
            .try_get::<Option<bool>, _>("workspace_purged")
            .map_err(col)?
            .unwrap_or(false),
        seed: r.try_get("seed").map_err(col)?,
        upload_gone: r.try_get("upload_gone").map_err(col)?,
        source: r.try_get("geometry_source_id").map_err(col)?,
        interpretation: r.try_get("interpreted").map_err(col)?,
        times: (at("created_at")?, at("started_at")?, at("ended_at")?),
    }))
}

/// `_rerun_base(...)` raises nowhere here: a run whose own payload is whole does not read it; one whose payload is gone
/// reads no interpretation and an upload `GeometrySourceRef.from_row` takes.
async fn rerun_base_reads(run: &Run, payload: &Map<String, Value>) -> R<bool> {
    let truthy = |k: &str| payload.get(k).is_some_and(vocabulary_rs::port::truthy);
    if truthy("job_id") && truthy("owner_id") {
        return Ok(true);
    }
    if run.interpretation {
        return Ok(false);
    }
    Ok(opus_turn::source_ok(
        &opus_turn::source_payload(run.source).await?,
    ))
}

/// `_finished_parent(needs_the_mesh=...)` past the status the caller read: a failed run is Python's (Err), a purged
/// workspace with no kept seed is `DISPUTE_MESH_GONE` when the mesh is needed.
fn finished_parent(run: &Run, needs_the_mesh: bool) -> Result<Option<&'static str>, &'static str> {
    if run.status != "succeeded" {
        return Err("a failed run (its viewer is read for a reviewed mesh)");
    }
    Ok((needs_the_mesh && run.purged && !run.seed).then_some(DISPUTE_MESH_GONE))
}

/// The run of a part no Opus path owns whose conversation is gone (`_to_opus` found no session, and `_run_is_opus` is
/// false on its non-empty payload): what `send_change` answers, when Rust answers it (reads only).
pub(in crate::units) async fn without_conversation(
    job_id: uuid::Uuid,
    payload: &Map<String, Value>,
    asked: &Asked<'_>,
) -> R<Result<Kept, &'static str>> {
    let Some(run) = run_of(job_id).await? else {
        return Ok(Err("the run went away"));
    };
    // `_parent_intake(None, payload).session_id`: a session the payload names but `_to_opus` did not find is still the
    // card's name (Python puts it up there)
    if payload
        .get("session_id")
        .is_some_and(vocabulary_rs::port::truthy)
    {
        return Ok(Err("a payload naming a session it does not find"));
    }
    if !asked.flags.is_empty() {
        return Ok(Err("marks on a run with no conversation"));
    }
    // the second look refuses with the mesh gone first; the change (a rebuild `asks_change` reads as one) with the
    // upload gone first: a rebuild is answered here only when both end the same
    let refused = match (asked.mode, finished_parent(&run, true)) {
        (_, Err(why)) => return Ok(Err(why)),
        ("accept", Ok(gone)) => gone,
        (_, Ok(gone)) if gone.is_some() || run.upload_gone => {
            return Ok(Err(
                "a rebuild whose change and second look answer differently",
            ));
        }
        (_, Ok(_)) => None,
    };
    if let Some(gone) = refused {
        return Ok(Ok(Kept::Refused(gone)));
    }
    if !rerun_base_reads(&run, payload).await? {
        return Ok(Err("a run whose rerun base only Python reads"));
    }
    Ok(Ok(Kept::Refused(CHAT_GONE)))
}

/// The card's record as `CardRule.front` reads it (none when there is none or it cannot be read); Err when it is one
/// only Python's `json.loads` reads.
async fn front(sid: &str) -> R<Option<Value>> {
    let key = artifact_keys_rs::port::engineer_chat_key(sid.to_owned(), "front_card.json".into())?;
    let raw = crate::storage::get_bytes(&key).await.ok();
    if let Some(raw) = &raw
        && stored_json::loads_for_ports(raw).is_none()
        && !matches!(py_json::loads(raw), py_json::Loaded::Invalid { .. })
    {
        return Err("the card in front is not read here".into());
    }
    let raw = raw
        .and_then(|raw| stored_json::loads_for_ports(&raw))
        .filter(|v| stored_json::dict(v).is_some());
    let got = card_rules_rs::port::as_front(json!(sid), raw)?;
    if got.is_null() {
        return Ok(None);
    }
    match card_older_rs::port::card(got) {
        Ok(card) => Ok(card.filter(|c| !c.is_null())),
        Err(e) => {
            eprintln!("card rule: the kept card was not read - session={sid}: {e}");
            Ok(None)
        }
    }
}

/// The session's `user_notes` column as the driver's `json.loads` reads it (null when none).
async fn user_notes_of(sid: uuid::Uuid) -> R<Value> {
    let raw: Option<Option<String>> =
        sqlx::query_scalar("SELECT user_notes::text FROM chat_sessions WHERE id = $1")
            .bind(sid)
            .fetch_optional(pool()?)
            .await
            .map_err(|e| e.to_string())?;
    match raw.flatten() {
        None => Ok(Value::Null),
        Some(raw) => stored_json::loads_for_ports(raw.as_bytes())
            .ok_or_else(|| "user_notes: not JSON as stored".into()),
    }
}

/// `card_press.current` on this part once `front` is the card in front (`_row`: `sync_plan` over the approval, that
/// card, the notes and the clock, now and `CARD_AHEAD_S` on): Ok(true) when it writes nothing (card_view.rs
/// `kept_reads_only`, read against the card the writes leave in front rather than the one there now).
async fn card_reads_only(session: &Session, sid: uuid::Uuid, front: &Value) -> R<bool> {
    let sid_text = sid.hyphenated().to_string();
    let sid_text = sid_text.as_str();
    card_view::records_read(sid_text).await?;
    let gate = &session.fields["intake_gate"];
    let a = if !vocabulary_rs::port::truthy(gate) {
        json!({})
    } else if let Some(m) = stored_json::dict(gate) {
        m.get("approval")
            .filter(|v| vocabulary_rs::port::truthy(v))
            .cloned()
            .unwrap_or_else(|| json!({}))
    } else {
        // (a gate that is no dict raises in `sync_plan`, whose `except` writes nothing)
        return Ok(true);
    };
    let notes = user_notes_of(sid).await?;
    let at = now();
    for when in [at, at + CARD_AHEAD_S] {
        let Ok(step) = card_view_rs::port::plan_step(
            a.clone(),
            Some(front.clone()),
            notes.clone(),
            json!(when),
        ) else {
            continue;
        };
        let first = step
            .get("$tuple")
            .and_then(|t| t.get(0))
            .and_then(Value::as_str)
            .unwrap_or_default();
        if !first.is_empty() {
            return Ok(false);
        }
    }
    Ok(true)
}

/// Whether the part has any study (`put_up`'s `_waiting_studies` reads them all, and may stop one).
async fn any_study(sid: uuid::Uuid) -> R<bool> {
    sqlx::query_scalar("SELECT EXISTS (SELECT 1 FROM studies WHERE studies.session_id = $1)")
        .bind(sid)
        .fetch_one(pool()?)
        .await
        .map_err(|e| e.to_string())
}

/// The conversation's messages as `keep_change_request` reads them: a list (or none) of plain values; None otherwise.
fn messages_in(raw: Option<String>) -> Option<Vec<Value>> {
    match raw.map(|r| stored_json::loads(r.as_bytes())) {
        None | Some(Some(Value::Null)) => Some(Vec::new()),
        Some(Some(Value::Array(m))) if m.iter().all(plain) => Some(m),
        _ => None,
    }
}

/// A value of plain JSON, read the same by both sides (cancel_followup.rs `plain`).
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

/// `put_up`'s new card or next revision for a card in front `prev` that does not say this already (`id` and `now` as
/// given).
fn row_for(card: &Card, title: &Value, mark: &Value, at: f64, id: &str) -> R<Value> {
    card_rules_rs::port::put_row(
        card.prev.clone(),
        json!("change"),
        card.data["of_job"].clone(),
        title.clone(),
        card.rows.clone(),
        mark.clone(),
        Some(json!("")),
        Some(card.data.clone()),
        Some(Value::Null),
        Some(Value::Null),
        Some(json!(card.what)),
        json!(at),
        json!(id),
        Some(Value::Null),
    )
}

/// `CARD.title("change", "check the same mesh again")`, `put_rows(rows)` and `finger(kind, ref, title, rows, what)`.
fn marked_card(card: &Card) -> R<(Value, Value)> {
    let title = card_rules_rs::port::title("change".into(), Some(json!(CHECK_AGAIN)))?;
    let mark = card_rules_rs::port::finger_of(json!([
        "change",
        card.data["of_job"],
        title,
        card.rows,
        card.what
    ]))?;
    Ok((title, mark))
}

/// The conversation kept on a part no Opus path owns (`_to_opus` answered None for session `sid`, found by the run
/// when `by_job`, else by the payload's `session_id`): what `send_change` answers, when Rust answers it (reads only).
pub(in crate::units) async fn with_conversation(
    p: &Principal,
    job_id: uuid::Uuid,
    sid: uuid::Uuid,
    by_job: bool,
    payload: &Map<String, Value>,
    asked: &Asked<'_>,
) -> R<Result<Kept, &'static str>> {
    let sid_text = sid.hyphenated().to_string();
    // `_parent_intake(...).session_id`: the session by the run, else the payload's own spelling of it
    if !by_job && payload.get("session_id") != Some(&json!(sid_text)) {
        return Ok(Err("a payload session id spelled otherwise"));
    }
    // `_to_opus`' second condition: a run recorded as Opus's on a session that reads kept is Opus's
    if !payload.is_empty() {
        let p = Value::Object(payload.clone());
        if !matches!(run_owner_rs::port::owns(Some(p)), Ok(false)) {
            return Ok(Err("a run of Opus's on a session that reads kept"));
        }
    }
    if asked.mode != "accept" {
        return Ok(Err(
            "a rebuild on a kept route (the change reply's model call)",
        ));
    }
    let Some(session) = card_view::session_of(sid).await? else {
        return Ok(Err("a session read otherwise"));
    };
    let owner: Option<String> =
        sqlx::query_scalar("SELECT owner_id FROM chat_sessions WHERE id = $1")
            .bind(sid)
            .fetch_optional(pool()?)
            .await
            .map_err(|e| e.to_string())?;
    let owned = owner.as_deref() == Some(p.owner_id.as_str());
    let owner = card_view::owner_of(&session, &sid_text).await?;
    if owner.opus != Some(false) {
        return Ok(Err("a part whose owner is not read as data"));
    }
    // (the run read after whose part it is: `_to_opus` decided that before the older path reads the run)
    let Some(run) = run_of(job_id).await? else {
        return Ok(Err("the run went away"));
    };
    match finished_parent(&run, true) {
        Err(why) => return Ok(Err(why)),
        Ok(Some(gone)) => return Ok(Ok(Kept::Refused(gone))),
        Ok(None) => {}
    }
    if !rerun_base_reads(&run, payload).await? {
        return Ok(Err("a run whose rerun base only Python reads"));
    }
    // the request's identity: `user_dispute` with no marks, the comment as `[:2000]` cuts it
    let job_text = job_id.hyphenated().to_string();
    let user_dispute = json!({
        "of_job_id": job_text,
        "mode": asked.mode,
        "comment": asked.comment.chars().take(2000).collect::<String>(),
        "flags": [],
    });
    let what =
        dispute_key_rs::port::operation_key(p.owner_id.clone(), json!(job_text), user_dispute)?;
    // `body.model_dump(mode="json", exclude_none=True)`: an accept carries no marks
    let sent = json!({"flags": [], "comment": asked.comment, "mode": asked.mode});
    let mut card = Card {
        sid,
        rows: card_rules_rs::port::put_rows(Some(json!([["Check", ACCEPT_ABOUT]])))?,
        what,
        data: json!({"of_job": job_text, "body": sent}),
        prev: None,
        same: false,
        owned,
        said: py_compat::strip(asked.comment).to_owned(),
        minutes: send_back_rs::port::last_run_minutes(run.times.0, run.times.1, run.times.2)?,
    };
    let Ok(prev) = front(&sid_text).await else {
        return Ok(Err("a card in front only Python reads"));
    };
    card.prev = prev;
    let (title, mark) = marked_card(&card)?;
    card.same =
        card_rules_rs::port::put_same(card.prev.clone(), mark.clone(), None)? == json!(true);
    let left = if card.same {
        match card_rules_rs::port::put_refresh(
            card.prev.clone().unwrap_or_default(),
            None,
            Some(card.data.clone()),
        )? {
            Value::Null => card.prev.clone().unwrap_or_default(),
            again => again,
        }
    } else {
        let replaced =
            card_rules_rs::port::put_replaced(card.prev.clone(), json!("change"), json!(job_text))?;
        if replaced.as_array().is_none_or(|r| !r.is_empty()) {
            return Ok(Err("a card that replaces another"));
        }
        if any_study(sid).await? {
            return Ok(Err("a part with a study the card may stop"));
        }
        row_for(&card, &title, &mark, now(), "c_000000000000")?
    };
    if owned {
        let raw: Option<Option<String>> =
            sqlx::query_scalar("SELECT messages::text FROM chat_sessions WHERE id = $1")
                .bind(sid)
                .fetch_optional(pool()?)
                .await
                .map_err(|e| e.to_string())?;
        if messages_in(raw.flatten()).is_none() {
            return Ok(Err("messages that are no list"));
        }
        if !card_reads_only(&session, sid, &left).await? {
            return Ok(Err("a card read that would write"));
        }
    }
    Ok(Ok(Kept::OnTheCard(Box::new(card))))
}

/// `card_rule.put_up` of the second look's card (as `foresee` read it): the refreshed card when it says this already,
/// else the new card or revision; then the page told.
async fn put_up(card: &Card) -> R<()> {
    let sid = card.sid.hyphenated().to_string();
    let key = artifact_keys_rs::port::engineer_chat_key(sid.clone(), "front_card.json".into())?;
    let write = |row: Value| {
        let key = key.clone();
        let sid = sid.clone();
        async move {
            let body = stored_json::dumps(&stored_json::from_port(row));
            let kept = crate::storage::put_bytes(&key, body.into_bytes(), "application/json").await;
            if let Err(e) = &kept {
                eprintln!("card rule: front_card.json was not kept - session={sid}: {e}");
            }
        }
    };
    let (title, mark) = marked_card(card)?;
    if card.same {
        let again = card_rules_rs::port::put_refresh(
            card.prev.clone().unwrap_or_default(),
            None,
            Some(card.data.clone()),
        )?;
        if !again.is_null() {
            write(again).await;
        }
        return Ok(());
    }
    let id = format!("c_{}", &uuid::Uuid::new_v4().simple().to_string()[..12]);
    let row = row_for(card, &title, &mark, now(), &id)?;
    write(row.clone()).await;
    card_view::push_changed(&sid).await;
    eprintln!(
        "card rule: card {} revision {} is change, in place of nothing - session={sid}",
        py_compat::to_str(&row["id"]),
        py_compat::to_str(&row["revision"]),
    );
    Ok(())
}

/// `message.keep_change_request(sid, owner, said=said, reply=reply, job_id="")`: under the session's row lock, the
/// person's side and the reply appended as their turns; nothing when the row is gone, another owner's, or already ends
/// with the same pair. A failure is logged, never answered (`_keep_in_chat`).
async fn keep(p: &Principal, card: &Card, reply: &str) {
    let got: R<()> = async {
        let reply = py_compat::strip(reply);
        let mut tx = pool()?.begin().await.map_err(|e| e.to_string())?;
        let row: Option<(String, Option<String>)> = sqlx::query_as(
            "SELECT chat_sessions.owner_id, chat_sessions.messages::text FROM chat_sessions \
             WHERE chat_sessions.id = $1 FOR UPDATE",
        )
        .bind(card.sid)
        .fetch_optional(&mut *tx)
        .await
        .map_err(|e| e.to_string())?;
        let Some((_, raw)) = row.filter(|(owner, _)| *owner == p.owner_id) else {
            return tx.commit().await.map_err(|e| e.to_string());
        };
        let mut messages = messages_in(raw).ok_or("the conversation's messages are not a list as read here")?;
        let turn = |m: &Value| m.as_object().map(|m| (m.get("role").cloned(), m.get("content").cloned()));
        let last: Vec<_> = messages[messages.len().saturating_sub(2)..].iter().filter_map(turn).collect();
        let pair = [
            (Some(json!("user")), Some(json!(card.said))),
            (Some(json!("assistant")), Some(json!(reply))),
        ];
        if !card.said.is_empty() && last == pair {
            return tx.commit().await.map_err(|e| e.to_string());
        }
        if !card.said.is_empty() {
            messages.push(json!({"role": "user", "content": card.said}));
        }
        let shown = engine_text_rs::port::without_tool_names(reply.to_owned())?;
        messages.push(json!({"role": "assistant", "content": shown}));
        sqlx::query("UPDATE chat_sessions SET messages = $2::jsonb, updated_at = now() WHERE chat_sessions.id = $1")
            .bind(card.sid)
            .bind(stored_json::dumps(&Value::Array(messages)))
            .execute(&mut *tx)
            .await
            .map_err(|e| e.to_string())?;
        tx.commit().await.map_err(|e| e.to_string())
    }
    .await;
    if let Err(e) = got {
        eprintln!(
            "change request: could not keep the turn in session {}'s chat: {e}",
            card.sid
        );
    }
}

/// `_card_of`: the part's live card after the writes, in the caller's own scope (none on another owner's session), null
/// when it cannot be read (logged, as Python logs it).
async fn card_of(card: &Card) -> Value {
    if !card.owned {
        return Value::Null;
    }
    let sid = card.sid.hyphenated().to_string();
    let got: R<Value> = async {
        let Some(held) = card_view::session_of(card.sid).await? else {
            return Ok(Value::Null);
        };
        let owner = card_view::owner_of(&held, &sid).await?;
        card_view::kept_current(&held, &sid, &owner).await
    }
    .await;
    got.unwrap_or_else(|e| {
        eprintln!("change request: the card was not read - session={sid}: {e}");
        Value::Null
    })
}

/// The second look on the card, after counting, with `card` as decided again from fresh reads: the card put up, the
/// turn kept, the answer (`DisputeOut`).
pub(in crate::units) async fn on_the_card(
    p: &Principal,
    job_id: uuid::Uuid,
    flags: usize,
    card: &Card,
) -> R<Value> {
    put_up(card).await?;
    let reply = format!("{ACCEPT_REPLY} {ON_THE_CARD}.");
    keep(p, card, &reply).await;
    let live = card_of(card).await;
    Ok(json!({
        "job_id": null,
        "dispute_of": job_id.hyphenated().to_string(),
        "flags": flags,
        "kind": KIND_REVIEW,
        "reply": reply,
        "faces": [],
        "marks_not_on_the_part": [],
        "session_id": card.sid.hyphenated().to_string(),
        "last_run_minutes": card.minutes,
        "card": live,
        "engineer_reply": null,
    }))
}
