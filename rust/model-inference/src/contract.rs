//! The neutral vocabulary of `contracts/model_inference.py`: conversations are JSON turns (a wire
//! record agents compose incrementally, as in Python), and every role call answers one
//! `ModelRoundResult` - text and tool calls, or a failure marker.

use serde_json::{Map, Value, json};

/// The key of a per-message effort mark: `{"role": "system", "content": "", "effort_mark": "medium"}`.
pub const EFFORT_MARK: &str = "effort_mark";

/// `effort_mark(effort)`.
pub fn effort_mark(effort: &str) -> Value {
    json!({"role": "system", "content": "", EFFORT_MARK: effort})
}

/// `is_effort_mark(msg)`.
pub fn is_effort_mark(msg: &Value) -> bool {
    msg.get(EFFORT_MARK).is_some_and(py_compat::truthy)
        && msg.get("role").and_then(Value::as_str) == Some("system")
        && !msg.get("content").is_some_and(py_compat::truthy)
}

#[derive(Clone, Debug, PartialEq, Eq)]
pub struct ToolCallRequest {
    pub id: String,
    pub name: String,
    pub arguments: String,
}

#[derive(Clone, Debug, Default, PartialEq, Eq)]
pub struct ProviderAttemptInfo {
    pub attempts: i64,
    pub provider: String,
    pub model: String,
}

#[derive(Clone, Debug, Default, PartialEq)]
pub struct ModelRoundResult {
    pub tool_calls: Vec<ToolCallRequest>,
    pub assistant_text: String,
    /// TRANSPORT ONLY: the provider's chain-of-thought (or its summary).
    pub reasoning_text: String,
    /// 0 = not reported.
    pub reasoning_tokens: i64,
    pub finish_reason: String,
    pub input_tokens: i64,
    pub cached_input_tokens: i64,
    pub output_tokens: i64,
    pub cache_write_tokens: i64,
    pub cache_write_30m_tokens: i64,
    pub provider: ProviderAttemptInfo,
    pub failure_marker: String,
    /// The reply as the provider returned it, for the protocol that wrote it (anthropic) to replay.
    pub provider_replay: Option<Value>,
}

impl ModelRoundResult {
    pub fn ok(&self) -> bool {
        self.failure_marker.is_empty()
    }

    pub fn marker(marker: String, provider: ProviderAttemptInfo) -> Self {
        ModelRoundResult {
            failure_marker: marker,
            provider,
            ..Default::default()
        }
    }

    /// The result as a JSON record (the check compares these).
    pub fn to_json(&self) -> Value {
        let mut m = Map::new();
        m.insert(
            "tool_calls".into(),
            Value::Array(
                self.tool_calls
                    .iter()
                    .map(|c| json!({"id": c.id, "name": c.name, "arguments": c.arguments}))
                    .collect(),
            ),
        );
        m.insert("assistant_text".into(), json!(self.assistant_text));
        m.insert("reasoning_text".into(), json!(self.reasoning_text));
        m.insert("reasoning_tokens".into(), json!(self.reasoning_tokens));
        m.insert("finish_reason".into(), json!(self.finish_reason));
        m.insert("input_tokens".into(), json!(self.input_tokens));
        m.insert(
            "cached_input_tokens".into(),
            json!(self.cached_input_tokens),
        );
        m.insert("output_tokens".into(), json!(self.output_tokens));
        m.insert("cache_write_tokens".into(), json!(self.cache_write_tokens));
        m.insert(
            "cache_write_30m_tokens".into(),
            json!(self.cache_write_30m_tokens),
        );
        m.insert(
            "provider".into(),
            json!({"attempts": self.provider.attempts, "provider": self.provider.provider,
                   "model": self.provider.model}),
        );
        m.insert("failure_marker".into(), json!(self.failure_marker));
        m.insert(
            "provider_replay".into(),
            self.provider_replay.clone().unwrap_or(Value::Null),
        );
        Value::Object(m)
    }
}

/// One `repair_v4_propose` round: the reply, what it cost, which model answered.
#[derive(Clone, Debug, PartialEq)]
pub struct ProposeReply {
    pub reply: ModelRoundResult,
    pub cost_usd: f64,
    pub provider: String,
    pub model: String,
}

/// `ToolSchema`: one tool a repair-review round may call.
#[derive(Clone, Debug, PartialEq)]
pub struct ToolSchema {
    pub name: String,
    pub description: String,
    pub parameters: Value,
}

impl ToolSchema {
    pub fn definition(&self) -> Value {
        json!({"type": "function", "function": {"name": self.name, "description": self.description,
                                                "parameters": self.parameters}})
    }
}

