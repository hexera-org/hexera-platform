//! The seams the attempt loop's timing goes through: a monotonic clock and a sleep (routing's budget
//! and backoff, the SDK-equivalent retry waits), and the two random sources (routing's jitter, the
//! openai SDK's retry jitter). Production uses the system clock and unpredictable generators; the
//! equivalence check (rust/tools/check_models.sh) uses a recording clock and seeded generators, the
//! same seeds the Python driver gives `routing.random` and `openai._base_client.random`.

use std::sync::{Arc, Mutex, OnceLock};
use std::time::{Duration, Instant};

use crate::capacity::BoxFuture;
use crate::py::PyRandom;

/// Who is sleeping: routing's backoff, or the SDK-equivalent retry inside one attempt.
#[derive(Clone, Copy, Debug, PartialEq, Eq)]
pub enum Sleeper {
    Routing,
    Sdk,
}

impl Sleeper {
    pub fn name(self) -> &'static str {
        match self {
            Sleeper::Routing => "routing",
            Sleeper::Sdk => "sdk",
        }
    }
}

pub trait Clock: Send + Sync {
    /// `time.monotonic()` as routing reads it.
    fn monotonic(&self) -> f64;
    /// `asyncio.sleep(seconds)` / `anyio.sleep(seconds)`.
    fn sleep(&self, who: Sleeper, seconds: f64) -> BoxFuture<'_, ()>;
}

pub struct SystemClock;

fn origin() -> Instant {
    static O: OnceLock<Instant> = OnceLock::new();
    *O.get_or_init(Instant::now)
}

impl Clock for SystemClock {
    fn monotonic(&self) -> f64 {
        origin().elapsed().as_secs_f64()
    }

    fn sleep(&self, _who: Sleeper, seconds: f64) -> BoxFuture<'_, ()> {
        let d = Duration::try_from_secs_f64(seconds.max(0.0)).unwrap_or(Duration::MAX);
        Box::pin(tokio::time::sleep(d))
    }
}

/// A clock whose sleeps return at once, are recorded, and move its monotonic time forward by what
/// they would have waited (the check's seam; the Python driver's VirtualClock is the same).
pub struct RecordingClock {
    offset: Mutex<f64>,
    sleeps: Mutex<Vec<(Sleeper, f64)>>,
}

impl Default for RecordingClock {
    fn default() -> Self {
        RecordingClock {
            offset: Mutex::new(0.0),
            sleeps: Mutex::new(Vec::new()),
        }
    }
}

impl RecordingClock {
    pub fn take_sleeps(&self) -> Vec<(Sleeper, f64)> {
        std::mem::take(&mut *self.sleeps.lock().unwrap_or_else(|p| p.into_inner()))
    }
}

impl Clock for RecordingClock {
    fn monotonic(&self) -> f64 {
        origin().elapsed().as_secs_f64() + *self.offset.lock().unwrap_or_else(|p| p.into_inner())
    }

    fn sleep(&self, who: Sleeper, seconds: f64) -> BoxFuture<'_, ()> {
        self.sleeps
            .lock()
            .unwrap_or_else(|p| p.into_inner())
            .push((who, seconds));
        *self.offset.lock().unwrap_or_else(|p| p.into_inner()) += seconds.max(0.0);
        Box::pin(tokio::task::yield_now())
    }
}

/// The clock and random sources one router uses.
pub struct Runtime {
    pub clock: Arc<dyn Clock>,
    pub routing_rng: Mutex<PyRandom>,
    pub sdk_rng: Mutex<PyRandom>,
}

impl Runtime {
    pub fn system() -> Self {
        Runtime {
            clock: Arc::new(SystemClock),
            routing_rng: Mutex::new(PyRandom::from_entropy()),
            sdk_rng: Mutex::new(PyRandom::from_entropy()),
        }
    }

    pub fn with(clock: Arc<dyn Clock>, routing_seed: u64, sdk_seed: u64) -> Self {
        Runtime {
            clock,
            routing_rng: Mutex::new(PyRandom::seeded(routing_seed)),
            sdk_rng: Mutex::new(PyRandom::seeded(sdk_seed)),
        }
    }

    /// Reseed both generators (the check reseeds per scenario, as the Python driver does).
    pub fn reseed(&self, routing_seed: u64, sdk_seed: u64) {
        *self.routing_rng.lock().unwrap_or_else(|p| p.into_inner()) =
            PyRandom::seeded(routing_seed);
        *self.sdk_rng.lock().unwrap_or_else(|p| p.into_inner()) = PyRandom::seeded(sdk_seed);
    }

    /// `random.uniform(a, b)` on routing's generator.
    pub fn routing_uniform(&self, a: f64, b: f64) -> f64 {
        self.routing_rng
            .lock()
            .unwrap_or_else(|p| p.into_inner())
            .uniform(a, b)
    }

    /// `random()` on the SDK's generator.
    pub fn sdk_random(&self) -> f64 {
        self.sdk_rng
            .lock()
            .unwrap_or_else(|p| p.into_inner())
            .random()
    }
}
