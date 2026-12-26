//! `GET /api/v1/chat/history/{session_id}` (api/v1/chat.get_chat_history): the conversation as the page draws it on a
//! reload - the stored messages with the workspace's extras, the part's live card, the brief, the latest run, the reply
//! Opus still writes and whether the part check is open again. Before answering, the replies that ended while no page
//! watched are kept in the conversation, once each, under the session's row lock (engineer_chat.keep_unasked, the
//! owed turns' `collect`). Every decision is a port (chat-history-rs, chat-extras-view-rs, engineer-state-rs,
//! card-rules-rs, flow-rs, engine-text-rs, card-view-rs through units/card_view.rs); this file reads and writes.
//!
//! Once a turn's reply is collected as done, what it set going (`_after_reply`): the route Opus set is applied here
//! when its keep writes no column and the part check's bookkeeping writes nothing (`_route_set`: the note settled, then
//! the one turn nobody typed asked when it is due, opus_turn.rs `ask_unasked`; decisions route-set-rules-rs).
//!
//! On a part no Opus path owns (agent AF) the older routes' history is drawn here too: nothing to keep (foreseen), the
//! card read after the older routes' sync (`_live_card` -> `card_press._row`: card_view `kept_foresee` /
//! `kept_synced`, card_kept.rs: nothing, the card taken back, or the plan's card put up), the fixed question's buttons
//! under the last reply (`_last_choices`, `purpose_map.choices_for`) and the plan card a reload draws
//! (`_history_brief` -> `_brief`: `intake_brief.build_brief` over the parts checklist's view, parts_check `view_of`,
//! and on an FEA part the stage's sizing and the shell plan's count, units/sizes_said.rs; its Proceed line when the
//! card waits, `CR.title("plan")`; else the card the last run was approved with, `approval.dispatched_card`).
//!
//! Python's, decided before counting from reads only: on a part no Opus path owns, a reply to keep (an owed turn, a
//! turn nobody typed), a card sync card_kept.rs leaves to Python (now or a moment on), a brief only Python builds or
//! one `build_brief` raises on (Python's 500); a turn whose collected reply would open the part check
//! again (`_part_again`: `reopen_part_check`, the check's own run again), and a route set Rust does not apply exactly
//! (`route_plan`: a part Opus hands over or a 2D case, whose keep writes the conversation or the dimensionality; the
//! naming queued or the check run again by the bookkeeping; a turn nobody typed asked on a flow through the part; a
//! record only Python reads).
//!
//! Callers with an API key are served as the header callers are: both routes read only the owner and the organisation
//! (`owner_dep`, `org_dep`; a key's are its row's, `organization_id` NULL reading as owner scope), nothing decided
//! before counting reads the caller, and a hand-over after the credential was resolved gives back the transport's
//! count and the key's plan window (`auth::resolve_counted`, `auth::give_back`). Neither route writes an audit line.

use std::collections::HashMap;

use axum::extract::Request;
use axum::http::StatusCode;
use axum::response::Response;
use serde_json::{Map, Value, json};
use sqlx::Row;

use super::card_view::{self, Owner, Session};
use super::check_bookkeeping;
use super::message_runs::{self, opus_turn};
use super::projects::{to_python, unreachable_proxy};
use super::{model_card, plan_brief, sizes_said};
use crate::auth::{self, Credential};
use crate::python_api;
use crate::stored_json;

type R<T> = Result<T, String>;

pub async fn handle(route: &str, params: HashMap<String, String>, req: Request) -> Response {
    if route.starts_with("GET /api/v1/chat/engineer/") {
        return engineer(params, req).await;
    }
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
    let Ok(part) = found(sid, &sid_text).await else {
        return to_python(req).await;
    };
    let (method, uri, headers) = (
        req.method().clone(),
        req.uri().clone(),
        req.headers().clone(),
    );
    let counted = crate::rate_limit::plan(&req);
    // (the plan counted with: a refund gives back exactly the keys it incremented, the caller's address included,
    // which the request rebuilt for Python no longer carries)
    let given_back = counted.clone();
    drop(req);
    if let Some(limited) = crate::rate_limit::enforce(counted).await {
        return limited;
    }
    // (what a key's plan counted is given back with the transport's count when Python answers after all)
    let (credential, plan_count) = auth::resolve_counted(&headers).await;
    let p = match credential {
        Credential::Resolved(p) => p,
        Credential::Refused(res) => return res,
        Credential::Proxy => unreachable_proxy(),
    };
    if matches!(part, Found::None) {
        return card_view::not_found();
    }
    match card_view::owned(&p, sid).await {
        Ok(true) => {}
        Ok(false) => return card_view::not_found(),
        Err(e) => return python_api::server_error("chat_history", e),
    }
    let answered = match part {
        Found::None => return card_view::not_found(),
        Found::Opus(session) => history(&p, sid, &sid_text, session).await,
        Found::Kept(session, owner, brief) => {
            kept_history(sid, &sid_text, session, owner, brief).await
        }
    };
    match answered {
        Ok(Some(body)) if !stored_json::unsendable(&body, false) => {
            python_api::json_dumps(StatusCode::OK, &body)
        }
        Ok(Some(_)) => {
            python_api::server_error("chat_history", "the history cannot be written as JSON")
        }
        // the part changed hands with the replies kept just now, or a turn ended meanwhile on a reopen or a route set:
        // Python answers (the replies kept are kept once: Python collects the rest). Its middleware counts the request,
        // and its dependency counts a key's use against the plan, so both counts made here are given back.
        Ok(None) => {
            let mut again = Request::new(axum::body::Body::empty());
            *again.method_mut() = method;
            *again.uri_mut() = uri;
            *again.headers_mut() = headers;
            auth::give_back(given_back, plan_count).await;
            to_python(again).await
        }
        Err(e) => python_api::server_error("chat_history", e),
    }
}

/// The part as the history finds it before counting.
enum Found {
    /// no such session (the 404 once counted)
    None,
    /// a part Opus owns whose owed turns set nothing going that is Python's
    Opus(Session),
    /// a part no Opus path owns, every step of its history foreseen as Rust's: its owner and the plan card a reload
    /// draws as far as it is decided before the card is read (`KeptBrief`)
    Kept(Session, Owner, KeptBrief),
}

/// The part, when its history is Rust's to answer; Err when the request is Python's.
async fn found(sid: uuid::Uuid, sid_text: &str) -> Result<Found, ()> {
    if !card_view::CARD_READ_HERE {
        return Err(()); // (the history draws the card)
    }
    let Some(session) = card_view::session_of(sid).await.map_err(|_| ())? else {
        return Ok(Found::None);
    };
    let owner = card_view::owner_of(&session, sid_text)
        .await
        .map_err(|_| ())?;
    match owner.opus {
        Some(true) => opus_part(sid, sid_text, &session)
            .await
            .map(|()| Found::Opus(session)),
        Some(false) => kept_part(sid, sid_text, &session)
            .await
            .map_err(|why| {
                eprintln!(
                    "chat history: the kept part's history is Python's ({why}) - session={sid_text}"
                );
            })
            .map(|brief| Found::Kept(session, owner, brief)),
        None => Err(()),
    }
}

/// Ok when no owed turn's reply on Opus's part would set the part check or the route going in a way that is Python's.
async fn opus_part(sid: uuid::Uuid, sid_text: &str, session: &Session) -> Result<(), ()> {
    // (reading the card would settle the plan's record or draw the part check again: Python's)
    card_view::card_of(session, sid_text)
        .await
        .map_err(|_| ())?;
    // `_after_reply` for each owed turn: a reopen of the part check, or a route set not applied here, waiting for it is
    // Python's (every owed turn is looked at, whatever its reply's state: a superset of the ones collected as done)
    let keys = owed_keys(sid_text, &messages_of(session))
        .await
        .map_err(|_| ())?;
    for key in keys.as_array().into_iter().flatten() {
        if sets_going(sid, sid_text, key).await.unwrap_or(true) {
            return Err(());
        }
    }
    Ok(())
}

