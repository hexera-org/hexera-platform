//! The study engine (application/study_service.py) as the routes and the presses run it here: the `studies` and
//! `study_rounds` rows as `study_store` reads and writes them, the `study` and `worker` pushes, the pool (`pump`: the
//! claim under `POOL_LOCK`, the fair share, each worker sent on the study queue byte for byte), a worker's end
//! (`worker_finished`), the reap a read of a running study makes (`reap`: silent workers recorded as not delivered,
//! lost ones started again from the start; study-reap-rs `reaped` decides which), the user's Stop (`stop_study`) and a
//! waiting study retired by a newer card (`study_lead.retire`), with the `study_round_done` and `study_ended` hooks.
//!
//! The hooks (study_lead's `on_round_done` and `on_study_ended`, versions' `on_study_ended`) run here as they run in
//! Python, at the same place of the sequence (units/study_wake.rs): the lead woken in its chat (Opus's turn nobody
//! typed), and a hook's own read of the study (`get_study`), which reaps it again when workers of it are still gone -
//! their own hooks first. `foresee_read` and `foresee_stop` simulate the whole sequence from the rows before anything is
//! counted (`Sim`: every reap, settle and hook in Python's order, the lead's state as the hooks read and write it), and
//! a case where a step is not one made here is handed to Python: a started family's set saved (versions'
//! `finish_family`), a wake whose chat records or turn only Python reads (study_wake.rs `wake_foreseen`), rows of
//! shapes read otherwise there, a launcher other than Celery. Each hook runs in Python in the request's own thread
//! (`asyncio.to_thread`), in module order (study_lead, then versions), synchronously.

use chrono::{DateTime, Utc};
use serde_json::{Map, Value, json};
use sqlx::Row;

use crate::units::build_ledger_record::contract::{STUDY, shaped};
use crate::{python_api, stored_json};

pub(in crate::units) type R<T> = Result<T, String>;

/// `settings/study.STUDY_POOL` (a plain constant there): worker Opus engineers building at once over every study.
pub(in crate::units) const STUDY_POOL: i64 = 16;
/// `settings/study.STUDY_TASK`.
pub(in crate::units) const STUDY_TASK: &str = "worker.tasks.study_worker_turn";
/// `pump`'s words for a worker the queue did not take.
pub(in crate::units) const NOT_QUEUED: &str = "Its worker could not be started on the study queue.";
/// `study_store._STUDY_COLS`, the JSONB ones read as text.
pub(in crate::units) const STUDY_COLUMNS: &str = "id, session_id::text AS session_id, owner_id, organization_id::text AS organization_id, \
     kind, name, status, aim::text AS aim, limits::text AS limits, vary::text AS vary, worker_mode, plan, \
     budget_builds, used_builds, estimate::text AS estimate, card_numbers::text AS card_numbers, best::text AS best, \
     user_cells, ended_hook, started_at, ended_at, created_at";
/// The JSONB columns of a study.
pub(in crate::units) const JSONB: [&str; 6] =
    ["aim", "limits", "vary", "estimate", "card_numbers", "best"];
pub(in crate::units) fn col(e: sqlx::Error) -> String {
    e.to_string()
}

pub(in crate::units) fn pool() -> R<&'static sqlx::PgPool> {
    crate::db::pool().ok_or_else(|| "database settings unreadable".to_owned())
}

/// `study_service._now`: the engine's clock, to the second.
pub(in crate::units) fn stamp() -> String {
    Utc::now().format("%Y-%m-%dT%H:%M:%SZ").to_string()
}

/// `study_store._to_iso`.
pub(in crate::units) fn iso(t: Option<DateTime<Utc>>) -> Value {
    t.map_or(Value::Null, |t| {
        json!(t.format("%Y-%m-%dT%H:%M:%SZ").to_string())
    })
}

/// `study_store._to_dt` of `_to_iso`: a time kept to the second (an ISO string from the dict, a time from the row).
pub(in crate::units) fn to_dt(v: &Value) -> R<Option<DateTime<Utc>>> {
    match v {
        Value::Null => Ok(None),
        Value::String(s) if s.is_empty() => Ok(None),
        Value::String(s) => chrono::NaiveDateTime::parse_from_str(s, "%Y-%m-%dT%H:%M:%SZ")
            .map(|t| Some(t.and_utc()))
            .map_err(|e| format!("ValueError: time data {s:?}: {e}")),
        other => Err(format!("a study time that is no text: {other}")),
    }
}

/// A port's answer as a plain value.
pub(in crate::units) fn plain(v: Value) -> Value {
    stored_json::from_port(v)
}

/// `(a, b, ...)` as a port answers a tuple.
pub(in crate::units) fn tuple(v: &Value) -> R<Vec<Value>> {
    v.get("$tuple")
        .and_then(Value::as_array)
        .or_else(|| v.as_array())
        .cloned()
        .ok_or_else(|| format!("a port answered {v} for a tuple"))
}

/// A JSON integer that is no bool, as `int` it is.
pub(in crate::units) fn plain_int(v: &Value) -> Option<i64> {
    v.as_i64()
}

/// `str(row.get("ref") or "")` of the card.
pub(in crate::units) fn ref_of(row: &Value) -> R<String> {
    match row.get("ref") {
        Some(r) if vocabulary_rs::port::truthy(r) => turn_rs::port::py_str(r),
        _ => Ok(String::new()),
    }
}

/// `provcfg.PIPELINE_BACKEND == "celery"`.
pub(in crate::units) fn celery() -> bool {
    python_api::optional_env("PIPELINE_BACKEND", "celery") == "celery"
}

/// `settings/policy.CELL_BUILD_WITHOUT_ASKING`: `int(optional_env(...))`; None when Python would not start with it.
pub(in crate::units) fn policy_cells() -> Option<i64> {
    let raw = python_api::optional_env("CELL_BUILD_WITHOUT_ASKING", "20000000");
    let got = turn_rs::port::py_int(&json!(raw)).ok()?;
    i64::try_from(&got).ok()
}

// --------------------------------------------------------------------------------------------------- the rows

/// A `studies` row as `study_store._study_dict` gives it (times as ISO strings, the JSONB values as `json.loads`
/// reads them).
pub(in crate::units) async fn study_row(
    conn: &mut sqlx::PgConnection,
    id: &str,
    lock: bool,
) -> R<Option<Map<String, Value>>> {
    let sql = format!(
        "SELECT {STUDY_COLUMNS} FROM studies WHERE studies.id = $1{}",
        if lock { " FOR UPDATE" } else { "" }
    );
    let row = sqlx::query(&sql)
        .bind(id)
        .fetch_optional(&mut *conn)
        .await
        .map_err(col)?;
    row.map(|r| study_dict(&r)).transpose()
}

pub(in crate::units) fn study_dict(r: &sqlx::postgres::PgRow) -> R<Map<String, Value>> {
    let mut d = Map::new();
    let text = |name: &str| -> R<Value> {
        Ok(r.try_get::<Option<String>, _>(name)
            .map_err(col)?
            .map_or(Value::Null, Value::String))
    };
    let jsonb = |name: &str| -> R<Value> {
        match r.try_get::<Option<String>, _>(name).map_err(col)? {
            None => Ok(Value::Null),
            Some(raw) => stored_json::loads_for_ports(raw.as_bytes())
                .ok_or_else(|| format!("study column {name}: not JSON")),
        }
    };
    d.insert("id".into(), text("id")?);
    d.insert("session_id".into(), text("session_id")?);
    d.insert("owner_id".into(), text("owner_id")?);
    d.insert("organization_id".into(), text("organization_id")?);
    d.insert("kind".into(), text("kind")?);
    d.insert("name".into(), text("name")?);
    d.insert("status".into(), text("status")?);
    d.insert("aim".into(), jsonb("aim")?);
    d.insert("limits".into(), jsonb("limits")?);
    d.insert("vary".into(), jsonb("vary")?);
    d.insert("worker_mode".into(), text("worker_mode")?);
    d.insert("plan".into(), text("plan")?);
    d.insert(
        "budget_builds".into(),
        json!(r.try_get::<i32, _>("budget_builds").map_err(col)?),
    );
    d.insert(
        "used_builds".into(),
        json!(r.try_get::<i32, _>("used_builds").map_err(col)?),
    );
    d.insert("estimate".into(), jsonb("estimate")?);
    d.insert("card_numbers".into(), jsonb("card_numbers")?);
    d.insert("best".into(), jsonb("best")?);
    d.insert(
        "user_cells".into(),
        r.try_get::<Option<i64>, _>("user_cells")
            .map_err(col)?
            .map_or(Value::Null, |n| json!(n)),
    );
    d.insert(
        "ended_hook".into(),
        json!(r.try_get::<bool, _>("ended_hook").map_err(col)?),
    );
    for t in ["started_at", "ended_at", "created_at"] {
        d.insert(t.into(), iso(r.try_get(t).map_err(col)?));
    }
    Ok(d)
}

