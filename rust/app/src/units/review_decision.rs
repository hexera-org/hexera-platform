//! `POST /api/v1/simulation/{job_id}/review/decision` with per-defect review on (`api/v1/repair_review.py` `decide`):
//! an engineer's answer on one item of a parked run's review - accept its proposal, leave it, or redirect it in their
//! own words, which the interpreter (`agents/repair_review/interpreter.py`) turns into a catalogue directive by asking
//! the model (the repair-review round of the intake route, through the router `crate::models` installs).
//!
//! The words, the prompt and the reading of the model's answer are repair-redirect-rs (gated against
//! `contracts/repair_redirect.py`); the rest is the route's glue, checked against Python by
//! rust/tools/check_review_decision.sh (answers, rows, the provider's requests and the telemetry).
//!
//! `apply_all` (the group decision: the sample's direction repeated over the group's open members) is answered here
//! too: the direction is review-rerun-rs's `settled_direction_of` (gated against `application/review_rerun.py`
//! `_settled_direction`), the writes `RepairReviewRepository.record_group_decision` and `record_decision` as Python
//! makes them. It asks no model, so it needs neither the model layer nor the interpreter's settings.
//!
//! Left to Python, decided before anything is counted: a one-item answer in a process whose model layer is not
//! installed (`crate::models`) or with settings the interpreter refuses, a sample size Python's `int()` alone reads,
//! and a run whose stored items hold JSON this model does not read exactly (`stored_json::loads_for_ports`). The
//! route runs in its own task, so a client that goes away does not cut its writes short. `_log_decision`'s training
//! event has no effect in the API process (no capture scope is bound there: the record is dropped with a warning).

use axum::extract::Request;
use axum::http::StatusCode;
use axum::response::Response;
use chrono::{DateTime, Utc};
use model_inference::router::RoundRequest;
use model_inference::settings::{bool_env, optional_env};
use py_compat::truthy;
use repair_redirect_rs::port as words;
use review_rerun_rs::port as rerun;
use serde_json::{Value, json};
use sqlx::Row;

use crate::auth::{self, Credential};
use crate::python_api;
use crate::stored_json;
use crate::validation::Values;

const UNIT: &str = "review_decision";
const ITEM_COLUMNS: &str = "id, group_key, defect_code, entity_type, entity_index, fingerprint, \
     measurements::text AS measurements, message, pairing_key, proposal::text AS proposal, state, \
     decision::text AS decision, decided_at";
const OPEN_PARKS: &str = "SELECT repair_review_parks.id FROM repair_review_parks WHERE repair_review_parks.status = 'open'";

/// The interpreter's settings, as `settings/cad_repair.py` reads them at import (the catalogue's consent flags and
/// the round's timeout); Err where that import raises.
struct Config {
    system: String,
    catalogue: Value,
    limits: String,
    timeout_s: f64,
}

fn config() -> Result<Config, String> {
    let flag = |name: &str| bool_env(name, "false").map_err(|e| e.to_string());
    let (split, fragment, rebuild, close, resolve) = (
        flag("CAD_REPAIR_SPLIT_CLOSED_FACES")?,
        flag("CAD_REPAIR_FRAGMENT_BODIES")?,
        flag("CAD_REPAIR_REBUILD_FACE")?,
        flag("CAD_REPAIR_CLOSE_WIRE_GAPS")?,
        flag("CAD_REPAIR_RESOLVE_SUB_MESH_GAP")?,
    );
    let timeout_s =
        model_inference::py::float(&optional_env("CAD_REPAIR_REVIEW_LLM_TIMEOUT_S", "20.0"))?;
    // `asyncio.wait_for` with a timeout that is no positive finite number: how far the call gets is a race; past a
    // billion seconds it never ends, which a Duration cannot hold
    if !(timeout_s.is_finite() && timeout_s > 0.0 && timeout_s < 1e9) {
        return Err(format!("CAD_REPAIR_REVIEW_LLM_TIMEOUT_S={timeout_s}"));
    }
    Ok(Config {
        system: words::interpreter_system(words::catalogue_lines(
            split, fragment, rebuild, close, resolve,
        )?)?,
        catalogue: words::catalogue_names(split, fragment, rebuild, close, resolve)?,
        limits: words::limits_words(rebuild, close)?,
        timeout_s,
    })
}

