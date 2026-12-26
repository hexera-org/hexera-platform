//! The look at the part a reply owed takes on a turn about the part (agents/intake/reply_writer.with_part_seen):
//! when the words want the part's views (`reply_note.wants_views`), the check holds pictures of it
//! (`part_seen.pick_views` over the check's snapshots, rust/part-seen-views-rs) and no look at them is kept, the look is
//! taken now (`part_seen.look_now` -> `after_scout`): the owner's cache by the upload's sha256 (no call), else one
//! vision call on the reviewer's route (rust/model-inference `call_reviewer_with_tools`, the `describe_part` tool,
//! the views as PNG data URLs with the scout's measured facts, `part_seen.facts_text`), its answer kept in the stored
//! shape (`part_seen.sanitized`) beside the check and under the owner's cache; past 25 s the look is said as not known.
//! The chat route never takes pictures (`reply_writer.chat_sees_pictures`: the intake route's capabilities are tools
//! and reasoning control, set in code), so `part_views` gives nothing and no render goes with the writer's turn.
//!
//! Python's, decided from reads before the request is counted: a view whose object key is no text, a check, look or
//! parts model only Python's `json.loads` reads, the owner's cache entry only Python reads (decided once the caller is
//! known, before anything is written), and PART_UNDERSTANDING_ENABLED holding no boolean (Python does not start).
//! Timing-only: the look's 25 s caps; a look past the cap goes on and is kept when it ends, as Python's thread does.
//! Race-only: what changes in the store between the foresight and the look.

use std::collections::HashMap;
use std::sync::{Arc, Mutex, OnceLock};

use base64::Engine;
use model_inference::router::RoundRequest;
use serde_json::{Map, Value, json};
use sha2::{Digest, Sha256};
use turn_rs::port::{at, equal, is_mapping, py_str};
use vocabulary_rs::port::truthy;

use crate::units::model_card::{self, Doc, F, Fail};

type R<T> = Result<T, String>;

/// reply_writer.SEEN_CAP_S, SEEN_PENDING.
const SEEN_CAP_S: f64 = 25.0;
const SEEN_PENDING: &str = "the app could not look at the part's pictures in time for this turn - what it looks like is not known from the numbers alone";
/// part_seen.FILE, VERSION, FROM, MAX_VIEWS, SYSTEM, TOOL.
const FILE: &str = "part_understanding.json";
const VERSION: i64 = 1;
const FROM: &str = "pictures";
const MAX_VIEWS: i64 = 4;
const SYSTEM: &str = "You are looking at pictures of a CAD part an engineer has just uploaded to a meshing app, with the sizes its measuring step read. Say what the part looks like it is, its main features, and what such a part is usually simulated for (FEA or CFD, and which kind). Use the measured numbers for sizes; the pictures are renders of its surface. If the pictures do not settle what it is, say what it could be and give a low confidence. Answer by calling describe_part.";
const TOOL: &str = r#"{"type": "function", "function": {"name": "describe_part", "description": "Say what the pictured part looks like it is, its main features, and what it is usually simulated for.", "parameters": {"type": "object", "properties": {"summary": {"type": "string", "description": "What the part looks like it is, in one sentence (e.g. a 90-degree pipe elbow with a bolted flange at each end)."}, "features": {"type": "array", "items": {"type": "string"}, "description": "Its main features as seen: holes, flanges, ribs, thin walls, passages, bosses, fillets, how many bodies."}, "likely_use": {"type": "array", "items": {"type": "string"}, "description": "The kinds of simulation a part like this is usually meshed for."}, "confidence": {"type": "number", "minimum": 0, "maximum": 1, "description": "How sure you are of the summary from these pictures."}}, "required": ["summary", "features", "likely_use", "confidence"]}}}"#;

fn now() -> f64 {
    std::time::SystemTime::now()
        .duration_since(std::time::UNIX_EPOCH)
        .map_or(0.0, |d| d.as_secs_f64())
}

/// settings/geometry_check.PART_UNDERSTANDING_ENABLED (`bool_env(..., "true")`); None for a value that is no boolean.
fn enabled() -> Option<bool> {
    let raw = crate::python_api::optional_env("PART_UNDERSTANDING_ENABLED", "");
    let raw = match py_compat::strip(&raw).to_lowercase() {
        s if s.is_empty() => "true".to_owned(),
        s => s,
    };
    match raw.as_str() {
        "true" | "1" | "yes" | "on" => Some(true),
        "false" | "0" | "no" | "off" => Some(false),
        _ => None,
    }
}

