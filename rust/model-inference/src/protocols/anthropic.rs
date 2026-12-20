//! `protocols/anthropic.py`, `anthropic_request.py` and `anthropic_normalize.py`: the Anthropic
//! Messages API, always streamed (`client.beta.messages.stream`), the message assembled as the SDK's
//! stream helper assembles it.

use std::collections::BTreeSet;
use std::sync::{Mutex, OnceLock};

use serde_json::{Map, Value, json};

use super::{Attempt, Ctx, ReasoningSink, Response, emit_reasoning, type_name};
use crate::call_kwargs::SamplingSpec;
use crate::contract::{
    EFFORT_MARK, ModelRoundResult, ProviderAttemptInfo, ToolCallRequest, Usage, get, get_truthy,
    is_effort_mark, py_int, py_str,
};
use crate::errors::{CallError, Kind, Sdk};
use crate::model_routing::RouteTarget;
use crate::partial_json::from_json_partial;
use crate::sdk::{SseStream, is_value_error};
use crate::settings::Providers;

pub const REPLAY_PROTOCOL: &str = "anthropic";
pub const FALLBACK_BETA: &str = "server-side-fallback-2026-07-01";
pub const BINDING_BETA: &str = "thinking-binding-controls-2026-08-01";
pub const PER_MESSAGE_EFFORT_BETA: &str = "mid-conversation-output-config-2026-07-01";
pub const PER_MESSAGE_EFFORT_MODELS: [&str; 8] = [
    "claude-fable-5-2",
    "claude-mythos-5-2",
    "claude-fable-5-1",
    "claude-mythos-5-1",
    "claude-opus-5-5",
    "claude-opus-5",
    "claude-sonnet-5-5",
    "claude-haiku-5-5",
];
pub const EFFORT_LEVELS: [&str; 5] = ["low", "medium", "high", "xhigh", "max"];
pub const MAX_OUTPUT_TOKENS: i64 = 128_000;
const STRICT_UNSUPPORTED: [&str; 28] = [
    "minimum",
    "maximum",
    "exclusiveMinimum",
    "exclusiveMaximum",
    "multipleOf",
    "minLength",
    "maxLength",
    "pattern",
    "minItems",
    "maxItems",
    "uniqueItems",
    "contains",
    "minContains",
    "maxContains",
    "minProperties",
    "maxProperties",
    "patternProperties",
    "propertyNames",
    "dependentRequired",
    "dependentSchemas",
    "if",
    "then",
    "else",
    "not",
    "unevaluatedProperties",
    "unevaluatedItems",
    "prefixItems",
    "oneOf",
];
const IMAGE_TYPES: [&str; 4] = ["image/png", "image/jpeg", "image/gif", "image/webp"];
/// `INVALID_ARGS_PREFIX`: a tool input that must not be run (not JSON on purpose).
pub const INVALID_ARGS_PREFIX: &str = "<unusable tool input";

const TARGET: &str = "meshpipeline.adapters.model_inference.protocols.anthropic_request";

fn warned() -> &'static Mutex<BTreeSet<(String, String)>> {
    static W: OnceLock<Mutex<BTreeSet<(String, String)>>> = OnceLock::new();
    W.get_or_init(|| Mutex::new(BTreeSet::new()))
}

fn warn_dropped(target: &RouteTarget, field: &str) {
    if warned()
        .lock()
        .unwrap_or_else(|p| p.into_inner())
        .insert((target.label(), field.to_owned()))
    {
        log::warn!(
            target: TARGET,
            "anthropic route {}: dropping {field} - Claude does not accept sampler settings; this \
             role's depth is its *_EFFORT setting instead",
            target.label()
        );
    }
}

/// `effort_for(spec)`.
pub fn effort_for(spec: &SamplingSpec) -> String {
    if !spec.effort.is_empty() {
        return spec.effort.clone();
    }
    if spec.thinking_off { "low" } else { "medium" }.to_owned()
}

/// `max_tokens_for(spec)`.
pub fn max_tokens_for(spec: &SamplingSpec, p: &Providers) -> i64 {
    if spec.hard_max_tokens {
        return spec.max_tokens;
    }
    MAX_OUTPUT_TOKENS.min(spec.max_tokens + p.anthropic_thinking_headroom_tokens.max(0))
}

/// `thinking_config(spec)`.
pub fn thinking_config(spec: &SamplingSpec, p: &Providers) -> Value {
    let display = if spec.thinking_display.is_empty() {
        p.anthropic_thinking_display.clone()
    } else {
        spec.thinking_display.clone()
    };
    json!({"type": "adaptive", "display": display,
           "block_binding": {"prefix_mismatch_behavior": "drop_block"}})
}

fn value_error(msg: String) -> CallError {
    CallError::other("ValueError", msg)
}

/// `^data:(?P<mime>[\w.+-]+/[\w.+-]+)?(?P<b64>;base64)?,(?P<data>.*)$` (DOTALL).
fn data_url(url: &str) -> Option<(Option<String>, bool, String)> {
    static RE: OnceLock<regex::Regex> = OnceLock::new();
    let re = RE.get_or_init(|| {
        regex::Regex::new(r"(?s)^data:(?P<mime>[\w.+-]+/[\w.+-]+)?(?P<b64>;base64)?,(?P<data>.*)$")
            .unwrap_or_else(|_| unreachable!())
    });
    let c = re.captures(url)?;
    Some((
        c.name("mime").map(|m| m.as_str().to_owned()),
        c.name("b64").is_some(),
        c.name("data")
            .map(|m| m.as_str().to_owned())
            .unwrap_or_default(),
    ))
}