/// One review item as the route reads it (`RepairReviewItem`), its JSON columns as `json.loads` reads them.
struct Item {
    id: uuid::Uuid,
    group_key: String,
    defect_code: String,
    entity_type: String,
    entity_index: i32,
    fingerprint: String,
    measurements: Value,
    message: Option<String>,
    pairing_key: Option<String>,
    proposal: Value,
    state: String,
    decision: Value,
    decided_at: Option<DateTime<Utc>>,
}

fn loaded(raw: Option<String>) -> Result<Value, String> {
    match raw {
        None => Ok(Value::Null),
        Some(t) => stored_json::loads_for_ports(t.as_bytes())
            .ok_or_else(|| "stored JSON not read here".to_owned()),
    }
}

fn read_item(r: &sqlx::postgres::PgRow) -> Result<Item, String> {
    let col = |e: sqlx::Error| e.to_string();
    Ok(Item {
        id: r.try_get("id").map_err(col)?,
        group_key: r.try_get("group_key").map_err(col)?,
        defect_code: r.try_get("defect_code").map_err(col)?,
        entity_type: r.try_get("entity_type").map_err(col)?,
        entity_index: r.try_get("entity_index").map_err(col)?,
        fingerprint: r.try_get("fingerprint").map_err(col)?,
        measurements: loaded(r.try_get("measurements").map_err(col)?)?,
        message: r.try_get("message").map_err(col)?,
        pairing_key: r.try_get("pairing_key").map_err(col)?,
        proposal: loaded(r.try_get("proposal").map_err(col)?)?,
        state: r.try_get("state").map_err(col)?,
        decision: loaded(r.try_get("decision").map_err(col)?)?,
        decided_at: r.try_get("decided_at").map_err(col)?,
    })
}

impl Item {
    /// The fields of `_item_dict` the interpreter reads.
    fn as_dict(&self) -> Value {
        json!({
            "id": self.id.to_string(), "group_key": self.group_key, "defect_code": self.defect_code,
            "entity_type": self.entity_type, "entity_index": self.entity_index, "fingerprint": self.fingerprint,
            "measurements": if truthy(&self.measurements) { self.measurements.clone() } else { json!({}) },
            "message": self.message, "pairing_key": self.pairing_key.clone().unwrap_or_default(),
            "proposal": self.proposal, "state": self.state,
        })
    }

    fn paired(&self) -> bool {
        self.pairing_key.as_deref().is_some_and(|k| !k.is_empty())
    }

    /// `(m.decision or {}).get("covered_by")`; Err (Python's AttributeError) for a stored decision that is no dict.
    fn covered_by(&self) -> Result<Value, String> {
        if !truthy(&self.decision) {
            return Ok(Value::Null);
        }
        let d = stored_json::dict(&self.decision)
            .ok_or("AttributeError: decision has no attribute 'get'")?;
        let d = match d.get("$object").filter(|_| d.len() == 1) {
            Some(Value::Object(inner)) => inner,
            _ => d,
        };
        Ok(d.get("covered_by").cloned().unwrap_or(Value::Null))
    }
}

/// Whether per-defect review is switched on (`CAD_REPAIR_REVIEW_ENABLED`, a boolean).
pub fn review_on() -> bool {
    bool_env("CAD_REPAIR_REVIEW_ENABLED", "false") == Ok(true)
}

/// `int(rcfg.CAD_REPAIR_REVIEW_SAMPLE_SIZE)` read alike by Python and by review-rerun-rs.
fn sample_size_read() -> bool {
    let raw = python_api::optional_env("CAD_REPAIR_REVIEW_SAMPLE_SIZE", "3");
    let ours = raw.trim().replace('_', "").parse::<i128>().ok();
    matches!((python_api::int_env("CAD_REPAIR_REVIEW_SAMPLE_SIZE", "3"), ours), (Ok(a), Some(b)) if i128::from(a) == b)
}

/// The route with review on. `values` is the request as the validator read it (`DecisionIn`).
pub async fn handle(job_id: uuid::Uuid, values: &Values, req: Request) -> Response {
    let ask = Ask {
        job_id,
        action: values.str("action").unwrap_or_default().to_owned(),
        item_id: values.uuid("item_id"),
        text: py_compat::strip(values.str("text").unwrap_or_default()).to_owned(),
        group_key: values.str("group_key").unwrap_or_default().to_owned(),
    };
    match tokio::spawn(answer(ask, req)).await {
        Ok(res) => res,
        Err(e) => python_api::server_error(UNIT, e),
    }
}