/// The study's rounds as `study_store._round_dict` gives them, by `n`; None when a round's workers are something
/// `list(...)` would read otherwise than a list (Python's).
pub(in crate::units) async fn rounds_of(
    conn: &mut sqlx::PgConnection,
    id: &str,
) -> R<Option<Vec<Value>>> {
    let rows = sqlx::query(
        "SELECT study_id, n, why, workers::text AS workers, done_hook FROM study_rounds \
         WHERE study_rounds.study_id = $1 ORDER BY study_rounds.n",
    )
    .bind(id)
    .fetch_all(&mut *conn)
    .await
    .map_err(col)?;
    let mut out = Vec::with_capacity(rows.len());
    for r in &rows {
        let Some(d) = round_dict(r)? else {
            return Ok(None);
        };
        out.push(d);
    }
    Ok(Some(out))
}

pub(in crate::units) fn round_dict(r: &sqlx::postgres::PgRow) -> R<Option<Value>> {
    let raw: Option<String> = r.try_get("workers").map_err(col)?;
    let workers = match raw {
        None => json!([]),
        Some(raw) => match stored_json::loads_for_ports(raw.as_bytes()) {
            Some(Value::Array(ws)) => Value::Array(ws),
            Some(v) if !vocabulary_rs::port::truthy(&v) => json!([]),
            _ => return Ok(None),
        },
    };
    Ok(Some(json!({
        "study_id": r.try_get::<String, _>("study_id").map_err(col)?,
        "n": r.try_get::<i32, _>("n").map_err(col)?,
        "why": r.try_get::<Option<String>, _>("why").map_err(col)?.unwrap_or_default(),
        "workers": workers,
        "done_hook": r.try_get::<bool, _>("done_hook").map_err(col)?,
    })))
}

pub(in crate::units) fn workers(rnd: &Value) -> &[Value] {
    rnd.get("workers")
        .and_then(Value::as_array)
        .map_or(&[], Vec::as_slice)
}

/// `_as_study(st, rounds)` then `dump`: the contract's Study as the push and the API send it.
pub(in crate::units) fn study_dump(st: &Map<String, Value>, rounds: &[Value]) -> R<Value> {
    let d = study_pool_rs::port::_study_dict(Value::Object(st.clone()), json!(rounds))?;
    shaped(&plain(d), STUDY, "Study")
}

/// `study_lead.study_meta`: `studies/{id}/lead.json` as a dict, `{}` when it is not there or not one (or not read).
pub(in crate::units) async fn read_meta(id: &str) -> Map<String, Value> {
    read_lead(id).await.unwrap_or_default()
}

/// `read_meta`, None when the state is there but is a document `json.loads` may read otherwise than it is read here.
pub(in crate::units) async fn read_lead(id: &str) -> Option<Map<String, Value>> {
    read_state(&format!("studies/{id}/lead.json")).await
}

/// `study_lead._read(key)`: the stored state as a dict, `{}` when it is not there or not one (or not read); None when
/// it is there but is a document `json.loads` may read otherwise than it is read here.
pub(in crate::units) async fn read_state(k: &str) -> Option<Map<String, Value>> {
    match crate::storage::exists(k).await {
        Ok(true) => {}
        Ok(false) => return Some(Map::new()),
        Err(e) => {
            eprintln!("study lead: state {k} was not read: {e}");
            return Some(Map::new());
        }
    }
    match crate::storage::get_bytes(k).await {
        Ok(raw) => match stored_json::loads_for_ports(&raw) {
            Some(Value::Object(m)) => Some(m),
            Some(_) => Some(Map::new()),
            None => {
                eprintln!("study lead: state {k} was not read: not JSON");
                None
            }
        },
        Err(e) => {
            eprintln!("study lead: state {k} was not read: {e}");
            Some(Map::new())
        }
    }
}

/// `study_lead._write`: `json.dumps(data, default=str)` uploaded as `application/json`.
pub(in crate::units) async fn write_json(k: &str, data: &Value) -> R<()> {
    let body = stored_json::dumps(&plain(data.clone()));
    crate::storage::put_bytes(k, body.into_bytes(), "application/json").await
}

/// The pool as the claim reads it: every live study's round readable by its SQL, and each worker a dict with a plain
/// int build and attempt (`pick`, the claim's `w.get("build") == build`, `_find` and `attempt_of` read them).
pub(in crate::units) async fn pool_readable(conn: &mut sqlx::PgConnection) -> bool {
    let Ok((_, rounds)) = live(conn, false).await else {
        return false;
    };
    rounds.iter().flat_map(workers).all(|w| {
        w.is_object()
            && w.get("build").and_then(plain_int).is_some()
            && w.get("attempt")
                .is_none_or(|a| a.is_null() || plain_int(a).is_some())
    })
}

/// `SqlStudyStore.update`'s write of a study dict (`_study_values`): every column again, the JSONB values as
/// `json.dumps` writes them (None as JSON null), the times kept to the second, `updated_at` now.
pub(in crate::units) async fn write_study(
    conn: &mut sqlx::PgConnection,
    d: &Map<String, Value>,
) -> R<()> {
    let jsonb = |k: &str| stored_json::dumps(&plain(d.get(k).cloned().unwrap_or_default()));
    let text = |k: &str| d.get(k).and_then(Value::as_str).map(str::to_owned);
    let int = |k: &str| d.get(k).and_then(Value::as_i64);
    let org = match d.get("organization_id") {
        Some(Value::String(s)) if !s.is_empty() => {
            Some(uuid::Uuid::parse_str(s).map_err(|e| e.to_string())?)
        }
        _ => None,
    };
    let created = to_dt(d.get("created_at").unwrap_or(&Value::Null))?;
    sqlx::query(
        "UPDATE studies SET session_id = $2::uuid, owner_id = $3, organization_id = $4, kind = $5, name = $6, \
         status = $7, aim = $8::jsonb, limits = $9::jsonb, vary = $10::jsonb, worker_mode = $11, plan = $12, \
         budget_builds = $13, used_builds = $14, estimate = $15::jsonb, card_numbers = $16::jsonb, best = $17::jsonb, \
         user_cells = $18, ended_hook = $19, started_at = $20, ended_at = $21, created_at = COALESCE($22, created_at), \
         updated_at = $23 WHERE studies.id = $1",
    )
    .bind(text("id"))
    .bind(text("session_id"))
    .bind(text("owner_id"))
    .bind(org)
    .bind(text("kind"))
    .bind(text("name"))
    .bind(text("status"))
    .bind(jsonb(JSONB[0]))
    .bind(jsonb(JSONB[1]))
    .bind(jsonb(JSONB[2]))
    .bind(text("worker_mode"))
    .bind(text("plan"))
    .bind(int("budget_builds").map(i32::try_from).transpose().map_err(|e| e.to_string())?)
    .bind(int("used_builds").map(i32::try_from).transpose().map_err(|e| e.to_string())?)
    .bind(jsonb(JSONB[3]))
    .bind(jsonb(JSONB[4]))
    .bind(jsonb(JSONB[5]))
    .bind(int("user_cells"))
    .bind(d.get("ended_hook").and_then(Value::as_bool))
    .bind(to_dt(d.get("started_at").unwrap_or(&Value::Null))?)
    .bind(to_dt(d.get("ended_at").unwrap_or(&Value::Null))?)
    .bind(created)
    .bind(Utc::now())
    .execute(&mut *conn)
    .await
    .map_err(col)?;
    Ok(())
}

