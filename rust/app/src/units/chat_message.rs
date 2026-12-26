//! `POST /api/v1/chat/message` (`api/v1/chat.py` `chat_message` -> `_chat_turn` -> `message.accept`), the outcomes
//! that change nothing:
//! - the 422s FastAPI gives for a `ChatMessageWithContext` body: the body's JSON refused, a body that is no object,
//!   `session_id` and `content` refused, and the model's own "The message is empty." (`_words_or_carried`: no words by
//!   `str.strip` and nothing carried), each after the credential's refusal as FastAPI orders them (the JSON's own
//!   refusal before it);
//! - the 404 "Session not found" when nothing was written before it: with faces picked, `_picked_faces` finds no
//!   session in the caller's tenant scope (`get_for_owner`); with none, `accept` finds no row of the caller's own
//!   (`get_for_update`, owner only) and `_keep_unasked_before` had no session in scope to keep replies in;
//! - the 422 a face pick is refused with when a face picked is not on the session's face map (`_picked_faces` ->
//!   `face_pick.verify`'s dropped faces -> `face_pick.refused`), when nothing was written before it: no turn nobody
//!   typed has ended (`_keep_unasked_before` keeps nothing) and the map is read here as Python reads it (face_map.rs:
//!   the check, the map it names, rust/face-map-read; face-reads-rs `dropped_data`, `refused_line`).
//!
//! A typed message (with or without a context) on the caller's own session, on a part Opus owns at the plan step with
//! no run, is answered here as Python answers it (`opus_turn.rs`: the message appended under the row lock, Opus's turn
//! queued with the context the message was sent with, the context kept beside it, the reply with Opus's brief and the
//! card), foreseen before counting; and so is a message whose picked faces are all on the session's face map: the faces
//! as `face_pick.verify` keeps them (face-reads-rs `kept_on`: the map's label and signature, face-hits-rs) go with the
//! message and with Opus's turn (opus_turn.rs `turn_with`). Either may carry attachments (the ids from
//! `POST /api/v1/chat/attachments`): the files the session holds are kept with the message, a text file's read text on
//! its row, and its pictures go with Opus's turn (units/chat_message_files.rs; nothing of a file is read but its text
//! kept in the store when it was attached).
//!
//! Everything else goes to Python, decided before anything is counted: a body whose `attachments`, `faces` or
//! `context` pydantic would refuse or convert (their items come first in its list), attachment ids holding half of a
//! surrogate pair, a session index only Python reads or with an entry `public` raises on, a read text holding a NUL,
//! a face pick on a session in scope whose map only Python reads, whose faces' signatures JSON cannot hold, or whose
//! refusal comes after a turn nobody typed ended (its reply is kept first), a body holding a key `jsonable_encoder` drops from a 422's `input` (`_sa...`), a 422 of
//! the gzip size when the relay asks for the encoding by name (`x-relay-encoding`), and every turn (the message is
//! appended under the row lock; Opus's turn or the intake's).
//! Checked by rust/tools/check_chat_message.sh.

use std::collections::HashMap;
use std::sync::LazyLock;

use axum::body::Bytes;
use axum::extract::Request;
use axum::http::StatusCode;
use axum::response::Response;
use futures_util::StreamExt;
use serde_json::{Value, json};
use sqlx::Row;

use super::super::projects::{scope, to_python};
use crate::auth::{self, Credential, Principal};
use crate::python_api;
use crate::validation::py_json::{self, Loaded, Py};
use crate::validation::{self, BodySpec, Checked, Default, Field, Kind, Spec};

const UNIT: &str = "chat_message";

/// `ChatMessageIn`'s own fields, as pydantic lists them after `_Carried`'s `attachments` and `faces` (judged apart:
/// `carried_ok`). `context` (`dict | None = None`) is judged there too.
static SPEC: Spec = Spec {
    path: &[],
    query: &[],
    body: BodySpec::Model(&[
        Field {
            name: "session_id",
            kind: Kind::Uuid,
            default: Default::Required,
        },
        Field {
            name: "content",
            kind: Kind::Str { min: 0, max: None },
            default: Default::Str(""),
        },
    ]),
};

