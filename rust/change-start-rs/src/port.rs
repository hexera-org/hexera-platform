//! The Rust port of `src/meshpipeline/application/change_start.py`: what a change run on a kept route starts with -
//! the change's own note and the reviewer's brief line, the new run's fields for a change and for a second look, the
//! engine that delivered the finished run and a second look's amended brief.

#![forbid(unsafe_code)]

use display_names_rs::port::{lower, py_space};
use serde_json::{Value, json};
use turn_rs::port::carry;
use turn_rs::port::dicts::{dict_value, items_of, iterate, marker, py_dict, py_type};
use turn_rs::port::{joined, py_str, str_or_empty};
use user_notes_rs::port::make_at;

type R<T> = Result<T, String>;
type Items = Vec<(Value, Value)>;

/// `CHANGE_BRIEF_HEAD`: the head of brief_line, with the finished run's id cut to its first 8 characters.
const CHANGE_BRIEF_HEAD: &str = "CHANGE ASKED ON THE PREVIOUS RESULT (job ";
/// `user_notes.SOURCE_CONSOLE`.
const SOURCE_CONSOLE: &str = "console";
/// How many faces the brief names (`faces[:6]`).
const NAMED: usize = 6;
/// A text answer holding half of a surrogate pair, which a Rust String cannot carry back.
const HALF_PAIR: &str =
    "ValueError: a text holding half of a surrogate pair is not returned by this port";

fn truthy(v: &Value) -> bool {
    vocabulary_rs::port::truthy(v)
}

/// `str(v or "")`.
fn text_or_empty(v: &Value) -> R<String> {
    if truthy(v) {
        str_or_empty(v)
    } else {
        Ok(String::new())
    }
}

/// Python's AttributeError for an attribute a value has not.
fn no_attr(v: &Value, name: &str) -> String {
    format!(
        "AttributeError: '{}' object has no attribute '{name}'",
        py_type(v)
    )
}

/// Python's TypeError for a value `for` cannot iterate.
fn not_iterable(v: &Value) -> String {
    format!("TypeError: '{}' object is not iterable", py_type(v))
}

/// The first `n` characters (Python's slice counts code points).
fn head(s: &str, n: usize) -> String {
    s.chars().take(n).collect()
}

/// `items.get(key)` of a dict's items.
fn item(items: &[(Value, Value)], key: &str) -> Value {
    let found = items.iter().find(|(k, _)| k.as_str() == Some(key));
    found.map_or(Value::Null, |(_, x)| x.clone())
}

/// `v.get(key)`, with Python's AttributeError for what is no mapping.
fn get(v: &Value, key: &str) -> R<Value> {
    Ok(item(&items_of(v).ok_or_else(|| no_attr(v, "get"))?, key))
}

/// `dict(v)` (no `or {}`): Python's TypeError for None, a bool or a number.
fn dict_of(v: &Value) -> R<Items> {
    if marker(v).is_none() && matches!(v, Value::Null | Value::Bool(_) | Value::Number(_)) {
        return Err(not_iterable(v));
    }
    py_dict(&Some(v.clone()))
}

/// `for x in v`: the items, or Python's TypeError.
fn each(v: &Value) -> R<Vec<Value>> {
    iterate(v).ok_or_else(|| not_iterable(v))
}

/// `d[key] = value`: an existing key keeps its place, a new one goes last.
fn set(items: &mut Items, key: &str, value: Value) {
    match items.iter_mut().find(|(k, _)| k.as_str() == Some(key)) {
        Some(slot) => slot.1 = value,
        None => items.push((json!(key), value)),
    }
}

/// `copy.deepcopy({k: v for k, v in dict(parent_payload or {}).items() if k != "schema_version"})`.
fn copied(parent_payload: &Value) -> R<Items> {
    let mut items = py_dict(&Some(parent_payload.clone()))?;
    items.retain(|(k, _)| k.as_str() != Some("schema_version"));
    Ok(items)
}

/// An export's call: its arguments with their lone surrogates carried, its answer back as the bindings take it.
fn export<const N: usize>(args: [Value; N], f: impl FnOnce([Value; N]) -> R<Value>) -> R<Value> {
    let _call = carry::call();
    let mut args = args;
    for v in &mut args {
        *v = carry::unlone(std::mem::take(v)).map_err(carry::out_err)?;
    }
    carry::answer(f(args))
}

