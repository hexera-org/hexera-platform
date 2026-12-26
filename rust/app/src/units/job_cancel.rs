//! `POST /api/v1/simulation/{job_id}/cancel` for a job still going (`application/job_cancel.py` `cancel_job`), in
//! the same transaction and lock order as Python:
//!
//! - under the row lock: the worker's eviction (the execution fence's mirror revoked in Redis, the token cleared), the
//!   terminal transition, the review park closed, the `cancelled` record (`cancel-record-rs`) and its outbox row;
//! - after the commit: the Celery revoke (`celery_app.control.revoke`, a pidbox broadcast with no reply), the outbox
//!   delivery (`outbox_publisher.deliver_own_terminal_event`: the closing line on the job's event stream), then the
//!   engineer's follow-up and the workspace's `job_end` hooks.
//!
//! Rust takes a job of no part (`cancel_record.part_of` is ""), for which `engineer_followup.after_run` returns before it
//! writes and `ws_registry.job_ended` before any hook, and a job of a part whose follow-up and hooks it does exactly
//! (`job_end.rs`: leftover messages none to claim, or claimed and put on the card of a route with no Opus path, or
//! claimed and Opus asked about them through opus_turn.rs - cancel_followup.rs -, a workspace folder and a viewer payload
//! it reads as Python reads them, a check list of dicts or one Python cannot read).
//! Any other job is Python's, as is a process whose launcher or event settings Python would not start with. That is
//! decided at the peek, before anything is counted, and again under the row lock before anything is written; a job
//! that changed in between goes to Python with its count given back.

use std::time::{Duration, SystemTime, UNIX_EPOCH};

use axum::body::Bytes;
use axum::extract::Request;
use axum::http::StatusCode;
use axum::http::request::Parts;
use axum::response::Response;
use base64::Engine as _;
use chrono::{DateTime, Utc};
use serde_json::{Value, json};
use sha2::{Digest, Sha256};
use sqlx::{Postgres, Row, Transaction};

use crate::auth::{self, Credential, Principal};
use crate::python_api::{self, int_env, optional_env};
use crate::stored_json;

/// The follow-up and the `job_end` hooks of a job of a part.
#[path = "job_end.rs"]
pub(in crate::units) mod job_end;

/// What became of the request: answered here, or handed back (nothing counted, nothing written) for Python.
pub(super) enum Ran {
    Answered(Response),
    Python(Parts, Bytes),
}

/// The job as `JobRepository.lock_for_owner` locks it: the columns the cancel reads.
struct Locked {
    id: uuid::Uuid,
    owner_id: String,
    status: String,
    cancel_reason: Option<String>,
    dispatch_payload: Value,
    current_attempt: Option<i32>,
    execution_generation: i32,
}

/// `job_state.TERMINAL_STATES`.
fn terminal(status: &str) -> bool {
    matches!(status, "succeeded" | "failed" | "cancelled")
}

fn col(e: sqlx::Error) -> String {
    e.to_string()
}

/// `datetime.now(UTC)`, as Python's clock gives it (microseconds).
fn now_utc() -> DateTime<Utc> {
    let now = Utc::now();
    now - chrono::TimeDelta::nanoseconds(i64::from(now.timestamp_subsec_nanos() % 1000))
}

/// `datetime.isoformat()` of an aware UTC time: the fraction only when there are microseconds.
fn isoformat(t: DateTime<Utc>) -> String {
    if t.timestamp_subsec_micros() == 0 {
        t.format("%Y-%m-%dT%H:%M:%S+00:00").to_string()
    } else {
        t.format("%Y-%m-%dT%H:%M:%S%.6f+00:00").to_string()
    }
}

/// The settings Python's process composes at its start, as the cancel reads them: the pipeline launcher
/// (`PIPELINE_BACKEND`: celery or deferred, anything else stops Python from starting) and the event log's TTL.
fn settings() -> Option<(bool, i64)> {
    let celery = match optional_env("PIPELINE_BACKEND", "celery").as_str() {
        "celery" => true,
        "deferred" => false,
        _ => return None,
    };
    Some((celery, int_env("EVENT_LOG_TTL_SECONDS", "86400").ok()?))
}