async fn answer(ask: Ask, req: Request) -> Response {
    let pool = crate::db::pool();
    let cfg = config();
    // before anything is counted: what is Python's
    let python = if ask.action == "apply_all" {
        !sample_size_read()
    } else {
        !crate::models::ready() || cfg.is_err()
    } || pool.is_none()
        || !match pool {
            Some(pool) => readable(pool, ask.job_id).await,
            None => false,
        };
    let (Some(pool), false) = (pool, python) else {
        return super::to_python(req).await;
    };
    let counted = crate::rate_limit::plan(&req);
    let headers = req.headers().clone();
    drop(req);
    if let Some(limited) = crate::rate_limit::enforce(counted).await {
        return limited;
    }
    let p = match auth::resolve(&headers).await {
        Credential::Resolved(p) => p,
        Credential::Refused(res) => return res,
        Credential::Proxy => return python_api::server_error(UNIT, "unexpected credential"),
    };
    match decide(pool, &p, &ask, cfg.as_ref().ok()).await {
        Ok((status, body)) => python_api::json_dumps(status, &body),
        Err(e) => python_api::server_error(UNIT, e),
    }
}

/// How deep a JSON text nests (brackets outside strings).
fn depth(text: &str) -> usize {
    let (mut deepest, mut now, mut quoted, mut escaped) = (0, 0usize, false, false);
    for c in text.chars() {
        match (quoted, escaped, c) {
            (true, true, _) => escaped = false,
            (true, false, '\\') => escaped = true,
            (_, false, '"') => quoted = !quoted,
            (false, _, '[' | '{') => {
                now += 1;
                deepest = deepest.max(now);
            }
            (false, _, ']' | '}') => now = now.saturating_sub(1),
            _ => {}
        }
    }
    deepest
}

/// Whether every stored item of the run reads here exactly as `json.loads` reads it (a read only: nothing counted):
/// a document nested past 200 levels is Python's (its own recursion limit answers somewhere far deeper).
async fn readable(pool: &sqlx::PgPool, job_id: uuid::Uuid) -> bool {
    let rows = sqlx::query(
        "SELECT measurements::text AS m, proposal::text AS p, decision::text AS d FROM repair_review_items \
         WHERE repair_review_items.job_id = $1",
    )
    .bind(job_id)
    .fetch_all(pool)
    .await;
    rows.is_ok_and(|rows| {
        rows.iter().all(|r| {
            ["m", "p", "d"].iter().all(|c| {
                r.try_get::<Option<String>, _>(*c).is_ok_and(|raw| {
                    raw.as_deref().is_none_or(|t| depth(t) <= 200) && loaded(raw).is_ok()
                })
            })
        })
    })
}

struct Ask {
    job_id: uuid::Uuid,
    action: String,
    item_id: Option<uuid::Uuid>,
    /// `(body.text or "").strip()`
    text: String,
    /// `body.group_key or ""`
    group_key: String,
}

fn detail(status: StatusCode, text: &str) -> (StatusCode, Value) {
    (status, json!({ "detail": text }))
}

type Answer = Result<(StatusCode, Value), String>;