/// Whether turn `key`'s reply, once collected, has something for `_after_reply` to do that is Python's: the part check
/// to open again (`again_due` "open"), or a route Opus set that is not applied here (`route_plan`).
async fn sets_going(sid: uuid::Uuid, sid_text: &str, key: &Value) -> R<bool> {
    // (with a geometry service the reopen is run here: `part_again_open`)
    if !crate::geometry::configured() && again_opens(sid_text, key).await? {
        return Ok(true);
    }
    Ok(matches!(
        route_plan(sid, sid_text, key).await,
        RoutePlan::Python
    ))
}

/// `_part_again`'s `again_due(row) == "open"` for turn `key`: Opus asked to open the part check again (Python's:
/// `message.reopen_part_check`).
async fn again_opens(sid: &str, key: &Value) -> R<bool> {
    let again = read_dict(sid, "part_again.json").await;
    let row = card_rules_rs::port::again_asked(again, Some(key.clone()))?;
    let due = chat_history_rs::port::again_due((!row.is_null()).then_some(row))?;
    Ok(due == "open")
}

// ------------------------------------------------------------------------------------------------ the route Opus set

/// `route_set.DONE`: the note taken (`route_set.settled`).
const ROUTE_DONE: &str = "done";

/// What `chat._route_set` does for turn `key`, decided from reads alone.
enum RoutePlan {
    /// no note waits for this turn (`route_set.pending` is None): nothing set
    Nothing,
    /// applied here: a route Opus meshes whose keep writes no column of the session and whose part check bookkeeping
    /// writes nothing (or a run is linked); the note is settled, then the one turn nobody typed is asked when it is
    /// due (`follow`: its words), and the poll says `answer`
    Here {
        row: Value,
        follow: Option<String>,
        answer: Value,
        /// the part check's bookkeeping `keep_route_set` makes under the lock (with a geometry service:
        /// units/check_bookkeeping.rs)
        keeping: Box<check_bookkeeping::Keeping>,
    },
    /// Python's: the keep writes the conversation or the part's dimensionality (a part Opus hands over, a 2D case), the
    /// bookkeeping queues the naming or runs the check again, the turn nobody typed would be asked on a flow through the
    /// part (`flow_set` reads the stage), a record only Python reads, or a read Python would raise on
    Python,
}

/// A stored engineer-chat object as Python's `_read` gives it (any failure None, a non-dict None); Err for a record only
/// Python's `json.loads` reads.
async fn strict_dict(sid: &str, name: &str) -> R<Option<Value>> {
    Ok(match opus_turn::stored(&key(sid, name)).await? {
        opus_turn::Stored::Got(v) if stored_json::dict(&v).is_some() => Some(v),
        _ => None,
    })
}

/// `_route_set`'s decisions for turn `key`, over the note (`route_set.pending`), the session's columns as
/// `message.keep_route_set` reads them (route-set-rules-rs `route_kept`, the bookkeeping: opus_early.rs `quiet`), the
/// follow-up (`follow_text`; `_follow_due` over the turn's slot and record; `EC.busy`), and what `EC.ask` reads for it.
async fn route_plan(sid: uuid::Uuid, sid_text: &str, turn: &Value) -> RoutePlan {
    let planned: R<RoutePlan> = async {
        let k = key_text(turn)?.ok_or("a key holding half of a surrogate pair")?;
        let note = strict_dict(sid_text, "route_set.json").await?;
        let row = chat_history_rs::port::pending_of(note, Some(json!(k)))?;
        if row.is_null() {
            return Ok(RoutePlan::Nothing);
        }
        let Some(session) = card_view::session_of(sid).await? else {
            return Ok(RoutePlan::Python); // (`keep_route_set` finds no row: the note dropped, Python's)
        };
        let kept = route_set_rules_rs::port::route_kept(
            row.clone(),
            Value::Array(py_list(&session.fields["messages"])?),
            session.fields["dimensionality"].clone(),
            session.fields["job_id"].clone(),
        )?;
        if !kept["messages"].is_null() || !kept["dimensionality"].is_null() {
            return Ok(RoutePlan::Python);
        }
        // the bookkeeping: with a geometry service made here (the scope `keep_route_set` reads in: the session's own),
        // else only when it writes nothing
        let mut keeping = check_bookkeeping::Keeping::Nothing;
        if vocabulary_rs::port::truthy(&kept["bookkeeping"]) {
            if crate::geometry::configured() {
                let Some(scope) = check_bookkeeping::session_scope(sid).await? else {
                    return Ok(RoutePlan::Python);
                };
                keeping = check_bookkeeping::plan(sid_text, &session, &scope, false).await;
                if let check_bookkeeping::Keeping::Python(why) = &keeping {
                    eprintln!(
                        "chat: the part check's bookkeeping is Python's - session={sid_text}: {why}"
                    );
                    return Ok(RoutePlan::Python);
                }
            } else if !message_runs::opus_early::quiet(sid_text, &session).await? {
                return Ok(RoutePlan::Python);
            }
        }
        let answer = route_set_rules_rs::port::route_answer(row.clone())?;
        let words = route_set_rules_rs::port::follow_text(row.clone())?;
        if words.is_empty() {
            return Ok(RoutePlan::Here {
                row,
                follow: None,
                answer,
                keeping: Box::new(keeping),
            });
        }
        // `_follow_due`: the turn's slot (`EC.slot`) and whether it ended on a question (`CX.turn_record`)
        let slot = if k.is_empty() {
            None
        } else if let Some(own) = strict_dict(sid_text, &format!("reply/{k}.json")).await? {
            Some(own)
        } else {
            let old = strict_dict(sid_text, "owed.json").await?;
            let row = engineer_state_rs::port::slot_of(json!(k), None, old)?;
            (!row.is_null()).then_some(row)
        };
        let asked = strict_dict(sid_text, &format!("extras/turn-{k}.json"))
            .await?
            .and_then(|r| r.get("asked").cloned())
            .is_some_and(|a| vocabulary_rs::port::truthy(&a));
        if !route_set_rules_rs::port::follow_due(row.clone(), slot, asked)? {
            return Ok(RoutePlan::Here {
                row,
                follow: None,
                answer,
                keeping: Box::new(keeping),
            });
        }
        // (`EC.busy` and `EC.ask` read the latest view: one only Python reads is Python's)
        let latest = opus_turn::owed(sid_text).await?;
        let now = std::time::SystemTime::now()
            .duration_since(std::time::UNIX_EPOCH)
            .map_err(|e| e.to_string())?
            .as_secs_f64();
        if engineer_state_rs::port::going_at((!latest.is_null()).then_some(latest), now)? {
            return Ok(RoutePlan::Here {
                row,
                follow: None,
                answer,
                keeping: Box::new(keeping),
            });
        }
        // the turn is asked on the session read again when Opus owns it (`EC.owns`): what `EC.ask` reads reads here
        // (`EC.owns` never raises: an owner Rust cannot read is Python's to decide)
        let owner = card_view::owner_of(&session, sid_text).await?;
        if owner.opus.is_none() {
            return Ok(RoutePlan::Python);
        }
        if owner.opus == Some(true) {
            let f = &session.fields;
            if engineer_owner_rs::port::flow_through_data(f.clone()).unwrap_or(false)
                && f["analysis"] == json!("internal_cfd")
            {
                return Ok(RoutePlan::Python);
            }
            opus_turn::stored(&key(sid_text, "extras/unasked.json")).await?;
        }
        Ok(RoutePlan::Here {
            row,
            follow: Some(words),
            answer,
            keeping: Box::new(keeping),
        })
    }
    .await;
    planned.unwrap_or(RoutePlan::Python)
}