/// `CancelIn.reason` of a body `cancel_read::body_ok` let through ("" for no body or no reason).
fn reason_of(body: &[u8]) -> String {
    serde_json::from_slice::<Value>(body)
        .ok()
        .and_then(|b| b.get("reason").and_then(Value::as_str).map(str::to_owned))
        .unwrap_or_default()
}

/// `lock_for_owner`: the owner's row within their tenant, `SELECT ... FOR UPDATE`.
async fn lock(
    tx: &mut Transaction<'_, Postgres>,
    p: &Principal,
    job_id: uuid::Uuid,
) -> Result<Option<Locked>, String> {
    let (where_, arg) = super::super::scope("simulation_jobs", p);
    let row = sqlx::query(&format!(
        "SELECT simulation_jobs.id, simulation_jobs.owner_id, simulation_jobs.status::text AS status, \
         simulation_jobs.cancel_reason, simulation_jobs.dispatch_payload::text AS dispatch_payload, \
         simulation_jobs.current_attempt, simulation_jobs.execution_generation \
         FROM simulation_jobs WHERE simulation_jobs.id = $2::uuid AND simulation_jobs.owner_id = $3 AND {where_} \
         FOR UPDATE"
    ))
    .bind(arg)
    .bind(job_id)
    .bind(&p.owner_id)
    .fetch_optional(&mut **tx)
    .await
    .map_err(col)?;
    let Some(r) = row else { return Ok(None) };
    let payload: Option<String> = r.try_get("dispatch_payload").map_err(col)?;
    let dispatch_payload = match payload {
        None => Value::Null,
        Some(text) => stored_json::loads_for_ports(text.as_bytes())
            .ok_or("a dispatch payload json cannot read")?,
    };
    Ok(Some(Locked {
        id: r.try_get("id").map_err(col)?,
        owner_id: r.try_get("owner_id").map_err(col)?,
        status: r.try_get("status").map_err(col)?,
        cancel_reason: r.try_get("cancel_reason").map_err(col)?,
        dispatch_payload,
        current_attempt: r.try_get("current_attempt").map_err(col)?,
        execution_generation: r.try_get("execution_generation").map_err(col)?,
    }))
}

/// The cancel of a job the peek found still going (`payload`: its dispatch payload as the peek read it, `None` for
/// SQL NULL). Python's order is kept: counted, the credential resolved, then the row locked. `Ran::Python` hands the
/// request back with nothing counted (or the count given back) and nothing written.
pub(super) async fn running(
    job_id: uuid::Uuid,
    payload: Option<String>,
    parts: Parts,
    bytes: Bytes,
) -> Ran {
    // decided before counting: a job of a part (its follow-up and hooks) is Python's, as is a process Python would
    // not compose (no database settings, a launcher it does not know, an event TTL it cannot read)
    let (Some(pool), Some((celery, ttl))) = (crate::db::pool(), settings()) else {
        return Ran::Python(parts, bytes);
    };
    match part_of(&payload_value(payload.as_deref())) {
        Some(part) if part.is_empty() => {}
        Some(part) if matches!(job_end::decide(pool, job_id, &part).await, Ok(true)) => {}
        _ => return Ran::Python(parts, bytes),
    }
    let reason = reason_of(&bytes);
    let req = Request::from_parts(parts, axum::body::Body::empty());
    // the buckets counted, and a clone of them for a count given back (exactly the keys `enforce` incremented)
    let counted = crate::rate_limit::plan(&req);
    let to_give_back = counted.clone();
    let (parts, _) = req.into_parts();
    if let Some(limited) = crate::rate_limit::enforce(counted).await {
        return Ran::Answered(limited);
    }
    // the credential as Python's dependencies resolve it, after counting: the lock is scoped by this one (a key's
    // plan count kept, to give back with the transport's on a hand-over)
    let (p, plan_count) = match auth::resolve_counted(&parts.headers).await {
        (Credential::Resolved(p), plan_count) => (p, plan_count),
        (Credential::Refused(res), _) => return Ran::Answered(res),
        (Credential::Proxy, _) => {
            return Ran::Answered(python_api::server_error(
                "job_cancel",
                "unexpected credential",
            ));
        }
    };
    // the lock: a row that changed since the peek into a job of a part (a dispatch landing in between) goes to
    // Python with its count given back, before anything is written
    let locked = match pool.begin().await {
        Ok(mut tx) => lock(&mut tx, &p, job_id).await.map(|row| (tx, row)),
        Err(e) => Err(e.to_string()),
    };
    let (tx, row) = match locked {
        Ok(got) => got,
        Err(_) => return given_back(to_give_back, plan_count, parts, bytes).await,
    };
    if let Some(r) = &row
        && !terminal(&r.status)
    {
        let ours = match part_of(&r.dispatch_payload) {
            Some(part) if part.is_empty() => true,
            Some(part) => matches!(job_end::decide(pool, job_id, &part).await, Ok(true)),
            None => false,
        };
        if !ours {
            drop(tx);
            return given_back(to_give_back, plan_count, parts, bytes).await;
        }
    }
    let answer = match row {
        // a job that vanished or finished since the peek: answered as the lock reads it
        None => {
            drop(tx);
            python_api::json_dumps(StatusCode::NOT_FOUND, &json!({ "detail": "Job not found" }))
        }
        Some(r) if r.status == "cancelled" => {
            drop(tx);
            python_api::json(
                StatusCode::OK,
                &json!({
                    "job_id": job_id.hyphenated().to_string(),
                    "status": r.status,
                    "cancel_reason": r.cancel_reason,
                    "already_cancelled": true,
                }),
            )
        }
        Some(r) if terminal(&r.status) => {
            drop(tx);
            python_api::json_dumps(
                StatusCode::CONFLICT,
                &json!({ "detail": format!("This job has already {}; there is nothing to cancel", r.status) }),
            )
        }
        Some(r) => match cancel(tx, r, &reason, celery, ttl, pool).await {
            Ok(kept) => python_api::json(
                StatusCode::OK,
                &json!({
                    "job_id": job_id.hyphenated().to_string(),
                    "status": "cancelled",
                    "cancel_reason": kept,
                    "already_cancelled": false,
                }),
            ),
            Err(e) => python_api::server_error("job_cancel", e),
        },
    };
    Ran::Answered(answer)
}

