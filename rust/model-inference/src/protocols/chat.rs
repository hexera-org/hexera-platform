//! `protocols/chat_completions.py`, `messages.py` and `streaming.py`: the OpenAI chat-completions wire
//! format as deepinfra and deepseek serve it, streamed or not.

use serde_json::{Map, Value, json};

use super::{Attempt, Ctx, ReasoningSink, Response, emit_reasoning, type_name};
use crate::call_kwargs::kwargs_for;
use crate::contract::{
    ModelRoundResult, ProviderAttemptInfo, ToolCallRequest, Usage, get, get_truthy, is_effort_mark,
    py_int, py_str,
};
use crate::errors::{CallError, Kind, Sdk};
use crate::model_routing::RouteTarget;
use crate::sdk::{Parsed, SseStream, read_body};

const TARGET: &str = "meshpipeline.adapters.model_inference.streaming";

/// `to_provider_messages`: each turn copied, effort marks left out, another protocol's replay dropped.
pub fn to_provider_messages(conversation: &[Value]) -> Result<Vec<Value>, CallError> {
    let mut out = Vec::new();
    for msg in conversation {
        let Some(m) = msg.as_object() else {
            return Err(CallError::other(
                "TypeError",
                format!("argument of type '{}' is not iterable", type_name(msg)),
            ));
        };
        if !m.contains_key("role") {
            let mut keys: Vec<&String> = m.keys().collect();
            keys.sort();
            let quoted: Vec<String> = keys.iter().map(|k| py_compat::repr_str(k)).collect();
            return Err(CallError::other(
                "ValueError",
                format!("a conversation turn has no role: [{}]", quoted.join(", ")),
            ));
        }
        if is_effort_mark(msg) {
            continue;
        }
        let mut copy = m.clone();
        copy.remove("provider_replay");
        out.push(Value::Object(copy));
    }
    Ok(out)
}

fn usage_from(response: &Value) -> Usage {
    let Some(u) = get(response, "usage").filter(|u| !u.is_null()) else {
        return Usage::default();
    };
    let mut cached = 0;
    if let Some(d) = get(u, "prompt_tokens_details").filter(|d| !d.is_null()) {
        cached = py_int(get(d, "cached_tokens"));
    }
    if cached == 0 {
        cached = py_int(get(u, "prompt_cache_hit_tokens"));
    }
    Usage::new(
        py_int(get(u, "prompt_tokens")),
        cached,
        py_int(get(u, "completion_tokens")),
        0,
        0,
    )
}

pub async fn invoke(ctx: &Ctx<'_>, a: Attempt<'_>) -> Result<(Response, Usage), CallError> {
    // kwargs_for, then the client, then the messages: the order Python evaluates them in
    let kw = kwargs_for(a.target, a.spec)?;
    let endpoint = (ctx.endpoint)(a.target)?;
    let mut body: Map<String, Value> = Map::new();
    body.insert(
        "messages".into(),
        Value::Array(to_provider_messages(a.conversation)?),
    );
    for (k, v) in kw {
        body.insert(k, v);
    }
    if a.has_tools() {
        body.insert(
            "tools".into(),
            Value::Array(a.tools.unwrap_or_default().to_vec()),
        );
        body.insert("tool_choice".into(), a.tool_choice.clone());
        if let Some(p) = a.parallel_tool_calls {
            body.insert("parallel_tool_calls".into(), json!(p));
        }
    }
    let answer = endpoint
        .post(ctx.runtime, "chat/completions", &Value::Object(body), &[])
        .await?;
    let parsed = if a.spec.stream {
        Parsed::Json(consume_chat_stream(SseStream::new(answer), a.label, a.on_reasoning).await?)
    } else {
        read_body(answer).await?
    };
    let response = match &parsed {
        Parsed::Json(v @ Value::Object(_)) => v,
        Parsed::Json(v) => {
            return Err(CallError::other(
                "AttributeError",
                format!("'{}' object has no attribute 'choices'", type_name(v)),
            ));
        }
        Parsed::Text(_) => {
            return Err(CallError::other(
                "AttributeError",
                "'str' object has no attribute 'choices'",
            ));
        }
    };
    if get_truthy(response, "choices").is_none() {
        return Err(CallError::seam(
            Kind::EmptyResponse,
            format!("{}: no choices", a.label),
        ));
    }
    let usage = usage_from(response);
    Ok((Response::Chat(parsed), usage))
}

