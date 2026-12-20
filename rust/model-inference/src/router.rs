//! `adapters/model_inference/router.py` and the role calls of `contracts/model_inference.py`: the one
//! model call each agent role makes. Every agent route answers with a result - an answer, or a
//! failure marker; the summarizer raises its RouteExhausted; the repair proposer answers a priced reply.
//!
//! The installed router is a `dyn ModelRouter` (`set_model_router`), so the decision cache
//! (`decision_cache.rs`, `contracts/decision_cache.py`) wraps `Router` exactly as
//! `CachingModelRouter` wraps the Python router module.

use std::sync::{Arc, Mutex, OnceLock, RwLock};

use serde_json::{Value, json};

use crate::call_kwargs::{SamplingSpec, spec_for};
use crate::capacity::BoxFuture;
use crate::contract::{
    ModelRoundResult, ProposeReply, ProviderAttemptInfo, REPAIR_V4_PROPOSE_MAX_OUTPUT_TOKENS,
    ToolSchema, Usage,
};
use crate::errors::{CallError, Sdk, describe_failure, router_classify, unexpected_category};
use crate::failure_markers::marker_for;
use crate::model_routing::{Capability, ModelRoute, RetryPolicy, RouteSpec, RouteTarget};
use crate::pricing::{self, Tokens};
use crate::protocols::{Attempt, Ctx, ReasoningSink, Response, protocol_for};
use crate::routing::{ExecError, Invoke, execute};
use crate::runtime::Runtime;
use crate::sdk::Endpoint;
use crate::settings::Settings;
use crate::telemetry;

const TARGET: &str = "meshpipeline.adapters.model_inference.router";

/// One role round's arguments (the keyword arguments of the Python role calls).
#[derive(Clone)]
pub struct RoundRequest {
    pub messages: Vec<Value>,
    pub tools: Option<Vec<Value>>,
    pub tool_choice: Value,
    pub job_id: String,
    pub user_id: String,
    pub parallel_tool_calls: Option<bool>,
    pub on_reasoning: Option<ReasoningSink>,
    /// the planner's per-call effort ("" = the route's)
    pub effort: String,
    /// the trace label of the chat-shaped calls (None = the call's default)
    pub name: Option<String>,
    /// the intake's per-call answer allowance
    pub max_tokens: Option<i64>,
}

impl RoundRequest {
    pub fn new(messages: Vec<Value>) -> Self {
        RoundRequest {
            messages,
            tools: None,
            tool_choice: json!("auto"),
            job_id: String::new(),
            user_id: String::new(),
            parallel_tool_calls: None,
            on_reasoning: None,
            effort: String::new(),
            name: None,
            max_tokens: None,
        }
    }
}

/// `call_repair_v4_propose`'s arguments.
#[derive(Clone)]
pub struct ProposeRequest {
    pub messages: Vec<Value>,
    pub tools: Vec<Value>,
    pub route: String,
    pub job_id: String,
    pub user_id: String,
    pub tool_choice: Value,
    pub cache_key: String,
    pub max_output_tokens: Option<i64>,
}

/// `recorded(step, messages=..., tools=..., tool_choice=..., job_id=..., user_id=...)`: the question
/// whose saved answer is asked for (decision_cache).
#[derive(Clone, Debug)]
pub struct RecordedQuery {
    pub step: String,
    pub messages: Vec<Value>,
    pub tools: Option<Vec<Value>>,
    pub tool_choice: Value,
    pub job_id: String,
    pub user_id: String,
}

