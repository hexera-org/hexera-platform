//! The Rust port of `src/meshpipeline/application/part_matches_notes.py`: the user's notes on the parts checklist as
//! plain data - their words and key, the kept parts, the reading's sections, rows and asks stamped with their note,
//! counts and costs, and the tray's lines. Text a user typed may hold a lone surrogate (half an emoji): it is carried
//! as turn-rs carries it.

#![forbid(unsafe_code)]

use engine_text_rs::port::{compile, translate};
use fancy_regex::Regex;
use num_bigint::BigInt;
use patch_names_rs::port::casefold;
use plan_talk_rs::port::{count_rows, count_words};
use serde_json::{Value, json};
use sha2::{Digest, Sha256};
use std::sync::OnceLock;
use turn_rs::port::carry::{answer, call, out_err, relone, unlone};
use turn_rs::port::dicts::{dict_value, items_of, iterate as each, py_dict, py_type};
use turn_rs::port::{
    at, at_or, dumps_sorted, equal, int, is_mapping, items, joined, py_int, py_str,
};
use user_notes_rs::port::{
    own_notes_plain as own_notes, render_plain as render, said_plain as said,
};
use vocabulary_rs::port::truthy;

type R<T> = Result<T, String>;
type Items = Vec<(Value, Value)>;

/// cad/fea_measure.FACT_KEY and PARTS_KEY: where the parts live in the check's facts.
const FACT_KEY: &str = "fea_measure";
const PARTS_KEY: &str = "part_words";
const ROUTE_CFD: &str = "cfd";
const ASK_SET: &str = "set";
const ASK_DROPPED: &str = "dropped";
const NO_SETTING_WHY: &str = "no mesh setting matches it, so the mesh is built without it";
/// `_COUNT_LINE` and `_COUNT_BOUND`: the CFD reader's line for a whole-mesh count, and its bound.
const COUNT_BOUND: [(&str, &str); 3] = [
    ("target", "about"),
    ("ceiling", "at most"),
    ("floor", "at least"),
];

fn count_line() -> &'static Regex {
    static RX: OnceLock<Regex> = OnceLock::new();
    RX.get_or_init(|| {
        compile(&translate(
            concat!(
                r"^From your (?:notes|settings): (about|at most|at least) [\d.,]+(?: million)? ",
                r"(?:cells|elements)\b"
            ),
            false,
        ))
    })
}

// ------------------------------------------------------------------------------------------------
// Python's values

/// `str(v or "")`.
fn text_or(v: &Value) -> R<String> {
    if truthy(v) {
        py_str(v)
    } else {
        Ok(String::new())
    }
}

/// `{**v}`.
fn spread(v: &Value) -> R<Items> {
    items_of(v).ok_or_else(|| format!("TypeError: '{}' object is not a mapping", py_type(v)))
}

/// `dict(v)`.
fn dict_of(v: &Value) -> R<Value> {
    if items_of(v).is_none() && each(v).is_none() {
        return Err(format!(
            "TypeError: '{}' object is not iterable",
            py_type(v)
        ));
    }
    Ok(dict_value(py_dict(&Some(v.clone()))?))
}

/// `[*v]`.
fn star(v: &Value) -> R<Vec<Value>> {
    each(v).ok_or_else(|| {
        format!(
            "TypeError: Value after * must be an iterable, not {}",
            py_type(v)
        )
    })
}

/// `for x in v` (no `or ()`).
fn listed(v: &Value) -> R<Vec<Value>> {
    each(v).ok_or_else(|| format!("TypeError: '{}' object is not iterable", py_type(v)))
}

/// `{**items, key: x}`.
fn put(items: &mut Items, key: &str, x: Value) {
    match items.iter_mut().find(|(k, _)| k.as_str() == Some(key)) {
        Some(slot) => slot.1 = x,
        None => items.push((json!(key), x)),
    }
}

