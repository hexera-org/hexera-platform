//! `POST /api/v1/simulation/{job_id}/dispute` on a part no Opus path owns (the kept routes: a shell, shell + solid,
//! ECXML, a drawing, electronics; `_to_opus` answers None): `send_change` goes on to the older path, and Rust takes the
//! outcomes that start no new run:
//!
//! - `_finished_parent` for the older path (`failed_ok` off): a failed run goes on only when its viewer payload says the
//!   mesh reached the reviewer (`_viewer_data_or_empty`: `mesh_available` and `review`), else `NO_VALID_MESH`; a
//!   purged workspace with no kept seed is `DISPUTE_MESH_GONE` when the mesh is needed;
//! - the run's conversation gone (no session by the run, no `session_id` in its payload): `change_request.asks_change`
//!   over `user_dispute`'s marks (change-told-rs `asks_change_of`) picks the change or the second look (the "good
//!   enough" box is a second look); each refuses with `_finished_parent`'s 409, the change then with `UPLOAD_GONE`, and
//!   both with `_on_the_card`'s `CHAT_GONE` (no conversation to put the card in);
//! - the conversation kept, `mode` accept: the second look goes on the part's card (`_on_the_card(about=...)` ->
//!   `card_rule.put_up("change", ...)`: the card in front refreshed when it says this already, else a new card or the
//!   next revision, its `what` the operation's key, dispute-key-rs `operation_key`; the page told, `push_changed`),
//!   the reply is `ACCEPT_REPLY` with `ON_THE_CARD`, the request and its reply are kept in the conversation
//!   (`message.keep_change_request`, under the row lock, nothing when the row is another owner's or already ends with
//!   the same pair), and the answer carries the part's card (`_card_of`: `card_press.current` in the caller's own scope,
//!   card_view.rs `kept_current`);
//! - the conversation kept, a rebuild with or without marks: `asks_change` picks the change (`_change_request`:
//!   `_finished_parent` with no mesh needed, `UPLOAD_GONE` when the upload was purged) or the second look
//!   (`_second_look`: `DISPUTE_MESH_GONE` when the mesh is no longer kept); the marks are tied as `_change_facts` ties
//!   them (face_map.rs `tie`: the session's face map, `resolve_marks`; with none kept every mark is said not used); the
//!   facts are change-told-rs `marks_told` (`_facts_of`: each mark's ask by mark-asks-rs, `cannot_here`,
//!   `spot_whole_face`, the run's engine by `delivered_engine` over its final result; `ChangeFacts.as_dict`,
//!   `card_rows`, `said_in_chat`; the run's own payload, else `_rerun_base`'s purpose); a change or a second look goes
//!   on the card as the accept's does, titled "the delivered mesh" or "second look", joined to a waiting change card of
//!   the same run (`CR.joined_bodies`, its rows kept but the last run's, `what` the joined body's `finger`); a change
//!   whose marks tie nothing to the part (`KIND_ASK`) or ask only what this kind of mesh cannot make at a spot
//!   (`KIND_CANNOT`) puts no card up; the reply is `change_reply.written`'s model call (units/change_reply.rs); the
//!   turn is kept and the answer carries the card, the faces the marks tie and the marks on none.
//!
//! Python's, decided before anything is counted (`foresee`, reads only): a failed run whose viewer payload only Python
//! reads (two payload rows, bytes only its `json.loads` reads, a payload that is no dict); marks only Python ties
//! (face_map.rs `tie`: Mid_ patches, maps or checks only Python reads); marks on a run with no conversation that start
//! nothing (the reply with no conversation); a run whose payload names a session it does not find (the card would go up
//! under that name); a payload whose session id is spelled otherwise than the session's own; an intake whose patches
//! `list()` refuses (Python's 500); a run whose own payload is gone and whose `_rerun_base` reads an interpretation or an
//! upload `GeometrySourceRef` refuses; a card in front only Python's `json.loads` reads, or one whose `put_up` would
//! replace another card or stop a study; a waiting change card to join whose data, rows or joined marks only Python
//! reads (or past the marks' limit: its 422); what units/change_reply.rs leaves to Python (no model layer, a viewer
//! payload with a place index, a model spec record, words that want the part's views, records only Python reads); a
//! part whose card read (`sync_plan`) would put the plan's card up or take it back once the change card is in front;
//! messages that are no list. After counting, the same is decided again from fresh reads; when it differs nothing is
//! written, the count is given back and Python answers. Race-only: the conversation's row or the card changing between
//! that second reading and the writes (the card is written before the row is locked, as in Python); the reply's reads
//! made after the card went up.

