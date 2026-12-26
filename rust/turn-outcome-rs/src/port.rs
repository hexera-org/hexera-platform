//! The Rust port of `src/meshpipeline/engines/turn_outcome.py`: what one chat message set, from the card's own rows
//! (`turn_outcome`), and the promise a note sent with faces picked makes (`from_pick`).
//!
//! Python's text rules are the shared ports': `str.lower` is display-names-rs `lower`, `str.isalnum` is read off
//! said-kind-rs `fold` (an L* or N* character folds to an ASCII letter or digit, as reply-did-rs reads it),
//! `str()` / `.get()` / iteration are turn-rs's, and `:.4g` / `:g` are measured-setup-rs `g`.

#![forbid(unsafe_code)]

use serde_json::{Value, json};
use turn_rs::port::dicts::{dict_value, items_of};
use turn_rs::port::{at, items, number, py_str, str_or_empty, text_at};
use vocabulary_rs::port::truthy;

/// What became of one ask of a chat turn.
const SET: &str = "set";
const SET_DIFFERENTLY: &str = "set_differently";
const NOT_PLACED: &str = "not_placed";
const WAITING: &str = "waiting";

/// `"".join(ch for ch in str(text or "").lower() if ch.isalnum())`.
fn squash(text: &Value) -> Result<String, String> {
    let low = display_names_rs::port::lower(&str_or_empty(text)?);
    let kinds = said_kind_rs::port::fold(&low);
    Ok(low
        .chars()
        .zip(kinds.chars())
        .filter(|(_, k)| k.is_ascii_alphanumeric())
        .map(|(c, _)| c)
        .collect())
}

/// `_same_words(a, b)`: one squashed text stands inside the other, neither empty.
fn same_words(a: &Value, b: &Value) -> Result<bool, String> {
    let (x, y) = (squash(a)?, squash(b)?);
    Ok(!x.is_empty() && !y.is_empty() && (x.contains(&y) || y.contains(&x)))
}

/// `MR._g(float(v))`: `f"{float(f'{v:.4g}'):g}"`.
fn g(v: &Value) -> Result<String, String> {
    let x = number(v)?;
    let four = measured_setup_rs::port::g(x, 4);
    let back: f64 = match four.as_str() {
        "inf" => f64::INFINITY,
        "-inf" => f64::NEG_INFINITY,
        "nan" => f64::NAN,
        text => text
            .parse()
            .map_err(|_| format!("ValueError: could not convert string to float: '{text}'"))?,
    };
    Ok(measured_setup_rs::port::g(back, 6))
}

/// `_promise(kind, where, value, quote, told_as, source)`.
fn promise(
    kind: &str,
    place: Value,
    value: Value,
    quote: &str,
    told_as: String,
    source: &str,
) -> Value {
    let quote: String = turn_rs::port::joined(quote).chars().take(300).collect();
    json!({"kind": kind, "where": place, "value": value, "quote": quote, "told_as": told_as, "sources": [source]})
}

fn is_mapping(v: &Value) -> bool {
    turn_rs::port::is_mapping(v)
}

/// Port of `from_pick`: the promise a note sent with faces picked makes when its words hold one plain size and do not
/// say the whole mesh; None otherwise.
pub fn from_pick(note: Option<Value>) -> Result<Option<Value>, String> {
    let note = note.unwrap_or_default();
    if !is_mapping(&note) {
        return Ok(None);
    }
    let mut faces = Vec::new();
    for f in items(&at(&note, "faces")?)? {
        if is_mapping(&f) && truthy(&at(&f, "id")?) {
            faces.push(f);
        }
    }
    let text = text_at(&note, "text")?;
    if faces.is_empty() || turn_rs::port::joined(&text).is_empty() {
        return Ok(None);
    }
    if user_notes_rs::port::mark_of(note.clone())?.is_some_and(|m| truthy(&m))
        || ask_words_rs::port::says_whole_mesh(json!(text))?
    {
        return Ok(None);
    }
    let Some(mm) = ask_words_rs::port::plain_size_mm(text.clone())? else {
        return Ok(None);
    };
    let ids = faces
        .iter()
        .map(|f| py_str(&at(f, "id")?))
        .collect::<Result<Vec<_>, String>>()?;
    let words = picked_faces_rs::port::picked_where(Value::Array(faces))?;
    let told = format!("{} mm on {words}", g(&json!(mm))?);
    let place = json!({"faces": ids, "words": words});
    Ok(Some(promise("size", place, json!(mm), &text, told, "pick")))
}

