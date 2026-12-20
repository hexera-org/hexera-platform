//! `protocols/responses.py`, `responses_request.py`, `responses_stream.py` and `responses_normalize.py`:
//! the OpenAI Responses wire format.

use std::collections::BTreeSet;
use std::sync::{Mutex, OnceLock};

use serde_json::{Map, Value, json};

use super::{Attempt, Ctx, ReasoningSink, Response, emit_reasoning, type_name};
use crate::contract::{
    ModelRoundResult, ProviderAttemptInfo, ToolCallRequest, Usage, get, get_truthy, is_effort_mark,
    py_int, py_str,
};
use crate::errors::{CallError, Kind, Sdk};
use crate::model_routing::RouteTarget;
use crate::sdk::{Parsed, SseStream, read_body};

const TARGET: &str = "meshpipeline.adapters.model_inference.protocols.responses_request";

fn key_error(key: &str) -> CallError {
    CallError::key_error(key)
}

fn index<'a>(v: &'a Value, key: &str) -> Result<&'a Value, CallError> {
    match v {
        Value::Object(m) => m.get(key).ok_or_else(|| key_error(key)),
        other => Err(CallError::other(
            "TypeError",
            format!(
                "{} indices must be integers or slices, not str",
                type_name(other)
            ),
        )),
    }
}

fn content_part(part: &Value) -> Result<Value, CallError> {
    let kind = get(part, "type");
    match kind.and_then(Value::as_str) {
        Some("text") => Ok(json!({"type": "input_text", "text": index(part, "text")?})),
        Some("image_url") => {
            let image = index(part, "image_url")?;
            let mut flat = Map::new();
            flat.insert("type".into(), json!("input_image"));
            flat.insert("image_url".into(), index(image, "url")?.clone());
            if let Some(d) = get_truthy(image, "detail") {
                flat.insert("detail".into(), d.clone());
            }
            Ok(Value::Object(flat))
        }
        _ => Err(CallError::other(
            "ValueError",
            format!(
                "responses_request: unhandled content part type {}",
                kind.map_or_else(|| "None".to_owned(), py_compat::repr)
            ),
        )),
    }
}

/// `to_input_items`: system turns become `instructions`; tool calls and results their own items.
pub fn to_input_items(conversation: &[Value]) -> Result<(String, Vec<Value>), CallError> {
    let mut system_parts: Vec<String> = Vec::new();
    let mut items = Vec::new();
    for turn in conversation {
        let role = get(turn, "role");
        if role.and_then(Value::as_str) == Some("system") {
            if !is_effort_mark(turn) {
                match index(turn, "content")? {
                    Value::String(s) => system_parts.push(s.clone()),
                    other => {
                        return Err(CallError::other(
                            "TypeError",
                            format!(
                                "sequence item {}: expected str instance, {} found",
                                system_parts.len(),
                                type_name(other)
                            ),
                        ));
                    }
                }
            }
            continue;
        }
        if role.and_then(Value::as_str) == Some("assistant")
            && get_truthy(turn, "tool_calls").is_some()
        {
            if let Some(c) = get_truthy(turn, "content") {
                items.push(json!({"role": "assistant", "content": c}));
            }
            for call in index(turn, "tool_calls")?
                .as_array()
                .cloned()
                .unwrap_or_default()
            {
                let f = index(&call, "function")?;
                items.push(json!({
                    "type": "function_call",
                    "call_id": index(&call, "id")?,
                    "name": index(f, "name")?,
                    "arguments": index(f, "arguments")?,
                }));
            }
            continue;
        }
        if role.and_then(Value::as_str) == Some("tool") {
            items.push(json!({
                "type": "function_call_output",
                "call_id": index(turn, "tool_call_id")?,
                "output": index(turn, "content")?,
            }));
            continue;
        }
        let content = match get(turn, "content") {
            Some(Value::Array(parts)) => Value::Array(
                parts
                    .iter()
                    .map(content_part)
                    .collect::<Result<Vec<_>, _>>()?,
            ),
            Some(v) => v.clone(),
            None => Value::Null,
        };
        items.push(json!({"role": role.cloned().unwrap_or(Value::Null), "content": content}));
    }
    Ok((system_parts.join("\n\n"), items))
}