/// What a router answers: the Python ModelRouter protocol, call for call.
pub trait ModelRouter: Send + Sync {
    fn call_builder_model(
        &self,
        r: RoundRequest,
    ) -> BoxFuture<'_, Result<ModelRoundResult, CallError>>;
    fn call_planner_model(
        &self,
        r: RoundRequest,
    ) -> BoxFuture<'_, Result<ModelRoundResult, CallError>>;
    fn call_reviewer_with_tools(
        &self,
        r: RoundRequest,
    ) -> BoxFuture<'_, Result<ModelRoundResult, CallError>>;
    fn call_shell_fixer(
        &self,
        r: RoundRequest,
    ) -> BoxFuture<'_, Result<ModelRoundResult, CallError>>;
    fn call_intake_model(
        &self,
        r: RoundRequest,
    ) -> BoxFuture<'_, Result<ModelRoundResult, CallError>>;
    fn call_chat_model(
        &self,
        r: RoundRequest,
    ) -> BoxFuture<'_, Result<ModelRoundResult, CallError>>;
    fn call_repair_review_model(
        &self,
        r: RoundRequest,
    ) -> BoxFuture<'_, Result<ModelRoundResult, CallError>>;
    fn call_summarizer_model(
        &self,
        r: RoundRequest,
    ) -> BoxFuture<'_, Result<ModelRoundResult, CallError>>;
    fn call_repair_v4_propose(
        &self,
        r: ProposeRequest,
    ) -> BoxFuture<'_, Result<ProposeReply, CallError>>;
    fn repair_v4_prices(&self, route: &str) -> Result<(f64, f64, f64), CallError>;
    /// The saved answer to this exact question, without asking the model. A router that keeps no
    /// record has none (Python: a router with no `recorded` attribute).
    fn recorded(
        &self,
        _q: RecordedQuery,
    ) -> BoxFuture<'_, Result<Option<ModelRoundResult>, CallError>> {
        Box::pin(async { Ok(None) })
    }
}

/// The model router over the providers' HTTP APIs.
pub struct Router {
    pub settings: Arc<Settings>,
    pub runtime: Arc<Runtime>,
    endpoints: Mutex<Vec<(String, Endpoint)>>,
}

/// The arguments of one call, held for every attempt.
struct CallSpec {
    messages: Vec<Value>,
    tools: Option<Vec<Value>>,
    tool_choice: Value,
    spec: Result<SamplingSpec, CallError>,
    parallel_tool_calls: Option<bool>,
    on_reasoning: Option<ReasoningSink>,
    label: String,
}

struct RoleInvoke<'b> {
    router: &'b Router,
    call: &'b CallSpec,
}

impl Invoke<Response> for RoleInvoke<'_> {
    fn call<'a>(
        &'a self,
        target: &'a RouteTarget,
    ) -> BoxFuture<'a, Result<(Response, Usage), CallError>> {
        Box::pin(async move {
            let protocol = protocol_for(&target.provider)?;
            let spec = self.call.spec.clone()?;
            let endpoint = |t: &RouteTarget| self.router.client_for(t);
            let ctx = Ctx {
                settings: &self.router.settings,
                runtime: &self.router.runtime,
                endpoint: &endpoint,
            };
            protocol
                .invoke(
                    &ctx,
                    Attempt {
                        target,
                        conversation: &self.call.messages,
                        tools: self.call.tools.as_deref(),
                        tool_choice: &self.call.tool_choice,
                        spec: &spec,
                        parallel_tool_calls: self.call.parallel_tool_calls,
                        on_reasoning: self.call.on_reasoning.clone(),
                        label: &self.call.label,
                    },
                )
                .await
        })
    }
}

fn cost_of(target: &RouteTarget, usage: &Usage) -> Result<f64, CallError> {
    pricing::estimate_cost(
        &target.provider,
        &target.model,
        Tokens {
            input_tokens: usage.input_tokens,
            output_tokens: usage.output_tokens,
            cached_input_tokens: usage.cached_input_tokens,
            cache_write_tokens: usage.cache_write_tokens,
            cache_write_30m_tokens: usage.cache_write_30m_tokens,
        },
    )
}

fn job8(job_id: &str) -> String {
    py_compat::head(job_id, 8)
}

const PROPOSE_ROLE: &str = "repair_v4_propose";
pub const PROPOSE_ATTEMPT_TIMEOUT_S: f64 = 120.0;
pub const PROPOSE_ROUND_DEADLINE_S: f64 = 300.0;

fn propose_spec() -> SamplingSpec {
    SamplingSpec {
        thinking_off: true,
        hard_max_tokens: true,
        ..SamplingSpec::new(REPAIR_V4_PROPOSE_MAX_OUTPUT_TOKENS)
    }
}