/// `chat._route_set` for turn `key`, once its reply was kept: the note applied as planned under the session's row lock
/// (`message.keep_route_set`: nothing written to the row), settled (`route_set.settled`, DONE), then the one turn nobody
/// typed asked when it is due on the session read again, when the caller's scope holds it and Opus owns it
/// (`EC.ask(kind=FOLLOW_KIND)`). Ok(None) when the plan made under the lock is Python's (nothing written); else what
/// the poll says of it (None: nothing set, or a failure `_route_set`'s `try` turns into nothing, logged).
async fn route_set(
    p: &auth::Principal,
    sid: uuid::Uuid,
    sid_text: &str,
    key: &Value,
) -> R<Option<Option<Value>>> {
    // `keep_route_set`'s `get_for_update`: the plan is made while the row is held (its reads go through other
    // connections); nothing is written to the row. A database failure here is `_route_set`'s `try`: nothing set.
    let locked: R<RoutePlan> = async {
        let pool = crate::db::pool().ok_or("database settings unreadable")?;
        let col = |e: sqlx::Error| e.to_string();
        let mut tx = pool.begin().await.map_err(col)?;
        let held: Option<uuid::Uuid> = sqlx::query_scalar(
            "SELECT id FROM chat_sessions WHERE chat_sessions.id = $1 FOR UPDATE",
        )
        .bind(sid)
        .fetch_optional(&mut *tx)
        .await
        .map_err(col)?;
        let plan = match held {
            None => RoutePlan::Python,
            Some(_) => route_plan(sid, sid_text, key).await,
        };
        if let RoutePlan::Here { keeping, .. } = &plan {
            // `keep_route_set`'s bookkeeping, under the lock before the commit (a write that fails is its `try`: nothing
            // set, the note left waiting)
            check_bookkeeping::keep(keeping).await?;
            tx.commit().await.map_err(col)?;
        } else {
            tx.rollback().await.map_err(col)?;
        }
        Ok(plan)
    }
    .await;
    let (row, follow, answer) = match locked {
        Ok(RoutePlan::Nothing) => return Ok(Some(None)),
        Ok(RoutePlan::Python) => return Ok(None),
        Ok(RoutePlan::Here {
            row,
            follow,
            answer,
            ..
        }) => (row, follow, answer),
        Err(e) => {
            eprintln!("chat: the route Opus set was not applied - session={sid_text}: {e}");
            return Ok(Some(None));
        }
    };
    settled(sid_text, &row, ROUTE_DONE).await;
    let Some(words) = follow else {
        return Ok(Some(Some(answer)));
    };
    let asked: R<()> = async {
        let held = if card_view::owned(p, sid).await? {
            card_view::session_of(sid).await?
        } else {
            None
        };
        let Some(held) = held else { return Ok(()) };
        let owner = card_view::owner_of(&held, sid_text).await?;
        if owner.opus != Some(true) {
            return Ok(());
        }
        opus_turn::ask_unasked(
            p,
            sid_text,
            &held,
            &owner,
            &words,
            route_set_rules_rs::port::FOLLOW_KIND,
        )
        .await?;
        Ok(())
    }
    .await;
    match asked {
        Ok(()) => Ok(Some(Some(answer))),
        Err(e) => {
            eprintln!("chat: the route Opus set was not applied - session={sid_text}: {e}");
            Ok(Some(None))
        }
    }
}

/// `route_set.settled(sid, row, state)`: the note written again with its state and when (`json.dumps`, as `_write`
/// writes it). Never fails (`_write` logs).
async fn settled(sid: &str, row: &Value, state: &str) {
    let mut row = stored_json::from_port(row.clone());
    if let Value::Object(m) = &mut row {
        m.insert("state".into(), json!(state));
        let now = std::time::SystemTime::now()
            .duration_since(std::time::UNIX_EPOCH)
            .map_or(0.0, |d| d.as_secs_f64());
        m.insert("settled_at".into(), json!(now));
    }
    let body = stored_json::dumps(&row);
    if let Err(e) = crate::storage::put_bytes(
        &key(sid, "route_set.json"),
        body.into_bytes(),
        "application/json",
    )
    .await
    {
        eprintln!("route set: the note was not kept - session={sid}: {e}");
    }
}

/// `chat._after_reply` for a turn whose reply was collected as done: `_part_again` (a reopen is Python's: None; any
/// other answer is drawn without a write), then `_route_set`, and what the poll says of both. None (Python's, nothing
/// written by it) for a reopen, or a route set the plan under the lock leaves to Python.
async fn after_reply(
    p: &auth::Principal,
    sid: uuid::Uuid,
    sid_text: &str,
    key: &Value,
) -> R<Option<Value>> {
    let row = card_rules_rs::port::again_asked(
        read_dict(sid_text, "part_again.json").await,
        Some(key.clone()),
    )?;
    let row = (!row.is_null()).then_some(row);
    let due = chat_history_rs::port::again_due(row.clone())?;
    let again = match due.as_str() {
        "" => None,
        // Opus's reopen_part_check: with a geometry service run here (`part_again_open`), else Python's
        "open" if crate::geometry::configured() => {
            // (a route set the plan leaves to Python hands the poll over: decided before the reopen writes anything,
            // so Python's own `_part_again` answers it whole)
            if matches!(route_plan(sid, sid_text, key).await, RoutePlan::Python) {
                return Ok(None);
            }
            match part_again_open(p, sid, sid_text, key, row.unwrap_or(Value::Null)).await? {
                Some(again) => again,
                None => return Ok(None),
            }
        }
        "open" => return Ok(None),
        _ => Some(chat_history_rs::port::again_answer(
            row.unwrap_or(Value::Null),
        )?),
    };
    let Some(route) = route_set(p, sid, sid_text, key).await? else {
        return Ok(None);
    };
    chat_history_rs::port::after_reply_of(route, again).map(Some)
}

/// `message.CHECK_NOT_RERUN`: said when Opus asked to run a part check that did not finish again and its step could not
/// be queued.
const CHECK_NOT_RERUN: &str = concat!(
    "The part check could not be run again just now. The upload box is below the chat: uploading the ",
    "part again starts a new part check."
);

/// `chat._part_again` for a row due "open" (Opus asked to run a part check that did not finish again): dropped when a
/// newer message was answered since (`EC.superseded`: None); else `message.reopen_part_check` - not done (said in the
/// chat with the way on, the row settled failed: `{"then": ...}`) or done or open already (the row settled done:
/// `again_answer`). Ok(None) (Python's, nothing written) where a read is one only Python's `json.loads` reads or the
/// write's inputs are not read here as Python reads them.
async fn part_again_open(
    p: &auth::Principal,
    sid: uuid::Uuid,
    sid_text: &str,
    key: &Value,
    row: Value,
) -> R<Option<Option<Value>>> {
    // `EC.superseded`: never raises (unknown: applied)
    let latest = super::engineer_state::owed(sid_text)
        .await
        .unwrap_or(Value::Null);
    let now = if latest.is_null() { json!({}) } else { latest };
    if engineer_state_rs::port::superseded_of(now, key.clone()).unwrap_or(false) {
        eprintln!(
            "chat: the part check is not opened again - a newer message has been answered since - session={sid_text}"
        );
        return Ok(Some(None));
    }
    // `reopen_part_check`; anything it raises is said as not done (`_part_again`'s `try`)
    let (done, line) = match reopen_part_check(p, sid, sid_text).await {
        Ok(Some(got)) => got,
        Ok(None) => return Ok(None),
        Err(e) => {
            eprintln!("chat: the part check could not be opened again - session={sid_text}: {e}");
            (false, CHECK_NOT_RERUN.to_owned())
        }
    };
    if !done {
        part_again_settled(sid_text, &row, "failed", &line).await;
        opus_turn::append_assistant(sid, &line).await?;
        return Ok(Some(Some(
            json!({ "then": { "reply": line, "choices": [] } }),
        )));
    }
    let mut row = row;
    if let Value::Object(m) = &mut row {
        m.insert("reply".into(), json!(line));
    }
    part_again_settled(sid_text, &row, "done", &line).await;
    Ok(Some(Some(chat_history_rs::port::again_answer(row)?)))
}

/// `card_rule.part_again_settled(sid, row, state, reply)`: the row kept with its state, reply and when (`_write`:
/// `json.dumps(default=str)`, as JSON). Never fails (`_write` logs).
async fn part_again_settled(sid: &str, row: &Value, state: &str, reply: &str) {
    let mut row = stored_json::from_port(row.clone());
    if let Value::Object(m) = &mut row {
        m.insert("state".into(), json!(state));
        m.insert("reply".into(), json!(reply));
        let now = std::time::SystemTime::now()
            .duration_since(std::time::UNIX_EPOCH)
            .map_or(0.0, |d| d.as_secs_f64());
        m.insert("settled_at".into(), json!(now));
    }
    let body = stored_json::dumps(&row);
    if let Err(e) = crate::storage::put_bytes(
        &key(sid, "part_again.json"),
        body.into_bytes(),
        "application/json",
    )
    .await
    {
        eprintln!("card rule: the part check's reopen was not kept - session={sid}: {e}");
    }
}

