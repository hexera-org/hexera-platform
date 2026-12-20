//! `contracts/model_routing.py`: which model a capability may use, and what to do when it refuses.
//! A declaration of policy; it performs no call and holds no credential.

use std::collections::BTreeSet;

#[derive(Clone, Copy, Debug, PartialEq, Eq, Hash, PartialOrd, Ord)]
pub enum Capability {
    Tools,
    StructuredOutput,
    Streaming,
    Multimodal,
    ReasoningControl,
}

impl Capability {
    pub fn value(self) -> &'static str {
        match self {
            Capability::Tools => "tools",
            Capability::StructuredOutput => "structured_output",
            Capability::Streaming => "streaming",
            Capability::Multimodal => "multimodal",
            Capability::ReasoningControl => "reasoning_control",
        }
    }
}

#[derive(Clone, Copy, Debug, PartialEq, Eq, Hash, PartialOrd, Ord)]
pub enum FailureCategory {
    // transient: the provider could not serve a request it would normally accept
    RateLimit,
    Overload,
    Timeout,
    Connection,
    ServiceUnavailable,
    ModelUnavailable,
    CircuitOpen,
    // never a reason to change provider
    Auth,
    InsufficientBalance,
    InvalidRequest,
    ApplicationDefect,
    ToolSchema,
    PolicyRejection,
    InvalidOutput,
    QualityFailed,
    EmptyResponse,
}

impl FailureCategory {
    pub const ALL: [FailureCategory; 16] = [
        FailureCategory::RateLimit,
        FailureCategory::Overload,
        FailureCategory::Timeout,
        FailureCategory::Connection,
        FailureCategory::ServiceUnavailable,
        FailureCategory::ModelUnavailable,
        FailureCategory::CircuitOpen,
        FailureCategory::Auth,
        FailureCategory::InsufficientBalance,
        FailureCategory::InvalidRequest,
        FailureCategory::ApplicationDefect,
        FailureCategory::ToolSchema,
        FailureCategory::PolicyRejection,
        FailureCategory::InvalidOutput,
        FailureCategory::QualityFailed,
        FailureCategory::EmptyResponse,
    ];

    pub fn value(self) -> &'static str {
        match self {
            FailureCategory::RateLimit => "rate_limit",
            FailureCategory::Overload => "overload",
            FailureCategory::Timeout => "timeout",
            FailureCategory::Connection => "connection",
            FailureCategory::ServiceUnavailable => "service_unavailable",
            FailureCategory::ModelUnavailable => "model_unavailable",
            FailureCategory::CircuitOpen => "circuit_open",
            FailureCategory::Auth => "auth",
            FailureCategory::InsufficientBalance => "insufficient_balance",
            FailureCategory::InvalidRequest => "invalid_request",
            FailureCategory::ApplicationDefect => "application_defect",
            FailureCategory::ToolSchema => "tool_schema",
            FailureCategory::PolicyRejection => "policy_rejection",
            FailureCategory::InvalidOutput => "invalid_output",
            FailureCategory::QualityFailed => "quality_failed",
            FailureCategory::EmptyResponse => "empty_response",
        }
    }

    /// `FAILOVER_ELIGIBLE`: the default set a route may narrow and never widen.
    pub fn failover_eligible(self) -> bool {
        matches!(
            self,
            FailureCategory::RateLimit
                | FailureCategory::Overload
                | FailureCategory::Timeout
                | FailureCategory::Connection
                | FailureCategory::ServiceUnavailable
                | FailureCategory::ModelUnavailable
                | FailureCategory::CircuitOpen
        )
    }

    /// `routing._RETRYABLE`: retryable against the SAME target (EMPTY_RESPONSE is, without being
    /// failover-eligible).
    pub fn retryable(self) -> bool {
        matches!(
            self,
            FailureCategory::RateLimit
                | FailureCategory::Overload
                | FailureCategory::Timeout
                | FailureCategory::Connection
                | FailureCategory::ServiceUnavailable
                | FailureCategory::ModelUnavailable
                | FailureCategory::EmptyResponse
        )
    }
}

/// `FAILOVER_ELIGIBLE`.
pub fn failover_eligible() -> BTreeSet<FailureCategory> {
    FailureCategory::ALL
        .into_iter()
        .filter(|c| c.failover_eligible())
        .collect()
}

/// `NEVER_FAILOVER`.
pub fn never_failover() -> BTreeSet<FailureCategory> {
    FailureCategory::ALL
        .into_iter()
        .filter(|c| !c.failover_eligible())
        .collect()
}

#[derive(Clone, Copy, Debug, PartialEq, Eq)]
pub enum SelectionReason {
    Primary,
    NoStandbyConfigured,
    StandbyPrimaryCircuitOpen,
    StandbyPrimarySaturated,
    StandbyPrimaryFailed,
}

impl SelectionReason {
    pub fn value(self) -> &'static str {
        match self {
            SelectionReason::Primary => "primary",
            SelectionReason::NoStandbyConfigured => "no_standby_configured",
            SelectionReason::StandbyPrimaryCircuitOpen => "standby_primary_circuit_open",
            SelectionReason::StandbyPrimarySaturated => "standby_primary_saturated",
            SelectionReason::StandbyPrimaryFailed => "standby_primary_failed",
        }
    }
}