/// A required field no body holds: its `missing` item carries the body as FastAPI renders a refusal's `input`, which
/// is what the model validator's `value_error` carries too.
static WHOLE: Spec = Spec {
    path: &[],
    query: &[],
    body: BodySpec::Model(&[Field {
        name: "\u{0}chat_message: the body as received",
        kind: Kind::Bool,
        default: Default::Required,
    }]),
};

/// `MAX_ATTACHMENTS`, `MAX_FACES` (api/schemas/chat.py).
const MAX_ATTACHMENTS: usize = 5;
const MAX_FACES: usize = 20;
/// `FaceRef.id`'s pattern; pydantic-core matches it with the same `regex` crate.
static FACE_ID: LazyLock<regex::Regex> = LazyLock::new(|| {
    regex::Regex::new(r"^(Part_\d+_)?(Face|Region)_\d+$").expect("a fixed pattern")
});

/// `FaceRef` exactly as sent (extra keys are ignored, as pydantic ignores them).
fn face_ok(v: &Py) -> bool {
    let Py::Dict(pairs) = v else { return false };
    let get = |k: &str| pairs.iter().find(|(n, _)| n == k).map(|(_, v)| v);
    let id_ok =
        matches!(get("id"), Some(Py::Str(s)) if s.chars().count() <= 40 && FACE_ID.is_match(s));
    let label_ok = match get("label") {
        None => true,
        Some(Py::Str(s)) => s.chars().count() <= 80,
        Some(_) => false,
    };
    id_ok && label_ok
}

/// What the message carries, when pydantic takes `attachments`, `faces` and `context` as they are: `Some(faces
/// picked, carries())`; `None` for a value it would refuse (Python judges the body then).
fn carried_ok(doc: &Py) -> Option<(bool, bool)> {
    let Py::Dict(pairs) = doc else {
        return Some((false, false));
    };
    let get = |k: &str| pairs.iter().find(|(n, _)| n == k).map(|(_, v)| v);
    let attachments = match get("attachments") {
        None => 0,
        Some(Py::List(a))
            if a.len() <= MAX_ATTACHMENTS && a.iter().all(|x| matches!(x, Py::Str(_))) =>
        {
            a.len()
        }
        Some(_) => return None,
    };
    let faces = match get("faces") {
        None => 0,
        Some(Py::List(a)) if a.len() <= MAX_FACES && a.iter().all(face_ok) => a.len(),
        Some(_) => return None,
    };
    match get("context") {
        None | Some(Py::None | Py::Dict(_)) => {}
        Some(_) => return None,
    }
    Some((faces > 0, attachments > 0 || faces > 0))
}

/// The attachment ids a body carries as pydantic takes them (`list[str]`, judged by `carried_ok`), in the order sent;
/// None when one holds half of a surrogate pair (not read here).
fn attached_of(doc: &Py) -> Option<Vec<String>> {
    let Py::Dict(pairs) = doc else {
        return Some(Vec::new());
    };
    match pairs
        .iter()
        .find(|(n, _)| n == "attachments")
        .map(|(_, v)| v)
    {
        Some(Py::List(items)) => items
            .iter()
            .map(|x| match x {
                Py::Str(s) => Some(s.clone()),
                _ => None,
            })
            .collect(),
        _ => Some(Vec::new()),
    }
}

/// The context a message carries, as `_engineer_reply` reads it.
enum Context {
    /// none, null or `{}` (`context and not first` is false for all three: no context is kept, and Opus's turn is
    /// asked without one)
    None,
    /// a dict with items, as the ported units take it (`stored_json::loads_for_ports` of the body: `json.loads`, as
    /// Starlette reads it)
    Given(Value),
    /// anything else (pydantic refuses it, or it is not read here): Python's
    Python,
}