// --------------------------------------------------------------------------------------------------- the pushes

/// `chat_push.publish_event(session, status, body)`: one message on `chat:{session}:live` (no key prefix), as
/// `json.dumps(event_payload(status, body), default=str)`. Never fails (logged).
pub(in crate::units) async fn publish_event(session: &str, status: &str, body: Value) {
    let got = match chat_push_payloads_rs::port::event_payload(json!(status), body) {
        Ok(Some(got)) => got,
        Ok(None) => {
            return eprintln!(
                "chat push: a {status} event was not sent (a field the socket does not forward) - session={session}"
            );
        }
        Err(e) => return eprintln!("chat push: {status} event not sent - session={session}: {e}"),
    };
    let body = stored_json::dumps(&plain(got));
    let sent = async {
        let client = crate::redis_client::open_profile(crate::redis_client::SYNC)
            .map_err(|e| e.to_string())?;
        let mut conn = client
            .get_multiplexed_async_connection()
            .await
            .map_err(|e| e.to_string())?;
        redis::cmd("PUBLISH")
            .arg(format!("chat:{session}:live"))
            .arg(body)
            .query_async::<i64>(&mut conn)
            .await
            .map_err(|e| e.to_string())
    };
    if let Err(e) = sent.await {
        eprintln!("chat push: {status} event not sent - session={session}: {e}");
    }
}

/// `_push_study`: the study through the Study model; a shape it refuses is logged and not pushed.
pub(in crate::units) async fn push_study(st: &Map<String, Value>, rounds: &[Value]) {
    let session = st
        .get("session_id")
        .and_then(Value::as_str)
        .unwrap_or_default()
        .to_owned();
    match study_dump(st, rounds) {
        Ok(study) => publish_event(&session, "study", json!({ "study": study })).await,
        Err(e) => eprintln!(
            "study: the study push was not made - study={}: {e}",
            st.get("id").and_then(Value::as_str).unwrap_or_default()
        ),
    }
}

/// `_push_worker`.
pub(in crate::units) async fn push_worker(st: &Map<String, Value>, w: &Value) {
    let session = st
        .get("session_id")
        .and_then(Value::as_str)
        .unwrap_or_default()
        .to_owned();
    let worker = match study_pool_rs::port::public_worker(w.clone()) {
        Ok(worker) => plain(worker),
        Err(e) => return eprintln!("study: a worker push was not made - session={session}: {e}"),
    };
    let id = st.get("id").cloned().unwrap_or_default();
    publish_event(
        &session,
        "worker",
        json!({"study_id": id, "worker": worker}),
    )
    .await;
}

// ------------------------------------------------------------------------------------------------------ the pool

/// The workers `pump` started, as (study, round, build); boxed: a worker the queue refuses pumps again.
pub(in crate::units) type Pumped =
    std::pin::Pin<Box<dyn std::future::Future<Output = R<Vec<(String, i64, i64)>>> + Send>>;

/// `study_store.POOL_LOCK`: `zlib.crc32(b"study_pool") & 0x7FFFFFFF`.
pub(in crate::units) fn pool_lock() -> i64 {
    let mut crc: u32 = 0xFFFF_FFFF;
    for b in b"study_pool" {
        crc ^= u32::from(*b);
        for _ in 0..8 {
            crc = if crc & 1 == 1 {
                (crc >> 1) ^ 0xEDB8_8320
            } else {
                crc >> 1
            };
        }
    }
    i64::from(!crc & 0x7FFF_FFFF)
}

/// The claim's reads: the running studies and those with a worker out (by start, then id), and their rounds (locked
/// when `lock`), each with its study's id.
pub(in crate::units) async fn live(
    conn: &mut sqlx::PgConnection,
    lock: bool,
) -> R<(Vec<Value>, Vec<Value>)> {
    let rows = sqlx::query(&format!(
        "SELECT {STUDY_COLUMNS} FROM studies WHERE studies.status = 'running' OR studies.id IN (SELECT study_rounds.study_id \
         FROM study_rounds WHERE EXISTS (SELECT 1 FROM jsonb_array_elements(workers) w WHERE (w->>'dispatched')::boolean \
         AND w->>'state' IN ('waiting', 'working'))) ORDER BY studies.started_at, studies.id"
    ))
    .fetch_all(&mut *conn)
    .await
    .map_err(col)?;
    let active: Vec<Value> = rows
        .iter()
        .map(|r| study_dict(r).map(Value::Object))
        .collect::<R<_>>()?;
    let ids: Vec<String> = active
        .iter()
        .filter_map(|s| s.get("id").and_then(Value::as_str).map(str::to_owned))
        .collect();
    if ids.is_empty() {
        return Ok((active, Vec::new()));
    }
    let rows = sqlx::query(&format!(
        "SELECT study_id, n, why, workers::text AS workers, done_hook FROM study_rounds \
         WHERE study_rounds.study_id = ANY($1){}",
        if lock { " FOR UPDATE" } else { "" }
    ))
    .bind(&ids)
    .fetch_all(&mut *conn)
    .await
    .map_err(col)?;
    let mut rounds = Vec::with_capacity(rows.len());
    for r in &rows {
        rounds.push(round_dict(r)?.ok_or("a round's workers are no list")?);
    }
    Ok((active, rounds))
}

/// `study_service.pump`: the free places given to waiting workers (`SqlStudyStore.claim` with `pick`), each pushed and
/// started on the study queue; one the queue refuses is recorded as not delivered.
pub(in crate::units) fn pump() -> Pumped {
    Box::pin(async move {
        let when = stamp();
        let chosen = claim(&when).await?;
        for (sid, n, build) in &chosen {
            let mut conn = pool()?.acquire().await.map_err(col)?;
            let st = study_row(&mut conn, sid, false).await?;
            let rnd = match &st {
                Some(_) => rounds_of(&mut conn, sid)
                    .await?
                    .unwrap_or_default()
                    .into_iter()
                    .find(|r| r.get("n").and_then(Value::as_i64) == Some(*n)),
                None => None,
            };
            drop(conn);
            let w = match &rnd {
                Some(r) if vocabulary_rs::port::truthy(r) => {
                    study_pool_rs::port::_find(r.clone(), *build)?.map(plain)
                }
                _ => None,
            };
            if let (Some(st), Some(w)) = (&st, &w) {
                push_worker(st, w).await;
            }
            let attempt = study_pool_rs::port::attempt_of(w.clone().unwrap_or_else(|| json!({})));
            let started = match attempt {
                Ok(attempt) => match attempt.as_i64() {
                    Some(attempt) => start_worker(sid, *build, attempt).await,
                    None => Err(format!("an attempt past i64: {attempt}")),
                },
                Err(e) => Err(e),
            };
            if let Err(e) = started {
                eprintln!("study {sid}: worker for build #{build} was not started: {e}");
                if let Some(st) = &st {
                    let session = st
                        .get("session_id")
                        .and_then(Value::as_str)
                        .unwrap_or_default();
                    finish_ledger(
                        session,
                        sid,
                        *build,
                        Some("not_delivered"),
                        &format!("Not delivered: {NOT_QUEUED}"),
                    )
                    .await;
                }
                worker_failed(sid, *build, NOT_QUEUED).await?;
            }
        }
        Ok(chosen)
    })
}