use serde_json::{Map, Value, json};
use sqlx::Row;

#[path = "change_reply.rs"]
mod change_reply;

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
/// `api/v1/simulation.NO_VALID_MESH` (with `failure_cause.GO_AGAIN`).
const NO_VALID_MESH: &str = "This run produced no valid mesh to review. To go again, say so in this chat, with anything \
                             to change first; the new run starts when you press Proceed on its card.";
/// The largest viewer payload read here: a bigger one may be too big for Python's `json.loads` (its MemoryError is
/// the 503 `_viewer_data_or_empty` turns into `{}`), so it is Python's to read.
const VIEWER_READ_MAX: usize = 32 * 1024 * 1024;
/// `viewer_payload.VIEWER_LOGICAL_KEY`.
const VIEWER_LOGICAL_KEY: &str = "viewer_data";
/// `change_request.KIND_ASK` and `KIND_CANNOT`: nothing starts and no card goes up.
const KIND_ASK: &str = "ask";
const KIND_CANNOT: &str = "cannot";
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
/// `_on_the_card`'s card title words: a check of the same mesh, a change, a second look.
const CHECK_AGAIN: &str = "check the same mesh again";
const CHANGE_TITLE: &str = "the delivered mesh";
const SECOND_LOOK: &str = "second look";
/// `change_request.UPLOAD_GONE`.
const UPLOAD_GONE: &str = "The file this run was made from is no longer kept, so no new run can start from it: a \
                           change needs the file uploaded again.";
/// `change_request.KIND_REVIEW` and `KIND_CHANGE`.
const KIND_REVIEW: &str = "review";
const KIND_CHANGE: &str = "change";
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
    /// `body.mode` as sent (`body.model_dump(mode="json", exclude_none=True)` keeps it)
    pub(in crate::units) sent_mode: &'a str,
    /// `polcfg.DISPUTE_MAX_FLAGS`
    pub(in crate::units) max_flags: i64,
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
    /// `CARD.title("change", ...)`'s words, and `DisputeOut.kind`.
    title_rest: &'static str,
    kind: &'static str,
    /// A rebuild's facts (`ChangeFacts.as_dict()`), the change reply's model call written from them; None for the "good
    /// enough" box, whose reply is fixed.
    told: Option<Value>,
    /// Whether the card goes up (`_on_the_card`): not for a change that ties no mark to the part or asks only what
    /// this kind of mesh cannot make at a spot (`KIND_ASK`, `KIND_CANNOT`).
    put: bool,
    /// `DisputeOut.faces` and `marks_not_on_the_part`: the faces the marks tie (`{id, label}`) and the marks on none.
    faces: Value,
    untied: Value,
}