/// The request handed to Python after it was counted here: the counts given back first, the transport's and a key's
/// plan window (Python counts it again).
async fn given_back(
    counted: Option<crate::rate_limit::Plan>,
    plan_count: auth::PlanCount,
    parts: Parts,
    bytes: Bytes,
) -> Ran {
    auth::give_back(counted, plan_count).await;
    Ran::Python(parts, bytes)
}

/// A dispatch payload as the ports read it (SQL NULL and JSON null alike are None).
fn payload_value(text: Option<&str>) -> Value {
    text.and_then(|t| stored_json::loads_for_ports(t.as_bytes()))
        .unwrap_or(Value::Null)
}

/// `cancel_record.part_of`: the part the job belongs to ("" for none; None where the port refuses the payload).
fn part_of(payload: &Value) -> Option<String> {
    cancel_record_rs::port::part_of(payload.clone()).ok()
}

/// The cancel's one transaction and what follows its commit; the reason kept (`reason or None`). Err where Python
/// raises (nothing committed then: a dropped transaction rolls back).
async fn cancel(
    mut tx: Transaction<'_, Postgres>,
    r: Locked,
    reason: &str,
    celery: bool,
    ttl: i64,
    pool: &sqlx::PgPool,
) -> Result<Option<String>, String> {
    let reason = cancel_record_rs::port::kept_reason(Some(reason.to_owned()))?;
    let row_id = r.id;
    // (the part this job belongs to, read now: the row is not read again after the commit)
    let part_id = part_of(&r.dispatch_payload).unwrap_or_default();
    // 1. EVICT THE WORKER (LeaseRepository.evict_owner): the mirror its token authorises revoked, best-effort, then the
    //    token cleared (the ORM's flush: the columns changed, and `updated_at` by its onupdate). `_locked_job` reads the
    //    row again under the lock (FOR NO KEY UPDATE, populate_existing): the holder is the one it reads.
    let held_by: Option<(i32, Option<uuid::Uuid>)> = sqlx::query_as(
        "SELECT simulation_jobs.execution_generation, simulation_jobs.active_worker_token FROM simulation_jobs \
         WHERE simulation_jobs.id = $1 FOR NO KEY UPDATE",
    )
    .bind(row_id)
    .fetch_optional(&mut *tx)
    .await
    .map_err(col)?;
    let evicted = matches!(held_by, Some((_, Some(_))));
    if let Some((generation, Some(token))) = held_by {
        let held = row_id.hyphenated().to_string();
        let value = fence_fingerprint(&held, generation, &token.hyphenated().to_string());
        if let Err(e) = revoke_fence(&held, &value).await {
            eprintln!(
                "could not revoke the execution fence for job {held} on cancel - the mirror expires on its own and the row \
                 no longer authorises it ({e})"
            );
        }
        sqlx::query(
            "UPDATE simulation_jobs SET active_worker_token = NULL, lease_expires_at = $2, updated_at = now() \
             WHERE simulation_jobs.id = $1",
        )
        .bind(row_id)
        .bind(now_utc())
        .execute(&mut *tx)
        .await
        .map_err(col)?;
    }
    let was_parked = r.status == "pending_review";
    // 2. THE TERMINAL CAS, through the transition table (every status not terminal is a legal source)
    let now = now_utc();
    let applied = sqlx::query(
        "UPDATE simulation_jobs SET status = 'cancelled'::jobstatus, updated_at = $2, ended_at = $2 \
         WHERE simulation_jobs.id = $1 AND simulation_jobs.status IN ('pending', 'queued', 'running', 'pending_review')",
    )
    .bind(row_id)
    .bind(now)
    .execute(&mut *tx)
    .await
    .map_err(col)?
    .rows_affected();
    if applied != 1 {
        return Err(format!("cancel of job {row_id} did not apply"));
    }
    let kept = (!reason.is_empty()).then_some(reason);
    if was_parked {
        let park: Option<uuid::Uuid> = sqlx::query_scalar(
            "SELECT repair_review_parks.id FROM repair_review_parks WHERE repair_review_parks.job_id = $1 \
             AND repair_review_parks.status = 'open' ORDER BY repair_review_parks.created_at DESC LIMIT 1",
        )
        .bind(row_id)
        .fetch_optional(&mut *tx)
        .await
        .map_err(col)?;
        if let Some(park) = park {
            sqlx::query(
                "UPDATE repair_review_parks SET status = 'closed', closed_by = 'cancel', closed_at = $2 \
                 WHERE repair_review_parks.id = $1 AND repair_review_parks.status IN ('open')",
            )
            .bind(park)
            .bind(now_utc())
            .execute(&mut *tx)
            .await
            .map_err(col)?;
        }
    }
    // 3. THE DURABLE VERDICT
    let record = cancel_record_rs::port::cancelled_record(
        row_id.hyphenated().to_string(),
        r.owner_id.clone(),
        r.dispatch_payload.clone(),
        r.current_attempt.map(i64::from),
        isoformat(now_utc()),
    )?;
    let record = stored_json::from_port(record);
    let result = record.get("final_result").cloned().unwrap_or(Value::Null);
    sqlx::query("UPDATE simulation_jobs SET final_result = $2::jsonb, updated_at = now() WHERE simulation_jobs.id = $1")
        .bind(row_id)
        .bind(stored_json::dumps(&result))
        .execute(&mut *tx)
        .await
        .map_err(col)?;
    // 4. THE ANNOUNCEMENT, in the same transaction (TerminalOutboxRepository.enqueue)
    let event_payload = json!({
        "closing_message": record.get("closing_message").cloned().unwrap_or(Value::Null),
        "final_result": result,
    });
    sqlx::query(
        "INSERT INTO terminal_outbox (id, job_id, execution_generation, terminal_status, final_result_schema_version, \
         event_payload, dedup_key) VALUES ($1, $2, $3, 'cancelled', $4, $5::jsonb, $6) \
         ON CONFLICT (dedup_key) DO NOTHING",
    )
    .bind(uuid::Uuid::new_v4())
    .bind(row_id)
    .bind(r.execution_generation)
    .bind(record.get("schema_version").and_then(Value::as_i64).unwrap_or(1))
    .bind(stored_json::dumps(&event_payload))
    .bind(format!("terminal:{}", row_id.hyphenated()))
    .execute(&mut *tx)
    .await
    .map_err(col)?;
    // the ORM's flush at commit: `row.cancel_reason`, only when it changed (with `updated_at` by its onupdate)
    if kept != r.cancel_reason {
        sqlx::query("UPDATE simulation_jobs SET cancel_reason = $2, updated_at = now() WHERE simulation_jobs.id = $1")
            .bind(row_id)
            .bind(&kept)
            .execute(&mut *tx)
            .await
            .map_err(col)?;
    }
    tx.commit().await.map_err(col)?;
    let id = row_id.hyphenated().to_string();
    eprintln!(
        "job {id} cancelled by its owner (worker evicted={}, reason given={})",
        if evicted { "True" } else { "False" },
        if kept.is_some() { "True" } else { "False" }
    );

    // AFTER THE COMMIT, each best-effort
    if celery {
        match revoke_launch(&id).await {
            Ok(()) => eprintln!("pipeline launch revoked via celery - job_id={id}"),
            Err(e) => eprintln!(
                "cancel of job {id}: could not revoke the queued launch ({e}) - a worker that still receives it \
                 refuses it as already terminal"
            ),
        }
    } else {
        eprintln!("no launch to revoke (deferred) - job_id={id}");
    }
    if let Err(e) = deliver(pool, row_id, ttl).await {
        eprintln!("outbox: fast-path delivery failed job_id={id} - {e}; recovery sweep will retry");
    }
    // MESSAGES SENT DURING THE RUN THAT NO BUILD TOOK UP, then THE WORKSPACE'S JOB END (job_end.rs)
    job_end::after_run(pool, row_id).await;
    job_end::job_ended(pool, row_id, &part_id).await;
    Ok(kept)
}