/// `decide` after the credential, for one item (`accept`, `leave`, `redirect`).
async fn decide(
    pool: &sqlx::PgPool,
    p: &auth::Principal,
    ask: &Ask,
    cfg: Option<&Config>,
) -> Answer {
    let col = |e: sqlx::Error| e.to_string();
    let mut tx = pool.begin().await.map_err(col)?;
    let (where_, arg) = super::scope("simulation_jobs", p);
    let job = sqlx::query(&format!(
        "SELECT simulation_jobs.status::text AS status FROM simulation_jobs \
         WHERE simulation_jobs.id = $2::uuid AND {where_}"
    ))
    .bind(arg)
    .bind(ask.job_id)
    .fetch_optional(&mut *tx)
    .await
    .map_err(col)?;
    let Some(job) = job else {
        return Ok(detail(StatusCode::NOT_FOUND, "Job not found"));
    };
    let status: String = job.try_get("status").map_err(col)?;
    let park_sql = "SELECT repair_review_parks.id FROM repair_review_parks WHERE repair_review_parks.job_id = $1 \
         AND repair_review_parks.status = 'open' ORDER BY repair_review_parks.created_at DESC LIMIT 1";
    let park: Option<uuid::Uuid> = if status == "pending_review" {
        sqlx::query_scalar(park_sql)
            .bind(ask.job_id)
            .fetch_optional(&mut *tx)
            .await
            .map_err(col)?
    } else {
        None
    };
    let Some(park) = park else {
        return Ok(detail(
            StatusCode::CONFLICT,
            "This run is not waiting for a review",
        ));
    };
    let rows = sqlx::query(&format!(
        "SELECT {ITEM_COLUMNS} FROM repair_review_items WHERE repair_review_items.job_id = $1 \
         AND repair_review_items.park_id = $2 \
         ORDER BY repair_review_items.group_key, repair_review_items.entity_index, repair_review_items.id"
    ))
    .bind(ask.job_id)
    .bind(park)
    .fetch_all(&mut *tx)
    .await
    .map_err(col)?;
    let items = rows.iter().map(read_item).collect::<Result<Vec<_>, _>>()?;
    if ask.action == "apply_all" {
        let answer = apply_all(&mut tx, ask, park, park_sql, &items).await;
        // the park's lock let go before the answer goes out, written or not
        match &answer {
            Ok((StatusCode::OK, _)) => tx.commit().await.map_err(col)?,
            _ => tx.rollback().await.map_err(col)?,
        }
        return answer;
    }
    let cfg = cfg.ok_or("the interpreter's settings were refused")?;
    let Some(item) = items.iter().find(|i| Some(i.id) == ask.item_id) else {
        return Ok(detail(StatusCode::NOT_FOUND, "Review item not found"));
    };
    let mut covered: Vec<&Item> = Vec::new();
    let (decision, state, reply) = match ask.action.as_str() {
        "redirect" => {
            if ask.text.is_empty() {
                return Ok(detail(
                    StatusCode::UNPROCESSABLE_ENTITY,
                    "Say what you want tried instead",
                ));
            }
            let group: Vec<Value> = items
                .iter()
                .filter(|i| i.group_key == item.group_key)
                .map(Item::as_dict)
                .collect();
            let interp = interpret(
                &ask.text,
                &item.as_dict(),
                &group,
                &ask.job_id.to_string(),
                cfg,
            )
            .await;
            if interp["kind"] != "directive" {
                let playback = interp["playback"].clone();
                let reason = if truthy(&interp["reason"]) {
                    interp["reason"].clone()
                } else {
                    playback.clone()
                };
                return Ok((
                    StatusCode::OK,
                    stored_json::from_port(json!({
                        "kind": "refusal", "playback": playback, "reason": reason,
                    })),
                ));
            }
            let mut playback = interp["playback"].clone();
            let mut directive = json!({
                "op": interp["op"], "targets": interp["targets"], "defect_code": interp["defect_code"],
                "defect_fingerprint": interp["defect_fingerprint"], "source": "engineer",
                "item_id": item.id.to_string(),
            });
            if interp["scope"] == "group" {
                let Some((members, said)) = group_scope(item, &items, &playback)? else {
                    let reason = "this defect is one of a pair, and the answer for one changes what \
                                  its partner means, so it can't cover the group - say what to do \
                                  with this one alone";
                    return Ok((
                        StatusCode::OK,
                        json!({ "kind": "refusal", "playback": reason, "reason": reason }),
                    ));
                };
                (covered, playback) = (members, said);
                let fps = std::iter::once(item)
                    .chain(covered.iter().copied())
                    .map(|m| m.fingerprint.clone());
                directive["targets"] = json!(fps.filter(|f| !f.is_empty()).collect::<Vec<_>>());
            }
            let decision = json!({
                "action": "redirect", "text": ask.text, "directive": directive,
                "playback": playback, "scope": interp["scope"],
            });
            let ids: Vec<String> = covered.iter().map(|m| m.id.to_string()).collect();
            (
                decision,
                "redirected",
                json!({ "kind": "directive", "playback": playback, "covered": ids }),
            )
        }
        "accept" => {
            let op = stored_json::dict(&item.proposal).map(|d| {
                match d.get("$object").filter(|_| d.len() == 1) {
                    Some(Value::Object(inner)) => inner.get("op").cloned(),
                    _ => d.get("op").cloned(),
                }
            });
            if !op.flatten().is_some_and(|op| truthy(&op)) {
                return Ok(detail(
                    StatusCode::CONFLICT,
                    "Nothing was proposed for this defect; leave it or redirect it",
                ));
            }
            (
                json!({ "action": "accept", "proposal": item.proposal }),
                "accepted",
                json!({ "kind": "accepted" }),
            )
        }
        _ => (
            json!({ "action": "leave" }),
            "left",
            json!({ "kind": "left" }),
        ),
    };
    let decision = stored_json::from_port(decision);
    let reply = stored_json::from_port(reply);
    // `_lock_park_or_409`
    let locked: Option<uuid::Uuid> = sqlx::query_scalar(&format!("{park_sql} FOR UPDATE"))
        .bind(ask.job_id)
        .fetch_optional(&mut *tx)
        .await
        .map_err(col)?;
    if locked != Some(park) {
        return Ok(detail(
            StatusCode::CONFLICT,
            "This review is already closed",
        ));
    }
    if !record(&mut tx, item.id, state, &decision).await? {
        return Ok(detail(
            StatusCode::CONFLICT,
            "This review is already closed",
        ));
    }
    let text = &decision["text"];
    for member in &covered {
        let answer = json!({
            "action": "redirect", "scope": "group", "covered_by": item.id.to_string(),
            "text": text, "playback": decision["playback"],
        });
        if !record(&mut tx, member.id, "redirected", &answer).await? {
            return Ok(detail(
                StatusCode::CONFLICT,
                "This review is already closed",
            ));
        }
    }
    // a new answer on this item un-covers the members its old group redirect held
    let mine = json!(item.id.to_string());
    let mut orphaned = Vec::new();
    for m in &items {
        // `record_decision` re-read this item and the covered ones (`populate_existing`): this item's decision is the
        // one just written, which covers nothing
        if m.id != item.id && !covered.iter().any(|c| c.id == m.id) && m.covered_by()? == mine {
            orphaned.push(m.id);
        }
    }
    if !orphaned.is_empty() {
        sqlx::query(&format!(
            "UPDATE repair_review_items SET state = 'open', decision = 'null'::jsonb, decided_at = NULL \
             WHERE repair_review_items.id = ANY($1) AND repair_review_items.state = 'redirected' \
             AND (repair_review_items.decision -> 'covered_by') IS NOT NULL \
             AND repair_review_items.park_id IN ({OPEN_PARKS})"
        ))
        .bind(&orphaned)
        .execute(&mut *tx)
        .await
        .map_err(col)?;
    }
    tx.commit().await.map_err(col)?;
    Ok((StatusCode::OK, reply))
}

