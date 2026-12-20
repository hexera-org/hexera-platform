//! The Rust port of `src/meshpipeline/contracts/body_names.py` (NOTE-52).

#![forbid(unsafe_code)]

use fancy_regex::Regex;
use py_compat::{Mapping, collapse_ws, head, iterate, to_str, truthy, type_name};
use py_re::re_pattern;
use serde_json::{Map, Value};
use std::sync::OnceLock;

const JUNK_NAME: &str = concat!(
    r"^(?:p|pt|part|body|solid|shape|component|comp|feature|brep|item|mesh|object|obj|unnamed|",
    r"default|copy|instance|occurrence|occ)?[\s_\-.#:]*\d*(?:\s*[(\[<]\d+[)\]>])?$"
);
const PART_ID: &str = r"^(?:Part_)?(\d+)$";
const ID_SAID: &str = r"^part[\s_]*\d+$";
const ID_ONLY: &str = r"[A-Za-z]{0,2}[\d\W_]+";

/// The four patterns, compiled once with Python `re` semantics.
struct Patterns {
    junk: Regex,
    part_id: Regex,
    id_said: Regex,
    id_only: Regex,
}

fn patterns() -> Result<&'static Patterns, String> {
    static P: OnceLock<Result<Patterns, String>> = OnceLock::new();
    let compile =
        |p: &str, ic: bool| Regex::new(&re_pattern(p, ic)).map_err(|e| format!("re.error: {e}"));
    P.get_or_init(|| {
        Ok(Patterns {
            junk: compile(JUNK_NAME, true)?,
            part_id: compile(PART_ID, false)?,
            id_said: compile(ID_SAID, true)?,
            id_only: compile(&format!("^(?:{ID_ONLY})\\z"), false)?,
        })
    })
    .as_ref()
    .map_err(Clone::clone)
}

fn found(rx: &Regex, s: &str) -> Result<bool, String> {
    rx.is_match(s).map_err(|e| format!("RuntimeError: {e}"))
}

/// `" ".join(str(x or "").split())`.
fn said_text(x: &Value) -> String {
    if truthy(x) {
        collapse_ws(&to_str(x))
    } else {
        String::new()
    }
}

/// Port of `readable` (`src/meshpipeline/contracts/body_names.py:16`).
pub fn readable(name: serde_json::Value) -> Result<String, String> {
    let p = patterns()?;
    let n = said_text(&name);
    let letters = n.chars().filter(char::is_ascii_alphabetic).count();
    if letters < 3 || found(&p.junk, &n)? || found(&p.id_only, &n)? {
        return Ok(String::new());
    }
    Ok(head(&n, 40))
}

/// Port of `number` (`src/meshpipeline/contracts/body_names.py:26`).
pub fn number(bid: String) -> Result<String, String> {
    let caps = patterns()?
        .part_id
        .captures(&bid)
        .map_err(|e| format!("RuntimeError: {e}"))?;
    Ok(caps
        .and_then(|c| c.get(1))
        .map(|m| m.as_str().to_owned())
        .unwrap_or_default())
}

/// Port of `name_in` (`src/meshpipeline/contracts/body_names.py:32`).
pub fn name_in(bid: String, names: Option<serde_json::Value>) -> Result<serde_json::Value, String> {
    let names = names.filter(truthy);
    let k = number(bid.clone())?;
    let part = if k.is_empty() {
        String::new()
    } else {
        format!("Part_{k}")
    };
    for key in [bid, k, part] {
        if key.is_empty() {
            continue;
        }
        let Some(n) = names.as_ref() else { continue };
        let m = Mapping::of(n).ok_or_else(|| {
            format!(
                "AttributeError: '{}' object has no attribute 'get'",
                type_name(n)
            )
        })?;
        if let Some(v) = m.get(&key).filter(|v| truthy(v)) {
            return Ok(v.clone());
        }
    }
    Ok(Value::Null)
}

/// Port of `said` (`src/meshpipeline/contracts/body_names.py:43`).
pub fn said(bid: String, names: Option<serde_json::Value>, one: bool) -> Result<String, String> {
    let own = readable(name_in(bid.clone(), names)?)?;
    if !own.is_empty() {
        return Ok(own);
    }
    if one {
        return Ok("your part".into());
    }
    let k = number(bid.clone())?;
    Ok(if k.is_empty() {
        bid
    } else {
        format!("part {k}")
    })
}

