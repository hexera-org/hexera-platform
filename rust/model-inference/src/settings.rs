//! The settings the model layer reads, from the same environment names with the same defaults and the
//! same refusals as Python: `settings/providers.py`, `settings/routes.py` (over the ROUTE_MATRIX of
//! `settings/inventory.py`), `settings/runtime.py`'s circuit settings, and the role settings modules
//! `agents/builder/settings.py`, `agents/intake/settings.py`, `agents/reviewer/settings.py`,
//! `agent_tools/shared/settings.py`, `engines/shell_ai_settings.py` and `engines/snappy/settings.py`.
//!
//! Python reads these at import time and raises the first refusal it meets; `Settings::from_env` reads
//! them in that import order (providers, then builder, intake, reviewer, summarizer, shell fixer,
//! planner: the order `routes._collect` reaches them after the router's own imports) and returns that
//! first refusal, class and text. Read through `optional_env` rules: a variable that is set, even
//! empty, is its value.

use std::collections::BTreeSet;

use crate::model_routing::{Capability, ModelRoute, RetryPolicy, RouteSpec, RouteTarget};
use crate::py;

/// A refusal raised while reading settings: the Python class (`ConfigurationError`, `ValueError`,
/// `UnknownRoute`) and its text.
#[derive(Clone, Debug, PartialEq, Eq)]
pub struct ConfigError {
    pub class: &'static str,
    pub message: String,
}

impl std::fmt::Display for ConfigError {
    fn fmt(&self, f: &mut std::fmt::Formatter<'_>) -> std::fmt::Result {
        write!(f, "{}: {}", self.class, self.message)
    }
}

impl std::error::Error for ConfigError {}

fn cfg(message: String) -> ConfigError {
    ConfigError {
        class: "ConfigurationError",
        message,
    }
}

fn value_error(message: String) -> ConfigError {
    ConfigError {
        class: "ValueError",
        message,
    }
}

/// `optional_env(name, default)`: the variable as set (even empty), else the default.
pub fn optional_env(name: &str, default: &str) -> String {
    std::env::var(name).unwrap_or_else(|_| default.to_owned())
}

fn env_float(name: &str, default: &str) -> Result<f64, ConfigError> {
    py::float(&optional_env(name, default)).map_err(value_error)
}

fn env_int(name: &str, default: &str) -> Result<i64, ConfigError> {
    py::int(&optional_env(name, default)).map_err(value_error)
}

fn strip(s: &str) -> String {
    py_compat::strip(s).to_owned()
}

fn lower(s: &str) -> String {
    s.to_lowercase()
}

/// `bool_env(name, default)` of settings/env.py.
pub fn bool_env(name: &str, default: &str) -> Result<bool, ConfigError> {
    let set = std::env::var(name).ok();
    let mut raw = lower(&strip(set.as_deref().unwrap_or("")));
    if raw.is_empty() {
        raw = lower(&strip(default));
    }
    match raw.as_str() {
        "true" | "1" | "yes" | "on" => Ok(true),
        "false" | "0" | "no" | "off" => Ok(false),
        _ => Err(cfg(format!(
            "Environment variable '{name}' must be a boolean - one of true/1/yes/on or \
             false/0/no/off - got {}.",
            set.as_deref()
                .map_or_else(|| "None".to_owned(), py_compat::repr_str)
        ))),
    }
}

pub const ANTHROPIC_EFFORTS: [&str; 5] = ["low", "medium", "high", "xhigh", "max"];

fn effort(name: &str, raw: &str) -> Result<String, ConfigError> {
    let value = lower(&strip(raw));
    if !ANTHROPIC_EFFORTS.contains(&value.as_str()) {
        return Err(cfg(format!(
            "{name} must be one of ('low', 'medium', 'high', 'xhigh', 'max'), got {}",
            py_compat::repr_str(&value)
        )));
    }
    Ok(value)
}

/// `settings/providers.py`: endpoints, credentials and the anthropic switches.
#[derive(Clone)]
pub struct Providers {
    pub deepseek_api_key: String,
    pub deepseek_base_url: String,
    pub deepseek_model: String,
    pub deepinfra_api_key: String,
    pub deepinfra_base_url: String,
    pub openai_api_key: String,
    pub openai_base_url: String,
    pub anthropic_api_key: String,
    pub anthropic_base_url: String,
    pub anthropic_fallbacks: String,
    pub anthropic_thinking_display: String,
    pub anthropic_thinking_headroom_tokens: i64,
    pub intake_effort: String,
    pub chat_effort: String,
    pub builder_effort: String,
    pub visual_reviewer_effort: String,
    pub search_summarizer_effort: String,
    pub planner_effort: String,
    pub planner_cache_ttl: String,
    pub engineer_thinking_display: String,
    pub engineer_talk_effort: String,
    pub shell_fixer_effort: String,
    pub deepinfra_call_timeout: i64,
    pub deepinfra_connect_timeout: f64,
    pub deepinfra_read_timeout: f64,
    pub deepinfra_write_timeout: f64,
    pub search_summarizer_model: String,
    pub search_summarizer_max_tokens: i64,
    pub search_summarizer_temperature: f64,
    pub web_search_enabled: bool,
    pub web_search_provider: String,
    pub tavily_api_key: String,
    pub redis_url: String,
    pub redis_key_prefix: String,
    pub langfuse_public_key: String,
    pub langfuse_secret_key: String,
    pub langfuse_host: String,
}

