//! `GET /api/v1/geometry/{session_id}/check/parts` (api/v1/geometry.get_check_parts): the parts checklist on the
//! request card - which parts the notes mean - with the reply and the count line still owed to the user's last
//! requirement. On a part Opus owns (engineer_chat.owns, read as card_view reads it) it is `{"status": "none"}`.
//! Off Opus's part the card's view is drawn here as `part_matches.view` draws it (part-matches-notes-rs,
//! part-matches-rows-rs, part-matches-view-rs, fea-check-rs, parts-poll-rs) from the session's row, the stored check
//! and the stored reading: the rows with the faces picked with the words (`with_faces`, part-matches-faces-rs), every
//! ask the notes' reader holds (`reader_asks` and `mesh_kind`, part-matches-asks-rs over notes-said-rs) and the CFD
//! reader's lines (`notes_lines`: engines/notes_acted.apply, notes-acted-rs, with the session's facts from
//! acted-facts-rs, then engines/mesh_requirements.words, notes-said-rs; the two calls are chained here as
//! `notes_lines` chains them, since one crate holding both would pass the checker's 20 path crates).
//!
//! Python's, decided from reads before the request is counted (nothing is written here): a reply owed to the user's
//! last requirement (the model writes it, the conversation keeps it), a count line owed for the notes as they stand
//! (`part_cost_said.json` and maybe a message written), kept notes the card's poll reads now (`read_kept`: a reading
//! queued, `notes_owed.json`, the team standard read), an intake gate that is no dict or an approval `is_live` refuses
//! (Python's 500), a part whose owner cannot be read as data, and a stored document only Python's `json.loads`
//! reads.

use std::collections::HashMap;

use axum::extract::Request;
use axum::http::StatusCode;
use axum::response::Response;
use serde_json::{Value, json};
use sqlx::Row;

use super::super::card_view::{self, Session};
use super::super::projects::{to_python, unreachable_proxy};
use crate::auth::{self, Credential};
use crate::python_api;
use crate::storage::{self, ReadError};
use crate::stored_json;
use crate::validation::py_json::{self, Loaded};
use turn_rs::port::{at, equal, is_mapping, joined, text_at};
use vocabulary_rs::port::truthy;

/// part_matches.MATCHES, COUNT_SAID: the stored reading and the reading whose count line was said.
const MATCHES: &str = "part_matches.json";
const COUNT_SAID: &str = "part_cost_said.json";

/// Why the request is Python's (logged).
type Python = String;

pub async fn handle(_route: &str, params: HashMap<String, String>, req: Request) -> Response {
    // the `uuid.UUID` path parameter, read as FastAPI reads it before the handler runs
    let params = match crate::validation::path_uuids(&params, &["session_id"]) {
        Ok(canonical) => canonical,
        Err(_) if auth::left_to_python(req.headers()) => return to_python(req).await,
        Err(items) => return crate::validation::refused_for_owner(req, items).await,
    };
    let Some(sid) = params
        .get("session_id")
        .and_then(|s| uuid::Uuid::parse_str(s).ok())
    else {
        return to_python(req).await;
    };
    if auth::left_to_python(req.headers()) {
        return to_python(req).await;
    }
    let sid_text = sid.hyphenated().to_string();
    let got = match answer_of(sid, &sid_text).await {
        Ok(got) => got,
        Err(why) => {
            eprintln!("geometry parts: left to Python - session={sid_text}: {why}");
            return to_python(req).await;
        }
    };
    let counted = crate::rate_limit::plan(&req);
    let headers = req.headers().clone();
    drop(req);
    if let Some(limited) = crate::rate_limit::enforce(counted).await {
        return limited;
    }
    let p = match auth::resolve(&headers).await {
        Credential::Resolved(p) => p,
        Credential::Refused(res) => return res,
        Credential::Proxy => unreachable_proxy(),
    };
    let Some(body) = got else {
        return card_view::not_found();
    };
    match card_view::owned(&p, sid).await {
        Ok(true) => {}
        Ok(false) => return card_view::not_found(),
        Err(e) => return python_api::server_error("get_check_parts", e),
    }
    python_api::json(StatusCode::OK, &stored_json::from_port(body))
}

fn now() -> f64 {
    std::time::SystemTime::now()
        .duration_since(std::time::UNIX_EPOCH)
        .map_or(0.0, |d| d.as_secs_f64())
}