/// `part_seen.cache_key(owner_id, sha256)`.
fn cache_key(owner: &str, sha: &str) -> String {
    let digest = Sha256::digest(owner.as_bytes());
    let hex: String = digest.iter().map(|b| format!("{b:02x}")).collect();
    format!(
        "geometry_index/{}/{sha}.understanding.v{VERSION}.json",
        &hex[..32]
    )
}

/// `part_seen._read_json(key)`: the stored dict, None for anything else (Python alone reads some documents).
async fn read_json(key: &str) -> F<Option<Value>> {
    Ok(match model_card::doc(key).await? {
        Doc::Got(v) if is_mapping(&v) => Some(v),
        _ => None,
    })
}

/// `part_seen._write_json(key, value)`: `json.dump(dict(value))`, uploaded as application/json.
async fn write_json(key: &str, value: &Value) -> R<()> {
    let written = crate::stored_json::dumps(&crate::stored_json::from_port(value.clone()));
    crate::storage::put_bytes(key, written.into_bytes(), "application/json").await
}

/// `part_seen.pick_views(snapshots)`.
fn pick_views(snapshots: Option<Value>) -> R<Vec<Value>> {
    part_seen_views_rs::port::pick_views(snapshots, Some(MAX_VIEWS))
}

/// `(read_check(sid) or {}).get("snapshots")`'s views, Ok(None) where reading them raises.
async fn views_of_check(sid: &str) -> F<Option<Vec<Value>>> {
    let check = match model_card::read_check(sid).await {
        Ok(c) => c.filter(truthy).unwrap_or_else(|| json!({})),
        Err(Fail::Raised(_)) => return Ok(None),
        Err(f) => return Err(f),
    };
    if !is_mapping(&check) {
        return Ok(None); // (`.get` on what is no dict: AttributeError)
    }
    let snapshots = model_card::port(at(&check, "snapshots"))?;
    match model_card::port(pick_views(Some(snapshots))) {
        Ok(v) => Ok(Some(v)),
        Err(Fail::Raised(_)) => Ok(None),
        Err(f) => Err(f),
    }
}

/// `reply_writer._has_pictures(sid)`.
async fn has_pictures(sid: &str) -> F<bool> {
    Ok(views_of_check(sid).await?.is_some_and(|v| !v.is_empty()))
}

/// `reply_writer.part_seen_of(sid)`: `part_seen.for_chat(part_seen.load(sid))`, None for any failure.
async fn part_seen_of(sid: &str) -> F<Option<Value>> {
    let got = read_json(&model_card::check_key(sid, FILE)).await?;
    Ok(loaded(got).and_then(|l| for_chat(&l)))
}

/// `part_seen.load`'s `loaded(got)`: the record when it holds a summary.
fn loaded(got: Option<Value>) -> Option<Value> {
    part_seen_chat_rs::port::loaded(got)
        .ok()
        .filter(|v| !v.is_null())
}

/// `part_seen.for_chat(understanding)`, None where it raises.
fn for_chat(understanding: &Value) -> Option<Value> {
    part_seen_chat_rs::port::for_chat(Some(understanding.clone()))
        .ok()
        .filter(truthy)
}

/// `part_seen._bodies(sid)`: the measured bodies as `model_spec._facts` reads them, [] for any failure.
async fn bodies(sid: &str) -> F<Value> {
    let facts = match model_card::facts(sid).await {
        Ok(f) => f.filter(truthy).unwrap_or_else(|| json!({})),
        Err(Fail::Raised(_)) => return Ok(json!([])),
        Err(f) => return Err(f),
    };
    let got = at(&facts, "bodies").and_then(|b| turn_rs::port::items(&b));
    Ok(match got {
        Ok(items) => Value::Array(items.into_iter().filter(is_mapping).collect()),
        Err(_) => json!([]),
    })
}