fn context_of(doc: &Py, body: &[u8]) -> Context {
    let Py::Dict(pairs) = doc else {
        return Context::None;
    };
    match pairs.iter().find(|(n, _)| n == "context").map(|(_, v)| v) {
        None | Some(Py::None) => Context::None,
        Some(Py::Dict(items)) if items.is_empty() => Context::None,
        Some(Py::Dict(_)) => match crate::stored_json::loads_for_ports(body) {
            Some(Value::Object(mut doc)) => match doc.remove("context") {
                Some(ctx @ Value::Object(_)) => Context::Given(ctx),
                _ => Context::Python,
            },
            _ => Context::Python,
        },
        Some(_) => Context::Python,
    }
}

/// Whether FastAPI's 422 renders the body as it came: `jsonable_encoder` (sqlalchemy_safe) drops every dict key
/// starting with `_sa`, at any depth, which the shared renderer keeps; such a body is Python's.
fn held_whole(doc: &Py) -> bool {
    match doc {
        Py::Dict(pairs) => pairs
            .iter()
            .all(|(k, v)| !k.starts_with("_sa") && held_whole(v)),
        Py::List(items) => items.iter().all(held_whole),
        _ => true,
    }
}

/// `pieces.ASK`: the relay asks for a compressed reply's encoding by name.
const RELAY_ASK: &str = "x-relay-encoding";

/// Whether the 422 of these items reaches Starlette's gzip floor (8192 bytes) on a request whose relay asks for the
/// encoding by name (`RelayEncoding`, api/middleware/pieces.py), which the replies answered here do not give: such a
/// request is Python's. The 422 is rendered as it would be sent and measured.
async fn relay_gzip_size(headers: &axum::http::HeaderMap, items: &[Value]) -> bool {
    if !headers.contains_key(RELAY_ASK) {
        return false;
    }
    let res = validation::refused(items.to_vec());
    axum::body::to_bytes(res.into_body(), usize::MAX)
        .await
        .map_or(true, |b| b.len() >= 8192)
}

/// The body pydantic would have refused with `_words_or_carried`'s `value_error`, rendered as FastAPI renders it;
/// `None` when the body cannot be rendered here (Python's then).
fn empty_message(content_type: Option<&str>, body: &[u8]) -> Option<Value> {
    let Checked::Refused(r) = validation::check(&WHOLE, &HashMap::new(), None, content_type, body)
    else {
        return None;
    };
    let [item] = r.items.as_slice() else {
        return None;
    };
    let input = item.get("input")?.clone();
    Some(json!({
        "type": "value_error",
        "loc": ["body"],
        "msg": "Value error, The message is empty.",
        "input": input,
        "ctx": { "error": {} },
    }))
}

/// Where the session stands for the caller, as read before anything is counted.
enum Peek {
    /// Python's 404, with nothing written before it.
    NotFound,
    /// Python's 422 for faces not on the face map (`face_pick.refused`'s line, read again after counting), with nothing
    /// written before it.
    Refused,
    /// A session Python goes on with (the face pick, or the turn).
    Python,
    /// A typed message on Opus's part at the plan step (`opus_turn`).
    Opus,
    /// A message whose picked faces are all on the session's face map, on Opus's part: the turn with the faces as
    /// `face_pick.verify` keeps them (the map's label and signature; opus_turn.rs `turn_with`).
    OpusFaces(Value),
    /// A typed message on a part no Opus path owns while its run goes (`intake_turn`).
    Intake,
}

/// What `_picked_faces` comes to on a session in the caller's scope.
enum Picked {
    /// Its 422 (a face not on the map), with nothing kept first: the line.
    Refused(String),
    /// Every face on the map: the faces as `verify` keeps them.
    Kept(Value),
    /// Python's: a reply kept first before the 422, a map only Python reads, a signature JSON cannot hold.
    Python,
}