fn b64(bytes: &[u8]) -> String {
    const T: &[u8; 64] = b"ABCDEFGHIJKLMNOPQRSTUVWXYZabcdefghijklmnopqrstuvwxyz0123456789+/";
    let mut out = String::new();
    for chunk in bytes.chunks(3) {
        let n = (u32::from(chunk[0]) << 16)
            | (u32::from(*chunk.get(1).unwrap_or(&0)) << 8)
            | u32::from(*chunk.get(2).unwrap_or(&0));
        out.push(T[(n >> 18) as usize & 63] as char);
        out.push(T[(n >> 12) as usize & 63] as char);
        out.push(if chunk.len() > 1 {
            T[(n >> 6) as usize & 63] as char
        } else {
            '='
        });
        out.push(if chunk.len() > 2 {
            T[n as usize & 63] as char
        } else {
            '='
        });
    }
    out
}

fn unquote_to_bytes(s: &str) -> Vec<u8> {
    let b = s.as_bytes();
    let mut out = Vec::new();
    let mut i = 0;
    while i < b.len() {
        if b[i] == b'%'
            && i + 2 < b.len()
            && let (Some(h), Some(l)) = (
                b.get(i + 1).and_then(|c| (*c as char).to_digit(16)),
                b.get(i + 2).and_then(|c| (*c as char).to_digit(16)),
            )
        {
            out.push((h * 16 + l) as u8);
            i += 3;
            continue;
        }
        out.push(b[i]);
        i += 1;
    }
    out
}

fn image_block(part: &Value) -> Result<Option<Value>, CallError> {
    let image = get_truthy(part, "image_url").cloned().unwrap_or(json!({}));
    let url = match &image {
        Value::Object(m) => m.get("url").cloned().unwrap_or(Value::Null),
        other => other.clone(),
    };
    let Some(url) = url.as_str().filter(|u| !u.is_empty()).map(str::to_owned) else {
        return Ok(None);
    };
    if let Some((mime, is_b64, data)) = data_url(&url) {
        let mut mime = mime.unwrap_or_default().to_lowercase();
        let data = if is_b64 {
            data
        } else {
            b64(&unquote_to_bytes(&data))
        };
        if mime == "image/jpg" {
            mime = "image/jpeg".to_owned();
        }
        if !IMAGE_TYPES.contains(&mime.as_str()) {
            return Err(value_error(format!(
                "anthropic: image media type {} is not one of ('image/png', 'image/jpeg', \
                 'image/gif', 'image/webp')",
                py_compat::repr_str(if mime.is_empty() { "(none)" } else { &mime })
            )));
        }
        return Ok(Some(
            json!({"type": "image", "source": {"type": "base64", "media_type": mime, "data": data}}),
        ));
    }
    if url.starts_with("http://") || url.starts_with("https://") {
        return Ok(Some(
            json!({"type": "image", "source": {"type": "url", "url": url}}),
        ));
    }
    Err(value_error(format!(
        "anthropic: unsupported image URL scheme in {}",
        py_compat::repr_str(&py_compat::head(&url, 40))
    )))
}

/// `_content_blocks(content)`: empty text dropped.
fn content_blocks(content: Option<&Value>) -> Result<Vec<Value>, CallError> {
    match content {
        None | Some(Value::Null) => Ok(vec![]),
        Some(Value::String(s)) => Ok(if s.is_empty() {
            vec![]
        } else {
            vec![json!({"type": "text", "text": s})]
        }),
        Some(Value::Array(parts)) => {
            let mut blocks = Vec::new();
            for part in parts {
                if let Value::String(s) = part {
                    if !s.is_empty() {
                        blocks.push(json!({"type": "text", "text": s}));
                    }
                    continue;
                }
                let kind = get(part, "type");
                match kind.and_then(Value::as_str) {
                    Some("text") => {
                        if let Some(t) = get_truthy(part, "text") {
                            blocks.push(json!({"type": "text", "text": t}));
                        }
                    }
                    Some("image_url") => {
                        if let Some(b) = image_block(part)? {
                            blocks.push(b);
                        }
                    }
                    Some("image") if get(part, "source").is_some_and(Value::is_object) => {
                        blocks.push(part.clone());
                    }
                    _ => {
                        return Err(value_error(format!(
                            "anthropic: unsupported content part type {}",
                            kind.map_or_else(|| "None".to_owned(), py_compat::repr)
                        )));
                    }
                }
            }
            Ok(blocks)
        }
        Some(other) => Err(CallError::other(
            "TypeError",
            format!("'{}' object is not iterable", type_name(other)),
        )),
    }
}

fn text_of(content: Option<&Value>) -> Result<String, CallError> {
    Ok(content_blocks(content)?
        .iter()
        .filter(|b| get(b, "type").and_then(Value::as_str) == Some("text"))
        .map(|b| py_str(get(b, "text")))
        .collect::<Vec<_>>()
        .join("\n\n"))
}

fn tool_use_input(arguments: Option<&Value>) -> Value {
    match arguments {
        Some(v @ Value::Object(_)) => v.clone(),
        Some(Value::String(s)) if !s.is_empty() => match serde_json::from_str::<Value>(s) {
            Ok(v @ Value::Object(_)) => v,
            _ => json!({}),
        },
        _ => json!({}),
    }
}

fn assistant_blocks(msg: &Value) -> Result<(Vec<Value>, String), CallError> {
    if let Some(replay) = get(msg, "provider_replay").filter(|r| r.is_object())
        && get(replay, "protocol").and_then(Value::as_str) == Some(REPLAY_PROTOCOL)
    {
        let blocks = get_truthy(replay, "content")
            .and_then(Value::as_array)
            .cloned()
            .unwrap_or_default();
        return Ok((blocks, py_str(get(replay, "steer"))));
    }
    let mut blocks = content_blocks(get(msg, "content"))?;
    for call in get_truthy(msg, "tool_calls")
        .and_then(Value::as_array)
        .cloned()
        .unwrap_or_default()
    {
        let f = get_truthy(&call, "function").cloned().unwrap_or(json!({}));
        blocks.push(json!({
            "type": "tool_use",
            "id": get_truthy(&call, "id").cloned().unwrap_or(json!("")),
            "name": get_truthy(&f, "name").cloned().unwrap_or(json!("")),
            "input": tool_use_input(get(&f, "arguments")),
        }));
    }
    Ok((blocks, String::new()))
}