/// The upload's sha256 as `after_scout` reads it (`str((record.get("source") or {}).get("sha256") or "")`); Err where
/// that raises (the look then ends with none).
fn sha_of(record: &Value) -> R<String> {
    let source = at(record, "source")?;
    if !truthy(&source) {
        return Ok(String::new());
    }
    if !is_mapping(&source) {
        return Err("AttributeError: the upload's source is no dict".into());
    }
    let sha = at(&source, "sha256")?;
    if truthy(&sha) {
        py_str(&sha)
    } else {
        Ok(String::new())
    }
}

/// `part_seen.facts_text(dict(facts or {}), bodies)`; Err for a text holding half of a surrogate pair (foreseen).
fn facts_text(facts: Value, bodies: Value) -> R<String> {
    match part_seen_views_rs::port::facts_text(facts, Some(bodies))? {
        Value::String(t) => Ok(t),
        _ => Err("the measured facts said with half of a surrogate pair".into()),
    }
}

/// The record's facts as `after_scout` hands them to `facts_text` (`record.get("facts")` when a dict, else {}).
fn facts_of(record: &Value) -> R<Value> {
    let facts = at(record, "facts")?;
    Ok(if is_mapping(&facts) { facts } else { json!({}) })
}

/// Before counting (`owner` None) or once the caller is known (`owner` Some, before anything is written): Ok when
/// Rust takes the look the reply makes on a turn about the part exactly as Python would, Err (why) when it is Python's.
pub(super) async fn foresee(sid: &str, owner: Option<&str>) -> Result<(), String> {
    let python = |f: Fail| match f {
        Fail::Python(e) => e,
        Fail::Raised(e) => format!("the look foreseen as raising: {e}"),
    };
    if !has_pictures(sid).await.map_err(python)? {
        return Ok(());
    }
    if part_seen_of(sid).await.map_err(python)?.is_some() {
        return Ok(());
    }
    let Some(on) = enabled() else {
        return Err("PART_UNDERSTANDING_ENABLED holds no boolean".into());
    };
    if !on {
        return Ok(());
    }
    let record = match model_card::read_check(sid).await.map_err(python)? {
        Some(r) if is_mapping(&r) => r,
        _ => return Ok(()),
    };
    let Ok(sha) = sha_of(&record) else {
        return Ok(()); // (after_scout's AttributeError: no look, said as not known)
    };
    if let Some(owner) = owner.filter(|o| !sha.is_empty() && !o.is_empty())
        && let Err(Fail::Python(e)) = read_json(&cache_key(owner, &sha)).await
    {
        return Err(format!("the owner's look cache: {e}"));
    }
    let views = pick_views(Some(at(&record, "snapshots")?))?;
    if views
        .iter()
        .any(|v| !matches!(at(v, "object_key"), Ok(Value::String(_))))
    {
        return Err("a view of the part whose object key is no text".into());
    }
    let bodies = bodies(sid).await.map_err(python)?;
    if let Err(e) = facts_text(facts_of(&record)?, bodies)
        && e.contains("surrogate")
    {
        return Err(e);
    }
    Ok(())
}

/// `with_part_seen(b, conversation, sid, owner_id=owner)`: the note with the part's look on a turn about it. Never fails
/// (the note as it was).
pub(super) async fn with_part_seen(
    b: Value,
    conversation: &Value,
    sid: &str,
    owner: &str,
) -> Value {
    match seen_in(&b, conversation, sid, owner).await {
        Ok(Some(part)) => {
            let mut out = match b {
                Value::Object(m) => m,
                _ => Map::new(),
            };
            out.insert("part".into(), part);
            Value::Object(out)
        }
        Ok(None) => b,
        Err(e) => {
            eprintln!("chat reply: the part's look was not taken ({e})");
            b
        }
    }
}

