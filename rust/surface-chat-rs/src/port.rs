//! The Rust port of `src/meshpipeline/application/surface_chat.py`: SURF-20, what the chat is told of a B-rep file with
//! no closed solid - what the file holds, what that means for an FEA mesh, where the surface reading stands and the
//! shell thickness said. The reading's helpers are application/surface_check's, ported in fea-check-rs.

#![forbid(unsafe_code)]

use fea_check_rs::port::surface::{
    cad_without_solid, reading_of, reading_pending, said_shell, unread_why, user_texts,
};
use serde_json::{Value, json};
use turn_rs::port::carry::{call, relone, unlone};
use turn_rs::port::{at, general, str_or_empty};
use vocabulary_rs::port::truthy;

type R<T> = Result<T, String>;

const SURFACE: &str = "surface";
const GAP: &str = "gap";
const CHAT_RULE: &str = "SURF-20";
const CHAT_MEANS: &str = "the file holds surfaces only - no closed solid - so there is no volume to fill with solid \
                          elements: its FEA mesh can only be a shell mesh, 2-D plate elements on that surface (a shell \
                          mesh IS an FEA mesh, the usual one for thin sheet parts). A solid mesh needs the part as one \
                          closed solid";

/// `_CHAT_READING`: the surface reading's kind, in the chat's words.
fn chat_reading(kind: &str) -> Option<&'static str> {
    match kind {
        SURFACE => Some("read as a surface: it is meshed as a shell"),
        GAP => Some(
            "its faces nearly close into one but leave small gaps, so it is read neither as a solid nor as a sheet \
             until the gaps are closed or a shell is asked for",
        ),
        "closed" => Some("its faces close into one: it is meshed as a solid"),
        _ => None,
    }
}

/// Port of `chat_fact` (`src/meshpipeline/application/surface_chat.py`): None for every other file, and None where
/// the Python's `except Exception` answers it.
pub fn chat_fact(
    facts: Option<Value>,
    messages: Option<Value>,
    live: Option<Value>,
) -> Result<Value, String> {
    let _call = call();
    let live = live.is_none_or(|v| truthy(&v));
    let got = (|| -> R<Option<Value>> {
        let facts = unlone(facts.unwrap_or_default())?;
        let messages = unlone(messages.unwrap_or_default())?;
        fact(&facts, &messages, live)
    })();
    Ok(got.ok().flatten().map_or(Value::Null, relone))
}

/// The body of `chat_fact`'s `try`.
fn fact(facts: &Value, messages: &Value, live: bool) -> R<Option<Value>> {
    if !cad_without_solid(facts)? {
        return Ok(None);
    }
    let r = reading_of(facts)?;
    let kind = match &r {
        Some(r) if truthy(r) => str_or_empty(&at(r, "kind")?)?,
        _ => String::new(),
    };
    if kind == "closed" || kind != SURFACE && fea_check_rs::port::solid(facts)? {
        return Ok(None);
    }
    let mut out =
        json!({"rule": CHAT_RULE, "no_closed_solid": true, "what_that_means": CHAT_MEANS});
    if let Some(said) = chat_reading(&kind) {
        out["surface_reading"] = json!(said);
        if kind == SURFACE || kind == GAP && said_shell(facts, messages)? {
            out["meshed_as"] = json!("shell");
        }
    } else if reading_pending(facts, live)? {
        out["surface_reading"] =
            json!("still being read as a surface, to mesh as a shell (it takes a few minutes)");
        out["meshed_as"] = json!("shell");
    } else {
        let why = unread_why(facts, live)?;
        if !why.is_empty() {
            out["surface_reading"] = json!(format!("it could not be read as a surface: {why}"));
        }
    }
    // `thickness_of(messages) if messages else None`, and its `mm`
    let mm = if truthy(messages) {
        at(
            &shell_thickness_rs::port::read_data(json!(user_texts(messages)?))?,
            "mm",
        )?
    } else {
        Value::Null
    };
    let given = mm.as_f64().is_some_and(|x| x > 0.0);
    out["shell_thickness"] = json!(if given {
        format!("{} mm, as they said", general(&mm)?)
    } else {
        "not given yet - a shell needs one, which they can say in words".to_owned()
    });
    Ok(Some(out))
}