/// `assistant_turn(reply)`.
pub fn assistant_turn(reply: &ModelRoundResult) -> Value {
    let mut turn = Map::new();
    turn.insert("role".into(), json!("assistant"));
    turn.insert(
        "content".into(),
        if reply.assistant_text.is_empty() {
            Value::Null
        } else {
            json!(reply.assistant_text)
        },
    );
    if !reply.tool_calls.is_empty() {
        turn.insert(
            "tool_calls".into(),
            Value::Array(
                reply
                    .tool_calls
                    .iter()
                    .map(|c| {
                        json!({"id": c.id, "type": "function",
                               "function": {"name": c.name, "arguments": c.arguments}})
                    })
                    .collect(),
            ),
        );
    }
    if let Some(r) = &reply.provider_replay
        && py_compat::truthy(r)
    {
        turn.insert("provider_replay".into(), r.clone());
    }
    Value::Object(turn)
}

/// `tool_result_turn(call, content)`.
pub fn tool_result_turn(call: &ToolCallRequest, content: &str) -> Value {
    json!({"role": "tool", "tool_call_id": call.id, "name": call.name, "content": content})
}

/// `REPAIR_V4_PROPOSE_ROUTES`: the proposer's `provider:model` chain, strongest first.
pub const REPAIR_V4_PROPOSE_ROUTES: [&str; 2] = ["openai:gpt-6-astra", "openai:gpt-5.6-terra"];
/// `REPAIR_V4_PROPOSE_MAX_OUTPUT_TOKENS`.
pub const REPAIR_V4_PROPOSE_MAX_OUTPUT_TOKENS: i64 = 4096;

/// Tokens and timing one attempt reports (`routing.Usage`).
#[derive(Clone, Copy, Debug, Default, PartialEq)]
pub struct Usage {
    pub input_tokens: i64,
    pub cached_input_tokens: i64,
    pub output_tokens: i64,
    pub ttft_s: Option<f64>,
    pub cache_write_tokens: i64,
    pub cache_write_30m_tokens: i64,
}

impl Usage {
    pub fn new(
        input_tokens: i64,
        cached_input_tokens: i64,
        output_tokens: i64,
        cache_write_tokens: i64,
        cache_write_30m_tokens: i64,
    ) -> Self {
        Usage {
            input_tokens,
            cached_input_tokens,
            output_tokens,
            ttft_s: None,
            cache_write_tokens,
            cache_write_30m_tokens: cache_write_30m_tokens.min(cache_write_tokens),
        }
    }
}

/// `int(x or 0)` of a provider's count: ints, floats (truncated), bools and digit strings, as int() takes
/// them; anything else (Python raises) reads as 0 here.
pub fn py_int(v: Option<&Value>) -> i64 {
    match v {
        None | Some(Value::Null) => 0,
        Some(Value::Bool(b)) => i64::from(*b),
        Some(Value::Number(n)) => n
            .as_i64()
            .or_else(|| n.as_f64().map(|f| f.trunc() as i64))
            .unwrap_or(0),
        Some(Value::String(s)) if s.is_empty() => 0,
        Some(Value::String(s)) => crate::py::int(s).unwrap_or(0),
        Some(_) => 0,
    }
}

/// `str(x or "")` of a provider field.
pub fn py_str(v: Option<&Value>) -> String {
    match v {
        Some(x) if py_compat::truthy(x) => py_compat::to_str(x),
        _ => String::new(),
    }
}

/// `_get(obj, key, default)` of the protocols: a field of an object, else nothing.
pub fn get<'a>(v: &'a Value, key: &str) -> Option<&'a Value> {
    v.as_object().and_then(|m| m.get(key))
}

/// `(obj.key or default)` where a falsy value counts as missing.
pub fn get_truthy<'a>(v: &'a Value, key: &str) -> Option<&'a Value> {
    get(v, key).filter(|x| py_compat::truthy(x))
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn effort_marks_and_turns() {
        assert!(is_effort_mark(&effort_mark("low")));
        assert!(!is_effort_mark(
            &json!({"role": "system", "content": "x", "effort_mark": "low"})
        ));
        assert!(!is_effort_mark(
            &json!({"role": "user", "content": "", "effort_mark": "low"})
        ));
        let r = ModelRoundResult {
            tool_calls: vec![ToolCallRequest {
                id: "c".into(),
                name: "n".into(),
                arguments: "{}".into(),
            }],
            ..Default::default()
        };
        assert_eq!(
            assistant_turn(&r),
            json!({"role": "assistant", "content": null, "tool_calls": [
                {"id": "c", "type": "function", "function": {"name": "n", "arguments": "{}"}}]})
        );
    }
}