/// `{**about, "name": name}`.
fn named(about: &Value, name: String) -> Result<Value, String> {
    let mut pairs = items_of(about).ok_or_else(|| {
        format!(
            "TypeError: '{}' object is not a mapping",
            ground_plane_rs::port::type_name(about)
        )
    })?;
    match pairs.iter_mut().find(|(k, _)| k == &json!("name")) {
        Some(pair) => pair.1 = json!(name),
        None => pairs.push((json!("name"), json!(name))),
    }
    Ok(dict_value(pairs))
}

/// Port of `turn_outcome`: what ONE message set, from the card's own rows - one entry per ask read from its words;
/// before the card has read it, the run's own rule for a size typed with a pick (`from_pick`) is the one entry, SET.
pub fn turn_outcome(note: Option<Value>, spec: Option<Value>) -> Result<Vec<Value>, String> {
    let note = note.unwrap_or_default();
    let spec = spec.unwrap_or_default();
    if !is_mapping(&note) {
        return Ok(Vec::new());
    }
    let text = json!(text_at(&note, "text")?);
    let base = if truthy(&spec) {
        spec.clone()
    } else {
        json!({})
    };
    let mut rows = Vec::new();
    for r in items(&at(&base, "brief")?)? {
        if !is_mapping(&r) || !truthy(&at(&r, "quote")?) {
            continue;
        }
        let quote = at(&r, "quote")?;
        if same_words(&quote, &text)?
            && squash(&quote)?.chars().count() <= squash(&text)?.chars().count()
        {
            rows.push(r);
        }
    }
    let mut out = Vec::new();
    for r in rows {
        let mut about = at(&r, "about")?;
        if !truthy(&about) {
            about = json!({});
        }
        let kind = at(&about, "kind")?;
        let kind = if truthy(&kind) {
            py_str(&kind)?
        } else {
            "model".to_owned()
        };
        let ids = items(&at(&about, "ids")?)?;
        if kind == "part"
            && !ids.is_empty()
            && body_names_rs::port::is_id_said(at(&about, "name")?)?
        {
            let said = ids.iter().map(py_str).collect::<Result<Vec<_>, String>>()?;
            let names = body_names_rs::port::of_spec(Some(spec.clone()))?;
            about = named(
                &about,
                body_names_rs::port::listed(said, Some(names), false)?,
            )?;
        }
        let placed = matches!(kind.as_str(), "face" | "feature" | "part");
        let place = if placed && truthy(&at(&about, "name")?) {
            text_at(&about, "name")?
        } else if kind == "model" {
            "the whole model".to_owned()
        } else if !ids.is_empty() {
            let n = ids.len();
            format!("{n} place{}", if n == 1 { "" } else { "s" })
        } else {
            "a place not found yet".to_owned()
        };
        let status = at(&r, "status")?;
        let status = if truthy(&status) {
            py_str(&status)?
        } else {
            "noted".to_owned()
        };
        let sets = !items(&at(&r, "set")?)?.is_empty();
        let got = if status == "applied" && sets {
            SET
        } else if status == "next_best" && sets {
            SET_DIFFERENTLY
        } else if placed && ids.is_empty() {
            WAITING
        } else {
            NOT_PLACED
        };
        let why = text_at(&r, "why")?;
        let point = text_at(&r, "point")?.trim_end_matches('.').to_owned();
        let words = match got {
            SET => format!("{point}: set on {place}."),
            SET_DIFFERENTLY => format!("{point}: the nearest there is on {place} - {why}."),
            WAITING => format!(
                "{point}: not set yet - {}.",
                if why.is_empty() {
                    "pick the place on the model"
                } else {
                    &why
                }
            ),
            _ => format!(
                "{point}: not set - {}.",
                if why.is_empty() {
                    "nothing in the model takes it yet"
                } else {
                    &why
                }
            ),
        };
        let quote = py_str(&at(&r, "quote")?)?;
        out.push(
            json!({"asked": point, "where": place, "status": got, "why": why, "quote": quote,
                        "words": words}),
        );
    }
    if out.is_empty()
        && let Some(p) = from_pick(Some(note))?
    {
        let size = g(&at(&p, "value")?)?;
        let place = text_at(&at(&p, "where")?, "words")?;
        out.push(
            json!({"asked": format!("{size} mm elements"), "where": place, "status": SET, "why": "",
                        "quote": at(&p, "quote")?,
                        "words": format!("{size} mm elements: set on {place}.")}),
        );
    }
    Ok(out)
}