/// `SqlStudyStore.claim(lambda a, r: pick(a, r, _pool()), mark)`: under the pool's advisory lock, the fair share
/// picked and each chosen worker marked sent.
pub(in crate::units) async fn claim(when: &str) -> R<Vec<(String, i64, i64)>> {
    let mut tx = pool()?.begin().await.map_err(col)?;
    sqlx::query("SELECT pg_advisory_xact_lock($1)")
        .bind(pool_lock())
        .execute(&mut *tx)
        .await
        .map_err(col)?;
    let (active, mut rounds) = live(&mut tx, true).await?;
    let picked = study_pool_rs::port::pick(json!(active), json!(rounds), STUDY_POOL)?;
    let mut chosen = Vec::new();
    for c in picked.into_iter().map(plain) {
        let c = tuple(&c)?;
        let (Some(sid), Some(n), Some(build)) = (
            c.first().and_then(Value::as_str),
            c.get(1).and_then(Value::as_i64),
            c.get(2).and_then(Value::as_i64),
        ) else {
            return Err(format!("pick answered {c:?}"));
        };
        chosen.push((sid.to_owned(), n, build));
    }
    let mut touched: Vec<usize> = Vec::new();
    for (sid, n, build) in &chosen {
        let i = rounds
            .iter()
            .position(|r| {
                r.get("study_id").and_then(Value::as_str) == Some(sid.as_str())
                    && r.get("n").and_then(Value::as_i64) == Some(*n)
            })
            .ok_or("StopIteration")?;
        let mut ws: Vec<Value> = workers(&rounds[i]).to_vec();
        for w in &mut ws {
            if turn_rs::port::equal(w.get("build").unwrap_or(&Value::Null), &json!(build)) {
                *w = plain(study_pool_rs::port::marked(w.clone(), when.to_owned())?);
            }
        }
        rounds[i]["workers"] = Value::Array(ws);
        if !touched.contains(&i) {
            touched.push(i);
        }
    }
    for i in touched {
        let r = &rounds[i];
        sqlx::query("UPDATE study_rounds SET workers = $3::jsonb, updated_at = $4 WHERE study_rounds.study_id = $1 AND study_rounds.n = $2")
            .bind(r.get("study_id").and_then(Value::as_str))
            .bind(r.get("n").and_then(Value::as_i64).map(i32::try_from).transpose().map_err(|e| e.to_string())?)
            .bind(stored_json::dumps(&plain(r.get("workers").cloned().unwrap_or_default())))
            .bind(Utc::now())
            .execute(&mut *tx)
            .await
            .map_err(col)?;
    }
    tx.commit().await.map_err(col)?;
    Ok(chosen)
}

/// `celery.start_study_worker`: `study_worker_turn.apply_async(kwargs={study_id, build, attempt},
/// task_id="study-{study_id}-b{build}[-a{attempt}]", queue=STUDY_QUEUE)`.
pub(in crate::units) async fn start_worker(sid: &str, build: i64, attempt: i64) -> R<()> {
    let tail = if attempt > 1 {
        format!("-a{attempt}")
    } else {
        String::new()
    };
    let mut kwargs = Map::new();
    kwargs.insert("study_id".into(), json!(sid));
    kwargs.insert("build".into(), json!(build));
    kwargs.insert("attempt".into(), json!(attempt));
    crate::queue::apply_async(crate::queue::Send {
        task: STUDY_TASK,
        args: vec![],
        kwargs,
        task_id: Some(format!("study-{sid}-b{build}{tail}")),
        soft_time_limit: None,
        time_limit: None,
        countdown: None,
    })
    .await
    .map(|_| ())
}

/// `study_service._finish_ledger` -> `build_ledger.finish_build(**fields)` with `status` (when given) and `summary`:
/// under the part's ledger lock, the row's fields set as the ORM sets them - the end time when it has none and its
/// status is not "building", `final` then too - and written only when one of them changed (the flush writes nothing
/// else, and `updated_at` moves only with a write). Never fails (logged).
pub(in crate::units) async fn finish_ledger(
    session: &str,
    study_id: &str,
    build: i64,
    status: Option<&str>,
    summary: &str,
) {
    let done = async {
        let sid = uuid::Uuid::parse_str(session).map_err(|e| e.to_string())?;
        let number = i32::try_from(build).map_err(|e| e.to_string())?;
        let mut tx = pool()?.begin().await.map_err(col)?;
        sqlx::query("SELECT pg_advisory_xact_lock($1)")
            .bind(crate::units::build_ledger_record::lock_key(sid))
            .execute(&mut *tx)
            .await
            .map_err(col)?;
        let row = sqlx::query(
            "SELECT status, summary, ended_at IS NULL AS open, final FROM part_builds \
             WHERE part_builds.session_id = $1 AND part_builds.number = $2",
        )
        .bind(sid)
        .bind(number)
        .fetch_optional(&mut *tx)
        .await
        .map_err(col)?;
        let Some(row) = row else {
            return Err(format!("KeyError: 'part {session} has no build #{build}'"));
        };
        let was: String = row.try_get("status").map_err(col)?;
        let said: String = row.try_get("summary").map_err(col)?;
        let open: bool = row.try_get("open").map_err(col)?;
        let finals: bool = row.try_get("final").map_err(col)?;
        let now_status = status.unwrap_or(&was);
        let set_status = status.filter(|s| *s != was);
        let set_summary = (said != summary).then_some(summary);
        let set_end = open && now_status != "building";
        let set_final = now_status != "building" && !finals;
        if set_status.is_none() && set_summary.is_none() && !set_end && !set_final {
            return tx.commit().await.map_err(col);
        }
        sqlx::query(
            "UPDATE part_builds SET status = COALESCE($3, status), summary = COALESCE($4, summary), \
             ended_at = CASE WHEN $5 THEN $6 ELSE ended_at END, final = CASE WHEN $7 THEN true ELSE final END, \
             updated_at = now() WHERE part_builds.session_id = $1 AND part_builds.number = $2",
        )
        .bind(sid)
        .bind(number)
        .bind(set_status)
        .bind(set_summary)
        .bind(set_end)
        .bind(Utc::now())
        .bind(set_final)
        .execute(&mut *tx)
        .await
        .map_err(col)?;
        tx.commit().await.map_err(col)
    };
    if let Err(e) = done.await {
        eprintln!("study {study_id}: build #{build} was not finished in the ledger: {e}");
    }
}

/// `study_service.worker_finished(ok=False, status="not_delivered", reason=words)`: the worker failed and pushed, its
/// round settled (`_settle_round`), its study settled (`_settle_study`), the pool given out again, with the hooks a
/// settled round or study runs (units/study_wake.rs). Reached from a worker the queue refused, the hooks were not
/// foreseen: a step of theirs only Python makes (a chat state only Python reads, a family member's version written)
/// is logged and left undone, before anything of that hook is written.
pub(in crate::units) async fn worker_failed(sid: &str, build: i64, words: &str) -> R<()> {
    let mut conn = pool()?.acquire().await.map_err(col)?;
    if study_row(&mut conn, sid, false).await?.is_none() {
        return Ok(());
    }
    let when = stamp();
    let n = round_of(&mut conn, sid, build).await?;
    drop(conn);
    if let Some(n) = n {
        let got = update_round(sid, n, |r| {
            let mut out = None;
            if let Some(ws) = r.get_mut("workers").and_then(Value::as_array_mut) {
                for w in ws.iter_mut() {
                    if study_pool_rs::port::_find(json!({"workers": [w.clone()]}), build)
                        .is_ok_and(|f| f.is_some())
                    {
                        let state = w.get("state").and_then(Value::as_str).unwrap_or_default();
                        if state != "done" && state != "failed" {
                            let step = match w.get("of") {
                                Some(of) if vocabulary_rs::port::truthy(of) => of.clone(),
                                _ => w.get("step").cloned().unwrap_or_default(),
                            };
                            let doing: String = words.chars().take(240).collect();
                            if let Some(m) = w.as_object_mut() {
                                m.insert("state".into(), json!("failed"));
                                m.insert("status".into(), json!("not_delivered"));
                                m.insert("since".into(), json!(when));
                                m.insert("step".into(), step);
                                m.insert("numbers".into(), json!({}));
                                m.insert("doing".into(), json!(doing));
                                m.insert("reason".into(), json!(words));
                            }
                        }
                        out = Some(w.clone());
                        break;
                    }
                }
            }
            out
        })
        .await?;
        if let Some(w) = got.flatten() {
            let mut conn = pool()?.acquire().await.map_err(col)?;
            if let Some(st) = study_row(&mut conn, sid, false).await? {
                drop(conn);
                push_worker(&st, &w).await;
            }
        }
        let mut conn = pool()?.acquire().await.map_err(col)?;
        let settled_n = round_of(&mut conn, sid, build).await?;
        drop(conn);
        if let Some(n) = settled_n {
            settle_round(sid, n).await?;
        }
    }
    settle_study(sid).await?;
    pump().await?;
    Ok(())
}

