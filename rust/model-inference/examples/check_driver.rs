//! The Rust side of rust/tools/check_models.sh: the scenarios of one profile through this crate's role
//! calls, against the fake provider (rust/tools/fake_models.py). Prints one JSON line per scenario in
//! the shape rust/tools/check_models_driver.py prints.
//!
//! Usage: check_driver <scenarios.json> <profile> <fake_port>
//!        check_driver --config <scenarios.json>      (one config check, from the process environment)

use std::sync::{Arc, Mutex};

use model_inference::capacity::{
    self, BoxFuture, CapacityController, Lease, LocalCapacityController, RedisCapacityController,
};
use model_inference::contract::{ProposeReply, ToolSchema};
use model_inference::errors::CallError;
use model_inference::model_routing::{ModelRoute, RetryPolicy, RouteSpec, RouteTarget};
use model_inference::protocols::ReasoningSink;
use model_inference::resilience;
use model_inference::router::{self, ProposeRequest, RoundRequest, Router};
use model_inference::runtime::{RecordingClock, Runtime};
use model_inference::settings::Settings;
use model_inference::telemetry::{
    self, InferenceCall, InferenceTelemetry, RedisInferenceTelemetrySink,
};
use serde_json::{Map, Value, json};

const ROUTING_SEED: u64 = 1234;
const SDK_SEED: u64 = 5678;

struct Sink(Mutex<Vec<Value>>);

impl InferenceTelemetry for Sink {
    fn record<'a>(&'a self, call: &'a InferenceCall) -> BoxFuture<'a, Result<(), String>> {
        self.0
            .lock()
            .unwrap_or_else(|p| p.into_inner())
            .push(call.as_record());
        Box::pin(async { Ok(()) })
    }
}

struct Refusing;

impl CapacityController for Refusing {
    fn acquire<'a>(
        &'a self,
        _: &'a str,
        _: i64,
        _: f64,
    ) -> BoxFuture<'a, Result<Option<Lease>, CallError>> {
        Box::pin(async { Ok(None) })
    }
    fn release<'a>(&'a self, _: &'a Lease) -> BoxFuture<'a, Result<(), CallError>> {
        Box::pin(async { Ok(()) })
    }
    fn depth<'a>(&'a self, _: &'a str) -> BoxFuture<'a, Result<i64, CallError>> {
        Box::pin(async { Ok(0) })
    }
}

struct Broken;

impl CapacityController for Broken {
    fn acquire<'a>(
        &'a self,
        _: &'a str,
        _: i64,
        _: f64,
    ) -> BoxFuture<'a, Result<Option<Lease>, CallError>> {
        Box::pin(async {
            Err(CallError::other(
                "ConnectionError",
                "admission store unreachable",
            ))
        })
    }
    fn release<'a>(&'a self, _: &'a Lease) -> BoxFuture<'a, Result<(), CallError>> {
        Box::pin(async { Ok(()) })
    }
    fn depth<'a>(&'a self, _: &'a str) -> BoxFuture<'a, Result<i64, CallError>> {
        Box::pin(async { Ok(0) })
    }
}

async fn clear_redis(url: &str, prefix: &str) {
    if let Ok(client) = redis::Client::open(url)
        && let Ok(mut c) = client.get_multiplexed_async_connection().await
    {
        let _: Result<i64, _> = redis::cmd("DEL")
            .arg(format!("{prefix}inference:calls"))
            .arg("job:redis-job:inference")
            .query_async(&mut c)
            .await;
    }
}

async fn ctl(http: &reqwest::Client, port: &str, path: &str, body: Option<&Value>) -> Value {
    let url = format!("http://127.0.0.1:{port}{path}");
    let r = match body {
        Some(b) => http.post(url).body(b.to_string()).send().await,
        None => http.get(url).send().await,
    };
    match r {
        Ok(r) => {
            serde_json::from_slice(&r.bytes().await.unwrap_or_default()).unwrap_or(Value::Null)
        }
        Err(e) => json!({"control_error": e.to_string()}),
    }
}