/// `v[key]` of a mapping.
fn index(v: &Value, key: &str) -> R<Value> {
    let Some(found) = items_of(v) else {
        return Err(match py_type(v) {
            "str" => "TypeError: string indices must be integers, not 'str'".into(),
            t @ ("list" | "tuple") => {
                format!("TypeError: {t} indices must be integers or slices, not str")
            }
            t => format!("TypeError: '{t}' object is not subscriptable"),
        });
    };
    let hit = found.into_iter().find(|(k, _)| k.as_str() == Some(key));
    hit.map(|(_, x)| x)
        .ok_or_else(|| format!("KeyError: '{key}'"))
}

/// `str.strip()`.
fn strip(s: &str) -> &str {
    s.trim_matches(|c: char| c.is_whitespace() || ('\u{1C}'..='\u{1F}').contains(&c))
}

/// cad/part_words `_norm`: dashes as "-", case folded, spaces as one.
fn norm(text: &Value) -> R<String> {
    let dash = |c: char| {
        if ('\u{2010}'..='\u{2015}').contains(&c) || c == '\u{2212}' {
            '-'
        } else {
            c
        }
    };
    Ok(joined(&casefold(
        &text_or(text)?.chars().map(dash).collect::<String>(),
    )))
}

/// cad/part_words `quoted_in`: whether a phrase's quote stands in a text.
fn quoted_in(quote: &Value, text: &Value) -> R<bool> {
    let q = norm(quote)?;
    Ok(!q.is_empty() && norm(text)?.contains(&q))
}

/// `[(str(n.get("id") or ""), said(n)) for n in own_notes(user_notes)]`.
fn noted(user_notes: &Value) -> R<Vec<(String, Value)>> {
    let mut out = Vec::new();
    for n in own_notes(user_notes.clone())? {
        out.push((text_or(&at(&n, "id")?)?, json!(said(n)?)));
    }
    Ok(out)
}

/// The id of the newest note the quote stands in ("" for none).
fn hit(notes: &[(String, Value)], quote: &Value) -> R<String> {
    for (i, text) in notes.iter().rev() {
        if quoted_in(quote, text)? {
            return Ok(i.clone());
        }
    }
    Ok(String::new())
}

/// `{**a, "note": hit} if hit else dict(a)`.
fn stamped(a: &Value, hit: String) -> R<Value> {
    if hit.is_empty() {
        return dict_of(a);
    }
    let mut m = spread(a)?;
    put(&mut m, "note", json!(hit));
    Ok(dict_value(m))
}

// ------------------------------------------------------------------------------------------------
// the ports

fn seen_of(check: &Value) -> R<Option<Value>> {
    let facts = at_or(check, "facts")?;
    let first = at_or(&at_or(&facts, FACT_KEY)?, PARTS_KEY)?;
    let second = at_or(&facts, PARTS_KEY)?;
    for got in [first, second] {
        if is_mapping(&got) && truthy(&at(&got, "table")?) {
            return Ok(Some(got));
        }
    }
    Ok(None)
}

fn ask_lines_of(asks: &Value) -> R<Vec<Value>> {
    let mut out = Vec::new();
    for a in items(asks)? {
        let line = if at(&a, "how")? == json!(ASK_SET) {
            format!("From your notes: {}.", py_str(&index(&a, "what")?)?)
        } else if at(&a, "how")? == json!(ASK_DROPPED) {
            format!("Not applied: {}.", py_str(&index(&a, "why")?)?)
        } else {
            let what = py_str(&index(&a, "what")?)?;
            let why = at(&a, "why")?;
            let why = if truthy(&why) {
                py_str(&why)?
            } else {
                NO_SETTING_WHY.to_owned()
            };
            format!("Not applied: “{what}” - {why}.")
        };
        out.push(json!(line));
    }
    Ok(out)
}

fn covered_by(ask: &Value, rows: &Value) -> R<bool> {
    let field = text_or(&at(ask, "field")?)?;
    for r in items(rows)? {
        if !is_mapping(&r) {
            continue;
        }
        if truthy(&at(&r, "count")?) {
            if field.starts_with("cells:") {
                return Ok(true);
            }
            continue;
        }
        if field.starts_with("global") || field.starts_with("local") || field.is_empty() {
            let (a, b) = (text_or(&at(ask, "quote")?)?, text_or(&at(&r, "quote")?)?);
            let (a, b) = (json!(a), json!(b));
            let both = !strip(&text_or(&a)?).is_empty() && !strip(&text_or(&b)?).is_empty();
            if both && (quoted_in(&a, &b)? || quoted_in(&b, &a)?) {
                return Ok(true);
            }
        }
    }
    Ok(false)
}

