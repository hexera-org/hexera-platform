//! The Rust port of `src/meshpipeline/application/part_matches_asks.py`: every ask the notes' reader holds, as the run
//! will meet it (applied as a setting, never taken by this kind of mesh, no setting of ours, refused by the checks),
//! and the kind of FEA mesh the part check settled (application/shell_check.wants_shell, with no messages).

#![forbid(unsafe_code)]

use notes_rules_rs::port::rules::NOT_MESH_DEFAULT;
use serde_json::{Map, Value, json};
use turn_rs::port::{at, at_or, is_mapping, items, number, py_str, str_or_empty, text_at};
use vocabulary_rs::port::truthy;

type R<T> = Result<T, String>;

/// application/part_matches_notes: the route of a flow mesh, and how each ask is met.
const ROUTE_CFD: &str = "cfd";
const ASK_SET: &str = "set";
const ASK_NOT_HERE: &str = "not_here";
const ASK_NO_SETTING: &str = "no_setting";
const ASK_DROPPED: &str = "dropped";
const NO_SETTING_WHY: &str = "no mesh setting matches it, so the mesh is built without it";
/// engines/notes_said `HERE_KEY`; application/geometry_check `MESH_AS_KEY`.
const HERE_KEY: &str = "mesh_as";
const MESH_AS_KEY: &str = "mesh_as_words";

/// `str.isspace()` of one character.
fn space(c: char) -> bool {
    c.is_whitespace() || ('\u{1c}'..='\u{1f}').contains(&c)
}

/// `str.strip()`.
fn strip(s: &str) -> &str {
    s.trim_matches(space)
}

/// `key in v` of a mapping.
fn has(v: &Value, key: &str) -> bool {
    turn_rs::port::dicts::items_of(v)
        .is_some_and(|m| m.iter().any(|(k, _)| k.as_str() == Some(key)))
}

/// `v[key]`: Python's KeyError for a key that is not there.
fn item(v: &Value, key: &str) -> R<Value> {
    if has(v, key) {
        at(v, key)
    } else {
        Err(format!("KeyError: '{key}'"))
    }
}

/// `_QUOTED_SPAN.search(text).group(1)`: the words between the first pair of quotes, or "".
fn quoted_span(text: &str) -> String {
    let cs: Vec<char> = text.chars().collect();
    for (i, c) in cs.iter().enumerate() {
        if !matches!(c, '"' | '\u{201c}') {
            continue;
        }
        let close = cs[i + 1..]
            .iter()
            .position(|c| matches!(c, '"' | '\u{201d}'));
        if let Some(n) = close.filter(|n| *n > 0) {
            return cs[i + 1..i + 1 + n].iter().collect();
        }
    }
    String::new()
}

/// `re.sub(r":\s*not applied\.?$", "", text)` of a stripped text.
fn without_not_applied(text: &str) -> String {
    for (i, _) in text.match_indices(':') {
        let rest = text[i + 1..].trim_start_matches(space);
        if matches!(rest, "not applied" | "not applied.") {
            return text[..i].to_owned();
        }
    }
    text.to_owned()
}

/// Port of `mesh_kind` (`src/meshpipeline/application/part_matches_asks.py:25`).
pub fn mesh_kind(check: Option<Value>) -> Result<String, String> {
    let settled = || -> R<bool> {
        let facts = at_or(&check.clone().unwrap_or_default(), "facts")?;
        let got = at_or(&facts, MESH_AS_KEY)?;
        let value = if got.is_object() && is_mapping(&got) {
            at(&got, "value")?
        } else {
            json!("")
        };
        Ok(mesh_as_table_rs::port::mesh_as_answer(value)? == "shell")
    };
    Ok(if settled().unwrap_or(false) {
        "shell"
    } else {
        ""
    }
    .to_owned())
}