/// `chat_extras.unasked_done(sid)` is not empty: a turn nobody typed has ended, so `_keep_unasked_before` keeps its reply
/// first (opus_turn.rs `unasked_done`). Err for a record only Python reads.
async fn unasked_ended(sid: &str) -> Result<bool, String> {
    Ok(vocabulary_rs::port::truthy(
        &super::opus_turn::unasked_done(sid).await?,
    ))
}

/// `_keep_unasked_before` then `_picked_faces` (`face_pick.verify`, face-reads-rs `kept_on` / `dropped_data`) on a session
/// in the caller's scope.
async fn picked_read(sid: &str, picked: &Value) -> Result<Picked, String> {
    use super::face_map::{Kept, kept, part_names};
    let faces = picked.as_array().map_or(&[][..], Vec::as_slice);
    let (kept, dropped) = match kept(sid).await? {
        Kept::NoMap => (
            Vec::new(),
            face_reads_rs::port::dropped_data(None, picked.clone())?,
        ),
        Kept::Map(m, scale) => {
            // `part_names(sid) if fm is not None and any("_Face_" in n for n in fm.names[:1]) else {}`
            let part = face_hits_rs::port::names(&m)
                .first()
                .is_some_and(|n| n.contains("_Face_"));
            let names = if part {
                part_names(sid).await
            } else {
                json!({})
            };
            face_reads_rs::port::kept_on(&m, scale, &names, faces)?
        }
        Kept::Python => return Ok(Picked::Python),
    };
    if !dropped.is_empty() {
        if unasked_ended(sid).await.unwrap_or(true) {
            return Ok(Picked::Python);
        }
        return Ok(
            match face_reads_rs::port::refused_line(Value::Array(dropped)) {
                Ok(line) => Picked::Refused(line),
                Err(_) => Picked::Python,
            },
        );
    }
    let kept = Value::Array(kept);
    Ok(if super::face_map::unwritable(&kept) {
        Picked::Python
    } else {
        Picked::Kept(kept)
    })
}

/// The line the send is refused with when a face picked is not on the face map and nothing was kept first; None when
/// Python goes on, or the faces go with the turn.
async fn refusal(sid: &str, picked: &Value) -> Result<Option<String>, String> {
    Ok(match picked_read(sid, picked).await? {
        Picked::Refused(line) => Some(line),
        Picked::Kept(_) | Picked::Python => None,
    })
}

/// The faces a body carries as `[f.model_dump() for f in faces]` (`FaceRef`: id, label), when it carries any.
fn picked_of(body: &[u8]) -> Option<Value> {
    let Ok(Value::Object(doc)) = serde_json::from_slice::<Value>(body) else {
        return None;
    };
    let faces = doc.get("faces")?.as_array().filter(|a| !a.is_empty())?;
    let dumped: Option<Vec<Value>> = faces
        .iter()
        .map(|f| {
            let id = f.get("id")?.as_str()?;
            let label = f.get("label").map_or(Some(""), Value::as_str)?;
            Some(json!({"id": id, "label": label}))
        })
        .collect();
    dumped.map(Value::Array)
}