/// `message.reopen_part_check(sid, p.owner_id, organization_id=p.organization_id)` under the session's row lock:
/// (true, "") when the step ran again or the check had not failed; (false, the line with the way on) when nothing ran.
/// Err where Python raises; Ok(None) where only Python reads what decides it (nothing written).
async fn reopen_part_check(
    p: &auth::Principal,
    sid: uuid::Uuid,
    sid_text: &str,
) -> R<Option<(bool, String)>> {
    let pool = crate::db::pool().ok_or("database settings unreadable")?;
    let col = |e: sqlx::Error| e.to_string();
    let mut tx = pool.begin().await.map_err(col)?;
    let locked: Option<(String, Option<uuid::Uuid>, Option<uuid::Uuid>)> = sqlx::query_as(
        "SELECT owner_id, job_id, organization_id FROM chat_sessions WHERE chat_sessions.id = $1 FOR UPDATE",
    )
    .bind(sid)
    .fetch_optional(&mut *tx)
    .await
    .map_err(col)?;
    let Some((owner, job, org)) = locked.filter(|(owner, _, _)| *owner == p.owner_id) else {
        return Ok(Some((false, CHECK_NOT_RERUN.to_owned())));
    };
    let _ = owner;
    if job.is_some() {
        return Ok(Some((false, message_runs_rs::port::while_running_line()?)));
    }
    let step = match check_bookkeeping::failed_step(sid_text).await {
        Ok(None) => return Ok(Some((true, String::new()))),
        Ok(Some(None)) => return Ok(Some((false, CHECK_NOT_RERUN.to_owned()))),
        Ok(Some(Some(step))) => step,
        Err(true) => return Err("the part check was not read (Python raises)".into()),
        Err(false) => return Ok(None),
    };
    // `organization_id or str(locked.organization_id or "")`
    let scope = auth::Principal {
        owner_id: p.owner_id.clone(),
        organization_id: if p.organization_id.is_empty() {
            org.map(|o| o.hyphenated().to_string()).unwrap_or_default()
        } else {
            p.organization_id.clone()
        },
    };
    // (the locked row as Python holds it: one this side does not read is Python's)
    let Ok(Some(session)) = card_view::session_of(sid).await else {
        return Ok(None);
    };
    let Ok(args) = check_bookkeeping::again_args(sid_text, &session, &scope, &step, false).await
    else {
        return Ok(None);
    };
    let ran = crate::geometry::call("run_again", &args).await? == json!(true);
    if !ran {
        return Ok(Some((false, CHECK_NOT_RERUN.to_owned())));
    }
    tx.commit().await.map_err(col)?;
    eprintln!("intake message: Opus ran the part check again ({step}) - session={sid_text}");
    Ok(Some((true, String::new())))
}

fn messages_of(session: &Session) -> Value {
    session.fields["messages"].clone()
}

/// `artifact_keys.engineer_chat_key`.
fn key(sid: &str, name: &str) -> String {
    format!("sessions/{sid}/engineer/{name}")
}

/// `json.loads` of a stored object as the ports take it; none for any failure.
async fn read(sid: &str, name: &str) -> Option<Value> {
    let raw = crate::storage::get_bytes(&key(sid, name)).await.ok()?;
    stored_json::loads_for_ports(&raw)
}

/// The stored object when it is a dict.
async fn read_dict(sid: &str, name: &str) -> Option<Value> {
    read(sid, name)
        .await
        .filter(|v| stored_json::dict(v).is_some())
}

/// `str(k)` of a stored key, none for one holding half of a surrogate pair (no object key can hold it: the store's read
/// of such a name fails and reads None).
fn key_text(k: &Value) -> R<Option<String>> {
    let half = k.as_object().is_some_and(|m| {
        m.len() == 1 && (m.contains_key("$utf16") || m.contains_key("$codepoints"))
    });
    if half {
        return Ok(None);
    }
    turn_rs::port::py_str(k).map(Some)
}

/// `chat_history.owed_keys(EC.owed(sid), messages, EC.turn_keys(sid))`: the turns whose replies the history collects.
async fn owed_keys(sid: &str, messages: &Value) -> R<Value> {
    let owed = super::engineer_state::owed(sid).await?;
    let line = engineer_state_rs::port::turns_of(read_dict(sid, "turns.json").await)?;
    let keys = engineer_state_rs::port::turn_keys_of(line, read_dict(sid, "owed.json").await)?;
    chat_history_rs::port::owed_keys((!owed.is_null()).then_some(owed), messages.clone(), keys)
}

/// The route after the session was found: the replies kept, then the body. None when the part changed hands meanwhile.
async fn history(
    p: &auth::Principal,
    sid: uuid::Uuid,
    sid_text: &str,
    session: Session,
) -> R<Option<Value>> {
    let messages = messages_of(&session);
    let kept = match keep_unasked(sid, sid_text, &messages).await {
        Ok(n) => n,
        Err(e) => {
            eprintln!("chat: the unasked replies were not kept - session={sid_text}: {e}");
            0
        }
    };
    let (owed_key, kept_owed) = match keep_owed(p, sid, sid_text, &messages).await {
        Ok(Some(got)) => got,
        Ok(None) => return Ok(None),
        Err(e) => {
            eprintln!("chat: the owed reply was not kept - session={sid_text}: {e}");
            (Value::Null, false)
        }
    };
    let session = if kept > 0 || kept_owed {
        // (a reply that ended while no page watched is in the conversation now)
        if !card_view::owned(p, sid).await? {
            return Err("AttributeError: 'NoneType' object has no attribute 'messages'".into());
        }
        card_view::session_of(sid)
            .await?
            .ok_or("AttributeError: 'NoneType' object has no attribute 'messages'")?
    } else {
        session
    };
    let owner = card_view::owner_of(&session, sid_text).await?;
    if owner.opus != Some(true) {
        return Ok(None);
    }
    // (read again: the replies kept may have set the route the record is settled from)
    let Ok(read) = card_view::card_of(&session, sid_text).await else {
        return Ok(None);
    };
    let messages = messages_of(&session);
    let card = match card_view::current(&session, sid_text, &owner, &read).await {
        Ok(card) => card,
        Err(e) => {
            eprintln!("chat: the part's card was not read: {e}");
            Value::Null
        }
    };
    let shown = chat_history_rs::port::history_messages(decorate(sid_text, &messages).await?)?;
    let job_id = session.job_id.map(|j| j.hyphenated().to_string());
    // `_history_brief` on Opus's part: Opus's plan card's title before a run, none after one
    let brief = if job_id.is_none() {
        Some(chat_history_rs::port::opus_brief()?)
    } else {
        None
    };
    let filename = owner
        .source
        .as_ref()
        .and_then(|s| s.get("original_filename"))
        .cloned()
        .unwrap_or_else(|| json!(""));
    let last = chat_history_rs::port::last_job_of(
        json!(job_id),
        messages.clone(),
        session.fields["intake_gate"].clone(),
    )?;
    let restage = match stage_open_again(sid_text, &messages).await {
        Ok(open) => open,
        Err(e) => {
            eprintln!(
                "chat history: the reopened part check was not read - session={sid_text}: {e}"
            );
            false
        }
    };
    let body = chat_history_rs::port::history_body(
        json!(sid_text),
        shown,
        json!([]),
        brief,
        filename,
        (!card.is_null()).then_some(card),
        job_id.map(Value::String),
        (!last.is_null()).then_some(last),
        (!owed_key.is_null()).then_some(owed_key),
        json!(restage),
        json!(true),
    )?;
    Ok(Some(stored_json::from_port(body)))
}

// ------------------------------------------------------------------------------------------------ a kept part

/// agents/intake/approval.PROCEED_ASK, REPAIR_PROCEED_ASK: the line that points at the card's Proceed.
const PROCEED_ASK: &str = "Here's the plan. Press Proceed on the card to start it.";
const REPAIR_PROCEED_ASK: &str = "Here's the repair plan. Press Proceed on the card to start it.";
/// How far on the card's sync is foreseen (the history asks no model: the card is read a moment after counting).
const KEPT_AHEAD_S: f64 = 5.0;

