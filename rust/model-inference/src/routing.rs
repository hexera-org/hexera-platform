//! `adapters/model_inference/routing.py`: drive a route's targets until one answers - the price check,
//! the breaker, admission against the quota domain's ceiling, the attempts with jittered backoff (never
//! shorter than the provider's Retry-After), usage and telemetry - or raise RouteExhausted.

use std::time::{Duration, Instant};

use crate::capacity;
use crate::contract::Usage;
use crate::errors::{CallError, describe_failure};
use crate::model_routing::{FailureCategory, ModelRoute, RouteTarget, SelectionReason};
use crate::pricing;
use crate::resilience::{CircuitBreaker, get_breaker};
use crate::runtime::{Runtime, Sleeper};
use crate::settings::{self, Settings};
use crate::telemetry::{self, InferenceCall};

const TARGET: &str = "meshpipeline.adapters.model_inference.routing";

#[derive(Clone, Copy, Debug, PartialEq, Eq)]
pub enum Phase {
    Admission,
    Circuit,
    Timeout,
    Provider,
}

impl Phase {
    pub fn value(self) -> &'static str {
        match self {
            Phase::Admission => "admission",
            Phase::Circuit => "circuit",
            Phase::Timeout => "timeout",
            Phase::Provider => "provider",
        }
    }
}

/// `RouteExhausted`: the neutral failure; the provider's own error is kept as its cause.
#[derive(Clone, Debug)]
pub struct RouteExhausted {
    pub role: String,
    pub category: FailureCategory,
    pub detail: String,
    pub provider: String,
    pub model: String,
    pub attempts: i64,
    pub phase: Phase,
    pub cause: Option<CallError>,
}

impl RouteExhausted {
    /// `str(exc)`.
    pub fn message(&self) -> String {
        let s = format!(
            "{}: no route available - category={} phase={} provider={} model={} attempts={} {}",
            self.role,
            self.category.value(),
            self.phase.value(),
            if self.provider.is_empty() {
                "?"
            } else {
                &self.provider
            },
            if self.model.is_empty() {
                "?"
            } else {
                &self.model
            },
            self.attempts,
            self.detail
        );
        py_compat::strip(&s).to_owned()
    }

    pub fn as_call_error(&self) -> CallError {
        let mut e = CallError::other("RouteExhausted", self.message());
        e.exhausted = Some(Box::new(self.clone()));
        e
    }
}

/// What `execute` can end in besides an answer: the route ran out, or something raised before any
/// target was tried (the price check's UnpricedModel; a domain-budget read never raises here).
#[derive(Clone, Debug)]
pub enum ExecError {
    Exhausted(RouteExhausted),
    Raised(CallError),
}

/// `RETRY_AFTER_MAX_S`.
pub const RETRY_AFTER_MAX_S: f64 = 60.0;

fn backoff(rt: &Runtime, route: &ModelRoute, category: FailureCategory, attempt: i64) -> f64 {
    let raw = route.retry.backoff_for(category, attempt);
    let j = route.retry.jitter;
    if j <= 0.0 {
        return raw;
    }
    (raw * (1.0 + rt.routing_uniform(-j, j))).max(0.0)
}

/// `_retry_after_s(exc)`.
pub fn retry_after_s(cause: Option<&CallError>) -> Option<f64> {
    let cause = cause?;
    cause.headers.as_ref()?;
    for (name, scale) in [("retry-after-ms", 1000.0), ("retry-after", 1.0)] {
        let Some(v) = cause.header(name).and_then(py_compat::parse_float) else {
            continue;
        };
        let value = v / scale;
        if value > 0.0 {
            return Some(value.min(RETRY_AFTER_MAX_S));
        }
    }
    None
}

fn retry_delay(
    rt: &Runtime,
    route: &ModelRoute,
    category: FailureCategory,
    attempt: i64,
    cause: Option<&CallError>,
) -> f64 {
    let mut delay = backoff(rt, route, category, attempt);
    if matches!(
        category,
        FailureCategory::RateLimit
            | FailureCategory::ServiceUnavailable
            | FailureCategory::Overload
    ) && let Some(after) = retry_after_s(cause)
    {
        delay = delay.max(after * (1.0 + rt.routing_uniform(0.0, route.retry.jitter.max(0.0))));
    }
    delay
}