/// `_keep_unasked_before`, `_picked_faces` and `accept` up to their first write: the row (`get_for_update` compares
/// the owner alone) and whether it is in the caller's tenant scope (`get_for_owner`).
/// `faces`: the faces picked (`picked_of`; a body whose faces are not read here never reaches this); `plain`: the
/// words of a message that carries no faces; `context`: the context it carries; `attachments`: the ids it carries.
async fn peek(
    p: &Principal,
    session_id: uuid::Uuid,
    faces: Option<&Value>,
    plain: Option<&str>,
    with_faces: Option<&str>,
    context: Option<&Value>,
    attachments: &[String],
) -> Result<Peek, String> {
    let pool = crate::db::pool().ok_or("database settings unreadable")?;
    let (where_, arg) = scope("chat_sessions", p);
    let row = sqlx::query(&format!(
        "SELECT chat_sessions.owner_id, COALESCE({where_}, false) AS scoped FROM chat_sessions \
         WHERE chat_sessions.id = $2::uuid"
    ))
    .bind(&arg)
    .bind(session_id)
    .fetch_optional(pool)
    .await
    .map_err(|e| e.to_string())?;
    let Some(row) = row else {
        return Ok(Peek::NotFound);
    };
    let owner: String = row.try_get("owner_id").map_err(|e| e.to_string())?;
    let scoped: bool = row.try_get("scoped").map_err(|e| e.to_string())?;
    // with faces: `_picked_faces`' 404 unless the tenant scope holds it; without: accept's unless the owner's own, and
    // a session in scope may have had replies kept in it first (`_keep_unasked_before`)
    let found = if faces.is_some() {
        scoped
    } else {
        scoped || owner == p.owner_id
    };
    if !found {
        return Ok(Peek::NotFound);
    }
    if let Some(picked) = faces {
        return Ok(
            match picked_read(&session_id.hyphenated().to_string(), picked).await? {
                Picked::Refused(_) => Peek::Refused,
                Picked::Kept(kept) => match with_faces {
                    Some(content)
                        if owner == p.owner_id
                            && super::opus_turn::foresee_with(
                                p,
                                session_id,
                                content,
                                context,
                                &kept,
                                attachments,
                            )
                            .await? =>
                    {
                        Peek::OpusFaces(kept)
                    }
                    _ => Peek::Python,
                },
                Picked::Python => Peek::Python,
            },
        );
    }
    if let Some(content) = plain
        && scoped
        && owner == p.owner_id
        && super::opus_turn::foresee_with(p, session_id, content, context, &json!([]), attachments)
            .await?
    {
        return Ok(Peek::Opus);
    }
    // a part no Opus path owns, meeting a run still going (agent V: units/message_runs/intake_turn.rs), with no files
    if let Some(content) = plain
        && attachments.is_empty()
        && scoped
        && owner == p.owner_id
        && super::intake_turn::foresee(p, session_id, content).await?
    {
        return Ok(Peek::Intake);
    }
    Ok(Peek::Python)
}

/// The largest body read here; a longer one streams on to Python whole, as the proxy sends it.
const BODY_READ_MAX: usize = 1024 * 1024;

/// The body when it is at most `BODY_READ_MAX` bytes; else the body as it came (what was read put back in front).
async fn read_body(body: axum::body::Body) -> Result<Bytes, axum::body::Body> {
    let mut stream = body.into_data_stream();
    let mut read: Vec<Bytes> = Vec::new();
    let mut size = 0usize;
    while let Some(chunk) = stream.next().await {
        let failed = match chunk {
            Ok(chunk) => {
                size += chunk.len();
                read.push(chunk);
                if size <= BODY_READ_MAX {
                    continue;
                }
                None
            }
            Err(e) => Some(e),
        };
        let head = futures_util::stream::iter(read.into_iter().map(Ok::<_, axum::Error>));
        return Err(match failed {
            None => axum::body::Body::from_stream(head.chain(stream)),
            Some(e) => {
                axum::body::Body::from_stream(head.chain(futures_util::stream::iter([Err(e)])))
            }
        });
    }
    Ok(read.concat().into())
}