// ------------------------------------------------------------------------------------------------ Redis

/// The broker's client (Celery's connection, read as kombu reads `REDIS_URL`).
fn redis_client() -> Result<crate::redis_client::Client, String> {
    crate::redis_client::open_profile(crate::redis_client::BROKER).map_err(|e| e.to_string())
}

/// `adapters/_shared/redis_client.sync_client()`: `redis.from_url(REDIS_URL)`, with no connect or socket timeout.
async fn redis_conn() -> Result<crate::redis_client::Conn, redis::RedisError> {
    crate::redis_client::open_profile(crate::redis_client::SYNC)?
        .get_multiplexed_async_connection()
        .await
}

/// A connection to the broker with celery_app's socket bounds (BROKER_CONNECT_TIMEOUT_SECONDS,
/// BROKER_SOCKET_TIMEOUT_SECONDS; `redis_client::BROKER`).
async fn broker_conn(
    client: &crate::redis_client::Client,
) -> Result<crate::redis_client::Conn, String> {
    client
        .get_multiplexed_async_connection()
        .await
        .map_err(|e| e.to_string())
}

/// `redis_keys.k`.
fn k(name: &str) -> String {
    format!("{}{name}", optional_env("REDIS_KEY_PREFIX", ""))
}

/// `contracts/event_stream.fence_fingerprint`: the first 32 hex digits of sha256("job:generation:token").
fn fence_fingerprint(job_id: &str, generation: i32, worker_token: &str) -> String {
    let digest = Sha256::digest(format!("{job_id}:{generation}:{worker_token}").as_bytes());
    digest
        .iter()
        .map(|b| format!("{b:02x}"))
        .collect::<String>()[..32]
        .to_owned()
}

