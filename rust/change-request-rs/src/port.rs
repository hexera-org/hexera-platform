//! The Rust port of `src/meshpipeline/application/change_request.py` `changed_from` (RESULT-8):
//! the finished run a change run was made from. The rest of the module stays in Python until a
//! ported route calls it.

#![forbid(unsafe_code)]

use py_compat::{iterate, marker, to_str, truthy};
use regex::Regex;
use serde_json::{Map, Value};

/// `CHANGE_BRIEF_HEAD`.
const CHANGE_BRIEF_HEAD: &str = "CHANGE ASKED ON THE PREVIOUS RESULT (job ";

fn mapping(v: &Value) -> Option<&Map<String, Value>> {
    match v {
        Value::Object(m) if marker(v).is_none() => Some(m),
        _ => None,
    }
}

/// Port of `changed_from` (`src/meshpipeline/application/change_request.py:329`).
pub fn changed_from(payload: Option<Value>, own_id: String) -> Result<Option<String>, String> {
    let empty = Map::new();
    let p = payload.as_ref().and_then(mapping).unwrap_or(&empty);
    let mut stamps = Vec::new();
    if let Some(notes) = p.get("user_notes").filter(|n| truthy(n)) {
        for n in iterate(notes)? {
            if let Some(m) = mapping(&n) {
                stamps.push(
                    m.get("change_of")
                        .filter(|v| truthy(v))
                        .map_or_else(String::new, to_str),
                );
            }
        }
    }
    let of = stamps
        .iter()
        .rev()
        .find(|s| !s.is_empty())
        .cloned()
        .unwrap_or_default();
    let brief = p
        .get("review_brief_txt")
        .filter(|v| truthy(v))
        .map_or_else(String::new, to_str);
    let pattern = format!(
        "{}([0-9a-fA-F-]{{1,8}})\\)",
        regex::escape(CHANGE_BRIEF_HEAD)
    );
    let re = Regex::new(&pattern).map_err(|e| format!("re.error: {e}"))?;
    let last_head = re
        .captures_iter(&brief)
        .filter_map(|c| c.get(1))
        .last()
        .map(|m| m.as_str().to_owned());
    let Some(head) = last_head else {
        return Ok(None);
    };
    if of.is_empty() || !of.starts_with(&head) || of == own_id {
        return Ok(None);
    }
    Ok(Some(of))
}

#[cfg(test)]
mod tests {
    use super::*;
    use serde_json::json;

    #[test]
    fn a_change_run_names_the_run_it_changed() {
        let p = json!({"user_notes": [{"change_of": "abcd1234-ef"}, "x"],
                       "review_brief_txt": "CHANGE ASKED ON THE PREVIOUS RESULT (job abcd1234): finer"});
        assert_eq!(
            changed_from(Some(p.clone()), String::new()).unwrap(),
            Some("abcd1234-ef".into())
        );
        assert_eq!(changed_from(Some(p), "abcd1234-ef".into()).unwrap(), None);
        assert_eq!(changed_from(None, String::new()).unwrap(), None);
    }
}