fn tool_result_block(msg: &Value) -> Result<Value, CallError> {
    let body = match get(msg, "content") {
        Some(Value::Array(_)) => {
            let blocks = content_blocks(get(msg, "content"))?;
            if blocks.is_empty() {
                json!("")
            } else {
                Value::Array(blocks)
            }
        }
        None | Some(Value::Null) => json!(""),
        Some(v) => json!(py_compat::to_str(v)),
    };
    Ok(json!({"type": "tool_result",
              "tool_use_id": get_truthy(msg, "tool_call_id").cloned().unwrap_or(json!("")),
              "content": body}))
}

fn append(out: &mut Vec<Value>, role: &str, blocks: Vec<Value>) {
    if let Some(last) = out.last_mut()
        && get(last, "role").and_then(Value::as_str) == Some(role)
        && (role == "user" || role == "assistant")
        && let Some(Value::Array(c)) = last.get_mut("content")
    {
        c.extend(blocks);
        return;
    }
    out.push(json!({"role": role, "content": blocks}));
}

fn add_steer(out: &mut Vec<Value>, steer: &str) {
    if steer.is_empty() {
        return;
    }
    let block = json!({"type": "text", "text": steer});
    if let Some(last) = out.last_mut()
        && get(last, "role").and_then(Value::as_str) == Some("user")
        && let Some(Value::Array(c)) = last.get_mut("content")
    {
        c.push(block);
        return;
    }
    out.push(json!({"role": "user", "content": [block]}));
}

/// `takes_per_message_effort(model)`.
pub fn takes_per_message_effort(model: &str) -> bool {
    let m = model.to_lowercase();
    PER_MESSAGE_EFFORT_MODELS.iter().any(|k| {
        m == *k
            || m.ends_with(&format!("/{k}"))
            || m.ends_with(&format!(".{k}"))
            || m.starts_with(&format!("{k}@"))
            || m.starts_with(&format!("{k}-v"))
    })
}

/// `build_messages(conversation, per_message_effort)`: (system blocks, messages).
pub fn build_messages(
    conversation: &[Value],
    per_message_effort: bool,
) -> Result<(Vec<Value>, Vec<Value>), CallError> {
    let mut system = Vec::new();
    let mut out: Vec<Value> = Vec::new();
    for msg in conversation {
        let role = get(msg, "role").filter(|r| !r.is_null());
        let Some(role) = role else {
            let mut keys: Vec<String> = msg
                .as_object()
                .map(|m| m.keys().cloned().collect())
                .unwrap_or_default();
            keys.sort();
            let quoted: Vec<String> = keys.iter().map(|k| py_compat::repr_str(k)).collect();
            return Err(value_error(format!(
                "a conversation turn has no role: [{}]",
                quoted.join(", ")
            )));
        };
        if is_effort_mark(msg) {
            let level = py_compat::to_str(&msg[EFFORT_MARK]);
            if per_message_effort && !out.is_empty() && EFFORT_LEVELS.contains(&level.as_str()) {
                out.push(
                    json!({"role": "system", "content": [], "output_config": {"effort": level}}),
                );
            }
            continue;
        }
        match role.as_str() {
            Some("system") => {
                let text = text_of(get(msg, "content"))?;
                if text.is_empty() {
                    continue;
                }
                if out.is_empty() {
                    system.push(json!({"type": "text", "text": text}));
                } else {
                    out.push(
                        json!({"role": "system", "content": [{"type": "text", "text": text}]}),
                    );
                }
            }
            Some("user") => {
                let blocks = content_blocks(get(msg, "content"))?;
                if !blocks.is_empty() {
                    append(&mut out, "user", blocks);
                }
            }
            Some("tool") => {
                let block = tool_result_block(msg)?;
                append(&mut out, "user", vec![block]);
            }
            Some("assistant") => {
                let (blocks, steer) = assistant_blocks(msg)?;
                add_steer(&mut out, &steer);
                if !blocks.is_empty() {
                    append(&mut out, "assistant", blocks);
                }
            }
            _ => {
                return Err(value_error(format!(
                    "anthropic: unsupported conversation role {}",
                    py_compat::repr(role)
                )));
            }
        }
    }
    Ok((system, out))
}

/// `strict_compatible(schema)`.
pub fn strict_compatible(schema: &Value) -> bool {
    fn walk(node: &Value, depth: usize) -> bool {
        if depth > 32 {
            return false;
        }
        if let Value::Array(items) = node {
            return items.iter().all(|n| walk(n, depth + 1));
        }
        let Value::Object(m) = node else {
            return true;
        };
        if m.keys().any(|k| STRICT_UNSUPPORTED.contains(&k.as_str())) {
            return false;
        }
        let kind = m.get("type");
        let is_object = kind.and_then(Value::as_str) == Some("object")
            || kind
                .and_then(Value::as_array)
                .is_some_and(|a| a.iter().any(|x| x.as_str() == Some("object")))
            || m.contains_key("properties");
        let closed = |v: Option<&Value>| v == Some(&Value::Bool(false));
        if is_object && !closed(m.get("additionalProperties")) {
            return false;
        }
        if m.contains_key("additionalProperties") && !closed(m.get("additionalProperties")) {
            return false;
        }
        for key in ["properties", "$defs", "definitions"] {
            if let Some(Value::Object(sub)) = m.get(key)
                && !sub.values().all(|v| walk(v, depth + 1))
            {
                return false;
            }
        }
        for key in ["items", "anyOf", "allOf"] {
            if let Some(v) = m.get(key)
                && !walk(v, depth + 1)
            {
                return false;
            }
        }
        true
    }
    schema.is_object() && walk(schema, 0)
}