struct Budget {
    deadline: Option<f64>,
}

impl Budget {
    fn new(rt: &Runtime, total_s: Option<f64>) -> Self {
        Budget {
            deadline: total_s.map(|t| rt.clock.monotonic() + t),
        }
    }

    fn uncapped(&self) -> bool {
        self.deadline.is_none()
    }

    fn remaining(&self, rt: &Runtime) -> f64 {
        match self.deadline {
            None => f64::INFINITY,
            Some(d) => d - rt.clock.monotonic(),
        }
    }

    fn expired(&self, rt: &Runtime) -> bool {
        self.remaining(rt) <= 0.0
    }

    fn cap(&self, rt: &Runtime, want: f64) -> f64 {
        if self.uncapped() {
            want
        } else {
            want.min(self.remaining(rt)).max(0.0)
        }
    }
}

/// `_domain_budget`: the declared budget for a quota domain, counting the live route's own.
fn domain_budget(domain_key: &str, route: &ModelRoute, s: &Settings) -> i64 {
    let read = || -> Result<i64, settings::ConfigError> {
        if let Some((_, n)) = settings::domain_budgets()?
            .into_iter()
            .find(|(k, _)| k == domain_key)
        {
            return Ok(n);
        }
        let mut routes = crate::routes::all_routes(s);
        match routes.iter_mut().find(|(r, _)| *r == route.role) {
            Some(slot) => slot.1 = route.clone(),
            None => routes.push((route.role.clone(), route.clone())),
        }
        let declared: Vec<i64> = routes
            .iter()
            .filter(|(_, r)| {
                r.primary.domain().key() == domain_key
                    || r.standby
                        .as_ref()
                        .is_some_and(|sb| sb.domain().key() == domain_key)
            })
            .map(|(_, r)| r.concurrency_budget)
            .collect();
        if let Some(m) = declared.into_iter().max() {
            return Ok(m);
        }
        crate::py::int(&settings::optional_env(
            "MODEL_DEFAULT_CONCURRENCY_BUDGET",
            "8",
        ))
        .map_err(|m| settings::ConfigError {
            class: "ValueError",
            message: m,
        })
    };
    read().unwrap_or(route.concurrency_budget)
}

fn selection_reason(is_standby: bool, last: FailureCategory, route: &ModelRoute) -> &'static str {
    if !is_standby {
        return if route.standby.is_some() {
            SelectionReason::Primary.value()
        } else {
            SelectionReason::NoStandbyConfigured.value()
        };
    }
    match last {
        FailureCategory::CircuitOpen => SelectionReason::StandbyPrimaryCircuitOpen.value(),
        FailureCategory::Overload => SelectionReason::StandbyPrimarySaturated.value(),
        _ => SelectionReason::StandbyPrimaryFailed.value(),
    }
}

fn status_for(category: FailureCategory) -> String {
    match category {
        FailureCategory::RateLimit => "429".to_owned(),
        FailureCategory::ServiceUnavailable | FailureCategory::Overload => "503".to_owned(),
        c => c.value().to_owned(),
    }
}

/// How an answer's cost is estimated for telemetry (`router._cost_of`).
pub type CostOf = fn(&RouteTarget, &Usage) -> Result<f64, CallError>;

struct Emit<'a> {
    route: &'a ModelRoute,
    target: &'a RouteTarget,
    is_standby_target: bool,
    reason: &'static str,
    job_id: &'a str,
    attempts: i64,
    category: Option<FailureCategory>,
    circuit_state: String,
    failover: bool,
    cost_of: Option<CostOf>,
    lease: Option<&'a capacity::Lease>,
    usage: Option<Usage>,
    latency: f64,
    started: String,
    status: String,
    timed_out: bool,
}