pub async fn handle(req: Request) -> Response {
    let (parts, body) = req.into_parts();
    let bytes = match read_body(body).await {
        Ok(bytes) => bytes,
        Err(whole) => return to_python(Request::from_parts(parts, whole)).await,
    };
    let back = |parts, bytes: Bytes| Request::from_parts(parts, axum::body::Body::from(bytes));
    let content_type = match parts.headers.get("content-type").map(|v| v.to_str()) {
        None => None,
        Some(Ok(ct)) => Some(ct.to_owned()),
        Some(Err(_)) => return to_python(back(parts, bytes)).await,
    };
    let checked = validation::check(
        &SPEC,
        &HashMap::new(),
        parts.uri.query(),
        content_type.as_deref(),
        &bytes,
    );
    // what the body carries beside its words; a value pydantic would refuse there comes first in its list: Python's
    // (and the attachment ids as sent, `list[str]`: one holding half of a surrogate pair is Python's)
    let (carried, context, attached) = match py_json::loads(&bytes) {
        Loaded::Value(doc) if held_whole(&doc) => (
            carried_ok(&doc),
            context_of(&doc, &bytes),
            attached_of(&doc),
        ),
        Loaded::Value(_) => (None, Context::Python, None),
        _ => (Some((false, false)), Context::None, Some(Vec::new())),
    };
    let (values, faces) = match (checked, carried) {
        (Checked::Python, _) | (_, None) => return to_python(back(parts, bytes)).await,
        (Checked::Refused(r), Some(_)) => {
            if relay_gzip_size(&parts.headers, &r.items).await {
                return to_python(back(parts, bytes)).await;
            }
            return validation::refused_behind_owner(back(parts, bytes), r).await;
        }
        (Checked::Valid(v), Some((faces, carries))) => {
            let words = v.str("content").unwrap_or_default();
            if py_compat::strip(words).is_empty() && !carries {
                let Some(item) = empty_message(content_type.as_deref(), &bytes) else {
                    return to_python(back(parts, bytes)).await;
                };
                if relay_gzip_size(&parts.headers, std::slice::from_ref(&item)).await {
                    return to_python(back(parts, bytes)).await;
                }
                return validation::refused_for_owner(back(parts, bytes), vec![item]).await;
            }
            (v, faces)
        }
    };
    let Some(session_id) = values.uuid("session_id") else {
        return to_python(back(parts, bytes)).await;
    };
    let words = values.str("content").unwrap_or_default().to_owned();
    // the faces picked, as `_picked_faces` reads them (a body serde reads otherwise than `json.loads` is Python's)
    let picked = match faces {
        true => match picked_of(&bytes) {
            Some(picked) => Some(picked),
            None => return to_python(back(parts, bytes)).await,
        },
        false => None,
    };
    let Some(attachments) = attached else {
        return to_python(back(parts, bytes)).await;
    };
    // a message with no faces picked, its files with it or none; or one whose faces go with its words to Opus's turn
    let plain = (picked.is_none() && !matches!(context, Context::Python)).then_some(words.as_str());
    let with_faces =
        (picked.is_some() && !matches!(context, Context::Python)).then_some(words.as_str());
    let context = match context {
        Context::Given(ctx) => Some(ctx),
        Context::None | Context::Python => None,
    };
    // decided before counting: a session Python goes on with is Python's, and so is a read that failed
    // (a read before counting: no key stamp, no plan count)
    let peeked = match auth::peek(&parts.headers).await {
        Credential::Resolved(p) => {
            match peek(
                &p,
                session_id,
                picked.as_ref(),
                plain,
                with_faces,
                context.as_ref(),
                &attachments,
            )
            .await
            {
                Ok(Peek::Python) | Err(_) => return to_python(back(parts, bytes)).await,
                Ok(found) => Some(found),
            }
        }
        _ => None,
    };
    let again = (
        parts.method.clone(),
        parts.uri.clone(),
        parts.headers.clone(),
        bytes,
    );
    let req = Request::from_parts(parts, axum::body::Body::empty());
    let counted = crate::rate_limit::plan(&req);
    // (the plan counted with: a refund gives back exactly the keys it incremented, the caller's address included)
    let given_back = counted.clone();
    let headers = req.headers().clone();
    drop(req);
    if let Some(limited) = crate::rate_limit::enforce(counted).await {
        return limited;
    }
    // (what the key's plan counted is given back with the transport's count when Python answers after all)
    let (credential, plan_count) = auth::resolve_counted(&headers).await;
    let p = match credential {
        Credential::Resolved(p) => p,
        Credential::Refused(res) => return res,
        Credential::Proxy => return python_api::server_error(UNIT, "unexpected credential"),
    };
    match peeked {
        Some(Peek::NotFound) => python_api::json_dumps(
            StatusCode::NOT_FOUND,
            &json!({ "detail": "Session not found" }),
        ),
        Some(Peek::Opus) => {
            opus(
                p,
                session_id,
                (words, attachments),
                context,
                again,
                (given_back, plan_count),
                None,
            )
            .await
        }
        Some(Peek::OpusFaces(kept)) => {
            opus(
                p,
                session_id,
                (words, attachments),
                context,
                again,
                (given_back, plan_count),
                Some(kept),
            )
            .await
        }
        Some(Peek::Intake) => {
            super::intake_turn::respond(p, session_id, words, again, (given_back, plan_count)).await
        }
        Some(Peek::Refused) => {
            refused(
                session_id,
                picked.unwrap_or_default(),
                again,
                (given_back, plan_count),
            )
            .await
        }
        Some(Peek::Python) | None => {
            python_api::server_error(UNIT, "the credential resolved only after counting")
        }
    }
}