/// The run's columns `_finished_parent`, `_rerun_base` and `upload_gone` read.
struct Run {
    status: String,
    /// `parent.final_result` (`CR.delivered_engine` reads the engine that delivered it).
    final_result: Value,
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
         simulation_jobs.final_result, \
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
        final_result: r
            .try_get::<Option<Value>, _>("final_result")
            .map_err(col)?
            .unwrap_or_default(),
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

/// `_rerun_base(...)` raises nowhere here (its `user_notes` list() takes what the payload holds): a run whose own payload is whole does not read it; one whose payload is gone
/// reads no interpretation and an upload `GeometrySourceRef.from_row` takes.
async fn rerun_base_reads(run: &Run, payload: &Map<String, Value>) -> R<bool> {
    let truthy = |k: &str| payload.get(k).is_some_and(vocabulary_rs::port::truthy);
    if truthy("job_id") && truthy("owner_id") {
        return Ok(true);
    }
    // (`list(payload.get("user_notes") or [])` refuses a truthy number or `true`: Python's 500)
    if truthy("user_notes")
        && matches!(
            payload.get("user_notes"),
            Some(Value::Number(_) | Value::Bool(_))
        )
    {
        return Ok(false);
    }
    if run.interpretation {
        return Ok(false);
    }
    Ok(opus_turn::source_ok(
        &opus_turn::source_payload(run.source).await?,
    ))
}

/// `_viewer_data_or_empty(job_id)` as `_finished_parent` reads it for a failed run: whether the stored viewer payload
/// says the mesh reached the reviewer (`mesh_available` and `review`); `{}`, so false, when there is none, the store
/// fails or the bytes are not JSON (each an HTTPException the read turns into `{}`). Err(why) for what only Python reads:
/// two payload rows (`scalar_one_or_none` raises), bytes only Python's `json.loads` reads, a payload that is no dict
/// (`.get` raises: Python's 500).
async fn reviewed(job_id: uuid::Uuid) -> R<Result<bool, &'static str>> {
    let keys: Vec<(Option<String>, Option<i64>)> = sqlx::query_as(
        "SELECT artifacts.storage_key, artifacts.size_bytes::bigint FROM artifacts WHERE artifacts.job_id = $1 \
         AND artifacts.logical_key = $2 LIMIT 2",
    )
    .bind(job_id)
    .bind(VIEWER_LOGICAL_KEY)
    .fetch_all(pool()?)
    .await
    .map_err(|e| e.to_string())?;
    let key = match keys.as_slice() {
        [] => return Ok(Ok(false)),
        [(_, Some(size))] if usize::try_from(*size).is_ok_and(|n| n > VIEWER_READ_MAX) => {
            return Ok(Err("a viewer payload too big to read here"));
        }
        [(Some(key), _)] => key,
        // (`get_bytes(object_key=None)` raises: the store's failure, `{}`)
        [(None, _)] => return Ok(Ok(false)),
        _ => return Ok(Err("a run with two viewer payloads")),
    };
    let Ok(raw) = crate::storage::read_object(key).await else {
        return Ok(Ok(false));
    };
    if raw.len() > VIEWER_READ_MAX {
        return Ok(Err("a viewer payload too big to read here"));
    }
    let viewer = match stored_json::loads_for_ports(&raw) {
        Some(v) => v,
        None => match py_json::loads(&raw) {
            py_json::Loaded::Invalid { .. } => return Ok(Ok(false)),
            _ => return Ok(Err("a viewer payload only Python reads")),
        },
    };
    let Some(m) = stored_json::dict(&viewer) else {
        return Ok(Err("a viewer payload that is no dict"));
    };
    let truthy = |k: &str| m.get(k).is_some_and(vocabulary_rs::port::truthy);
    Ok(Ok(truthy("mesh_available") && truthy("review")))
}

/// `_finished_parent(needs_the_mesh=...)` past the status the caller read: Ok(None) when the run goes on, Ok(Some(why))
/// for its 409 - a failed run whose mesh never reached the reviewer (`NO_VALID_MESH`), a purged workspace with no kept
/// seed when the mesh is needed (`DISPUTE_MESH_GONE`); Err(why) when it is Python's.
async fn finished_parent(
    job_id: uuid::Uuid,
    run: &Run,
    needs_the_mesh: bool,
) -> R<Result<Option<&'static str>, &'static str>> {
    match run.status.as_str() {
        "succeeded" => {}
        "failed" => match reviewed(job_id).await? {
            Ok(true) => {}
            Ok(false) => return Ok(Ok(Some(NO_VALID_MESH))),
            Err(why) => return Ok(Err(why)),
        },
        _ => return Ok(Err("a run whose status moved")),
    }
    Ok(Ok(
        (needs_the_mesh && run.purged && !run.seed).then_some(DISPUTE_MESH_GONE)
    ))
}