/// `build_tools(tools, stream)`.
pub fn build_tools(tools: Option<&[Value]>, stream: bool) -> Vec<Value> {
    let mut out = Vec::new();
    for tool in tools.unwrap_or_default() {
        let f = get_truthy(tool, "function").cloned().unwrap_or(json!({}));
        let schema = get_truthy(&f, "parameters")
            .cloned()
            .unwrap_or(json!({"type": "object", "properties": {}}));
        let mut entry = Map::new();
        entry.insert(
            "name".into(),
            get_truthy(&f, "name").cloned().unwrap_or(json!("")),
        );
        entry.insert("input_schema".into(), schema.clone());
        if let Some(d) = get_truthy(&f, "description") {
            entry.insert("description".into(), d.clone());
        }
        if strict_compatible(&schema) {
            entry.insert("strict".into(), json!(true));
        } else if stream {
            entry.insert("eager_input_streaming".into(), json!(true));
        }
        out.push(Value::Object(entry));
    }
    out
}

/// `forced_tool(tool_choice, tools)`: the forced tool, "*" for any, None for the model's choice.
pub fn forced_tool(tool_choice: &Value, has_tools: bool) -> Option<String> {
    if !has_tools {
        return None;
    }
    if tool_choice.as_str() == Some("required") {
        return Some("*".to_owned());
    }
    if tool_choice.is_object() {
        let name = get_truthy(tool_choice, "function")
            .and_then(|f| get_truthy(f, "name"))
            .or_else(|| get_truthy(tool_choice, "name"))
            .map(py_compat::to_str)
            .unwrap_or_default();
        return Some(if name.is_empty() {
            "*".to_owned()
        } else {
            name
        });
    }
    None
}

pub fn steer_text(forced: &str) -> String {
    if forced == "*" {
        "Respond by calling one of the provided tools now.".to_owned()
    } else {
        format!("Respond by calling the `{forced}` tool now.")
    }
}

fn tool_choice(choice: &Value, has_tools: bool, parallel: Option<bool>) -> Option<Value> {
    if !has_tools {
        return None;
    }
    if choice.as_str() == Some("none") {
        return Some(json!({"type": "none"}));
    }
    let mut c = Map::new();
    c.insert("type".into(), json!("auto"));
    if parallel == Some(false) {
        c.insert("disable_parallel_tool_use".into(), json!(true));
    }
    Some(Value::Object(c))
}

fn cache_control(spec: &SamplingSpec) -> Value {
    if spec.cache_ttl.is_empty() {
        json!({"type": "ephemeral"})
    } else {
        json!({"type": "ephemeral", "ttl": spec.cache_ttl})
    }
}

/// The stream kwargs (with `betas` as a list), the forced tool, the steer sent.
pub type BuiltRequest = (Map<String, Value>, Option<String>, String);

/// `build_request`: (the stream kwargs, with `betas` as a list; the forced tool; the steer sent).
pub fn build_request(a: &Attempt<'_>, p: &Providers) -> Result<BuiltRequest, CallError> {
    let s = a.spec;
    for (field, set) in [
        ("temperature", s.temperature.is_some()),
        ("top_p", s.top_p.is_some()),
        ("top_k", s.top_k.is_some()),
        ("min_p", s.min_p.is_some()),
        ("presence_penalty", s.presence_penalty.is_some()),
    ] {
        if set {
            warn_dropped(a.target, field);
        }
    }
    let marks: Vec<String> = a
        .conversation
        .iter()
        .filter(|m| is_effort_mark(m))
        .map(|m| py_compat::to_str(&m[EFFORT_MARK]))
        .filter(|l| EFFORT_LEVELS.contains(&l.as_str()))
        .collect();
    let per_message = !marks.is_empty() && takes_per_message_effort(&a.target.model);
    let (mut system, mut messages) = build_messages(a.conversation, per_message)?;
    let has_tools = a.has_tools();
    let forced = forced_tool(a.tool_choice, has_tools);
    let mut steer = forced.as_deref().map(steer_text).unwrap_or_default();
    let tail_last_role = messages
        .iter()
        .rev()
        .find(|m| {
            !(get(m, "role").and_then(Value::as_str) == Some("system")
                && get_truthy(m, "output_config").is_some()
                && get_truthy(m, "content").is_none())
        })
        .and_then(|m| get(m, "role").and_then(Value::as_str).map(str::to_owned));
    if steer.is_empty() && tail_last_role.as_deref() != Some("user") {
        steer = "Continue.".to_owned();
    }
    add_steer(&mut messages, &steer);

    let mut request = Map::new();
    request.insert("model".into(), json!(a.target.model));
    request.insert("max_tokens".into(), json!(max_tokens_for(s, p)));
    request.insert("messages".into(), Value::Array(messages));
    request.insert("thinking".into(), thinking_config(s, p));
    request.insert("output_config".into(), json!({"effort": effort_for(s)}));
    request.insert("cache_control".into(), cache_control(s));
    let mut betas = vec![BINDING_BETA.to_owned()];
    if let Some(last) = system.last_mut()
        && let Value::Object(m) = last
    {
        m.insert("cache_control".into(), cache_control(s));
    }
    if !system.is_empty() {
        request.insert("system".into(), Value::Array(system));
    }
    let claude_tools = build_tools(a.tools, s.stream);
    if !claude_tools.is_empty() {
        request.insert("tools".into(), Value::Array(claude_tools));
    }
    if let Some(c) = tool_choice(a.tool_choice, has_tools, a.parallel_tool_calls) {
        request.insert("tool_choice".into(), c);
    }
    if per_message {
        request.insert("output_config".into(), json!({"effort": marks[0]}));
        betas.push(PER_MESSAGE_EFFORT_BETA.to_owned());
    }
    if p.anthropic_fallbacks == "default" {
        request.insert("fallbacks".into(), json!("default"));
        betas.push(FALLBACK_BETA.to_owned());
    }
    request.insert("betas".into(), json!(betas));
    Ok((request, forced, steer))
}