/// `RepairReviewRepository.record_decision`: false where the item's park has closed (`ParkClosedError`).
async fn record(
    tx: &mut sqlx::Transaction<'_, sqlx::Postgres>,
    id: uuid::Uuid,
    state: &str,
    decision: &Value,
) -> Result<bool, String> {
    let col = |e: sqlx::Error| e.to_string();
    // Python's json.dumps of the dict, read by Postgres (a value it refuses fails the write there too)
    let done = sqlx::query(&format!(
        "UPDATE repair_review_items SET state = $1, decision = $2::text::jsonb, decided_at = $3 \
         WHERE repair_review_items.id = $4 \
         AND (repair_review_items.park_id IS NULL OR repair_review_items.park_id IN ({OPEN_PARKS}))"
    ))
    .bind(state)
    .bind(stored_json::dumps(decision))
    .bind(Utc::now())
    .bind(id)
    .execute(&mut **tx)
    .await
    .map_err(col)?;
    let exists: Option<uuid::Uuid> = sqlx::query_scalar(
        "SELECT repair_review_items.id FROM repair_review_items WHERE repair_review_items.id = $1",
    )
    .bind(id)
    .fetch_optional(&mut **tx)
    .await
    .map_err(col)?;
    if exists.is_none() {
        return Err(format!("LookupError: no repair review item {id}"));
    }
    Ok(done.rows_affected() > 0)
}