/// Port of `listed` (`src/meshpipeline/contracts/body_names.py:55`).
pub fn listed(
    ids: Vec<String>,
    names: Option<serde_json::Value>,
    one: bool,
) -> Result<String, String> {
    let got = ids
        .into_iter()
        .map(|i| said(i, names.clone(), one))
        .collect::<Result<Vec<_>, _>>()?;
    Ok(match got.as_slice() {
        [] => String::new(),
        [only] => only.clone(),
        [rest @ .., last] => format!("{} and {last}", rest.join(", ")),
    })
}

/// Port of `is_id_said` (`src/meshpipeline/contracts/body_names.py:63`).
pub fn is_id_said(name: serde_json::Value) -> Result<bool, String> {
    let n = said_text(&name);
    Ok(n.is_empty() || found(&patterns()?.id_said, &n)?)
}

/// Port of `of_spec` (`src/meshpipeline/contracts/body_names.py:69`).
pub fn of_spec(spec: Option<serde_json::Value>) -> Result<serde_json::Value, String> {
    let bodies = spec
        .as_ref()
        .and_then(Mapping::of)
        .and_then(|m| m.get("bodies"))
        .filter(|b| truthy(b));
    let mut out = Map::new();
    if let Some(b) = bodies {
        let m = Mapping::of(b).ok_or_else(|| {
            format!(
                "AttributeError: '{}' object has no attribute 'items'",
                type_name(b)
            )
        })?;
        for (k, v) in m.items() {
            let name = Mapping::of(v).and_then(|vm| vm.get("name"));
            if let Some(name) = name.filter(|n| truthy(n))
                && !is_id_said(name.clone())?
            {
                out.insert(to_str(&k), Value::String(to_str(name)));
            }
        }
    }
    Ok(Value::Object(out))
}

/// Port of `of_rows` (`src/meshpipeline/contracts/body_names.py:76`).
pub fn of_rows(rows: Option<serde_json::Value>) -> Result<serde_json::Value, String> {
    let rows = match rows.filter(truthy) {
        Some(r) => iterate(&r)?,
        None => Vec::new(),
    };
    let mut out = Map::new();
    for r in rows {
        let Some(m) = Mapping::of(&r) else { continue };
        if let (Some(id), Some(name)) = (
            m.get("id").filter(|v| truthy(v)),
            m.get("name").filter(|v| truthy(v)),
        ) {
            out.insert(to_str(id), Value::String(to_str(name)));
        }
    }
    Ok(Value::Object(out))
}

#[cfg(test)]
mod tests {
    use super::*;
    use serde_json::json;

    #[test]
    fn readable_keeps_names_and_drops_ids() {
        assert_eq!(readable(json!("Bolt  M8")).unwrap(), "Bolt M8");
        for junk in ["p5 (3)", "Body1", "Solid_12", "PART 7", "ab12", "", "x"] {
            assert_eq!(readable(json!(junk)).unwrap(), "", "{junk}");
        }
    }

    #[test]
    fn number_and_names() {
        assert_eq!(number("Part_6".into()).unwrap(), "6");
        assert_eq!(number("6\n".into()).unwrap(), "6");
        assert_eq!(number("Part_x".into()).unwrap(), "");
        let names = json!({"6": "Block"});
        assert_eq!(
            name_in("Part_6".into(), Some(names.clone())).unwrap(),
            json!("Block")
        );
        assert_eq!(
            said("Part_6".into(), Some(names.clone()), false).unwrap(),
            "Block"
        );
        assert_eq!(said("Part_3".into(), None, false).unwrap(), "part 3");
        assert_eq!(said("Part_3".into(), None, true).unwrap(), "your part");
        assert_eq!(
            listed(
                vec!["6".into(), "Part_9".into(), "x".into()],
                Some(names),
                false
            )
            .unwrap(),
            "Block, part 9 and x"
        );
        assert!(name_in("6".into(), Some(json!([1]))).is_err());
    }

    #[test]
    fn spec_and_rows() {
        let spec = json!({"bodies": {"1": {"name": "Rail"}, "2": {"name": "part 2"}, "3": {}}});
        assert_eq!(of_spec(Some(spec)).unwrap(), json!({"1": "Rail"}));
        let rows = vec![
            json!({"id": 4, "name": "Pin"}),
            json!({"id": "", "name": "x"}),
            json!(5),
        ];
        assert_eq!(of_rows(Some(json!(rows))).unwrap(), json!({"4": "Pin"}));
        assert_eq!(of_rows(Some(json!({}))).unwrap(), json!({}));
        assert!(of_rows(Some(json!(true))).is_err());
        assert!(is_id_said(json!("Part_6")).unwrap());
        assert!(!is_id_said(json!("Rail")).unwrap());
    }
}