fn propose_route(provider: &str, model: &str) -> Result<ModelRoute, CallError> {
    let mut spec = RouteSpec::new(
        PROPOSE_ROLE,
        RouteTarget::new(provider, model, &format!("{PROPOSE_ROLE}:{model}")),
    );
    spec.required_capabilities = [Capability::Tools, Capability::Multimodal].into();
    spec.timeout_s = PROPOSE_ATTEMPT_TIMEOUT_S;
    spec.total_deadline_s = Some(PROPOSE_ROUND_DEADLINE_S);
    spec.retry = RetryPolicy {
        max_attempts: 2,
        backoff_base_s: 5.0,
        backoff_max_s: 30.0,
        ..RetryPolicy::default()
    };
    spec.concurrency_budget = 4;
    spec.queue_deadline_s = 60.0;
    spec.require_price = true;
    ModelRoute::new(spec).map_err(|m| CallError::other("ValueError", m))
}

fn split_route(route: &str) -> Result<(String, String), CallError> {
    match route.split_once(':') {
        Some((p, m)) if !p.is_empty() && !m.is_empty() => Ok((p.to_owned(), m.to_owned())),
        _ => Err(CallError::other(
            "ValueError",
            format!(
                "repair_v4_propose route {} is not 'provider:model'",
                py_compat::repr_str(route)
            ),
        )),
    }
}

impl Router {
    pub fn new(settings: Arc<Settings>, runtime: Arc<Runtime>) -> Self {
        Router {
            settings,
            runtime,
            endpoints: Mutex::new(Vec::new()),
        }
    }

    /// `providers.client_for(target)`: the provider's client, built on first use.
    pub fn client_for(&self, target: &RouteTarget) -> Result<Endpoint, CallError> {
        let p = &self.settings.providers;
        let configuration = |env: &str, prov: &str| {
            CallError::other(
                "ConfigurationError",
                format!(
                    "{env} is not set, but a route targets the {prov} provider. Set it, or point \
                     the route elsewhere. (Startup validation reports this for the enabled \
                     profile.)"
                ),
            )
        };
        let (sdk, base, key, connect, read, header, retries) = match target.provider.as_str() {
            "deepinfra" => {
                if p.deepinfra_api_key.is_empty() {
                    return Err(configuration("DEEPINFRA_API_KEY", "deepinfra"));
                }
                (
                    Sdk::OpenAi,
                    &p.deepinfra_base_url,
                    &p.deepinfra_api_key,
                    p.deepinfra_connect_timeout,
                    p.deepinfra_read_timeout,
                    crate::py::str_float(p.deepinfra_read_timeout),
                    2,
                )
            }
            "deepseek" => {
                if p.deepseek_api_key.is_empty() {
                    return Err(configuration("DEEPSEEK_API_KEY", "deepseek"));
                }
                (
                    Sdk::OpenAi,
                    &p.deepseek_base_url,
                    &p.deepseek_api_key,
                    5.0,
                    600.0,
                    "600".to_owned(),
                    2,
                )
            }
            "openai" => {
                if p.openai_api_key.is_empty() {
                    return Err(configuration("OPENAI_API_KEY", "openai"));
                }
                (
                    Sdk::OpenAi,
                    &p.openai_base_url,
                    &p.openai_api_key,
                    5.0,
                    600.0,
                    "600".to_owned(),
                    2,
                )
            }
            "anthropic" => {
                if p.anthropic_api_key.is_empty() {
                    return Err(configuration("ANTHROPIC_API_KEY", "anthropic"));
                }
                (
                    Sdk::Anthropic,
                    &p.anthropic_base_url,
                    &p.anthropic_api_key,
                    5.0,
                    600.0,
                    "600".to_owned(),
                    0,
                )
            }
            other => {
                return Err(CallError::other(
                    "ValueError",
                    format!(
                        "no adapter for provider {} (route target {}). Configured providers: \
                         anthropic, deepinfra, deepseek, openai.",
                        py_compat::repr_str(other),
                        target.label()
                    ),
                ));
            }
        };
        let mut cache = self.endpoints.lock().unwrap_or_else(|p| p.into_inner());
        if let Some((_, e)) = cache.iter().find(|(k, _)| *k == target.provider) {
            return Ok(e.clone());
        }
        let e = Endpoint::new(sdk, base, key, connect, read, header, retries)?;
        cache.push((target.provider.clone(), e.clone()));
        Ok(e)
    }

    async fn exec(
        &self,
        route: &ModelRoute,
        call: &CallSpec,
        job_id: &str,
    ) -> Result<(Response, RouteTarget, i64), ExecError> {
        let inv = RoleInvoke { router: self, call };
        execute(
            &self.settings,
            &self.runtime,
            route,
            &inv,
            router_classify,
            job_id,
            Some(cost_of),
        )
        .await
    }