fn s(v: &Value, k: &str) -> String {
    v.get(k).and_then(Value::as_str).unwrap_or("").to_owned()
}

fn target(v: &Value) -> RouteTarget {
    RouteTarget::new(&s(v, "provider"), &s(v, "model"), &s(v, "circuit_group"))
}

fn build_route(spec: &Value) -> ModelRoute {
    let mut r = RouteSpec::new(&s(spec, "role"), target(&spec["primary"]));
    if let Some(sb) = spec.get("standby").filter(|x| !x.is_null()) {
        r.standby = Some(target(sb));
    }
    r.timeout_s = spec["timeout_s"].as_f64().unwrap_or(120.0);
    r.retry = RetryPolicy {
        max_attempts: spec["max_attempts"].as_i64().unwrap_or(3),
        backoff_base_s: spec["backoff_base_s"].as_f64().unwrap_or(1.0),
        backoff_max_s: spec["backoff_max_s"].as_f64().unwrap_or(60.0),
        ..RetryPolicy::default()
    };
    r.concurrency_budget = spec["concurrency_budget"].as_i64().unwrap_or(8);
    r.queue_deadline_s = spec["queue_deadline_s"].as_f64().unwrap_or(30.0);
    ModelRoute::new(r).unwrap_or_else(|e| panic!("route: {e}"))
}

fn request(args: &Value, sink: Option<ReasoningSink>) -> RoundRequest {
    let mut r = RoundRequest::new(args["messages"].as_array().cloned().unwrap_or_default());
    r.tools = args.get("tools").and_then(Value::as_array).cloned();
    if let Some(tc) = args.get("tool_choice") {
        r.tool_choice = tc.clone();
    }
    r.job_id = s(args, "job_id");
    r.user_id = s(args, "user_id");
    r.parallel_tool_calls = args.get("parallel_tool_calls").and_then(Value::as_bool);
    r.on_reasoning = sink;
    r.effort = s(args, "effort");
    r.name = args.get("name").and_then(Value::as_str).map(str::to_owned);
    r.max_tokens = args.get("max_tokens").and_then(Value::as_i64);
    r
}

fn propose_json(p: &ProposeReply) -> Value {
    json!({"propose": {"reply": p.reply.to_json(), "cost_usd": p.cost_usd, "provider": p.provider,
                       "model": p.model}})
}

fn error_json(e: &CallError) -> Value {
    let mut m = Map::new();
    m.insert("raised".into(), json!(e.class));
    m.insert("message".into(), json!(e.text));
    if let Some(x) = &e.exhausted {
        m.insert(
            "route".into(),
            json!({"category": x.category.value(), "phase": x.phase.value(), "attempts": x.attempts,
                   "provider": x.provider, "model": x.model}),
        );
    }
    Value::Object(m)
}

async fn run_step(router: &Router, step: &Value, sink: Option<ReasoningSink>) -> Value {
    let args = &step["args"];
    let call = s(step, "call");
    let fut = async {
        match call.as_str() {
            "call_repair_v4_propose" => {
                let r = ProposeRequest {
                    messages: args["messages"].as_array().cloned().unwrap_or_default(),
                    tools: args["tools"].as_array().cloned().unwrap_or_default(),
                    route: s(args, "route"),
                    job_id: s(args, "job_id"),
                    user_id: s(args, "user_id"),
                    tool_choice: args.get("tool_choice").cloned().unwrap_or(json!("auto")),
                    cache_key: s(args, "cache_key"),
                    max_output_tokens: args.get("max_output_tokens").and_then(Value::as_i64),
                };
                router::call_repair_v4_propose(r)
                    .await
                    .map_or_else(|e| error_json(&e), |p| propose_json(&p))
            }
            other => {
                let req = request(args, sink);
                let out = match other {
                    "call_builder_model" => router::call_builder_model(req).await,
                    "call_planner_model" => router::call_planner_model(req).await,
                    "call_reviewer_with_tools" => router::call_reviewer_with_tools(req).await,
                    "call_shell_fixer" => router::call_shell_fixer(req).await,
                    "call_intake_model" => router::call_intake_model(req).await,
                    "call_chat_model" => router::call_chat_model(req).await,
                    "call_summarizer_model" => router::call_summarizer_model(req).await,
                    "call_repair_review_model" => {
                        let tools = args.get("tools_schema").and_then(Value::as_array).map(|t| {
                            t.iter()
                                .map(|x| ToolSchema {
                                    name: s(x, "name"),
                                    description: s(x, "description"),
                                    parameters: x["parameters"].clone(),
                                })
                                .collect()
                        });
                        router::call_repair_review_model(req, tools).await
                    }
                    "route_stream" => {
                        let route = build_route(&args["route"]);
                        router.run_streamed_route(&route, "Builder", req).await
                    }
                    _ => Err(CallError::other(
                        "KeyError",
                        format!("unknown call {other}"),
                    )),
                };
                out.map_or_else(|e| error_json(&e), |r| json!({"result": r.to_json()}))
            }
        }
    };
    let scope = s(step, "scope");
    if scope.is_empty() {
        fut.await
    } else {
        telemetry::scope(&scope, fut).await
    }
}