/// `adapters/event_stream/fence._REVOKE_LUA`.
const REVOKE_LUA: &str = "\nif redis.call('GET', KEYS[1]) == ARGV[1] then\n  return redis.call('DEL', KEYS[1])\nend\nreturn 0\n";

/// `fence.revoke(job_id, value)` (`sync_client()` made at the call: a connection of its own).
async fn revoke_fence(job_id: &str, value: &str) -> Result<(), String> {
    let mut conn = crate::redis_client::open_profile(crate::redis_client::SYNC)
        .map_err(|e| e.to_string())?
        .get_unpooled_connection()
        .await
        .map_err(|e| e.to_string())?;
    redis::cmd("EVAL")
        .arg(REVOKE_LUA)
        .arg(1)
        .arg(k(&format!("jobs:{job_id}:eventfence")))
        .arg(value)
        .query_async::<i64>(&mut conn)
        .await
        .map(|_| ())
        .map_err(|e| e.to_string())
}

/// `adapters/event_stream/redis._EMIT_LUA`.
const EMIT_LUA: &str = "\nif ARGV[5] ~= '' and redis.call('GET', KEYS[5]) ~= ARGV[5] then\n  return -2\nend\nif ARGV[4] ~= '' then\n  if redis.call('SADD', KEYS[4], ARGV[4]) == 0 then\n    return -1\n  end\n  redis.call('EXPIRE', KEYS[4], tonumber(ARGV[2]))\nend\nlocal seq  = redis.call('INCR', KEYS[1])\nlocal body = string.sub(ARGV[1], 1, -2)\nlocal out\nif body == '{' then\n  out = '{\"seq\":' .. seq .. '}'\nelse\n  out = body .. ',\"seq\":' .. seq .. '}'\nend\nredis.call('RPUSH', KEYS[2], out)\nredis.call('EXPIRE', KEYS[1], tonumber(ARGV[2]))\nredis.call('EXPIRE', KEYS[2], tonumber(ARGV[2]))\nif ARGV[3] == '1' then\n  redis.call('PUBLISH', KEYS[3], out)\nend\nreturn seq\n";

