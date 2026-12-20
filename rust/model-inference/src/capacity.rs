//! `contracts/model_capacity.py` and its two controllers (`adapters/model_capacity/local.py`,
//! `adapters/model_capacity/redis.py`): admission of concurrent model calls against a quota domain's
//! ceiling. A caller holds a lease for the duration of its call.

use std::collections::HashMap;
use std::future::Future;
use std::pin::Pin;
use std::sync::{Arc, OnceLock, RwLock};
use std::time::{Duration, Instant};

use crate::errors::{CallError, Kind};

pub type BoxFuture<'a, T> = Pin<Box<dyn Future<Output = T> + Send + 'a>>;

#[derive(Clone, Debug, PartialEq)]
pub struct Lease {
    pub domain_key: String,
    pub token: String,
    pub waited_s: f64,
    pub active_at_admission: i64,
}

/// A controller. Errors carry the Python exception's class and text (routing describes them).
pub trait CapacityController: Send + Sync {
    fn acquire<'a>(
        &'a self,
        domain_key: &'a str,
        limit: i64,
        deadline_s: f64,
    ) -> BoxFuture<'a, Result<Option<Lease>, CallError>>;
    fn release<'a>(&'a self, lease: &'a Lease) -> BoxFuture<'a, Result<(), CallError>>;
    fn depth<'a>(&'a self, domain_key: &'a str) -> BoxFuture<'a, Result<i64, CallError>>;
}

type Slot = RwLock<Option<Arc<dyn CapacityController>>>;

fn slot() -> &'static Slot {
    static S: OnceLock<Slot> = OnceLock::new();
    S.get_or_init(|| RwLock::new(None))
}

pub fn set_capacity_controller(controller: Option<Arc<dyn CapacityController>>) {
    *slot().write().unwrap_or_else(|p| p.into_inner()) = controller;
}

pub fn get_capacity_controller() -> Result<Arc<dyn CapacityController>, CallError> {
    slot()
        .read()
        .unwrap_or_else(|p| p.into_inner())
        .clone()
        .ok_or_else(|| {
            CallError::seam(
                Kind::Capacity,
                "no capacity controller configured - runtime composition must call \
                 set_capacity_controller()",
            )
        })
}

pub async fn acquire(
    domain_key: &str,
    limit: i64,
    deadline_s: f64,
) -> Result<Option<Lease>, CallError> {
    get_capacity_controller()?
        .acquire(domain_key, limit, deadline_s)
        .await
}

pub async fn release(lease: &Lease) -> Result<(), CallError> {
    get_capacity_controller()?.release(lease).await
}

pub async fn depth(domain_key: &str) -> Result<i64, CallError> {
    get_capacity_controller()?.depth(domain_key).await
}

fn secs(s: f64) -> Duration {
    Duration::try_from_secs_f64(s.max(0.0)).unwrap_or(Duration::ZERO)
}

/// `LocalCapacityController`: in-process admission (one worker, tests).
pub struct LocalCapacityController {
    lease_ttl_s: f64,
    poll_interval_s: f64,
    active: tokio::sync::Mutex<HashMap<String, HashMap<String, Instant>>>,
}

impl Default for LocalCapacityController {
    fn default() -> Self {
        Self::new(1900.0, 0.01)
    }
}

impl LocalCapacityController {
    pub fn new(lease_ttl_s: f64, poll_interval_s: f64) -> Self {
        LocalCapacityController {
            lease_ttl_s,
            poll_interval_s,
            active: tokio::sync::Mutex::new(HashMap::new()),
        }
    }

    fn reap<'m>(
        map: &'m mut HashMap<String, HashMap<String, Instant>>,
        key: &str,
    ) -> &'m mut HashMap<String, Instant> {
        let now = Instant::now();
        let live = map.entry(key.to_owned()).or_default();
        live.retain(|_, exp| *exp > now);
        live
    }
}