/// `_group_scope`: the members a group redirect covers and its playback, None for an item that is one of a pair.
fn group_scope<'a>(
    item: &Item,
    items: &'a [Item],
    playback: &Value,
) -> Result<Option<(Vec<&'a Item>, Value)>, String> {
    if item.paired() {
        return Ok(None);
    }
    let mine = json!(item.id.to_string());
    let same: Vec<&Item> = items
        .iter()
        .filter(|m| m.group_key == item.group_key && m.id != item.id)
        .collect();
    let mut covered = Vec::new();
    for m in &same {
        if !m.fingerprint.is_empty()
            && !m.paired()
            && (m.state == "open" || m.covered_by()? == mine)
        {
            covered.push(*m);
        }
    }
    let n = same.iter().filter(|m| m.paired()).count();
    let playback = if n == 0 {
        playback.clone()
    } else {
        let (what, verb) = if n == 1 {
            ("defect", "is")
        } else {
            ("defects", "are")
        };
        let said = playback
            .as_str()
            .ok_or("a playback holding half of a surrogate pair")?;
        json!(format!(
            "{said} - {n} paired {what} in this group {verb} left out: each one needs its own review"
        ))
    };
    Ok(Some((covered, playback)))
}

/// `interpreter.interpret`: total, a refusal for anything that goes wrong.
async fn interpret(text: &str, item: &Value, group: &[Value], job_id: &str, cfg: &Config) -> Value {
    let read = async {
        let user = words::interpreter_user(text.to_owned(), item.clone(), json!(group), None)?;
        let reply = ask_model(&cfg.system, &user, job_id, cfg.timeout_s).await?;
        words::judged(
            reply,
            item.clone(),
            json!(group),
            cfg.catalogue.clone(),
            cfg.limits.clone(),
        )
    };
    match read.await {
        Ok(interp) => interp,
        Err(e) => {
            eprintln!(
                "repair review interpreter failed: {}",
                e.split(':').next().unwrap_or_default()
            );
            let reason = words::honest(json!("i could not read that redirect"), cfg.limits.clone())
                .unwrap_or_else(|_| json!(""));
            json!({ "kind": "refusal", "reason": reason, "playback": reason })
        }
    }
}

/// `_wire.ask`: one bounded round; the reply's JSON object, or None for any failure of the call.
async fn ask_model(
    system: &str,
    user: &str,
    job_id: &str,
    timeout_s: f64,
) -> Result<Option<Value>, String> {
    let mut r = RoundRequest::new(vec![
        json!({ "role": "system", "content": system }),
        json!({ "role": "user", "content": user }),
    ]);
    r.job_id = job_id.to_owned();
    let call = model_inference::router::call_repair_review_model(r, None);
    let result =
        match tokio::time::timeout(std::time::Duration::from_secs_f64(timeout_s), call).await {
            Ok(Ok(result)) if result.ok() => result,
            Ok(Ok(_)) => return Ok(None),
            Ok(Err(e)) => {
                eprintln!("repair review model call failed: {}", e.class);
                return Ok(None);
            }
            Err(_) => {
                eprintln!("repair review model call failed: TimeoutError");
                return Ok(None);
            }
        };
    words::parse_object(result.assistant_text)
}

/// `RepairReviewRepository.record_group_decision`: every still-open, unpaired item of the job's group (under an open
/// park, or under none) decided at once; how many changed.
async fn record_group(
    tx: &mut sqlx::Transaction<'_, sqlx::Postgres>,
    job_id: uuid::Uuid,
    group_key: &str,
    state: &str,
    decision: &Value,
) -> Result<u64, String> {
    let done = sqlx::query(&format!(
        "UPDATE repair_review_items SET state = $1, decision = $2::text::jsonb, decided_at = $3 \
         WHERE repair_review_items.job_id = $4 AND repair_review_items.group_key = $5 \
         AND repair_review_items.pairing_key = '' AND repair_review_items.state = 'open' \
         AND (repair_review_items.park_id IS NULL OR repair_review_items.park_id IN ({OPEN_PARKS}))"
    ))
    .bind(state)
    .bind(stored_json::dumps(&stored_json::from_port(
        decision.clone(),
    )))
    .bind(Utc::now())
    .bind(job_id)
    .bind(group_key)
    .execute(&mut **tx)
    .await
    .map_err(|e| e.to_string())?;
    Ok(done.rows_affected())
}

