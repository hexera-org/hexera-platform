//! `adapters/_shared/resilience.py`: the circuit breaker and the per-process registry routing consults
//! (keyed by the route target's declared circuit group). `call_with_resilience` is not part of the
//! model layer and is not ported here.

use std::collections::HashMap;
use std::sync::{Arc, Mutex, MutexGuard, OnceLock};
use std::time::Instant;

use crate::settings::Circuit;

const TARGET: &str = "meshpipeline.adapters._shared.resilience";

#[derive(Clone, Copy, Debug, PartialEq, Eq)]
pub enum CircuitState {
    Closed,
    Open,
    HalfOpen,
}

impl CircuitState {
    pub fn value(self) -> &'static str {
        match self {
            CircuitState::Closed => "closed",
            CircuitState::Open => "open",
            CircuitState::HalfOpen => "half_open",
        }
    }
}

struct Inner {
    state: CircuitState,
    consecutive_failures: i64,
    opened_at: f64,
    half_open_inflight: i64,
}

/// A monotonic clock in seconds (`time.monotonic`); the breaker's own, never the routing clock seam,
/// exactly as Python binds `clock=time.monotonic` when the breaker is made.
pub type BreakerClock = Arc<dyn Fn() -> f64 + Send + Sync>;

pub fn process_monotonic() -> f64 {
    static START: OnceLock<Instant> = OnceLock::new();
    START.get_or_init(Instant::now).elapsed().as_secs_f64()
}

pub struct CircuitBreaker {
    pub name: String,
    pub failure_threshold: i64,
    pub recovery_timeout: f64,
    pub half_open_max: i64,
    clock: BreakerClock,
    inner: Mutex<Inner>,
}

impl CircuitBreaker {
    pub fn new(
        name: &str,
        failure_threshold: i64,
        recovery_timeout: f64,
        half_open_max: i64,
        clock: BreakerClock,
    ) -> Self {
        CircuitBreaker {
            name: name.to_owned(),
            failure_threshold: failure_threshold.max(1),
            recovery_timeout,
            half_open_max: half_open_max.max(1),
            clock,
            inner: Mutex::new(Inner {
                state: CircuitState::Closed,
                consecutive_failures: 0,
                opened_at: 0.0,
                half_open_inflight: 0,
            }),
        }
    }

    fn lock(&self) -> MutexGuard<'_, Inner> {
        self.inner.lock().unwrap_or_else(|p| p.into_inner())
    }

    fn maybe_half_open(&self, s: &mut Inner) {
        if s.state == CircuitState::Open && (self.clock)() - s.opened_at >= self.recovery_timeout {
            s.state = CircuitState::HalfOpen;
            s.half_open_inflight = 0;
            log::info!(target: TARGET, "circuit '{}': OPEN → HALF_OPEN (probing)", self.name);
        }
    }

    pub fn state(&self) -> CircuitState {
        let mut s = self.lock();
        self.maybe_half_open(&mut s);
        s.state
    }

    pub fn allow(&self) -> bool {
        let mut s = self.lock();
        self.maybe_half_open(&mut s);
        match s.state {
            CircuitState::Closed => true,
            CircuitState::Open => false,
            CircuitState::HalfOpen => {
                if s.half_open_inflight < self.half_open_max {
                    s.half_open_inflight += 1;
                    true
                } else {
                    false
                }
            }
        }
    }

    pub fn record_success(&self) {
        let mut s = self.lock();
        s.consecutive_failures = 0;
        if matches!(s.state, CircuitState::HalfOpen | CircuitState::Open) {
            log::info!(target: TARGET, "circuit '{}': {} → CLOSED (recovered)", self.name, s.state.value());
        }
        s.state = CircuitState::Closed;
        s.half_open_inflight = 0;
    }

    pub fn release_probe(&self) {
        let mut s = self.lock();
        if s.state == CircuitState::HalfOpen && s.half_open_inflight > 0 {
            s.half_open_inflight -= 1;
        }
    }

    pub fn record_failure(&self) {
        let mut s = self.lock();
        s.consecutive_failures += 1;
        if s.state == CircuitState::HalfOpen || s.consecutive_failures >= self.failure_threshold {
            self.trip(&mut s);
        }
    }

    fn trip(&self, s: &mut Inner) {
        if s.state != CircuitState::Open {
            log::warn!(
                target: TARGET,
                "circuit '{}': → OPEN after {} consecutive failures",
                self.name,
                s.consecutive_failures
            );
        }
        s.state = CircuitState::Open;
        s.opened_at = (self.clock)();
        s.half_open_inflight = 0;
    }
}

type Registry = Mutex<Vec<(String, Arc<CircuitBreaker>)>>;

fn registry() -> &'static Registry {
    static R: OnceLock<Registry> = OnceLock::new();
    R.get_or_init(|| Mutex::new(Vec::new()))
}

/// `get_breaker(name)`: the process's breaker for `name`, made on first use with the circuit settings.
pub fn get_breaker(name: &str, circuit: &Circuit) -> Arc<CircuitBreaker> {
    let mut r = registry().lock().unwrap_or_else(|p| p.into_inner());
    if let Some((_, b)) = r.iter().find(|(n, _)| n == name) {
        return b.clone();
    }
    let b = Arc::new(CircuitBreaker::new(
        name,
        circuit.failure_threshold,
        circuit.recovery_seconds,
        circuit.half_open_max,
        Arc::new(process_monotonic),
    ));
    r.push((name.to_owned(), b.clone()));
    b
}

/// `breaker_states()`: name -> state, in the order the breakers were made.
pub fn breaker_states() -> Vec<(String, String)> {
    let r = registry().lock().unwrap_or_else(|p| p.into_inner());
    r.iter()
        .map(|(n, b)| (n.clone(), b.state().value().to_owned()))
        .collect()
}

/// `reset_breakers()` (a test helper in Python too).
pub fn reset_breakers() {
    registry().lock().unwrap_or_else(|p| p.into_inner()).clear();
}

/// The registry as a map (for callers that want lookups).
pub fn breaker_map() -> HashMap<String, String> {
    breaker_states().into_iter().collect()
}

#[cfg(test)]
mod tests {
    use super::*;
    use std::sync::atomic::{AtomicU64, Ordering};

    #[test]
    fn opens_half_opens_and_recovers() {
        let t = Arc::new(AtomicU64::new(0));
        let tc = t.clone();
        let clock: BreakerClock = Arc::new(move || tc.load(Ordering::SeqCst) as f64);
        let b = CircuitBreaker::new("g", 2, 30.0, 1, clock);
        assert!(b.allow());
        b.record_failure();
        assert_eq!(b.state(), CircuitState::Closed);
        b.record_failure();
        assert_eq!(b.state(), CircuitState::Open);
        assert!(!b.allow());
        t.store(30, Ordering::SeqCst);
        assert_eq!(b.state(), CircuitState::HalfOpen);
        assert!(b.allow());
        assert!(!b.allow()); // one probe at a time
        b.release_probe();
        assert!(b.allow());
        b.record_failure(); // a failed probe trips at once
        assert_eq!(b.state(), CircuitState::Open);
        t.store(61, Ordering::SeqCst);
        assert!(b.allow());
        b.record_success();
        assert_eq!(b.state(), CircuitState::Closed);
    }
}