    /// `_run`: an answer or a failure marker; nothing else leaves it.
    async fn run(
        &self,
        route: &ModelRoute,
        call: &CallSpec,
        job_id: &str,
    ) -> Result<ModelRoundResult, CallError> {
        match self.exec(route, call, job_id).await {
            Err(ExecError::Exhausted(exc)) => {
                log::error!(
                    target: TARGET,
                    "Router: {} exhausted its route - category={} phase={} provider={} model={} \
                     attempts={} job_id={job_id} detail={}",
                    route.role,
                    exc.category.value(),
                    exc.phase.value(),
                    exc.provider,
                    exc.model,
                    exc.attempts,
                    exc.detail
                );
                Ok(ModelRoundResult::marker(
                    marker_for(&route.role, exc.category)?,
                    ProviderAttemptInfo {
                        attempts: exc.attempts,
                        provider: exc.provider,
                        model: exc.model,
                    },
                ))
            }
            Err(ExecError::Raised(exc)) => {
                let category = unexpected_category(&exc);
                log::error!(
                    target: TARGET,
                    "Router: {} route raised instead of answering - category={} job_id={job_id} \
                     detail={}",
                    route.role,
                    category.value(),
                    describe_failure(&exc)
                );
                Ok(ModelRoundResult::marker(
                    marker_for(&route.role, category)?,
                    ProviderAttemptInfo::default(),
                ))
            }
            Ok((response, target, attempts)) => {
                let read = protocol_for(&target.provider)
                    .and_then(|p| p.normalize(&response, &target, attempts));
                match read {
                    Ok(r) => Ok(r),
                    Err(exc) => {
                        log::error!(
                            target: TARGET,
                            "Router: {} answer from {} could not be read - job_id={job_id} detail={}",
                            route.role,
                            target.label(),
                            describe_failure(&exc)
                        );
                        Ok(ModelRoundResult::marker(
                            marker_for(
                                &route.role,
                                crate::model_routing::FailureCategory::EmptyResponse,
                            )?,
                            ProviderAttemptInfo {
                                attempts,
                                provider: target.provider.clone(),
                                model: target.model.clone(),
                            },
                        ))
                    }
                }
            }
        }
    }

    /// `_run_glm_stream`: builder and planner (streamed, tools, a caller's effort).
    pub async fn run_streamed_route(
        &self,
        route: &ModelRoute,
        label: &str,
        r: RoundRequest,
    ) -> Result<ModelRoundResult, CallError> {
        let mut spec = spec_for(&route.role, &self.settings)?;
        if !r.effort.is_empty() {
            spec.effort = r.effort.clone();
        }
        let call = CallSpec {
            messages: r.messages,
            tools: r.tools,
            tool_choice: r.tool_choice,
            spec: Ok(spec),
            parallel_tool_calls: r.parallel_tool_calls,
            on_reasoning: r.on_reasoning,
            label: format!("{label}:{}", job8(&r.job_id)),
        };
        self.run(route, &call, &r.job_id).await
    }

    /// `_run_reviewer`: the reviewers (streamed, tools, tool_choice always auto).
    async fn run_reviewer(
        &self,
        route: &ModelRoute,
        label: &str,
        r: RoundRequest,
    ) -> Result<ModelRoundResult, CallError> {
        let call = CallSpec {
            messages: r.messages,
            tools: r.tools,
            tool_choice: json!("auto"),
            spec: spec_for(&route.role, &self.settings),
            parallel_tool_calls: r.parallel_tool_calls,
            on_reasoning: r.on_reasoning,
            label: format!("{label}:{}", job8(&r.job_id)),
        };
        self.run(route, &call, &r.job_id).await
    }

    /// `_run_chat`: intake-shaped calls (not streamed), labelled for telemetry.
    async fn run_chat(
        &self,
        route: &ModelRoute,
        label: &str,
        r: RoundRequest,
        tools: Option<Vec<Value>>,
        max_tokens: Option<i64>,
    ) -> Result<ModelRoundResult, CallError> {
        let mut spec = spec_for(&route.role, &self.settings)?;
        if let Some(m) = max_tokens.filter(|m| *m != 0) {
            spec.max_tokens = m.max(1);
        }
        let call = CallSpec {
            messages: r.messages,
            tools,
            tool_choice: json!("auto"),
            spec: Ok(spec),
            parallel_tool_calls: None,
            on_reasoning: None,
            label: label.to_owned(),
        };
        telemetry::calling(label, self.run(route, &call, &r.job_id)).await
    }