/// `user_dispute["flags"]` as `send_change` builds them from the dumped marks: the point, the span when set, the patch
/// and note cut to 128 and 500, the normal, picked faces, button and size when set.
fn dispute_flags(flags: &[Value]) -> Vec<Value> {
    let truthy = vocabulary_rs::port::truthy;
    flags
        .iter()
        .map(|f| {
            let empty = Map::new();
            let m = f.as_object().unwrap_or(&empty);
            let given = |k: &str| m.get(k).filter(|v| truthy(v));
            let text = |k: &str| m.get(k).and_then(Value::as_str).unwrap_or_default();
            let mut out = Map::new();
            for k in ["x", "y", "z"] {
                out.insert(k.into(), m.get(k).cloned().unwrap_or_default());
            }
            if let Some(span) = given("span") {
                out.insert("span".into(), span.clone());
            }
            out.insert(
                "patch".into(),
                json!(text("patch").chars().take(128).collect::<String>()),
            );
            out.insert(
                "note".into(),
                json!(text("note").chars().take(500).collect::<String>()),
            );
            for k in ["normal", "faces", "ask", "size_mm"] {
                if let Some(v) = given(k) {
                    out.insert(k.into(), v.clone());
                }
            }
            Value::Object(out)
        })
        .collect()
}

/// `facts.faces` as `DisputeOut.faces`: `DisputeFace(id=str(f["id"]), label=str(f.get("label") or ""))`.
fn dispute_faces(faces: &Value) -> R<Value> {
    let mut out = Vec::new();
    for f in faces.as_array().into_iter().flatten() {
        let label = f.get("label").filter(|v| vocabulary_rs::port::truthy(v));
        out.push(json!({
            "id": turn_rs::port::py_str(f.get("id").unwrap_or(&Value::Null))?,
            "label": label.map_or(Ok(String::new()), turn_rs::port::py_str)?,
        }));
    }
    Ok(Value::Array(out))
}

/// The run of a part no Opus path owns whose conversation is gone (`_to_opus` found no session, and `_run_is_opus` is
/// false on its non-empty payload): what `send_change` answers, when Rust answers it (reads only). The second look (the
/// "good enough" box, or a rebuild `asks_change` reads as one) refuses with `_finished_parent`'s 409 or, as there is no
/// conversation to put the card in, `CHAT_GONE`; the change with `_finished_parent`'s, then `UPLOAD_GONE`, then
/// `CHAT_GONE` - unless its marks (tied to nothing: no session, no face map) ask only what this kind of mesh cannot
/// make at a spot, which puts no card up and writes the change reply (Python's).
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
    let user_flags = dispute_flags(asked.flags);
    let change = asked.mode != "accept"
        && change_told_rs::port::asks_change_of(json!(user_flags), json!(asked.comment))?;
    match finished_parent(job_id, &run, !change).await? {
        Err(why) => return Ok(Err(why)),
        Ok(Some(gone)) => return Ok(Ok(Kept::Refused(gone))),
        Ok(None) if change && run.upload_gone => return Ok(Ok(Kept::Refused(UPLOAD_GONE))),
        Ok(None) => {}
    }
    if !intake_reads(None, false, payload) {
        return Ok(Err("an intake whose patches list() refuses"));
    }
    if !rerun_base_reads(&run, payload).await? {
        return Ok(Err("a run whose rerun base only Python reads"));
    }
    if change && !asked.flags.is_empty() {
        let cut: String = asked.comment.chars().take(2000).collect();
        let marks = vec![json!([]); asked.flags.len()];
        let facts = change_told_rs::port::marks_told(
            json!(asked.flags),
            json!(cut),
            Value::Array(marks),
            json!(true),
            facts_payload(None, false, payload)?,
            run.times.0,
            run.times.1,
            run.times.2,
            Some(false),
            Some(run.final_result.clone()),
        )?;
        if facts["kind"] != json!(KIND_CHANGE) {
            return Ok(Err(
                "marks on a run with no conversation that start nothing",
            ));
        }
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
        // (a value the port does not carry is no exception of Python's: Python reads the card)
        Err(e) if e.contains("is not read by this port") => Err(e),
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
    let title = card_rules_rs::port::title("change".into(), Some(json!(card.title_rest)))?;
    let mark = card_rules_rs::port::finger_of(json!([
        "change",
        card.data["of_job"],
        title,
        card.rows,
        card.what
    ]))?;
    Ok((title, mark))
}