/// `to_responses_tools`: chat's `{"type", "function": {...}}` flattened.
pub fn to_responses_tools(tools: &[Value]) -> Result<Vec<Value>, CallError> {
    let mut out = Vec::new();
    for tool in tools {
        let f = index(tool, "function")?;
        let mut m = Map::new();
        m.insert(
            "type".into(),
            get(tool, "type").cloned().unwrap_or(json!("function")),
        );
        if let Value::Object(fm) = f {
            for (k, v) in fm {
                m.insert(k.clone(), v.clone());
            }
        } else {
            return Err(CallError::other(
                "TypeError",
                format!("'{}' object is not a mapping", type_name(f)),
            ));
        }
        out.push(Value::Object(m));
    }
    Ok(out)
}

/// `to_responses_tool_choice`.
pub fn to_responses_tool_choice(choice: &Value) -> Value {
    if get(choice, "type").and_then(Value::as_str) == Some("function")
        && let Some(Value::Object(f)) = get(choice, "function")
    {
        let mut m = Map::new();
        m.insert("type".into(), json!("function"));
        for (k, v) in f {
            m.insert(k.clone(), v.clone());
        }
        return Value::Object(m);
    }
    choice.clone()
}

fn warned() -> &'static Mutex<BTreeSet<(String, String)>> {
    static W: OnceLock<Mutex<BTreeSet<(String, String)>>> = OnceLock::new();
    W.get_or_init(|| Mutex::new(BTreeSet::new()))
}

fn warn_dropped(target: &RouteTarget, a: &Attempt<'_>) {
    let s = a.spec;
    let fields: [(&str, Option<String>); 5] = [
        ("temperature", s.temperature.map(crate::py::str_float)),
        ("top_p", s.top_p.map(crate::py::str_float)),
        (
            "presence_penalty",
            s.presence_penalty.map(crate::py::str_float),
        ),
        ("min_p", s.min_p.map(crate::py::str_float)),
        ("top_k", s.top_k.map(|k| k.to_string())),
    ];
    for (field, value) in fields {
        let Some(value) = value else { continue };
        let key = (target.label(), field.to_owned());
        if warned()
            .lock()
            .unwrap_or_else(|p| p.into_inner())
            .insert(key)
        {
            log::warn!(
                target: TARGET,
                "responses request for {}: dropping {field}={value} - the Responses API rejects it \
                 (400); SamplingSpec keeps carrying it because other protocols still honour it",
                target.label()
            );
        }
    }
}

/// `build_request`: the JSON body for `responses.create`.
pub fn build_request(a: &Attempt<'_>) -> Result<Value, CallError> {
    let (instructions, items) = to_input_items(a.conversation)?;
    warn_dropped(a.target, a);
    let mut r = Map::new();
    r.insert("model".into(), json!(a.target.model));
    r.insert("input".into(), Value::Array(items));
    if !instructions.is_empty() {
        r.insert("instructions".into(), json!(instructions));
    }
    r.insert("max_output_tokens".into(), json!(a.spec.max_tokens));
    if a.spec.stream {
        r.insert("stream".into(), json!(true));
    }
    if !a.spec.thinking_off {
        r.insert("reasoning".into(), json!({"summary": "auto"}));
    }
    if !a.spec.cache_key.is_empty() {
        r.insert("prompt_cache_key".into(), json!(a.spec.cache_key));
    }
    if a.has_tools() {
        r.insert(
            "tools".into(),
            Value::Array(to_responses_tools(a.tools.unwrap_or_default())?),
        );
        r.insert(
            "tool_choice".into(),
            to_responses_tool_choice(a.tool_choice),
        );
        if let Some(p) = a.parallel_tool_calls {
            r.insert("parallel_tool_calls".into(), json!(p));
        }
    }
    Ok(Value::Object(r))
}