    async fn builder(&self, r: RoundRequest) -> Result<ModelRoundResult, CallError> {
        log::info!(
            target: TARGET,
            "Router: Builder request - messages={} tools={} tool_choice={} job_id={}",
            r.messages.len(),
            r.tools.as_ref().map_or(0, Vec::len),
            py_compat::to_str(&r.tool_choice),
            r.job_id
        );
        let route = self.settings.builder.route.clone();
        let mut r = r;
        r.effort = String::new();
        self.run_streamed_route(&route, "Builder", r).await
    }

    async fn planner(&self, r: RoundRequest) -> Result<ModelRoundResult, CallError> {
        let route = self.settings.planner.route.clone();
        self.run_streamed_route(&route, "Planner", r).await
    }

    async fn reviewer(&self, r: RoundRequest) -> Result<ModelRoundResult, CallError> {
        let route = self.settings.reviewer.route.clone();
        self.run_reviewer(&route, "Reviewer", r).await
    }

    async fn shell_fixer(&self, r: RoundRequest) -> Result<ModelRoundResult, CallError> {
        let route = self.settings.shell_fixer_route.clone();
        let mut r = r;
        r.parallel_tool_calls = None;
        r.on_reasoning = None;
        self.run_reviewer(&route, "ShellFixer", r).await
    }

    async fn intake(&self, r: RoundRequest) -> Result<ModelRoundResult, CallError> {
        let route = self.settings.intake.route.clone();
        let name = r.name.clone().unwrap_or_else(|| "Intake".to_owned());
        let tools = r.tools.clone();
        let max_tokens = r.max_tokens;
        self.run_chat(&route, &name, r, tools, max_tokens).await
    }

    async fn chat(&self, r: RoundRequest) -> Result<ModelRoundResult, CallError> {
        let route = self.settings.intake.chat_route();
        let mut spec = spec_for(&route.role, &self.settings)?;
        spec.effort = self.settings.providers.chat_effort.clone();
        if self.settings.intake.chat_max_tokens != 0 {
            spec.max_tokens = self.settings.intake.chat_max_tokens;
        }
        let name = r.name.clone().unwrap_or_else(|| "ChatReply".to_owned());
        let offered = r
            .tools
            .clone()
            .filter(|t| !t.is_empty() && route.required_capabilities.contains(&Capability::Tools));
        let call = CallSpec {
            messages: r.messages,
            tools: offered,
            tool_choice: json!("auto"),
            spec: Ok(spec),
            parallel_tool_calls: None,
            on_reasoning: None,
            label: name.clone(),
        };
        telemetry::calling(&name, self.run(&route, &call, &r.job_id)).await
    }

    async fn repair_review(&self, r: RoundRequest) -> Result<ModelRoundResult, CallError> {
        let route = self.settings.intake.route.clone();
        let name = r.name.clone().unwrap_or_else(|| "RepairReview".to_owned());
        match r.tools.clone() {
            None => self.run_chat(&route, &name, r, None, None).await,
            Some(_) if !route.required_capabilities.contains(&Capability::Tools) => {
                Err(CallError::other(
                    "ToolsUnsupported",
                    format!("the {} route declares no tool capability", route.role),
                ))
            }
            Some(t) => self.run_chat(&route, &name, r, Some(t), None).await,
        }
    }

    async fn summarizer(&self, r: RoundRequest) -> Result<ModelRoundResult, CallError> {
        let route = self.settings.summarizer_route.clone();
        let call = CallSpec {
            messages: r.messages,
            tools: None,
            tool_choice: json!("auto"),
            spec: spec_for(&route.role, &self.settings),
            parallel_tool_calls: None,
            on_reasoning: None,
            label: "summarizer".to_owned(),
        };
        match self.exec(&route, &call, &r.job_id).await {
            Ok((response, target, attempts)) => {
                protocol_for(&target.provider)?.normalize(&response, &target, attempts)
            }
            Err(ExecError::Exhausted(e)) => Err(e.as_call_error()),
            Err(ExecError::Raised(e)) => Err(e),
        }
    }

