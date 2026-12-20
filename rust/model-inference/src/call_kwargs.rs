//! `adapters/model_inference/call_kwargs.py`: a role's neutral sampling intent, and its translation into
//! the chat-completions parameters deepinfra and deepseek accept.

use serde_json::{Map, Value, json};

use crate::errors::CallError;
use crate::model_routing::RouteTarget;
use crate::settings::Settings;

#[derive(Clone, Debug, PartialEq)]
pub struct SamplingSpec {
    pub max_tokens: i64,
    pub temperature: Option<f64>,
    pub top_p: Option<f64>,
    pub min_p: Option<f64>,
    pub top_k: Option<i64>,
    pub presence_penalty: Option<f64>,
    pub stream: bool,
    pub thinking_off: bool,
    pub cache_key: String,
    pub effort: String,
    pub cache_ttl: String,
    pub hard_max_tokens: bool,
    pub thinking_display: String,
}

impl SamplingSpec {
    pub fn new(max_tokens: i64) -> Self {
        SamplingSpec {
            max_tokens,
            temperature: None,
            top_p: None,
            min_p: None,
            top_k: None,
            presence_penalty: None,
            stream: false,
            thinking_off: false,
            cache_key: String::new(),
            effort: String::new(),
            cache_ttl: String::new(),
            hard_max_tokens: false,
            thinking_display: String::new(),
        }
    }
}

/// `spec_for(role)`.
pub fn spec_for(role: &str, s: &Settings) -> Result<SamplingSpec, CallError> {
    let p = &s.providers;
    let spec = match role {
        "builder" => SamplingSpec {
            temperature: Some(s.builder.temperature),
            top_p: Some(s.builder.top_p),
            min_p: Some(s.builder.min_p),
            stream: true,
            effort: p.builder_effort.clone(),
            ..SamplingSpec::new(s.builder.max_tokens)
        },
        "planner" => SamplingSpec {
            temperature: Some(s.planner.temperature),
            top_p: Some(s.planner.top_p),
            min_p: Some(s.planner.min_p),
            stream: true,
            effort: p.planner_effort.clone(),
            cache_ttl: p.planner_cache_ttl.clone(),
            thinking_display: p.engineer_thinking_display.clone(),
            ..SamplingSpec::new(s.planner.max_tokens)
        },
        "visual_reviewer" | "shell_fixer" => SamplingSpec {
            temperature: Some(s.reviewer.temperature),
            top_p: Some(s.reviewer.top_p),
            top_k: Some(s.reviewer.top_k),
            presence_penalty: Some(s.reviewer.presence_penalty),
            stream: true,
            effort: if role == "shell_fixer" {
                p.shell_fixer_effort.clone()
            } else {
                p.visual_reviewer_effort.clone()
            },
            ..SamplingSpec::new(s.reviewer.max_tokens)
        },
        "intake" => SamplingSpec {
            temperature: Some(s.intake.temperature),
            min_p: Some(s.intake.min_p),
            thinking_off: true,
            effort: p.intake_effort.clone(),
            ..SamplingSpec::new(s.intake.max_tokens)
        },
        "summarizer" => SamplingSpec {
            temperature: Some(p.search_summarizer_temperature),
            thinking_off: true,
            effort: p.search_summarizer_effort.clone(),
            ..SamplingSpec::new(p.search_summarizer_max_tokens)
        },
        _ => {
            return Err(CallError::key_error(&format!(
                "no sampling spec for role {}; roles that have one: ['builder', 'intake', \
                 'planner', 'shell_fixer', 'summarizer', 'visual_reviewer']",
                py_compat::repr_str(role)
            )));
        }
    };
    Ok(spec)
}

/// `kwargs_for(target, spec)` for deepinfra and deepseek: the body fields, `extra_body` merged in.
pub fn kwargs_for(
    target: &RouteTarget,
    spec: &SamplingSpec,
) -> Result<Map<String, Value>, CallError> {
    if !matches!(target.provider.as_str(), "deepinfra" | "deepseek") {
        return Err(CallError::key_error(&format!(
            "no call-kwargs builder for provider {}; providers that have one: ['deepinfra', \
             'deepseek']",
            py_compat::repr_str(&target.provider)
        )));
    }
    let mut kw = Map::new();
    kw.insert("model".into(), json!(target.model));
    if let Some(t) = spec.temperature {
        kw.insert("temperature".into(), json!(t));
    }
    kw.insert("max_tokens".into(), json!(spec.max_tokens));
    if let Some(t) = spec.top_p {
        kw.insert("top_p".into(), json!(t));
    }
    if let Some(t) = spec.presence_penalty {
        kw.insert("presence_penalty".into(), json!(t));
    }
    if spec.stream {
        kw.insert("stream".into(), json!(true));
        kw.insert("stream_options".into(), json!({"include_usage": true}));
    }
    // extra_body: not top-level OpenAI fields, merged into the body by the SDK
    if spec.thinking_off {
        kw.insert("thinking".into(), json!({"type": "disabled"}));
    }
    if let Some(m) = spec.min_p {
        kw.insert("min_p".into(), json!(m));
    }
    if let Some(k) = spec.top_k {
        kw.insert("top_k".into(), json!(k));
    }
    Ok(kw)
}
