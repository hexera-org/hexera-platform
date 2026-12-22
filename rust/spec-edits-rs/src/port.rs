//! The Rust port of `src/meshpipeline/contracts/spec_edits.py`: one field of a model spec set by its path, the brief's
//! rows folded into the typed fields, and the user's edits on top of the reading.

#![forbid(unsafe_code)]

use std::sync::OnceLock;

use engine_text_rs::port::{compile, found, translate};
use fancy_regex::Regex;
use ground_plane_rs::port::{iterate, type_name};
use num_bigint::BigInt;
use serde_json::{Value, json};
use spec_fields_rs::port::{clean, empty, is_option, length, steps};
use turn_rs::port::dicts::{dict_value, py_dict};
use turn_rs::port::{at, equal, general, is_mapping, items, number, py_int, py_str, text_at};
use user_notes_rs::port::is_digit;
use vocabulary_rs::port::truthy;

type R<T> = Result<T, String>;
type Pairs = Vec<(Value, Value)>;

/// The typed fields a brief folds into.
const FOLDED: [&str; 8] = [
    "analysis",
    "bodies",
    "faces",
    "shell_elements",
    "connections",
    "constraints",
    "loads",
    "options",
];

// ------------------------------------------------------------------------------------- a dict changed
/// A dict changed in place, as pairs.
fn change<T>(d: &mut Value, f: impl FnOnce(&mut Pairs) -> R<T>) -> R<T> {
    let mut held = py_dict(&Some(d.take()))?;
    let out = f(&mut held);
    *d = dict_value(held);
    out
}

/// `d.setdefault(key, new)`.
fn slot<'a>(d: &'a mut Pairs, key: &str, new: Value) -> &'a mut Value {
    let i = d.iter().position(|(k, _)| k == key).unwrap_or(d.len());
    if i == d.len() {
        d.push((json!(key), new));
    }
    &mut d[i].1
}

fn no_method(v: &Value, name: &str) -> String {
    let kind = type_name(v);
    format!("AttributeError: '{kind}' object has no attribute '{name}'")
}

/// `d[key] = v`.
fn assign(d: &mut Value, key: &str, v: Value) -> R<()> {
    if is_mapping(d) {
        return change(d, |d| {
            *slot(d, key, Value::Null) = v;
            Ok(())
        });
    }
    Err(match type_name(d) {
        "list" => "TypeError: list indices must be integers or slices, not str".into(),
        kind => format!("TypeError: '{kind}' object does not support item assignment"),
    })
}

/// `d.pop(key, None)`.
fn pop(d: &mut Value, key: &str) -> R<Value> {
    match type_name(d) {
        "dict" => change(d, |d| {
            let i = d.iter().position(|(k, _)| k == key);
            Ok(i.map_or(Value::Null, |i| d.remove(i).1))
        }),
        "list" => Err("TypeError: pop expected at most 1 argument, got 2".into()),
        _ => Err(no_method(d, "pop")),
    }
}

/// `dict(v) if isinstance(v, Mapping) else {}`.
fn mapping(v: Value) -> Value {
    if is_mapping(&v) { v } else { json!({}) }
}

/// The place in a list a path's name says: `name.isdigit()`, then `int(name)`.
fn place(name: &str) -> R<Option<BigInt>> {
    if name.chars().all(is_digit) {
        py_int(&json!(name)).map(Some)
    } else {
        Ok(None)
    }
}

/// The place, when the list is that long.
fn within(i: &BigInt, n: usize) -> Option<usize> {
    usize::try_from(i).ok().filter(|i| *i < n)
}

/// One row of a list removed, replaced, or one of its fields set.
fn set_row(rows: &mut Value, i: &BigInt, field: Option<&str>, value: Value) -> R<bool> {
    let kind = type_name(rows);
    if !matches!(kind, "list" | "str" | "dict") {
        return Err(format!("TypeError: object of type '{kind}' has no len()"));
    }
    let Some(at) = within(i, iterate(rows)?.len()) else {
        return Ok(false);
    };
    let Value::Array(rows) = rows else {
        return Err(match (kind, field) {
            ("dict", _) => format!("KeyError: {i}"),
            (_, None) if value.is_null() => no_method(rows, "pop"),
            _ => format!("TypeError: '{kind}' object does not support item assignment"),
        });
    };
    match field {
        Some(field) => assign(&mut rows[at], field, value)?,
        None if value.is_null() => drop(rows.remove(at)),
        None if is_mapping(&value) => rows[at] = value,
        None => {}
    }
    Ok(true)
}