/// A stored object as `json.loads(get_bytes(...))` meets it.
enum Read {
    /// `ObjectNotFound`
    Missing,
    Value(Value),
    /// any other failure: the store's, or bytes `json.loads` refuses
    Raises,
}

/// `sessions/{sid}/geometry_check/{name}`, read; Err for a document `json.loads` reads that this side does not hold
/// as Python does (nested past the reader's depth, a key holding half of a surrogate pair, another encoding).
async fn read(sid: &str, name: &str) -> Result<Read, Python> {
    match storage::read_object(&format!("sessions/{sid}/geometry_check/{name}")).await {
        Err(ReadError::NotFound) => Ok(Read::Missing),
        Err(ReadError::Storage) => Ok(Read::Raises),
        Ok(raw) => match stored_json::loads_for_ports(&raw) {
            Some(v) => Ok(Read::Value(v)),
            None => match py_json::loads(&raw) {
                Loaded::Invalid { .. } => Ok(Read::Raises),
                _ => Err(format!("{name}: a document only Python reads")),
            },
        },
    }
}

/// `part_matches._read`: the stored dict, none when it is absent, unreadable or no dict.
async fn read_dict(sid: &str, name: &str) -> Result<Option<Value>, Python> {
    Ok(match read(sid, name).await? {
        Read::Value(v) if is_mapping(&v) => Some(v),
        _ => None,
    })
}

/// The session's columns the checklist reads besides the card's: `request_txt`, `user_notes` and `mesh_engine`.
async fn notes_columns(sid: uuid::Uuid) -> Result<(Value, Value, Value), Python> {
    let pool = crate::db::pool().ok_or("database settings unreadable")?;
    let row = sqlx::query(
        "SELECT request_txt, user_notes::text AS user_notes, mesh_engine FROM chat_sessions WHERE id = $1",
    )
    .bind(sid)
    .fetch_optional(pool)
    .await
    .map_err(|e| e.to_string())?
    .ok_or("the session went meanwhile")?;
    let col = |e: sqlx::Error| e.to_string();
    let request_txt = json!(
        row.try_get::<Option<String>, _>("request_txt")
            .map_err(col)?
    );
    let notes = match row
        .try_get::<Option<String>, _>("user_notes")
        .map_err(col)?
    {
        None => Value::Null,
        Some(raw) => {
            stored_json::loads_for_ports(raw.as_bytes()).ok_or("user_notes: not JSON as stored")?
        }
    };
    let mesh_engine = json!(
        row.try_get::<Option<String>, _>("mesh_engine")
            .map_err(col)?
    );
    Ok((request_txt, notes, mesh_engine))
}

/// The answer, decided before counting: none when there is no such session (404 after counting); Err when the
/// request is Python's.
async fn answer_of(sid: uuid::Uuid, sid_text: &str) -> Result<Option<Value>, Python> {
    let Some(session) = card_view::session_of(sid).await? else {
        return Ok(None);
    };
    let owner = card_view::owner_of(&session, sid_text).await?;
    match owner.opus {
        Some(true) => return Ok(Some(json!({ "status": "none" }))), // (_opus_reads)
        Some(false) => {}
        None => return Err("the owner could not be read as data".into()),
    }
    let (request_txt, user_notes, mesh_engine) = notes_columns(sid).await?;
    let check = read(sid_text, "scout.json").await?;
    let stored = read_dict(sid_text, MATCHES).await?;
    let part = Part {
        sid: sid_text,
        session: &session,
        request_txt,
        user_notes,
        mesh_engine,
        check,
        stored,
    };
    let got = part.view()?;
    let status = got.as_ref().map(|g| at(g, "status").unwrap_or_default());
    let status = status.as_ref().and_then(Value::as_str);
    if status == Some("ready")
        && part_matches_notes_rs::port::kept_notes_due_data(
            part.request_txt.clone(),
            session.fields["job_id"].clone(),
            part.user_notes.clone(),
        )
        .unwrap_or(true)
    {
        return Err("kept notes the poll reads now (read_kept)".into());
    }
    if !matches!(status, Some("reading" | "waiting")) {
        part.nothing_owed().await?;
    }
    Ok(Some(match got {
        Some(g) if truthy(&g) => g,
        _ => json!({ "status": "none" }),
    }))
}

