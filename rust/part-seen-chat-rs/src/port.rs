//! The Rust port of `src/meshpipeline/application/part_seen_chat.py`: what the chat is told of the look at the part
//! (CHAT-llm9) - the stored understanding kept only when it holds a summary, and the understanding marked as read
//! from pictures.

#![forbid(unsafe_code)]

use serde_json::{Value, json};
use turn_rs::port::at;
use turn_rs::port::carry::{call, out_err, relone, unlone};
use turn_rs::port::dicts::{dict_value, items_of, iterate, py_type};
use vocabulary_rs::port::truthy;

type R<T> = Result<T, String>;

/// An export's answer: its arguments' lone surrogates carried, its value and error handed back as Python's.
fn go(f: impl FnOnce() -> R<Value>) -> Result<Value, String> {
    let _call = call();
    f().map(relone).map_err(out_err)
}

/// Port of `loaded`: the stored understanding, kept only when it holds a summary.
pub fn loaded(got: Option<Value>) -> Result<Value, String> {
    go(|| {
        let got = unlone(got.unwrap_or_default())?;
        Ok(if truthy(&got) && truthy(&at(&got, "summary")?) {
            got
        } else {
            Value::Null
        })
    })
}

/// `sep.join(v or ())`: every item a str, or Python's TypeError.
fn joined(sep: &str, v: &Value) -> R<String> {
    if !truthy(v) {
        return Ok(String::new());
    }
    let items = iterate(v).ok_or_else(|| "TypeError: can only join an iterable".to_owned())?;
    let mut out = Vec::new();
    for (i, x) in items.iter().enumerate() {
        match x.as_str() {
            Some(s) => out.push(s.to_owned()),
            None => {
                return Err(format!(
                    "TypeError: sequence item {i}: expected str instance, {} found",
                    py_type(x)
                ));
            }
        }
    }
    Ok(out.join(sep))
}

/// Port of `for_chat`: the understanding, marked as read from pictures; None without a summary.
pub fn for_chat(understanding: Option<Value>) -> Result<Value, String> {
    go(|| {
        let u = unlone(understanding.unwrap_or_default())?;
        if !truthy(&u) || !truthy(&at(&u, "summary")?) {
            return Ok(Value::Null);
        }
        let items = items_of(&u).unwrap_or_default();
        let mut out = Vec::new();
        for k in ["summary", "features", "likely_use", "confidence"] {
            if let Some((_, v)) = items.iter().find(|(key, _)| key.as_str() == Some(k)) {
                out.push((json!(k), v.clone()));
            }
        }
        let views = joined(", ", &at(&u, "views_used")?)?;
        out.push((
            json!("how_it_was_got"),
            json!(format!(
                "looked at from renders of the uploaded part (views: {views}) with its measured sizes - an \
                 impression from pictures, not read from the CAD"
            )),
        ));
        Ok(dict_value(out))
    })
}