/// Port of `set_at`: one field set by its dotted path; false when the path names nothing settable.
pub fn set_at(spec: &mut Value, path: String, value: Value) -> Result<bool, String> {
    let listed = |v: Value| if v.is_array() { v } else { json!([]) };
    match steps(&path)[..] {
        [top @ ("analysis" | "connections" | "constraints" | "loads")] => {
            let value = match type_name(&value) {
                "tuple" => json!(items(&value)?),
                _ => listed(value),
            };
            assign(spec, top, value)?;
        }
        ["shell_elements"] => assign(spec, "shell_elements", value)?,
        ["options", key] if is_option(key) => change(spec, |spec| {
            let options = slot(spec, "options", json!({}));
            match value {
                Value::Null => pop(options, key).map(drop),
                value => assign(options, key, value),
            }
        })?,
        [top @ ("bodies" | "faces"), id] => {
            return change(spec, |spec| {
                let rows = slot(spec, top, json!({}));
                match value {
                    Value::Null => Ok(!pop(rows, id)?.is_null()),
                    value => assign(rows, id, mapping(value)).map(|()| true),
                }
            });
        }
        [top @ ("bodies" | "faces"), id, field] => change(spec, |spec| {
            let rows = slot(spec, top, json!({}));
            if !is_mapping(rows) {
                return Err(no_method(rows, "setdefault"));
            }
            change(rows, |rows| assign(slot(rows, id, json!({})), field, value))
        })?,
        [
            top @ ("connections" | "constraints" | "loads"),
            i,
            ref field @ ..,
        ] if field.len() < 2 => {
            let Some(i) = place(i)? else {
                return Ok(false);
            };
            let field = field.first().copied();
            return change(spec, |spec| {
                set_row(slot(spec, top, json!([])), &i, field, value)
            });
        }
        _ => return Ok(false),
    }
    Ok(true)
}

/// Port of `get_at`: the field a dotted path names, None when there is none.
pub fn get_at(spec: Value, path: String) -> Result<Value, String> {
    let mut held = spec;
    for name in steps(&path) {
        held = if is_mapping(&held) {
            at(&held, name)?
        } else if let Value::Array(rows) = &held
            && let Some(i) = place(name)?.and_then(|i| within(&i, rows.len()))
        {
            rows[i].clone()
        } else {
            return Ok(Value::Null);
        };
    }
    Ok(held)
}

// ------------------------------------------------------------------------------------- the brief
/// The mappings among a row's settings.
fn settings(row: &Value) -> R<Vec<Value>> {
    let sets = items(&at(row, "set")?)?;
    Ok(sets.into_iter().filter(is_mapping).collect())
}

/// The whole mesh's size a row sets, unless its words are for the rest of it.
fn whole_size(row: &Value) -> R<Option<f64>> {
    static ELSE_WORDS: OnceLock<Regex> = OnceLock::new();
    let words = r"\b(?:else|elsewhere|rest|others?|remaining|everything\s+but)\b";
    let mut whole = None;
    for s in settings(row)? {
        let value = at(&s, "value")?;
        if at(&s, "path")? == "options.global_size_mm" && length(&value)?.is_some() {
            whole = Some(number(&value)?);
            break;
        }
    }
    let rest = ELSE_WORDS.get_or_init(|| compile(&translate(words, true)));
    Ok(match whole {
        Some(size) if !found(rest, &text_at(row, "quote")?) => Some(size),
        _ => None,
    })
}

/// Port of `latest_whole_size`: a whole mesh's size takes the body sizes said before it off their rows.
pub fn latest_whole_size(rows: &mut Value) -> Result<Value, String> {
    let Value::Array(rows) = rows else {
        // (nothing else holds rows: the first item asked refuses)
        for row in iterate(rows)? {
            whole_size(&row)?;
        }
        return Ok(rows.clone());
    };
    for j in 0..rows.len() {
        let Some(whole) = whole_size(&rows[j])? else {
            continue;
        };
        for r in &mut rows[..j] {
            let (sets, mut kept) = (settings(r)?, Vec::new());
            for s in &sets {
                if !matches!(steps(&text_at(s, "path")?)[..], ["bodies", _, "size_mm"]) {
                    kept.push(s.clone());
                }
            }
            if kept.len() == sets.len() {
                continue;
            }
            let none = kept.is_empty();
            assign(r, "set", json!(kept))?;
            if none {
                let size = general(&json!(whole))?;
                let why = format!("replaced by the size you gave the whole mesh later ({size} mm)");
                assign(r, "status", json!("noted"))?;
                assign(r, "why", json!(why))?;
                assign(r, "rule", json!("NOTE-56"))?;
            }
        }
    }
    Ok(json!(rows))
}

