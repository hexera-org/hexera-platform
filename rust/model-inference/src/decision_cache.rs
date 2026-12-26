//! `contracts/decision_cache.py`: THE SAME FILE GETS THE SAME DECISIONS.
//!
//! Every model round is keyed by everything the model is shown - the step (role), the model, a
//! hash of the instructions and tools (the prompt version), the conversation with its run-specific
//! noise taken out (ids, paths, timestamps, signed-URL query strings; an image counts by the hash of
//! its bytes), and the owner (a decision is never shared across accounts). The answer is kept under
//! that key, in the object store, as `decision-cache/v1/<key[:2]>/<key>.json`.
//!
//! ```text
//! AI_DECISION_CACHE=off      no keys, no records
//! AI_DECISION_CACHE=record   every round is keyed and recorded; the model is always asked
//! AI_DECISION_CACHE=reuse    (default) a round asked before is answered from its record
//! ```
//!
//! A native tool conversation (the repair-review route with tools) is keyed over its tool schemas
//! and its exact tool-call trace. Only a usable answer (no failure marker, some tool call or text,
//! not cut off at its allowance) is kept, and only an answer carrying nothing of the run that made
//! it (no id, path, time or token) is replayed. The proposer and the summarizer are never kept.
//!
//! Keys and records are byte-compatible with Python's (ADR-003): the key is the SHA-256 of the same
//! `json.dumps(..., sort_keys=True, separators=(",", ":"))` text, the record the same
//! `json.dumps(record)` text, so a record written by either side is replayed by the other
//! (rust/tools/check_models.sh, profile `decisions`).

use std::collections::HashMap;
use std::sync::{Arc, Mutex, OnceLock};

use serde_json::{Map, Value, json};
use sha2::{Digest, Sha256};

use crate::capacity::BoxFuture;
use crate::contract::{ModelRoundResult, ProposeReply, ProviderAttemptInfo, ToolCallRequest};
use crate::errors::CallError;
use crate::object_store::{ObjectStore, ReadError};
use crate::py;
use crate::router::{ModelRouter, ProposeRequest, RecordedQuery, RoundRequest, Router};
use crate::settings::{ConfigError, Settings, optional_env};

const TARGET: &str = "meshpipeline.contracts.decision_cache";

pub const MODES: [&str; 3] = ["off", "record", "reuse"];
/// Bumped when the key or the record changes shape: old records then simply stop matching.
pub const KEY_VERSION: i64 = 1;
pub const PREFIX: &str = "decision-cache/v1";
/// Decisions kept per job for its run record.
const PER_JOB: usize = 400;
const JOBS: usize = 64;

/// `AI_DECISION_CACHE`, read and refused as the module's import reads it.
pub fn mode_from_env() -> Result<String, ConfigError> {
    let raw = optional_env("AI_DECISION_CACHE", "reuse");
    let raw = if raw.is_empty() {
        "reuse".to_owned()
    } else {
        raw
    };
    let mode = py_compat::strip(&raw).to_lowercase();
    if MODES.contains(&mode.as_str()) {
        Ok(mode)
    } else {
        Err(ConfigError {
            class: "ConfigurationError",
            message: format!(
                "AI_DECISION_CACHE must be one of ('off', 'record', 'reuse'), got {}",
                py_compat::repr_str(&mode)
            ),
        })
    }
}

// ------------------------------------------------------------------ run-specific noise --------

struct Noise {
    data_url: fancy_regex::Regex,
    url: fancy_regex::Regex,
    uuid: fancy_regex::Regex,
    iso_time: fancy_regex::Regex,
    tool_id: fancy_regex::Regex,
    abs_path: fancy_regex::Regex,
    tmp_suffix: fancy_regex::Regex,
    long_hex: fancy_regex::Regex,
}

/// Python's patterns with Python's `\w`, `\s` and `\b` (py-re). `re.I` on the hex patterns is
/// written out as `[0-9a-fA-F]`: no other character folds onto `a`-`f`.
fn noise() -> Result<&'static Noise, String> {
    static N: OnceLock<Result<Noise, String>> = OnceLock::new();
    N.get_or_init(|| {
        let re = |p: &str| {
            fancy_regex::RegexBuilder::new(&py_re::re_pattern(p, false))
                .backtrack_limit(usize::MAX)
                .build()
                .map_err(|e| e.to_string())
        };
        let h = "[0-9a-fA-F]";
        Ok(Noise {
            data_url: re(r"data:([\w/+.-]+);base64,([A-Za-z0-9+/=]+)")?,
            url: re(r#"https?://[^\s"']*"#)?,
            uuid: re(&format!(
                r"\b{h}{{8}}-{h}{{4}}-{h}{{4}}-{h}{{4}}-{h}{{12}}\b"
            ))?,
            iso_time: re(
                r"\b\d{4}-\d{2}-\d{2}[T ]\d{2}:\d{2}(:\d{2}(\.\d+)?)?(Z|[+-]\d{2}:?\d{2})?\b",
            )?,
            tool_id: re(r"\b(call|fc|toolu|tool)_[A-Za-z0-9_-]{6,}\b")?,
            abs_path: re(r"(?<![\w.])/(?:[\w.@+-]+/)+([\w.@+-]+)")?,
            tmp_suffix: re(r"\b(tmp|cr_ws_|lab-|ws_)[A-Za-z0-9_]{4,}\b")?,
            long_hex: re(&format!(r"\b{h}{{12,}}\b"))?,
        })
    })
    .as_ref()
    .map_err(Clone::clone)
}

/// `binascii.a2b_base64(s, strict_mode=False)` over base64 characters and `=` (all the data-URL
/// pattern lets through): `None` where Python raises `binascii.Error`.
fn b64decode_lenient(s: &str) -> Option<Vec<u8>> {
    let mut out = Vec::with_capacity(s.len() / 4 * 3);
    let (mut quad_pos, mut pads, mut left) = (0u8, 0u8, 0u8);
    for &ch in s.as_bytes() {
        if ch == b'=' {
            if quad_pos >= 2 {
                pads += 1;
                if quad_pos + pads >= 4 {
                    return Some(out);
                }
            }
            continue;
        }
        let v = match ch {
            b'A'..=b'Z' => ch - b'A',
            b'a'..=b'z' => ch - b'a' + 26,
            b'0'..=b'9' => ch - b'0' + 52,
            b'+' => 62,
            b'/' => 63,
            _ => continue,
        };
        pads = 0;
        match quad_pos {
            0 => {
                quad_pos = 1;
                left = v;
            }
            1 => {
                quad_pos = 2;
                out.push((left << 2) | (v >> 4));
                left = v & 0x0f;
            }
            2 => {
                quad_pos = 3;
                out.push((left << 4) | (v >> 2));
                left = v & 0x03;
            }
            _ => {
                quad_pos = 0;
                out.push((left << 6) | v);
                left = 0;
            }
        }
    }
    (quad_pos == 0).then_some(out)
}