/// `decide`'s `apply_all`, inside the route's transaction (the caller commits a 200 and rolls back the rest).
async fn apply_all(
    tx: &mut sqlx::Transaction<'_, sqlx::Postgres>,
    ask: &Ask,
    park: uuid::Uuid,
    park_sql: &str,
    items: &[Item],
) -> Answer {
    let members: Vec<&Item> = items
        .iter()
        .filter(|i| i.group_key == ask.group_key)
        .collect();
    if members.is_empty() {
        return Ok(detail(StatusCode::NOT_FOUND, "Review group not found"));
    }
    if members.iter().any(|m| m.paired()) {
        return Ok(detail(
            StatusCode::CONFLICT,
            "This group holds paired defects; decide each one on its own",
        ));
    }
    // `_settled_direction(members)`, the times as microseconds (they order as the datetimes do)
    let sample: Vec<Value> = members
        .iter()
        .map(|m| json!({"state": m.state, "decided_at": m.decided_at.map(|t| t.timestamp_micros()), "decision": m.decision}))
        .collect();
    let settled = rerun::settled_direction_of(Value::Array(sample))?;
    let (direction, settled_on) = match settled.as_slice() {
        [Value::String(d), k] => (
            d.clone(),
            k.as_u64()
                .and_then(|k| members.get(usize::try_from(k).ok()?))
                .ok_or("settled_direction_of named no member")?,
        ),
        _ => {
            return Ok(detail(
                StatusCode::CONFLICT,
                "Answer the sample first; apply-all repeats what you decided there",
            ));
        }
    };
    let proposal = members
        .iter()
        .map(|m| &m.proposal)
        .find(|p| truthy(p))
        .cloned();
    // `_lock_park_or_409`
    let locked: Option<uuid::Uuid> = sqlx::query_scalar(&format!("{park_sql} FOR UPDATE"))
        .bind(ask.job_id)
        .fetch_optional(&mut **tx)
        .await
        .map_err(|e| e.to_string())?;
    if locked != Some(park) {
        return Ok(detail(
            StatusCode::CONFLICT,
            "This review is already closed",
        ));
    }
    let from = settled_on.id.to_string();
    let changed = match direction.as_str() {
        "leave" => {
            let decision = json!({"action": "apply_all", "direction": "leave", "from_item": from});
            record_group(tx, ask.job_id, &ask.group_key, "left", &decision).await?
        }
        "redirect" => {
            // `dict((settled_on.decision or {}).get("directive") or {})`
            let directive = turn_rs::port::dicts::get_in(&settled_on.decision, "directive")?;
            let shape = turn_rs::port::dicts::py_dict(&Some(directive))?;
            let op = shape
                .iter()
                .find(|(k, _)| k.as_str() == Some("op"))
                .map(|(_, v)| v.clone())
                .filter(truthy);
            let Some(op) = op else {
                return Ok(detail(
                    StatusCode::CONFLICT,
                    "The sample's redirect carries no operation to repeat; answer the rest one by one",
                ));
            };
            let mut changed = 0;
            for m in members
                .iter()
                .filter(|m| m.state == "open" && !m.fingerprint.is_empty())
            {
                let directive = json!({
                    "op": op, "targets": [m.fingerprint], "defect_code": m.defect_code,
                    "defect_fingerprint": m.fingerprint, "source": "engineer", "item_id": m.id.to_string(),
                });
                let decision = stored_json::from_port(json!({
                    "action": "apply_all", "direction": "redirect", "from_item": from, "directive": directive,
                }));
                if !record(tx, m.id, "redirected", &decision).await? {
                    return Ok(detail(
                        StatusCode::CONFLICT,
                        "This review is already closed",
                    ));
                }
                changed += 1;
            }
            changed
        }
        _ => {
            let Some(proposal) = proposal else {
                return Ok(detail(
                    StatusCode::CONFLICT,
                    "Nothing was proposed for this group, so there is nothing to apply",
                ));
            };
            let decision =
                json!({"action": "apply_all", "direction": "accept", "proposal": proposal});
            record_group(tx, ask.job_id, &ask.group_key, "accepted", &decision).await?
        }
    };
    if changed == 0 {
        return Ok(detail(
            StatusCode::CONFLICT,
            "Every item in this group is already decided",
        ));
    }
    Ok((
        StatusCode::OK,
        json!({ "kind": "applied", "changed": changed, "direction": direction }),
    ))
}