/// `with_part_seen`'s `try`: the part as the note then holds it, None when the note stays as it is.
async fn seen_in(b: &Value, conversation: &Value, sid: &str, owner: &str) -> R<Option<Value>> {
    let part = at(b, "part")?;
    let mut part = if truthy(&part) {
        reply_did_rs::port::own_dict(&part)?
    } else {
        Map::new()
    };
    let msg = at(b, "their_message")?;
    let msg = if truthy(&msg) { msg } else { json!({}) };
    let words = turn_rs::port::str_or_empty(&at(&msg, "words")?)?;
    if part.get("seen").is_some_and(truthy)
        || sid.is_empty()
        || !reply_note_rs::port::wants_views(words, Some(conversation.clone()))?
    {
        return Ok(None);
    }
    if !has_pictures(sid).await.map_err(|f| raised(&f))? {
        return Ok(None);
    }
    let mut seen = part_seen_of(sid).await.map_err(|f| raised(&f))?;
    if seen.is_none() {
        // `asyncio.wait_for(asyncio.to_thread(_look_now, ...), SEEN_CAP_S)`: the look goes on past the cap
        let (sid_, owner_) = (sid.to_owned(), owner.to_owned());
        let task = tokio::spawn(async move { look_now(&sid_, &owner_).await });
        seen = match tokio::time::timeout(std::time::Duration::from_secs_f64(SEEN_CAP_S), task)
            .await
        {
            Ok(Ok(got)) => got.and_then(|g| for_chat(&g)),
            Ok(Err(_)) => None,
            Err(_) => {
                eprintln!(
                    "chat reply: the look at the part did not finish in time (TimeoutError) - session={sid}"
                );
                None
            }
        };
        if seen.is_none() {
            part.insert("seen_pending".into(), json!(SEEN_PENDING));
        }
    }
    if let Some(s) = seen {
        part.insert("seen".into(), s);
    }
    Ok(Some(Value::Object(part)))
}

/// What only Python reads, met after counting (race-only): the exception the reads' own `except` catches.
fn raised(f: &Fail) -> String {
    match f {
        Fail::Raised(e) | Fail::Python(e) => e.clone(),
    }
}

/// `part_seen._LOOK_LOCKS`: one look at a time per session in this process.
fn lock_of(sid: &str) -> Arc<tokio::sync::Mutex<()>> {
    static LOCKS: OnceLock<Mutex<HashMap<String, Arc<tokio::sync::Mutex<()>>>>> = OnceLock::new();
    let mut held = LOCKS
        .get_or_init(Default::default)
        .lock()
        .unwrap_or_else(std::sync::PoisonError::into_inner);
    held.entry(sid.to_owned()).or_default().clone()
}

/// `part_seen.look_now(sid, owner, timeout_s=SEEN_CAP_S)`: the stored look, else the look taken now on the pictures the
/// record holds; None for none (it never raises).
async fn look_now(sid: &str, owner: &str) -> Option<Value> {
    let lock = lock_of(sid);
    let _held = lock.lock().await;
    let got: F<Option<Value>> = async {
        if let Some(stored) = loaded(read_json(&model_card::check_key(sid, FILE)).await?) {
            return Ok(Some(stored));
        }
        let record = match model_card::read_check(sid).await? {
            Some(r) if truthy(&r) => r,
            _ => json!({}),
        };
        if !is_mapping(&record) {
            return Ok(None); // (`dict(...)` of what is no dict raises: no look)
        }
        if model_card::port(pick_views(Some(model_card::port(at(
            &record,
            "snapshots",
        ))?)))?
        .is_empty()
        {
            return Ok(None);
        }
        let mut record = reply_did_rs::port::own_dict(&record).map_err(Fail::Raised)?;
        record.insert("preview".into(), json!(false));
        Ok(after_scout(sid, owner, &Value::Object(record)).await)
    }
    .await;
    match got {
        Ok(got) => got,
        Err(f) => {
            eprintln!(
                "part understanding: no look for the chat ({}) - session={sid}",
                raised(&f)
            );
            None
        }
    }
}

/// `part_seen.after_scout(sid, owner, record, timeout_s=SEEN_CAP_S)`: the look from the owner's cache, else from one
/// vision call on the record's pictures, stored beside the check and returned; None for none (it never raises).
async fn after_scout(sid: &str, owner: &str, record: &Value) -> Option<Value> {
    let started = now();
    match look_taken(sid, owner, record, started).await {
        Ok(got) => got,
        Err(e) => {
            let text: String = e.chars().take(200).collect();
            eprintln!("part understanding: none made ({text}) - session={sid}");
            None
        }
    }
}