fn valid_bucket_name(name: &str, var: &str) -> Result<String, ConfigError> {
    let b = strip(name);
    if b.is_empty() {
        return Err(cfg(format!(
            "{var} must be a non-empty bucket name (got {})",
            py_compat::repr_str(name)
        )));
    }
    let mut problems: Vec<&str> = Vec::new();
    let n = b.chars().count();
    if !(3..=63).contains(&n) {
        problems.push("must be 3-63 characters");
    }
    if b != b.to_lowercase() {
        problems
            .push("must be lowercase (S3/MinIO reject uppercase - a common legacy-codename trap)");
    }
    if !b
        .chars()
        .all(|c| c.is_ascii_lowercase() || c.is_ascii_digit() || c == '.' || c == '-')
    {
        problems.push("may contain only lowercase letters, digits, '-' and '.'");
    }
    let first = b.chars().next().is_some_and(char::is_alphanumeric);
    let last = b.chars().last().is_some_and(char::is_alphanumeric);
    if !first || !last {
        problems.push("must start and end with a letter or digit");
    }
    if b.contains("..") {
        problems.push("must not contain consecutive dots");
    }
    let ip = regex::Regex::new(r"^\d{1,3}(\.\d{1,3}){3}$").map_err(|e| cfg(e.to_string()))?;
    if ip.is_match(&b) {
        problems.push("must not be formatted as an IP address");
    }
    if !problems.is_empty() {
        return Err(cfg(format!(
            "{var}={} is not a valid object-store bucket name: {}. Use e.g. 'mesh-artifacts'.",
            py_compat::repr_str(name),
            problems.join("; ")
        )));
    }
    Ok(b)
}

impl Providers {
    pub fn from_env() -> Result<Providers, ConfigError> {
        let deepseek_api_key = strip(&optional_env("DEEPSEEK_API_KEY", ""));
        let deepseek_base_url = optional_env("DEEPSEEK_BASE_URL", "https://api.deepseek.com/v1");
        let deepseek_model = optional_env("DEEPSEEK_MODEL", "gpt-5.6-luna");
        let deepinfra_api_key = strip(&optional_env("DEEPINFRA_API_KEY", ""));
        let deepinfra_base_url =
            optional_env("DEEPINFRA_BASE_URL", "https://api.deepinfra.com/v1/openai");
        let openai_api_key = strip(&optional_env("OPENAI_API_KEY", ""));
        let openai_base_url = optional_env("OPENAI_BASE_URL", "https://api.openai.com/v1");
        let anthropic_api_key = strip(&optional_env("ANTHROPIC_API_KEY", ""));
        let anthropic_base_url = optional_env("ANTHROPIC_BASE_URL", "https://api.anthropic.com");
        let anthropic_fallbacks = lower(&strip(&optional_env("ANTHROPIC_FALLBACKS", "default")));
        if !["default", "off"].contains(&anthropic_fallbacks.as_str()) {
            return Err(cfg(format!(
                "ANTHROPIC_FALLBACKS must be 'default' or 'off', got {}",
                py_compat::repr_str(&anthropic_fallbacks)
            )));
        }
        let anthropic_thinking_display = lower(&strip(&optional_env(
            "ANTHROPIC_THINKING_DISPLAY",
            "omitted",
        )));
        if !["omitted", "summarized"].contains(&anthropic_thinking_display.as_str()) {
            return Err(cfg(format!(
                "ANTHROPIC_THINKING_DISPLAY must be 'omitted' or 'summarized', got {}",
                py_compat::repr_str(&anthropic_thinking_display)
            )));
        }
        let anthropic_thinking_headroom_tokens =
            env_int("ANTHROPIC_THINKING_HEADROOM_TOKENS", "16000")?;
        let intake_effort = effort("INTAKE_EFFORT", &optional_env("INTAKE_EFFORT", "low"))?;
        let chat_raw = strip(&optional_env("CHAT_EFFORT", ""));
        let chat_effort = effort(
            "CHAT_EFFORT",
            if chat_raw.is_empty() {
                &intake_effort
            } else {
                &chat_raw
            },
        )?;
        let builder_effort = effort("BUILDER_EFFORT", &optional_env("BUILDER_EFFORT", "high"))?;
        let visual_reviewer_effort = effort(
            "VISUAL_REVIEWER_EFFORT",
            &optional_env("VISUAL_REVIEWER_EFFORT", "medium"),
        )?;
        let search_summarizer_effort = effort(
            "SEARCH_SUMMARIZER_EFFORT",
            &optional_env("SEARCH_SUMMARIZER_EFFORT", "low"),
        )?;
        let planner_effort = effort("PLANNER_EFFORT", &optional_env("PLANNER_EFFORT", "high"))?;
        let ttl = strip(&optional_env("PLANNER_CACHE_TTL", "1h"));
        let planner_cache_ttl = if ["1h", "5m", ""].contains(&ttl.as_str()) {
            ttl
        } else {
            "1h".to_owned()
        };
        let engineer_thinking_display = lower(&strip(&optional_env(
            "ENGINEER_THINKING_DISPLAY",
            "summarized",
        )));
        if !["omitted", "summarized"].contains(&engineer_thinking_display.as_str()) {
            return Err(cfg(format!(
                "ENGINEER_THINKING_DISPLAY must be 'omitted' or 'summarized', got {}",
                py_compat::repr_str(&engineer_thinking_display)
            )));
        }
        let engineer_talk_effort = effort(
            "ENGINEER_TALK_EFFORT",
            &optional_env("ENGINEER_TALK_EFFORT", "medium"),
        )?;
        let shell_fixer_effort = effort(
            "SHELL_FIXER_EFFORT",
            &optional_env("SHELL_FIXER_EFFORT", "medium"),
        )?;
        let deepinfra_call_timeout = env_int("DEEPINFRA_CALL_TIMEOUT", "1800")?;
        let deepinfra_connect_timeout = env_float("DEEPINFRA_CONNECT_TIMEOUT", "15")?;
        let deepinfra_read_timeout = env_float("DEEPINFRA_READ_TIMEOUT", "60")?;
        let deepinfra_write_timeout = env_float("DEEPINFRA_WRITE_TIMEOUT", "30")?;
        let search_summarizer_model = optional_env("SEARCH_SUMMARIZER_MODEL", "gpt-5.6-luna");
        let search_summarizer_max_tokens = env_int("SEARCH_SUMMARIZER_MAX_TOKENS", "700")?;
        let search_summarizer_temperature = env_float("SEARCH_SUMMARIZER_TEMPERATURE", "0.2")?;
        let web_search_enabled = lower(&optional_env("WEB_SEARCH_ENABLED", "true")) == "true";
        let web_search_provider = optional_env("WEB_SEARCH_PROVIDER", "searxng");
        let _web_search_base_url = optional_env("WEB_SEARCH_BASE_URL", "http://localhost:8080");
        let _max_results = env_int("WEB_SEARCH_MAX_RESULTS", "5")?;
        let _web_timeout = env_int("WEB_SEARCH_TIMEOUT", "20")?;
        let tavily_api_key = strip(&optional_env("TAVILY_API_KEY", ""));
        if !["searxng", "tavily"].contains(&web_search_provider.as_str()) {
            return Err(cfg(format!(
                "WEB_SEARCH_PROVIDER must be 'searxng' or 'tavily', got '{web_search_provider}'"
            )));
        }
        // object storage and datastores: read here only for the refusals they raise at import
        valid_bucket_name(
            &optional_env("MINIO_BUCKET", "mesh-artifacts"),
            "MINIO_BUCKET",
        )?;
        env_int("MINIO_SIGNED_URL_TTL", "900")?;
        env_int("POSTGRES_PORT", "5432")?;
        for (name, default) in [
            ("DB_POOL_SIZE", "5"),
            ("DB_MAX_OVERFLOW", "5"),
            ("DB_POOL_TIMEOUT", "30"),
            ("DB_POOL_RECYCLE", "1800"),
        ] {
            env_int(name, default)?;
        }
        Ok(Providers {
            deepseek_api_key,
            deepseek_base_url,
            deepseek_model,
            deepinfra_api_key,
            deepinfra_base_url,
            openai_api_key,
            openai_base_url,
            anthropic_api_key,
            anthropic_base_url,
            anthropic_fallbacks,
            anthropic_thinking_display,
            anthropic_thinking_headroom_tokens,
            intake_effort,
            chat_effort,
            builder_effort,
            visual_reviewer_effort,
            search_summarizer_effort,
            planner_effort,
            planner_cache_ttl,
            engineer_thinking_display,
            engineer_talk_effort,
            shell_fixer_effort,
            deepinfra_call_timeout,
            deepinfra_connect_timeout,
            deepinfra_read_timeout,
            deepinfra_write_timeout,
            search_summarizer_model,
            search_summarizer_max_tokens,
            search_summarizer_temperature,
            web_search_enabled,
            web_search_provider,
            tavily_api_key,
            redis_url: optional_env("REDIS_URL", "redis://localhost:6379/0"),
            redis_key_prefix: optional_env("REDIS_KEY_PREFIX", ""),
            langfuse_public_key: optional_env("LANGFUSE_PUBLIC_KEY", ""),
            langfuse_secret_key: optional_env("LANGFUSE_SECRET_KEY", ""),
            langfuse_host: optional_env("LANGFUSE_HOST", ""),
        })
    }