/// The 422 of faces not on the face map, read again after counting (nothing is written, so the reads of now are the
/// answer). When they find the send is Python's after all, the count made here is given back and Python answers.
async fn refused(
    session_id: uuid::Uuid,
    picked: Value,
    again: (
        axum::http::Method,
        axum::http::Uri,
        axum::http::HeaderMap,
        Bytes,
    ),
    given_back: (Option<crate::rate_limit::Plan>, auth::PlanCount),
) -> Response {
    match refusal(&session_id.hyphenated().to_string(), &picked).await {
        Ok(Some(line)) => {
            python_api::json_dumps(StatusCode::UNPROCESSABLE_ENTITY, &json!({ "detail": line }))
        }
        Ok(None) | Err(_) => {
            let (method, uri, headers, bytes) = again;
            let mut req = Request::new(axum::body::Body::from(bytes));
            *req.method_mut() = method;
            *req.uri_mut() = uri;
            *req.headers_mut() = headers;
            auth::give_back(given_back.0, given_back.1).await;
            to_python(req).await
        }
    }
}

/// Whether the faces kept before counting are still what `verify` keeps (the map read again).
async fn picked_now(session_id: uuid::Uuid, kept: &Value) -> bool {
    let picked: Vec<Value> = kept
        .as_array()
        .map(|a| {
            a.iter()
                .map(|f| json!({"id": f["id"], "label": ""}))
                .collect()
        })
        .unwrap_or_default();
    // (the kept faces' own labels are the map's, not the client's: compared on what the map gives back)
    matches!(picked_read(&session_id.hyphenated().to_string(), &Value::Array(picked)).await,
             Ok(Picked::Kept(now)) if now == *kept)
}