pub async fn invoke(ctx: &Ctx<'_>, a: Attempt<'_>) -> Result<(Response, Usage), CallError> {
    let request = build_request(&a)?;
    let endpoint = (ctx.endpoint)(a.target)?;
    let answer = endpoint
        .post(ctx.runtime, "responses", &request, &[])
        .await?;
    let parsed = if a.spec.stream {
        Parsed::Json(
            consume_responses_stream(SseStream::new(answer), a.label, a.on_reasoning).await?,
        )
    } else {
        read_body(answer).await?
    };
    let empty = match &parsed {
        Parsed::Json(v) => output_items(v).is_empty(),
        Parsed::Text(_) => true,
    };
    if empty {
        return Err(CallError::seam(
            Kind::EmptyResponse,
            format!("{}: no output items", a.label),
        ));
    }
    let usage = match &parsed {
        Parsed::Json(v) => usage_from(v),
        Parsed::Text(_) => Usage::default(),
    };
    Ok((Response::Responses(parsed), usage))
}

/// `str(pydantic object)` of a failure detail: `field=repr(value)` pairs.
fn detail_text(v: &Value) -> String {
    match v {
        Value::Object(m) => m
            .iter()
            .map(|(k, x)| format!("{k}={}", py_compat::repr(x)))
            .collect::<Vec<_>>()
            .join(" "),
        other => py_compat::to_str(other),
    }
}

/// `consume_responses_stream`: wait for the terminal event's assembled response.
async fn consume_responses_stream(
    mut stream: SseStream,
    label: &str,
    mut on_reasoning: Option<ReasoningSink>,
) -> Result<Value, CallError> {
    let mut reasoning_parts: Vec<String> = Vec::new();
    let mut terminal: Option<Value> = None;
    let mut terminal_event = String::new();
    let mut saw_failed = false;
    let mut failure_detail: Option<Value> = None;
    let mut n_events = 0usize;
    while let Some(sse) = stream.next().await {
        let sse = sse?;
        if sse.data.starts_with("[DONE]") {
            break;
        }
        let event = sse.json()?;
        if let Some(err) = get_truthy(&event, "error") {
            let message = get(err, "message")
                .and_then(Value::as_str)
                .filter(|m| !m.is_empty())
                .unwrap_or("An error occurred during streaming");
            return Err(CallError::bare_api(Sdk::OpenAi, message, Some(err.clone())));
        }
        n_events += 1;
        let kind = get(&event, "type").and_then(Value::as_str).unwrap_or("");
        match kind {
            "response.reasoning_summary_text.delta" => {
                reasoning_parts.push(py_str(get(&event, "delta")));
                emit_reasoning(&mut on_reasoning, reasoning_parts.concat()).await;
            }
            "response.completed" | "response.incomplete" => {
                terminal = Some(get(&event, "response").cloned().unwrap_or(Value::Null));
                terminal_event = kind.to_owned();
            }
            "response.failed" => {
                saw_failed = true;
                failure_detail = get(&event, "response")
                    .and_then(|r| get(r, "error"))
                    .filter(|e| !e.is_null())
                    .cloned();
            }
            _ => {}
        }
    }
    let terminal = terminal.filter(|t| !t.is_null());
    let Some(response) = terminal else {
        log::info!(
            target: "meshpipeline.adapters.model_inference.protocols.responses_stream",
            "consume_responses_stream[{label}]: no answer - failed={} events={n_events}",
            if saw_failed { "True" } else { "False" }
        );
        if saw_failed {
            return Err(CallError::seam(
                Kind::ProviderFailure,
                format!(
                    "responses stream [{label}] ended in response.failed after {n_events} events: {}",
                    failure_detail
                        .as_ref()
                        .map_or_else(|| "no error detail".to_owned(), detail_text)
                ),
            ));
        }
        return Err(CallError::seam(
            Kind::EmptyResponse,
            format!(
                "responses stream [{label}] ended without a terminal response event after {n_events} events"
            ),
        ));
    };
    log::info!(
        target: "meshpipeline.adapters.model_inference.protocols.responses_stream",
        "consume_responses_stream[{label}]: done via {terminal_event} events={n_events}"
    );
    Ok(response)
}

