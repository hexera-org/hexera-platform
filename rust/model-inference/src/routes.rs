//! `adapters/model_inference/routes.py`: the route table and the questions asked of it (which providers
//! are enabled, which credentials are missing, which models are unpriced, the startup summary).

use std::collections::BTreeSet;

use crate::errors::CallError;
use crate::model_routing::ModelRoute;
use crate::pricing;
use crate::settings::{self, Settings};

/// `all_routes()`: role -> route, in `_collect`'s order.
pub fn all_routes(s: &Settings) -> Vec<(String, ModelRoute)> {
    [
        &s.builder.route,
        &s.planner.route,
        &s.reviewer.route,
        &s.intake.route,
        &s.summarizer_route,
        &s.shell_fixer_route,
    ]
    .into_iter()
    .map(|r| (r.role.clone(), r.clone()))
    .collect()
}

/// `domain_budget(domain_key)`: the MODEL_DOMAIN_BUDGETS entry, else the largest declared budget, else
/// MODEL_DEFAULT_CONCURRENCY_BUDGET.
pub fn domain_budget(domain_key: &str, s: &Settings) -> Result<i64, settings::ConfigError> {
    if let Some((_, n)) = settings::domain_budgets()?
        .into_iter()
        .find(|(k, _)| k == domain_key)
    {
        return Ok(n);
    }
    let declared = all_routes(s)
        .into_iter()
        .filter(|(_, r)| {
            r.primary.domain().key() == domain_key
                || r.standby
                    .as_ref()
                    .is_some_and(|sb| sb.domain().key() == domain_key)
        })
        .map(|(_, r)| r.concurrency_budget)
        .max();
    if let Some(m) = declared {
        return Ok(m);
    }
    crate::py::int(&settings::optional_env(
        "MODEL_DEFAULT_CONCURRENCY_BUDGET",
        "8",
    ))
    .map_err(|m| settings::ConfigError {
        class: "ValueError",
        message: m,
    })
}

fn sorted_routes(s: &Settings) -> Vec<(String, ModelRoute)> {
    let mut v = all_routes(s);
    v.sort_by(|a, b| a.0.cmp(&b.0));
    v
}

/// `domain_map()`: quota domain -> the roles in it.
pub fn domain_map(s: &Settings) -> Vec<(String, Vec<String>)> {
    let mut out: Vec<(String, Vec<String>)> = Vec::new();
    let mut add = |k: String, v: String| match out.iter_mut().find(|(x, _)| *x == k) {
        Some(slot) => slot.1.push(v),
        None => out.push((k, vec![v])),
    };
    for (role, route) in sorted_routes(s) {
        add(route.primary.domain().key(), role.clone());
        if let Some(sb) = &route.standby {
            add(sb.domain().key(), format!("{role}(standby)"));
        }
    }
    out
}

fn ljust(s: &str, width: usize) -> String {
    let n = s.chars().count();
    if n >= width {
        s.to_owned()
    } else {
        format!("{s}{}", " ".repeat(width - n))
    }
}

/// `summary()`: the startup report.
pub fn summary(s: &Settings) -> Result<String, settings::ConfigError> {
    let mut lines =
        vec!["  Model routes (role -> provider/model, budget is per QUOTA DOMAIN):".to_owned()];
    for (role, route) in sorted_routes(s) {
        let sb = route
            .standby
            .as_ref()
            .map_or_else(String::new, |t| format!(" standby={}", t.label()));
        lines.push(format!(
            "    {} {}{sb}",
            ljust(&role, 16),
            route.primary.label()
        ));
    }
    lines.push("  Quota domains (roles sharing a domain share one ceiling + circuit):".to_owned());
    let mut map = domain_map(s);
    map.sort_by(|a, b| a.0.cmp(&b.0));
    for (key, roles) in map {
        lines.push(format!(
            "    {} budget={} <- {}",
            ljust(&key, 50),
            ljust(&domain_budget(&key, s)?.to_string(), 4),
            roles.join(", ")
        ));
    }
    Ok(lines.join("\n"))
}

/// `enabled_llm_providers()`.
pub fn enabled_llm_providers(s: &Settings) -> BTreeSet<String> {
    let mut p = BTreeSet::new();
    for (_, r) in all_routes(s) {
        p.insert(r.primary.provider.clone());
        if let Some(sb) = &r.standby {
            p.insert(sb.provider.clone());
        }
    }
    p
}

/// `missing_provider_credentials()`.
pub fn missing_provider_credentials(s: &Settings) -> Vec<String> {
    let mut missing = Vec::new();
    for prov in enabled_llm_providers(s) {
        if let Some((env, value)) = s.providers.key_for(&prov)
            && value.is_empty()
        {
            missing.push(format!("{prov} inference (set {env})"));
        }
    }
    let p = &s.providers;
    if p.web_search_enabled && p.web_search_provider == "tavily" && p.tavily_api_key.is_empty() {
        missing.push("tavily web search (set TAVILY_API_KEY)".to_owned());
    }
    missing
}

/// `unpriced_role_models()`.
pub fn unpriced_role_models() -> Result<Vec<String>, CallError> {
    pricing::unpriced_route_models(&[])
}

/// `unpriced_proposer_models()`.
pub fn unpriced_proposer_models() -> Result<Vec<String>, CallError> {
    let chain = crate::contract::REPAIR_V4_PROPOSE_ROUTES;
    Ok(pricing::unpriced_route_models(&chain)?
        .into_iter()
        .filter(|k| chain.contains(&k.as_str()))
        .collect())
}
