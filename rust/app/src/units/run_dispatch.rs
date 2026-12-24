//! `pipeline_run.dispatch` on the Celery launcher, the one copy every Rust start uses (the plan card's Proceed in
//! press_start.rs, the review's re-run in review_run.rs, the operator's standalone re-run in repair_job_state.rs):
//! the payload checked against the run contract (`dispatch_contract.validate`, dispatch-build-rs), kept on the job
//! (committed on its own), the run launched (`celery.launch`: `run_simulation.apply_async(kwargs=..., task_id=job_id,
//! headers=platform_contract.headers())`, written and published by queue.rs as kombu writes it), then the submission
//! recorded (`JobRepository.mark_launched`, best effort: the launch already happened).
//!
//! `start_gate.require_job` is not asked here: each caller is the request of a pressed button and checks what its own
//! grant allows before it gets here. A launcher other than Celery is Python's (`celery()`), decided by each caller
//! before anything is counted.

use py_compat::truthy;
use serde_json::{Map, Value, json};

use super::run_contract;
use crate::{python_api, stored_json};

type R<T> = Result<T, String>;

/// `run_simulation`'s time limits (`time_limit`, `soft_time_limit`).
const TIME_LIMITS: (i64, i64) = (90000, 86400);

/// `provcfg.PIPELINE_BACKEND == "celery"`.
pub(super) fn celery() -> bool {
    python_api::optional_env("PIPELINE_BACKEND", "celery") == "celery"
}

/// How deep a stored document may nest to be read here (Python's own limit answers far deeper).
const DEPTH_MAX: usize = 200;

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

/// A job's stored dispatch payload (`dispatch_payload::text`) as `dict(payload or {})` reads it: None when it is falsy
/// (SQL NULL included), its items when it is a dict; Err where that is Python's (a truthy payload that is no dict, a
/// dict of its own that reads like a marker, JSON not read here or nested past 200 levels).
pub(super) fn kept_payload(raw: Option<&str>) -> R<Option<Map<String, Value>>> {
    let Some(raw) = raw else { return Ok(None) };
    if depth(raw) > DEPTH_MAX {
        return Err("stored JSON nested too deep".into());
    }
    let v = stored_json::loads_for_ports(raw.as_bytes()).ok_or("stored JSON not read here")?;
    match v {
        Value::Object(m)
            if stored_json::dict(&Value::Object(m.clone())).is_some()
                && !m.contains_key("$object") =>
        {
            Ok(Some(m).filter(|m| !m.is_empty()))
        }
        v if !truthy(&v) => Ok(None),
        _ => Err("a dispatch payload that is no dict".into()),
    }
}

/// Whether queue.rs writes the run's message for this payload as Celery does (`queue::writes_exactly`): plain JSON and
/// the markers a stored document is read with (an int past 64 bits, NaN and the infinities, half of a surrogate pair, a
/// dict of the document's own that reads like a marker) are; a payload holding any other marker is Python's, decided
/// before anything is written.
pub(super) fn celery_writes(v: &Value) -> bool {
    crate::queue::writes_exactly(v)
}

fn keys(names: &[&str]) -> Value {
    Value::Array(names.iter().map(|n| json!(n)).collect())
}

/// `pipeline_run.dispatch(db, str(job_id), payload)` on Celery. The error is the text the failing step raised (the
/// contract's refusal as dispatch-build-rs words it, the store's, the broker's): press_start.rs keeps it as the launch
/// error, so it must not change.
pub(super) async fn dispatch(job_id: uuid::Uuid, payload: &Value) -> R<()> {
    let job_text = job_id.to_string();
    let (accepted, required) = (keys(run_contract::ACCEPTED), keys(run_contract::REQUIRED));
    dispatch_build_rs::port::validate_with(
        payload.clone(),
        format!("dispatch job {job_text}"),
        accepted.clone(),
        required.clone(),
    )?;
    // (no stored document holds a marker queue.rs refuses - review_run.rs and repair_job_state.rs hand such a payload to
    // Python before counting - so only a port's own could reach here: refused before the payload is kept, never
    // launched with a message Celery would not write)
    if !celery_writes(payload) {
        return Err(format!(
            "dispatch job {job_text}: a payload value the Celery writer does not write as kombu does"
        ));
    }
    let pool = crate::db::pool().ok_or("database settings unreadable")?;
    sqlx::query(
        "UPDATE simulation_jobs SET dispatch_payload = $2::text::jsonb, updated_at = now() WHERE simulation_jobs.id = $1",
    )
    .bind(job_id)
    .bind(stored_json::dumps(&stored_json::from_port(payload.clone())))
    .execute(pool)
    .await
    .map_err(|e| e.to_string())?;
    let kwargs = dispatch_build_rs::port::to_run_kwargs_with(
        payload.clone(),
        format!("celery launch job {job_text}"),
        accepted,
        required,
    )?;
    launch(&job_text, stored_json::from_port(kwargs)).await?;
    // `mark_launched`: one moment for both columns, as `datetime.now(UTC)` is taken once
    let now = chrono::Utc::now();
    let marked = sqlx::query(
        "UPDATE simulation_jobs SET pipeline_dispatch_state = 'submitted', pipeline_backend = $2, \
         pipeline_submitted_at = $3, updated_at = $3 WHERE simulation_jobs.id = $1 AND \
         simulation_jobs.pipeline_submitted_at IS NULL",
    )
    .bind(job_id)
    .bind("celery")
    .bind(now)
    .execute(pool)
    .await;
    if let Err(e) = marked {
        eprintln!("dispatch: job {job_text} launched but its submission record failed: {e}");
    }
    Ok(())
}

/// `celery.launch`: the message on `simulation_jobs` (queue.rs: the envelope, the headers in Celery's order with the
/// contract's last, the publish tried again as Celery's retry policy tries it).
async fn launch(job_id: &str, kwargs: Value) -> R<()> {
    let Value::Object(kwargs) = kwargs else {
        return Err("the run's kwargs are no dict".into());
    };
    crate::queue::apply_async_with(
        crate::queue::Send {
            task: "worker.tasks.run_simulation",
            args: vec![],
            kwargs,
            task_id: Some(job_id.to_owned()),
            soft_time_limit: Some(TIME_LIMITS.1),
            time_limit: Some(TIME_LIMITS.0),
            countdown: None,
        },
        &[(run_contract::HEADER, json!(run_contract::RUN_CONTRACT))],
    )
    .await?;
    eprintln!("pipeline dispatched via celery - job_id={job_id}");
    Ok(())
}