/// What one ask reads of the part.
struct Part<'a> {
    sid: &'a str,
    session: &'a Session,
    request_txt: Value,
    user_notes: Value,
    mesh_engine: Value,
    check: Read,
    stored: Option<Value>,
}

/// A port's error inside `part_matches.view`: the view is None (it catches everything).
fn soft<T>(got: Result<T, String>) -> Option<T> {
    got.ok()
}

impl Part<'_> {
    /// `part_matches._view(start=False)` past its owner guard: Ok(None) where it answers None or raises; Err where it
    /// calls what is not ported here.
    fn view(&self) -> Result<Option<Value>, Python> {
        macro_rules! or_none {
            ($e:expr) => {
                match soft($e) {
                    Some(v) => v,
                    None => return Ok(None),
                }
            };
        }
        let notes = or_none!(part_matches_notes_rs::port::notes_of(
            self.user_notes.clone(),
            self.request_txt.clone()
        ));
        let Some(text) = notes.as_str() else {
            return Err("notes that are no plain text".into());
        };
        if joined(text).is_empty() {
            return Ok(None);
        }
        let check = match &self.check {
            Read::Missing => Value::Null,
            Read::Value(v) => v.clone(),
            Read::Raises => return Ok(None),
        };
        let seen = or_none!(part_matches_notes_rs::port::parts_seen(Some(check.clone())));
        let (seen, notes_only) = match seen {
            Some(seen) => (seen, false),
            None => {
                let base = if truthy(&check) {
                    check.clone()
                } else {
                    json!({})
                };
                let status = or_none!(text_at(&base, "status"));
                if matches!(status.as_str(), "pending" | "scouted") {
                    return Ok(Some(json!({ "status": "waiting" })));
                }
                let route = or_none!(fea_check_rs::port::stage_route(
                    Some(base),
                    self.session.fields["messages"].clone(),
                    None
                ));
                if route != json!("flow") {
                    return Ok(None);
                }
                // NOTES_ONLY
                (json!({ "route": "cfd", "table": [] }), true)
            }
        };
        let table = or_none!(at(&seen, "table"));
        let key = or_none!(part_matches_notes_rs::port::key_of(notes.clone(), table));
        let stored = self.stored.clone();
        let was = stored.clone().unwrap_or_else(|| json!({}));
        let current = stored.is_some() && equal(&or_none!(at(&was, "key")), &key);
        // `lapsed = current and was["status"] == "reading" and time.time() - float(was.get("at") or 0) > ...`: computed
        // whatever `start` is, so a time `float()` refuses (or reads its own way: text, a long int) fails the view
        if current && equal(&or_none!(at(&was, "status")), &json!("reading")) {
            let when = or_none!(at(&was, "at"));
            if vocabulary_rs::port::truthy(&when)
                && !matches!(when, Value::Number(_) | Value::Bool(_))
            {
                return Err("a current reading's time that float() reads its own way".into());
            }
        }
        let finished = equal(&or_none!(at(&was, "status")), &json!("done"));
        let waits = if current && finished {
            let check = match &self.check {
                Read::Value(v) => Some(v.clone()),
                _ => None,
            };
            parts_poll_rs::port::waits_of(stored.clone(), check, now()).unwrap_or_default()
        } else {
            String::new()
        };
        let own = self.user_notes.clone();
        let done = current && stored.is_some() && finished;
        let reading = or_none!(part_matches_view_rs::port::shown_reading(
            current,
            stored.clone()
        ));
        let faced = match reading {
            None => None,
            Some(reading) => {
                let section = or_none!(part_matches_notes_rs::port::section_of(reading));
                let rows = or_none!(part_matches_rows_rs::port::rows_of(
                    section,
                    seen.clone(),
                    json!(self.sid)
                ));
                // with_faces: rows read from words sent with faces picked show those faces (mesh_requirements)
                or_none!(part_matches_faces_rs::port::with_faces(rows, own.clone()))
            }
        };
        let route = or_none!(text_at(&seen, "route"));
        let (asks, lines) = if done {
            let sec = or_none!(part_matches_notes_rs::port::reader_section(
                stored.clone(),
                json!(route)
            ));
            let here = or_none!(part_matches_asks_rs::port::mesh_kind(Some(check)));
            let asks = or_none!(part_matches_asks_rs::port::reader_asks(sec, route, here));
            let lines = or_none!(self.notes_lines(&was, &notes));
            (json!(asks), json!(lines))
        } else {
            (json!([]), json!([]))
        };
        Ok(soft(part_matches_view_rs::port::shown(
            own,
            seen,
            notes_only,
            stored,
            current,
            json!(waits),
            faced,
            asks,
            lines,
        )))
    }

    /// `part_matches.notes_lines(stored, notes=notes, facts=_acted_facts(session))`: the CFD reader's lines for a
    /// reading - engines/notes_acted.apply (notes-acted-rs) over its "notes" section, then
    /// engines/mesh_requirements.words (notes-said-rs).
    fn notes_lines(&self, stored: &Value, notes: &Value) -> Result<Vec<String>, String> {
        let sec = turn_rs::port::at_or(stored, "notes")?;
        if !is_mapping(&sec) {
            return Ok(Vec::new());
        }
        let sec = if truthy(notes) {
            let facts = self.acted_facts();
            notes_acted_rs::port::apply(Some(sec), turn_rs::port::py_str(notes)?, Some(facts))?
        } else {
            sec
        };
        notes_said_rs::port::words(Some(sec))
    }

    /// `part_matches._acted_facts(session)`: the engine the session meshes with (the gate's selection, else the
    /// session's own), its purpose and its plan, as engines/acted_facts.facts_of reads them; {} when any is no data.
    fn acted_facts(&self) -> Value {
        let read = || -> Result<Value, String> {
            let gate = &self.session.fields["intake_gate"];
            let gate = if truthy(gate) {
                gate.clone()
            } else {
                json!({})
            };
            let selection = at(&gate, "selection")?;
            let selection = if truthy(&selection) {
                selection
            } else {
                json!({})
            };
            let mut engine = at(&selection, "engine")?;
            if !truthy(&engine) {
                engine = self.mesh_engine.clone();
            }
            let engine = turn_rs::port::str_or_empty(&engine)?;
            let state = json!({
                "purpose": turn_rs::port::str_or_empty(&self.session.fields["purpose"])?,
                "request_txt": turn_rs::port::str_or_empty(&self.request_txt)?,
            });
            acted_facts_rs::port::facts_of(Some(state), engine)
        };
        read().unwrap_or_else(|_| json!({}))
    }

    /// `plan_reply.answer_owed` and `plan_reply.count_owed` with nothing owed: Err when either would say something
    /// (or when `owed_note` raises: Python's 500).
    async fn nothing_owed(&self) -> Result<(), Python> {
        if !self.session.fields["job_id"].is_null() {
            return Ok(()); // a run started: neither is owed
        }
        // owed_note: (session.intake_gate or {}).get("approval"), is_live, owed_note_of - outside every try
        let gate = &self.session.fields["intake_gate"];
        let approval = if !truthy(gate) {
            Value::Null
        } else if is_mapping(gate) {
            at(gate, "approval")?
        } else {
            return Err("an intake gate that is no dict".into());
        };
        if approval_rs::port::is_live_at(Some(approval), now())? {
            let note = parts_poll_rs::port::owed_note_of(
                self.session.fields["messages"].clone(),
                self.user_notes.clone(),
            )?;
            if note.is_some() {
                return Err("a reply owed (answer_owed)".into());
            }
        }
        // part_matches.count_owed (it catches everything: a read or a port that raises owes nothing)
        let check = match &self.check {
            Read::Missing => Value::Null,
            Read::Value(v) => v.clone(),
            Read::Raises => return Ok(()),
        };
        let Ok(seen) = part_matches_notes_rs::port::parts_seen(Some(check)) else {
            return Ok(());
        };
        // (the notes are read only once the reading is done and costed; one that raises then owes nothing either)
        let Ok(notes) = part_matches_notes_rs::port::notes_of(
            self.user_notes.clone(),
            self.request_txt.clone(),
        ) else {
            return Ok(());
        };
        let Ok(Some(got)) = parts_poll_rs::port::cost_owed(seen, self.stored.clone(), notes) else {
            return Ok(());
        };
        let said = read_dict(self.sid, COUNT_SAID)
            .await?
            .unwrap_or_else(|| json!({}));
        let (Ok(said), Ok(key)) = (at(&said, "key"), at(&got, "key")) else {
            return Ok(());
        };
        if equal(&said, &key) {
            return Ok(());
        }
        Err("a count line owed (count_owed)".into())
    }
}
