//! `adapters/model_inference/protocols/`: which wire protocol a provider speaks, and the three that
//! exist - chat completions (deepinfra, deepseek), OpenAI Responses (openai) and Anthropic Messages
//! (anthropic). Each makes ONE attempt against one target and reads its own answer back.

pub mod anthropic;
pub mod chat;
pub mod responses;

use std::sync::Arc;

use serde_json::Value;

use crate::call_kwargs::SamplingSpec;
use crate::capacity::BoxFuture;
use crate::contract::{ModelRoundResult, Usage};
use crate::errors::CallError;
use crate::model_routing::RouteTarget;
use crate::runtime::Runtime;
use crate::sdk::Endpoint;
use crate::settings::Settings;

/// Where a streaming route hands the reasoning so far. An `Err` drops the sink for the rest of the
/// call (a trace that fails never costs the round).
pub type ReasoningSink = Arc<dyn Fn(String) -> BoxFuture<'static, Result<(), ()>> + Send + Sync>;

/// One attempt's inputs.
pub struct Attempt<'a> {
    pub target: &'a RouteTarget,
    pub conversation: &'a [Value],
    pub tools: Option<&'a [Value]>,
    pub tool_choice: &'a Value,
    pub spec: &'a SamplingSpec,
    pub parallel_tool_calls: Option<bool>,
    pub on_reasoning: Option<ReasoningSink>,
    pub label: &'a str,
}

impl Attempt<'_> {
    /// `if tools:` - a non-empty list.
    pub fn has_tools(&self) -> bool {
        self.tools.is_some_and(|t| !t.is_empty())
    }
}

/// What the attempt's context provides: settings, the clock and random sources, the client.
pub struct Ctx<'a> {
    pub settings: &'a Settings,
    pub runtime: &'a Runtime,
    pub endpoint: &'a (dyn Fn(&RouteTarget) -> Result<Endpoint, CallError> + Sync),
}

/// A protocol's own answer, opaque to routing and read back by the same protocol.
pub enum Response {
    /// a chat-completions answer (or the SDK's text when the body was not JSON)
    Chat(crate::sdk::Parsed),
    Responses(crate::sdk::Parsed),
    Anthropic(Box<anthropic::AnthropicReply>),
}

#[derive(Clone, Copy, Debug, PartialEq, Eq)]
pub enum Protocol {
    ChatCompletions,
    Responses,
    AnthropicMessages,
}

/// `protocol_for(provider)`.
pub fn protocol_for(provider: &str) -> Result<Protocol, CallError> {
    match provider {
        "deepinfra" | "deepseek" => Ok(Protocol::ChatCompletions),
        "openai" => Ok(Protocol::Responses),
        "anthropic" => Ok(Protocol::AnthropicMessages),
        _ => Err(CallError::key_error(&format!(
            "no wire protocol registered for provider {}; providers that have one: ['anthropic', \
             'deepinfra', 'deepseek', 'openai']",
            py_compat::repr_str(provider)
        ))),
    }
}

/// `registered()`.
pub fn registered() -> Vec<&'static str> {
    vec!["anthropic", "deepinfra", "deepseek", "openai"]
}

impl Protocol {
    pub async fn invoke(
        self,
        ctx: &Ctx<'_>,
        a: Attempt<'_>,
    ) -> Result<(Response, Usage), CallError> {
        match self {
            Protocol::ChatCompletions => chat::invoke(ctx, a).await,
            Protocol::Responses => responses::invoke(ctx, a).await,
            Protocol::AnthropicMessages => anthropic::invoke(ctx, a).await,
        }
    }

    pub fn normalize(
        self,
        response: &Response,
        target: &RouteTarget,
        attempts: i64,
    ) -> Result<ModelRoundResult, CallError> {
        match (self, response) {
            (Protocol::ChatCompletions, Response::Chat(r)) => chat::normalize(r, target, attempts),
            (Protocol::Responses, Response::Responses(r)) => {
                Ok(responses::normalize(r, target, attempts))
            }
            (Protocol::AnthropicMessages, Response::Anthropic(r)) => {
                anthropic::normalize(r, target, attempts)
            }
            _ => Err(CallError::other(
                "AttributeError",
                "a response read back through a protocol that did not make it",
            )),
        }
    }
}

/// Hand the reasoning so far to the sink; drop the sink when it fails.
pub async fn emit_reasoning(sink: &mut Option<ReasoningSink>, so_far: String) {
    if let Some(s) = sink.clone()
        && s(so_far).await.is_err()
    {
        *sink = None;
    }
}

/// `type(x).__name__` of a JSON value as Python holds it.
pub fn type_name(v: &Value) -> &'static str {
    match v {
        Value::Null => "NoneType",
        Value::Bool(_) => "bool",
        Value::Number(n) if n.is_f64() => "float",
        Value::Number(_) => "int",
        Value::String(_) => "str",
        Value::Array(_) => "list",
        Value::Object(_) => "dict",
    }
}