async fn run_profile(path: &str, profile: &str, port: &str) {
    let doc: Value = serde_json::from_str(&std::fs::read_to_string(path).unwrap_or_default())
        .unwrap_or_else(|e| panic!("scenarios: {e}"));
    let settings = Arc::new(Settings::from_env().unwrap_or_else(|e| panic!("settings: {e}")));
    let clock = Arc::new(RecordingClock::default());
    let runtime = Arc::new(Runtime::with(clock.clone(), ROUTING_SEED, SDK_SEED));
    let router = Arc::new(Router::new(settings, runtime.clone()));
    router::set_model_router(Some(router.clone()));
    let sink = Arc::new(Sink(Mutex::new(Vec::new())));
    telemetry::set_inference_telemetry(Some(sink.clone()));
    let http = reqwest::Client::new();
    for sc in doc["scenarios"].as_array().cloned().unwrap_or_default() {
        if s(&sc, "profile") != profile {
            continue;
        }
        runtime.reseed(ROUTING_SEED, SDK_SEED);
        if sc["fresh_breakers"].as_bool().unwrap_or(true) {
            resilience::reset_breakers();
        }
        let cap = s(&sc, "capacity");
        let redis_cap = (cap == "redis").then(|| {
            Arc::new(RedisCapacityController::new(
                &router.settings.providers.redis_url,
                &router.settings.providers.redis_key_prefix,
            ))
        });
        let controller: Option<Arc<dyn CapacityController>> = match cap.as_str() {
            "local" => Some(Arc::new(LocalCapacityController::default())),
            "refuse" => Some(Arc::new(Refusing)),
            "raise" => Some(Arc::new(Broken)),
            "redis" => redis_cap.clone().map(|c| c as Arc<dyn CapacityController>),
            _ => None,
        };
        capacity::set_capacity_controller(controller);
        let redis_sink = (cap == "redis").then(|| {
            Arc::new(RedisInferenceTelemetrySink::new(
                &router.settings.providers.redis_url,
                &router.settings.providers.redis_key_prefix,
            ))
        });
        match &redis_sink {
            Some(r) => {
                telemetry::set_inference_telemetry(Some(r.clone()));
                clear_redis(
                    &router.settings.providers.redis_url,
                    &router.settings.providers.redis_key_prefix,
                )
                .await;
            }
            None => telemetry::set_inference_telemetry(Some(sink.clone())),
        }
        let mut steps = Vec::new();
        for step in sc["steps"].as_array().cloned().unwrap_or_default() {
            if let Some(p) = step.get("pause") {
                tokio::time::sleep(std::time::Duration::from_secs_f64(
                    p.as_f64().unwrap_or(0.0),
                ))
                .await;
                steps.push(json!({"pause": p}));
                continue;
            }
            ctl(
                &http,
                port,
                "/_control/script",
                Some(&json!({"responses": step["answers"]})),
            )
            .await;
            clock.take_sleeps();
            sink.0.lock().unwrap_or_else(|p| p.into_inner()).clear();
            let reasoning = Arc::new(Mutex::new(Vec::<String>::new()));
            let rsink: Option<ReasoningSink> = if step["reasoning_sink"].as_bool().unwrap_or(false)
            {
                let r = reasoning.clone();
                Some(Arc::new(move |so_far: String| {
                    r.lock().unwrap_or_else(|p| p.into_inner()).push(so_far);
                    Box::pin(async { Ok(()) }) as BoxFuture<'static, Result<(), ()>>
                }))
            } else {
                None
            };
            let mut out = run_step(&router, &step, rsink).await;
            let log = ctl(&http, port, "/_control/log", None).await;
            let requests: Vec<Value> = log["requests"]
                .as_array()
                .cloned()
                .unwrap_or_default()
                .iter()
                .map(|r| {
                    json!({"method": r["method"], "path": r["path"], "headers": r["headers"],
                           "body": r["body"], "scripted": r["scripted"]})
                })
                .collect();
            let o = out.as_object_mut().unwrap_or_else(|| unreachable!());
            o.insert("requests".into(), Value::Array(requests));
            o.insert("unused_answers".into(), log["unused"].clone());
            o.insert(
                "sleeps".into(),
                Value::Array(
                    clock
                        .take_sleeps()
                        .into_iter()
                        .map(|(w, s)| json!([w.name(), s]))
                        .collect(),
                ),
            );
            o.insert(
                "reasoning_sink".into(),
                json!(*reasoning.lock().unwrap_or_else(|p| p.into_inner())),
            );
            o.insert(
                "telemetry".into(),
                Value::Array(sink.0.lock().unwrap_or_else(|p| p.into_inner()).clone()),
            );
            if let (Some(r), Some(c)) = (&redis_sink, &redis_cap) {
                o.insert(
                    "telemetry".into(),
                    json!(r.recent(100).await.unwrap_or_default()),
                );
                o.insert(
                    "redis_depth".into(),
                    json!(c.depth("openai:default:gpt-5.6-luna").await.unwrap_or(-2)),
                );
            }
            let breakers: Map<String, Value> = resilience::breaker_states()
                .into_iter()
                .map(|(k, v)| (k, json!(v)))
                .collect();
            o.insert("breakers".into(), Value::Object(breakers));
            steps.push(out);
        }
        println!("{}", json!({"name": sc["name"], "steps": steps}));
    }
}

