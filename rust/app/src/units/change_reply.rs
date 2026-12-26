//! The reply to a change asked on a kept route's delivered mesh (agents/intake/change_reply.written), for the rebuilds
//! kept_change.rs answers: the facts change-told-rs makes (`ChangeFacts.as_dict`), the mesh they marked as it was
//! delivered (`run_context.for_chat(job_id, session_id)`: the job and its viewer payload read, run-block-rs `block_of`,
//! the place index's absence said, the end time, the session's runs log `chat_runs.json` read and kept with this run's
//! summary, run-block-rs `summary_of`), the brief (reply-note-rs `brief` with change-reply-rs `did_of`) and
//! `reply_writer.write` with change-reply-rs `own_check` beside the truth check: the note made whole (what the part
//! check settled, `one_story`, the app's facts about itself, the bodies' names), the chat writer asked through
//! rust/model-inference's `call_chat_model` ("ChatReply", job `chat-reply-<session>`, 25 s then 15 s), one correction
//! when a check names a false claim, the plain sentence when the model gives nothing.
//!
//! Python's, foreseen before the request is counted (`foresee`, reads only): the model layer not installed; a run whose
//! viewer payload holds a place index (`mesh_lookup.overview` and the wall figures: not ported); a viewer payload, runs
//! log or check record only Python's `json.loads` reads, or a run with two viewer payloads (`scalar_one_or_none`); a
//! model spec record (`parts_as_set` reads the user's model); a parts model or check whose bodies' names only Python reads;
//! words that want the part's views (`with_part_seen` / `part_views`: pictures and the vision look). Race-only: what
//! changes between that reading and the reads made while the reply is written is read then, as Python reads it.

use model_inference::router::RoundRequest;
use serde_json::{Map, Value, json};
use sqlx::Row;

use super::super::super::opus_turn::{Stored, stored};
use crate::storage::ReadError;
use crate::stored_json;
use crate::validation::py_json;

type R<T> = Result<T, String>;

const TIMEOUT_S: f64 = 25.0;
const RETRY_TIMEOUT_S: f64 = 15.0;
const MODEL_NAME: &str = "ChatReply";
/// `change_reply.written`'s stage words and `reply_writer.AFTER_RUN_NEXT`.
const STAGE: &str = "a finished mesh: they asked for a change on it";
const AFTER_RUN_NEXT: &str =
    "look at the result, ask about it, or ask for a change on the finished mesh";
/// `mesh_lookup.NO_INDEX`.
const NO_INDEX: &str = "this delivered mesh carries no place-by-place numbers (its run came before them, its index \
                        could not be built, or its kind is not indexed yet): only the whole-mesh figures are held - say \
                        so, and give the nearest figure held";
/// `viewer_payload.VIEWER_LOGICAL_KEY`.
const VIEWER: &str = "viewer_data";
/// `run_context.EARLIER_MAX`; the runs the log keeps.
const EARLIER_MAX: usize = 4;
const RUNS_KEPT: usize = 12;

fn pool() -> R<&'static sqlx::PgPool> {
    crate::db::pool().ok_or_else(|| "database settings unreadable".to_owned())
}

fn now() -> f64 {
    std::time::SystemTime::now()
        .duration_since(std::time::UNIX_EPOCH)
        .map_or(0.0, |d| d.as_secs_f64())
}

/// `geometry_check.check_object_key`.
fn check_key(sid: &str, name: &str) -> String {
    format!("sessions/{sid}/geometry_check/{name}")
}

/// `run_context._runs_key`.
fn runs_key(sid: &str) -> String {
    format!("sessions/{sid}/chat_runs.json")
}

/// A stored object as `json.loads` reads it: Ok(None) for none, a store failure or bytes it refuses; Err when only
/// Python reads them.
async fn loaded(key: &str) -> R<Option<Value>> {
    match crate::storage::read_object(key).await {
        Err(ReadError::NotFound | ReadError::Storage) => Ok(None),
        Ok(raw) => match stored_json::loads_for_ports(&raw) {
            Some(v) => Ok(Some(v)),
            None => match py_json::loads(&raw) {
                py_json::Loaded::Invalid { .. } => Ok(None),
                _ => Err(format!("{key}: a record only Python reads")),
            },
        },
    }
}