/// `_settle_round`: the round written again under its lock, `done_hook` set once every worker of it is done or failed
/// (then the study pushed and hook `study_round_done` run).
pub(in crate::units) async fn settle_round(sid: &str, n: i64) -> R<()> {
    let fire = update_round(sid, n, |r| {
        let settled = workers(r).iter().all(|w| {
            matches!(
                w.get("state").and_then(Value::as_str),
                Some("done" | "failed")
            )
        });
        if settled && !r.get("done_hook").is_some_and(vocabulary_rs::port::truthy) {
            r["done_hook"] = json!(true);
            return true;
        }
        false
    })
    .await?;
    if fire == Some(true) {
        let mut conn = pool()?.acquire().await.map_err(col)?;
        if let Some(st) = study_row(&mut conn, sid, false).await? {
            let rounds = rounds_of(&mut conn, sid).await?.unwrap_or_default();
            drop(conn);
            push_study(&st, &rounds).await;
        }
        super::study_wake::round_done(sid, n).await;
    }
    Ok(())
}

/// `_settle_study`: with no worker of it still out, the study written again under its row lock, `ended_hook` set once
/// it is stopped or ended (then hook `study_ended`).
pub(in crate::units) async fn settle_study(sid: &str) -> R<()> {
    let mut conn = pool()?.acquire().await.map_err(col)?;
    let rounds = rounds_of(&mut conn, sid).await?.unwrap_or_default();
    drop(conn);
    if rounds.iter().flat_map(workers).any(out) {
        return Ok(());
    }
    let mut tx = pool()?.begin().await.map_err(col)?;
    let Some(mut d) = study_row(&mut tx, sid, true).await? else {
        return tx.commit().await.map_err(col);
    };
    let fire = matches!(
        d.get("status").and_then(Value::as_str),
        Some("ended" | "stopped")
    ) && !d.get("ended_hook").is_some_and(vocabulary_rs::port::truthy);
    if fire {
        d.insert("ended_hook".into(), json!(true));
    }
    write_study(&mut tx, &d).await?;
    tx.commit().await.map_err(col)?;
    if fire {
        super::study_wake::study_ended(sid).await;
    }
    Ok(())
}

/// A worker still out (`_settle_study`): working, or sent and waiting for its task.
fn out(w: &Value) -> bool {
    let state = w.get("state").and_then(Value::as_str);
    state == Some("working")
        || (state == Some("waiting")
            && w.get("dispatched").is_some_and(vocabulary_rs::port::truthy))
}

/// `_round_of`: the n of the first round holding this build.
pub(in crate::units) async fn round_of(
    conn: &mut sqlx::PgConnection,
    sid: &str,
    build: i64,
) -> R<Option<i64>> {
    for r in rounds_of(conn, sid).await?.unwrap_or_default() {
        if study_pool_rs::port::_find(r.clone(), build)?.is_some() {
            return Ok(r.get("n").and_then(Value::as_i64));
        }
    }
    Ok(None)
}

/// `SqlStudyStore.update_round`: the round read under its row lock, changed and written (with `updated_at`); None
/// when there is no such round.
pub(in crate::units) async fn update_round<T>(
    sid: &str,
    n: i64,
    change: impl FnOnce(&mut Value) -> T,
) -> R<Option<T>> {
    update_round_or(sid, n, |r| Ok(change(r))).await
}

/// `update_round` whose change may raise: Err leaves the round as it was (Python's `edit` raising rolls the write
/// back) and is returned.
async fn update_round_or<T>(
    sid: &str,
    n: i64,
    change: impl FnOnce(&mut Value) -> R<T>,
) -> R<Option<T>> {
    let mut tx = pool()?.begin().await.map_err(col)?;
    let row = sqlx::query(
        "SELECT study_id, n, why, workers::text AS workers, done_hook FROM study_rounds \
         WHERE study_rounds.study_id = $1 AND study_rounds.n = $2 FOR UPDATE",
    )
    .bind(sid)
    .bind(i32::try_from(n).map_err(|e| e.to_string())?)
    .fetch_optional(&mut *tx)
    .await
    .map_err(col)?;
    let Some(row) = row else { return Ok(None) };
    let mut d = round_dict(&row)?.ok_or("a round's workers are no list")?;
    let got = change(&mut d)?;
    sqlx::query(
        "UPDATE study_rounds SET why = $3, workers = $4::jsonb, done_hook = $5, updated_at = $6 \
         WHERE study_rounds.study_id = $1 AND study_rounds.n = $2",
    )
    .bind(sid)
    .bind(i32::try_from(n).map_err(|e| e.to_string())?)
    .bind(d.get("why").and_then(Value::as_str).unwrap_or_default())
    .bind(stored_json::dumps(&plain(
        d.get("workers").cloned().unwrap_or_default(),
    )))
    .bind(d.get("done_hook").is_some_and(vocabulary_rs::port::truthy))
    .bind(Utc::now())
    .execute(&mut *tx)
    .await
    .map_err(col)?;
    tx.commit().await.map_err(col)?;
    Ok(Some(got))
}

// ------------------------------------------------------------------------------------------------------ the reap

/// `engineer/routes/base.STALL_S`.
const STALL_S: f64 = 20.0 * 60.0;
/// `study_reap.WORKER_SILENT_S`: a working worker without a heartbeat, silent this long, is stalled.
const WORKER_SILENT_S: f64 = 2.0 * STALL_S;
/// `study_service.MAX_LOSS_RESTARTS`.
const MAX_LOSS_RESTARTS: i64 = 1;
/// `study_service.LOST_LINE`.
const LOST_LINE: &str = "The machine running this build was taken back; restarting it.";
/// `contracts/failure_cause.GO_AGAIN`.
const GO_AGAIN: &str = "To go again, say so in this chat, with anything to change first; the new run starts when you press \
     Proceed on its card.";
/// `_machine_lost`'s words for a build lost after its study ended.
const LOST_ENDED: &str = "The machine running this build was taken back after its study ended.";
/// `stop_study`'s words for a worker never sent.
const STOPPED_FIRST: &str = "Stopped before it started.";

/// `study_service.LOST_TWICE`.
fn lost_twice() -> String {
    format!(
        "The machine running this build was taken back again after its restart, so it was not delivered. {GO_AGAIN}"
    )
}

/// `int(WORKER_SILENT_S // 60)`.
fn silent_minutes() -> i64 {
    #[expect(
        clippy::cast_possible_truncation,
        reason = "a whole number of minutes, well inside i64"
    )]
    let m = (WORKER_SILENT_S / 60.0).floor() as i64;
    m
}

/// The engine's clock as `_ports.clock().timestamp()` reads it.
pub(in crate::units) fn now_s() -> f64 {
    std::time::SystemTime::now()
        .duration_since(std::time::UNIX_EPOCH)
        .map_or(0.0, |d| d.as_secs_f64())
}

/// What `reap` settles: the builds of the silent workers, and (round, worker as seen) of the lost ones.
pub(in crate::units) struct Reap {
    stale: Vec<i64>,
    gone: Vec<(i64, Value)>,
}

impl Reap {
    pub(in crate::units) fn is_empty(&self) -> bool {
        self.stale.is_empty() && self.gone.is_empty()
    }
}

/// A plain int (no bool), as the engine's `int(...)` reads it here.
fn plain_i64(v: &Value) -> Option<i64> {
    v.as_i64()
}