fn with_cost_of(got: Value, cost: &Value) -> R<Value> {
    if !truthy(&got) || !is_mapping(cost) {
        return Ok(got);
    }
    let elements = at_or(&at(cost, "after")?, "elements")?;
    let after = py_int(if truthy(&elements) {
        &elements
    } else {
        &Value::Bool(false)
    })?;
    let plan = at_or(&at(cost, "after")?, "plan")?;
    let zero = BigInt::from(0);
    if after == zero && !(is_mapping(&plan) && truthy(&at(&plan, "not_applied")?)) {
        return Ok(got);
    }
    let mut rows = Vec::new();
    for r in items(&at(&got, "rows")?)? {
        if truthy(&at(&r, "count")?) && after != zero {
            let mut m = spread(&r)?;
            put(
                &mut m,
                "estimate",
                json!(format!(
                    "Planned: {} elements",
                    count_words(Some(int(&after)))?
                )),
            );
            rows.push(dict_value(m));
        } else {
            rows.push(r);
        }
    }
    let mut m = spread(&got)?;
    put(&mut m, "rows", Value::Array(rows));
    put(&mut m, "cost", dict_of(cost)?);
    Ok(dict_value(m))
}

fn listed_once_of(lines: &Value, rows: &Value) -> R<Vec<Value>> {
    let mut bounds: Vec<Option<&str>> = Vec::new();
    for r in items(rows)? {
        if !is_mapping(&r) || !truthy(&at(&r, "count")?) {
            continue;
        }
        let what = py_str(&at_or(&at(&r, "count")?, "what")?)?;
        let bound = COUNT_BOUND
            .iter()
            .find(|(k, _)| *k == what)
            .map(|(_, b)| *b);
        if !bounds.contains(&bound) {
            bounds.push(bound);
        }
    }
    let lines = listed(lines)?;
    if bounds.is_empty() {
        return Ok(lines);
    }
    let mut out = Vec::new();
    for w in lines {
        let text = py_str(&w)?;
        let got = count_line().captures(&text).map_err(|e| e.to_string())?;
        let bound = got.as_ref().and_then(|c| c.get(1)).map(|m| m.as_str());
        if !bound.is_some_and(|b| bounds.contains(&Some(b))) {
            out.push(w);
        }
    }
    Ok(out)
}

fn note_id_of(user_notes: &Value, note: &Value) -> R<String> {
    for n in own_notes(user_notes.clone())?.iter().rev() {
        if !at(note, "turn")?.is_null()
            && equal(&at(n, "source")?, &at(note, "source")?)
            && equal(&at(n, "turn")?, &at(note, "turn")?)
        {
            return text_or(&at(n, "id")?);
        }
    }
    for n in own_notes(user_notes.clone())?.iter().rev() {
        if text_or(&at(n, "text")?)? == text_or(&at(note, "text")?)?
            && equal(&at(n, "source")?, &at(note, "source")?)
        {
            return text_or(&at(n, "id")?);
        }
    }
    Ok(String::new())
}

// ------------------------------------------------------------------------------------------------
// the exports

/// Port of `parts_seen` (`src/meshpipeline/application/part_matches_notes.py:24`).
pub fn parts_seen(check: Option<Value>) -> Result<Option<Value>, String> {
    let _call = call();
    let got = unlone(check.unwrap_or(Value::Null)).and_then(|c| seen_of(&c));
    got.map(|v| v.map(relone)).map_err(out_err)
}

/// Port of `notes_of` (`src/meshpipeline/application/part_matches_notes.py:38`).
pub fn notes_of(user_notes: Value, request_txt: Value) -> Result<Value, String> {
    let _ = request_txt;
    answer((|| {
        let notes = own_notes(Value::Array(items(&unlone(user_notes)?)?))?;
        Ok(json!(render(Value::Array(notes), None)?))
    })())
}

