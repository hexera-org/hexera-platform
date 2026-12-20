//! `adapters/inference_telemetry/pricing.py`: token counts to a cost estimate from the declared prices.

use std::collections::BTreeSet;
use std::sync::{Mutex, OnceLock};

use crate::errors::CallError;
use crate::settings::{self, ConfigError};

/// (input, output, cached input) USD per 1M tokens.
pub const PRICES: [(&str, (f64, f64, f64)); 14] = [
    ("deepinfra:zai-org/GLM-5.2", (0.93, 3.00, 0.18)),
    (
        "deepinfra:Qwen/Qwen3-VL-235B-A22B-Instruct",
        (0.20, 0.88, 0.11),
    ),
    (
        "deepinfra:Qwen/Qwen3-VL-235B-A22B-Thinking",
        (0.45, 3.49, 0.45),
    ),
    ("deepinfra:deepseek-ai/DeepSeek-V4-Pro", (1.30, 2.60, 0.10)),
    (
        "deepinfra:deepseek-ai/DeepSeek-V4-Flash",
        (0.09, 0.18, 0.018),
    ),
    ("deepinfra:deepseek-ai/DeepSeek-V3.2", (0.26, 0.38, 0.13)),
    ("deepinfra:zai-org/GLM-4.7-Flash", (0.06, 0.40, 0.01)),
    ("deepseek:deepseek-v4-pro", (0.435, 0.87, 0.003625)),
    ("deepseek:deepseek-v4-flash", (0.14, 0.28, 0.0028)),
    ("openai:gpt-6-astra", (10.00, 50.00, 1.00)),
    ("openai:gpt-5.6-sol", (4.00, 20.00, 0.40)),
    ("openai:gpt-5.6-terra", (2.00, 12.00, 0.20)),
    ("openai:gpt-5.6-luna", (0.20, 1.20, 0.02)),
    ("anthropic:claude-opus-5-5", (4.00, 20.00, 0.20)),
];

/// (short-TTL write, long-TTL write) USD per 1M tokens.
pub const CACHE_WRITE_PRICES: [(&str, (f64, f64)); 2] = [
    ("openai:gpt-6-astra", (12.50, 25.00)),
    ("anthropic:claude-opus-5-5", (5.00, 8.00)),
];

pub const CACHE_WRITE_UNPRICED: [&str; 3] = [
    "openai:gpt-5.6-sol",
    "openai:gpt-5.6-terra",
    "openai:gpt-5.6-luna",
];

const TARGET: &str = "meshpipeline.adapters.inference_telemetry.pricing";

fn warned() -> &'static Mutex<BTreeSet<String>> {
    static W: OnceLock<Mutex<BTreeSet<String>>> = OnceLock::new();
    W.get_or_init(|| Mutex::new(BTreeSet::new()))
}

fn first_warning(key: &str) -> bool {
    warned()
        .lock()
        .unwrap_or_else(|p| p.into_inner())
        .insert(key.to_owned())
}

fn config_to_call(e: ConfigError) -> CallError {
    CallError::other(e.class, e.message)
}

/// `_declared_price`: the override, else the table, else None (a free model is `(0, 0, 0)`, never None).
pub fn declared_price(provider: &str, model: &str) -> Result<Option<(f64, f64, f64)>, CallError> {
    let key = format!("{provider}:{model}");
    let overrides = settings::price_overrides().map_err(config_to_call)?;
    if let Some((_, p)) = overrides.iter().find(|(k, _)| *k == key) {
        return Ok(Some(*p));
    }
    Ok(PRICES.iter().find(|(k, _)| *k == key).map(|(_, p)| *p))
}

/// `require_price`: the price, or `UnpricedModel` naming MODEL_PRICE_OVERRIDES.
pub fn require_price(provider: &str, model: &str) -> Result<(f64, f64, f64), CallError> {
    match declared_price(provider, model)? {
        Some(p) => Ok(p),
        None => Err(CallError::other(
            "UnpricedModel",
            format!(
                "no price is declared for {provider}:{model}, so its spend cannot be metered or \
                 capped; refusing to call it. Add '{provider}:{model}=<in>,<out>,<cached>' (USD per \
                 1M tokens) to MODEL_PRICE_OVERRIDES once the provider's price is confirmed."
            ),
        )),
    }
}