fn sha256_hex(bytes: &[u8]) -> String {
    Sha256::digest(bytes)
        .iter()
        .map(|b| format!("{b:02x}"))
        .collect()
}

fn replace(
    re: &fancy_regex::Regex,
    text: &str,
    rep: impl Fn(&fancy_regex::Captures) -> String,
) -> Result<String, String> {
    re.try_replacen(text, 0, |c: &fancy_regex::Captures| rep(c))
        .map(|c| c.into_owned())
        .map_err(|e| e.to_string())
}

/// `_canon_text`: the text with its run-specific noise replaced.
pub fn canon_text(text: &str) -> Result<String, String> {
    let n = noise()?;
    let t = replace(&n.data_url, text, |m| {
        let data = &m[2];
        let raw = b64decode_lenient(data).unwrap_or_else(|| data.as_bytes().to_vec());
        // "sha" glued to the digest: the long-hex rule below must not erase which picture it was
        format!("<{} sha{}>", &m[1], sha256_hex(&raw))
    })?;
    let t = replace(&n.url, &t, |m| {
        let whole = &m[0];
        match whole.split_once('?') {
            Some((head, _)) if head.len() > head.find("://").map_or(0, |i| i + 3) => {
                head.to_owned()
            }
            _ => whole.to_owned(),
        }
    })?;
    let t = replace(&n.uuid, &t, |_| "<id>".to_owned())?;
    let t = replace(&n.iso_time, &t, |_| "<time>".to_owned())?;
    let t = replace(&n.tool_id, &t, |_| "<call>".to_owned())?;
    let t = replace(&n.abs_path, &t, |m| format!("<path>/{}", &m[1]))?;
    let t = replace(&n.tmp_suffix, &t, |m| format!("{}<x>", &m[1]))?;
    replace(&n.long_hex, &t, |_| "<hex>".to_owned())
}

/// `_canon`: strings canonicalised, `id` and `tool_call_id` keys dropped, floats rounded to 9 places.
fn canon(v: &Value) -> Result<Value, String> {
    Ok(match v {
        Value::String(s) => Value::String(canon_text(s)?),
        Value::Object(m) => {
            let mut out = Map::new();
            for (k, x) in m {
                if k != "id" && k != "tool_call_id" {
                    out.insert(k.clone(), canon(x)?);
                }
            }
            Value::Object(out)
        }
        Value::Array(a) => Value::Array(a.iter().map(canon).collect::<Result<_, _>>()?),
        Value::Number(n) if n.is_f64() => {
            let f = n.as_f64().unwrap_or(0.0);
            serde_json::Number::from_f64(py::round(f, 9)).map_or(Value::Null, Value::Number)
        }
        other => other.clone(),
    })
}

/// `_digest`: SHA-256 of the sorted, compact JSON.
fn digest(v: &Value) -> String {
    sha256_hex(py::json_dumps_sorted_compact(v).as_bytes())
}

fn is_system(m: &Value) -> bool {
    m.get("role").and_then(Value::as_str) == Some("system")
}

/// `prompt_hash(messages, tools)`: the prompt VERSION of a round (its system turns and tool schemas).
pub fn prompt_hash(messages: &[Value], tools: Option<&[Value]>) -> Result<String, String> {
    let system = messages
        .iter()
        .filter(|m| m.is_object() && is_system(m))
        .map(|m| canon(m.get("content").unwrap_or(&Value::Null)))
        .collect::<Result<Vec<_>, _>>()?;
    let tools = canon(&Value::Array(
        tools.map(<[Value]>::to_vec).unwrap_or_default(),
    ))?;
    Ok(py_compat::head(
        &digest(&json!({"system": system, "tools": tools})),
        16,
    ))
}

/// `_trace_turns`: the tool-call trace of a native tool conversation, call ids replaced by the order
/// each was first seen in; a call's arguments and a tool's result (by its hash) kept exactly.
fn trace_turns(messages: &[Value]) -> Result<Vec<Value>, String> {
    let mut ordinal: Vec<String> = Vec::new();
    let mut call = |cid: Option<&Value>| -> i64 {
        let k = contract_str(cid);
        let i = ordinal.iter().position(|x| *x == k).unwrap_or_else(|| {
            ordinal.push(k);
            ordinal.len() - 1
        });
        i64::try_from(i).unwrap_or(i64::MAX)
    };
    let mut out = Vec::new();
    for m in messages {
        if !m.is_object() || is_system(m) {
            continue;
        }
        let role = m.get("role").and_then(Value::as_str);
        let tool_calls = m.get("tool_calls").filter(|x| py_compat::truthy(x));
        if role == Some("tool") {
            let c = call(m.get("tool_call_id"));
            out.push(
                json!({"role": "tool", "call": c, "name": contract_str(m.get("name")),
                            "content": digest(m.get("content").unwrap_or(&Value::Null))}),
            );
        } else if let (Some("assistant"), Some(calls)) = (role, tool_calls) {
            let content = canon(m.get("content").unwrap_or(&Value::Null))?;
            let items: Vec<&Value> = match calls {
                Value::Array(a) => a.iter().filter(|c| c.is_object()).collect(),
                // iterating a dict or a str yields no dicts
                Value::Object(_) | Value::String(_) => Vec::new(),
                other => {
                    return Err(format!(
                        "'{}' object is not iterable",
                        py_compat::type_name(other)
                    ));
                }
            };
            let mut rows = Vec::new();
            for c in items {
                let n = call(c.get("id"));
                let function = match c.get("function").filter(|f| py_compat::truthy(f)) {
                    None => Value::Object(Map::new()),
                    Some(f @ Value::Object(_)) => f.clone(),
                    Some(other) => {
                        return Err(format!(
                            "'{}' object has no attribute 'get'",
                            py_compat::type_name(other)
                        ));
                    }
                };
                rows.push(
                    json!({"call": n, "name": contract_str(function.get("name")),
                                 "arguments": contract_str(function.get("arguments"))}),
                );
            }
            out.push(json!({"role": "assistant", "content": content, "tool_calls": rows}));
        } else {
            out.push(canon(m)?);
        }
    }
    Ok(out)
}