/// `_on_the_card`'s join: the card in front is a waiting change card on this run.
fn joins(prev: &Value, job: &str) -> bool {
    prev.get("state").and_then(Value::as_str) == Some("waiting")
        && prev.get("kind").and_then(Value::as_str) == Some("change")
        && prev
            .get("ref")
            .is_some_and(|r| vocabulary_rs::port::truthy(r) && py_compat::to_str(r) == job)
}

/// `[r for r in prev.get("rows") or [] if r[0] != "Last run"]`; None where Python's `r[0]` raises or reads otherwise.
fn seen_rows(rows: &Value) -> Option<Vec<Value>> {
    let rows = match rows {
        Value::Array(r) => r.clone(),
        v if !vocabulary_rs::port::truthy(v) => Vec::new(),
        _ => return None,
    };
    rows.into_iter()
        .map(|r| match r.as_array().and_then(|a| a.first()) {
            Some(Value::String(head)) => Some((head != "Last run").then_some(r)),
            _ => None,
        })
        .collect::<Option<Vec<_>>>()
        .map(|kept| kept.into_iter().flatten().collect())
}

/// `_parent_intake(session, payload)` raises nowhere: its `list(of("intake_patches", []))` refuses a truthy value that
/// is no iterable (a number, `true`; Python's 500). `session` the session by the run, read only when `by_job`.
fn intake_reads(session: Option<&Session>, by_job: bool, payload: &Map<String, Value>) -> bool {
    let got = match (payload.get("intake_patches"), session) {
        (Some(v), _) => v.clone(),
        (None, Some(session)) if by_job => session.fields["intake_patches"].clone(),
        _ => Value::Null,
    };
    !(vocabulary_rs::port::truthy(&got) && matches!(got, Value::Number(_) | Value::Bool(_)))
}

/// The payload `_change_facts` reads: the run's own when whole, else `_rerun_base`'s, of which the facts read only the
/// purpose (`_parent_intake`: the payload's, else the session's by the run) - no engine and no `mesh_as`.
fn facts_payload(
    session: Option<&Session>,
    by_job: bool,
    payload: &Map<String, Value>,
) -> R<Value> {
    let truthy = |k: &str| payload.get(k).is_some_and(vocabulary_rs::port::truthy);
    if truthy("job_id") && truthy("owner_id") {
        return Ok(Value::Object(payload.clone()));
    }
    let got = match (payload.get("purpose"), session) {
        (Some(v), _) => v.clone(),
        (None, Some(session)) if by_job => session.fields["purpose"].clone(),
        _ => Value::Null,
    };
    let purpose = if vocabulary_rs::port::truthy(&got) {
        turn_rs::port::py_str(&got)?
    } else {
        String::new()
    };
    Ok(json!({"purpose": purpose}))
}

