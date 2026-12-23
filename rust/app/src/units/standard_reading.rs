//! The reading of a team's meshing standard at save time (`meshing_standard_service.save`'s reading step and
//! `engines/meshing_standard.read_at_save`), on rust/model-inference: the reading kept with the stored row when it
//! answers these same words (`MS.kept_reading`), else the builder model asked once now, through the process's
//! router as `runtime/composition.py` installs it (`crate::models`: the decision cache, the telemetry sink and the
//! capacity controller come with it), and its answer kept as `{"key", "arguments", "read_at"}`.
//!
//! The question, its tool, its key and the answer's tool call are notes-question-rs (`engines/notes_question.py`,
//! moved unchanged out of mesh_requirements and meshing_standard): the provider is sent byte for byte what Python
//! sends. Every failure is Python's: an error of the call (a refusal by the router, a provider error past its
//! retries, a timeout of the 60 s the save waits), a failure marker, or an answer with no `mesh_requirements` call
//! is no reading, and the words are saved unread. An answer whose arguments are malformed is still the reading
//! (Python keeps it: the page's lines then say it was not read).
//!
//! Kept in Python: the page's lines for a read standard (`MS.understood`, the reader's whole rules engine,
//! engines/mesh_requirements.check), which `tenant_scope::standard_view` asks the geometry service for. Used only
//! when `crate::models::ready()`; otherwise the geometry service reads the words as before.

use model_inference::router::RoundRequest;
use notes_question_rs::port as question;
use serde_json::{Value, json};

/// `engines/meshing_standard.SAVE_WAIT_S`: how long the reading at save time may take.
const SAVE_WAIT_S: f64 = 60.0;

/// The reading saved with the words `text` (already as `save` keeps them: CRLF folded, stripped): the row's
/// own reading when it answers them, else the builder model's, else null. `row`: the stored row's text and
/// reading, None without one.
pub async fn reading(
    text: &str,
    user_id: &str,
    row: Option<(&str, Option<&Value>)>,
) -> Result<Value, String> {
    if let Some((row_text, Some(row_reading))) = row {
        // `same = row.text == t and MS.kept_reading({"text": t, "reading": row.reading}) is not None`
        if row_text == text && kept(text, row_reading)? {
            return Ok(row_reading.clone());
        }
    }
    if text.is_empty() {
        return Ok(Value::Null);
    }
    Ok(read_at_save(text, user_id).await?.unwrap_or(Value::Null))
}

/// Whether `MS.kept_reading` keeps the stored reading for these words. It reads only the reading's `key` and
/// `arguments`, and of the arguments only that they are a str: the port is asked with exactly those, the arguments
/// as "" and a key that holds U+10F800..U+10FFFF (which the notes ports' carry refuses, and which can never be the
/// 16 hex digits asked for) as null, so a reading Python stored with such characters reads as in Python.
fn kept(text: &str, reading: &Value) -> Result<bool, String> {
    let Value::Object(fields) = reading else {
        return Ok(false);
    };
    let key = fields
        .get("key")
        .filter(|k| !held(&k.to_string()))
        .cloned()
        .unwrap_or(Value::Null);
    let arguments = match fields.get("arguments") {
        Some(Value::String(_)) => json!(""),
        _ => Value::Null,
    };
    let shown = json!({ "text": text, "reading": { "key": key, "arguments": arguments } });
    Ok(question::kept_reading(Some(shown), None)?.is_some())
}

/// Whether a text holds U+10F800..U+10FFFF, which the notes ports' carry refuses (it stands for lone surrogates).
fn held(text: &str) -> bool {
    text.chars().any(|c| u32::from(c) >= 0x10_F800)
}

/// `MS.read_at_save`: `{"key", "arguments", "read_at"}`, or None when the model gave no usable answer in time.
async fn read_at_save(text: &str, user_id: &str) -> Result<Option<Value>, String> {
    // `t = str(text or "").strip()`: `save` stripped the words already, and `reading` asks only for words
    let msgs = question::messages(Value::String(text.to_owned()))?;
    let tool = question::tool()?;
    let choice = question::_choice(tool.clone())?;
    let mut r = RoundRequest::new(msgs.clone());
    r.tools = Some(vec![tool.clone()]);
    r.tool_choice = choice;
    r.user_id = user_id.to_owned();
    let call = model_inference::router::call_builder_model(r);
    let rr = match tokio::time::timeout(std::time::Duration::from_secs_f64(SAVE_WAIT_S), call).await
    {
        Ok(Ok(rr)) => rr,
        Ok(Err(e)) => {
            eprintln!("meshing standard: not read at save time ({})", e.class);
            return Ok(None);
        }
        Err(_) => {
            eprintln!("meshing standard: not read at save time (TimeoutError)");
            return Ok(None);
        }
    };
    if !rr.failure_marker.is_empty() {
        eprintln!(
            "meshing standard: not read at save time ({})",
            rr.failure_marker
        );
        return Ok(None);
    }
    // `MR._args_of(rr)`: the port says which call answers (`str(arguments or "")`); the arguments themselves come
    // back as the provider sent them, so a str the notes ports' carry refuses (U+10F800..U+10FFFF) reads as in Python
    let calls: Value = rr
        .tool_calls
        .iter()
        .enumerate()
        .map(|(i, c)| {
            let shown = if c.arguments.is_empty() {
                String::new()
            } else {
                i.to_string()
            };
            // a name holding those characters is no `mesh_requirements` either
            let name = if held(&c.name) { "" } else { c.name.as_str() };
            json!({ "name": name, "arguments": shown })
        })
        .collect::<Vec<_>>()
        .into();
    let Some(which) = question::answer_of(calls)? else {
        return Ok(None);
    };
    let args = match which.as_str().and_then(|i| i.parse::<usize>().ok()) {
        Some(i) => rr
            .tool_calls
            .get(i)
            .map(|c| c.arguments.clone())
            .unwrap_or_default(),
        None => String::new(),
    };
    Ok(Some(json!({
        "key": question::_key(Value::Array(msgs), tool)?,
        "arguments": args,
        "read_at": chrono::Utc::now().format("%Y-%m-%dT%H:%M:%S+00:00").to_string(),
    })))
}