/// `_history_brief` on a part no Opus path owns, as far as it is decided before the card is read.
pub(super) struct KeptBrief {
    /// `build_brief(session, part_matches=PM.view(session), stage_plan=...)` before a run (None: no brief built, or a
    /// run is linked)
    built: Option<Value>,
    /// whether `_brief` reads the card itself when the history's own read found none (`card or _live_card(session)`:
    /// no run linked and a plan typed)
    reads_card: bool,
}

/// Before counting, on a part no Opus path owns (the older routes' history): what `_history_brief` builds before the
/// card is read; Err (Python's, with why) for a reply to keep (`_keep_unasked`, `_keep_owed`), a card sync
/// card_kept.rs leaves to Python now or a moment on (`_live_card` -> `card_press._row`'s `sync_plan`), and a brief
/// only Python builds (units/plan_brief.rs, the parts checklist's view, units/sizes_said.rs) or one build_brief
/// raises on (Python's 500). Reads only.
async fn kept_part(sid: uuid::Uuid, sid_text: &str, session: &Session) -> R<KeptBrief> {
    let messages = messages_of(session);
    if vocabulary_rs::port::truthy(&owed_keys(sid_text, &messages).await?) {
        return Err("an owed turn's reply to keep (_keep_owed)".into());
    }
    if vocabulary_rs::port::truthy(&unasked_to_keep(sid_text, &messages).await?) {
        return Err("a reply of a turn nobody typed to keep (_keep_unasked)".into());
    }
    card_view::kept_foresee(session, sid_text, KEPT_AHEAD_S).await?;
    kept_brief(sid, sid_text, session).await
}

/// `_history_brief`'s brief as far as it is decided before the card is read: what `build_brief` makes before a run
/// (with the parts checklist's view and, on an FEA part, the stage's sizing and the shell plan's count). Err (with why)
/// where only Python builds it or `build_brief` raises.
async fn kept_brief(sid: uuid::Uuid, sid_text: &str, session: &Session) -> R<KeptBrief> {
    if session.job_id.is_some() {
        return Ok(KeptBrief {
            built: None,
            reads_card: false,
        });
    }
    let brief = plan_brief::BriefSession::read(sid)
        .await?
        .ok_or("the session went between two reads")?;
    let built = |got: model_card::F<Option<Value>>| -> R<Option<Value>> {
        match got {
            Ok(b) => Ok(b),
            Err(model_card::Fail::Python(e)) => Err(e),
            Err(model_card::Fail::Raised(e)) => {
                Err(format!("build_brief raises ({e}): Python's 500"))
            }
        }
    };
    let python = |f: model_card::Fail| match f {
        model_card::Fail::Python(e) | model_card::Fail::Raised(e) => e,
    };
    // `if not getattr(session, "request_txt", None): return build_brief(session)`
    if !vocabulary_rs::port::truthy(&brief.fields["request_txt"]) {
        return Ok(KeptBrief {
            built: built(plan_brief::build_brief(&brief, None, None).await)?,
            reads_card: false,
        });
    }
    let matches = super::parts_poll::view_of(session, sid, sid_text).await?;
    let stage_plan = if plan_brief::fea_purpose(&brief.fields["purpose"]) {
        // the stage's own sizing, and a shell's own count with nothing typed
        let mut plan = sizes_said::planned_sizes(sid_text).await.map_err(python)?;
        let shell = sizes_said::shell_planned(sid_text).await.map_err(python)?;
        if let (Some(shell), Some(m)) = (
            shell.filter(vocabulary_rs::port::truthy),
            plan.as_object_mut(),
        ) {
            m.insert("shell".into(), shell);
        }
        Some(plan)
    } else {
        None
    };
    Ok(KeptBrief {
        built: built(plan_brief::build_brief(&brief, matches, stage_plan).await)?,
        reads_card: true,
    })
}

/// `_brief`'s end on a brief built: the line that points at the card's Proceed when the card waits for it, and the plan
/// card's title (`setdefault`).
fn finished(built: Value, card: &Value) -> R<Value> {
    let Value::Object(mut brief) = built else {
        return Err("a brief that is no plain dict".into());
    };
    if chat_history_rs::port::waits((!card.is_null()).then(|| card.clone()))? {
        let repair = brief
            .get("repair_goal")
            .is_some_and(|g| g.as_str() == Some("standalone"));
        let ask = if repair {
            REPAIR_PROCEED_ASK
        } else {
            PROCEED_ASK
        };
        brief.insert("proceed_ask".into(), json!(ask));
    }
    if !brief.contains_key("title") {
        brief.insert(
            "title".into(),
            card_rules_rs::port::title("plan".into(), None)?,
        );
    }
    Ok(Value::Object(brief))
}

/// `_last_choices(session)` off Opus's part: the buttons under the conversation's last message when it is the
/// application's question.
fn last_choices(messages: &Value) -> R<Value> {
    let all = py_list(messages)?;
    let Some(last) = all.last() else {
        return Ok(json!([]));
    };
    if !turn_rs::port::is_mapping(last)
        || !turn_rs::port::equal(&turn_rs::port::at(last, "role")?, &json!("assistant"))
    {
        return Ok(json!([]));
    }
    let content = turn_rs::port::str_or_empty(&turn_rs::port::at(last, "content")?)?;
    Ok(message_runs::intake_turn::choices_for(&content))
}

/// The history of a part no Opus path owns, once counted: nothing to keep (foreseen), the card read (`_live_card`: the
/// older routes' sync, card_kept.rs, then the card in front), the conversation with its extras, the buttons under the
/// last reply, the plan card a reload draws (`_history_brief`: the brief foreseen with its Proceed line and title, else
/// the card the last run was approved with), the file, the runs and whether the part check is open again.
async fn kept_history(
    sid: uuid::Uuid,
    sid_text: &str,
    session: Session,
    owner: Owner,
    foreseen: KeptBrief,
) -> R<Option<Value>> {
    let live =
        async |session: &Session| match card_view::kept_synced(session, sid_text, &owner).await {
            Ok(card) => card,
            Err(e) => {
                eprintln!("chat: the part's card was not read: {e}");
                Value::Null
            }
        };
    let card = live(&session).await;
    let messages = messages_of(&session);
    let shown = chat_history_rs::port::history_messages(decorate(sid_text, &messages).await?)?;
    let choices = last_choices(&messages)?;
    let job_id = session.job_id.map(|j| j.hyphenated().to_string());
    // (the brief made again here, after the card is read, as `_brief` makes it; one that turned Python's since it was
    // foreseen is the one foreseen - race-only)
    let foreseen = match kept_brief(sid, sid_text, &session).await {
        Ok(now) => now,
        Err(e) => {
            eprintln!(
                "chat history: the plan card made again is Python's ({e}): the one foreseen - session={sid_text}"
            );
            foreseen
        }
    };
    let mut brief = None;
    if job_id.is_none() {
        // (`card or await _live_card(session)`: read again when the history's own read found none)
        let card_now = if foreseen.reads_card && card.is_null() {
            live(&session).await
        } else {
            card.clone()
        };
        if let Some(built) = foreseen.built {
            brief = Some(finished(built, &card_now)?);
        }
    }
    if brief.is_none() {
        brief = approval_rs::port::dispatched_card(session.fields["intake_gate"].clone())?;
    }
    let filename = owner
        .source
        .as_ref()
        .and_then(|s| s.get("original_filename"))
        .cloned()
        .unwrap_or_else(|| json!(""));
    let last = chat_history_rs::port::last_job_of(
        json!(job_id),
        messages.clone(),
        session.fields["intake_gate"].clone(),
    )?;
    let restage = match stage_open_again(sid_text, &messages).await {
        Ok(open) => open,
        Err(e) => {
            eprintln!(
                "chat history: the reopened part check was not read - session={sid_text}: {e}"
            );
            false
        }
    };
    let body = chat_history_rs::port::history_body(
        json!(sid_text),
        shown,
        choices,
        brief,
        filename,
        (!card.is_null()).then_some(card),
        job_id.map(Value::String),
        (!last.is_null()).then_some(last),
        None,
        json!(restage),
        json!(false),
    )?;
    Ok(Some(stored_json::from_port(body)))
}