#[derive(Clone, Debug, PartialEq, Eq, Hash)]
pub struct QuotaDomain {
    pub provider: String,
    pub account: String,
    pub model: String,
}

impl QuotaDomain {
    pub fn key(&self) -> String {
        format!("{}:{}:{}", self.provider, self.account, self.model)
    }
}

#[derive(Clone, Debug, PartialEq, Eq, Hash)]
pub struct RouteTarget {
    pub provider: String,
    pub model: String,
    pub circuit_group: String,
    pub account: String,
}

impl RouteTarget {
    /// `RouteTarget(provider, model, circuit_group)` with the default account.
    pub fn new(provider: &str, model: &str, circuit_group: &str) -> Self {
        RouteTarget {
            provider: provider.to_owned(),
            model: model.to_owned(),
            circuit_group: circuit_group.to_owned(),
            account: "default".to_owned(),
        }
    }

    pub fn domain(&self) -> QuotaDomain {
        QuotaDomain {
            provider: self.provider.clone(),
            account: self.account.clone(),
            model: self.model.clone(),
        }
    }

    pub fn label(&self) -> String {
        format!("{}/{}", self.provider, self.model)
    }
}

#[derive(Clone, Debug, PartialEq)]
pub struct RetryPolicy {
    pub max_attempts: i64,
    pub backoff_base_s: f64,
    pub backoff_max_s: f64,
    /// +/- fraction, so a fleet does not retry in lockstep
    pub jitter: f64,
    pub rate_limit_backoff_base_s: Option<f64>,
    pub rate_limit_backoff_max_s: Option<f64>,
}

impl Default for RetryPolicy {
    fn default() -> Self {
        RetryPolicy {
            max_attempts: 3,
            backoff_base_s: 1.0,
            backoff_max_s: 60.0,
            jitter: 0.25,
            rate_limit_backoff_base_s: None,
            rate_limit_backoff_max_s: None,
        }
    }
}

impl RetryPolicy {
    /// `min(base * 2**attempt, cap)`, with the rate-limit base and cap for a 429.
    pub fn backoff_for(&self, category: FailureCategory, attempt: i64) -> f64 {
        let (mut base, mut cap) = (self.backoff_base_s, self.backoff_max_s);
        if category == FailureCategory::RateLimit {
            if let Some(b) = self.rate_limit_backoff_base_s {
                base = b;
            }
            if let Some(c) = self.rate_limit_backoff_max_s {
                cap = c;
            }
        }
        let pow = if attempt >= 0 {
            2f64.powi(i32::try_from(attempt).unwrap_or(i32::MAX))
        } else {
            // 2 ** -n is a float in Python
            2f64.powi(i32::try_from(attempt).unwrap_or(i32::MIN))
        };
        (base * pow).min(cap)
    }
}

#[derive(Clone, Debug, PartialEq)]
pub struct ModelRoute {
    pub role: String,
    pub primary: RouteTarget,
    pub standby: Option<RouteTarget>,
    pub required_capabilities: BTreeSet<Capability>,
    pub timeout_s: f64,
    pub retry: RetryPolicy,
    pub concurrency_budget: i64,
    pub queue_deadline_s: f64,
    pub allowed_failover: BTreeSet<FailureCategory>,
    /// TOTAL wall-clock budget for the whole route (admission + attempts + backoff); None = uncapped.
    pub total_deadline_s: Option<f64>,
    /// FAIL CLOSED ON PRICE: a target with no declared price is never dialled.
    pub require_price: bool,
}

/// The fields of a route, with `contracts/model_routing.ModelRoute`'s defaults.
#[derive(Clone, Debug)]
pub struct RouteSpec {
    pub role: String,
    pub primary: RouteTarget,
    pub standby: Option<RouteTarget>,
    pub required_capabilities: BTreeSet<Capability>,
    pub timeout_s: f64,
    pub retry: RetryPolicy,
    pub concurrency_budget: i64,
    pub queue_deadline_s: f64,
    pub allowed_failover: BTreeSet<FailureCategory>,
    pub total_deadline_s: Option<f64>,
    pub require_price: bool,
}

impl RouteSpec {
    pub fn new(role: &str, primary: RouteTarget) -> Self {
        RouteSpec {
            role: role.to_owned(),
            primary,
            standby: None,
            required_capabilities: BTreeSet::new(),
            timeout_s: 120.0,
            retry: RetryPolicy::default(),
            concurrency_budget: 8,
            queue_deadline_s: 30.0,
            allowed_failover: failover_eligible(),
            total_deadline_s: None,
            require_price: false,
        }
    }
}

fn sorted_values(cats: &BTreeSet<FailureCategory>) -> String {
    let mut v: Vec<&str> = cats.iter().map(|c| c.value()).collect();
    v.sort_unstable();
    let quoted: Vec<String> = v.iter().map(|s| py_compat::repr_str(s)).collect();
    format!("[{}]", quoted.join(", "))
}