/// The delivered run as `run_context._read` reads it: the job's status, final result and last update (None when no
/// job), and its viewer payload's storage key (None when none was stored); Err for two viewer payloads.
struct Run {
    status: String,
    final_result: Value,
    updated: Option<chrono::DateTime<chrono::Utc>>,
    dates_out: bool,
    viewer_key: Option<String>,
}

async fn run_read(job_id: uuid::Uuid) -> R<Option<Run>> {
    let row = sqlx::query(&format!(
        "SELECT simulation_jobs.status::text AS status, simulation_jobs.final_result, simulation_jobs.updated_at, \
         {} AS dates_out FROM simulation_jobs WHERE simulation_jobs.id = $1",
        crate::units::trace_policy::job_dates_out()
    ))
    .bind(job_id)
    .fetch_optional(pool()?)
    .await
    .map_err(|e| e.to_string())?;
    let keys: Vec<String> = sqlx::query_scalar(
        "SELECT storage_key FROM artifacts WHERE artifacts.job_id = $1 AND artifacts.logical_key = $2 LIMIT 2",
    )
    .bind(job_id)
    .bind(VIEWER)
    .fetch_all(pool()?)
    .await
    .map_err(|e| e.to_string())?;
    if keys.len() > 1 {
        return Err("two viewer payloads".into());
    }
    let Some(r) = row else { return Ok(None) };
    let col = |e: sqlx::Error| e.to_string();
    Ok(Some(Run {
        status: r.try_get("status").map_err(col)?,
        final_result: r
            .try_get::<Option<Value>, _>("final_result")
            .map_err(col)?
            .unwrap_or_default(),
        updated: r.try_get("updated_at").map_err(col)?,
        dates_out: r.try_get("dates_out").map_err(col)?,
        viewer_key: keys.into_iter().next(),
    }))
}

/// `mesh_lookup.index_of(viewer) is not None`.
fn has_index(viewer: &Value) -> bool {
    let Some(v) = viewer.as_object() else {
        return false;
    };
    let surface = v.get("surface").and_then(Value::as_object);
    let got = surface
        .and_then(|s| s.get("place_index"))
        .filter(|g| !g.is_null());
    let got = got.or_else(|| v.get("place_index"));
    got.and_then(Value::as_object)
        .is_some_and(|g| g.get("faces").is_some_and(Value::is_object))
}

/// `part_seen.pick_views(check.get("snapshots"))` is not empty: a snapshot of a view looked at, with its object.
fn has_views(check: &Value) -> bool {
    const VIEWS: [&str; 5] = ["iso", "front", "side", "top", "overview"];
    let Some(snaps) = check
        .get("snapshots")
        .filter(|v| vocabulary_rs::port::truthy(v))
    else {
        return false;
    };
    let Some(snaps) = turn_rs::port::dicts::iterate(snaps) else {
        return false;
    };
    snaps.iter().filter_map(Value::as_object).any(|s| {
        s.get("object_key").is_some_and(vocabulary_rs::port::truthy)
            && VIEWS.contains(&py_compat::to_str(s.get("name").unwrap_or(&Value::Null)).as_str())
    })
}