/// What one attempt hands routing.
#[derive(Clone, Debug)]
pub struct AnthropicReply {
    pub message: Value,
    pub steer: String,
    pub ttft_s: Option<f64>,
    pub reasoning_text: String,
    pub unusable_tool_ids: Vec<(String, String)>,
}

pub async fn invoke(ctx: &Ctx<'_>, a: Attempt<'_>) -> Result<(Response, Usage), CallError> {
    let p = &ctx.settings.providers;
    let (mut request, forced, steer) = build_request(&a, p)?;
    let endpoint = (ctx.endpoint)(a.target)?;
    let betas: Vec<String> = request
        .remove("betas")
        .and_then(|b| b.as_array().cloned())
        .unwrap_or_default()
        .iter()
        .map(py_compat::to_str)
        .collect();
    request.insert("stream".into(), json!(true));
    let mut extra = vec![
        ("x-stainless-helper-method".to_owned(), "stream".to_owned()),
        (
            "x-stainless-stream-helper".to_owned(),
            "beta.messages".to_owned(),
        ),
    ];
    if !betas.is_empty() {
        extra.push(("anthropic-beta".to_owned(), betas.join(",")));
    }
    let consumed = async {
        let answer = endpoint
            .post(ctx.runtime, "v1/messages", &Value::Object(request), &extra)
            .await?;
        // `consume_anthropic_stream` starts its clock once the stream is open (the response's
        // headers are in), so ttft_s holds no connect or header wait
        let t0 = std::time::Instant::now();
        consume_stream(SseStream::new(answer), a.label, a.on_reasoning.clone(), t0).await
    }
    .await;
    let mut reply = match consumed {
        Ok(r) => r,
        Err(e) if is_value_error(&e) => {
            return Err(CallError::seam(
                Kind::EmptyResponse,
                format!(
                    "{}: unparseable tool input from the model ({})",
                    a.label, e.text
                ),
            ));
        }
        Err(e) => return Err(e),
    };
    reply.steer = steer;
    check_reply(&reply, forced.as_deref(), a.label)?;
    reply.unusable_tool_ids = unusable_tool_inputs(&reply.message, a.tools);
    if !reply.unusable_tool_ids.is_empty() {
        log::warn!(
            target: "meshpipeline.adapters.model_inference.protocols.anthropic",
            "{}: {} tool call(s) will not be run",
            a.label,
            reply.unusable_tool_ids.len()
        );
    }
    let mut usage = usage_from(&reply.message);
    usage.ttft_s = reply.ttft_s;
    Ok((Response::Anthropic(Box::new(reply)), usage))
}

/// `model_dump(exclude_none=True)` of a received block: nulls dropped, recursively.
fn drop_nulls(v: &Value) -> Value {
    match v {
        Value::Object(m) => Value::Object(
            m.iter()
                .filter(|(_, x)| !x.is_null())
                .map(|(k, x)| (k.clone(), drop_nulls(x)))
                .collect(),
        ),
        Value::Array(a) => Value::Array(a.iter().map(drop_nulls).collect()),
        other => other.clone(),
    }
}