    /// The configured credential for a provider (`LLM_PROVIDER_KEY_ENV` read by name).
    pub fn key_for(&self, provider: &str) -> Option<(&'static str, &str)> {
        match provider {
            "deepinfra" => Some(("DEEPINFRA_API_KEY", &self.deepinfra_api_key)),
            "deepseek" => Some(("DEEPSEEK_API_KEY", &self.deepseek_api_key)),
            "openai" => Some(("OPENAI_API_KEY", &self.openai_api_key)),
            "anthropic" => Some(("ANTHROPIC_API_KEY", &self.anthropic_api_key)),
            _ => None,
        }
    }
}

/// `LLM_PROVIDER_KEY_ENV`'s providers, sorted.
pub const SUPPORTED_PROVIDERS: [&str; 4] = ["anthropic", "deepinfra", "deepseek", "openai"];

// ---------------------------------------------------------------------------------------------
// the route catalogue (settings/inventory.py ROUTE_MATRIX + settings/routes.py)
// ---------------------------------------------------------------------------------------------

/// (role, prefix, provider, model, timeout, attempts, backoff base, backoff max, budget, queue).
pub const ROUTE_MATRIX: [[&str; 10]; 6] = [
    [
        "intake",
        "INTAKE",
        "openai",
        "gpt-5.6-luna",
        "120.0",
        "5",
        "5.0",
        "60.0",
        "256",
        "15.0",
    ],
    [
        "builder",
        "BUILDER",
        "openai",
        "gpt-5.6-terra",
        "1800.0",
        "3",
        "15.0",
        "120.0",
        "256",
        "30.0",
    ],
    [
        "visual_reviewer",
        "VISUAL_REVIEWER",
        "openai",
        "gpt-5.6-terra",
        "1800.0",
        "3",
        "5.0",
        "60.0",
        "256",
        "30.0",
    ],
    [
        "summarizer",
        "SEARCH_SUMMARIZER",
        "openai",
        "gpt-5.6-luna",
        "60.0",
        "2",
        "2.0",
        "15.0",
        "256",
        "10.0",
    ],
    [
        "planner",
        "PLANNER",
        "openai",
        "gpt-5.6-terra",
        "1800.0",
        "3",
        "15.0",
        "120.0",
        "256",
        "30.0",
    ],
    [
        "shell_fixer",
        "SHELL_FIXER",
        "openai",
        "gpt-5.6-terra",
        "300.0",
        "2",
        "5.0",
        "60.0",
        "256",
        "30.0",
    ],
];