/// The replies of ended turns nobody typed that `engineer_chat.keep_unasked` would keep now (`chat_extras.
/// _unasked_rows`, `ended_in_order`, `unasked_kept`), each with its key, reply and extras.
async fn unasked_to_keep(sid_text: &str, messages: &Value) -> R<Value> {
    let mut rows = Vec::new();
    if let Some(Value::Array(keys)) = read(sid_text, "extras/unasked.json").await {
        for k in keys {
            let Some(k) = key_text(&k)? else { continue };
            if k.is_empty() {
                continue; // (`unasked(sid, "")` is None)
            }
            if let Some(Value::Object(mut got)) =
                read_dict(sid_text, &format!("extras/unasked-{k}.json")).await
            {
                got.insert("key".into(), json!(k));
                rows.push(Value::Object(got));
            }
        }
    }
    let done = chat_extras_view_rs::port::ended_in_order(json!(rows))?;
    if !vocabulary_rs::port::truthy(&done) {
        return Ok(json!([]));
    }
    chat_history_rs::port::unasked_kept(done, messages.clone())
}

/// `engineer_chat.keep_unasked`: each ended turn nobody typed whose reply the conversation does not hold yet, kept now
/// in the order they ended. How many were kept.
pub(in crate::units) async fn keep_unasked(
    sid: uuid::Uuid,
    sid_text: &str,
    messages: &Value,
) -> R<usize> {
    let mut kept = 0;
    for row in unasked_to_keep(sid_text, messages)
        .await?
        .as_array()
        .into_iter()
        .flatten()
    {
        let extra = row
            .get("extra")
            .filter(|e| vocabulary_rs::port::truthy(e))
            .cloned();
        if keep_reply_once(sid, &row["reply"], &row["key"], extra).await? {
            kept += 1;
        }
    }
    Ok(kept)
}

/// `chat._keep_owed`: each owed turn collected in order (`engineer_chat.collect`); (the key still being answered or
/// null, whether a finished reply was kept now).
/// Each turn collected as done has what it set going done (`_after_reply`).
/// None when a turn's reply, ended since the check before counting, has a reopen or a route set waiting that is
/// Python's (nothing of it written; the replies kept before are kept once, so Python keeps none of them again).
async fn keep_owed(
    p: &auth::Principal,
    sid: uuid::Uuid,
    sid_text: &str,
    messages: &Value,
) -> R<Option<(Value, bool)>> {
    let keys = owed_keys(sid_text, messages).await?;
    if !vocabulary_rs::port::truthy(&keys) {
        return Ok(Some((Value::Null, false)));
    }
    let mut collected = Vec::new();
    for key in keys.as_array().into_iter().flatten() {
        let Some(got) = collect(sid, sid_text, key, false, true).await? else {
            return Ok(None);
        };
        let status = status_of(&got)?;
        if status == "done" && after_reply(p, sid, sid_text, key).await?.is_none() {
            return Ok(None);
        }
        collected.push(json!([key, status]));
    }
    let got = chat_history_rs::port::owed_result(json!(collected))?;
    let pair = got
        .get("$tuple")
        .and_then(Value::as_array)
        .or_else(|| got.as_array())
        .cloned()
        .unwrap_or_default();
    match pair.as_slice() {
        [k, kept] => Ok(Some((k.clone(), vocabulary_rs::port::truthy(kept)))),
        _ => Err(format!("owed_result answered {got}")),
    }
}

/// `engineer_chat.collect` as the history reads it: the reply's status, its reply kept in the conversation once it
/// ended. None, before anything is written, when the ended turn has a reopen or a route set waiting: the worker writes
/// those during the turn, before its slot says it ended, so reading them after the slot sees what Python's
/// `_after_reply` would; None too for an ended turn on a part that is not `ready` (not Opus's, or its card is Python's
/// to read: the poll looked only at a turn still going).
async fn collect(
    sid: uuid::Uuid,
    sid_text: &str,
    key: &Value,
    doing: bool,
    ready: bool,
) -> R<Option<Value>> {
    let k = key_text(key)?.unwrap_or_default();
    let step = step_of(sid_text, key, &k).await?;
    if let Some(answer) = step.get("answer") {
        // with what Opus is doing now, in the tool's own plain words (the page's status line; the history reads only
        // the status, so it does not ask)
        let words = if doing && vocabulary_rs::port::truthy(&step["doing"]) {
            doing_now(sid_text, key).await?
        } else {
            json!("")
        };
        return chat_history_rs::port::with_doing(answer.clone(), words).map(Some);
    }
    // (an error here, which the look before counting read as Python's, hands over too: nothing is written yet)
    if !ready || sets_going(sid, sid_text, key).await.unwrap_or(true) {
        return Ok(None);
    }
    let (status, row) = (step["status"].clone(), step["row"].clone());
    let said = chat_history_rs::port::ended_reply(status.clone(), row.clone())?;
    let mut reply = said["reply"].clone();
    if vocabulary_rs::port::truthy(&said["plan"]) {
        let plan = read_dict(sid_text, "plan.json")
            .await
            .unwrap_or_else(|| json!({}));
        reply = chat_history_rs::port::planless_reply(reply, plan)?;
    }
    let extra = vocabulary_rs::port::truthy(&said["stopped"]).then(|| json!({ "stopped": true }));
    keep_reply_once(sid, &reply, key, extra).await?;
    let extras = for_reply(sid_text, &k).await?;
    chat_history_rs::port::collect_answer(status, reply, row, extras).map(Some)
}

/// `chat_history.collect_step` over message `key`'s slot as `collect` reads it (`k`: `str(key)`).
async fn step_of(sid_text: &str, key: &Value, k: &str) -> R<Value> {
    // `slot`: the key's own slot, else the old pointer's (a conversation from before the per-key slots)
    let got = if k.is_empty() {
        None
    } else {
        match read_dict(sid_text, &format!("reply/{k}.json")).await {
            Some(own) => Some(own),
            None => {
                let old = read_dict(sid_text, "owed.json").await;
                let row = engineer_state_rs::port::slot_of(key.clone(), None, old)?;
                (!row.is_null()).then_some(row)
            }
        }
    };
    let un = match (&got, k.is_empty()) {
        (None, false) => read_dict(sid_text, &format!("extras/unasked-{k}.json")).await,
        _ => None,
    };
    let now = std::time::SystemTime::now()
        .duration_since(std::time::UNIX_EPOCH)
        .map_err(|e| e.to_string())?
        .as_secs_f64();
    chat_history_rs::port::collect_step(key.clone(), got, un, now)
}

/// Whether the poll's turn is still going as `collect` would read it now (queued, thinking, or a key the conversation
/// never had): its answer reads no owner, card or `_after_reply`.
/// Err (Python's) when a record that answer reads is one only Python's `json.loads` reads (another encoding, a lone
/// surrogate, nesting past this reader's depth): on Opus's part `card_view::card_of` refuses those for the newest turn.
async fn going(sid_text: &str, key: &Value) -> R<bool> {
    let k = key_text(key)?.unwrap_or_default();
    let mut names = vec!["owed.json".to_owned(), "doing.json".to_owned()];
    if !k.is_empty() {
        names.extend([
            format!("reply/{k}.json"),
            format!("extras/unasked-{k}.json"),
        ]);
    }
    for name in names {
        if let Ok(raw) =
            crate::storage::read_object(&format!("sessions/{sid_text}/engineer/{name}")).await
            && stored_json::loads_for_ports(&raw).is_none()
            && !matches!(
                crate::validation::py_json::loads(&raw),
                crate::validation::py_json::Loaded::Invalid { .. }
            )
        {
            return Err(format!("{name}: a record only Python reads"));
        }
    }
    Ok(step_of(sid_text, key, &k).await?.get("answer").is_some())
}

/// Whether an ended turn of this part is answered here: the part is Opus's, its card reads here before counting
/// (`card_view::card_of`), and no reopen of the part check or route set waits for turn `key`.
async fn ready_for(session: &Session, sid: uuid::Uuid, sid_text: &str, key: &Value) -> bool {
    let Ok(owner) = card_view::owner_of(session, sid_text).await else {
        return false;
    };
    owner.opus == Some(true)
        && card_view::card_of(session, sid_text).await.is_ok()
        && !sets_going(sid, sid_text, key).await.unwrap_or(true)
}