/// What the reply is made from, read before counting: Ok(Err(why)) when it is Python's.
pub(super) async fn foresee(
    sid: &str,
    job_id: uuid::Uuid,
    words: &str,
) -> R<Result<(), &'static str>> {
    if !crate::models::ready() {
        return Ok(Err("the model layer not installed"));
    }
    // (a turn with no conversation is a first message, so it wants the part's views: `with_part_seen` looks at the
    // pictures and `part_views` sends them when the check holds any - Python's; with none both give nothing)
    let _ = words;
    if let Stored::Got(check) = stored(&check_key(sid, "scout.json")).await?
        && has_views(&check)
    {
        return Ok(Err(
            "a part with pictures (the look at them, the renders sent)",
        ));
    }
    if let Stored::Got(v) = stored(&check_key(sid, "model_spec.json")).await?
        && stored_json::dict(&v).is_some_and(|m| !m.is_empty())
    {
        return Ok(Err("a model spec record (the parts' treatments)"));
    }
    if names(sid).await?.is_none() {
        return Ok(Err("bodies' names only Python reads"));
    }
    let Ok(run) = run_read(job_id).await else {
        return Ok(Err("a run whose viewer payload is read twice"));
    };
    if let Some(run) = run {
        let viewer = match &run.viewer_key {
            None => Value::Null,
            Some(key) => match loaded(key).await {
                Err(_) => return Ok(Err("a viewer payload only Python reads")),
                Ok(Some(v)) if has_index(&v) => {
                    return Ok(Err("a viewer payload with a place index"));
                }
                Ok(v) => v.unwrap_or_default(),
            },
        };
        // (a value the block's port does not carry is no exception of Python's: Python builds the block)
        if let Err(e) = run_block_rs::port::block_of(run.status, run.final_result, viewer)
            && e.contains("is not read by this port")
        {
            return Ok(Err("a delivered run's record only Python reads"));
        }
    }
    if loaded(&runs_key(sid)).await.is_err() {
        return Ok(Err("a runs log only Python reads"));
    }
    Ok(Ok(()))
}

/// `reply_writer.part_names(sid)`: `names_of(model_spec._facts(sid) or {})` over the check and the parts model; any
/// failure is {}. None where only Python reads on.
async fn names(sid: &str) -> R<Option<Value>> {
    let check = match stored(&check_key(sid, "scout.json")).await? {
        Stored::Got(v) => Some(v),
        Stored::Missing | Stored::Failed => return Ok(Some(json!({}))),
    };
    let model = match stored(&check_key(sid, "parts/model.json")).await? {
        Stored::Got(v) => Some(v),
        Stored::Missing | Stored::Failed => None,
    };
    let only_python = |e: &str| e.contains("is not read by this port");
    let facts = match part_matches_notes_rs::port::parts_seen(check.clone()) {
        Ok(Some(seen)) => model_spec_facts_rs::port::facts_seen(seen, check, model).map(Some),
        Ok(None) => reply_reads_rs::port::proposal_facts(check),
        Err(e) => Err(e),
    };
    Ok(match facts {
        Ok(Some(f)) if vocabulary_rs::port::truthy(&f) => match reply_reads_rs::port::names_of(f) {
            Err(e) if only_python(&e) => None,
            got => Some(got.unwrap_or_else(|_| json!({}))),
        },
        Err(e) if only_python(&e) => None,
        _ => Some(json!({})),
    })
}

/// `run_context._log_runs(sid, job_id, summary)`: this run's summary kept in the session's log (once), the earlier runs
/// returned (oldest first, at most `EARLIER_MAX`, no ids); [] when the log was not kept.
async fn log_runs(sid: &str, job: &str, summary: &Value) -> Vec<Value> {
    let key = runs_key(sid);
    let log = loaded(&key)
        .await
        .ok()
        .flatten()
        .unwrap_or_else(|| json!({}));
    let Some(log) = log.as_object() else {
        eprintln!("run context: the runs log was not kept (AttributeError)");
        return Vec::new();
    };
    let runs = log.get("runs").cloned().unwrap_or_default();
    let runs = if vocabulary_rs::port::truthy(&runs) {
        runs
    } else {
        json!([])
    };
    let Ok(runs) = py_compat::iterate(&runs) else {
        eprintln!("run context: the runs log was not kept (TypeError)");
        return Vec::new();
    };
    let mut runs: Vec<Map<String, Value>> = runs
        .into_iter()
        .filter_map(|r| r.as_object().cloned())
        .collect();
    let mine = |r: &Map<String, Value>| r.get("job_id") == Some(&json!(job));
    let mut earlier: Vec<Map<String, Value>> = runs.iter().filter(|r| !mine(r)).cloned().collect();
    if !runs.iter().any(mine) {
        let mut row = Map::new();
        row.insert("job_id".into(), json!(job));
        row.extend(summary.as_object().cloned().unwrap_or_default());
        runs.push(row);
        let kept: Vec<Value> = runs[runs.len().saturating_sub(RUNS_KEPT)..]
            .iter()
            .cloned()
            .map(Value::Object)
            .collect();
        let body = stored_json::dumps(&stored_json::from_port(json!({"runs": kept})));
        if let Err(e) = crate::storage::upload_held(&key, body.as_bytes(), "application/json").await
        {
            eprintln!("run context: the runs log was not kept ({e})");
            return Vec::new();
        }
    }
    for r in &mut earlier {
        r.shift_remove("job_id");
    }
    earlier[earlier.len().saturating_sub(EARLIER_MAX)..]
        .iter()
        .cloned()
        .map(Value::Object)
        .collect()
}

