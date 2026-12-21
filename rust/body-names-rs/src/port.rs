//! The Rust port of `src/meshpipeline/contracts/body_names.py` (NOTE-52).

#![forbid(unsafe_code)]

use std::sync::LazyLock;

use engine_text_rs::port::{compile, found, translate};
use fancy_regex::Regex;
use ground_plane_rs::port::iterate;
use serde_json::{Map, Value, json};
use turn_rs::port::{at, is_mapping, joined, py_str};
use unit_clarification_rs::port::py_dict;
use vocabulary_rs::port::{str_or_empty, truthy};

macro_rules! rx {
    ($name:ident, $case:expr, $($pattern:expr),+) => {
        static $name: LazyLock<Regex> =
            LazyLock::new(|| compile(&translate(concat!($($pattern),+), $case)));
    };
}
rx!(
    JUNK_NAME,
    true,
    r"^(?:p|pt|part|body|solid|shape|component|comp|feature|brep|item|mesh|object|obj|unnamed|",
    r"default|copy|instance|occurrence|occ)?[\s_\-.#:]*\d*(?:\s*[(\[<]\d+[)\]>])?(?:\n?\z)"
);
rx!(PART_ID, false, r"^(?:Part_)?(\d+)(?:\n?\z)");
rx!(ID_SAID, true, r"^part[\s_]*\d+(?:\n?\z)");
rx!(ID_ONLY, false, r"^[A-Za-z]{0,2}(?:[_]|\d|(?!\w)(?s:.))+\z");

/// `" ".join(str(x or "").split())`.
fn said_text(x: &Value) -> Result<String, String> {
    Ok(joined(&str_or_empty(x)?))
}

/// Port of `readable` (`src/meshpipeline/contracts/body_names.py:16`).
pub fn readable(name: serde_json::Value) -> Result<String, String> {
    let n = said_text(&name)?;
    let letters = n.chars().filter(char::is_ascii_alphabetic).count();
    if letters < 3 || found(&JUNK_NAME, &n) || found(&ID_ONLY, &n) {
        return Ok(String::new());
    }
    Ok(n.chars().take(40).collect())
}

/// Port of `number` (`src/meshpipeline/contracts/body_names.py:26`).
pub fn number(bid: String) -> Result<String, String> {
    let caps = PART_ID.captures(&bid).ok().flatten();
    let digits = caps.and_then(|c| c.get(1).map(|m| m.as_str().to_owned()));
    Ok(digits.unwrap_or_default())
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
        let Some(names) = &names else { continue };
        let name = at(names, &key)?;
        if truthy(&name) {
            return Ok(name);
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
    let n = said_text(&name)?;
    Ok(n.is_empty() || found(&ID_SAID, &n))
}

/// Port of `of_spec` (`src/meshpipeline/contracts/body_names.py:69`).
pub fn of_spec(spec: Option<serde_json::Value>) -> Result<serde_json::Value, String> {
    let bodies = match spec.filter(is_mapping) {
        Some(spec) => at(&spec, "bodies")?,
        None => Value::Null,
    };
    let mut out = Map::new();
    if truthy(&bodies) && !is_mapping(&bodies) {
        let kind = ground_plane_rs::port::type_name(&bodies);
        return Err(format!(
            "AttributeError: '{kind}' object has no attribute 'items'"
        ));
    }
    for (k, v) in py_dict(&Some(bodies))? {
        if is_mapping(&v) {
            let name = at(&v, "name")?;
            if truthy(&name) && !is_id_said(name.clone())? {
                out.insert(py_str(&k)?, json!(py_str(&name)?));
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
    for r in rows.iter().filter(|r| is_mapping(r)) {
        let (id, name) = (at(r, "id")?, at(r, "name")?);
        if truthy(&id) && truthy(&name) {
            out.insert(py_str(&id)?, json!(py_str(&name)?));
        }
    }
    Ok(Value::Object(out))
}

#[cfg(test)]
mod tests {
    use super::*;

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