/// Port of `key_of` (`src/meshpipeline/application/part_matches_notes.py:44`).
pub fn key_of(notes: Value, table: Value) -> Result<Value, String> {
    answer((|| {
        let text = dumps_sorted(&json!({"n": unlone(notes)?, "t": unlone(table)?}), false)?;
        let hex = format!("{:x}", Sha256::digest(text.as_bytes()));
        Ok(json!(hex[..20]))
    })())
}

/// Port of `with_standard` (`src/meshpipeline/application/part_matches_notes.py:48`).
pub fn with_standard(standard: Option<Value>) -> Result<Value, String> {
    answer((|| {
        let s = unlone(standard.unwrap_or(Value::Null))?;
        Ok(if is_mapping(&s) {
            json!({"standard": dict_of(&s)?})
        } else {
            json!({})
        })
    })())
}

/// Port of `reader_section` (`src/meshpipeline/application/part_matches_notes.py:62`).
pub fn reader_section(stored: Option<Value>, route: Value) -> Result<Option<Value>, String> {
    let _call = call();
    let got = (|| {
        let stored = unlone(stored.unwrap_or(Value::Null))?;
        if !is_mapping(&stored) {
            return Ok(None);
        }
        let sec = if unlone(route)? == json!(ROUTE_CFD) {
            at(&stored, "notes")?
        } else {
            let fea = at(&stored, "fea_inputs")?;
            if is_mapping(&fea) {
                at_or(&fea, "asked")?
            } else {
                Value::Null
            }
        };
        Ok(Some(sec).filter(is_mapping))
    })();
    got.map(|v| v.map(relone)).map_err(out_err)
}

/// Port of `with_note_ids` (`src/meshpipeline/application/part_matches_notes.py:74`).
pub fn with_note_ids(asks: Value, user_notes: Value) -> Result<Value, String> {
    answer((|| {
        let asks = unlone(asks)?;
        if !truthy(&asks) {
            return Ok(asks);
        }
        let notes = noted(&unlone(user_notes)?)?;
        let mut out = Vec::new();
        for a in listed(&asks)? {
            let found = if notes.is_empty() {
                String::new()
            } else {
                hit(&notes, &at(&a, "quote")?)?
            };
            out.push(stamped(&a, found)?);
        }
        Ok(Value::Array(out))
    })())
}

/// Port of `covered` (`src/meshpipeline/application/part_matches_notes.py:94`).
pub fn covered(ask: Value, rows: Value) -> Result<bool, String> {
    let _call = call();
    let got = unlone(ask).and_then(|a| covered_by(&a, &unlone(rows)?));
    got.map_err(out_err)
}

/// Port of `ask_lines` (`src/meshpipeline/application/part_matches_notes.py:111`).
pub fn ask_lines(asks: Value) -> Result<Value, String> {
    answer((|| Ok(Value::Array(ask_lines_of(&unlone(asks)?)?)))())
}

/// Port of `section_of` (`src/meshpipeline/application/part_matches_notes.py:125`).
pub fn section_of(stored: Value) -> Result<Value, String> {
    answer((|| {
        Ok(dict_value(py_dict(&Some(at(
            &unlone(stored)?,
            "section",
        )?))?))
    })())
}

/// Port of `with_notes` (`src/meshpipeline/application/part_matches_notes.py:130`).
pub fn with_notes(got: Option<Value>, user_notes: Value) -> Result<Option<Value>, String> {
    let _call = call();
    let out = (|| {
        let got = unlone(got.unwrap_or(Value::Null))?;
        if !truthy(&got) || !(truthy(&at(&got, "rows")?) || truthy(&at(&got, "unsure")?)) {
            return Ok(got);
        }
        let notes = noted(&unlone(user_notes)?)?;
        let mut m = spread(&got)?;
        for key in ["rows", "unsure"] {
            let mut said = Vec::new();
            for r in items(&at(&got, key)?)? {
                let quote = json!(text_or(&at(&r, "quote")?)?);
                said.push(stamped(&r, hit(&notes, &quote)?)?);
            }
            put(&mut m, key, Value::Array(said));
        }
        Ok(dict_value(m))
    })();
    out.map(|v| Some(relone(v)).filter(|v| !v.is_null()))
        .map_err(out_err)
}