async fn emit(e: Emit<'_>) {
    let usage = e.usage.unwrap_or_default();
    let cost = e
        .cost_of
        .map_or(0.0, |f| f(e.target, &usage).unwrap_or(0.0));
    let (caller, purpose) = telemetry::current();
    let call = InferenceCall {
        caller,
        purpose,
        job_id: e.job_id.to_owned(),
        role: e.route.role.clone(),
        route_id: format!(
            "{}:{}",
            e.route.role,
            if e.failover && e.is_standby_target {
                "standby"
            } else {
                "primary"
            }
        ),
        provider: e.target.provider.clone(),
        model: e.target.model.clone(),
        target: if e.is_standby_target {
            "standby"
        } else {
            "primary"
        }
        .to_owned(),
        selection_reason: e.reason.to_owned(),
        queue_wait_s: e.lease.map_or(0.0, |l| crate::py::round(l.waited_s, 4)),
        active_at_admission: e.lease.map_or(0, |l| l.active_at_admission),
        attempts: e.attempts,
        circuit_state: e.circuit_state,
        started_at: if e.started.is_empty() {
            crate::py::now_isoformat()
        } else {
            e.started
        },
        ended_at: crate::py::now_isoformat(),
        latency_s: crate::py::round(e.latency, 4),
        ttft_s: usage.ttft_s,
        input_tokens: usage.input_tokens,
        cached_input_tokens: usage.cached_input_tokens,
        output_tokens: usage.output_tokens,
        estimated_cost_usd: crate::py::round(cost, 6),
        provider_status: if e.status.is_empty() {
            e.category
                .map_or_else(|| "ok".to_owned(), |c| c.value().to_owned())
        } else {
            e.status
        },
        failure_category: e
            .category
            .map_or_else(String::new, |c| c.value().to_owned()),
        timed_out: e.timed_out,
        cancelled: false,
        failover_occurred: e.failover,
    };
    telemetry::record(&call).await;
}

/// One attempt of the route against one target, made by the caller.
pub trait Invoke<T>: Sync {
    fn call<'a>(
        &'a self,
        target: &'a RouteTarget,
    ) -> crate::capacity::BoxFuture<'a, Result<(T, Usage), CallError>>;
}

impl<T, F> Invoke<T> for F
where
    F: for<'a> Fn(&'a RouteTarget) -> crate::capacity::BoxFuture<'a, Result<(T, Usage), CallError>>
        + Sync,
{
    fn call<'a>(
        &'a self,
        target: &'a RouteTarget,
    ) -> crate::capacity::BoxFuture<'a, Result<(T, Usage), CallError>> {
        self(target)
    }
}

struct AttemptOutcome<T> {
    result: Option<T>,
    category: Option<FailureCategory>,
    detail: String,
    attempts: i64,
    usage: Usage,
    latency: f64,
    started: String,
    cause: Option<CallError>,
}

async fn attempt_target<T>(
    rt: &Runtime,
    route: &ModelRoute,
    target: &RouteTarget,
    invoke: &dyn Invoke<T>,
    classify: fn(&CallError) -> FailureCategory,
    budget: &Budget,
) -> AttemptOutcome<T> {
    let started = crate::py::now_isoformat();
    let t0 = Instant::now();
    let usage = Usage::default();
    let mut detail = String::new();
    let mut category: Option<FailureCategory> = None;
    let mut cause: Option<CallError> = None;
    let mut attempt: i64 = 0;
    let max = route.retry.max_attempts;
    let mut made = 0;
    while attempt < max {
        let attempt_timeout = budget.cap(rt, route.timeout_s);
        if budget.expired(rt) {
            return AttemptOutcome {
                result: None,
                category: Some(FailureCategory::Timeout),
                detail: format!(
                    "route deadline {}s exhausted after {attempt} attempt(s)",
                    route
                        .total_deadline_s
                        .map_or_else(|| "None".to_owned(), crate::py::str_float)
                ),
                attempts: attempt,
                usage,
                latency: t0.elapsed().as_secs_f64(),
                started,
                cause,
            };
        }
        made = attempt + 1;
        let fut = invoke.call(target);
        let outcome = match Duration::try_from_secs_f64(attempt_timeout) {
            Ok(d) if attempt_timeout.is_finite() => match tokio::time::timeout(d, fut).await {
                Ok(r) => r,
                Err(_) => Err(CallError::timeout()),
            },
            _ => fut.await,
        };
        match outcome {
            Ok((result, usage)) => {
                return AttemptOutcome {
                    result: Some(result),
                    category: None,
                    detail: String::new(),
                    attempts: attempt + 1,
                    usage,
                    latency: t0.elapsed().as_secs_f64(),
                    started,
                    cause: None,
                };
            }
            Err(e) if e.kind == crate::errors::Kind::Timeout => {
                category = Some(FailureCategory::Timeout);
                detail = format!("timeout after {attempt_timeout:.1}s");
                cause = Some(e);
            }
            Err(e) => {
                category = Some(classify(&e));
                detail = describe_failure(&e);
                cause = Some(e);
            }
        }
        let cat = category.unwrap_or(FailureCategory::ServiceUnavailable);
        if !cat.retryable() {
            return AttemptOutcome {
                result: None,
                category: Some(cat),
                detail,
                attempts: attempt + 1,
                usage,
                latency: t0.elapsed().as_secs_f64(),
                started,
                cause,
            };
        }
        if attempt < max - 1 {
            let delay = budget.cap(rt, retry_delay(rt, route, cat, attempt, cause.as_ref()));
            if budget.expired(rt) {
                break;
            }
            rt.clock.sleep(Sleeper::Routing, delay).await;
        }
        attempt += 1;
    }
    AttemptOutcome {
        result: None,
        category: Some(category.unwrap_or(FailureCategory::ServiceUnavailable)),
        detail,
        attempts: made.max(1).min(max.max(1)),
        usage,
        latency: t0.elapsed().as_secs_f64(),
        started,
        cause,
    }
}