/// The class name of the exception redis-py raises for this failure (`record_failure`'s category): an error reply by
/// its code as `_parsers.base.BaseParser.EXCEPTION_CLASSES` names it, a failure to reach Redis a ConnectionError.
fn failure_category(e: &redis::RedisError) -> String {
    // a connection's set-up failures are redis-py's own exceptions already (a refused AUTH is an AuthenticationError)
    if let Some(p) = crate::redis_client::py_error(e) {
        return p.name.to_owned();
    }
    let detail = e.detail().unwrap_or_default();
    match e.code() {
        Some("OOM") => "OutOfMemoryError",
        Some("WRONGPASS" | "NOAUTH") => "AuthenticationError",
        Some("EXECABORT") => "ExecAbortError",
        Some("LOADING") => "BusyLoadingError",
        Some("NOSCRIPT") => "NoScriptError",
        Some("READONLY") => "ReadOnlyError",
        Some("NOPERM") => "NoPermissionError",
        Some("ERR") if detail == "max number of clients reached" => "ConnectionError",
        Some("ERR") if detail == "invalid password" => "AuthenticationError",
        Some(_) => "ResponseError",
        None if e.is_timeout() => "TimeoutError",
        None if e.is_io_error() || e.is_connection_refusal() || e.is_connection_dropped() => {
            "ConnectionError"
        }
        None => "ResponseError",
    }
    .to_owned()
}

/// `closing(text, event_id).wire()` at this moment, as `json.dumps` writes it.
fn closing_wire(text: &str, event_id: &str) -> Result<Value, String> {
    let wire = event_wire_rs::port::closing_wire(
        json!(text),
        json!(event_id),
        json!(isoformat(Utc::now())),
    )?;
    Ok(stored_json::from_port(wire))
}

/// `JobPublisher(job_id).publish_terminal(text, event_id)`: Err with the category `record_failure` keeps.
async fn publish_terminal(
    job_id: &str,
    text: &str,
    event_id: &str,
    ttl: i64,
) -> Result<(), String> {
    // `live = event.wire()`, then `keep = _durable_wire(event)`: two readings of the clock
    let mut live = closing_wire(text, event_id)?;
    let keep = closing_wire(text, event_id)?;
    let same = keep == live;
    let channel = k(&format!("jobs:{job_id}:events"));
    let mut conn = redis_conn().await.map_err(|e| failure_category(&e))?;
    let seq: i64 = redis::cmd("EVAL")
        .arg(EMIT_LUA)
        .arg(5)
        .arg(k(&format!("jobs:{job_id}:eventseq")))
        .arg(k(&format!("jobs:{job_id}:eventlog")))
        .arg(&channel)
        .arg(k(&format!("jobs:{job_id}:eventops")))
        .arg(k(&format!("jobs:{job_id}:eventfence")))
        .arg(stored_json::dumps(&keep))
        .arg(ttl.to_string())
        .arg(if same { "1" } else { "0" })
        .arg(event_id)
        .arg("")
        .query_async(&mut conn)
        .await
        .map_err(|e| failure_category(&e))?;
    match seq {
        -2 => Err("StaleExecutionPublish".into()),
        -1 => Ok(()),
        seq if !same => {
            if let Value::Object(m) = &mut live {
                m.insert("seq".into(), json!(seq));
            }
            redis::cmd("PUBLISH")
                .arg(&channel)
                .arg(stored_json::dumps(&live))
                .query_async::<i64>(&mut conn)
                .await
                .map(|_| ())
                .map_err(|e| failure_category(&e))
        }
        _ => Ok(()),
    }
}