/// The SDK stream helper: drain the events (reasoning sink, liveness), fold them into the message
/// (`accumulate_event`), and take that message.
async fn consume_stream(
    mut stream: SseStream,
    label: &str,
    mut on_reasoning: Option<ReasoningSink>,
    t0: std::time::Instant,
) -> Result<AnthropicReply, CallError> {
    let mut snapshot: Option<Value> = None;
    let mut json_bufs: Vec<(i64, Vec<u8>)> = Vec::new();
    let mut reasoning: Vec<String> = Vec::new();
    let mut t_first: Option<f64> = None;
    let mut n_events = 0usize;
    while let Some(sse) = stream.next().await {
        let sse = sse?;
        match sse.event.as_deref() {
            Some("ping") | None => continue,
            Some("error") => {
                let (body, msg) = match sse.json() {
                    Ok(v) => {
                        let m = py_compat::repr(&v);
                        (Some(v), m)
                    }
                    Err(_) => (
                        Some(Value::String(sse.data.clone())),
                        if sse.data.is_empty() {
                            "Error code: 200".to_owned()
                        } else {
                            sse.data.clone()
                        },
                    ),
                };
                return Err(CallError::status_error(
                    Sdk::Anthropic,
                    200,
                    msg,
                    body,
                    vec![],
                ));
            }
            _ => {}
        }
        if sse.data.is_empty() {
            continue;
        }
        let event = sse.json()?;
        n_events += 1;
        let kind = get(&event, "type")
            .and_then(Value::as_str)
            .unwrap_or("")
            .to_owned();
        let Some(snap) = snapshot.as_mut() else {
            if kind == "message_start" {
                snapshot = Some(get(&event, "message").cloned().unwrap_or(json!({})));
            }
            continue;
        };
        let mut fired_thinking: Option<String> = None;
        let mut content_event = kind == "content_block_delta";
        match kind.as_str() {
            "content_block_start" => {
                let block = get(&event, "content_block").cloned().unwrap_or(json!({}));
                if get(&block, "type").and_then(Value::as_str) == Some("fallback")
                    && let Some(m) = get(&block, "to").and_then(|t| get(t, "model"))
                {
                    snap["model"] = m.clone();
                }
                content_array(snap).push(block);
            }
            "content_block_delta" => {
                let idx = py_int(get(&event, "index"));
                let delta = get(&event, "delta").cloned().unwrap_or(json!({}));
                let content = content_array(snap);
                let block = usize::try_from(idx)
                    .ok()
                    .and_then(|i| content.get_mut(i))
                    .ok_or_else(|| CallError::other("IndexError", "list index out of range"))?;
                let btype = get(block, "type")
                    .and_then(Value::as_str)
                    .unwrap_or("")
                    .to_owned();
                match get(&delta, "type").and_then(Value::as_str) {
                    Some("text_delta") if btype == "text" => {
                        let add = py_str(get(&delta, "text"));
                        let cur = py_str(get(block, "text"));
                        block["text"] = json!(cur + &add);
                    }
                    Some("input_json_delta")
                        if matches!(
                            btype.as_str(),
                            "tool_use" | "server_tool_use" | "mcp_tool_use"
                        ) =>
                    {
                        let part = py_str(get(&delta, "partial_json"));
                        let pos = match json_bufs.iter().position(|(i, _)| *i == idx) {
                            Some(p) => p,
                            None => {
                                json_bufs.push((idx, Vec::new()));
                                json_bufs.len() - 1
                            }
                        };
                        json_bufs[pos].1.extend_from_slice(part.as_bytes());
                        let buf = json_bufs[pos].1.clone();
                        if !buf.is_empty() {
                            match from_json_partial(&buf) {
                                Ok(v) => block["input"] = v,
                                Err(e) => {
                                    return Err(CallError::other(
                                        "ValueError",
                                        format!(
                                            "Unable to parse tool parameter JSON from model. Please \
                                             retry your request or adjust your prompt. Error: {e}. \
                                             JSON: {}",
                                            String::from_utf8_lossy(&buf)
                                        ),
                                    ));
                                }
                            }
                        }
                    }
                    Some("thinking_delta") if btype == "thinking" => {
                        let add = py_str(get(&delta, "thinking"));
                        let cur = py_str(get(block, "thinking"));
                        block["thinking"] = json!(cur + &add);
                        fired_thinking = Some(add);
                    }
                    Some("signature_delta") if btype == "thinking" => {
                        block["signature"] =
                            get(&delta, "signature").cloned().unwrap_or(Value::Null);
                    }
                    Some("citations_delta") if btype == "text" => {
                        let c = get(&delta, "citation").cloned().unwrap_or(Value::Null);
                        match block.get_mut("citations") {
                            Some(Value::Array(a)) if !a.is_empty() => a.push(c),
                            _ => block["citations"] = json!([c]),
                        }
                    }
                    Some("compaction_delta") if btype == "compaction" => {
                        block["content"] = get(&delta, "content").cloned().unwrap_or(Value::Null);
                        block["encrypted_content"] = get(&delta, "encrypted_content")
                            .cloned()
                            .unwrap_or(Value::Null);
                    }
                    _ => {}
                }
                content_event = true;
            }
            "message_delta" => {
                let delta = get(&event, "delta").cloned().unwrap_or(json!({}));
                for key in ["stop_reason", "stop_sequence", "stop_details"] {
                    snap[key] = get(&delta, key).cloned().unwrap_or(Value::Null);
                }
                if let Some(c) = get(&delta, "container").filter(|c| !c.is_null()) {
                    snap["container"] = c.clone();
                }
                let u = get(&event, "usage").cloned().unwrap_or(json!({}));
                if !snap.get("usage").is_some_and(Value::is_object) {
                    snap["usage"] = json!({});
                }
                snap["usage"]["output_tokens"] =
                    get(&u, "output_tokens").cloned().unwrap_or(Value::Null);
                if let Some(c) = get(&event, "context_management").filter(|c| !c.is_null()) {
                    snap["context_management"] = c.clone();
                }
                if let Some(c) = get(&event, "input_transformations").filter(|c| !c.is_null()) {
                    snap["input_transformations"] = c.clone();
                }
                for key in [
                    "input_tokens",
                    "cache_creation_input_tokens",
                    "cache_read_input_tokens",
                    "server_tool_use",
                    "output_tokens_details",
                    "iterations",
                    "fallback_credit",
                ] {
                    if let Some(v) = get(&u, key).filter(|v| !v.is_null()) {
                        snap["usage"][key] = v.clone();
                    }
                }
            }
            _ => {}
        }
        if t_first.is_none() && (content_event || fired_thinking.is_some()) {
            t_first = Some(t0.elapsed().as_secs_f64());
        }
        if let Some(delta) = fired_thinking
            && !delta.is_empty()
        {
            reasoning.push(delta);
            emit_reasoning(&mut on_reasoning, reasoning.concat()).await;
        }
    }
    let Some(message) = snapshot else {
        return Err(CallError::other("AssertionError", ""));
    };
    log::info!(
        target: "meshpipeline.adapters.model_inference.protocols.anthropic",
        "consume_anthropic_stream[{label}]: done stop={} events={n_events}",
        get(&message, "stop_reason").map_or_else(|| "None".to_owned(), py_compat::to_str)
    );
    Ok(AnthropicReply {
        message,
        steer: String::new(),
        ttft_s: t_first,
        reasoning_text: reasoning.concat(),
        unusable_tool_ids: Vec::new(),
    })
}

fn content_array(snap: &mut Value) -> &mut Vec<Value> {
    if !snap.get("content").is_some_and(Value::is_array) {
        snap["content"] = json!([]);
    }
    match snap.get_mut("content") {
        Some(Value::Array(a)) => a,
        _ => unreachable!(),
    }
}

// ------------------------------------------------------------------------------ reading -----

fn five_minute_writes(usage: &Value, total: i64) -> i64 {
    match get(usage, "cache_creation").filter(|d| !d.is_null()) {
        None => total,
        Some(d) => py_int(get(d, "ephemeral_5m_input_tokens")),
    }
}