fn state(b: &CircuitBreaker) -> String {
    b.state().value().to_owned()
}

/// `execute(route, invoke, classify, job_id, cost_of)`: (answer, the target that gave it, attempts).
pub async fn execute<T>(
    s: &Settings,
    rt: &Runtime,
    route: &ModelRoute,
    invoke: &dyn Invoke<T>,
    classify: fn(&CallError) -> FailureCategory,
    job_id: &str,
    cost_of: Option<CostOf>,
) -> Result<(T, RouteTarget, i64), ExecError> {
    let mut last_category = FailureCategory::ServiceUnavailable;
    let mut last_detail = String::new();
    let mut last_cause: Option<CallError> = None;
    let mut last_phase = Phase::Provider;
    let mut last_target: Option<&RouteTarget> = None;
    let mut last_attempts = 0;
    let mut failover_occurred = false;
    let budget_clock = Budget::new(rt, route.total_deadline_s);

    for (index, target) in route.targets().into_iter().enumerate() {
        let is_standby = index > 0;
        let reason = selection_reason(is_standby, last_category, route);
        last_target = Some(target);
        if route.require_price {
            pricing::require_price(&target.provider, &target.model).map_err(ExecError::Raised)?;
        }
        let breaker = get_breaker(&target.circuit_group, &s.circuit);
        if !breaker.allow() {
            last_category = FailureCategory::CircuitOpen;
            last_phase = Phase::Circuit;
            last_detail = format!("circuit open for {}", target.label());
            log::warn!(target: TARGET, "route {}: {last_detail} - not dialling {}", route.role, target.label());
            emit(Emit {
                route,
                target,
                is_standby_target: is_standby,
                reason,
                job_id,
                attempts: 0,
                category: Some(last_category),
                circuit_state: state(&breaker),
                failover: is_standby,
                cost_of,
                lease: None,
                usage: None,
                latency: 0.0,
                started: String::new(),
                status: String::new(),
                timed_out: false,
            })
            .await;
            if !route.may_fail_over(last_category) {
                break;
            }
            failover_occurred = true;
            continue;
        }

        // the admission and the attempts; the half-open probe slot is released however this ends,
        // a dropped future included
        let probe = ProbeGuard(breaker.clone());
        let outcome: Result<Option<FailureCategory>, (T, i64)> = async {
            let budget = domain_budget(&target.domain().key(), route, s);
            let queue_wait = budget_clock.cap(rt, route.queue_deadline_s);
            let mut admission_error = String::new();
            let lease = match capacity::acquire(&target.domain().key(), budget, queue_wait).await {
                Ok(l) => l,
                Err(exc) => {
                    admission_error = describe_failure(&exc);
                    last_cause = Some(exc);
                    None
                }
            };
            let Some(lease) = lease else {
                let expired = budget_clock.expired(rt) && admission_error.is_empty();
                last_category = if expired {
                    FailureCategory::Timeout
                } else {
                    FailureCategory::Overload
                };
                last_phase = if expired {
                    Phase::Timeout
                } else {
                    Phase::Admission
                };
                let why = if !admission_error.is_empty() {
                    format!("admission failed ({admission_error})")
                } else if expired {
                    "route deadline exhausted while queued".to_owned()
                } else {
                    format!("queue deadline {queue_wait:.1}s exceeded")
                };
                last_detail = format!("{}: {why} at budget {budget}", target.label());
                log::warn!(target: TARGET, "route {}: {last_detail}", route.role);
                emit(Emit {
                    route,
                    target,
                    is_standby_target: is_standby,
                    reason,
                    job_id,
                    attempts: 0,
                    category: Some(last_category),
                    circuit_state: state(&breaker),
                    failover: is_standby,
                    cost_of,
                    lease: None,
                    usage: None,
                    latency: 0.0,
                    started: String::new(),
                    status: String::new(),
                    timed_out: expired,
                })
                .await;
                return Ok(Some(last_category));
            };

            let mut held = LeaseGuard(Some(lease.clone()));
            let out = attempt_target(rt, route, target, invoke, classify, &budget_clock).await;
            let released = capacity::release(&lease).await;
            // released in order (a second release of the same slot is harmless): nothing to do on drop
            held.defuse();
            if let Err(exc) = released {
                log::warn!(
                    target: TARGET,
                    "route {}: releasing the {} slot failed: {}",
                    route.role,
                    target.label(),
                    describe_failure(&exc)
                );
            }
            last_attempts = out.attempts;
            match out.category {
                None => {
                    breaker.record_success();
                    emit(Emit {
                        route,
                        target,
                        is_standby_target: is_standby,
                        reason,
                        job_id,
                        attempts: out.attempts,
                        category: None,
                        circuit_state: state(&breaker),
                        failover: failover_occurred || is_standby,
                        cost_of,
                        lease: Some(&lease),
                        usage: Some(out.usage),
                        latency: out.latency,
                        started: out.started,
                        status: "ok".to_owned(),
                        timed_out: false,
                    })
                    .await;
                    match out.result {
                        Some(r) => Err((r, out.attempts)),
                        None => Ok(Some(FailureCategory::ServiceUnavailable)),
                    }
                }
                Some(category) => {
                    last_category = category;
                    last_detail = out.detail;
                    last_cause = out.cause;
                    last_phase = if category == FailureCategory::Timeout {
                        Phase::Timeout
                    } else {
                        Phase::Provider
                    };
                    if matches!(
                        category,
                        FailureCategory::RateLimit
                            | FailureCategory::Overload
                            | FailureCategory::Timeout
                            | FailureCategory::Connection
                            | FailureCategory::ServiceUnavailable
                            | FailureCategory::ModelUnavailable
                    ) {
                        breaker.record_failure();
                    }
                    emit(Emit {
                        route,
                        target,
                        is_standby_target: is_standby,
                        reason,
                        job_id,
                        attempts: out.attempts,
                        category: Some(category),
                        circuit_state: state(&breaker),
                        failover: failover_occurred || is_standby,
                        cost_of,
                        lease: Some(&lease),
                        usage: Some(out.usage),
                        latency: out.latency,
                        started: out.started,
                        status: status_for(category),
                        timed_out: category == FailureCategory::Timeout,
                    })
                    .await;
                    Ok(Some(category))
                }
            }
        }
        .await;
        drop(probe);
        let category = match outcome {
            Err((result, attempts)) => return Ok((result, target.clone(), attempts)),
            Ok(c) => c.unwrap_or(last_category),
        };
        if !route.may_fail_over(category) {
            break;
        }
        failover_occurred = true;
    }
    Err(ExecError::Exhausted(RouteExhausted {
        role: route.role.clone(),
        category: last_category,
        detail: last_detail,
        provider: last_target.map(|t| t.provider.clone()).unwrap_or_default(),
        model: last_target.map(|t| t.model.clone()).unwrap_or_default(),
        attempts: last_attempts,
        phase: last_phase,
        cause: last_cause,
    }))
}