const ROUTE_SUFFIXES: [&str; 12] = [
    "PROVIDER",
    "MODEL",
    "ACCOUNT",
    "STANDBY_PROVIDER",
    "STANDBY_MODEL",
    "STANDBY_ACCOUNT",
    "TIMEOUT",
    "MAX_ATTEMPTS",
    "BACKOFF_BASE",
    "BACKOFF_MAX",
    "CONCURRENCY_BUDGET",
    "QUEUE_DEADLINE",
];

fn matrix_row(role: &str) -> Result<&'static [&'static str; 10], ConfigError> {
    ROUTE_MATRIX.iter().find(|r| r[0] == role).ok_or_else(|| {
        let mut roles: Vec<&str> = ROUTE_MATRIX.iter().map(|r| r[0]).collect();
        roles.sort_unstable();
        let quoted: Vec<String> = roles.iter().map(|r| py_compat::repr_str(r)).collect();
        ConfigError {
            class: "UnknownRoute",
            message: format!(
                "{} is not a declared model route. The routes this product supports are [{}]; a \
                 new one is added to ROUTE_MATRIX in settings/inventory.py, which is what puts its \
                 settings in the template and the roster.",
                py_compat::repr_str(role),
                quoted.join(", ")
            ),
        }
    })
}

fn route_default(row: &[&str; 10], suffix: &str) -> &'static str {
    // the row's own defaults are 'static; the fixed ones are the same for every role
    let r: &'static [&'static str; 10] = ROUTE_MATRIX
        .iter()
        .find(|x| x[0] == row[0])
        .unwrap_or(&ROUTE_MATRIX[0]);
    match suffix {
        "PROVIDER" => r[2],
        "MODEL" => r[3],
        "ACCOUNT" | "STANDBY_ACCOUNT" => "default",
        "TIMEOUT" => r[4],
        "MAX_ATTEMPTS" => r[5],
        "BACKOFF_BASE" => r[6],
        "BACKOFF_MAX" => r[7],
        "CONCURRENCY_BUDGET" => r[8],
        "QUEUE_DEADLINE" => r[9],
        _ => "",
    }
}

/// `routes._value(role, suffix)`: the declared entry read by its own name.
pub fn route_value(role: &str, suffix: &str) -> Result<String, ConfigError> {
    if !ROUTE_SUFFIXES.contains(&suffix) {
        let mut known = ROUTE_SUFFIXES.to_vec();
        known.sort_unstable();
        let quoted: Vec<String> = known.iter().map(|s| py_compat::repr_str(s)).collect();
        return Err(ConfigError {
            class: "UnknownRoute",
            message: format!(
                "{} is not a declared route setting; declared: [{}]",
                py_compat::repr_str(suffix),
                quoted.join(", ")
            ),
        });
    }
    let row = matrix_row(role)?;
    Ok(optional_env(
        &format!("{}_{suffix}", row[1]),
        route_default(row, suffix),
    ))
}

/// `configured_route_targets()`: (role, target, provider, model) for every reachable model.
pub fn configured_route_targets() -> Result<Vec<(String, String, String, String)>, ConfigError> {
    let mut out = Vec::new();
    for row in ROUTE_MATRIX.iter() {
        let role = row[0];
        out.push((
            role.to_owned(),
            "primary".to_owned(),
            route_value(role, "PROVIDER")?,
            route_value(role, "MODEL")?,
        ));
        let sp = strip(&route_value(role, "STANDBY_PROVIDER")?);
        let sm = strip(&route_value(role, "STANDBY_MODEL")?);
        if !sp.is_empty() && !sm.is_empty() {
            out.push((role.to_owned(), "standby".to_owned(), sp, sm));
        }
    }
    Ok(out)
}

/// The non-configurable declarations a role makes when it builds its route.
#[derive(Clone, Debug, Default)]
pub struct RouteDecl {
    pub circuit_group: &'static str,
    pub standby_circuit_group: &'static str,
    pub capabilities: Vec<Capability>,
    pub rate_limit_backoff_base_s: Option<f64>,
    pub rate_limit_backoff_max_s: Option<f64>,
    pub total_deadline_s: Option<f64>,
}