pub fn usage_from(response: &Value) -> Usage {
    let Some(raw) = get(response, "usage").filter(|u| !u.is_null()) else {
        return Usage::default();
    };
    let details = get_truthy(raw, "input_tokens_details");
    let ttl = details.and_then(|d| get_truthy(d, "cache_write_tokens_details"));
    Usage::new(
        py_int(get(raw, "input_tokens")),
        py_int(details.and_then(|d| get(d, "cached_tokens"))),
        py_int(get(raw, "output_tokens")),
        py_int(details.and_then(|d| get(d, "cache_write_tokens"))),
        py_int(ttl.and_then(|t| get(t, "ttl_30m_tokens"))),
    )
}

fn reasoning_tokens(response: &Value) -> i64 {
    let Some(raw) = get(response, "usage").filter(|u| !u.is_null()) else {
        return 0;
    };
    match get_truthy(raw, "output_tokens_details").and_then(|d| get(d, "reasoning_tokens")) {
        None | Some(Value::Null) => 0,
        v => py_int(v).max(0),
    }
}

/// `output_items(response)`.
pub fn output_items(response: &Value) -> Vec<Value> {
    get_truthy(response, "output")
        .and_then(Value::as_array)
        .cloned()
        .unwrap_or_default()
}

fn texts_of(item: &Value, list: &str, part_type: &str) -> String {
    get_truthy(item, list)
        .and_then(Value::as_array)
        .map(|parts| {
            parts
                .iter()
                .filter(|p| get(p, "type").and_then(Value::as_str) == Some(part_type))
                .map(|p| py_str(get(p, "text")))
                .collect::<String>()
        })
        .unwrap_or_default()
}

fn finish_reason(response: &Value, has_tool_calls: bool) -> String {
    let status = py_str(get(response, "status"));
    match status.as_str() {
        "incomplete" => {
            let reason = get_truthy(response, "incomplete_details")
                .map(|d| py_str(get(d, "reason")))
                .unwrap_or_default();
            match reason.as_str() {
                "max_output_tokens" => "length".to_owned(),
                "content_filter" => "content_filter".to_owned(),
                _ => "length".to_owned(),
            }
        }
        "completed" => if has_tool_calls { "tool_calls" } else { "stop" }.to_owned(),
        _ => status,
    }
}

/// `responses_normalize.normalize`.
pub fn normalize(parsed: &Parsed, target: &RouteTarget, attempts: i64) -> ModelRoundResult {
    let empty = Value::Null;
    let response = match parsed {
        Parsed::Json(v) => v,
        Parsed::Text(_) => &empty,
    };
    let mut assistant_text = String::new();
    let mut reasoning_text = String::new();
    let mut tool_calls = Vec::new();
    for item in output_items(response) {
        match get(&item, "type").and_then(Value::as_str) {
            Some("message") => assistant_text.push_str(&texts_of(&item, "content", "output_text")),
            Some("function_call") => tool_calls.push(ToolCallRequest {
                id: py_str(get(&item, "call_id")),
                name: py_str(get(&item, "name")),
                arguments: py_str(get(&item, "arguments")),
            }),
            Some("reasoning") => {
                reasoning_text.push_str(&texts_of(&item, "summary", "summary_text"))
            }
            _ => {}
        }
    }
    let usage = usage_from(response);
    let finish = finish_reason(response, !tool_calls.is_empty());
    ModelRoundResult {
        tool_calls,
        assistant_text,
        reasoning_text,
        reasoning_tokens: reasoning_tokens(response),
        finish_reason: finish,
        input_tokens: usage.input_tokens,
        cached_input_tokens: usage.cached_input_tokens,
        output_tokens: usage.output_tokens,
        cache_write_tokens: usage.cache_write_tokens,
        cache_write_30m_tokens: usage.cache_write_30m_tokens,
        provider: ProviderAttemptInfo {
            attempts,
            provider: target.provider.clone(),
            model: target.model.clone(),
        },
        ..Default::default()
    }
}