/// Port of `reader_asks` (`src/meshpipeline/application/part_matches_asks.py:34`).
///
/// `here` defaults to `""` in the source.
pub fn reader_asks(sec: Option<Value>, route: String, here: String) -> Result<Vec<Value>, String> {
    let sec = sec.unwrap_or_default();
    if !is_mapping(&sec) || at(&sec, "status")? != "used" {
        return Ok(Vec::new());
    }
    let req = at(&sec, "requirements")?;
    let req = if truthy(&req) { req } else { json!({}) };
    let flow = route == ROUTE_CFD;
    let kind = if here.is_empty() {
        text_at(&sec, HERE_KEY)?
    } else {
        here
    };
    let mut out = Vec::new();
    for r in items(&at(&req, "rows")?)? {
        if !is_mapping(&r) || strip(&text_at(&r, "asked")?).is_empty() {
            continue;
        }
        let from = if has(&r, "from") {
            at(&r, "from")?
        } else {
            json!("notes")
        };
        if from != "notes" || at(&r, "proposed")? == json!(true) {
            continue;
        }
        let field = text_at(&r, "field")?;
        let why = notes_said_rs::port::not_on_route(
            field.clone(),
            if flow { "flow" } else { "fea" }.into(),
            Some(if flow { String::new() } else { kind.clone() }),
            Some(r.clone()),
            Some(req.clone()),
        )?;
        let whole = if field == "global" {
            at_or(&at(&req, "sizes")?, "global_mm")?
        } else {
            Value::Null
        };
        let mut ask = Map::new();
        ask.insert("what".into(), json!(py_str(&item(&r, "asked")?)?));
        ask.insert("quote".into(), json!(text_at(&r, "quote")?));
        ask.insert("field".into(), json!(field));
        let how = if why.is_empty() {
            ASK_SET
        } else {
            ASK_NOT_HERE
        };
        ask.insert("how".into(), json!(how));
        if !why.is_empty() {
            ask.insert("why".into(), json!(why));
        }
        if is_number(&whole) && positive(&whole) {
            ask.insert(
                "mm".into(),
                notes_rules_rs::port::rules::num(number(&whole)?),
            );
        }
        out.push(Value::Object(ask));
    }
    for d in items(&at(&sec, "dropped")?)? {
        let text = strip(&str_or_empty(&d)?).to_owned();
        if !text.is_empty() {
            out.push(
                json!({"what": text, "quote": quoted_span(&text), "how": ASK_DROPPED,
                            "why": without_not_applied(&text)}),
            );
        }
    }
    for q in items(&at(&sec, "not_applied")?)? {
        if !strip(&str_or_empty(&q)?).is_empty() {
            let q = py_str(&q)?;
            out.push(json!({"what": q, "quote": q, "how": ASK_NO_SETTING, "why": NO_SETTING_WHY}));
        }
    }
    for e in items(&at(&req, "not_mesh")?)? {
        if is_mapping(&e) && !strip(&text_at(&e, "quote")?).is_empty() {
            let q = py_str(&item(&e, "quote")?)?;
            let instead = at(&e, "instead")?;
            let why = if truthy(&instead) {
                py_str(&instead)?
            } else {
                NOT_MESH_DEFAULT.to_owned()
            };
            out.push(json!({"what": q, "quote": q, "how": ASK_NOT_HERE, "why": why}));
        }
    }
    Ok(out)
}

/// `v > 0` of a number (an int past a float's range by its sign: `float()` of it is not taken unless it is over 0).
fn positive(v: &Value) -> bool {
    match turn_rs::port::dicts::marker(v) {
        Some(("$int", Value::String(digits))) => {
            !digits.starts_with('-') && !digits.trim_start_matches('0').is_empty()
        }
        _ => number(v).is_ok_and(|x| x > 0.0),
    }
}

/// `isinstance(v, (int, float)) and not isinstance(v, bool)`.
fn is_number(v: &Value) -> bool {
    matches!(ground_plane_rs::port::type_name(v), "int" | "float")
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn the_quoted_words_and_the_reason() {
        assert_eq!(quoted_span("\"5 layers\": not applied"), "5 layers");
        assert_eq!(
            quoted_span("\"\" then \u{201c}x\u{201d}"),
            " then \u{201c}x"
        );
        assert_eq!(
            without_not_applied("\"a\": too big: not applied."),
            "\"a\": too big"
        );
        assert_eq!(without_not_applied("no colon"), "no colon");
    }

    #[test]
    fn a_shell_settled_by_the_words() {
        let check = json!({"facts": {"mesh_as_words": {"value": "Shell"}}});
        assert_eq!(mesh_kind(Some(check)).unwrap(), "shell");
        assert_eq!(mesh_kind(Some(json!([1]))).unwrap(), "");
    }
}