impl CapacityController for LocalCapacityController {
    fn acquire<'a>(
        &'a self,
        domain_key: &'a str,
        limit: i64,
        deadline_s: f64,
    ) -> BoxFuture<'a, Result<Option<Lease>, CallError>> {
        Box::pin(async move {
            let started = Instant::now();
            let token = uuid::Uuid::new_v4().simple().to_string();
            loop {
                {
                    let mut map = self.active.lock().await;
                    let live = Self::reap(&mut map, domain_key);
                    let active = live.len() as i64;
                    if active < limit {
                        live.insert(token.clone(), Instant::now() + secs(self.lease_ttl_s));
                        return Ok(Some(Lease {
                            domain_key: domain_key.to_owned(),
                            token,
                            waited_s: started.elapsed().as_secs_f64(),
                            active_at_admission: active,
                        }));
                    }
                }
                let waited = started.elapsed().as_secs_f64();
                if waited >= deadline_s {
                    return Ok(None);
                }
                tokio::time::sleep(secs(
                    self.poll_interval_s.min((deadline_s - waited).max(0.0)),
                ))
                .await;
            }
        })
    }

    fn release<'a>(&'a self, lease: &'a Lease) -> BoxFuture<'a, Result<(), CallError>> {
        Box::pin(async move {
            let mut map = self.active.lock().await;
            if let Some(live) = map.get_mut(&lease.domain_key) {
                live.remove(&lease.token);
            }
            Ok(())
        })
    }

    fn depth<'a>(&'a self, domain_key: &'a str) -> BoxFuture<'a, Result<i64, CallError>> {
        Box::pin(async move {
            let mut map = self.active.lock().await;
            Ok(Self::reap(&mut map, domain_key).len() as i64)
        })
    }
}

const ACQUIRE_LUA: &str = "
redis.call('ZREMRANGEBYSCORE', KEYS[1], 0, ARGV[1])
local active = redis.call('ZCARD', KEYS[1])
if active < tonumber(ARGV[2]) then
  redis.call('ZADD', KEYS[1], ARGV[3], ARGV[4])
  redis.call('EXPIRE', KEYS[1], ARGV[5])
  return {1, active}
end
return {0, active}
";

const DEPTH_LUA: &str = "
redis.call('ZREMRANGEBYSCORE', KEYS[1], 0, ARGV[1])
return redis.call('ZCARD', KEYS[1])
";

const REDIS_TARGET: &str = "meshpipeline.adapters.model_capacity.redis";

/// `RedisCapacityController`: admission shared by every process (a sorted set per domain, scored by
/// lease expiry, under the deployment's key prefix). Fails CLOSED: a store it cannot reach refuses.
pub struct RedisCapacityController {
    redis_url: String,
    key_prefix: String,
    lease_ttl_s: f64,
    poll_interval_s: f64,
    conn: tokio::sync::Mutex<Option<redis::aio::MultiplexedConnection>>,
}

fn unix_now() -> f64 {
    std::time::SystemTime::now()
        .duration_since(std::time::UNIX_EPOCH)
        .map(|d| d.as_secs_f64())
        .unwrap_or(0.0)
}

impl RedisCapacityController {
    pub fn new(redis_url: &str, key_prefix: &str) -> Self {
        RedisCapacityController {
            redis_url: redis_url.to_owned(),
            key_prefix: key_prefix.to_owned(),
            lease_ttl_s: 1900.0,
            poll_interval_s: 0.25,
            conn: tokio::sync::Mutex::new(None),
        }
    }

    fn key(&self, domain_key: &str) -> String {
        format!("{}micap:{domain_key}", self.key_prefix)
    }

    /// The shared connection, made outside the lock: admissions during an outage fail after their
    /// own 2 s each, in parallel as Python's per-loop clients do, never queued behind one another.
    async fn connection(&self) -> Result<redis::aio::MultiplexedConnection, redis::RedisError> {
        if let Some(c) = self.conn.lock().await.as_ref() {
            return Ok(c.clone());
        }
        let client = redis::Client::open(self.redis_url.as_str())?;
        let cfg = redis::AsyncConnectionConfig::new()
            .set_connection_timeout(Duration::from_secs(2))
            .set_response_timeout(Duration::from_secs(2));
        let c = client
            .get_multiplexed_async_connection_with_config(&cfg)
            .await?;
        let mut slot = self.conn.lock().await;
        Ok(slot.get_or_insert(c).clone())
    }

    async fn forget(&self) {
        *self.conn.lock().await = None;
    }
}