    async fn propose(&self, r: ProposeRequest) -> Result<ProposeReply, CallError> {
        let (provider, model) = split_route(&r.route)?;
        pricing::require_price(&provider, &model)?;
        let mut spec = propose_spec();
        spec.cache_key = r.cache_key.clone();
        if let Some(m) = r.max_output_tokens {
            spec.max_tokens = m.clamp(1, REPAIR_V4_PROPOSE_MAX_OUTPUT_TOKENS);
        }
        let call = CallSpec {
            messages: r.messages,
            tools: Some(r.tools),
            tool_choice: r.tool_choice,
            spec: Ok(spec),
            parallel_tool_calls: None,
            on_reasoning: None,
            label: format!("{PROPOSE_ROLE}:{}", job8(&r.job_id)),
        };
        let route_obj = propose_route(&provider, &model)?;
        let attempt = async {
            let (response, target, attempts) = self.exec(&route_obj, &call, &r.job_id).await?;
            let result = protocol_for(&target.provider)
                .and_then(|p| p.normalize(&response, &target, attempts))
                .map_err(ExecError::Raised)?;
            Ok::<_, ExecError>((result, target))
        }
        .await;
        let failed = |marker: String, info: ProviderAttemptInfo| ProposeReply {
            reply: ModelRoundResult::marker(marker, info),
            cost_usd: 0.0,
            provider: provider.clone(),
            model: model.clone(),
        };
        let (result, target) = match attempt {
            Ok(x) => x,
            Err(ExecError::Raised(e)) if e.class == "UnpricedModel" => return Err(e),
            Err(ExecError::Exhausted(exc)) => {
                log::error!(
                    target: TARGET,
                    "Router: {PROPOSE_ROLE} exhausted its route - category={} provider={} model={} \
                     attempts={} job_id={} detail={}",
                    exc.category.value(),
                    exc.provider,
                    exc.model,
                    exc.attempts,
                    r.job_id,
                    exc.detail
                );
                return Ok(failed(
                    format!("{PROPOSE_ROLE}:{}", exc.category.value()),
                    ProviderAttemptInfo {
                        attempts: exc.attempts,
                        provider: exc.provider.clone(),
                        model: exc.model.clone(),
                    },
                ));
            }
            Err(ExecError::Raised(e)) => {
                let category = unexpected_category(&e);
                log::error!(
                    target: TARGET,
                    "Router: {PROPOSE_ROLE} raised instead of answering - category={} job_id={} \
                     detail={}",
                    category.value(),
                    r.job_id,
                    describe_failure(&e)
                );
                return Ok(failed(
                    format!("{PROPOSE_ROLE}:{}", category.value()),
                    ProviderAttemptInfo::default(),
                ));
            }
        };
        let cost = pricing::estimate_cost(
            &target.provider,
            &target.model,
            Tokens {
                input_tokens: result.input_tokens,
                output_tokens: result.output_tokens,
                cached_input_tokens: result.cached_input_tokens,
                cache_write_tokens: result.cache_write_tokens,
                cache_write_30m_tokens: result.cache_write_30m_tokens,
            },
        )?;
        Ok(ProposeReply {
            reply: result,
            cost_usd: cost,
            provider: target.provider.clone(),
            model: target.model.clone(),
        })
    }
}