/// A collected answer's status, `str(res.get("status") or "")`.
fn status_of(v: &Value) -> R<String> {
    match v.get("status").filter(|s| vocabulary_rs::port::truthy(s)) {
        Some(s) => turn_rs::port::py_str(s),
        None => Ok(String::new()),
    }
}

/// `engineer_chat.doing_now`: the status line of message `key`'s turn ("" when none, or it is another message's).
async fn doing_now(sid: &str, key: &Value) -> R<Value> {
    match read(sid, "doing.json").await {
        Some(got) => chat_history_rs::port::doing_of(got, key.clone()),
        None => Ok(json!("")),
    }
}

/// `message.keep_reply_once` (by the mesh engineer): the reply kept in the conversation exactly once, under the
/// session's row lock. Whether it was kept now.
async fn keep_reply_once(
    sid: uuid::Uuid,
    reply: &Value,
    key: &Value,
    extra: Option<Value>,
) -> R<bool> {
    let pool = crate::db::pool().ok_or("database settings unreadable")?;
    let col = |e: sqlx::Error| e.to_string();
    let mut tx = pool.begin().await.map_err(col)?;
    // `SessionRepository.get_for_update`
    let Some(row) = sqlx::query(
        "SELECT messages::text AS messages FROM chat_sessions WHERE id = $1 FOR UPDATE",
    )
    .bind(sid)
    .fetch_optional(&mut *tx)
    .await
    .map_err(col)?
    else {
        return Ok(false);
    };
    let raw: Option<String> = row.try_get("messages").map_err(col)?;
    let messages = match raw {
        Some(raw) => {
            stored_json::loads_for_ports(raw.as_bytes()).ok_or("messages: not JSON as stored")?
        }
        None => Value::Null,
    };
    if chat_history_rs::port::reply_kept(messages.clone(), key.clone())? {
        return Ok(false);
    }
    // `append_message("assistant", reply, extra={**extra, "reply_key": key, "by": "mesh_engineer"})`
    let text = reply.as_str().ok_or("TypeError: the reply is not text")?;
    let mut said = Map::new();
    said.insert("role".into(), json!("assistant"));
    said.insert(
        "content".into(),
        json!(engine_text_rs::port::without_tool_names(text.to_owned())?),
    );
    if let Some(Value::Object(extra)) = extra {
        said.extend(extra);
    }
    said.insert("reply_key".into(), key.clone());
    said.insert("by".into(), json!("mesh_engineer"));
    let mut all = py_list(&messages)?;
    all.push(Value::Object(said));
    let written = stored_json::dumps(&stored_json::from_port(Value::Array(all)));
    sqlx::query("UPDATE chat_sessions SET messages = $2::jsonb WHERE id = $1")
        .bind(sid)
        .bind(written)
        .execute(&mut *tx)
        .await
        .map_err(col)?;
    tx.commit().await.map_err(col)?;
    Ok(true)
}

/// `chat_extras.for_reply`: what one Opus reply carries beside its words ({steps, cards, answered}).
async fn for_reply(sid: &str, k: &str) -> R<Value> {
    let rec = if k.is_empty() {
        json!({})
    } else {
        read_dict(sid, &format!("extras/turn-{k}.json"))
            .await
            .unwrap_or_else(|| json!({}))
    };
    let ans = if chat_history_rs::port::answer_asked(rec.clone())? {
        read(sid, &format!("extras/answer-{k}.json"))
            .await
            .unwrap_or(Value::Null)
    } else {
        Value::Null
    };
    chat_extras_view_rs::port::reply_extras(rec, ans)
}

/// `chat._decorated` (chat_extras.decorate): the stored conversation with the workspace's extras; as stored when they
/// cannot be read.
/// (`list(messages or [])` raising raises again in `_decorated`'s fallback: a 500)
async fn decorate(sid: &str, messages: &Value) -> R<Value> {
    let msgs = Value::Array(py_list(messages)?);
    let got: R<Value> = async {
        let contexts = read(sid, "extras/contexts.json")
            .await
            .unwrap_or(Value::Null);
        let loose = read(sid, "extras/loose.json").await.unwrap_or(Value::Null);
        let keys = chat_extras_view_rs::port::reply_keys(msgs.clone())?;
        let mut extras_of = Map::new();
        for k in keys.as_array().into_iter().flatten() {
            let name = key_text(k)?.unwrap_or_default();
            let extras = match for_reply(sid, &name).await {
                Ok(e) => e,
                Err(e) => {
                    eprintln!("chat extras: turn {name} not read - session={sid}: {e}");
                    json!({ "steps": [], "cards": [], "answered": null })
                }
            };
            extras_of.insert(name, extras);
        }
        chat_extras_view_rs::port::decorated(
            msgs.clone(),
            contexts,
            loose,
            Value::Object(extras_of),
        )
    }
    .await;
    Ok(got.unwrap_or_else(|e| {
        eprintln!("chat history: the extras were not read - session={sid}: {e}");
        msgs
    }))
}

/// `chat._stage_open_again`: whether the part check Opus opened again still waits.
async fn stage_open_again(sid: &str, messages: &Value) -> R<bool> {
    let row = card_rules_rs::port::again_asked(read_dict(sid, "part_again.json").await, None)?;
    let declared = flow_rs::port::latest_declaration(messages.clone())?;
    chat_history_rs::port::open_again((!row.is_null()).then_some(row), json!(declared))
}

/// `list(v or [])` of a stored JSON value: a list's items, a dict's keys, a string's characters; nothing for a falsy
/// value; a TypeError for a number or `true`, which are not iterable.
fn py_list(v: &Value) -> R<Vec<Value>> {
    if !vocabulary_rs::port::truthy(v) {
        return Ok(Vec::new());
    }
    match v {
        Value::Array(items) => Ok(items.clone()),
        Value::String(text) => Ok(text.chars().map(|c| json!(c.to_string())).collect()),
        Value::Object(_) if stored_json::dict(v).is_some() => {
            let inner = v
                .get("$object")
                .and_then(Value::as_object)
                .or_else(|| v.as_object());
            Ok(inner.into_iter().flatten().map(|(k, _)| json!(k)).collect())
        }
        Value::Bool(_) => Err("TypeError: 'bool' object is not iterable".into()),
        Value::Number(n) if n.is_f64() => Err("TypeError: 'float' object is not iterable".into()),
        Value::Object(m) if m.contains_key("$num") => {
            Err("TypeError: 'float' object is not iterable".into())
        }
        _ => Err("TypeError: 'int' object is not iterable".into()),
    }
}