/// `route_from_catalogue(role, ...)`.
pub fn route_from_catalogue(role: &str, decl: &RouteDecl) -> Result<ModelRoute, ConfigError> {
    let row = matrix_row(role)?;
    let prefix = row[1];
    let v = |suffix: &str| route_value(role, suffix);
    let f = |suffix: &str| -> Result<f64, ConfigError> {
        let raw = v(suffix)?;
        py::float(&raw).map_err(|_| {
            cfg(format!(
                "{prefix}_{suffix}={} is not a number of seconds.",
                py_compat::repr_str(&raw)
            ))
        })
    };
    let i = |suffix: &str| -> Result<i64, ConfigError> {
        let raw = v(suffix)?;
        py::int(&raw).map_err(|_| {
            cfg(format!(
                "{prefix}_{suffix}={} is not a whole number.",
                py_compat::repr_str(&raw)
            ))
        })
    };
    let primary = RouteTarget {
        provider: v("PROVIDER")?,
        model: v("MODEL")?,
        account: v("ACCOUNT")?,
        circuit_group: decl.circuit_group.to_owned(),
    };
    let sb_provider = strip(&v("STANDBY_PROVIDER")?);
    let sb_model = strip(&v("STANDBY_MODEL")?);
    if sb_provider.is_empty() != sb_model.is_empty() {
        return Err(cfg(format!(
            "{prefix}_STANDBY_PROVIDER and {prefix}_STANDBY_MODEL must be set together (got \
             provider={} model={}). A half-configured standby would look like protection and \
             provide none.",
            py_compat::repr_str(&sb_provider),
            py_compat::repr_str(&sb_model)
        )));
    }
    if !sb_provider.is_empty() && decl.standby_circuit_group.is_empty() {
        return Err(cfg(format!(
            "{prefix}: a standby is configured but the role declares no standby circuit group. A \
             standby sharing the primary's circuit would be opened by the primary's failures - \
             the outage it exists to survive."
        )));
    }
    let standby = if sb_provider.is_empty() {
        None
    } else {
        Some(RouteTarget {
            provider: sb_provider,
            model: sb_model,
            account: v("STANDBY_ACCOUNT")?,
            circuit_group: decl.standby_circuit_group.to_owned(),
        })
    };
    if let Some(s) = &standby
        && s.domain().key() == primary.domain().key()
    {
        return Err(cfg(format!(
            "{prefix}: the standby route resolves to the same quota domain as the primary ({}). \
             It would share the provider's pool and fail with it, so it is not a standby.",
            primary.domain().key()
        )));
    }
    let timeout_s = f("TIMEOUT")?;
    let max_attempts = i("MAX_ATTEMPTS")?;
    let backoff_base_s = f("BACKOFF_BASE")?;
    let backoff_max_s = f("BACKOFF_MAX")?;
    let concurrency_budget = i("CONCURRENCY_BUDGET")?;
    let queue_deadline_s = f("QUEUE_DEADLINE")?;
    let mut spec = RouteSpec::new(role, primary);
    spec.standby = standby;
    spec.required_capabilities = decl.capabilities.iter().copied().collect::<BTreeSet<_>>();
    spec.timeout_s = timeout_s;
    spec.retry = RetryPolicy {
        max_attempts,
        backoff_base_s,
        backoff_max_s,
        jitter: 0.25,
        rate_limit_backoff_base_s: decl.rate_limit_backoff_base_s,
        rate_limit_backoff_max_s: decl.rate_limit_backoff_max_s,
    };
    spec.concurrency_budget = concurrency_budget;
    spec.queue_deadline_s = queue_deadline_s;
    spec.total_deadline_s = decl.total_deadline_s;
    ModelRoute::new(spec).map_err(value_error)
}

// ---------------------------------------------------------------------------------------------
// the role settings modules
// ---------------------------------------------------------------------------------------------

#[derive(Clone, Debug)]
pub struct Builder {
    pub temperature: f64,
    pub top_p: f64,
    pub max_tokens: i64,
    pub min_p: f64,
    pub route: ModelRoute,
}

#[derive(Clone, Debug)]
pub struct Intake {
    pub temperature: f64,
    pub max_tokens: i64,
    pub min_p: f64,
    pub route: ModelRoute,
    pub chat_provider: String,
    pub chat_model: String,
    pub chat_max_tokens: i64,
}

impl Intake {
    /// `chat_route()`: the intake route, its primary re-pointed by CHAT_PROVIDER / CHAT_MODEL (with
    /// its own circuit) when either is set.
    pub fn chat_route(&self) -> ModelRoute {
        if self.chat_provider.is_empty() && self.chat_model.is_empty() {
            return self.route.clone();
        }
        let mut r = self.route.clone();
        r.standby = None;
        if !self.chat_provider.is_empty() {
            r.primary.provider = self.chat_provider.clone();
        }
        if !self.chat_model.is_empty() {
            r.primary.model = self.chat_model.clone();
        }
        r.primary.circuit_group = "chat".to_owned();
        r
    }
}

#[derive(Clone, Debug)]
pub struct Reviewer {
    pub temperature: f64,
    pub top_p: f64,
    pub top_k: i64,
    pub presence_penalty: f64,
    pub max_tokens: i64,
    pub route: ModelRoute,
}

#[derive(Clone, Debug)]
pub struct Planner {
    pub temperature: f64,
    pub top_p: f64,
    pub min_p: f64,
    pub max_tokens: i64,
    pub route: ModelRoute,
}

/// `settings/runtime.py`'s circuit settings as `resilience._cfg` reads them: when the module cannot
/// be imported (one of them is malformed) every one takes its default.
#[derive(Clone, Copy, Debug, PartialEq)]
pub struct Circuit {
    pub failure_threshold: i64,
    pub recovery_seconds: f64,
    pub half_open_max: i64,
}

impl Circuit {
    pub fn from_env() -> Circuit {
        let read = || -> Result<Circuit, ConfigError> {
            Ok(Circuit {
                failure_threshold: env_int("CIRCUIT_FAILURE_THRESHOLD", "5")?,
                recovery_seconds: env_float("CIRCUIT_RECOVERY_SECONDS", "30")?,
                half_open_max: env_int("CIRCUIT_HALF_OPEN_MAX", "1")?,
            })
        };
        read().unwrap_or(Circuit {
            failure_threshold: 5,
            recovery_seconds: 30.0,
            half_open_max: 1,
        })
    }
}

/// Everything the model layer reads at import time.
#[derive(Clone)]
pub struct Settings {
    pub providers: Providers,
    pub builder: Builder,
    pub intake: Intake,
    pub reviewer: Reviewer,
    pub summarizer_route: ModelRoute,
    pub shell_fixer_route: ModelRoute,
    pub planner: Planner,
    pub circuit: Circuit,
}