impl ModelRouter for Router {
    fn call_builder_model(
        &self,
        r: RoundRequest,
    ) -> BoxFuture<'_, Result<ModelRoundResult, CallError>> {
        Box::pin(self.builder(r))
    }
    fn call_planner_model(
        &self,
        r: RoundRequest,
    ) -> BoxFuture<'_, Result<ModelRoundResult, CallError>> {
        Box::pin(self.planner(r))
    }
    fn call_reviewer_with_tools(
        &self,
        r: RoundRequest,
    ) -> BoxFuture<'_, Result<ModelRoundResult, CallError>> {
        Box::pin(self.reviewer(r))
    }
    fn call_shell_fixer(
        &self,
        r: RoundRequest,
    ) -> BoxFuture<'_, Result<ModelRoundResult, CallError>> {
        Box::pin(self.shell_fixer(r))
    }
    fn call_intake_model(
        &self,
        r: RoundRequest,
    ) -> BoxFuture<'_, Result<ModelRoundResult, CallError>> {
        Box::pin(self.intake(r))
    }
    fn call_chat_model(
        &self,
        r: RoundRequest,
    ) -> BoxFuture<'_, Result<ModelRoundResult, CallError>> {
        Box::pin(self.chat(r))
    }
    fn call_repair_review_model(
        &self,
        r: RoundRequest,
    ) -> BoxFuture<'_, Result<ModelRoundResult, CallError>> {
        Box::pin(self.repair_review(r))
    }
    fn call_summarizer_model(
        &self,
        r: RoundRequest,
    ) -> BoxFuture<'_, Result<ModelRoundResult, CallError>> {
        Box::pin(self.summarizer(r))
    }
    fn call_repair_v4_propose(
        &self,
        r: ProposeRequest,
    ) -> BoxFuture<'_, Result<ProposeReply, CallError>> {
        Box::pin(self.propose(r))
    }

    /// `repair_v4_prices(route)`: input at the dearest rate it can be billed at.
    fn repair_v4_prices(&self, route: &str) -> Result<(f64, f64, f64), CallError> {
        let (provider, model) = split_route(route)?;
        let (p_in, p_out, p_cached) = pricing::require_price(&provider, &model)?;
        Ok(match pricing::cache_write_prices(&provider, &model) {
            Some(w) => (p_in.max(w.0), p_out, p_cached),
            None => (p_in, p_out, p_cached),
        })
    }
}

// ---------------------------------------------------------------------------------------------
// contracts/model_inference.py: the role calls through the installed router
// ---------------------------------------------------------------------------------------------

type Slot = RwLock<Option<Arc<dyn ModelRouter>>>;

fn slot() -> &'static Slot {
    static S: OnceLock<Slot> = OnceLock::new();
    S.get_or_init(|| RwLock::new(None))
}

pub fn set_model_router(router: Option<Arc<dyn ModelRouter>>) {
    *slot().write().unwrap_or_else(|p| p.into_inner()) = router;
}

pub fn router_installed() -> bool {
    slot().read().unwrap_or_else(|p| p.into_inner()).is_some()
}

/// The installed router, if any.
pub fn installed_router() -> Option<Arc<dyn ModelRouter>> {
    slot().read().unwrap_or_else(|p| p.into_inner()).clone()
}

fn installed() -> Result<Arc<dyn ModelRouter>, CallError> {
    slot()
        .read()
        .unwrap_or_else(|p| p.into_inner())
        .clone()
        .ok_or_else(|| {
            CallError::other(
                "ModelInferenceError",
                "no model router configured - runtime composition must call set_model_router()",
            )
        })
}

pub async fn call_builder_model(r: RoundRequest) -> Result<ModelRoundResult, CallError> {
    installed()?.call_builder_model(r).await
}

pub async fn call_planner_model(r: RoundRequest) -> Result<ModelRoundResult, CallError> {
    installed()?.call_planner_model(r).await
}

pub async fn call_intake_model(r: RoundRequest) -> Result<ModelRoundResult, CallError> {
    installed()?.call_intake_model(r).await
}

/// CHAT-llm7's chat writer; `tools` are the definitions its callers pass.
pub async fn call_chat_model(r: RoundRequest) -> Result<ModelRoundResult, CallError> {
    installed()?.call_chat_model(r).await
}

/// One repair-review round; `tools` as ToolSchema, turned into definitions.
pub async fn call_repair_review_model(
    mut r: RoundRequest,
    tools: Option<Vec<ToolSchema>>,
) -> Result<ModelRoundResult, CallError> {
    r.tools = tools.map(|t| t.iter().map(ToolSchema::definition).collect());
    installed()?.call_repair_review_model(r).await
}

pub async fn call_reviewer_with_tools(r: RoundRequest) -> Result<ModelRoundResult, CallError> {
    installed()?.call_reviewer_with_tools(r).await
}

pub async fn call_summarizer_model(r: RoundRequest) -> Result<ModelRoundResult, CallError> {
    installed()?.call_summarizer_model(r).await
}

pub async fn call_shell_fixer(r: RoundRequest) -> Result<ModelRoundResult, CallError> {
    installed()?.call_shell_fixer(r).await
}

pub async fn call_repair_v4_propose(r: ProposeRequest) -> Result<ProposeReply, CallError> {
    installed()?.call_repair_v4_propose(r).await
}

pub fn repair_v4_route_prices(route: &str) -> Result<(f64, f64, f64), CallError> {
    installed()?.repair_v4_prices(route)
}