/// `_change_facts` of a rebuild (change-told-rs `marks_told`): the marks as `_change_facts` ties them (`tied`, none
/// without marks), the change's comment as `[:2000]` cuts it, the second look's as sent, the facts' payload
/// (`facts_payload`) and the run's times and final result.
fn rebuild_facts(
    payload: Value,
    asked: &Asked<'_>,
    tied: Option<&super::super::face_map::Tied>,
    cut: &str,
    review: bool,
    run: &Run,
) -> R<Value> {
    let comment = if review { asked.comment } else { cut };
    let (marks, lost) = tied.map_or((Vec::new(), false), |t| (t.per_mark.clone(), t.lost));
    change_told_rs::port::marks_told(
        json!(asked.flags),
        json!(comment),
        Value::Array(marks),
        json!(lost),
        payload,
        run.times.0,
        run.times.1,
        run.times.2,
        Some(review),
        Some(run.final_result.clone()),
    )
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
    // a rebuild: `asks_change` (over `user_dispute`'s marks) picks the change (`_change_request`) or the second look
    // (`_second_look`)
    let rebuild = asked.mode != "accept";
    let user_flags = dispute_flags(asked.flags);
    let review =
        rebuild && !change_told_rs::port::asks_change_of(json!(user_flags), json!(asked.comment))?;
    let Some(session) = card_view::session_of(sid).await? else {
        return Ok(Err("a session read otherwise"));
    };
    // (`get_by_job_id` / `get_for_owner` load the session with its upload: a date they cannot hold is Python's 500)
    let dates_out: bool = sqlx::query_scalar(&format!(
        "SELECT ({} OR {} OR {}) FROM chat_sessions WHERE chat_sessions.id = $1",
        crate::units::trace_policy::date_out("chat_sessions.created_at"),
        crate::units::trace_policy::date_out("chat_sessions.updated_at"),
        crate::units::trace_policy::source_dates_out("chat_sessions")
    ))
    .bind(sid)
    .fetch_optional(pool()?)
    .await
    .map_err(|e| e.to_string())?
    .unwrap_or(false);
    if dates_out {
        return Ok(Err("a session's date the ORM cannot hold"));
    }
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
    // (`_finished_parent`: the change needs no mesh, only its upload - `CR.upload_gone`)
    match finished_parent(job_id, &run, !rebuild || review).await? {
        Err(why) => return Ok(Err(why)),
        Ok(Some(gone)) => return Ok(Ok(Kept::Refused(gone))),
        Ok(None) if rebuild && !review && run.upload_gone => {
            return Ok(Ok(Kept::Refused(UPLOAD_GONE)));
        }
        Ok(None) => {}
    }
    if !intake_reads(Some(&session), by_job, payload) {
        return Ok(Err("an intake whose patches list() refuses"));
    }
    if !rerun_base_reads(&run, payload).await? {
        return Ok(Err("a run whose rerun base only Python reads"));
    }
    // `_change_facts`' tie of the marks to the upload's faces (`face_pick.current` of the session, `resolve_marks`)
    let tied = if rebuild && !asked.flags.is_empty() {
        let Some(tied) = super::super::face_map::tie(&sid_text, asked.flags).await? else {
            return Ok(Err("marks only Python ties"));
        };
        Some(tied)
    } else {
        None
    };
    // the request's identity: `user_dispute`, the comment as `[:2000]` cuts it
    let job_text = job_id.hyphenated().to_string();
    let cut: String = asked.comment.chars().take(2000).collect();
    let user_dispute = json!({
        "of_job_id": job_text,
        "mode": asked.mode,
        "comment": cut,
        "flags": user_flags,
    });
    let what =
        dispute_key_rs::port::operation_key(p.owner_id.clone(), json!(job_text), user_dispute)?;
    // `body.model_dump(mode="json", exclude_none=True)`
    let mut sent = json!({"flags": asked.flags, "comment": asked.comment, "mode": asked.sent_mode});
    let mut card = Card {
        sid,
        rows: card_rules_rs::port::put_rows(Some(json!([["Check", ACCEPT_ABOUT]])))?,
        what,
        data: Value::Null,
        prev: None,
        same: false,
        owned,
        said: py_compat::strip(asked.comment).to_owned(),
        minutes: send_back_rs::port::last_run_minutes(run.times.0, run.times.1, run.times.2)?,
        title_rest: CHECK_AGAIN,
        kind: KIND_REVIEW,
        told: None,
        put: true,
        faces: json!([]),
        untied: json!([]),
    };
    let Ok(prev) = front(&sid_text).await else {
        return Ok(Err("a card in front only Python reads"));
    };
    card.prev = prev;
    if rebuild {
        let facts = rebuild_facts(
            facts_payload(Some(&session), by_job, payload)?,
            asked,
            tied.as_ref(),
            &cut,
            review,
            &run,
        )?;
        let Some(told) = facts.get("told").filter(|t| t.is_object()).cloned() else {
            return Ok(Err("facts read otherwise"));
        };
        let kind = match facts["kind"].as_str() {
            Some(KIND_REVIEW) => KIND_REVIEW,
            Some(KIND_CHANGE) => KIND_CHANGE,
            Some(KIND_ASK) => KIND_ASK,
            Some(KIND_CANNOT) => KIND_CANNOT,
            _ => return Ok(Err("facts of another kind")),
        };
        // (`if facts.kind == CR.KIND_CHANGE: _on_the_card(...)`: a change that starts nothing puts no card up)
        card.put = matches!(kind, KIND_REVIEW | KIND_CHANGE);
        card.faces = dispute_faces(&facts["faces"])?;
        card.untied = facts["untied"].clone();
        let words = told["message"]["words"]
            .as_str()
            .unwrap_or_default()
            .to_owned();
        if let Err(why) = change_reply::foresee(&sid_text, job_id, &words).await? {
            return Ok(Err(why));
        }
        let mut rows = facts["rows"].clone();
        if let Some(prev) = card
            .prev
            .as_ref()
            .filter(|c| card.put && joins(c, &job_text))
        {
            // A SECOND CHANGE SENT BEFORE PROCEED JOINS THE FIRST: one card, both on it
            let held = match prev.get("data") {
                Some(Value::Object(d)) => Value::Object(d.clone()),
                Some(d) if vocabulary_rs::port::truthy(d) => {
                    return Ok(Err("a card's data of another shape"));
                }
                _ => json!({}),
            };
            let Ok(joined) = change_told_rs::port::joined_bodies_of(held, sent.clone()) else {
                return Ok(Err("a card's body only Python joins"));
            };
            sent = joined;
            let Some(seen) = prev.get("rows").map(seen_rows).unwrap_or(Some(Vec::new())) else {
                return Ok(Err("a card's rows of another shape"));
            };
            let new: Vec<Value> = rows.as_array().cloned().unwrap_or_default();
            let mut all = seen.clone();
            all.extend(new.into_iter().filter(|r| !seen.contains(r)));
            rows = Value::Array(all);
            let n = sent["flags"].as_array().map_or(0, Vec::len);
            if i64::try_from(n).unwrap_or(i64::MAX) > asked.max_flags {
                return Ok(Err("a joined card past the marks' limit (its 422)"));
            }
            card.what = py_compat::to_str(&card_rules_rs::port::finger_of(json!([sent]))?);
        }
        card.rows = card_rules_rs::port::put_rows(Some(rows))?;
        card.said = py_compat::to_str(&facts["said"]);
        card.minutes = facts["last_run_minutes"].as_i64();
        card.title_rest = if review { SECOND_LOOK } else { CHANGE_TITLE };
        card.kind = kind;
        card.told = Some(told);
    }
    card.data = json!({"of_job": job_text, "body": sent});
    let (title, mark) = marked_card(&card)?;
    card.same =
        card_rules_rs::port::put_same(card.prev.clone(), mark.clone(), None)? == json!(true);
    let left = if !card.put {
        // (no card goes up: the card read after is the one in front now)
        card.prev.clone().unwrap_or_default()
    } else if card.same {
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

/// The second look or the change on the card, after counting, with `card` as decided again from fresh reads: the card
/// put up, the reply (fixed for the "good enough" box, else the change reply's model call), the turn kept, the answer
/// (`DisputeOut`).
pub(in crate::units) async fn on_the_card(
    p: &Principal,
    job_id: uuid::Uuid,
    flags: usize,
    card: &Card,
) -> R<Value> {
    if card.put {
        put_up(card).await?;
    }
    let sid = card.sid.hyphenated().to_string();
    let reply = match &card.told {
        None => format!("{ACCEPT_REPLY} {ON_THE_CARD}."),
        Some(told) => change_reply::written(told, &sid, &p.owner_id, job_id).await?,
    };
    keep(p, card, &reply).await;
    let live = card_of(card).await;
    Ok(json!({
        "job_id": null,
        "dispute_of": job_id.hyphenated().to_string(),
        "flags": flags,
        "kind": card.kind,
        "reply": reply,
        "faces": card.faces,
        "marks_not_on_the_part": card.untied,
        "session_id": card.sid.hyphenated().to_string(),
        "last_run_minutes": card.minutes,
        "card": live,
        "engineer_reply": null,
    }))
}