/// Port of `with_counts` (`src/meshpipeline/application/part_matches_notes.py:150`).
pub fn with_counts(
    got: Option<Value>,
    user_notes: Value,
    flow: Value,
) -> Result<Option<Value>, String> {
    let _call = call();
    let out = (|| {
        let got = unlone(got.unwrap_or(Value::Null))?;
        if got.is_null() {
            return Ok(got);
        }
        let mut rows = Vec::new();
        for n in own_notes(unlone(user_notes)?)?.iter().rev() {
            rows = count_rows(n.clone(), truthy(&flow), text_or(&at(n, "id")?)?)?;
            if !rows.is_empty() {
                break;
            }
        }
        if rows.is_empty() {
            return Ok(got);
        }
        let mut m = spread(&got)?;
        let before = at(&got, "rows")?;
        let mut all = if truthy(&before) {
            star(&before)?
        } else {
            Vec::new()
        };
        all.extend(rows);
        put(&mut m, "rows", Value::Array(all));
        Ok(dict_value(m))
    })();
    out.map(|v| Some(relone(v)).filter(|v| !v.is_null()))
        .map_err(out_err)
}

/// Port of `with_cost` (`src/meshpipeline/application/part_matches_notes.py:168`).
pub fn with_cost(got: Value, cost: Option<Value>) -> Result<Value, String> {
    answer((|| {
        with_cost_of(unlone(got)?, &unlone(cost.unwrap_or(Value::Null))?)
    })())
}

/// Port of `listed_once` (`src/meshpipeline/application/part_matches_notes.py:192`).
pub fn listed_once(lines: Value, rows: Value) -> Result<Value, String> {
    answer((|| {
        Ok(Value::Array(listed_once_of(
            &unlone(lines)?,
            &unlone(rows)?,
        )?))
    })())
}

/// Port of `note_id` (`src/meshpipeline/application/part_matches_notes.py:205`).
pub fn note_id(user_notes: Value, note: Value) -> Result<Value, String> {
    answer((|| {
        Ok(json!(note_id_of(&unlone(user_notes)?, &unlone(note)?)?))
    })())
}

/// Port of `kept_notes_due_data` (`src/meshpipeline/application/part_matches_notes.py:228`).
pub fn kept_notes_due_data(
    request_txt: Value,
    job_id: Value,
    user_notes: Value,
) -> Result<bool, String> {
    Ok(truthy(&request_txt) && job_id.is_null() && truthy(&user_notes))
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn a_reading_is_kept_under_its_key() {
        let key = key_of(json!("2 mm on the rail"), json!([{"id": "Part_1"}])).unwrap();
        assert_eq!(key.as_str().map(str::len), Some(20));
        assert_eq!(
            with_standard(Some(json!({"a": 1}))).unwrap(),
            json!({"standard": {"a": 1}})
        );
        assert_eq!(with_standard(None).unwrap(), json!({}));
    }

    #[test]
    fn the_tray_says_each_ask() {
        let asks = json!([{"how": "set", "what": "5 boundary layers"}, {"how": "no_setting", "what": "x"}]);
        let lines = ask_lines(asks).unwrap();
        assert_eq!(lines[0], json!("From your notes: 5 boundary layers."));
        assert_eq!(
            lines[1],
            json!(format!("Not applied: “x” - {NO_SETTING_WHY}."))
        );
        let rows = json!([{"count": {"what": "target"}}]);
        let kept = listed_once(
            json!(["From your notes: about 2 million cells.", "keep"]),
            rows,
        )
        .unwrap();
        assert_eq!(kept, json!(["keep"]));
    }

    #[test]
    fn nothing_carried_outlives_the_call() {
        let table = json!({"table": [{"$utf16": [114, 32, 0xD83D]}]});
        let seen = parts_seen(Some(json!({"facts": {"part_words": table}})));
        assert_eq!(
            seen,
            Ok(Some(json!({"table": [{"$codepoints": [114, 32, 0xD83D]}]})))
        );
        assert!(!turn_rs::port::carry::carrying());
    }
}