/// `export` of a text answer (a carried lone surrogate cannot cross as a Rust String).
fn export_text<const N: usize>(
    args: [Value; N],
    f: impl FnOnce([Value; N]) -> R<String>,
) -> R<String> {
    match export(args, |a| f(a).map(Value::String))? {
        Value::String(t) => Ok(t),
        _ => Err(HALF_PAIR.into()),
    }
}

// ------------------------------------------------------------------------------------------------ the new run

/// Port of `change_note_at` (`src/meshpipeline/application/change_start.py:34`): `change_note` with the note's time
/// given - the user's words as one more of their notes, carrying the faces the marks tie, stamped with the finished run
/// it was asked on. (`make_at` cuts the text at MAX_NOTE_CHARS as `change_note_at` does before it.)
pub fn change_note_at(
    comment: Value,
    faces: Value,
    of_job_id: Option<Value>,
    at: String,
) -> Result<serde_json::Value, String> {
    export(
        [comment, faces, of_job_id.unwrap_or_default()],
        |[c, f, j]| {
            let (text, faces, of) = (
                text_or_empty(&c)?,
                Value::Array(each(&f)?),
                text_or_empty(&j)?,
            );
            let (src, no) = (SOURCE_CONSOLE.to_owned(), String::new());
            make_at(text, src, None, at, None, Some(faces), no, of, None, None)
        },
    )
}

/// Port of `brief_line` (`src/meshpipeline/application/change_start.py:46`): what the reviewer of the new mesh is told
/// about the change.
pub fn brief_line(comment: Value, faces: Value, of_job_id: Value) -> Result<String, String> {
    export_text(
        [comment, faces, of_job_id],
        |[comment, faces, of_job_id]| {
            // `faces[:6]`: a sequence's first six (a str's characters); a dict is looked up for the slice (hashable in
            // Python 3.12), anything else cannot be sliced
            let sequence = (marker(&faces), &faces);
            let sliced = matches!(
                sequence,
                (None, Value::Array(_) | Value::String(_)) | (Some(("$tuple", _)), _)
            );
            if !sliced && items_of(&faces).is_some() {
                return Err(format!("KeyError: slice(None, {NAMED}, None)"));
            } else if !sliced {
                return Err(format!(
                    "TypeError: '{}' object is not subscriptable",
                    py_type(&faces)
                ));
            }
            let mut named = Vec::new();
            for f in each(&faces)?.iter().take(NAMED) {
                let label = get(f, "label")?;
                named.push(py_str(&if truthy(&label) { label } else { get(f, "id")? })?);
            }
            let place = Some(named.join(", ")).filter(|p| !p.is_empty());
            Ok(format!(
                "\n\n{CHANGE_BRIEF_HEAD}{}): the engineer marked {} on the delivered mesh and asked: {}\nThis run was \
             built with that as a requirement on those faces only. Check the mesh there and say what you measured; \
             everything else was meant to stay as it was.",
                head(&py_str(&of_job_id)?, 8),
                place.as_deref().unwrap_or("the places they marked"),
                head(&joined(&text_or_empty(&comment)?), 600),
            ))
        },
    )
}

/// `_notes_name_engine`: whether a note names an engine its typed override would choose (an unreadable note names none).
fn notes_name_engine(notes: &[Value]) -> bool {
    for n in notes {
        let named = (|| -> R<bool> {
            let got = notes_acted_rs::port::engine_asked(text_or_empty(&get(n, "text")?)?)?;
            Ok(truthy(&got["$tuple"][0]))
        })();
        match named {
            Ok(false) => {}
            Ok(true) => return true,
            Err(_) => return false,
        }
    }
    false
}