/// A worker row as the engine's steps read it here: a dict whose build is a plain int, its attempt and lost count
/// plain ints or none (`_find`, `int(w["build"])`, `attempt_of`, `int(seen.get("lost") or 0)`).
fn readable(w: &Value) -> bool {
    let none_or_int = |k: &str| {
        w.get(k)
            .is_none_or(|v| v.is_null() || plain_i64(v).is_some())
    };
    // (`public_worker`, which every worker push reads outside the push's own `try`, must not raise either)
    w.is_object()
        && w.get("build").and_then(plain_i64).is_some()
        && none_or_int("attempt")
        && none_or_int("lost")
        && study_pool_rs::port::public_worker(w.clone()).is_ok()
}

/// `reaped(rounds, now_s, restart=restart)` (study-reap-rs): None when it raises (Python's: the read fails there).
fn reap_plan(rounds: &[Value], now: f64, restart: bool) -> R<Option<Reap>> {
    let Ok(got) = study_reap_rs::port::reaped(json!(rounds), now, restart) else {
        return Ok(None);
    };
    let got = tuple(&plain(got))?;
    let (Some(Value::Array(stale)), Some(Value::Array(gone))) = (got.first(), got.get(1)) else {
        return Err(format!("reaped answered {got:?}"));
    };
    let stale = stale
        .iter()
        .map(|b| b.as_i64().ok_or_else(|| format!("a stale build {b}")))
        .collect::<R<Vec<_>>>()?;
    let mut lost = Vec::with_capacity(gone.len());
    for g in gone {
        let g = tuple(g)?;
        match (g.first().and_then(Value::as_i64), g.get(1)) {
            (Some(n), Some(w)) => lost.push((n, w.clone())),
            _ => return Err(format!("a lost worker {g:?}")),
        }
    }
    Ok(Some(Reap { stale, gone: lost }))
}

/// `study_lead.study_meta`'s key.
fn lead_key(id: &str) -> String {
    format!("studies/{id}/lead.json")
}

/// What a read or a stop of a study does, foreseen from the rows.
pub(in crate::units) enum Foreseen {
    /// Python's: a shape read otherwise there, a launcher other than Celery, or a hook step not made here.
    Python,
    /// Nothing is written: no reap (`get_study` of a study at rest or one whose workers are all alive), or the stop
    /// of a study already over.
    Quiet,
    /// The reap made here.
    Reap(Reap),
    /// The stop made here.
    Stop,
}

fn state_of(w: &Value) -> Option<&str> {
    w.get("state").and_then(Value::as_str)
}

/// The study as the engine's steps and its hooks see it while a read or a stop runs: the rows' states, the study's
/// status and end mark, the lead's state as the hooks read and write it. Each step mirrors the engine's own
/// (`get_study` with its reap, `worker_finished`, `_machine_lost`, `_settle_round`, `_settle_study`, the hooks in
/// module order); a step that is not one made here answers None (the whole ask is then Python's).
struct Sim {
    rounds: Vec<Value>,
    status: String,
    ended_hook: bool,
    /// versions' hook at the study's end: None when it saves nothing, else whether the family's end is made here
    /// (units/family_end.rs).
    family: Option<bool>,
    meta: Map<String, Value>,
    /// The lead's wake in the chat its state names is made here (and the study reads as the contract's Study).
    wake: bool,
    restart: bool,
    now: f64,
}

fn truthy_at(m: &Map<String, Value>, k: &str) -> bool {
    m.get(k).is_some_and(vocabulary_rs::port::truthy)
}

impl Sim {
    /// `get_study`: a running study, or one with a worker working, is reaped - each silent worker finished, then each
    /// lost one restarted or finished.
    fn get_study(&mut self) -> Option<()> {
        let working = self
            .rounds
            .iter()
            .flat_map(workers)
            .any(|w| state_of(w) == Some("working"));
        if self.status != "running" && !working {
            return Some(());
        }
        let plan = reap_plan(&self.rounds, self.now, self.restart).ok()??;
        for b in &plan.stale {
            self.finish(*b)?;
        }
        for (n, seen) in &plan.gone {
            self.machine_lost(*n, seen)?;
        }
        Some(())
    }

    /// The round holding the build first (`_round_of`), and the worker's place in it.
    fn place(&self, build: i64) -> Option<(usize, usize)> {
        self.rounds.iter().enumerate().find_map(|(i, r)| {
            workers(r)
                .iter()
                .position(|w| w.get("build").and_then(Value::as_i64) == Some(build))
                .map(|j| (i, j))
        })
    }

    /// `worker_finished(ok=False)`: the worker failed (unless it is settled already), its round and its study settled.
    fn finish(&mut self, build: i64) -> Option<()> {
        if let Some((i, j)) = self.place(build) {
            let w = &mut self.rounds[i]["workers"][j];
            if !matches!(state_of(w), Some("done" | "failed")) {
                w["state"] = json!("failed");
            }
            self.settle_round(i)?;
        }
        self.settle_study()
    }

    /// `_machine_lost(st, n, seen)`: the compare-and-set on the worker as seen (same state, attempt and beat), then
    /// restarted (a running study, not lost before) or finished.
    fn machine_lost(&mut self, n: i64, seen: &Value) -> Option<()> {
        let build = seen.get("build").and_then(Value::as_i64)?;
        let restarts = seen.get("lost").and_then(Value::as_i64).unwrap_or(0);
        let again = restarts < MAX_LOSS_RESTARTS && self.status == "running";
        let seen_attempt = attempt(seen).ok()?;
        let Some(i) = self
            .rounds
            .iter()
            .position(|r| r.get("n").and_then(Value::as_i64) == Some(n))
        else {
            return Some(());
        };
        let Some(w) = found(&mut self.rounds[i], build) else {
            return Some(());
        };
        if state_of(w) != Some("working")
            || attempt(w).ok()? != seen_attempt
            || !turn_rs::port::equal(
                w.get("beat").unwrap_or(&Value::Null),
                seen.get("beat").unwrap_or(&Value::Null),
            )
        {
            return Some(());
        }
        if !again {
            return self.finish(build);
        }
        let next = attempt(w).ok()? + 1;
        let m = w.as_object_mut()?;
        for k in ["report", "beat", "beat_s", "step", "of"] {
            m.shift_remove(k);
        }
        m.insert("state".into(), json!("waiting"));
        m.insert("dispatched".into(), json!(false));
        m.insert("attempt".into(), json!(next));
        m.insert("lost".into(), json!(restarts + 1));
        Some(())
    }

    fn settle_round(&mut self, i: usize) -> Option<()> {
        let r = &mut self.rounds[i];
        let settled = workers(r)
            .iter()
            .all(|w| matches!(state_of(w), Some("done" | "failed")));
        if settled && !r.get("done_hook").is_some_and(vocabulary_rs::port::truthy) {
            r["done_hook"] = json!(true);
            let n = r.get("n").and_then(Value::as_i64)?;
            return self.round_done(n);
        }
        Some(())
    }

    fn settle_study(&mut self) -> Option<()> {
        if self.rounds.iter().flat_map(workers).any(out) {
            return Some(());
        }
        if matches!(self.status.as_str(), "ended" | "stopped") && !self.ended_hook {
            self.ended_hook = true;
            return self.study_ended();
        }
        Some(())
    }

    /// `study_lead.on_round_done(study, n)`: nothing without a part known, a round woken already or a study closed;
    /// else the study read again (its reap), and a study still going woken - from the lead's state as it was read
    /// before that read (what the read's own hooks wrote to it is written over, as in Python).
    fn round_done(&mut self, n: i64) -> Option<()> {
        if !truthy_at(&self.meta, "session_id") {
            return Some(());
        }
        let woken = super::study_wake::woken_of(&self.meta)?;
        if woken.contains(&n) || truthy_at(&self.meta, "closed") {
            return Some(());
        }
        let mut meta = self.meta.clone();
        self.get_study()?;
        if !matches!(self.status.as_str(), "running" | "waiting_proceed") {
            return Some(());
        }
        match meta.get_mut("woken") {
            None => {
                meta.insert("woken".into(), json!([n]));
            }
            Some(Value::Array(xs)) => xs.push(json!(n)),
            Some(_) => return None,
        }
        self.meta = meta;
        self.wake.then_some(())
    }