/// Port of `fold`: the typed fields the brief's settings make, the row that weighs most last.
pub fn fold(rows: Value, bodies: Option<Vec<String>>) -> Result<Value, String> {
    let mut spec = empty()?;
    let mut ranked = Vec::new();
    for r in iterate(&rows)?.into_iter().filter(is_mapping) {
        let rank = match py_str(&at(&r, "weight")?)?.as_str() {
            "passing" => 0,
            "stressed" => 2,
            _ => 1,
        };
        ranked.push((rank, r));
    }
    ranked.sort_by_key(|(rank, _)| *rank);
    for (_, r) in ranked {
        for s in items(&at(&r, "set")?)? {
            let (path, value) = (text_at(&s, "path")?, at(&s, "value")?);
            if let [top @ ("analysis" | "connections" | "constraints" | "loads")] = steps(&path)[..]
            {
                let new = match value {
                    Value::Array(all) => all,
                    one => vec![one],
                };
                let held = spec[top].as_array_mut().ok_or("no list")?;
                for x in new {
                    if !x.is_null() && !held.contains(&x) {
                        held.push(x);
                    }
                }
                continue;
            }
            if !items(&s)?.contains(&json!("path")) {
                return Err("KeyError: 'path'".into());
            }
            set_at(&mut spec, py_str(&at(&s, "path")?)?, value)?;
        }
    }
    clean(spec, bodies, None)
}

// ------------------------------------------------------------------------------------- the user's edits
/// An edit's path, when it is one.
fn path_of(edit: &Value) -> R<Option<String>> {
    if !is_mapping(edit) {
        return Ok(None);
    }
    let path = at(edit, "path")?;
    Some(path).filter(truthy).map(|p| py_str(&p)).transpose()
}

/// Port of `with_edits`: the reading with each of the user's edits on top, checked again as a whole.
pub fn with_edits(
    read: Option<Value>,
    edits: Value,
    bodies: Option<Vec<String>>,
    faces: Option<Vec<String>>,
) -> Result<Value, String> {
    let read = match read.filter(truthy) {
        Some(read) => read,
        None => empty()?,
    };
    let mut spec = dict_value(py_dict(&Some(read))?);
    let (mut gone, mut set) = (Vec::new(), Vec::new());
    for e in &items(&edits)? {
        let Some(path) = path_of(e)? else {
            continue;
        };
        let value = at(e, "value")?;
        match steps(&path)[..] {
            ["brief", id] if value.is_null() => gone.push(json!(id)),
            ["brief", ..] => {}
            _ => set.push((path, value)),
        }
    }
    let brief = at(&spec, "brief")?;
    if !gone.is_empty() && truthy(&brief) {
        let mut left = Vec::new();
        for r in items(&brief)? {
            if !is_mapping(&r) || !gone.contains(&at(&r, "id")?) {
                left.push(r);
            }
        }
        assign(&mut spec, "brief", json!(left))?;
        let folded = fold(json!(left), bodies.clone())?;
        for (k, v) in py_dict(&Some(folded))? {
            if let Some(k) = k.as_str().filter(|k| FOLDED.contains(k)) {
                assign(&mut spec, k, v)?;
            }
        }
    }
    for (path, value) in set {
        set_at(&mut spec, path, value)?;
    }
    clean(spec, bodies, faces)
}

/// Port of `edits_overtaken`: the edits whose field the new reading of the words left as it was.
pub fn edits_overtaken(
    edits: Value,
    before: Option<Value>,
    after: Option<Value>,
) -> Result<Vec<Value>, String> {
    let after = after.filter(truthy).unwrap_or_else(|| json!({}));
    let mut kept = Vec::new();
    for e in items(&edits)? {
        let Some(path) = path_of(&e)? else {
            continue;
        };
        if let Some(before) = &before {
            let was = get_at(before.clone(), path.clone())?;
            if !equal(&was, &get_at(after.clone(), path)?) {
                continue;
            }
        }
        kept.push(e);
    }
    Ok(kept)
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn a_path_past_what_is_there_is_none() {
        let spec = json!({"loads": [], "options": [1, 2]});
        assert_eq!(get_at(spec.clone(), "lOads.\u{b2}".into()), Ok(Value::Null));
        assert_eq!(get_at(spec.clone(), "options.1".into()), Ok(json!(2)));
        assert_eq!(get_at(spec.clone(), "options.7.x".into()), Ok(Value::Null));
        assert!(get_at(spec, "options.\u{b2}".into()).is_err());
    }

    #[test]
    fn a_later_whole_size_replaces_a_body_size() {
        let set = |path: &str, v: f64| json!({"path": path, "value": v});
        let mut rows = json!([
            json!({"quote": "3 mm on it", "set": [set("bodies.Part_1.size_mm", 3.0)]}),
            json!({"quote": "2 mm on the whole part", "set": [set("options.global_size_mm", 2.0)]}),
        ]);
        let got = latest_whole_size(&mut rows).expect("rows");
        assert_eq!(got[0]["set"], json!([]));
        assert_eq!(got[0]["status"], "noted");
    }

    #[test]
    fn a_body_cleared_is_gone() {
        let mut spec = json!({"bodies": {"Part_1": {"treatment": "shell"}}});
        assert_eq!(
            set_at(&mut spec, "bodies.Part_1".into(), Value::Null),
            Ok(true)
        );
        assert_eq!(spec, json!({"bodies": {}}));
        assert_eq!(
            set_at(&mut spec, "bodies.Part_1".into(), Value::Null),
            Ok(false)
        );
    }
}