/// Port of `change_fields` (`src/meshpipeline/application/change_start.py:56`): change_payload's fields before the run
/// contract builds them.
pub fn change_fields(
    parent_payload: Value,
    job_id: Value,
    note: Option<Value>,
    brief: Value,
    notes: Option<Value>,
    engine: Option<Value>,
) -> Result<serde_json::Value, String> {
    let (note, notes, engine) = (
        note.unwrap_or_default(),
        notes.unwrap_or_default(),
        engine.unwrap_or(json!("")),
    );
    export(
        [parent_payload, job_id, note, brief, notes, engine],
        |[p, j, note, brief, notes, e]| {
            let mut fields = copied(&p)?;
            fields.retain(|(k, _)| k.as_str() != Some("user_dispute"));
            set(&mut fields, "job_id", json!(py_str(&j)?));
            let listed = Some(&notes).filter(|n| truthy(n)).map(each).transpose()?;
            let mut added = Vec::new();
            for n in listed
                .unwrap_or_default()
                .iter()
                .chain(Some(&note).filter(|n| truthy(n)))
            {
                added.push(dict_value(dict_of(n)?));
            }
            let existing = Some(item(&fields, "user_notes")).filter(truthy);
            let merged = user_notes_rs::port::merge(existing.unwrap_or(json!([])), json!(added))?;
            set(&mut fields, "user_notes", Value::Array(merged));
            // `str(fields.get("review_brief_txt") or "") + brief`
            let Value::String(brief) = brief else {
                return Err(format!(
                    "TypeError: can only concatenate str (not \"{}\") to str",
                    py_type(&brief)
                ));
            };
            let said = text_or_empty(&item(&fields, "review_brief_txt"))? + &brief;
            set(&mut fields, "review_brief_txt", json!(said));
            if truthy(&e) && !notes_name_engine(&added) {
                set(&mut fields, "mesh_engine", json!(py_str(&e)?));
            }
            Ok(dict_value(fields))
        },
    )
}

/// Port of `review_fields` (`src/meshpipeline/application/change_start.py:100`): review_payload's fields before the
/// run contract builds them.
pub fn review_fields(
    parent_payload: Value,
    job_id: Value,
    user_dispute: Value,
    brief: Value,
) -> Result<serde_json::Value, String> {
    export(
        [parent_payload, job_id, user_dispute, brief],
        |[p, j, d, brief]| {
            let mut fields = copied(&p)?;
            set(&mut fields, "job_id", json!(py_str(&j)?));
            let dispute = dict_value(dict_of(&d)?);
            set(&mut fields, "user_dispute", dispute);
            set(&mut fields, "review_brief_txt", brief);
            Ok(dict_value(fields))
        },
    )
}

/// Port of `delivered_engine_of` (`src/meshpipeline/application/change_start.py:120`): the engine that delivered a
/// finished run, from its final result (a run has no `mesh_engine`).
pub fn delivered_engine_of(final_result: Value) -> Result<String, String> {
    export_text([final_result], |[fr]| {
        let names = registry_rs::port::engine_names()?;
        // `(fr or {}).get("summary") if isinstance(fr, Mapping) else None`
        let mapping = truthy(&fr) && items_of(&fr).is_some();
        let summary = mapping
            .then(|| get(&fr, "summary"))
            .transpose()?
            .unwrap_or_default();
        for d in [&fr, &summary] {
            if items_of(d).is_some() {
                let e = lower(text_or_empty(&get(d, "engine")?)?.trim_matches(py_space));
                if names.contains(&e) {
                    return Ok(e);
                }
            }
        }
        Ok(String::new())
    })
}

/// Port of `amended_brief_of` (`src/meshpipeline/application/change_start.py:128`): a second look's brief, with what
/// the engineer said is good enough added on the "good enough" box.
pub fn amended_brief_of(
    review_brief_txt: String,
    mode: String,
    comment: Value,
) -> Result<String, String> {
    export_text([comment], |[comment]| {
        if mode != "accept" || !truthy(&comment) {
            return Ok(review_brief_txt);
        }
        let Value::String(said) = &comment else {
            return Err(no_attr(&comment, "strip"));
        };
        let said = said.trim_matches(py_space);
        if said.is_empty() {
            return Ok(review_brief_txt);
        }
        Ok(format!(
            "{review_brief_txt}\n\nUSER ACCEPTANCE (authoritative - the engineer who owns this study has inspected the \
             mesh and stated what is acceptable for it):\n{}",
            head(said, 2000)
        ))
    })
}