/// `after_scout`'s `try`.
async fn look_taken(sid: &str, owner: &str, record: &Value, started: f64) -> R<Option<Value>> {
    if enabled() != Some(true) || truthy(&at(record, "preview")?) {
        return Ok(None);
    }
    let sha = sha_of(record)?;
    let check_key = model_card::check_key(sid, FILE);
    if !sha.is_empty() && !owner.is_empty() {
        let cached = read_json(&cache_key(owner, &sha))
            .await
            .map_err(|f| raised(&f))?;
        if let Some(cached) = cached.filter(truthy)
            && equal(&at(&cached, "version")?, &json!(VERSION))
            && truthy(&at(&cached, "summary")?)
        {
            let mut out = reply_did_rs::port::own_dict(&cached)?;
            out.insert("reused".into(), json!(true));
            let out = Value::Object(out);
            write_json(&check_key, &out).await?;
            eprintln!(
                "part understanding: the same file was seen before - reused, no call (CHAT-llm9) - session={sid}"
            );
            return Ok(Some(out));
        }
    }
    let views = pick_views(Some(at(record, "snapshots")?))?;
    if views.is_empty() {
        return Ok(None);
    }
    let facts = facts_of(record)?;
    let mut parts = Vec::new();
    let mut used = Vec::new();
    for v in &views {
        let name = py_str(&at(v, "name")?)?;
        let Value::String(key) = at(v, "object_key")? else {
            return Err("a view whose object key is no text".into());
        };
        match crate::storage::read_object(&key).await {
            Ok(raw) => {
                let url = format!(
                    "data:image/png;base64,{}",
                    base64::engine::general_purpose::STANDARD.encode(&raw)
                );
                parts.push(json!({"type": "image_url", "image_url": {"url": url}}));
                used.push(name);
            }
            Err(e) => eprintln!(
                "part understanding: view {name} unavailable ({})",
                e.class()
            ),
        }
    }
    if parts.is_empty() {
        return Ok(None);
    }
    let bodies = bodies(sid).await.map_err(|f| raised(&f))?;
    let text = facts_text(facts, bodies)?;
    let text = format!("{text}\nPictures, in order: {}.", used.join(", "));
    let mut content = vec![json!({"type": "text", "text": text})];
    content.extend(parts);
    let messages = vec![
        json!({"role": "system", "content": SYSTEM}),
        json!({"role": "user", "content": content}),
    ];
    let raw = tokio::time::timeout(
        std::time::Duration::from_secs_f64(SEEN_CAP_S),
        ask(messages, sid, owner),
    )
    .await
    .map_err(|_| "TimeoutError: ".to_owned())??;
    let Some(got) = part_seen_views_rs::port::sanitized(raw)? else {
        eprintln!("part understanding: the model gave no description (CHAT-llm9) - session={sid}");
        return Ok(None);
    };
    let mut out = reply_did_rs::port::own_dict(&got)?;
    out.insert("views_used".into(), json!(used));
    out.insert("from".into(), json!(FROM));
    out.insert("version".into(), json!(VERSION));
    // `round(time.time() - started, 1)`
    let took: f64 = format!("{:.1}", now() - started).parse().unwrap_or(0.0);
    out.insert("seconds".into(), json!(took));
    let out = Value::Object(out);
    write_json(&check_key, &out).await?;
    if !sha.is_empty() && !owner.is_empty() {
        write_json(&cache_key(owner, &sha), &out).await?;
    }
    eprintln!(
        "part understanding: stored from {} views (CHAT-llm9) - session={sid}",
        used.len()
    );
    Ok(Some(out))
}

/// `part_seen._ask_model(messages, ...)`: the reviewer's route with `describe_part`; the first such call's arguments
/// read by `json.loads` (None where it refuses them, and with no such call). Err (the class) when the call raises.
async fn ask(messages: Vec<Value>, sid: &str, owner: &str) -> R<Value> {
    let tool: Value = serde_json::from_str(TOOL).map_err(|e| e.to_string())?;
    let mut r = RoundRequest::new(messages);
    r.tools = Some(vec![tool]);
    r.job_id = format!("part-understanding-{sid}");
    r.user_id = owner.to_owned();
    let got = model_inference::router::call_reviewer_with_tools(r)
        .await
        .map_err(|e| e.class.clone())?;
    for c in &got.tool_calls {
        if c.name == "describe_part" {
            return Ok(
                crate::stored_json::loads_for_ports(c.arguments.as_bytes()).unwrap_or(Value::Null)
            );
        }
    }
    Ok(Value::Null)
}