impl ModelRoute {
    /// `ModelRoute(...)` with its `__post_init__` checks; `Err` is the `ValueError` text.
    pub fn new(spec: RouteSpec) -> Result<ModelRoute, String> {
        let widened: BTreeSet<FailureCategory> = spec
            .allowed_failover
            .iter()
            .copied()
            .filter(|c| !c.failover_eligible())
            .collect();
        if !widened.is_empty() {
            return Err(format!(
                "route {} allows failover on {}, which are configuration/application failures - a \
                 standby would fail the same way and the real defect would be hidden. Allowed: {}",
                py_compat::repr_str(&spec.role),
                sorted_values(&widened),
                sorted_values(&failover_eligible())
            ));
        }
        if spec.concurrency_budget < 1 {
            return Err(format!(
                "route {}: concurrency_budget must be >= 1",
                py_compat::repr_str(&spec.role)
            ));
        }
        Ok(ModelRoute {
            role: spec.role,
            primary: spec.primary,
            standby: spec.standby,
            required_capabilities: spec.required_capabilities,
            timeout_s: spec.timeout_s,
            retry: spec.retry,
            concurrency_budget: spec.concurrency_budget,
            queue_deadline_s: spec.queue_deadline_s,
            allowed_failover: spec.allowed_failover,
            total_deadline_s: spec.total_deadline_s,
            require_price: spec.require_price,
        })
    }

    pub fn targets(&self) -> Vec<&RouteTarget> {
        let mut v = vec![&self.primary];
        if let Some(s) = &self.standby {
            v.push(s);
        }
        v
    }

    pub fn may_fail_over(&self, category: FailureCategory) -> bool {
        self.standby.is_some() && self.allowed_failover.contains(&category)
    }
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn backoff_doubles_to_its_cap() {
        let p = RetryPolicy {
            max_attempts: 3,
            backoff_base_s: 15.0,
            backoff_max_s: 120.0,
            jitter: 0.25,
            rate_limit_backoff_base_s: Some(60.0),
            rate_limit_backoff_max_s: Some(300.0),
        };
        assert_eq!(p.backoff_for(FailureCategory::Timeout, 0), 15.0);
        assert_eq!(p.backoff_for(FailureCategory::Timeout, 2), 60.0);
        assert_eq!(p.backoff_for(FailureCategory::Timeout, 4), 120.0);
        assert_eq!(p.backoff_for(FailureCategory::RateLimit, 0), 60.0);
        assert_eq!(p.backoff_for(FailureCategory::RateLimit, 1), 120.0);
        assert_eq!(p.backoff_for(FailureCategory::RateLimit, 3), 300.0);
        let d = RetryPolicy::default();
        assert_eq!(d.backoff_for(FailureCategory::RateLimit, 1), 2.0);
        assert_eq!(d.backoff_for(FailureCategory::Overload, 10), 60.0);
    }

    #[test]
    fn failover_sets_partition_the_categories() {
        let e = failover_eligible();
        let n = never_failover();
        assert_eq!(e.len(), 7);
        assert_eq!(n.len(), 9);
        assert!(e.is_disjoint(&n));
        assert!(n.contains(&FailureCategory::EmptyResponse));
        assert!(FailureCategory::EmptyResponse.retryable());
        assert!(!FailureCategory::CircuitOpen.retryable());
    }

    #[test]
    fn route_validation_messages() {
        let mut s = RouteSpec::new("builder", RouteTarget::new("openai", "m", "builder"));
        s.allowed_failover.insert(FailureCategory::Auth);
        s.allowed_failover.insert(FailureCategory::ToolSchema);
        assert_eq!(
            ModelRoute::new(s).unwrap_err(),
            "route 'builder' allows failover on ['auth', 'tool_schema'], which are \
             configuration/application failures - a standby would fail the same way and the real \
             defect would be hidden. Allowed: ['circuit_open', 'connection', 'model_unavailable', \
             'overload', 'rate_limit', 'service_unavailable', 'timeout']"
        );
        let mut s = RouteSpec::new("x", RouteTarget::new("openai", "m", "x"));
        s.concurrency_budget = 0;
        assert_eq!(
            ModelRoute::new(s).unwrap_err(),
            "route 'x': concurrency_budget must be >= 1"
        );
    }

    #[test]
    fn targets_and_failover() {
        let mut s = RouteSpec::new("r", RouteTarget::new("deepinfra", "a", "g1"));
        let alone = ModelRoute::new(s.clone()).unwrap();
        assert_eq!(alone.targets().len(), 1);
        assert!(!alone.may_fail_over(FailureCategory::RateLimit));
        s.standby = Some(RouteTarget::new("anthropic", "b", "g2"));
        let pair = ModelRoute::new(s).unwrap();
        assert_eq!(pair.targets()[1].label(), "anthropic/b");
        assert!(pair.may_fail_over(FailureCategory::CircuitOpen));
        assert!(!pair.may_fail_over(FailureCategory::EmptyResponse));
        assert_eq!(pair.primary.domain().key(), "deepinfra:default:a");
    }
}