/// `not (x <= 0.0)`: NaN passes, as in Python.
fn not_at_most_zero(x: f64) -> bool {
    !matches!(
        x.partial_cmp(&0.0),
        Some(std::cmp::Ordering::Less | std::cmp::Ordering::Equal)
    )
}

fn check_range(ok: bool, message: String) -> Result<(), ConfigError> {
    if ok { Ok(()) } else { Err(cfg(message)) }
}

impl Settings {
    pub fn from_env() -> Result<Settings, ConfigError> {
        let providers = Providers::from_env()?;
        let builder = load_builder()?;
        let intake = load_intake()?;
        let reviewer = load_reviewer()?;
        let summarizer_route = load_summarizer()?;
        let shell_fixer_route = route_from_catalogue(
            "shell_fixer",
            &RouteDecl {
                circuit_group: "shell_fixer",
                capabilities: vec![
                    Capability::Tools,
                    Capability::Streaming,
                    Capability::Multimodal,
                ],
                ..RouteDecl::default()
            },
        )?;
        let planner = load_planner()?;
        Ok(Settings {
            providers,
            builder,
            intake,
            reviewer,
            summarizer_route,
            shell_fixer_route,
            planner,
            circuit: Circuit::from_env(),
        })
    }
}

fn load_builder() -> Result<Builder, ConfigError> {
    let _model = optional_env("BUILDER_MODEL", "gpt-5.6-terra");
    let temperature = env_float("BUILDER_TEMPERATURE", "0.3")?;
    check_range(
        (0.0..=2.0).contains(&temperature),
        format!(
            "BUILDER_TEMPERATURE must be in 0.0..2.0, got {}",
            py::str_float(temperature)
        ),
    )?;
    let top_p = env_float("BUILDER_TOP_P", "0.95")?;
    check_range(
        top_p > 0.0 && top_p <= 1.0,
        format!(
            "BUILDER_TOP_P must be in (0.0, 1.0], got {}",
            py::str_float(top_p)
        ),
    )?;
    let max_tokens = env_int("BUILDER_MAX_TOKENS", "16384")?;
    let min_p = env_float("BUILDER_MIN_P", "0.05")?;
    for (name, default) in [
        ("BUILDER_MAX_ROUNDS", "60"),
        ("BUILDER_RETRY_MAX_ROUNDS", "45"),
        ("BUILDER_NULL_CHOICES_SLEEP", "15"),
        ("BUILDER_LOOP_TIMEOUT", "3600"),
    ] {
        env_int(name, default)?;
    }
    let total = env_int("BUILDER_TOTAL_TIMEOUT_SECONDS", "9000")?;
    check_range(
        total > 0,
        format!("BUILDER_TOTAL_TIMEOUT_SECONDS must be a positive number of seconds, got {total}"),
    )?;
    for (name, default) in [
        ("BUILDER_AUTO_SUBMIT_AFTER", "2"),
        ("MAX_BUILDER_RETRIES", "1"),
        ("BUILDER_INFRA_RETRY_MAX", "2"),
        ("BUILDER_INFRA_RETRY_BACKOFF_S", "90"),
    ] {
        env_int(name, default)?;
    }
    let route = route_from_catalogue(
        "builder",
        &RouteDecl {
            circuit_group: "builder",
            capabilities: vec![Capability::Tools, Capability::Streaming],
            rate_limit_backoff_base_s: Some(60.0),
            rate_limit_backoff_max_s: Some(300.0),
            ..RouteDecl::default()
        },
    )?;
    Ok(Builder {
        temperature,
        top_p,
        max_tokens,
        min_p,
        route,
    })
}

fn load_intake() -> Result<Intake, ConfigError> {
    let rounds = env_int("INTAKE_MAX_ROUNDS", "20")?;
    check_range(
        rounds > 0,
        format!("INTAKE_MAX_ROUNDS must be a positive number of provider rounds, got {rounds}"),
    )?;
    let temperature = env_float("INTAKE_TEMPERATURE", "1.0")?;
    let max_tokens = env_int("INTAKE_MAX_TOKENS", "2048")?;
    let min_p = env_float("INTAKE_MIN_P", "0.05")?;
    env_int("INTAKE_BRIEF_MAX_TOKENS", "12000")?;
    let route = route_from_catalogue(
        "intake",
        &RouteDecl {
            circuit_group: "intake",
            capabilities: vec![Capability::Tools, Capability::ReasoningControl],
            ..RouteDecl::default()
        },
    )?;
    let chat_provider = strip(&optional_env("CHAT_PROVIDER", ""));
    let chat_model = strip(&optional_env("CHAT_MODEL", ""));
    let raw = strip(&optional_env("CHAT_MAX_TOKENS", ""));
    let chat_max_tokens = if raw.is_empty() {
        0
    } else {
        py::int(&raw).map_err(value_error)?
    };
    check_range(
        chat_max_tokens >= 0,
        format!(
            "CHAT_MAX_TOKENS must be 0 (the intake's) or a positive number, got {chat_max_tokens}"
        ),
    )?;
    Ok(Intake {
        temperature,
        max_tokens,
        min_p,
        route,
        chat_provider,
        chat_model,
        chat_max_tokens,
    })
}