/// `str(x or "")`.
fn contract_str(v: Option<&Value>) -> String {
    crate::contract::py_str(v)
}

/// `decision_key(...)`: (key, prompt hash, inputs hash) of one model round.
pub fn decision_key(
    step: &str,
    model: &str,
    messages: &[Value],
    tools: Option<&[Value]>,
    tool_choice: &Value,
    owner: &str,
    trace: bool,
) -> Result<(String, String, String), String> {
    let ph = prompt_hash(messages, tools)?;
    let inputs = if trace {
        json!({"trace": trace_turns(messages)?, "tool_choice": canon(tool_choice)?})
    } else {
        let turns = messages
            .iter()
            .filter(|m| !(m.is_object() && is_system(m)))
            .map(canon)
            .collect::<Result<Vec<_>, _>>()?;
        json!({"turns": turns, "tool_choice": canon(tool_choice)?})
    };
    let ih = py_compat::head(&digest(&inputs), 32);
    let key = digest(
        &json!({"v": KEY_VERSION, "step": step, "model": model, "prompt": ph,
                             "inputs": ih, "owner": owner}),
    );
    Ok((key, ph, ih))
}

/// Where a key's record is kept.
pub fn object_key(key: &str) -> String {
    format!("{PREFIX}/{}/{key}.json", py_compat::head(key, 2))
}

// ----------------------------------------------------------------------- the record --------

/// `_to_record`: the result as kept (`asdict`, reasoning blanked, the provider's replay dropped).
pub fn to_record(r: &ModelRoundResult) -> Value {
    let mut v = r.to_json();
    if let Value::Object(m) = &mut v {
        m.insert("reasoning_text".into(), json!(""));
        m.shift_remove("provider_replay");
    }
    v
}

fn type_error(text: String) -> CallError {
    CallError::other("TypeError", text)
}

fn record_str(d: &Map<String, Value>, k: &str) -> Result<Option<String>, CallError> {
    match d.get(k) {
        None => Ok(None),
        Some(Value::String(s)) => Ok(Some(s.clone())),
        Some(Value::Null) => Ok(Some(String::new())),
        Some(other) => Err(type_error(format!(
            "a kept {k} is a {}, not a str",
            py_compat::type_name(other)
        ))),
    }
}

/// `_from_record`: the recorded answer with NO new usage (no provider was called).
pub fn from_record(d: &Map<String, Value>) -> Result<ModelRoundResult, CallError> {
    let mut calls = Vec::new();
    match d.get("tool_calls").filter(|x| py_compat::truthy(x)) {
        None => {}
        Some(Value::Array(items)) => {
            for c in items {
                let Value::Object(c) = c else {
                    return Err(type_error(format!(
                        "ToolCallRequest() argument after ** must be a mapping, not {}",
                        py_compat::type_name(c)
                    )));
                };
                if let Some(extra) = c
                    .keys()
                    .find(|k| !["id", "name", "arguments"].contains(&k.as_str()))
                {
                    return Err(type_error(format!(
                        "ToolCallRequest.__init__() got an unexpected keyword argument {}",
                        py_compat::repr_str(extra)
                    )));
                }
                let field = |k: &str| -> Result<String, CallError> {
                    match c.get(k) {
                        Some(Value::String(s)) => Ok(s.clone()),
                        Some(other) => Err(type_error(format!(
                            "a kept tool call's {k} is a {}, not a str",
                            py_compat::type_name(other)
                        ))),
                        None => Err(type_error(format!(
                            "ToolCallRequest.__init__() missing 1 required positional argument: '{k}'"
                        ))),
                    }
                };
                calls.push(ToolCallRequest {
                    id: field("id")?,
                    name: field("name")?,
                    arguments: field("arguments")?,
                });
            }
        }
        Some(other) => {
            return Err(type_error(format!(
                "a kept tool_calls is a {}, not a list",
                py_compat::type_name(other)
            )));
        }
    }
    let empty = Map::new();
    let p = match d.get("provider").filter(|x| py_compat::truthy(x)) {
        None => &empty,
        Some(Value::Object(p)) => p,
        Some(other) => {
            return Err(CallError::other(
                "AttributeError",
                format!(
                    "'{}' object has no attribute 'get'",
                    py_compat::type_name(other)
                ),
            ));
        }
    };
    Ok(ModelRoundResult {
        tool_calls: calls,
        assistant_text: record_str(d, "assistant_text")?.unwrap_or_default(),
        finish_reason: record_str(d, "finish_reason")?.unwrap_or_default(),
        provider: ProviderAttemptInfo {
            attempts: 0,
            provider: contract_str(p.get("provider")),
            model: contract_str(p.get("model")),
        },
        ..Default::default()
    })
}

/// `_usable`: an answer worth keeping (an answer cut off at its allowance never is).
pub fn usable(r: &ModelRoundResult) -> bool {
    r.ok()
        && (!r.tool_calls.is_empty() || !py_compat::strip(&r.assistant_text).is_empty())
        && r.finish_reason != "length"
}

/// `_replayable`: an answer that carries nothing of the run that produced it.
pub fn replayable(r: &ModelRoundResult) -> Result<bool, String> {
    for c in &r.tool_calls {
        if c.arguments.to_lowercase().contains("token") || canon_text(&c.arguments)? != c.arguments
        {
            return Ok(false);
        }
    }
    Ok(canon_text(&r.assistant_text)? == r.assistant_text)
}

// ----------------------------------------------------------------------- the stores --------