/// `run_context.for_chat(job_id, session_id)`: the delivered run's block, {} when the job cannot be read.
async fn for_chat(job_id: uuid::Uuid, sid: &str) -> Value {
    let got: R<Value> = async {
        let Some(run) = run_read(job_id).await? else {
            return Ok(json!({}));
        };
        if run.dates_out {
            return Err("OverflowError: date value out of range".into());
        }
        let viewer = match &run.viewer_key {
            None => Value::Null,
            Some(key) => {
                let raw = crate::storage::get_bytes(key).await?;
                stored_json::loads_for_ports(&raw)
                    .ok_or("ValueError: the viewer payload is not JSON")?
            }
        };
        let block = run_block_rs::port::block_of(run.status, run.final_result, viewer.clone())?;
        let mut block = block.as_object().cloned().ok_or("the block is no dict")?;
        if has_index(&viewer) {
            return Err("a place index (not read here)".into());
        }
        block.insert("place_by_place".into(), json!({"not_held": NO_INDEX}));
        if let Some(t) = run.updated {
            block.insert(
                "ended_at".into(),
                json!(t.format("%Y-%m-%d %H:%M").to_string()),
            );
        }
        let summary = run_block_rs::port::summary_of(Value::Object(block.clone()))?;
        let earlier = log_runs(sid, &job_id.hyphenated().to_string(), &summary).await;
        if !earlier.is_empty() {
            block.insert("earlier_runs".into(), json!(earlier));
        }
        Ok(Value::Object(block))
    }
    .await;
    got.unwrap_or_else(|e| {
        eprintln!("run context: none for {job_id} ({e})");
        json!({})
    })
}

/// `reply_writer._ask_model`: the chat writer's words (stripped), Err when the call raises or answers with a failure.
async fn ask(messages: Vec<Value>, sid: &str, user: &str) -> Result<String, String> {
    let mut r = RoundRequest::new(messages);
    r.job_id = format!("chat-reply-{sid}");
    r.user_id = user.to_owned();
    r.name = Some(MODEL_NAME.to_owned());
    match model_inference::router::call_chat_model(r).await {
        Err(e) => Err(e.class.clone()),
        Ok(got) if !got.ok() => Err("RuntimeError".into()),
        Ok(got) => Ok(py_compat::strip(&got.assistant_text).to_owned()),
    }
}