    /// The `study_ended` hooks: the lead's (a study the lead did not close wakes it: its state closed as stopped by
    /// the user), then versions' (a family whose proposal was started saves its set: family_end.rs, or Python's).
    fn study_ended(&mut self) -> Option<()> {
        if truthy_at(&self.meta, "session_id")
            && !truthy_at(&self.meta, "replaced")
            && !truthy_at(&self.meta, "closed")
        {
            if !self.wake {
                return None;
            }
            self.meta.insert("closed".into(), json!(true));
            self.meta.insert("stopped_by_user".into(), json!(true));
        }
        (self.family != Some(false)).then_some(())
    }
}

/// `card_numbers` as `set(st.get("card_numbers") or [])` takes it: none, or a list of values a set holds.
fn numbers_hashable(st: &Map<String, Value>) -> bool {
    match st.get("card_numbers") {
        None | Some(Value::Null) => true,
        Some(Value::Array(xs)) => xs.iter().all(|x| !x.is_array() && !x.is_object()),
        Some(v) => !vocabulary_rs::port::truthy(v),
    }
}

fn text<'a>(st: &'a Map<String, Value>, k: &str) -> &'a str {
    st.get(k).and_then(Value::as_str).unwrap_or_default()
}

/// versions' `study_ended` of the study: None for a study that is no family with a started proposal (nothing saved),
/// else whether its end is made here (units/family_end.rs `foreseen`).
async fn family_of_study(
    conn: &mut sqlx::PgConnection,
    st: &Map<String, Value>,
) -> R<Option<bool>> {
    if text(st, "kind") != "family" {
        return Ok(None);
    }
    super::study_wake::family_end::foreseen(conn, text(st, "id")).await
}

/// The sim of the study as read, with the lead's state `meta` its hooks will read, and whether a wake there is made
/// here (decided only where a hook could wake: a part named, the study not closed).
async fn sim_of(
    conn: &mut sqlx::PgConnection,
    st: &Map<String, Value>,
    rounds: &[Value],
    meta: Map<String, Value>,
    status: &str,
    now: f64,
) -> R<Sim> {
    let wake = if truthy_at(&meta, "session_id") && !truthy_at(&meta, "closed") {
        study_dump(st, rounds).is_ok()
            && super::study_wake::wake_foreseen(meta.get("session_id").unwrap_or(&Value::Null))
                .await?
    } else {
        false
    };
    Ok(Sim {
        rounds: rounds.to_vec(),
        status: status.to_owned(),
        ended_hook: truthy_at(st, "ended_hook"),
        family: family_of_study(conn, st).await?,
        meta,
        wake,
        restart: celery(),
        now,
    })
}

/// `get_study`'s reap of the study as read (`st`, `rounds`): nothing, made here, or Python's.
pub(in crate::units) async fn foresee_read(
    conn: &mut sqlx::PgConnection,
    st: &Map<String, Value>,
    rounds: &[Value],
) -> R<Foreseen> {
    let all: Vec<&Value> = rounds.iter().flat_map(workers).collect();
    if !all.iter().all(|w| w.is_object()) {
        return Ok(Foreseen::Python);
    }
    let working = all.iter().any(|w| state_of(w) == Some("working"));
    if text(st, "status") != "running" && !working {
        return Ok(Foreseen::Quiet);
    }
    let now = now_s();
    let Some(plan) = reap_plan(rounds, now, celery())? else {
        return Ok(Foreseen::Python);
    };
    if plan.is_empty() {
        return Ok(Foreseen::Quiet);
    }
    if !celery()
        || !all.iter().all(|w| readable(w))
        || !numbers_hashable(st)
        || !pool_readable(conn).await
    {
        return Ok(Foreseen::Python);
    }
    let Some(meta) = read_lead(text(st, "id")).await else {
        return Ok(Foreseen::Python);
    };
    let mut sim = sim_of(conn, st, rounds, meta, text(st, "status"), now).await?;
    if sim.get_study().is_none() {
        return Ok(Foreseen::Python);
    }
    Ok(Foreseen::Reap(plan))
}

/// `stop_study` of the study as read, with the lead's state `meta` as its hooks will read it: nothing (over already),
/// made here, or Python's.
pub(in crate::units) async fn foresee_stop(
    conn: &mut sqlx::PgConnection,
    st: &Map<String, Value>,
    rounds: &[Value],
    meta: &Map<String, Value>,
) -> R<Foreseen> {
    if matches!(text(st, "status"), "stopped" | "ended") {
        return Ok(Foreseen::Quiet);
    }
    if !celery()
        || !rounds.iter().flat_map(workers).all(readable)
        || !numbers_hashable(st)
        || !pool_readable(conn).await
    {
        return Ok(Foreseen::Python);
    }
    let mut sim = sim_of(conn, st, rounds, meta.clone(), "stopped", now_s()).await?;
    for r in &mut sim.rounds {
        if let Some(ws) = r.get_mut("workers").and_then(Value::as_array_mut) {
            for w in ws {
                if state_of(w) == Some("waiting")
                    && !w.get("dispatched").is_some_and(vocabulary_rs::port::truthy)
                {
                    w["state"] = json!("done");
                }
            }
        }
    }
    for i in 0..sim.rounds.len() {
        if sim.settle_round(i).is_none() {
            return Ok(Foreseen::Python);
        }
    }
    if sim.settle_study().is_none() {
        return Ok(Foreseen::Python);
    }
    Ok(Foreseen::Stop)
}

/// The first worker of the round holding `build` (`_find`), mutable.
fn found(r: &mut Value, build: i64) -> Option<&mut Value> {
    r.get_mut("workers")
        .and_then(Value::as_array_mut)?
        .iter_mut()
        .find(|w| w.get("build").and_then(Value::as_i64) == Some(build))
}

/// `attempt_of(w)`.
fn attempt(w: &Value) -> R<i64> {
    let a = study_pool_rs::port::attempt_of(w.clone())?;
    a.as_i64()
        .ok_or_else(|| format!("an attempt past i64: {a}"))
}

/// A study read as a hook reads it.
pub(in crate::units) type Read =
    std::pin::Pin<Box<dyn std::future::Future<Output = R<Value>> + Send>>;

/// `study_service.get_study(id)` (as `study_lead.get_study` and versions' hook read a study): the study, reaped when it
/// is running or a worker of it works (the workers it settles run their own hooks, which may read it again), then read
/// again and given as the contract's Study. Err where Python raises (no such study, a shape the model refuses).
pub(in crate::units) fn get_study(id: &str) -> Read {
    let id = id.to_owned();
    Box::pin(async move {
        let mut conn = pool()?.acquire().await.map_err(col)?;
        let Some(st) = study_row(&mut conn, &id, false).await? else {
            return Err("StudyNotFound: That study was not found.".into());
        };
        let rounds = rounds_of(&mut conn, &id)
            .await?
            .ok_or("a round's workers are no list")?;
        drop(conn);
        let working = rounds
            .iter()
            .flat_map(workers)
            .any(|w| state_of(w) == Some("working"));
        if text(&st, "status") != "running" && !working {
            return study_dump(&st, &rounds);
        }
        let plan = reap_plan(&rounds, now_s(), celery())?.ok_or("reaped raised")?;
        if plan.is_empty() {
            return study_dump(&st, &rounds);
        }
        eprintln!("study {id}: a hook's read of the study reaps it again");
        reap(&st, &plan).await?;
        let mut conn = pool()?.acquire().await.map_err(col)?;
        let st = study_row(&mut conn, &id, false)
            .await?
            .ok_or("StudyNotFound: That study was not found.")?;
        let rounds = rounds_of(&mut conn, &id)
            .await?
            .ok_or("a round's workers are no list")?;
        study_dump(&st, &rounds)
    })
}