/// `outbox_publisher.publish_pending(job_id=..., limit=4)`: this job's rows not yet announced, claimed, published,
/// marked, in one transaction. Err where Python's raises (then nothing is kept).
async fn deliver(pool: &sqlx::PgPool, job_id: uuid::Uuid, ttl: i64) -> Result<(), String> {
    let mut tx = pool.begin().await.map_err(col)?;
    let rows = sqlx::query(
        "SELECT terminal_outbox.id, terminal_outbox.job_id, terminal_outbox.dedup_key, \
         terminal_outbox.event_payload::text AS event_payload, terminal_outbox.publish_attempts FROM terminal_outbox \
         WHERE terminal_outbox.published_at IS NULL AND terminal_outbox.job_id = $1 \
         ORDER BY terminal_outbox.created_at LIMIT 4 FOR UPDATE SKIP LOCKED",
    )
    .bind(job_id)
    .fetch_all(&mut *tx)
    .await
    .map_err(col)?;
    // claim_pending: each row's payload copied (`dict(...)`, which may raise), then locked and counted
    let now = now_utc();
    let mut claimed = Vec::new();
    for row in &rows {
        let id: uuid::Uuid = row.try_get("id").map_err(col)?;
        let job: uuid::Uuid = row.try_get("job_id").map_err(col)?;
        let dedup: String = row.try_get("dedup_key").map_err(col)?;
        let raw: String = row.try_get("event_payload").map_err(col)?;
        let attempts: i32 = row.try_get("publish_attempts").map_err(col)?;
        let payload = stored_json::loads_for_ports(raw.as_bytes())
            .ok_or("an event payload json cannot read")?;
        let closing = cancel_record_rs::port::closing_of(payload)?;
        claimed.push((id, job, dedup, closing, attempts + 1));
    }
    // the ORM's flush writes the dirty rows in primary-key order
    let mut flushed: Vec<_> = claimed.iter().collect();
    flushed.sort_by_key(|row| row.0);
    for (id, _, _, _, attempts) in flushed {
        sqlx::query("UPDATE terminal_outbox SET locked_at = $2, publish_attempts = $3 WHERE terminal_outbox.id = $1")
            .bind(id)
            .bind(now)
            .bind(attempts)
            .execute(&mut *tx)
            .await
            .map_err(col)?;
    }
    for (id, job, dedup, closing, attempts) in &claimed {
        match publish_terminal(&job.hyphenated().to_string(), closing, dedup, ttl).await {
            Ok(()) => {
                sqlx::query(
                    "UPDATE terminal_outbox SET published_at = $2, last_error = NULL WHERE terminal_outbox.id = $1",
                )
                .bind(id)
                .bind(now_utc())
                .execute(&mut *tx)
                .await
                .map_err(col)?;
            }
            Err(category) => {
                eprintln!(
                    "outbox: terminal publish failed job_id={job} attempt={attempts} - {category} (row stays pending \
                     for the next sweep)"
                );
                sqlx::query(
                    "UPDATE terminal_outbox SET last_error = $2 WHERE terminal_outbox.id = $1",
                )
                .bind(id)
                .bind(category.chars().take(256).collect::<String>())
                .execute(&mut *tx)
                .await
                .map_err(col)?;
            }
        }
    }
    tx.commit().await.map_err(col)
}

// ------------------------------------------------------------------------------------------------ Celery

/// celery's `control_exchange`.
const NAMESPACE: &str = "celery";
/// The reconnects the revoke makes after its first try (celery_app's `broker_connection_max_retries`).
const BROKER_CONNECTION_MAX_RETRIES: u32 = 20;
/// `celery.app.control.Control.broadcast`'s default `timeout`, which `revoke` keeps: the message's `expires`.
const BROADCAST_TIMEOUT_S: f64 = 1.0;