/// Where records live: `get` answers the kept record (a JSON object) or nothing; an `Err` is a
/// failed lookup or write (the cache then asks the model, or does not keep the answer).
pub trait DecisionStore: Send + Sync {
    fn get<'a>(&'a self, key: &'a str) -> BoxFuture<'a, Result<Option<Value>, String>>;
    fn put<'a>(&'a self, key: &'a str, record: &'a Value) -> BoxFuture<'a, Result<(), String>>;
}

/// `ObjectStoreDecisions`: one small JSON object per key in the object store.
pub struct ObjectStoreDecisions {
    pub store: ObjectStore,
}

impl ObjectStoreDecisions {
    pub fn from_env() -> Self {
        ObjectStoreDecisions {
            store: ObjectStore::from_env(),
        }
    }
}

/// `json.loads(raw.decode())` of a kept record: an object, or nothing.
pub fn parse_record(raw: &[u8]) -> Result<Option<Value>, String> {
    let text = std::str::from_utf8(raw).map_err(|e| e.to_string())?;
    if text.starts_with('\u{feff}') {
        return Err(
            "Unexpected UTF-8 BOM (decode using utf-8-sig): line 1 column 1 (char 0)".into(),
        );
    }
    let data = py::json_loads(text.as_bytes())?;
    Ok(data.is_object().then_some(data))
}

/// `json.dumps(record, default=str)`: the bytes a record is kept as.
pub fn record_bytes(record: &Value) -> Vec<u8> {
    py::json_dumps(record, true).into_bytes()
}

impl DecisionStore for ObjectStoreDecisions {
    fn get<'a>(&'a self, key: &'a str) -> BoxFuture<'a, Result<Option<Value>, String>> {
        Box::pin(async move {
            match self.store.get_bytes(&object_key(key)).await {
                Ok(raw) => parse_record(&raw),
                Err(ReadError::NotFound) => Ok(None),
                Err(ReadError::Storage(e)) => Err(e),
            }
        })
    }

    fn put<'a>(&'a self, key: &'a str, record: &'a Value) -> BoxFuture<'a, Result<(), String>> {
        Box::pin(async move {
            self.store
                .put_bytes(&object_key(key), record_bytes(record), "application/json")
                .await
        })
    }
}

/// `MemoryDecisions`: records in this process only (tests, and a process with no object store).
#[derive(Default)]
pub struct MemoryDecisions(Mutex<HashMap<String, Value>>);

impl DecisionStore for MemoryDecisions {
    fn get<'a>(&'a self, key: &'a str) -> BoxFuture<'a, Result<Option<Value>, String>> {
        let v = self
            .0
            .lock()
            .unwrap_or_else(|p| p.into_inner())
            .get(key)
            .cloned();
        Box::pin(async move { Ok(v) })
    }

    fn put<'a>(&'a self, key: &'a str, record: &'a Value) -> BoxFuture<'a, Result<(), String>> {
        self.0
            .lock()
            .unwrap_or_else(|p| p.into_inner())
            .insert(key.to_owned(), record.clone());
        Box::pin(async { Ok(()) })
    }
}

// ------------------------------------------------------------------ the run record -----------

type Log = Mutex<Vec<(String, Vec<Value>)>>;

fn run_log() -> &'static Log {
    static L: OnceLock<Log> = OnceLock::new();
    L.get_or_init(|| Mutex::new(Vec::new()))
}

/// `_log`: one decision for `job_id`'s run record (the newest 64 jobs, 400 decisions each).
fn log_decision(job_id: &str, entry: Value) {
    if job_id.is_empty() {
        return;
    }
    let mut log = run_log().lock().unwrap_or_else(|p| p.into_inner());
    let mut rows = match log.iter().position(|(j, _)| j == job_id) {
        Some(i) => log.remove(i).1,
        None => Vec::new(),
    };
    if rows.len() < PER_JOB {
        rows.push(entry);
    }
    log.push((job_id.to_owned(), rows));
    while log.len() > JOBS {
        log.remove(0);
    }
}

/// `decisions_for(job_id)`: every AI decision this process made for the job.
pub fn decisions_for(job_id: &str) -> Vec<Value> {
    run_log()
        .lock()
        .unwrap_or_else(|p| p.into_inner())
        .iter()
        .find(|(j, _)| j == job_id)
        .map(|(_, rows)| rows.clone())
        .unwrap_or_default()
}

fn summary(r: &ModelRoundResult) -> Value {
    json!({"tool_calls": r.tool_calls.iter()
               .map(|c| json!({"name": c.name, "arguments": py_compat::head(&c.arguments, 2000)}))
               .collect::<Vec<_>>(),
           "text": py_compat::head(&r.assistant_text, 400)})
}

// ------------------------------------------------------------------- the wrapper -------------

type Forward = for<'a> fn(
    &'a dyn ModelRouter,
    RoundRequest,
) -> BoxFuture<'a, Result<ModelRoundResult, CallError>>;

fn fwd_builder(
    i: &dyn ModelRouter,
    r: RoundRequest,
) -> BoxFuture<'_, Result<ModelRoundResult, CallError>> {
    i.call_builder_model(r)
}
fn fwd_planner(
    i: &dyn ModelRouter,
    r: RoundRequest,
) -> BoxFuture<'_, Result<ModelRoundResult, CallError>> {
    i.call_planner_model(r)
}
fn fwd_intake(
    i: &dyn ModelRouter,
    r: RoundRequest,
) -> BoxFuture<'_, Result<ModelRoundResult, CallError>> {
    i.call_intake_model(r)
}
fn fwd_chat(
    i: &dyn ModelRouter,
    r: RoundRequest,
) -> BoxFuture<'_, Result<ModelRoundResult, CallError>> {
    i.call_chat_model(r)
}
fn fwd_reviewer(
    i: &dyn ModelRouter,
    r: RoundRequest,
) -> BoxFuture<'_, Result<ModelRoundResult, CallError>> {
    i.call_reviewer_with_tools(r)
}
fn fwd_shell_fixer(
    i: &dyn ModelRouter,
    r: RoundRequest,
) -> BoxFuture<'_, Result<ModelRoundResult, CallError>> {
    i.call_shell_fixer(r)
}
fn fwd_repair_review(
    i: &dyn ModelRouter,
    r: RoundRequest,
) -> BoxFuture<'_, Result<ModelRoundResult, CallError>> {
    i.call_repair_review_model(r)
}