/// Returns the half-open probe slot when dropped: the attempt's future may be dropped mid-call (a
/// timeout, a lost `select!`, a client gone), and Python returns the slot in `finally` however the
/// attempt ends, cancellation alike. A slot never returned would keep the circuit half-open with its
/// one probe in flight, refusing every call for the life of the process.
struct ProbeGuard(std::sync::Arc<crate::resilience::CircuitBreaker>);

impl Drop for ProbeGuard {
    fn drop(&mut self) {
        self.0.release_probe();
    }
}

/// Returns an admitted capacity slot when dropped before its explicit release (the same
/// cancellation): spawned on the runtime, as a drop cannot await. Defused once released in order.
struct LeaseGuard(Option<capacity::Lease>);

impl LeaseGuard {
    fn defuse(&mut self) {
        self.0 = None;
    }
}

impl Drop for LeaseGuard {
    fn drop(&mut self) {
        if let Some(lease) = self.0.take()
            && let Ok(handle) = tokio::runtime::Handle::try_current()
        {
            handle.spawn(async move {
                if let Err(exc) = capacity::release(&lease).await {
                    log::warn!(target: TARGET, "releasing a dropped attempt's slot failed: {}", describe_failure(&exc));
                }
            });
        }
    }
}

#[cfg(test)]
mod tests {
    use super::*;
    use crate::errors::Sdk;