/// `study_service.reap(st, rounds)` past its choice (`reaped`, foreseen): each silent worker recorded as not
/// delivered, then each lost one started again from the start or recorded as not delivered (`_machine_lost`).
pub(in crate::units) async fn reap(st: &Map<String, Value>, plan: &Reap) -> R<()> {
    let (id, session) = (text(st, "id"), text(st, "session_id"));
    let minutes = silent_minutes();
    for b in &plan.stale {
        worker_failed(
            id,
            *b,
            &format!(
                "Its worker said nothing for over {minutes} minutes, so it was taken as stalled."
            ),
        )
        .await?;
        finish_ledger(
            session,
            id,
            *b,
            Some("not_delivered"),
            &format!("Not delivered: its worker stalled (nothing for over {minutes} minutes)."),
        )
        .await;
    }
    for (n, seen) in &plan.gone {
        machine_lost(st, *n, seen).await?;
    }
    Ok(())
}

/// `_machine_lost`: under the round's lock, a compare-and-set on the worker as it was seen (same attempt, same beat);
/// started again from the start (once, a running study), else recorded as not delivered.
async fn machine_lost(st: &Map<String, Value>, n: i64, seen: &Value) -> R<bool> {
    let (id, session) = (text(st, "id"), text(st, "session_id"));
    let build = seen
        .get("build")
        .and_then(Value::as_i64)
        .ok_or("a lost worker's build is no int")?;
    let restarts = seen.get("lost").and_then(Value::as_i64).unwrap_or(0);
    let again = restarts < MAX_LOSS_RESTARTS && text(st, "status") == "running";
    let when = stamp();
    let seen_attempt = attempt(seen)?;
    let seen_beat = seen.get("beat").cloned().unwrap_or_default();
    let took = update_round_or(id, n, |r| -> R<bool> {
        let Some(w) = found(r, build) else {
            return Ok(false);
        };
        if w.get("state").and_then(Value::as_str) != Some("working")
            || attempt(w)? != seen_attempt
            || !turn_rs::port::equal(w.get("beat").unwrap_or(&Value::Null), &seen_beat)
        {
            return Ok(false);
        }
        if !again {
            return Ok(true);
        }
        let next = attempt(w)? + 1;
        if let Some(m) = w.as_object_mut() {
            for k in ["report", "beat", "beat_s", "step", "of"] {
                m.shift_remove(k);
            }
            m.insert("state".into(), json!("waiting"));
            m.insert("dispatched".into(), json!(false));
            m.insert("attempt".into(), json!(next));
            m.insert("lost".into(), json!(restarts + 1));
            m.insert("doing".into(), json!(LOST_LINE));
            m.insert("since".into(), json!(when));
        }
        Ok(true)
    })
    .await?
    .unwrap_or(false);
    if !took {
        return Ok(false);
    }
    eprintln!(
        "study {id}: build #{build} lost its machine (attempt {seen_attempt}) - {}",
        if again {
            "restarted from the start"
        } else {
            "not delivered"
        }
    );
    if !again {
        let words = if restarts >= MAX_LOSS_RESTARTS {
            lost_twice()
        } else {
            LOST_ENDED.to_owned()
        };
        worker_failed(id, build, &words).await?;
        finish_ledger(
            session,
            id,
            build,
            Some("not_delivered"),
            &format!("Not delivered: {words}"),
        )
        .await;
        return Ok(true);
    }
    let mut conn = pool()?.acquire().await.map_err(col)?;
    let rnd = rounds_of(&mut conn, id)
        .await?
        .unwrap_or_default()
        .into_iter()
        .find(|r| r.get("n").and_then(Value::as_i64) == Some(n));
    drop(conn);
    if let Some(mut rnd) = rnd
        && let Some(w) = found(&mut rnd, build)
    {
        push_worker(st, w).await;
    }
    finish_ledger(session, id, build, None, LOST_LINE).await;
    pump().await?;
    Ok(true)
}

// ------------------------------------------------------------------------------------------------------ the stop

/// `study_service.stop_study`: the study stopped at once (its end now), every worker not yet sent cancelled
/// (`_cancel_waiting`), the study pushed, settled, the pool given out again.
pub(in crate::units) async fn stop_study(id: &str) -> R<()> {
    // (`_require` outside the lock, as Python reads it; the update then sets the stop whatever it finds)
    let mut conn = pool()?.acquire().await.map_err(col)?;
    let Some(first) = study_row(&mut conn, id, false).await? else {
        return Err("StudyNotFound: That study was not found.".into());
    };
    drop(conn);
    if matches!(text(&first, "status"), "stopped" | "ended") {
        return Ok(());
    }
    let when = stamp();
    let mut tx = pool()?.begin().await.map_err(col)?;
    // (`update(...) or st`: a row gone in between leaves the study as first read)
    let mut st = study_row(&mut tx, id, true).await?.unwrap_or(first);
    st.insert("status".into(), json!("stopped"));
    st.insert("ended_at".into(), json!(when));
    write_study(&mut tx, &st).await?;
    tx.commit().await.map_err(col)?;
    cancel_waiting(&st, STOPPED_FIRST).await?;
    let mut conn = pool()?.acquire().await.map_err(col)?;
    if let Some(now) = study_row(&mut conn, id, false).await? {
        let rounds = rounds_of(&mut conn, id).await?.unwrap_or_default();
        drop(conn);
        push_study(&now, &rounds).await;
    }
    settle_study(id).await?;
    pump().await?;
    Ok(())
}

/// `_cancel_waiting`: each round written again with its workers not yet sent cancelled (done, stopped); each pushed
/// and its build recorded as stopped; then every round settled.
async fn cancel_waiting(st: &Map<String, Value>, words: &str) -> R<()> {
    let (id, session) = (text(st, "id"), text(st, "session_id"));
    let when = stamp();
    let mut cancelled: Vec<i64> = Vec::new();
    let mut conn = pool()?.acquire().await.map_err(col)?;
    let rounds = rounds_of(&mut conn, id).await?.unwrap_or_default();
    drop(conn);
    for r in &rounds {
        let n = r.get("n").and_then(Value::as_i64).unwrap_or_default();
        let got = update_round(id, n, |rr| {
            let mut took = Vec::new();
            if let Some(ws) = rr.get_mut("workers").and_then(Value::as_array_mut) {
                for w in ws {
                    if w.get("state").and_then(Value::as_str) == Some("waiting")
                        && !w.get("dispatched").is_some_and(vocabulary_rs::port::truthy)
                        && let Some(m) = w.as_object_mut()
                    {
                        m.insert("state".into(), json!("done"));
                        m.insert("status".into(), json!("stopped"));
                        m.insert("doing".into(), json!(words));
                        m.insert("since".into(), json!(when));
                        took.push(m.get("build").and_then(Value::as_i64).unwrap_or_default());
                    }
                }
            }
            took
        })
        .await?;
        cancelled.extend(got.unwrap_or_default());
    }
    let mut conn = pool()?.acquire().await.map_err(col)?;
    let rounds = rounds_of(&mut conn, id).await?.unwrap_or_default();
    drop(conn);
    for r in &rounds {
        for w in workers(r) {
            let build = w.get("build").and_then(Value::as_i64).unwrap_or_default();
            if cancelled.contains(&build) {
                push_worker(st, w).await;
                finish_ledger(session, id, build, Some("stopped"), words).await;
            }
        }
    }
    for r in &rounds {
        settle_round(id, r.get("n").and_then(Value::as_i64).unwrap_or_default()).await?;
    }
    Ok(())
}

/// `study_lead.retire`'s state for the study: the lead's state marked closed and replaced (`{**meta, ...}`), so its end
/// wakes nobody.
pub(in crate::units) fn retired_meta(meta: &Map<String, Value>) -> Map<String, Value> {
    let mut m = meta.clone();
    m.insert("closed".into(), json!(true));
    m.insert("replaced".into(), json!(true));
    m
}

/// `study_lead.retire`: the lead's state written closed and replaced, then the study stopped through the engine.
pub(in crate::units) async fn retire(id: &str) -> R<()> {
    let meta = read_lead(id).await.unwrap_or_default();
    write_json(&lead_key(id), &Value::Object(retired_meta(&meta))).await?;
    stop_study(id).await
}