/// `LamportClock.forward()` of the process's one mailbox clock, which `control.revoke` shares with every other
/// broadcast (`stop_reading`'s included): `app.control.mailbox.clock`.
fn forward() -> i64 {
    crate::control::forward()
}

/// `celery_app.control.revoke(job_id)`: `broadcast('revoke', arguments={'task_id': job_id, 'terminate': False,
/// 'signal': 'SIGTERM'})` with no reply, which kombu's `Mailbox._publish` sends as one PUBLISH on the pidbox fanout
/// channel (no reply queue, no ticket), as `control.rs` writes the envelope.
async fn revoke_launch(job_id: &str) -> Result<(), String> {
    let prefix = optional_env("REDIS_KEY_PREFIX", "");
    let client = redis_client()?;
    let db = client.db();
    let exchange = format!("{NAMESPACE}.pidbox");
    let message = json!({
        "method": "revoke",
        "arguments": {"task_id": job_id, "terminate": false, "signal": "SIGTERM"},
        "destination": null,
        "pattern": null,
        "matcher": null,
    });
    let now = SystemTime::now()
        .duration_since(UNIX_EPOCH)
        .map_or(0.0, |d| d.as_secs_f64());
    let envelope = json!({
        "body": base64::engine::general_purpose::STANDARD.encode(stored_json::dumps(&message)),
        "content-encoding": "utf-8",
        "content-type": "application/json",
        "headers": {"clock": forward(), "expires": now + BROADCAST_TIMEOUT_S},
        "properties": {
            "delivery_mode": 2,
            "delivery_info": {"exchange": exchange, "routing_key": ""},
            "priority": 0,
            "body_encoding": "base64",
            "delivery_tag": uuid::Uuid::new_v4().to_string(),
        },
    });
    let channel = format!("{prefix}/{db}.{exchange}");
    let message = stored_json::dumps(&envelope);
    // `producer.publish(..., retry=True)`: kombu's `Connection.ensure` connects and publishes again after a
    // connection error, every second and with no limit on a connection that was up; here bounded (21 tries), so a
    // broker that stays down delays this answer by a bounded time where Python's waits for it (the answer is the same)
    let mut tries = 0;
    loop {
        let sent = match broker_conn(&client).await {
            Ok(mut conn) => redis::cmd("PUBLISH")
                .arg(&channel)
                .arg(&message)
                .query_async::<i64>(&mut conn)
                .await
                .map(|_| ())
                .map_err(|e| e.to_string()),
            Err(e) => Err(e),
        };
        match sent {
            Ok(()) => return Ok(()),
            Err(e) if tries >= BROKER_CONNECTION_MAX_RETRIES => return Err(e),
            Err(_) => {
                tries += 1;
                tokio::time::sleep(Duration::from_secs(1)).await;
            }
        }
    }
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn the_fence_fingerprint_is_python_s() {
        // fence_fingerprint("0d15e000-0000-4000-8000-000000000001", 3, uuid.UUID("0f0f0000-0000-4000-8000-000000000009"))
        let got = fence_fingerprint(
            "0d15e000-0000-4000-8000-000000000001",
            3,
            "0f0f0000-0000-4000-8000-000000000009",
        );
        assert_eq!(got.len(), 32);
        let full = Sha256::digest(
            b"0d15e000-0000-4000-8000-000000000001:3:0f0f0000-0000-4000-8000-000000000009",
        );
        assert!(
            full.iter()
                .map(|b| format!("{b:02x}"))
                .collect::<String>()
                .starts_with(&got)
        );
    }

    #[test]
    fn isoformat_drops_a_zero_fraction() {
        let t = DateTime::from_timestamp(1_766_400_000, 0).unwrap_or_default();
        assert_eq!(isoformat(t), "2025-12-22T10:40:00+00:00");
        let t = DateTime::from_timestamp(1_766_400_000, 1_500).unwrap_or_default();
        assert_eq!(isoformat(t), "2025-12-22T10:40:00.000001+00:00");
    }

    #[test]
    fn the_clock_moves_forward() {
        let a = forward();
        assert_eq!(forward(), a + 1);
    }
}