    #[test]
    fn retry_after_reads_ms_then_seconds() {
        let e = CallError::status_error(
            Sdk::OpenAi,
            429,
            "x".into(),
            None,
            vec![("retry-after".into(), "7".into())],
        );
        assert_eq!(retry_after_s(Some(&e)), Some(7.0));
        let e = CallError::status_error(
            Sdk::OpenAi,
            429,
            "x".into(),
            None,
            vec![
                ("retry-after-ms".into(), "0".into()),
                ("retry-after".into(), "120".into()),
            ],
        );
        assert_eq!(retry_after_s(Some(&e)), Some(60.0));
        assert_eq!(
            retry_after_s(Some(&CallError::api_timeout(Sdk::OpenAi))),
            None
        );
    }

    #[test]
    fn a_dropped_attempt_returns_its_probe_slot() {
        use std::sync::atomic::{AtomicU64, Ordering};
        let t = std::sync::Arc::new(AtomicU64::new(0));
        let tc = t.clone();
        let clock: crate::resilience::BreakerClock =
            std::sync::Arc::new(move || tc.load(Ordering::SeqCst) as f64);
        let b = std::sync::Arc::new(crate::resilience::CircuitBreaker::new(
            "g", 1, 30.0, 1, clock,
        ));
        b.record_failure();
        t.store(30, Ordering::SeqCst);
        assert!(b.allow(), "the probe is let through");
        assert!(!b.allow(), "one probe at a time");
        drop(ProbeGuard(b.clone()));
        assert!(b.allow(), "the dropped attempt's slot came back");
    }

    #[tokio::test]
    async fn a_dropped_attempt_returns_its_capacity_slot() {
        let local = std::sync::Arc::new(capacity::LocalCapacityController::new(1900.0, 0.01));
        capacity::set_capacity_controller(Some(local.clone()));
        let lease = capacity::acquire("guarded", 1, 0.05)
            .await
            .unwrap()
            .unwrap();
        assert_eq!(capacity::depth("guarded").await.unwrap(), 1);
        drop(LeaseGuard(Some(lease)));
        for _ in 0..50 {
            tokio::task::yield_now().await;
        }
        assert_eq!(capacity::depth("guarded").await.unwrap(), 0);
        let mut kept = LeaseGuard(capacity::acquire("guarded", 1, 0.05).await.unwrap());
        kept.defuse();
        drop(kept);
        tokio::task::yield_now().await;
        assert_eq!(
            capacity::depth("guarded").await.unwrap(),
            1,
            "a defused guard leaves the slot"
        );
        capacity::set_capacity_controller(None);
    }

    #[test]
    fn exhausted_text() {
        let e = RouteExhausted {
            role: "summarizer".into(),
            category: FailureCategory::CircuitOpen,
            detail: String::new(),
            provider: String::new(),
            model: String::new(),
            attempts: 0,
            phase: Phase::Circuit,
            cause: None,
        };
        assert_eq!(
            e.message(),
            "summarizer: no route available - category=circuit_open phase=circuit provider=? \
             model=? attempts=0"
        );
    }
}