struct ToolSlot {
    index: i64,
    id: Option<Value>,
    kind: Value,
    name: Value,
    arguments: String,
}

/// `consume_chat_stream`: the chunks folded into one completion-shaped answer.
async fn consume_chat_stream(
    mut stream: SseStream,
    label: &str,
    mut on_reasoning: Option<ReasoningSink>,
) -> Result<Value, CallError> {
    let mut content_parts: Vec<String> = Vec::new();
    let mut reasoning_parts: Vec<String> = Vec::new();
    let mut tools: Vec<ToolSlot> = Vec::new();
    let mut finish_reason: Option<Value> = None;
    let mut role = json!("assistant");
    let mut usage = Value::Null;
    let mut id = json!("stream");
    let mut model = json!("");
    let mut created = json!(0);
    let mut n_chunks = 0usize;
    while let Some(sse) = stream.next().await {
        let sse = sse?;
        if sse.data.starts_with("[DONE]") {
            break;
        }
        let chunk = sse.json()?;
        if let Some(err) = get_truthy(&chunk, "error") {
            let message = get(err, "message")
                .and_then(Value::as_str)
                .filter(|m| !m.is_empty())
                .unwrap_or("An error occurred during streaming");
            return Err(CallError::bare_api(Sdk::OpenAi, message, Some(err.clone())));
        }
        n_chunks += 1;
        if n_chunks == 1 {
            log::info!(target: TARGET, "consume_chat_stream[{label}]: first chunk");
        }
        if let Some(u) = get(&chunk, "usage").filter(|u| !u.is_null()) {
            usage = u.clone();
        }
        if let Some(v) = get_truthy(&chunk, "id") {
            id = v.clone();
        }
        if let Some(v) = get_truthy(&chunk, "model") {
            model = v.clone();
        }
        if let Some(v) = get_truthy(&chunk, "created") {
            created = v.clone();
        }
        let Some(choice) = get_truthy(&chunk, "choices")
            .and_then(Value::as_array)
            .and_then(|c| c.first())
        else {
            continue;
        };
        if let Some(f) = get_truthy(choice, "finish_reason") {
            finish_reason = Some(f.clone());
        }
        let Some(delta) = get(choice, "delta").filter(|d| !d.is_null()) else {
            continue;
        };
        if let Some(r) = get_truthy(delta, "role") {
            role = r.clone();
        }
        if let Some(c) = get_truthy(delta, "content") {
            content_parts.push(py_compat::to_str(c));
        }
        if let Some(rc) = get_truthy(delta, "reasoning_content") {
            reasoning_parts.push(py_compat::to_str(rc));
            emit_reasoning(&mut on_reasoning, reasoning_parts.concat()).await;
        }
        let calls = get_truthy(delta, "tool_calls")
            .and_then(Value::as_array)
            .cloned()
            .unwrap_or_default();
        for tc in calls {
            let idx = py_int(get(&tc, "index"));
            let pos = match tools.iter().position(|s| s.index == idx) {
                Some(p) => p,
                None => {
                    tools.push(ToolSlot {
                        index: idx,
                        id: None,
                        kind: json!("function"),
                        name: json!(""),
                        arguments: String::new(),
                    });
                    tools.len() - 1
                }
            };
            let slot = &mut tools[pos];
            if let Some(v) = get_truthy(&tc, "id") {
                slot.id = Some(v.clone());
            }
            if let Some(v) = get_truthy(&tc, "type") {
                slot.kind = v.clone();
            }
            if let Some(f) = get(&tc, "function").filter(|f| !f.is_null()) {
                if let Some(n) = get_truthy(f, "name") {
                    slot.name = n.clone();
                }
                if let Some(a) = get_truthy(f, "arguments") {
                    slot.arguments.push_str(&py_compat::to_str(a));
                }
            }
        }
    }
    let mut message = Map::new();
    message.insert("role".into(), role);
    message.insert(
        "content".into(),
        if content_parts.is_empty() {
            Value::Null
        } else {
            json!(content_parts.concat())
        },
    );
    if !tools.is_empty() {
        tools.sort_by_key(|s| s.index);
        let calls: Vec<Value> = tools
            .into_iter()
            .map(|s| {
                let id = s
                    .id
                    .filter(py_compat::truthy)
                    .unwrap_or_else(|| json!(format!("call_{}", s.index)));
                let kind = if py_compat::truthy(&s.kind) {
                    s.kind
                } else {
                    json!("function")
                };
                json!({"id": id, "type": kind, "function": {"name": s.name, "arguments": s.arguments}})
            })
            .collect();
        message.insert("tool_calls".into(), Value::Array(calls));
    }
    if !reasoning_parts.is_empty() {
        message.insert("reasoning_content".into(), json!(reasoning_parts.concat()));
    }
    log::info!(
        target: TARGET,
        "consume_chat_stream[{label}]: done finish={} chunks={n_chunks} usage={}",
        finish_reason.as_ref().map_or_else(|| "None".to_owned(), py_compat::to_str),
        if usage.is_null() { "none" } else { "yes" }
    );
    Ok(json!({
        "id": id, "object": "chat.completion", "created": created, "model": model,
        "choices": [{"index": 0, "message": Value::Object(message),
                     "finish_reason": finish_reason.unwrap_or_else(|| json!("stop"))}],
        "usage": usage,
    }))
}