fn config_one() {
    let out = match Settings::from_env() {
        Err(e) => json!({"error": format!("{}: {}", e.class, e.message)}),
        Ok(st) => {
            let r = (|| -> Result<Value, String> {
                let summary = model_inference::routes::summary(&st)
                    .map_err(|e| format!("{}: {}", e.class, e.message))?;
                let unpriced = model_inference::routes::unpriced_role_models()
                    .map_err(|e| format!("{}: {}", e.class, e.text))?;
                let proposer = model_inference::routes::unpriced_proposer_models()
                    .map_err(|e| format!("{}: {}", e.class, e.text))?;
                Ok(json!({
                    "summary": summary,
                    "missing": model_inference::routes::missing_provider_credentials(&st),
                    "providers": model_inference::routes::enabled_llm_providers(&st),
                    "unpriced": unpriced,
                    "proposer_unpriced": proposer,
                }))
            })();
            r.unwrap_or_else(|e| json!({"error": e}))
        }
    };
    println!("{out}");
}

fn main() {
    let args: Vec<String> = std::env::args().collect();
    if args.get(1).map(String::as_str) == Some("--config-one") {
        config_one();
        return;
    }
    let rt = tokio::runtime::Builder::new_multi_thread()
        .worker_threads(2)
        .enable_all()
        .build()
        .unwrap_or_else(|e| panic!("runtime: {e}"));
    rt.block_on(run_profile(&args[1], &args[2], &args[3]));
}