impl CapacityController for RedisCapacityController {
    fn acquire<'a>(
        &'a self,
        domain_key: &'a str,
        limit: i64,
        deadline_s: f64,
    ) -> BoxFuture<'a, Result<Option<Lease>, CallError>> {
        Box::pin(async move {
            let started = Instant::now();
            let token = uuid::Uuid::new_v4().simple().to_string();
            let key = self.key(domain_key);
            loop {
                let now = unix_now();
                let reply: Result<(i64, i64), redis::RedisError> = async {
                    let mut c = self.connection().await?;
                    redis::Script::new(ACQUIRE_LUA)
                        .key(&key)
                        .arg(crate::py::str_float(now))
                        .arg(limit.to_string())
                        .arg(crate::py::str_float(now + self.lease_ttl_s))
                        .arg(&token)
                        .arg(((self.lease_ttl_s * 2.0) as i64).to_string())
                        .invoke_async(&mut c)
                        .await
                }
                .await;
                let (admitted, active) = match reply {
                    Ok(r) => r,
                    Err(exc) => {
                        self.forget().await;
                        log::error!(
                            target: REDIS_TARGET,
                            "capacity: admission store unreachable for domain={domain_key} - refusing \
                             admission (failing closed): {exc}"
                        );
                        return Ok(None);
                    }
                };
                let waited = started.elapsed().as_secs_f64();
                if admitted == 1 {
                    if waited > 0.0 {
                        log::info!(
                            target: REDIS_TARGET,
                            "capacity: admitted domain={domain_key} after {waited:.2}s queued \
                             (active_before={active} limit={limit})"
                        );
                    }
                    return Ok(Some(Lease {
                        domain_key: domain_key.to_owned(),
                        token,
                        waited_s: waited,
                        active_at_admission: active,
                    }));
                }
                if waited >= deadline_s {
                    log::warn!(
                        target: REDIS_TARGET,
                        "capacity: queue deadline {deadline_s:.1}s exceeded for domain={domain_key} \
                         (active={active} limit={limit})"
                    );
                    return Ok(None);
                }
                tokio::time::sleep(secs(
                    self.poll_interval_s.min((deadline_s - waited).max(0.0)),
                ))
                .await;
            }
        })
    }

    fn release<'a>(&'a self, lease: &'a Lease) -> BoxFuture<'a, Result<(), CallError>> {
        Box::pin(async move {
            let key = self.key(&lease.domain_key);
            let r: Result<i64, redis::RedisError> = async {
                let mut c = self.connection().await?;
                redis::cmd("ZREM")
                    .arg(&key)
                    .arg(&lease.token)
                    .query_async(&mut c)
                    .await
            }
            .await;
            if let Err(exc) = r {
                self.forget().await;
                log::warn!(
                    target: REDIS_TARGET,
                    "capacity: could not release lease on domain={}: {exc}",
                    lease.domain_key
                );
            }
            Ok(())
        })
    }

    fn depth<'a>(&'a self, domain_key: &'a str) -> BoxFuture<'a, Result<i64, CallError>> {
        Box::pin(async move {
            let key = self.key(domain_key);
            let r: Result<i64, redis::RedisError> = async {
                let mut c = self.connection().await?;
                redis::Script::new(DEPTH_LUA)
                    .key(&key)
                    .arg(crate::py::str_float(unix_now()))
                    .invoke_async(&mut c)
                    .await
            }
            .await;
            Ok(r.unwrap_or_else(|exc| {
                log::warn!(
                    target: REDIS_TARGET,
                    "capacity: could not read depth for domain={domain_key}: {exc}"
                );
                -1
            }))
        })
    }
}

#[cfg(test)]
mod tests {
    use super::*;

    #[tokio::test]
    async fn local_admits_to_the_limit_then_waits() {
        let c = LocalCapacityController::new(1900.0, 0.01);
        let a = c.acquire("d", 1, 0.05).await.unwrap().unwrap();
        assert_eq!(a.active_at_admission, 0);
        assert!(c.acquire("d", 1, 0.05).await.unwrap().is_none());
        assert_eq!(c.depth("d").await.unwrap(), 1);
        c.release(&a).await.unwrap();
        let b = c.acquire("d", 1, 0.05).await.unwrap().unwrap();
        assert_eq!(b.token.len(), 32);
    }
}