fn attr<'a>(v: &'a Value, owner: &str, key: &str) -> Result<&'a Value, CallError> {
    match v {
        Value::Object(m) => m.get(key).ok_or_else(|| {
            CallError::other(
                "AttributeError",
                format!("'{owner}' object has no attribute '{key}'"),
            )
        }),
        other => Err(CallError::other(
            "AttributeError",
            format!("'{}' object has no attribute '{key}'", type_name(other)),
        )),
    }
}

/// `ChatCompletions.normalize`.
pub fn normalize(
    parsed: &Parsed,
    target: &RouteTarget,
    attempts: i64,
) -> Result<ModelRoundResult, CallError> {
    let response = match parsed {
        Parsed::Json(v) => v,
        Parsed::Text(_) => {
            return Err(CallError::other(
                "AttributeError",
                "'str' object has no attribute 'choices'",
            ));
        }
    };
    let choice = attr(response, "ChatCompletion", "choices")?
        .as_array()
        .and_then(|c| c.first())
        .ok_or_else(|| CallError::other("IndexError", "list index out of range"))?;
    let msg = attr(choice, "Choice", "message")?;
    let mut calls = Vec::new();
    for tc in get_truthy(msg, "tool_calls")
        .and_then(Value::as_array)
        .cloned()
        .unwrap_or_default()
    {
        let function = attr(&tc, "ChatCompletionMessageToolCall", "function")?;
        calls.push(ToolCallRequest {
            id: py_str(get(&tc, "id")),
            name: py_str(get(function, "name")),
            arguments: py_str(get(function, "arguments")),
        });
    }
    let reasoning = py_str(get(msg, "reasoning_content"));
    let usage = usage_from(response);
    let reasoning_tokens = get(response, "usage")
        .and_then(|u| get(u, "completion_tokens_details"))
        .and_then(|d| get(d, "reasoning_tokens"))
        .filter(|r| !r.is_null())
        .map_or(0, |r| py_int(Some(r)).max(0));
    Ok(ModelRoundResult {
        tool_calls: calls,
        assistant_text: py_str(get(msg, "content")),
        reasoning_text: reasoning,
        reasoning_tokens,
        finish_reason: py_str(get(choice, "finish_reason")),
        input_tokens: usage.input_tokens,
        cached_input_tokens: usage.cached_input_tokens,
        output_tokens: usage.output_tokens,
        provider: ProviderAttemptInfo {
            attempts,
            provider: target.provider.clone(),
            model: target.model.clone(),
        },
        ..Default::default()
    })
}