/// `reply_writer.write(b, fallback=plain, where="change_request", session_id=sid, user_id=user, extra_check=...)` with
/// no conversation, for words that want no views and a part whose model sets no treatment. Err where Python's `write`
/// raises.
async fn write(b: Value, sid: &str, user: &str, plain: &str, told: &Value) -> R<String> {
    let mut b = b;
    if let Ok(Some(settled)) = reply_plan_rs::port::part_check_of(json!([]), None)
        && vocabulary_rs::port::truthy(&settled)
        && let Some(m) = b.as_object_mut()
    {
        let mut part = m
            .get("part")
            .and_then(Value::as_object)
            .cloned()
            .unwrap_or_default();
        part.insert("part_check".into(), settled);
        m.insert("part".into(), Value::Object(part));
    }
    let mut b = reply_plan_rs::port::one_story(b)?;
    let check = match stored(&check_key(sid, "scout.json")).await {
        Ok(Stored::Got(v)) => v,
        _ => Value::Null,
    };
    let about = reply_reads_rs::port::about_of(check, None, now())?;
    b.as_object_mut()
        .ok_or("TypeError: 'one_story' gave no dict")?
        .insert("about_this_app".into(), about);
    let names = names(sid).await?.unwrap_or_else(|| json!({}));
    let b = reply_note_rs::port::with_part_names(b, names)?;
    let mut msgs = reply_note_rs::port::messages_for(b.clone(), Some(json!([])), Some(Vec::new()))?;
    let miss = |raw: &str| -> R<String> {
        let got = reply_guard_rs::port::check(raw.to_owned(), b.clone(), Some(json!([])))?;
        Ok(if got.is_empty() {
            change_reply_rs::port::own_check(raw.to_owned(), told.clone()).unwrap_or_default()
        } else {
            got
        })
    };
    for (attempt, cap) in [(1, TIMEOUT_S), (2, RETRY_TIMEOUT_S)] {
        let asked = tokio::time::timeout(
            std::time::Duration::from_secs_f64(cap),
            ask(msgs.clone(), sid, user),
        )
        .await;
        let raw = match asked {
            Ok(Ok(raw)) => py_compat::strip(&raw).to_owned(),
            Ok(Err(why)) => {
                eprintln!("chat reply: no answer ({why}) - session={sid}");
                break;
            }
            Err(_) => {
                eprintln!("chat reply: no answer (TimeoutError) - session={sid}");
                break;
            }
        };
        let why = miss(&raw)?;
        if raw.is_empty() {
            continue;
        }
        if attempt == 2 && !reply_guard_rs::port::leaks(raw.clone())?.is_empty() {
            break;
        }
        if why.is_empty() || attempt == 2 {
            return Ok(raw);
        }
        msgs.push(json!({"role": "assistant", "content": raw}));
        msgs.push(json!({"role": "user", "content": format!(
            "One thing in that reply isn't true: {why}. Please write your reply again with that corrected."
        )}));
    }
    eprintln!("chat reply: FALLBACK TEXT USED (CHAT-llm1, change_request) - session={sid}");
    if reply_guard_rs::port::leaks(plain.to_owned())?.is_empty() {
        Ok(plain.to_owned())
    } else {
        reply_guard_rs::port::without_internal(plain.to_owned())
    }
}

/// `change_reply.written(facts, session_id=sid, user_id=user, job_id=job)["text"]`: `told` is `ChangeFacts.as_dict()`.
pub(super) async fn written(told: &Value, sid: &str, user: &str, job_id: uuid::Uuid) -> R<String> {
    let plain = py_compat::to_str(&told["plain_version_that_is_exactly_right"]);
    let delivered = for_chat(job_id, sid).await;
    let mut facts = told.as_object().cloned().ok_or("the facts are no dict")?;
    facts.shift_remove("message");
    facts.shift_remove("plain_version_that_is_exactly_right");
    if vocabulary_rs::port::truthy(&delivered) {
        facts.insert("the_mesh_they_marked".into(), delivered);
    }
    let message = &told["message"];
    let words = message
        .get("words")
        .and_then(Value::as_str)
        .unwrap_or_default()
        .to_owned();
    let b = reply_note_rs::port::brief(
        words,
        STAGE.to_owned(),
        Some(json!(change_reply_rs::port::did_of(told.clone())?)),
        Some(
            message
                .get("faces_picked")
                .cloned()
                .unwrap_or_else(|| json!([])),
        ),
        0,
        String::new(),
        None,
        None,
        Some(Value::Object(facts)),
        AFTER_RUN_NEXT.to_owned(),
        String::new(),
        plain.clone(),
    )?;
    write(b, sid, user, &plain, told).await
}