/// `usage_from(message)`: input INCLUDING cache reads and writes; fallback iterations summed.
pub fn usage_from(message: &Value) -> Usage {
    let Some(raw) = get(message, "usage").filter(|u| !u.is_null()) else {
        return Usage::default();
    };
    let iterations = get_truthy(raw, "iterations").and_then(Value::as_array);
    let (fresh, cached, writes, writes_5m, out) = match iterations {
        Some(its) => {
            let (mut f, mut c, mut w, mut w5, mut o) = (0, 0, 0, 0, 0);
            for it in its {
                f += py_int(get(it, "input_tokens"));
                c += py_int(get(it, "cache_read_input_tokens"));
                let x = py_int(get(it, "cache_creation_input_tokens"));
                w += x;
                w5 += five_minute_writes(it, x);
                o += py_int(get(it, "output_tokens"));
            }
            (f, c, w, w5, o)
        }
        None => {
            let w = py_int(get(raw, "cache_creation_input_tokens"));
            (
                py_int(get(raw, "input_tokens")),
                py_int(get(raw, "cache_read_input_tokens")),
                w,
                five_minute_writes(raw, w),
                py_int(get(raw, "output_tokens")),
            )
        }
    };
    Usage::new(
        fresh + cached + writes,
        cached,
        out,
        writes,
        writes_5m.min(writes),
    )
}

pub fn served_by_fallback(message: &Value) -> bool {
    get(message, "usage")
        .and_then(|u| get_truthy(u, "iterations"))
        .and_then(Value::as_array)
        .is_some_and(|its| {
            its.iter()
                .any(|it| get(it, "type").and_then(Value::as_str) == Some("fallback_message"))
        })
}

fn blocks(message: &Value) -> Vec<Value> {
    get_truthy(message, "content")
        .and_then(Value::as_array)
        .cloned()
        .unwrap_or_default()
}

fn btype(b: &Value) -> Option<&str> {
    get(b, "type").and_then(Value::as_str)
}

fn after_last_fallback(bs: &[Value]) -> Vec<Value> {
    let last = bs.iter().rposition(|b| btype(b) == Some("fallback"));
    match last {
        Some(i) => bs[i + 1..].to_vec(),
        None => bs.to_vec(),
    }
}

/// `replay_content(message)`: the blocks as received, the declined model's thinking and tool calls
/// before the last fallback block left out.
pub fn replay_content(message: &Value) -> Vec<Value> {
    let bs: Vec<Value> = blocks(message).iter().map(drop_nulls).collect();
    let Some(last) = bs.iter().rposition(|b| btype(b) == Some("fallback")) else {
        return bs;
    };
    let mut out: Vec<Value> = bs[..last]
        .iter()
        .filter(|b| {
            !matches!(
                btype(b),
                Some("thinking" | "redacted_thinking" | "tool_use")
            )
        })
        .cloned()
        .collect();
    out.extend(bs[last..].iter().cloned());
    out
}

/// `unusable_tool_inputs(message, tools)`: {tool_use id: why}, in call order.
pub fn unusable_tool_inputs(message: &Value, tools: Option<&[Value]>) -> Vec<(String, String)> {
    let mut required: Vec<(String, Vec<String>)> = Vec::new();
    for tool in tools.unwrap_or_default() {
        let f = get_truthy(tool, "function").cloned().unwrap_or(json!({}));
        let req: Vec<String> = get_truthy(&f, "parameters")
            .and_then(|p| get_truthy(p, "required"))
            .and_then(Value::as_array)
            .map(|r| r.iter().map(py_compat::to_str).collect())
            .unwrap_or_default();
        let name = get_truthy(&f, "name")
            .map(py_compat::to_str)
            .unwrap_or_default();
        match required.iter_mut().find(|(n, _)| *n == name) {
            Some(slot) => slot.1 = req,
            None => required.push((name, req)),
        }
    }
    let serving = after_last_fallback(&blocks(message));
    let uses: Vec<&Value> = serving
        .iter()
        .filter(|b| btype(b) == Some("tool_use"))
        .collect();
    let truncated = get(message, "stop_reason").and_then(Value::as_str) == Some("max_tokens");
    let mut bad: Vec<(String, String)> = Vec::new();
    for (i, b) in uses.iter().enumerate() {
        let tid = py_str(get(b, "id"));
        let why = if truncated && i == uses.len() - 1 {
            Some("cut off by the output limit".to_owned())
        } else if !get(b, "input").is_some_and(Value::is_object) {
            Some("not a JSON object".to_owned())
        } else {
            let args = &b["input"];
            let name = py_compat::to_str(get(b, "name").unwrap_or(&json!("")));
            let missing: Vec<String> = required
                .iter()
                .find(|(n, _)| *n == name)
                .map(|(_, r)| {
                    r.iter()
                        .filter(|k| args.get(k.as_str()).is_none())
                        .cloned()
                        .collect()
                })
                .unwrap_or_default();
            (!missing.is_empty())
                .then(|| format!("missing required field(s) {}", missing.join(", ")))
        };
        if let Some(why) = why {
            match bad.iter_mut().find(|(t, _)| *t == tid) {
                Some(slot) => slot.1 = why,
                None => bad.push((tid, why)),
            }
        }
    }
    bad
}