/// What a round is keyed by besides its conversation.
struct KeyOf {
    step: &'static str,
    tool_choice: Value,
    trace: bool,
}

pub type ModelOf = Arc<dyn Fn(&str) -> String + Send + Sync>;
pub type WallClock = Arc<dyn Fn() -> f64 + Send + Sync>;

fn system_time() -> f64 {
    std::time::SystemTime::now()
        .duration_since(std::time::UNIX_EPOCH)
        .map_or(0.0, |d| d.as_secs_f64())
}

/// `CachingModelRouter`: answers a round it has a record for (mode `reuse`), records every usable
/// answer (`record`, `reuse`), and logs every decision for the run record. `model_of(step)` names the
/// model a step's route asks, so a model change is a new key.
pub struct CachingModelRouter {
    inner: Arc<dyn ModelRouter>,
    model_of: ModelOf,
    store: Arc<dyn DecisionStore>,
    mode: String,
    wall: WallClock,
}

impl CachingModelRouter {
    /// The wrapper as composition installs it: the object store, the mode AI_DECISION_CACHE names.
    pub fn new(inner: Arc<dyn ModelRouter>, model_of: ModelOf) -> Result<Self, ConfigError> {
        Ok(CachingModelRouter {
            inner,
            model_of,
            store: Arc::new(ObjectStoreDecisions::from_env()),
            mode: mode_from_env()?,
            wall: Arc::new(system_time),
        })
    }

    pub fn with_store(mut self, store: Arc<dyn DecisionStore>) -> Self {
        self.store = store;
        self
    }

    /// `mode=`: an explicit mode (lowercased, not refused, as Python takes it); "" keeps AI_DECISION_CACHE's.
    pub fn with_mode(mut self, mode: &str) -> Self {
        if !mode.is_empty() {
            self.mode = mode.to_lowercase();
        }
        self
    }

    /// The clock `at` and `stored_at` read (`time.time()`); the check fixes it.
    pub fn with_wall_clock(mut self, wall: WallClock) -> Self {
        self.wall = wall;
        self
    }

    fn now(&self) -> f64 {
        py::round((self.wall)(), 1)
    }

    async fn round(
        &self,
        k: KeyOf,
        forward: Forward,
        r: RoundRequest,
    ) -> Result<ModelRoundResult, CallError> {
        let job_id = r.job_id.clone();
        let step = k.step;
        if self.mode == "off" {
            return forward(self.inner.as_ref(), r).await;
        }
        if r.user_id.is_empty() {
            // no owner, no shared record: a decision is never shared across accounts
            let result = forward(self.inner.as_ref(), r).await?;
            log_decision(
                &job_id,
                json!({"step": step, "source": "model (no owner: not kept)", "at": self.now(),
                       "decision": summary(&result)}),
            );
            return Ok(result);
        }
        let model = (self.model_of)(step);
        let keyed = decision_key(
            step,
            &model,
            &r.messages,
            r.tools.as_deref(),
            &k.tool_choice,
            &r.user_id,
            k.trace,
        );
        let (key, ph, ih) = match keyed {
            Ok(x) => x,
            Err(e) => {
                log::warn!(target: TARGET, "decision cache: no key for a {step} round; asking the model: {e}");
                return forward(self.inner.as_ref(), r).await;
            }
        };
        let entry = json!({"step": step, "model": model, "prompt": ph, "inputs": ih,
                           "key": py_compat::head(&key, 24), "at": self.now()});
        let with = |source: &str, result: &ModelRoundResult| {
            let mut e = entry.clone();
            if let Value::Object(m) = &mut e {
                m.insert("source".into(), json!(source));
                m.insert("decision".into(), summary(result));
            }
            e
        };
        if self.mode == "reuse" {
            let rec = match self.store.get(&key).await {
                Ok(rec) => rec,
                Err(e) => {
                    log::warn!(target: TARGET, "decision cache: lookup failed; asking the model: {e}");
                    None
                }
            };
            if let Some(Value::Object(rec)) = rec.filter(py_compat::truthy)
                && let Some(Value::Object(d)) = rec.get("result")
            {
                let result = from_record(d)?;
                if replayable(&result).map_err(|e| CallError::other("error", e))? {
                    log_decision(&job_id, with("record", &result));
                    return Ok(result);
                }
            }
        }
        let result = forward(self.inner.as_ref(), r).await?;
        let source = if usable(&result) {
            let mut record = Map::new();
            record.insert("key".into(), json!(key));
            record.insert("step".into(), json!(step));
            record.insert("model".into(), json!(model));
            record.insert("prompt".into(), json!(ph));
            record.insert("inputs".into(), json!(ih));
            record.insert("stored_at".into(), json!(self.now()));
            record.insert("result".into(), to_record(&result));
            match self.store.put(&key, &Value::Object(record)).await {
                Ok(()) => "model",
                Err(e) => {
                    log::warn!(target: TARGET, "decision cache: could not keep the answer: {e}");
                    "model (not kept)"
                }
            }
        } else {
            "model (unusable, not kept)"
        };
        log_decision(&job_id, with(source, &result));
        Ok(result)
    }

    async fn recorded_impl(&self, q: RecordedQuery) -> Result<Option<ModelRoundResult>, CallError> {
        if self.mode == "off" || q.user_id.is_empty() {
            return Ok(None);
        }
        let model = (self.model_of)(&q.step);
        let looked = async {
            let (key, ph, ih) = decision_key(
                &q.step,
                &model,
                &q.messages,
                q.tools.as_deref(),
                &q.tool_choice,
                &q.user_id,
                false,
            )?;
            let rec = self.store.get(&key).await?;
            Ok::<_, String>((key, ph, ih, rec))
        }
        .await;
        let (key, ph, ih, rec) = match looked {
            Ok(x) => x,
            Err(e) => {
                log::warn!(
                    target: TARGET,
                    "decision cache: no saved answer could be read for a {} round: {e}",
                    q.step
                );
                return Ok(None);
            }
        };
        let Some(Value::Object(rec)) = rec.filter(py_compat::truthy) else {
            return Ok(None);
        };
        let Some(Value::Object(d)) = rec.get("result") else {
            return Ok(None);
        };
        let result = from_record(d)?;
        if !(usable(&result) && replayable(&result).map_err(|e| CallError::other("error", e))?) {
            return Ok(None);
        }
        log_decision(
            &q.job_id,
            json!({"step": q.step, "model": model, "prompt": ph, "inputs": ih,
                   "key": py_compat::head(&key, 24), "at": self.now(),
                   "source": "record (the model was unavailable)", "decision": summary(&result)}),
        );
        Ok(Some(result))
    }

