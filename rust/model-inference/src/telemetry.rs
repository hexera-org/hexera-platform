//! `contracts/inference_telemetry.py` (the record, the sink binding, who-asked labels) and its Redis
//! sink (`adapters/inference_telemetry/redis.py`): every costed model call, kept per deployment and
//! per job.

use std::future::Future;
use std::sync::{Arc, OnceLock, RwLock};

use serde_json::{Map, Value, json};

use crate::capacity::BoxFuture;

/// `InferenceCall`, field for field and in its declaration order (`as_record` keeps that order).
#[derive(Clone, Debug, PartialEq)]
pub struct InferenceCall {
    pub job_id: String,
    pub role: String,
    pub route_id: String,
    pub provider: String,
    pub model: String,
    pub target: String,
    pub selection_reason: String,
    pub queue_wait_s: f64,
    pub active_at_admission: i64,
    pub attempts: i64,
    pub circuit_state: String,
    pub started_at: String,
    pub ended_at: String,
    pub latency_s: f64,
    pub ttft_s: Option<f64>,
    pub input_tokens: i64,
    pub cached_input_tokens: i64,
    pub output_tokens: i64,
    pub estimated_cost_usd: f64,
    pub provider_status: String,
    pub failure_category: String,
    pub timed_out: bool,
    pub cancelled: bool,
    pub failover_occurred: bool,
    pub caller: String,
    pub purpose: String,
}

impl InferenceCall {
    /// `dataclasses.asdict(call)`.
    pub fn as_record(&self) -> Value {
        let mut m = Map::new();
        m.insert("job_id".into(), json!(self.job_id));
        m.insert("role".into(), json!(self.role));
        m.insert("route_id".into(), json!(self.route_id));
        m.insert("provider".into(), json!(self.provider));
        m.insert("model".into(), json!(self.model));
        m.insert("target".into(), json!(self.target));
        m.insert("selection_reason".into(), json!(self.selection_reason));
        m.insert("queue_wait_s".into(), json!(self.queue_wait_s));
        m.insert(
            "active_at_admission".into(),
            json!(self.active_at_admission),
        );
        m.insert("attempts".into(), json!(self.attempts));
        m.insert("circuit_state".into(), json!(self.circuit_state));
        m.insert("started_at".into(), json!(self.started_at));
        m.insert("ended_at".into(), json!(self.ended_at));
        m.insert("latency_s".into(), json!(self.latency_s));
        m.insert("ttft_s".into(), json!(self.ttft_s));
        m.insert("input_tokens".into(), json!(self.input_tokens));
        m.insert(
            "cached_input_tokens".into(),
            json!(self.cached_input_tokens),
        );
        m.insert("output_tokens".into(), json!(self.output_tokens));
        m.insert("estimated_cost_usd".into(), json!(self.estimated_cost_usd));
        m.insert("provider_status".into(), json!(self.provider_status));
        m.insert("failure_category".into(), json!(self.failure_category));
        m.insert("timed_out".into(), json!(self.timed_out));
        m.insert("cancelled".into(), json!(self.cancelled));
        m.insert("failover_occurred".into(), json!(self.failover_occurred));
        m.insert("caller".into(), json!(self.caller));
        m.insert("purpose".into(), json!(self.purpose));
        Value::Object(m)
    }
}

/// Where calls are recorded. An error is logged by `record` and never reaches the call.
pub trait InferenceTelemetry: Send + Sync {
    fn record<'a>(&'a self, call: &'a InferenceCall) -> BoxFuture<'a, Result<(), String>>;
}

type Slot = RwLock<Option<Arc<dyn InferenceTelemetry>>>;

fn slot() -> &'static Slot {
    static S: OnceLock<Slot> = OnceLock::new();
    S.get_or_init(|| RwLock::new(None))
}

pub fn set_inference_telemetry(sink: Option<Arc<dyn InferenceTelemetry>>) {
    *slot().write().unwrap_or_else(|p| p.into_inner()) = sink;
}

/// `record(call)`: to the bound sink, or nowhere.
pub async fn record(call: &InferenceCall) {
    let sink = slot().read().unwrap_or_else(|p| p.into_inner()).clone();
    let Some(sink) = sink else {
        return;
    };
    if let Err(e) = sink.record(call).await {
        log::warn!(
            target: "meshpipeline.contracts.inference_telemetry",
            "inference telemetry sink failed; the call itself is unaffected: {e}"
        );
    }
}

/// A caller's trace label -> what the call was FOR.
pub const PURPOSES: [(&str, &str); 4] = [
    ("RepairInvestigator", "investigator"),
    ("RepairPackageReview", "reviewer"),
    ("RepairReview", "author"),
    ("Intake", "intake"),
];

tokio::task_local! {
    static CALLER: String;
    static SCOPE: String;
}

/// `with calling(label):` - the calls made inside are labelled `label`.
pub async fn calling<F: Future>(label: &str, fut: F) -> F::Output {
    CALLER.scope(label.to_owned(), fut).await
}

/// `with scope(name):` - the calls made inside are FOR `name`, whoever asks.
pub async fn scope<F: Future>(name: &str, fut: F) -> F::Output {
    SCOPE.scope(name.to_owned(), fut).await
}