/// `GET /api/v1/chat/engineer/{session_id}/{key}` (api/v1/chat.engineer_reply): the AI mesh engineer's answer to one
/// message, from its own slot - {"status": "queued"} until its turn begins, {"status": "thinking", "doing"?} while it
/// works; once it ended (done, failed or stopped), the reply (kept in the conversation once), the plan card as it now
/// stands, whether the plan awaits Proceed, and what became of a run the message was sent during. Python's, decided
/// before counting: a part no Opus path owns, and a turn whose collected reply opens the part check again or applies a
/// route set (looked at again once the slot ends, before any write; a late hand-over gives back its count).
async fn engineer(params: HashMap<String, String>, req: Request) -> Response {
    let params = match crate::validation::path_uuids(&params, &["session_id"]) {
        Ok(canonical) => canonical,
        Err(_) if auth::left_to_python(req.headers()) => return to_python(req).await,
        Err(items) => return crate::validation::refused_for_owner(req, items).await,
    };
    let sid = params
        .get("session_id")
        .and_then(|s| uuid::Uuid::parse_str(s).ok());
    // `key: str`: the path segment as Starlette decodes it (an escaped one is Python's, as on every route)
    let key = params
        .get("key")
        .filter(|k| !k.is_empty() && !req.uri().path().contains('%'));
    let (Some(sid), Some(key)) = (sid, key.cloned()) else {
        return to_python(req).await;
    };
    if auth::left_to_python(req.headers()) {
        return to_python(req).await;
    }
    let sid_text = sid.hyphenated().to_string();
    let key = json!(key);
    if !card_view::CARD_READ_HERE {
        return to_python(req).await; // (the poll draws the card)
    }
    let peeked = match card_view::session_of(sid).await {
        Ok(got) => got,
        Err(_) => return to_python(req).await,
    };
    // An ended turn is answered here only on Opus's part whose card reads here, with no reopen or route set waiting
    // for it (`ready`). A turn still queued or thinking, or one the conversation never had, reads no owner, card or
    // `_after_reply` in Python either (`collect` answers before them): answered here on any part. (One that ends between
    // this look and the collect is handed over before anything is written: `collect`.)
    let ready = match &peeked {
        Some(session) => ready_for(session, sid, &sid_text, &key).await,
        None => true,
    };
    if !ready && !going(&sid_text, &key).await.unwrap_or(false) {
        return to_python(req).await;
    }
    let (method, uri, headers) = (
        req.method().clone(),
        req.uri().clone(),
        req.headers().clone(),
    );
    let counted = crate::rate_limit::plan(&req);
    // (the plan counted with: a refund gives back exactly the keys it incremented, the caller's address included,
    // which the request rebuilt for Python no longer carries)
    let given_back = counted.clone();
    drop(req);
    if let Some(limited) = crate::rate_limit::enforce(counted).await {
        return limited;
    }
    // (what a key's plan counted is given back with the transport's count when Python answers after all)
    let (credential, plan_count) = auth::resolve_counted(&headers).await;
    let p = match credential {
        Credential::Resolved(p) => p,
        Credential::Refused(res) => return res,
        Credential::Proxy => unreachable_proxy(),
    };
    if peeked.is_none() {
        return card_view::not_found();
    }
    match card_view::owned(&p, sid).await {
        Ok(true) => {}
        Ok(false) => return card_view::not_found(),
        Err(e) => return python_api::server_error("chat_history", e),
    }
    match reply_of(&p, sid, &sid_text, &key, ready).await {
        Ok(Some(body)) if !stored_json::unsendable(&body, true) => {
            python_api::json(StatusCode::OK, &body)
        }
        Ok(Some(_)) => {
            python_api::server_error("chat_history", "the reply cannot be written as JSON")
        }
        Ok(None) => {
            let mut again = Request::new(axum::body::Body::empty());
            *again.method_mut() = method;
            *again.uri_mut() = uri;
            *again.headers_mut() = headers;
            auth::give_back(given_back, plan_count).await;
            to_python(again).await
        }
        Err(e) => python_api::server_error("chat_history", e),
    }
}

/// `engineer_reply` after the session was found: the collected answer, what the reply set going (writing nothing:
/// anything that writes is Python's, none when so), and the ended turn's card, brief and follow-up.
async fn reply_of(
    p: &auth::Principal,
    sid: uuid::Uuid,
    sid_text: &str,
    key: &Value,
    ready: bool,
) -> R<Option<Value>> {
    let Some(mut got) = collect(sid, sid_text, key, true, ready).await? else {
        return Ok(None);
    };
    if got.get("status") == Some(&json!("done")) {
        // `_after_reply`: `_part_again` then `_route_set`, read again after the keep (a reopen, or a route set the
        // plan made under the lock leaves to Python, is handed over with nothing of it written)
        let Some(more) = after_reply(p, sid, sid_text, key).await? else {
            return Ok(None);
        };
        got = chat_history_rs::port::with_more(got, more)?;
    }
    if !chat_history_rs::port::reply_ended(got.clone())? {
        return Ok(Some(stored_json::from_port(got)));
    }
    // the ended turn: the conversation read again (`get_for_owner`), its card and brief
    let held = if card_view::owned(p, sid).await? {
        card_view::session_of(sid).await?
    } else {
        None
    };
    let (card, brief, messages) = match &held {
        None => (None, None, json!([])),
        Some(session) => {
            // (`EC.owns` never raises: an owner Rust cannot read is Python's to answer, the keep being once-only)
            let Ok(owner) = card_view::owner_of(session, sid_text).await else {
                return Ok(None);
            };
            if owner.opus != Some(true) {
                return Ok(None);
            }
            let Ok(read) = card_view::card_of(session, sid_text).await else {
                return Ok(None);
            };
            let card = match card_view::current(session, sid_text, &owner, &read).await {
                Ok(card) => (!card.is_null()).then_some(card),
                Err(e) => {
                    eprintln!("chat: the part's card was not read: {e}");
                    None
                }
            };
            let messages = messages_of(session);
            let messages = if vocabulary_rs::port::truthy(&messages) {
                messages
            } else {
                json!([])
            };
            (card, Some(chat_history_rs::port::opus_brief()?), messages)
        }
    };
    let head = chat_history_rs::port::reply_head(got, brief, card)?;
    let Some(followup) = followup(sid_text, key, messages).await? else {
        return Ok(None);
    };
    let got = chat_history_rs::port::with_more(head, json!({ "followup": followup }))?;
    Ok(Some(stored_json::from_port(got)))
}

/// `engineer_chat.slot`: the key's own reply slot, else the old pointer's.
async fn slot(sid: &str, key: &Value) -> R<Option<Value>> {
    let k = key_text(key)?.unwrap_or_default();
    if k.is_empty() {
        return Ok(None);
    }
    if let Some(own) = read_dict(sid, &format!("reply/{k}.json")).await {
        return Ok(Some(own));
    }
    let row =
        engineer_state_rs::port::slot_of(key.clone(), None, read_dict(sid, "owed.json").await)?;
    Ok((!row.is_null()).then_some(row))
}

/// `engineer_chat.followup`: what became of the run the message was sent during, read lazily in the original's order.
/// None (Python's) for a run id `uuid.UUID` reads past ASCII.
async fn followup(sid: &str, key: &Value, messages: Value) -> R<Option<Value>> {
    let got = slot(sid, key).await?.unwrap_or_else(|| json!({}));
    let start = chat_history_rs::port::followup_start(got, messages)?;
    if let Some(answer) = start.get("answer") {
        return Ok(Some(answer.clone()));
    }
    let (note, job) = (
        start["note"].clone(),
        start["job"].as_str().unwrap_or_default().to_owned(),
    );
    let midrun = |name: String| format!("sessions/{sid}/engineer/midrun/{name}");
    // `engineer_followup.asked`: never raises
    let asked = match crate::storage::exists(&midrun(format!("asked/{job}.json"))).await {
        Ok(true) => crate::storage::get_bytes(&midrun(format!("asked/{job}.json")))
            .await
            .ok()
            .and_then(|raw| stored_json::loads_for_ports(&raw)),
        _ => None,
    };
    let asked = asked.filter(|a| {
        stored_json::dict(a).is_some_and(|m| m.get("key").is_some_and(vocabulary_rs::port::truthy))
    });
    let said = chat_history_rs::port::followup_asked(asked, note)?;
    if let Some(answer) = said.get("answer") {
        return Ok(Some(answer.clone()));
    }
    // `engineer/record.settled`: a store error is not caught
    if crate::storage::exists(&midrun(format!("settled/{job}.json"))).await? {
        return Ok(Some(Value::Null));
    }
    let id = match crate::validation::stdlib_uuid(&job) {
        None => return Ok(None),
        Some(None) => {
            return Err(format!(
                "ValueError: badly formed hexadecimal UUID string: {job:?}"
            ));
        }
        Some(Some(id)) => id,
    };
    let pool = crate::db::pool().ok_or("database settings unreadable")?;
    let row =
        sqlx::query("SELECT status::text AS status, updated_at FROM simulation_jobs WHERE id = $1")
            .bind(id)
            .fetch_optional(pool)
            .await
            .map_err(|e| e.to_string())?;
    let Some(row) = row else {
        return Ok(Some(Value::Null));
    };
    let col = |e: sqlx::Error| e.to_string();
    let status: Option<String> = row.try_get("status").map_err(col)?;
    let at: Option<chrono::DateTime<chrono::Utc>> = row.try_get("updated_at").map_err(col)?;
    #[expect(
        clippy::cast_precision_loss,
        reason = "timedelta.total_seconds(): the microseconds as a float"
    )]
    let at = at.map(|t| t.timestamp_micros() as f64 / 1e6);
    let now = std::time::SystemTime::now()
        .duration_since(std::time::UNIX_EPOCH)
        .map_err(|e| e.to_string())?
        .as_secs_f64();
    chat_history_rs::port::followup_ended(json!(status), at, now).map(Some)
}