/// The turn on Opus's part (`opus_turn::turn_with`: the words and the attachment ids as sent), run to its end even when
/// the client goes away (Python's handler is not cancelled by a disconnect). When the reads under the row lock find the
/// message is Python's after all, nothing was written: the count made here is given back and Python answers.
async fn opus(
    p: Principal,
    session_id: uuid::Uuid,
    (words, attachments): (String, Vec<String>),
    context: Option<Value>,
    again: (
        axum::http::Method,
        axum::http::Uri,
        axum::http::HeaderMap,
        Bytes,
    ),
    given_back: (Option<crate::rate_limit::Plan>, auth::PlanCount),
    faces: Option<Value>,
) -> Response {
    let served = tokio::spawn(async move {
        let ctx = context.as_ref();
        match faces {
            None => {
                super::opus_turn::turn_with(&p, session_id, &words, ctx, &json!([]), &attachments)
                    .await
            }
            // (the faces read again under the turn: a map kept since is Python's)
            Some(kept) => match picked_now(session_id, &kept).await {
                true => {
                    super::opus_turn::turn_with(&p, session_id, &words, ctx, &kept, &attachments)
                        .await
                }
                false => Ok(None),
            },
        }
    });
    match served.await {
        Ok(Ok(Some(body))) => python_api::json(StatusCode::OK, &body),
        Ok(Ok(None)) => {
            let (method, uri, headers, bytes) = again;
            let mut req = Request::new(axum::body::Body::from(bytes));
            *req.method_mut() = method;
            *req.uri_mut() = uri;
            *req.headers_mut() = headers;
            auth::give_back(given_back.0, given_back.1).await;
            to_python(req).await
        }
        Ok(Err(e)) => python_api::server_error(UNIT, e),
        Err(e) => python_api::server_error(UNIT, e),
    }
}

#[cfg(test)]
mod tests {
    use super::*;

    fn doc(body: &str) -> Py {
        match py_json::loads(body.as_bytes()) {
            Loaded::Value(v) => v,
            _ => panic!("not JSON: {body}"),
        }
    }

    #[test]
    fn carried_as_pydantic_takes_it() {
        let ok = |b: &str| carried_ok(&doc(b));
        assert_eq!(ok(r#"{"content": "hi"}"#), Some((false, false)));
        assert_eq!(
            ok(r#"{"attachments": ["a"], "context": null}"#),
            Some((false, true))
        );
        assert_eq!(
            ok(r#"{"faces": [{"id": "Part_2_Region_3", "x": 1}], "context": {}}"#),
            Some((true, true))
        );
        assert_eq!(
            ok(r#"{"faces": [], "attachments": []}"#),
            Some((false, false))
        );
        assert_eq!(ok("[1]"), Some((false, false)));
        assert!(held_whole(&doc(r#"{"a": [{"b": {"sa": 1}}], "s_a": 2}"#)));
        assert!(!held_whole(&doc(r#"{"_sample": 1}"#)));
        assert!(!held_whole(&doc(r#"[{"x": {"_sa": 1}}]"#)));
        for refused in [
            r#"{"attachments": ["a", "b", "c", "d", "e", "f"]}"#,
            r#"{"attachments": [1]}"#,
            r#"{"attachments": null}"#,
            r#"{"faces": [{"id": "Face_x"}]}"#,
            r#"{"faces": [{"id": "Face_1\n"}]}"#,
            r#"{"faces": [{"label": "x"}]}"#,
            r#"{"faces": [{"id": "Face_1", "label": null}]}"#,
            r#"{"faces": ["Face_1"]}"#,
            r#"{"context": "x"}"#,
            r#"{"context": [1]}"#,
        ] {
            assert_eq!(ok(refused), None, "{refused}");
        }
        let long_id = format!(r#"{{"faces": [{{"id": "Face_{}"}}]}}"#, "1".repeat(36));
        assert_eq!(ok(&long_id), None);
        let longest = format!(r#"{{"faces": [{{"id": "Face_{}"}}]}}"#, "1".repeat(35));
        assert_eq!(ok(&longest), Some((true, true)));
    }

    #[test]
    fn the_empty_message_carries_the_body() {
        let item = empty_message(
            Some("application/json"),
            br#"{"session_id": "x", "content": " ", "c": 1.5}"#,
        );
        assert_eq!(
            item,
            Some(json!({
                "type": "value_error",
                "loc": ["body"],
                "msg": "Value error, The message is empty.",
                "input": {"session_id": "x", "content": " ", "c": 1.5},
                "ctx": {"error": {}},
            }))
        );
        // an int past 64 bits is not rendered here
        assert_eq!(
            empty_message(
                Some("application/json"),
                br#"{"n": 123456789012345678901234567890}"#
            ),
            None
        );
    }
}