    async fn planner(&self, r: RoundRequest) -> Result<ModelRoundResult, CallError> {
        // (a round asked at another effort is another decision: kept apart by its key)
        let tool_choice = if r.effort.is_empty() {
            r.tool_choice.clone()
        } else {
            json!(format!(
                "{}@{}",
                py_compat::to_str(&r.tool_choice),
                r.effort
            ))
        };
        let k = KeyOf {
            step: "planner",
            tool_choice,
            trace: false,
        };
        self.round(k, fwd_planner, r).await
    }

    async fn repair_review(&self, r: RoundRequest) -> Result<ModelRoundResult, CallError> {
        let name = r.name.clone().unwrap_or_else(|| "RepairReview".to_owned());
        // an ownerless review with no tools is asked and logged, never kept (its user_id is "")
        let trace = r.tools.is_some();
        let k = KeyOf {
            step: "repair_review",
            tool_choice: json!(name),
            trace,
        };
        self.round(k, fwd_repair_review, r).await
    }
}

fn keyed(step: &'static str, tool_choice: Value) -> KeyOf {
    KeyOf {
        step,
        tool_choice,
        trace: false,
    }
}

impl ModelRouter for CachingModelRouter {
    fn call_builder_model(
        &self,
        r: RoundRequest,
    ) -> BoxFuture<'_, Result<ModelRoundResult, CallError>> {
        let k = keyed("builder", r.tool_choice.clone());
        Box::pin(self.round(k, fwd_builder, r))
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
        Box::pin(self.round(keyed("reviewer", json!("auto")), fwd_reviewer, r))
    }
    fn call_shell_fixer(
        &self,
        r: RoundRequest,
    ) -> BoxFuture<'_, Result<ModelRoundResult, CallError>> {
        // AILOOP-11: kept and replayed like the reviewer's rounds
        Box::pin(self.round(keyed("shell_fixer", json!("auto")), fwd_shell_fixer, r))
    }
    fn call_intake_model(
        &self,
        r: RoundRequest,
    ) -> BoxFuture<'_, Result<ModelRoundResult, CallError>> {
        let name = r.name.clone().unwrap_or_else(|| "Intake".to_owned());
        Box::pin(self.round(keyed("intake", json!(name)), fwd_intake, r))
    }
    fn call_chat_model(
        &self,
        mut r: RoundRequest,
    ) -> BoxFuture<'_, Result<ModelRoundResult, CallError>> {
        // CHAT-llm7: kept under its own step. The tools (CHAT-llm13: look_up_mesh) are passed on
        // only when this turn has any (`kw = {"tools": tools} if tools else {}`); the record is keyed
        // with them as given, where none and an empty list hash alike (`tools or []`).
        r.tools = r.tools.filter(|t| !t.is_empty());
        let name = r.name.clone().unwrap_or_else(|| "ChatReply".to_owned());
        Box::pin(self.round(keyed("chat", json!(name)), fwd_chat, r))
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
        // web search results are the world's, not ours: a summary of them is never replayed
        self.inner.call_summarizer_model(r)
    }
    fn call_repair_v4_propose(
        &self,
        r: ProposeRequest,
    ) -> BoxFuture<'_, Result<ProposeReply, CallError>> {
        // FORWARDED, never recorded or replayed: a replayed round would cost $0.00 against the
        // proposer's per-wave spending ledger
        self.inner.call_repair_v4_propose(r)
    }
    fn repair_v4_prices(&self, route: &str) -> Result<(f64, f64, f64), CallError> {
        self.inner.repair_v4_prices(route)
    }
    fn recorded(
        &self,
        q: RecordedQuery,
    ) -> BoxFuture<'_, Result<Option<ModelRoundResult>, CallError>> {
        Box::pin(self.recorded_impl(q))
    }
}

/// `recorded_answer(...)`: the saved answer to this exact question from the installed router's
/// record; None when the router keeps no record, nothing is saved, or it cannot be read.
pub async fn recorded_answer(q: RecordedQuery) -> Option<ModelRoundResult> {
    let router = crate::router::installed_router()?;
    match router.recorded(q).await {
        Ok(out) => out,
        Err(e) => {
            log::warn!(target: TARGET, "decision cache: the saved answer could not be read: {}", e.text);
            None
        }
    }
}

// ------------------------------------------------------------------- composition -------------

/// `runtime/composition._route_model(step)`: the model a step's route asks.
pub fn route_model(settings: &Settings, step: &str) -> String {
    let route = match step {
        "builder" => settings.builder.route.clone(),
        "planner" => settings.planner.route.clone(),
        // the repair review rides the intake route
        "intake" | "repair_review" => settings.intake.route.clone(),
        "reviewer" => settings.reviewer.route.clone(),
        "shell_fixer" => settings.shell_fixer_route.clone(),
        "chat" => settings.intake.chat_route(),
        _ => return String::new(),
    };
    format!("{}:{}", route.primary.provider, route.primary.model)
}

/// What composition installs: `CachingModelRouter(router, model_of=_route_model)`.
pub fn caching_router(router: Arc<Router>) -> Result<CachingModelRouter, ConfigError> {
    let settings = router.settings.clone();
    CachingModelRouter::new(router, Arc::new(move |step| route_model(&settings, step)))
}

#[cfg(test)]
mod tests {
    use super::*;

    /// A router that answers every chat round in words and remembers the tools each was offered.
    #[derive(Default)]
    struct ChatTools(Mutex<Vec<Option<Vec<Value>>>>);