fn load_reviewer() -> Result<Reviewer, ConfigError> {
    let _model = optional_env("REVIEWER_MODEL", "gpt-5.6-terra");
    let temperature = env_float("REVIEWER_TEMPERATURE", "0.7")?;
    let top_p = env_float("REVIEWER_TOP_P", "0.8")?;
    let top_k = env_int("REVIEWER_TOP_K", "20")?;
    let presence_penalty = env_float("REVIEWER_PRESENCE_PENALTY", "1.5")?;
    let max_tokens = env_int("REVIEWER_MAX_TOKENS", "16384")?;
    env_int("REVIEWER_MAX_ROUNDS", "60")?;
    let total = env_int("REVIEWER_TOTAL_TIMEOUT_SECONDS", "1800")?;
    check_range(
        total > 0,
        format!("REVIEWER_TOTAL_TIMEOUT_SECONDS must be a positive number of seconds, got {total}"),
    )?;
    env_int("REVIEWER_RERUN_MAX", "2")?;
    env_int("REVIEWER_RERUN_BACKOFF_S", "90")?;
    let route = route_from_catalogue(
        "visual_reviewer",
        &RouteDecl {
            circuit_group: "reviewer",
            capabilities: vec![
                Capability::Tools,
                Capability::Streaming,
                Capability::Multimodal,
            ],
            rate_limit_backoff_base_s: Some(60.0),
            rate_limit_backoff_max_s: Some(300.0),
            ..RouteDecl::default()
        },
    )?;
    Ok(Reviewer {
        temperature,
        top_p,
        top_k,
        presence_penalty,
        max_tokens,
        route,
    })
}

fn load_summarizer() -> Result<ModelRoute, ConfigError> {
    // agent_tools/shared/settings.py reads the same two names providers.py does
    env_float("SEARCH_SUMMARIZER_TEMPERATURE", "0.2")?;
    env_int("SEARCH_SUMMARIZER_MAX_TOKENS", "700")?;
    route_from_catalogue(
        "summarizer",
        &RouteDecl {
            circuit_group: "summarizer",
            total_deadline_s: Some(60.0),
            ..RouteDecl::default()
        },
    )
}

fn load_planner() -> Result<Planner, ConfigError> {
    env_int("MAX_SNAPPY_ATTEMPTS", "3")?;
    bool_env("SNAPPY_THIN_LAYER_POLICY", "true")?;
    let floor = env_float("SNAPPY_THIN_AREA_FLOOR", "0.002")?;
    check_range(
        (0.0..=1.0).contains(&floor),
        format!(
            "SNAPPY_THIN_AREA_FLOOR must be a fraction in 0.0..1.0, got {}",
            py::str_float(floor)
        ),
    )?;
    let razor = env_float("SNAPPY_RAZOR_CELL_FACTOR", "1.0")?;
    check_range(
        not_at_most_zero(razor),
        format!(
            "SNAPPY_RAZOR_CELL_FACTOR must be positive, got {}",
            py::str_float(razor)
        ),
    )?;
    let stack = env_float("SNAPPY_THIN_STACK_FACTOR", "2.0")?;
    check_range(
        not_at_most_zero(stack),
        format!(
            "SNAPPY_THIN_STACK_FACTOR must be positive, got {}",
            py::str_float(stack)
        ),
    )?;
    bool_env("SNAPPY_SEAL_CAVITIES", "true")?;
    let _model = optional_env("PLANNER_MODEL", "gpt-5.6-terra");
    let temperature = env_float("PLANNER_TEMPERATURE", "0.3")?;
    check_range(
        (0.0..=2.0).contains(&temperature),
        format!(
            "PLANNER_TEMPERATURE must be in 0.0..2.0, got {}",
            py::str_float(temperature)
        ),
    )?;
    let top_p = env_float("PLANNER_TOP_P", "0.95")?;
    check_range(
        top_p > 0.0 && top_p <= 1.0,
        format!(
            "PLANNER_TOP_P must be in (0.0, 1.0], got {}",
            py::str_float(top_p)
        ),
    )?;
    let min_p = env_float("PLANNER_MIN_P", "0.05")?;
    check_range(
        (0.0..=1.0).contains(&min_p),
        format!(
            "PLANNER_MIN_P must be in 0.0..1.0, got {}",
            py::str_float(min_p)
        ),
    )?;
    let max_tokens = env_int("PLANNER_MAX_TOKENS", "16384")?;
    check_range(
        max_tokens > 0,
        format!("PLANNER_MAX_TOKENS must be positive, got {max_tokens}"),
    )?;
    let total = env_int("PLANNER_TOTAL_TIMEOUT_SECONDS", "1800")?;
    check_range(
        total > 0,
        format!("PLANNER_TOTAL_TIMEOUT_SECONDS must be a positive number of seconds, got {total}"),
    )?;
    let route = route_from_catalogue(
        "planner",
        &RouteDecl {
            circuit_group: "planner",
            capabilities: vec![Capability::Tools, Capability::Streaming],
            rate_limit_backoff_base_s: Some(60.0),
            rate_limit_backoff_max_s: Some(300.0),
            ..RouteDecl::default()
        },
    )?;
    Ok(Planner {
        temperature,
        top_p,
        min_p,
        max_tokens,
        route,
    })
}

// ---------------------------------------------------------------------------------------------
// settings/inference_overrides.py (read when asked, as Python does)
// ---------------------------------------------------------------------------------------------

fn entries(raw: &str, setting: &str) -> Result<Vec<(String, String)>, ConfigError> {
    let mut out = Vec::new();
    let mut seen = BTreeSet::new();
    for chunk in raw.split(';').map(py_compat::strip) {
        if chunk.is_empty() {
            continue;
        }
        let Some((key, value)) = chunk.split_once('=') else {
            return Err(cfg(format!(
                "{setting}: {} is not '<key>=<value>'. Entries are separated by ';'.",
                py_compat::repr_str(chunk)
            )));
        };
        let (key, value) = (strip(key), strip(value));
        if !seen.insert(key.clone()) {
            return Err(cfg(format!(
                "{setting}: {} appears twice; one key may have only one value.",
                py_compat::repr_str(&key)
            )));
        }
        out.push((key, value));
    }
    Ok(out)
}