/// `check_reply`: stop_reason before content.
pub fn check_reply(
    reply: &AnthropicReply,
    forced: Option<&str>,
    label: &str,
) -> Result<(), CallError> {
    let message = &reply.message;
    let stop = get(message, "stop_reason").cloned().unwrap_or(Value::Null);
    if stop.as_str() == Some("refusal") {
        let category = get(message, "stop_details")
            .filter(|d| !d.is_null())
            .and_then(|d| get_truthy(d, "category"))
            .map(py_compat::to_str);
        return Err(CallError::seam(
            Kind::PolicyRefusal,
            format!(
                "{label}: Claude declined the request (category={}{})",
                category.unwrap_or_else(|| "unspecified".to_owned()),
                if served_by_fallback(message) {
                    ", after the server-side fallback"
                } else {
                    ""
                }
            ),
        ));
    }
    let serving = after_last_fallback(&blocks(message));
    if stop.as_str() == Some("pause_turn") {
        return Err(CallError::seam(
            Kind::EmptyResponse,
            format!("{label}: turn paused (pause_turn) with no server tool to resume"),
        ));
    }
    let has_text = serving
        .iter()
        .any(|b| btype(b) == Some("text") && get_truthy(b, "text").is_some());
    let tool_uses: Vec<&Value> = serving
        .iter()
        .filter(|b| btype(b) == Some("tool_use"))
        .collect();
    if !has_text && tool_uses.is_empty() {
        if stop.as_str() == Some("max_tokens")
            && get(message, "usage").is_some_and(|u| !u.is_null())
        {
            return Ok(());
        }
        return Err(CallError::seam(
            Kind::EmptyResponse,
            format!(
                "{label}: no text and no tool call (stop_reason={})",
                if stop.is_null() {
                    "None".to_owned()
                } else {
                    py_compat::to_str(&stop)
                }
            ),
        ));
    }
    if let Some(forced) = forced
        && stop.as_str() != Some("max_tokens")
    {
        let names: BTreeSet<String> = tool_uses.iter().map(|b| py_str(get(b, "name"))).collect();
        if names.is_empty() || (forced != "*" && !names.contains(forced)) {
            let called = if names.is_empty() {
                "none".to_owned()
            } else {
                format!(
                    "[{}]",
                    names
                        .iter()
                        .map(|n| py_compat::repr_str(n))
                        .collect::<Vec<_>>()
                        .join(", ")
                )
            };
            return Err(CallError::seam(
                Kind::EmptyResponse,
                format!(
                    "{label}: the forced tool {} was not called (called: {called})",
                    py_compat::repr_str(forced)
                ),
            ));
        }
    }
    Ok(())
}

const FINISH: [(&str, &str); 5] = [
    ("end_turn", "stop"),
    ("stop_sequence", "stop"),
    ("tool_use", "tool_calls"),
    ("max_tokens", "length"),
    ("model_context_window_exceeded", "length"),
];

/// `anthropic_normalize.normalize`.
pub fn normalize(
    reply: &AnthropicReply,
    target: &RouteTarget,
    attempts: i64,
) -> Result<ModelRoundResult, CallError> {
    let message = &reply.message;
    let serving = after_last_fallback(&blocks(message));
    let text: String = serving
        .iter()
        .filter(|b| btype(b) == Some("text"))
        .map(|b| py_str(get(b, "text")))
        .collect();
    let mut calls = Vec::new();
    let empty_input = json!({});
    for b in serving.iter().filter(|b| btype(b) == Some("tool_use")) {
        let tid = py_str(get(b, "id"));
        let args = get(b, "input").cloned().unwrap_or(Value::Null);
        let arguments = match reply.unusable_tool_ids.iter().find(|(t, _)| *t == tid) {
            Some((_, why)) => format!(
                "{INVALID_ARGS_PREFIX}: {why}> {}",
                py_compat::head(&crate::py::json_dumps(&args, true), 2000)
            ),
            None => crate::py::json_dumps(if args.is_null() { &empty_input } else { &args }, false),
        };
        calls.push(ToolCallRequest {
            id: tid,
            name: py_str(get(b, "name")),
            arguments,
        });
    }
    let stop = py_str(get(message, "stop_reason"));
    let mut finish = FINISH
        .iter()
        .find(|(k, _)| *k == stop)
        .map_or_else(|| stop.clone(), |(_, v)| (*v).to_owned());
    if finish == "stop" && !calls.is_empty() {
        finish = "tool_calls".to_owned();
    }
    let usage = usage_from(message);
    let model = get_truthy(message, "model")
        .map(py_compat::to_str)
        .unwrap_or_else(|| target.model.clone());
    let mut replay = Map::new();
    replay.insert("protocol".into(), json!(REPLAY_PROTOCOL));
    replay.insert("model".into(), json!(model));
    replay.insert("content".into(), Value::Array(replay_content(message)));
    if !reply.steer.is_empty() {
        replay.insert("steer".into(), json!(reply.steer));
    }
    Ok(ModelRoundResult {
        tool_calls: calls,
        assistant_text: text,
        reasoning_text: reply.reasoning_text.clone(),
        reasoning_tokens: 0,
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
        failure_marker: String::new(),
        provider_replay: Some(Value::Object(replay)),
    })
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn strictness_and_steer() {
        assert!(strict_compatible(
            &json!({"type": "object", "properties": {"a": {"type": "string"}},
                                          "additionalProperties": false})
        ));
        assert!(!strict_compatible(
            &json!({"type": "object", "properties": {}})
        ));
        assert!(!strict_compatible(
            &json!({"type": "object", "additionalProperties": false,
                                           "properties": {"a": {"type": "string", "minLength": 1}}})
        ));
        assert_eq!(forced_tool(&json!("required"), true).as_deref(), Some("*"));
        assert_eq!(
            forced_tool(
                &json!({"type": "function", "function": {"name": "f"}}),
                true
            )
            .as_deref(),
            Some("f")
        );
        assert_eq!(forced_tool(&json!("auto"), true), None);
        assert!(takes_per_message_effort("claude-opus-5-5"));
        assert!(takes_per_message_effort("us.anthropic.claude-opus-5-5"));
        assert!(!takes_per_message_effort("claude-opus-4"));
        assert_eq!(b64(b"hi!"), "aGkh");
        assert_eq!(b64(b"h"), "aA==");
    }
}