/// `current()`: (caller label, purpose) of the call being made in this context.
pub fn current() -> (String, String) {
    let label = CALLER.try_with(Clone::clone).unwrap_or_default();
    let scope = SCOPE.try_with(Clone::clone).unwrap_or_default();
    let purpose = if !scope.is_empty() {
        scope
    } else if label.is_empty() {
        String::new()
    } else {
        PURPOSES
            .iter()
            .find(|(l, _)| *l == label)
            .map_or_else(|| label.to_lowercase(), |(_, p)| (*p).to_owned())
    };
    (label, purpose)
}

/// `RedisInferenceTelemetrySink`: the deployment feed (`inference:calls`, newest first, 5000 kept) and
/// the per-job slice (`job:<id>:inference`, 1000 kept, 7 days; the job key carries no prefix, as in
/// Python).
pub struct RedisInferenceTelemetrySink {
    redis_url: String,
    key_prefix: String,
    conn: tokio::sync::Mutex<Option<redis::aio::MultiplexedConnection>>,
}

impl RedisInferenceTelemetrySink {
    pub fn new(redis_url: &str, key_prefix: &str) -> Self {
        RedisInferenceTelemetrySink {
            redis_url: redis_url.to_owned(),
            key_prefix: key_prefix.to_owned(),
            conn: tokio::sync::Mutex::new(None),
        }
    }

    fn feed_key(&self) -> String {
        format!("{}inference:calls", self.key_prefix)
    }

    pub fn job_key(job_id: &str) -> String {
        format!(
            "job:{}:inference",
            if job_id.is_empty() {
                "unattributed"
            } else {
                job_id
            }
        )
    }

    /// The shared connection, made outside the lock (callers never queue behind one connect) and
    /// bounded at 2 s each way: a record is awaited before the model's answer is returned, so a
    /// blackholed Redis must not hold every successful call for the OS connect timeout. Python's
    /// sync client waits there instead; either way a failed record is only logged.
    async fn connection(&self) -> Result<redis::aio::MultiplexedConnection, redis::RedisError> {
        if let Some(c) = self.conn.lock().await.as_ref() {
            return Ok(c.clone());
        }
        let cfg = redis::AsyncConnectionConfig::new()
            .set_connection_timeout(std::time::Duration::from_secs(2))
            .set_response_timeout(std::time::Duration::from_secs(2));
        let c = redis::Client::open(self.redis_url.as_str())?
            .get_multiplexed_async_connection_with_config(&cfg)
            .await?;
        let mut slot = self.conn.lock().await;
        Ok(slot.get_or_insert(c).clone())
    }

    /// `recent(limit)` / `for_job(job_id, limit)`: the kept records, newest first.
    pub async fn read(&self, key: &str, limit: i64) -> Result<Vec<Value>, String> {
        let mut c = self.connection().await.map_err(|e| e.to_string())?;
        let raw: Vec<String> = redis::cmd("LRANGE")
            .arg(key)
            .arg(0)
            .arg((limit - 1).max(0))
            .query_async(&mut c)
            .await
            .map_err(|e| e.to_string())?;
        Ok(raw
            .iter()
            .filter_map(|s| serde_json::from_str(s).ok())
            .collect())
    }

    pub async fn recent(&self, limit: i64) -> Result<Vec<Value>, String> {
        self.read(&self.feed_key(), limit).await
    }
}

impl InferenceTelemetry for RedisInferenceTelemetrySink {
    fn record<'a>(&'a self, call: &'a InferenceCall) -> BoxFuture<'a, Result<(), String>> {
        Box::pin(async move {
            let payload = crate::py::json_dumps(&call.as_record(), true);
            let feed = self.feed_key();
            let job = Self::job_key(&call.job_id);
            let r: Result<(), redis::RedisError> = async {
                let mut c = self.connection().await?;
                redis::pipe()
                    .cmd("LPUSH")
                    .arg(&feed)
                    .arg(&payload)
                    .ignore()
                    .cmd("LTRIM")
                    .arg(&feed)
                    .arg(0)
                    .arg(4999)
                    .ignore()
                    .cmd("LPUSH")
                    .arg(&job)
                    .arg(&payload)
                    .ignore()
                    .cmd("LTRIM")
                    .arg(&job)
                    .arg(0)
                    .arg(999)
                    .ignore()
                    .cmd("EXPIRE")
                    .arg(&job)
                    .arg(7 * 24 * 3600)
                    .ignore()
                    .query_async(&mut c)
                    .await
            }
            .await;
            if let Err(e) = r {
                // a dropped connection is not cached into every later call
                *self.conn.lock().await = None;
                return Err(e.to_string());
            }
            Ok(())
        })
    }
}

#[cfg(test)]
mod tests {
    use super::*;

    #[tokio::test]
    async fn caller_and_scope_labels() {
        assert_eq!(current(), (String::new(), String::new()));
        let got = calling("RepairReview", async { current() }).await;
        assert_eq!(got, ("RepairReview".into(), "author".into()));
        let got = calling("ChatReply", async { current() }).await;
        assert_eq!(got.1, "chatreply");
        let got = scope("tournament:x", calling("Intake", async { current() })).await;
        assert_eq!(got, ("Intake".into(), "tournament:x".into()));
    }
}
