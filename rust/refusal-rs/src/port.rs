//! The Rust port of `src/meshpipeline/agents/intake/refusal.py` (`check`): what must never reach the user in an
//! intake refusal reply. `Refusal` and `settle` stay Python (a dataclass); this is the check they rest on.

#![forbid(unsafe_code)]

use serde_json::{Value, json};
use vocabulary_rs::port as vocab;

const MAX_CHARS: usize = 1400;

/// Python's type name for a value a dict's `.get` was asked of.
fn type_name(v: &Value) -> &'static str {
    match v {
        Value::Null => "NoneType",
        Value::Bool(_) => "bool",
        Value::Number(n) if n.is_f64() => "float",
        Value::Number(_) => "int",
        Value::String(_) => "str",
        Value::Array(_) => "list",
        Value::Object(m) if m.contains_key("$tuple") => "tuple",
        Value::Object(_) => "dict",
    }
}

/// Port of `check`: the problems with a refusal reply (empty, too long, naming another engine, asking nothing).
pub fn check(text: String, facts: Value) -> Result<Vec<String>, String> {
    let body = text.trim_matches(|c: char| c.is_whitespace() || ('\u{1C}'..='\u{1F}').contains(&c));
    if body.is_empty() {
        return Ok(vec!["empty".into()]);
    }
    let mut problems = Vec::new();
    let n = body.chars().count();
    if n > MAX_CHARS {
        problems.push(format!("too long ({n} > {MAX_CHARS})"));
    }
    let selected = match &facts {
        Value::Object(m) if type_name(&facts) == "dict" => {
            vocab::str_or_empty(m.get("selected_engine").unwrap_or(&Value::Null))?
        }
        other => {
            return Err(format!(
                "AttributeError: '{}' object has no attribute 'get'",
                type_name(other)
            ));
        }
    };
    for other in vocab::engines_named_in(body.to_owned(), selected)? {
        let name = vocab::to_display("mesh_engine".into(), json!(other))?;
        problems.push(format!("names another engine ({name})"));
    }
    // `"revise" not in body.lower()`: only ASCII letters lower into an ASCII run (İ's i is followed by its dot)
    if !body.to_ascii_lowercase().contains("revise") && !body.contains('?') {
        problems.push("asks the user nothing".into());
    }
    Ok(problems)
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn a_refusal_must_ask_and_name_no_other_engine() {
        let facts = json!({ "selected_engine": "snappy" });
        assert_eq!(
            check("  ".into(), facts.clone()).unwrap(),
            vec!["empty".to_owned()]
        );
        assert!(
            check("Shall I revise it?".into(), facts.clone())
                .unwrap()
                .is_empty()
        );
        assert_eq!(
            check("Use cfMesh instead.".into(), facts.clone())
                .unwrap()
                .len(),
            2
        );
        assert!(
            check("x?".into(), json!([]))
                .unwrap_err()
                .starts_with("AttributeError: 'list'")
        );
    }
}