    impl ChatTools {
        fn answer(&self) -> BoxFuture<'_, Result<ModelRoundResult, CallError>> {
            Box::pin(async { Err(CallError::other("NotInTest", "not asked in this test")) })
        }
    }

    impl ModelRouter for ChatTools {
        fn call_builder_model(
            &self,
            _: RoundRequest,
        ) -> BoxFuture<'_, Result<ModelRoundResult, CallError>> {
            self.answer()
        }
        fn call_planner_model(
            &self,
            _: RoundRequest,
        ) -> BoxFuture<'_, Result<ModelRoundResult, CallError>> {
            self.answer()
        }
        fn call_reviewer_with_tools(
            &self,
            _: RoundRequest,
        ) -> BoxFuture<'_, Result<ModelRoundResult, CallError>> {
            self.answer()
        }
        fn call_shell_fixer(
            &self,
            _: RoundRequest,
        ) -> BoxFuture<'_, Result<ModelRoundResult, CallError>> {
            self.answer()
        }
        fn call_intake_model(
            &self,
            _: RoundRequest,
        ) -> BoxFuture<'_, Result<ModelRoundResult, CallError>> {
            self.answer()
        }
        fn call_chat_model(
            &self,
            r: RoundRequest,
        ) -> BoxFuture<'_, Result<ModelRoundResult, CallError>> {
            self.0
                .lock()
                .unwrap_or_else(|p| p.into_inner())
                .push(r.tools);
            Box::pin(async {
                Ok(ModelRoundResult {
                    assistant_text: "Noted.".into(),
                    finish_reason: "stop".into(),
                    ..Default::default()
                })
            })
        }
        fn call_repair_review_model(
            &self,
            _: RoundRequest,
        ) -> BoxFuture<'_, Result<ModelRoundResult, CallError>> {
            self.answer()
        }
        fn call_summarizer_model(
            &self,
            _: RoundRequest,
        ) -> BoxFuture<'_, Result<ModelRoundResult, CallError>> {
            self.answer()
        }
        fn call_repair_v4_propose(
            &self,
            _: ProposeRequest,
        ) -> BoxFuture<'_, Result<ProposeReply, CallError>> {
            Box::pin(async { Err(CallError::other("NotInTest", "not asked in this test")) })
        }
        fn repair_v4_prices(&self, _: &str) -> Result<(f64, f64, f64), CallError> {
            Err(CallError::other("NotInTest", "not asked in this test"))
        }
    }

    /// The keys a round was kept under.
    #[derive(Default)]
    struct Kept(Mutex<Vec<String>>);

    impl DecisionStore for Kept {
        fn get<'a>(&'a self, _: &'a str) -> BoxFuture<'a, Result<Option<Value>, String>> {
            Box::pin(async { Ok(None) })
        }
        fn put<'a>(&'a self, key: &'a str, _: &'a Value) -> BoxFuture<'a, Result<(), String>> {
            self.0
                .lock()
                .unwrap_or_else(|p| p.into_inner())
                .push(key.to_owned());
            Box::pin(async { Ok(()) })
        }
    }

    #[tokio::test]
    async fn chat_passes_tools_on_only_when_there_are_some_and_keys_them_as_python_does() {
        // contracts/decision_cache.CachingModelRouter.call_chat_model and decision_key on CPython 3.12, same inputs
        let inner = Arc::new(ChatTools::default());
        let kept = Arc::new(Kept::default());
        let router = CachingModelRouter {
            inner: inner.clone(),
            model_of: Arc::new(|_| "openai:gpt-5.6-terra".to_owned()),
            store: kept.clone(),
            mode: "reuse".into(),
            wall: Arc::new(|| 1.0),
        };
        let tool = json!({"type": "function", "function": {"name": "look_up_mesh",
            "description": "Look up the mesh at a place.", "parameters": {"type": "object",
            "properties": {"faces": {"type": "array", "items": {"type": "string"}}}, "additionalProperties": false}}});
        let msgs = vec![
            json!({"role": "system", "content": "You write the chat's replies."}),
            json!({"role": "user", "content": "2 mm on the base plate please"}),
        ];
        for tools in [None, Some(vec![]), Some(vec![tool.clone()])] {
            let mut r = RoundRequest::new(msgs.clone());
            r.user_id = "u1".into();
            r.tools = tools;
            let got = router
                .call_chat_model(r)
                .await
                .unwrap_or_else(|e| panic!("{}", e.class));
            assert_eq!(got.assistant_text, "Noted.");
        }
        let offered = inner.0.lock().unwrap_or_else(|p| p.into_inner()).clone();
        assert_eq!(offered, vec![None, None, Some(vec![tool])]);
        let keys = kept.0.lock().unwrap_or_else(|p| p.into_inner()).clone();
        let none = "80830d647815757017335f250d2427906643f29749e4ea3e23b017878be1584d";
        let with = "803726cf32471f63e995272b56235cb8be96dd4ab65a2d864f840cf8e650cb1c";
        assert_eq!(
            keys,
            vec![none.to_owned(), none.to_owned(), with.to_owned()]
        );
    }

    fn hexs(b: &[u8]) -> String {
        b.iter().map(|x| format!("{x:02x}")).collect()
    }

    #[test]
    fn base64_reads_as_binascii_reads() {
        // binascii.a2b_base64(s, strict_mode=False) on CPython 3.12
        let d = |s: &str| b64decode_lenient(s).map(|b| hexs(&b));
        for (s, want) in [
            ("AAAA", Some("000000")),
            ("AAA", None),
            ("A", None),
            ("AA==", Some("00")),
            ("AA=A", None),
            ("A=AA", None),
            ("AAA=", Some("0000")),
            ("AAAA=", Some("000000")),
            ("AAAAA", None),
            ("AB=CD==", Some("001083")),
            ("=AAA", None),
            ("AA==AA", Some("00")),
            ("AA===", Some("00")),
            ("QUJDRA", None),
            ("QUJDRA=", None),
            ("QUJD=RA==", Some("41424344")),
        ] {
            assert_eq!(d(s).as_deref(), want, "{s}");
        }
    }

    #[test]
    fn noise_is_replaced_as_python_replaces_it() {
        // decision_cache._canon_text on CPython 3.12
        let c = |s: &str| canon_text(s).unwrap_or_else(|e| panic!("{e}"));
        for (s, want) in [
            (
                "job 123e4567-e89b-12d3-a456-426614174000 at 2026-12-20T10:11:12.5Z",
                "job <id> at <time>",
            ),
            ("see /tmp/abc/def/file.step now", "see <path>/file.step now"),
            ("a.b/c/d", "a.b/c/d"),
            (
                "https://x.example/v.png?X-Goog-Signature=abc https://?q",
                "https:/<path>/v.png https://?q",
            ),
            ("call_abcdef12 toolu_01XYZabc", "<call> <call>"),
            ("tmpab12cd ws_q1w2e3", "tmp<x> ws_<x>"),
            ("deadbeefdeadbeef", "<hex>"),
            (
                "Größe /é/ü/x café_123456789abc data:image/png;base64,AAA= data:x/y;base64,QUJD",
                "Größe <path>/x café_123456789abc <image/png sha96a296d224f285c67bee93c30f8a309157f0daa35dc5b87e410b78630a09cfc7> <x/y shab5d4045c3f466fa91fe2cc6abe79232a1a57cdf104f7a26e716e0a1e2789df78>",
            ),
            (
                "2026-12-20 10:11+0100x 2026-12-20T10:11:12Z_ é1234-12-12T00:00",
                "<time>+0100x <time>:12Z_ é1234-12-12T00:00",
            ),
            (
                "/a/b /a/ b//c/d x/y/z .//p/q @/r/s",
                "<path>/b /a/ b/<path>/d x/y/z ./<path>/q @<path>/s",
            ),
        ] {
            assert_eq!(c(s), want, "{s}");
        }
    }

    #[test]
    fn keys_follow_python() {
        // decision_cache.decision_key on CPython 3.12, same inputs
        let msgs = vec![
            json!({"role": "system", "content": "You are a careful meshing assistant."}),
            json!({"role": "user", "content": "Mesh the bracket at 2 mm."}),
        ];
        let k = |step, model, m: &[Value], tools: Option<&[Value]>, tc: Value, owner, trace| {
            decision_key(step, model, m, tools, &tc, owner, trace).unwrap_or_else(|e| panic!("{e}"))
        };
        let (key, ph, ih) = k(
            "builder",
            "openai:m",
            &msgs,
            None,
            json!("auto"),
            "u1",
            false,
        );
        assert_eq!(
            key,
            "9f625ea413721b4091af8fc4d0a83f368feabf8a9c56da2590230d1b6f2e04e6"
        );
        assert_eq!(ph, "1a21ecffdb90eeb8");
        assert_eq!(ih, "572bbdc646b25d7981caf0fd922b755e");
        assert_eq!(object_key(&key), format!("decision-cache/v1/9f/{key}.json"));
        let tools = vec![
            json!({"type": "function", "function": {"name": "x", "parameters": {
            "type": "object", "properties": {"id": {"type": "number", "minimum": 0.1234567891234}}}}}),
        ];
        let mut msgs2 = msgs.clone();
        msgs2.push(
            json!({"role": "assistant", "content": null, "tool_calls": [{"id": "call_9",
            "type": "function", "function": {"name": "x", "arguments": "{\"a\": 1.5}"}}]}),
        );
        msgs2.push(
            json!({"role": "tool", "tool_call_id": "call_9", "name": "x",
                          "content": [{"type": "text", "text": "ok é", "v": 2.0}]}),
        );
        msgs2.push(json!("a bare string"));
        let (key, ph, ih) = k(
            "repair_review",
            "openai:m",
            &msgs2,
            Some(&tools),
            json!("RepairReview"),
            "u1",
            true,
        );
        assert_eq!(
            key,
            "ce85e2bbb185b33d5d7c87a8d1cee05941378a2ed4e01536d42ed0d56fc0c456"
        );
        assert_eq!(ph, "cc1c53b176381b9f");
        assert_eq!(ih, "cbbeb59367ecdaeb8127ed56f95df411");
        let forced = json!({"type": "function", "function": {"name": "x"}});
        let (key, _, ih) = k("planner", "", &msgs2, Some(&tools), forced, "u2", false);
        assert_eq!(
            key,
            "cc0d2cdb7628a61eb92f069ceea5416a78922a23c40bf8ff56164dce71b1c910"
        );
        assert_eq!(ih, "8d92b516340342607f6b07be69380d47");
    }

    #[test]
    fn usable_and_replayable() {
        let mut r = ModelRoundResult {
            assistant_text: "  ".into(),
            ..Default::default()
        };
        assert!(!usable(&r));
        r.assistant_text = "fine".into();
        assert!(usable(&r));
        r.finish_reason = "length".into();
        assert!(!usable(&r));
        r.tool_calls.push(ToolCallRequest {
            id: "c".into(),
            name: "n".into(),
            arguments: r#"{"preview_token": "x"}"#.into(),
        });
        assert_eq!(replayable(&r), Ok(false));
    }

    #[test]
    fn records_round_trip() {
        let r = ModelRoundResult {
            tool_calls: vec![ToolCallRequest {
                id: "call_1".into(),
                name: "set_mesh".into(),
                arguments: "{\"size\": 2}".into(),
            }],
            assistant_text: "Gr\u{f6}\u{df}e".into(),
            reasoning_text: "secret".into(),
            input_tokens: 5,
            provider: ProviderAttemptInfo {
                attempts: 2,
                provider: "openai".into(),
                model: "m".into(),
            },
            provider_replay: Some(json!({"x": 1})),
            ..Default::default()
        };
        let rec = to_record(&r);
        let text = String::from_utf8(record_bytes(&rec)).unwrap_or_default();
        assert!(text.contains("\"assistant_text\": \"Gr\\u00f6\\u00dfe\""));
        assert!(text.contains("\"reasoning_text\": \"\""));
        assert!(!text.contains("provider_replay"));
        let back = parse_record(text.as_bytes())
            .ok()
            .flatten()
            .and_then(|v| v.as_object().cloned())
            .map(|d| from_record(&d));
        let Some(Ok(back)) = back else {
            panic!("no record")
        };
        assert_eq!(back.assistant_text, r.assistant_text);
        assert_eq!(back.tool_calls, r.tool_calls);
        assert_eq!(back.provider.attempts, 0);
        assert_eq!(back.input_tokens, 0);
    }

    #[test]
    fn the_run_log_keeps_the_newest_jobs() {
        for i in 0..70 {
            log_decision(&format!("log-test-{i}"), json!({"i": i}));
        }
        assert!(decisions_for("log-test-0").is_empty());
        assert_eq!(decisions_for("log-test-69"), vec![json!({"i": 69})]);
        log_decision("", json!({}));
    }
}