fn providers_list() -> String {
    let quoted: Vec<String> = SUPPORTED_PROVIDERS
        .iter()
        .map(|p| py_compat::repr_str(p))
        .collect();
    format!("[{}]", quoted.join(", "))
}

/// (input, output, cached input) USD per 1M tokens.
pub type Prices = (f64, f64, f64);

/// `price_overrides()`: MODEL_PRICE_OVERRIDES as `{provider:model: (in, out, cached)}`.
pub fn price_overrides() -> Result<Vec<(String, Prices)>, ConfigError> {
    let setting = "MODEL_PRICE_OVERRIDES";
    let raw = strip(&optional_env(setting, ""));
    let mut table: Vec<(String, (f64, f64, f64))> = Vec::new();
    for (key, value) in entries(&raw, setting)? {
        let (provider, model) = match key.split_once(':') {
            Some((p, m)) if !m.is_empty() => (p.to_owned(), m.to_owned()),
            _ => {
                return Err(cfg(format!(
                    "{setting}: {} is not 'provider:model'.",
                    py_compat::repr_str(&key)
                )));
            }
        };
        let _ = model;
        if !SUPPORTED_PROVIDERS.contains(&provider.as_str()) {
            return Err(cfg(format!(
                "{setting}: {} is not a provider this product supports ({}). An override cannot \
                 introduce one.",
                py_compat::repr_str(&provider),
                providers_list()
            )));
        }
        let parts: Vec<String> = value.split(',').map(strip).collect();
        if parts.len() != 3 {
            return Err(cfg(format!(
                "{setting}: {} needs exactly three prices per 1M tokens (in,out,cached), got {}.",
                py_compat::repr_str(&key),
                py_compat::repr_str(&value)
            )));
        }
        let mut nums = Vec::new();
        for p in &parts {
            nums.push(py::float(p).map_err(|_| {
                cfg(format!(
                    "{setting}: {} has a non-numeric price in {}.",
                    py_compat::repr_str(&key),
                    py_compat::repr_str(&value)
                ))
            })?);
        }
        for n in &nums {
            if !n.is_finite() {
                return Err(cfg(format!(
                    "{setting}: {} has a non-finite price.",
                    py_compat::repr_str(&key)
                )));
            }
            if *n < 0.0 {
                return Err(cfg(format!(
                    "{setting}: {} has a negative price.",
                    py_compat::repr_str(&key)
                )));
            }
        }
        let entry = (nums[0], nums[1], nums[2]);
        match table.iter_mut().find(|(k, _)| *k == key) {
            Some(slot) => slot.1 = entry,
            None => table.push((key, entry)),
        }
    }
    Ok(table)
}

/// `domain_budgets()`: MODEL_DOMAIN_BUDGETS as `{provider:account:model: budget}`.
pub fn domain_budgets() -> Result<Vec<(String, i64)>, ConfigError> {
    let setting = "MODEL_DOMAIN_BUDGETS";
    let raw = strip(&optional_env(setting, ""));
    let mut table: Vec<(String, i64)> = Vec::new();
    for (key, value) in entries(&raw, setting)? {
        let parts: Vec<&str> = key.split(':').collect();
        if parts.len() != 3 || parts.iter().any(|p| p.is_empty()) {
            return Err(cfg(format!(
                "{setting}: {} is not 'provider:account:model'.",
                py_compat::repr_str(&key)
            )));
        }
        if !SUPPORTED_PROVIDERS.contains(&parts[0]) {
            return Err(cfg(format!(
                "{setting}: {} is not a provider this product supports ({}).",
                py_compat::repr_str(parts[0]),
                providers_list()
            )));
        }
        let n = py::int(&value).map_err(|_| {
            cfg(format!(
                "{setting}: {} budget {} is not a whole number.",
                py_compat::repr_str(&key),
                py_compat::repr_str(&value)
            ))
        })?;
        if n <= 0 {
            return Err(cfg(format!(
                "{setting}: {} budget must be positive, got {n}.",
                py_compat::repr_str(&key)
            )));
        }
        table.push((key, n));
    }
    Ok(table)
}

/// Never shows a field: `Providers` holds every provider's API key and the Langfuse secret.
impl std::fmt::Debug for Providers {
    fn fmt(&self, f: &mut std::fmt::Formatter<'_>) -> std::fmt::Result {
        f.debug_struct("Providers").finish_non_exhaustive()
    }
}

/// Never shows a field: `Settings` holds the providers' keys and the Redis URL (its password).
impl std::fmt::Debug for Settings {
    fn fmt(&self, f: &mut std::fmt::Formatter<'_>) -> std::fmt::Result {
        f.debug_struct("Settings").finish_non_exhaustive()
    }
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn bucket_names_are_refused_as_python_refuses_them() {
        assert_eq!(
            valid_bucket_name("Mesh_Bucket", "MINIO_BUCKET")
                .unwrap_err()
                .message,
            "MINIO_BUCKET='Mesh_Bucket' is not a valid object-store bucket name: must be lowercase \
             (S3/MinIO reject uppercase - a common legacy-codename trap); may contain only \
             lowercase letters, digits, '-' and '.'. Use e.g. 'mesh-artifacts'."
        );
        assert!(valid_bucket_name("mesh-artifacts", "B").is_ok());
        assert!(valid_bucket_name("10.0.0.1", "B").is_err());
    }
}