/// `price_for`: the price, or `(0, 0, 0)` with a once-per-model warning.
pub fn price_for(provider: &str, model: &str) -> Result<(f64, f64, f64), CallError> {
    let key = format!("{provider}:{model}");
    if let Some(p) = declared_price(provider, model)? {
        return Ok(p);
    }
    if first_warning(&key) {
        log::warn!(
            target: TARGET,
            "no verified price for {key} - cost telemetry for it will report 0.0. Add \
             '{key}=<in>,<out>,<cached>' (per 1M tokens) to MODEL_PRICE_OVERRIDES once the \
             provider's price is confirmed."
        );
    }
    Ok((0.0, 0.0, 0.0))
}

pub fn cache_write_prices(provider: &str, model: &str) -> Option<(f64, f64)> {
    let key = format!("{provider}:{model}");
    CACHE_WRITE_PRICES
        .iter()
        .find(|(k, _)| *k == key)
        .map(|(_, p)| *p)
}

/// `unpriced_route_models(extra)`: configured role targets (and `extra` keys) with no declared price.
pub fn unpriced_route_models(extra: &[&str]) -> Result<Vec<String>, CallError> {
    let mut keys: BTreeSet<String> = settings::configured_route_targets()
        .map_err(config_to_call)?
        .into_iter()
        .map(|(_, _, p, m)| format!("{p}:{m}"))
        .collect();
    keys.extend(extra.iter().map(|s| (*s).to_owned()));
    let mut out = Vec::new();
    for k in keys {
        let (p, m) = k.split_once(':').unwrap_or((k.as_str(), ""));
        if declared_price(p, m)?.is_none() {
            out.push(k.clone());
        }
    }
    Ok(out)
}

/// The token counts a cost is estimated from.
#[derive(Clone, Copy, Debug, Default, PartialEq, Eq)]
pub struct Tokens {
    pub input_tokens: i64,
    pub output_tokens: i64,
    pub cached_input_tokens: i64,
    pub cache_write_tokens: i64,
    pub cache_write_30m_tokens: i64,
}

/// `estimate_cost`.
pub fn estimate_cost(provider: &str, model: &str, t: Tokens) -> Result<f64, CallError> {
    let (p_in, p_out, p_cached) = price_for(provider, model)?;
    let key = format!("{provider}:{model}");
    let mut writes = cache_write_prices(provider, model);
    if t.cache_write_tokens != 0 && writes.is_none() {
        if CACHE_WRITE_UNPRICED.contains(&key.as_str()) && first_warning(&format!("cw:{key}")) {
            log::warn!(
                target: TARGET,
                "{key} reported {} cache-write tokens and has no confirmed cache-write price: \
                 billing them at the input rate, which UNDER-counts spend. Add its write rate to \
                 _CACHE_WRITE_PRICES.",
                t.cache_write_tokens
            );
        }
        writes = Some((p_in, p_in));
    }
    let w30 = t.cache_write_30m_tokens.min(t.cache_write_tokens);
    let w_other = t.cache_write_tokens - w30;
    let (p30, p12) = writes.unwrap_or((p_in, p_in));
    let fresh = (t.input_tokens - t.cached_input_tokens - t.cache_write_tokens).max(0);
    Ok((fresh as f64 * p_in
        + t.cached_input_tokens as f64 * p_cached
        + w30 as f64 * p30
        + w_other as f64 * p12
        + t.output_tokens as f64 * p_out)
        / 1e6)
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn astra_with_cache_writes() {
        // python: estimate_cost("openai", "gpt-6-astra", input_tokens=2000, output_tokens=300,
        //         cached_input_tokens=500, cache_write_tokens=800, cache_write_30m_tokens=600)
        let c = estimate_cost(
            "openai",
            "gpt-6-astra",
            Tokens {
                input_tokens: 2000,
                output_tokens: 300,
                cached_input_tokens: 500,
                cache_write_tokens: 800,
                cache_write_30m_tokens: 600,
            },
        )
        .unwrap();
        assert_eq!(c, 0.035);
        assert_eq!(
            estimate_cost("x", "unknown", Tokens::default()).unwrap(),
            0.0
        );
    }
}
