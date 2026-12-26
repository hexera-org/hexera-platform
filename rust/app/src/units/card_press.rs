//! `POST /api/v1/chat/card/{session_id}/approve` (api/v1/chat_card.approve_card, application/card_press.press) and
//! `POST /api/v1/chat/card/{session_id}/change` (chat_card.change_card, card_press.change_again), on a part Opus owns,
//! and (agent AJ) on a part no Opus path owns: there the card is the older routes' (`_row`: their sync, which the press
//! takes only when it writes nothing; no `_note`, no `_unread`), only a change card's start is made here (press_change.rs
//! -> press_kept.rs: the kept change run or second look as a child job), every other kind's start is Python's, and the
//! Change answers `NO_CARD` with the card as it is (`change_again`: `_opus` is false).
//!
//! The press: what it answers without starting anything is answered here - the card it names lacks something or
//! carries a note the page did not show (refused before its claim), an older card or none (refused by the claim), a
//! press already starting it (waited for, as Python waits), the same press again (what it started), and a press whose
//! claim is taken but which a message Opus has not read holds back (the claim kept, then given back: `not_started`).
//! A plan card's press starts its run here (press_start.rs: the plan armed, the job, the launch), a version card's
//! press makes the version (press_version.rs), a study card's press starts the study's first round (press_study.rs)
//! and a family card's press its first round or the round that adds to it (press_family.rs), and a change card's press
//! (an older route's card on a part Opus owns now) hands what it holds to Opus (press_change.rs), unless what they
//! would read is Python's (foreseen there, from reads only before counting). When the claim under the lock comes out
//! otherwise than foreseen, nothing is written by it, the count is given back and Python answers the same request.
//!
//! The change: the started card whose run is over waits again as a new card (`card_rule.again`), under the session's
//! row lock with the ended run let go (`message.after_the_run`), or is refused while the run goes on. Python's, decided
//! before counting: a part whose state reading it would draw the part check again, a run id only `uuid.UUID` reads
//! (one with characters past ASCII), a column Python reads with an error, and a card that comes back holding no commands
//! (`card_press._row` takes them from the plan's record).

use std::collections::HashMap;
use std::time::{Duration, Instant};

use axum::extract::Request;
use axum::http::{HeaderMap, Method, StatusCode, Uri};
use axum::response::Response;
use serde_json::{Value, json};
use sqlx::Row;

#[path = "press_change.rs"]
mod press_change;
#[path = "press_family.rs"]
mod press_family;
#[path = "press_kept.rs"]
mod press_kept;
#[path = "press_start.rs"]
mod press_start;
#[path = "press_study.rs"]
mod press_study;
#[path = "press_version.rs"]
mod press_version;

use super::{
    Card, LIVE_CARD, Owner, Session, answered, busy, card_now, card_out, front, json_body, key,
    missed, missing, not_found, note_of, now, opus_part, owned, push_changed, row_of, shaped,
    to_python, unreachable_proxy,
};
use crate::auth::{self, Credential};
use crate::python_api;
use crate::stored_json;

/// `card_view.BUSY_WAIT_S`: how long a second press waits for the first one's start.
const BUSY_WAIT_S: f64 = 30.0;

pub(super) async fn handle(route: &str, params: HashMap<String, String>, req: Request) -> Response {
    // run to the end even when the client goes away (Python's handler is not cancelled by a disconnect): a claim is
    // never left without its answer, and a card brought back never without its run let go
    let change = route.ends_with("/change");
    let served = tokio::spawn(async move {
        if change {
            change_card(params, req).await
        } else {
            press(params, req).await
        }
    });
    match served.await {
        Ok(res) => res,
        Err(e) => python_api::server_error("card_press", e),
    }
}

/// The request as it came, to hand to Python whole after it was counted here.
struct Asked {
    method: Method,
    uri: Uri,
    headers: HeaderMap,
    bytes: axum::body::Bytes,
}

impl Asked {
    fn request(self) -> Request {
        let mut again = Request::new(axum::body::Body::from(self.bytes));
        *again.method_mut() = self.method;
        *again.uri_mut() = self.uri;
        *again.headers_mut() = self.headers;
        again
    }
}

/// What a card write read before counting: the session, its body as asked, the request (to count, or to hand to
/// Python), a copy of it, and the part (none when there is no such session).
struct Took<T> {
    sid: uuid::Uuid,
    sid_text: String,
    asked: T,
    req: Request,
    again: Asked,
    part: Option<(Session, Owner, Card)>,
}

/// The steps before counting, as `card_view.write_prelude` takes them: the path and the body as FastAPI reads them
/// (any it refuses or converts is Python's: its 422 lists every error), and the part's owner (a part no Opus path owns
/// is Python's: its card sync writes first; so is a card whose reading would write what is not written here). A key
/// caller is served as a header caller is (the key's owner and organisation); on a route that takes `plan_dep` (the
/// press: `plan` reaches a change card's start, `simulation.send_change`) a key that names a plan is Python's, as the
/// starts here hold every caller to the deployment's own limits (`plan == ""`).
async fn took<T>(
    params: HashMap<String, String>,
    req: Request,
    read: impl FnOnce(Option<&str>, &[u8]) -> Option<T>,
    plan_dep: bool,
) -> Result<Took<T>, Response> {
    let canonical = crate::validation::path_uuids(&params, &["session_id"]).ok();
    let Some(sid) = canonical
        .as_ref()
        .and_then(|p| p.get("session_id"))
        .and_then(|s| uuid::Uuid::parse_str(s).ok())
    else {
        return Err(to_python(req).await);
    };
    let (parts, body) = req.into_parts();
    let Ok(bytes) = axum::body::to_bytes(body, 16 * 1024 * 1024).await else {
        return Err(python_api::json(
            StatusCode::PAYLOAD_TOO_LARGE,
            &json!({ "detail": "body too large" }),
        ));
    };
    let content_type = parts
        .headers
        .get("content-type")
        .and_then(|v| v.to_str().ok());
    let asked = read(content_type, &bytes);
    let again = Asked {
        method: parts.method.clone(),
        uri: parts.uri.clone(),
        headers: parts.headers.clone(),
        bytes: bytes.clone(),
    };
    let req = Request::from_parts(parts, axum::body::Body::from(bytes));
    let Some(asked) = asked else {
        return Err(to_python(req).await);
    };
    let python = if plan_dep {
        auth::plan_needs_python(req.headers()).await
    } else {
        auth::left_to_python(req.headers())
    };
    if python {
        return Err(to_python(req).await);
    }
    let sid_text = sid.hyphenated().to_string();
    let part = match opus_part(sid, &sid_text).await {
        Ok(part) => part,
        // (a part no Opus path owns: its card as the GET reads it - for the press, only when the older routes' sync
        // writes nothing first; agent AJ)
        Err(why) if super::not_opus(&why) => {
            match super::kept_press_part(sid, &sid_text, plan_dep).await {
                Ok(part) => Some(part),
                Err(why) => {
                    eprintln!("card press: left to Python - session={sid_text}: {why}");
                    return Err(to_python(req).await);
                }
            }
        }
        Err(_) => return Err(to_python(req).await),
    };
    Ok(Took {
        sid,
        sid_text,
        asked,
        req,
        again,
        part,
    })
}

/// The counts made here, to give back when the request turns out to be Python's after all (Python counts it again):
/// a clone of the transport limiter's plan `enforce` counted with, and a key's plan window.
struct Counts(Option<crate::rate_limit::Plan>, auth::PlanCount);

impl Counts {
    async fn give_back(self) {
        auth::give_back(self.0, self.1).await;
    }
}

/// The rate limit and the caller, then the owner-scoped 404: the caller, and the counts to give back when the request
/// turns out to be Python's after all.
async fn counted(
    req: Request,
    sid: uuid::Uuid,
    part: Option<(Session, Owner, Card)>,
) -> Result<(auth::Principal, Counts, Session, Owner, Card), Response> {
    let counted = crate::rate_limit::plan(&req);
    let given_back = counted.clone();
    let headers = req.headers().clone();
    drop(req);
    if let Some(limited) = crate::rate_limit::enforce(counted).await {
        return Err(limited);
    }
    let (p, plan_count) = match auth::resolve_counted(&headers).await {
        (Credential::Resolved(p), plan_count) => (p, plan_count),
        (Credential::Refused(res), _) => return Err(res),
        (Credential::Proxy, _) => (unreachable_proxy(), auth::PlanCount::default()),
    };
    let Some((session, owner, card)) = part else {
        return Err(not_found());
    };
    match owned(&p, sid).await {
        Ok(true) => Ok((p, Counts(given_back, plan_count), session, owner, card)),
        Ok(false) => Err(not_found()),
        Err(e) => Err(python_api::server_error("card_press", e)),
    }
}

/// `PressIn` as pydantic takes it without converting anything: {id: 1-64 characters, revision: an int >= 1, noted:
/// a bool, false when absent} (other fields ignored). None for any other body: Python answers it.
fn press_in(content_type: Option<&str>, bytes: &[u8]) -> Option<Pressing> {
    let (id, revision, m) = card_in(content_type, bytes)?;
    let noted = match m.get("noted") {
        None => false,
        Some(Value::Bool(b)) => *b,
        Some(_) => return None,
    };
    Some(Pressing {
        id,
        revision,
        noted,
    })
}

/// `ChangeIn` as pydantic takes it without converting anything: {id: 1-64 characters, revision: an int >= 1}.
fn change_in(content_type: Option<&str>, bytes: &[u8]) -> Option<Pressing> {
    let (id, revision, _) = card_in(content_type, bytes)?;
    Some(Pressing {
        id,
        revision,
        noted: false,
    })
}

fn card_in(
    content_type: Option<&str>,
    bytes: &[u8],
) -> Option<(String, i64, serde_json::Map<String, Value>)> {
    if !json_body(content_type) {
        return None;
    }
    let Ok(Value::Object(m)) = serde_json::from_slice::<Value>(bytes) else {
        return None;
    };
    let id = m.get("id")?.as_str()?.to_owned();
    let revision = m.get("revision")?.as_i64()?;
    ((1..=64).contains(&id.chars().count()) && revision >= 1).then_some((id, revision, m))
}

/// The card and revision the page saw, and whether its note was on screen.
struct Pressing {
    id: String,
    revision: i64,
    noted: bool,
}

// ------------------------------------------------------------------------------------------------------ the press

/// `POST .../approve`: the card's Proceed.
async fn press(params: HashMap<String, String>, req: Request) -> Response {
    let t = match took(params, req, press_in, true).await {
        Ok(t) => t,
        Err(res) => return res,
    };
    if let Some((session, owner, card)) = &t.part {
        match foresee(&t.sid_text, &t.asked, session, owner, card, t.req.headers()).await {
            Ok(true) => {}
            // (a press whose start reads what only Python reads is Python's whole)
            Ok(false) => return to_python(t.req).await,
            Err(e) => {
                eprintln!("card press: left to Python - session={}: {e}", t.sid_text);
                return to_python(t.req).await;
            }
        }
    }
    let (p, given_back, session, owner, card) = match counted(t.req, t.sid, t.part).await {
        Ok(got) => got,
        Err(res) => return res,
    };
    match pressed(t.sid, &t.sid_text, &t.asked, &p, &session, &owner, &card).await {
        Ok(Some(answer)) => answered(Ok(answer)),
        Ok(None) => {
            // Python answers the same request whole: its middleware counts it, so the count made here is given back
            eprintln!(
                "card press: the claim came out otherwise than foreseen; left to Python - session={}",
                t.sid_text
            );
            given_back.give_back().await;
            to_python(t.again.request()).await
        }
        Err(e) => python_api::server_error("card_press", e),
    }
}

/// Whether the press is answered here, foreseen from reads only before anything is counted or written: false when
/// its claim would be taken and nothing holds it back (it starts work), or when the same press again answers what it
/// started with a value the answer's model converts.
async fn foresee(
    sid: &str,
    asked: &Pressing,
    session: &Session,
    owner: &Owner,
    card: &Card,
    headers: &HeaderMap,
) -> Result<bool, String> {
    // a plan card holding no commands (`"commands": null`) in any state: once the press leaves it waiting (a start
    // refused, a claim undone), `current()` takes the plan's commands onto it through `card_press._row`
    // (`EC.plan_record`, `CF.with_commands`, `CR.hold_form`), which is Python's; the whole press is
    if card.front.get("kind") == Some(&json!("plan"))
        && card.front.get("form").and_then(|f| f.get("commands")) == Some(&Value::Null)
    {
        return Ok(false);
    }
    let row = held_row(sid, card)?;
    if before_claim(sid, &row, asked, session, owner, card)
        .await?
        .is_some()
    {
        return Ok(true);
    }
    let (got, row, keep) = claim_of(row.unwrap_or(Value::Null), asked)?;
    if keep {
        // (`_unread` is read on Opus's part only)
        if !card.kept && !matches!(unread(sid, &row).await, Ok("")) {
            return Ok(true);
        }
        // (a plan card's run, a version, a study's first round, a family's round and a change card's start are made
        // here, unless what they read is Python's; a change card's run is read in the caller's tenant scope, so the
        // credential is read for it now - reads only: peeked, a key's use is stamped and counted once, after counting)
        let p = match row.get("kind").and_then(Value::as_str) {
            Some("change") => match auth::peek(headers).await {
                Credential::Resolved(p) => Some(p),
                _ => None,
            },
            _ => None,
        };
        let pool = crate::db::pool().ok_or("database settings unreadable")?;
        let mut conn = pool.acquire().await.map_err(|e| e.to_string())?;
        return start_foreseen(sid, &row, session, &mut conn, p.as_ref(), card.kept).await;
    }
    if got == card_rules_rs::port::AGAIN {
        return Ok(again_answer(row)?.is_some());
    }
    Ok(true)
}

/// Whether the start of the claimed card (`_STARTS[kind]`) is made here, read only: a plan's run (press_start.rs), a
/// version (press_version.rs), a study's first round (press_study.rs), a family's round (press_family.rs) and a change
/// card's start (press_change.rs: Opus asked, or the press refused; `p` the caller, for the run's tenant scope); every
/// other kind is Python's. On a part no Opus path owns (`kept`) only a change card's start is made here (press_change.rs
/// and press_kept.rs: the kept change run or second look).
async fn start_foreseen(
    sid: &str,
    row: &Value,
    session: &Session,
    conn: &mut sqlx::PgConnection,
    p: Option<&auth::Principal>,
    kept: bool,
) -> Result<bool, String> {
    if kept && row.get("kind").and_then(Value::as_str) != Some("change") {
        return Ok(false);
    }
    match row.get("kind").and_then(Value::as_str) {
        Some("change") => press_change::foreseen(sid, row, session, p).await,
        Some("version") => press_version::foreseen(sid, row, session, conn).await,
        Some("study") => press_study::foreseen(sid, row, session, conn).await,
        Some("family") => press_family::foreseen(sid, row, session, conn).await,
        _ => press_start::foreseen(sid, row, session, conn).await,
    }
}

/// `_STARTS[kind]` inside the press's grant, for a kind `start_foreseen` makes here.
async fn start_here(
    sid: uuid::Uuid,
    sid_text: &str,
    asked: &Pressing,
    p: &auth::Principal,
    session: &Session,
    row: &Value,
) -> Result<press_start::Outcome, String> {
    match row.get("kind").and_then(Value::as_str) {
        Some("change") => press_change::start(sid, sid_text, asked, p, session, row).await,
        Some("version") => press_version::start(sid, sid_text, asked, p, session, row).await,
        Some("study") => press_study::start(sid, sid_text, asked, p, session, row).await,
        Some("family") => press_family::start(sid, sid_text, asked, p, session, row).await,
        _ => press_start::start(sid, sid_text, asked, p, session, row).await,
    }
}

/// The card `card_press._row` leaves in front, read only (`row_of` without its write): a waiting plan card whose part
/// moved on under it holds the part as it is now (`hold_part_row`), as it reads back once kept.
fn held_row(sid: &str, card: &Card) -> Result<Option<Value>, String> {
    let row = card.front.clone();
    if row.is_null() {
        return Ok(None);
    }
    let waiting = row.get("kind").and_then(Value::as_str) == Some("plan")
        && row.get("state").and_then(Value::as_str) == Some("waiting");
    if !waiting {
        return Ok(Some(row));
    }
    let part = card.part()?;
    if super::same_json(&part, row.get("part").unwrap_or(&Value::Null)) {
        return Ok(Some(row));
    }
    let id = row.get("id").ok_or("KeyError: 'id'")?;
    let id = turn_rs::port::py_str(id)?;
    let revision = row.get("revision").cloned().unwrap_or_default();
    let revision = if vocabulary_rs::port::truthy(&revision) {
        turn_rs::port::int(&turn_rs::port::py_int(&revision)?)
    } else {
        json!(0)
    };
    let held = card_rules_rs::port::hold_part_row(Some(row.clone()), json!(id), revision, part)?;
    if held.is_null() {
        return Ok(Some(row));
    }
    // (as `front` reads it back: written with `json.dumps`, read as the ports take it, `as_front`, `card_older.card`)
    let body = stored_json::dumps(&stored_json::from_port(held));
    let read =
        stored_json::loads_for_ports(body.as_bytes()).ok_or("the held card does not read back")?;
    let got = card_rules_rs::port::as_front(json!(sid), Some(read))?;
    if got.is_null() {
        return Ok(None);
    }
    Ok(card_older_rs::port::card(got).ok().flatten())
}

/// What stops the press before its claim, on the card the page saw: the one thing it lacks, else the note the page
/// did not show (`noted`). None when it goes on to the claim.
async fn before_claim(
    sid: &str,
    row: &Option<Value>,
    asked: &Pressing,
    session: &Session,
    owner: &Owner,
    card: &Card,
) -> Result<Option<Value>, String> {
    let is = card_view_rs::port::_is(row.clone(), json!(asked.id), json!(asked.revision))?;
    if !vocabulary_rs::port::truthy(&is) {
        return Ok(None);
    }
    let lacks = missing(session, sid, row, owner, card).await?;
    if vocabulary_rs::port::truthy(&lacks) {
        return Ok(Some(lacks));
    }
    // (`_note` is read on Opus's part only)
    if asked.noted || card.kept {
        return Ok(None);
    }
    let note = note_of(sid, row).await?;
    Ok((!note.is_empty()).then(|| json!(note)))
}

/// `card_rules.claim_step` on the card in front: (what it found, the card as it stands or marked starting, whether
/// that is to be kept).
fn claim_of(front: Value, asked: &Pressing) -> Result<(String, Value, bool), String> {
    let got = card_rules_rs::port::claim_step(
        (!front.is_null()).then_some(front),
        json!(asked.id),
        json!(asked.revision),
        json!(now()),
    )?;
    step_of(got)
}

/// A rule's (found, row, keep) as the ports answer it.
fn step_of(got: Value) -> Result<(String, Value, bool), String> {
    let items = got
        .get("$tuple")
        .and_then(Value::as_array)
        .or_else(|| got.as_array())
        .cloned()
        .unwrap_or_default();
    let [found, row, keep] = items.as_slice() else {
        return Err(format!("a card rule answered {got}"));
    };
    Ok((
        found.as_str().unwrap_or_default().to_owned(),
        row.clone(),
        vocabulary_rs::port::truthy(keep),
    ))
}

/// `card_press._unread` on the claimed card: Opus still reading the user's last message, or a message of theirs it
/// never got to that is newer than the card; "" when the card has it all. Err with Python's error where
/// `float(row.get("at") or 0.0)` raises (the press then fails in plain words).
async fn unread(sid: &str, row: &Value) -> Result<&'static str, String> {
    if busy(sid).await {
        return Ok(card_view_rs::port::OPUS_ANSWERING);
    }
    let missed = missed(sid).await;
    let at = row.get("at").cloned().unwrap_or_default();
    let at = if vocabulary_rs::port::truthy(&at) {
        turn_rs::port::number(&at)?
    } else {
        0.0
    };
    Ok(if missed > at {
        card_view_rs::port::OPUS_MISSED
    } else {
        ""
    })
}

/// `CR._write`: `json.dumps(row, default=str)` kept as the card record; false (logged) when it was not kept.
async fn keep(sid: &str, row: &Value) -> bool {
    let body = stored_json::dumps(&stored_json::from_port(row.clone()));
    match crate::storage::put_bytes(
        &key(sid, "front_card.json"),
        body.into_bytes(),
        "application/json",
    )
    .await
    {
        Ok(_) => true,
        Err(e) => {
            eprintln!("card rule: front_card.json was not kept - session={sid}: {e}");
            false
        }
    }
}

/// `card_press.press` after the session was found. None when the press turns out to start work after all (the claim
/// under the lock came out otherwise than foreseen): nothing was written by it, and Python answers.
async fn pressed(
    sid: uuid::Uuid,
    sid_text: &str,
    asked: &Pressing,
    p: &auth::Principal,
    session: &Session,
    owner: &Owner,
    card: &Card,
) -> Result<Option<(StatusCode, Value)>, String> {
    let refused = |why: Value| async move {
        let card = card_now(sid, sid_text).await?;
        Ok::<_, String>(Some((
            StatusCode::CONFLICT,
            json!({ "detail": { "message": stored_json::from_port(why), "card": card } }),
        )))
    };
    // `_row(session)`: a waiting plan card holds the part as it is now. (Only in a race - the claim below comes out
    // otherwise than `foresee` read it - can this hold be written before the press goes to Python: Python's own `_row`
    // then finds the part held and writes nothing more, so the card and its one push are what Python alone leaves.)
    let row = match row_of(session, sid_text, card).await {
        // (an older card met here after `foresee` read none: its commands are Python's to take, nothing written yet)
        Err(e) if e == super::card_commands::UNREAD => return Ok(None),
        // (a part no Opus path owns whose older routes' sync turned Python's since it was foreseen: nothing written)
        Err(e) if card.kept && super::python_now(&e) => return Ok(None),
        got => got?,
    };
    let row = (!row.is_null()).then_some(row);
    if let Some(why) = before_claim(sid_text, &row, asked, session, owner, card).await? {
        return refused(why).await;
    }
    // `msg.under_session_lock`: `SessionRepository.get_for_update`, the claim, the commit
    let pool = crate::db::pool().ok_or("database settings unreadable")?;
    let mut tx = pool.begin().await.map_err(|e| e.to_string())?;
    sqlx::query(
        "SELECT chat_sessions.id FROM chat_sessions WHERE chat_sessions.id = $1 FOR UPDATE",
    )
    .bind(sid)
    .fetch_optional(&mut *tx)
    .await
    .map_err(|e| e.to_string())?;
    let (mut got, mut row, keeps) = claim_of(front(sid_text).await?, asked)?;
    // (read before the claim is kept, so that a press that starts work writes nothing here)
    let mut held_back = Ok("");
    let mut starts = false;
    if keeps {
        // (`_unread` is read on Opus's part only)
        held_back = if card.kept {
            Ok("")
        } else {
            unread(sid_text, &row).await
        };
        if matches!(held_back, Ok("")) {
            // a start: the plan card's run is started here (as foreseen), every other one is Python's
            // (read in this transaction; anything it cannot read is Python's, nothing written)
            starts = start_foreseen(sid_text, &row, session, &mut tx, Some(p), card.kept)
                .await
                .unwrap_or(false);
            if !starts {
                tx.rollback().await.map_err(|e| e.to_string())?;
                return Ok(None);
            }
        }
        if !keep(sid_text, &row).await {
            got = card_rules_rs::port::BUSY.to_owned();
            starts = false;
        }
    }
    tx.commit().await.map_err(|e| e.to_string())?;
    // a press starting it now: the second one waits for the first, looking again every half second
    let t0 = Instant::now();
    while got == card_rules_rs::port::BUSY && t0.elapsed().as_secs_f64() < BUSY_WAIT_S {
        tokio::time::sleep(Duration::from_millis(500)).await;
        row = front(sid_text).await?;
        let after = card_view_rs::port::busy_after(
            (!row.is_null()).then(|| row.clone()),
            json!(asked.id),
            json!(asked.revision),
        )?;
        got = after.as_str().unwrap_or_default().to_owned();
    }
    if got == card_rules_rs::port::AGAIN {
        return Ok(again_answer(row)?.map(|body| (StatusCode::OK, body)));
    }
    if got != card_rules_rs::port::OK || row.is_null() {
        return refused(card_view_rs::port::press_refusal(got)?).await;
    }
    let why = if starts {
        // `_STARTS["plan"]` inside the press's grant: started, refused, or (the locked row read otherwise than
        // foreseen, nothing but the claim written) given back to Python
        match start_here(sid, sid_text, asked, p, session, &row).await {
            Ok(press_start::Outcome::Started(answer)) => return Ok(Some((StatusCode::OK, answer))),
            // (it started: the answer only Python's response model refuses)
            Ok(press_start::Outcome::Failed(e)) => return Err(e),
            Ok(press_start::Outcome::Refused(why)) => why,
            Ok(press_start::Outcome::Handover) => {
                let back = card_rules_rs::port::unstarted(
                    Some(front(sid_text).await?).filter(|r| !r.is_null()),
                    json!(asked.id),
                )?;
                if !back.is_null() {
                    keep(sid_text, &back).await;
                }
                return Ok(None);
            }
            Err(e) => {
                eprintln!(
                    "card press: card {} revision {} did not start - session={sid_text}: {e}",
                    asked.id, asked.revision
                );
                card_view_rs::port::failed_words(json!(""))?
            }
        }
    } else {
        // the claim was taken, and a message Opus has not read holds it back (or reading that failed): nothing
        // started, and the card waits again, as it was (`CR.not_started`, no push)
        match held_back {
            Ok(words) => json!(words),
            Err(_) => card_view_rs::port::failed_words(json!(""))?,
        }
    };
    let back = card_rules_rs::port::unstarted(
        Some(front(sid_text).await?).filter(|r| !r.is_null()),
        json!(asked.id),
    )?;
    if !back.is_null() {
        keep(sid_text, &back).await;
    }
    refused(why).await
}

/// The same press again (`AGAIN`): `_answer(row or {}, (row or {}).get("started") or {})` as `PressOut` dumps it.
/// None when the model would convert one of its values (a run id not in its plain form, a study id that is no str):
/// Python's.
fn again_answer(row: Value) -> Result<Option<Value>, String> {
    let row = if vocabulary_rs::port::truthy(&row) {
        row
    } else {
        json!({})
    };
    let started = row.get("started").cloned().unwrap_or_default();
    let started = if vocabulary_rs::port::truthy(&started) {
        started
    } else {
        json!({})
    };
    let got = stored_json::from_port(card_view_rs::port::answer_of(row, started)?);
    let card = match got.get("card") {
        None | Some(Value::Null) => Value::Null,
        Some(card) => shaped(card, LIVE_CARD, "LiveCard")?,
    };
    let plain = |name: &str| -> Option<Value> {
        match got.get(name) {
            None | Some(Value::Null) => Some(Value::Null),
            Some(Value::String(s)) if plain_uuid(s) => Some(json!(s)),
            Some(_) => None,
        }
    };
    let (Some(job_id), Some(change_of)) = (plain("job_id"), plain("change_of")) else {
        return Ok(None);
    };
    let study_id = match got.get("study_id") {
        None | Some(Value::Null) => Value::Null,
        Some(Value::String(s)) => json!(s),
        Some(_) => return Ok(None),
    };
    let reply = got.get("reply").cloned().unwrap_or(json!(""));
    Ok(Some(json!({
        "card": card, "reply": reply, "job_id": job_id, "study_id": study_id, "change_of": change_of,
    })))
}

/// A UUID written as `str(uuid.UUID(...))` writes it: 36 characters, lower-case hex, hyphens at 8-4-4-4-12.
fn plain_uuid(s: &str) -> bool {
    s.len() == 36
        && s.bytes().enumerate().all(|(i, b)| match i {
            8 | 13 | 18 | 23 => b == b'-',
            _ => b.is_ascii_digit() || (b'a'..=b'f').contains(&b),
        })
}

// ----------------------------------------------------------------------------------------------------- the change

/// `POST .../change`: a started card's Change, once its run is over.
async fn change_card(params: HashMap<String, String>, req: Request) -> Response {
    let t = match took(params, req, change_in, false).await {
        Ok(t) => t,
        Err(res) => return res,
    };
    if let Some((session, _, card)) = &t.part
        && !card.kept
        && let Err(why) = change_here(&t.sid_text, &t.asked, session, card)
    {
        eprintln!(
            "card change: left to Python - session={}: {why}",
            t.sid_text
        );
        return to_python(t.req).await;
    }
    let (p, given_back, _, _, card) = match counted(t.req, t.sid, t.part).await {
        Ok(got) => got,
        Err(res) => return res,
    };
    if card.kept {
        // `change_again` on a part no Opus path owns (agent AJ): `_opus` is false, so nothing changes - the card as it
        // is now (`current`: the older routes' sync, then the card) with `NO_CARD`; a sync Python's since it was
        // foreseen hands the request over, the count given back
        return match card_now(t.sid, &t.sid_text).await {
            Ok(card) => answered(Ok((
                StatusCode::CONFLICT,
                json!({ "detail": { "message": card_view_rs::port::NO_CARD, "card": card } }),
            ))),
            Err(e) if super::python_now(&e) => {
                eprintln!(
                    "card change: left to Python - session={}: {e} (after counting)",
                    t.sid_text
                );
                given_back.give_back().await;
                to_python(t.again.request()).await
            }
            Err(e) => python_api::server_error("card_press", e),
        };
    }
    match changed(t.sid, &t.sid_text, &t.asked, &p, &card).await {
        Ok(Some(answer)) => answered(Ok(answer)),
        Ok(None) => {
            eprintln!(
                "card change: the locked row reads otherwise than foreseen; left to Python - session={}",
                t.sid_text
            );
            given_back.give_back().await;
            to_python(t.again.request()).await
        }
        Err(e) => python_api::server_error("card_press", e),
    }
}

/// Whether the change is answered here, decided from reads only before counting: the part as it is set now was read
/// without drawing the check again, the run to wait on reads here as Python reads it, and a card brought back would
/// be drawn here (one holding no commands is taken onto its plan's commands by `card_press._row`: Python's).
fn change_here(sid: &str, asked: &Pressing, session: &Session, card: &Card) -> Result<(), String> {
    let part = card.part()?;
    let gate = session
        .fields
        .get("intake_gate")
        .cloned()
        .unwrap_or_default();
    let messages = session.fields.get("messages").cloned().unwrap_or_default();
    let job = session.job_id.map(|j| j.hyphenated().to_string());
    last_run(job, &messages, &gate)?;
    let new_id = format!("c_{}", &uuid::Uuid::nil().simple().to_string()[..12]);
    let (got, row, kept) = step_of(card_rules_rs::port::again_step(
        (!card.front.is_null()).then(|| card.front.clone()),
        json!(asked.id),
        json!(asked.revision),
        part,
        new_id,
    )?)?;
    let row = stored_json::from_port(row);
    if kept
        && got == card_rules_rs::port::OK
        && row.get("kind") == Some(&json!("plan"))
        && row.get("form").and_then(|f| f.get("commands")) == Some(&Value::Null)
    {
        return Err(format!("{sid}: the card comes back holding no commands"));
    }
    Ok(())
}

/// `message._last_run`'s run id, from the locked row's `job_id`, messages and intake gate: the run it is linked to,
/// else the one its approval dispatched (`chat_history._dispatched_job_id`), then the newest change run marked after it
/// in the conversation (`message._run_chain`). None before any run. Err (Python's) where Python raises reading the
/// columns, or where `uuid.UUID` reads a text with characters past ASCII.
pub(in crate::units) fn last_run(
    job: Option<String>,
    messages: &Value,
    gate: &Value,
) -> Result<Option<String>, String> {
    // `dict(locked.intake_gate or {})`, read whatever the run
    let gate = match gate {
        g if !vocabulary_rs::port::truthy(g) => serde_json::Map::new(),
        Value::Object(m) if !m.contains_key("$object") => m.clone(),
        _ => return Err("the intake gate is no dict".into()),
    };
    let base = match job {
        Some(job) => job,
        None => {
            // `(gate.get("approval") or {}).get("job_id")`
            let raw = match gate.get("approval") {
                Some(a) if vocabulary_rs::port::truthy(a) => match a {
                    Value::Object(m) if !m.contains_key("$object") => {
                        m.get("job_id").cloned().unwrap_or_default()
                    }
                    _ => return Err("the approval is no dict".into()),
                },
                _ => Value::Null,
            };
            if !vocabulary_rs::port::truthy(&raw) {
                return Ok(None);
            }
            let Value::String(raw) = raw else {
                return Err("the dispatched run id is no str".into());
            };
            match uuid_of(&raw)? {
                Some(id) => id,
                None => return Ok(None),
            }
        }
    };
    // `list(locked.messages or [])`
    let messages = match messages {
        m if !vocabulary_rs::port::truthy(m) => json!([]),
        Value::Array(_) => messages.clone(),
        _ => return Err("the messages are no list".into()),
    };
    let marked: Vec<Option<String>> = message_runs_rs::port::marked_runs(messages)?
        .into_iter()
        .map(|m| m.as_str().map(str::to_owned))
        .collect();
    let at = marked
        .iter()
        .position(|m| m.as_deref() == Some(base.as_str()));
    let Some(last) = marked.last() else {
        return Ok(Some(base));
    };
    if at.is_none() || last.as_deref() == Some(base.as_str()) {
        return Ok(Some(base));
    }
    // `uuid.UUID(marked[-1])`, `base` for its ValueError
    let last = last
        .as_deref()
        .ok_or("a marked run id holds half of a surrogate pair")?;
    Ok(Some(uuid_of(last)?.unwrap_or(base)))
}

/// `str(uuid.UUID(text))` (`validation::stdlib_uuid`, proven by check_stdlib_uuid.sh): None for its ValueError, Err for
/// a text with characters past ASCII (`int(_, 16)` reads digits and spaces of other scripts): Python's.
fn uuid_of(text: &str) -> Result<Option<String>, String> {
    match crate::validation::stdlib_uuid(text) {
        Some(got) => Ok(got.map(|id| id.hyphenated().to_string())),
        None => Err(format!("{text:?} is read by uuid.UUID only")),
    }
}

/// `card_press.change_again` after the session was found (on Opus's part): under the session's row lock
/// (`message.after_the_run`), nothing while the run is going; else the card comes back (`card_rule.again`) and the
/// ended run is let go (`release_job`). Then the card as it is now. None when the locked row reads otherwise than
/// foreseen (nothing written): Python's.
async fn changed(
    sid: uuid::Uuid,
    sid_text: &str,
    asked: &Pressing,
    p: &auth::Principal,
    card: &Card,
) -> Result<Option<(StatusCode, Value)>, String> {
    let part = card.part()?;
    let pool = crate::db::pool().ok_or("database settings unreadable")?;
    let mut tx = pool.begin().await.map_err(|e| e.to_string())?;
    let locked = sqlx::query(
        "SELECT owner_id, job_id, messages::text AS messages, intake_gate::text AS intake_gate \
         FROM chat_sessions WHERE chat_sessions.id = $1 FOR UPDATE",
    )
    .bind(sid)
    .fetch_optional(&mut *tx)
    .await
    .map_err(|e| e.to_string())?;
    let col = |e: sqlx::Error| e.to_string();
    let (over, got) = match locked {
        None => (true, None),
        Some(r) if r.try_get::<String, _>("owner_id").map_err(col)? != p.owner_id => (true, None),
        Some(r) => {
            let job: Option<uuid::Uuid> = r.try_get("job_id").map_err(col)?;
            let doc = |name: &str| -> Result<Option<Value>, String> {
                Ok(match r.try_get::<Option<String>, _>(name).map_err(col)? {
                    None => Some(Value::Null),
                    Some(raw) => stored_json::loads_for_ports(raw.as_bytes()),
                })
            };
            let (Some(messages), Some(gate)) = (doc("messages")?, doc("intake_gate")?) else {
                tx.rollback().await.map_err(|e| e.to_string())?;
                return Ok(None);
            };
            let Ok(run) = last_run(job.map(|j| j.hyphenated().to_string()), &messages, &gate)
            else {
                tx.rollback().await.map_err(|e| e.to_string())?;
                return Ok(None);
            };
            let live = match run {
                Some(run) => match live(&mut tx, &run).await? {
                    Some(live) => live,
                    None => {
                        tx.rollback().await.map_err(|e| e.to_string())?;
                        return Ok(None);
                    }
                },
                None => false,
            };
            if live {
                (false, None)
            } else {
                let got = again(sid_text, asked, part).await?;
                if got.is_some() && job.is_some() {
                    // `SessionRepository.release_job`: the session's current run let go (its `updated_at` with it)
                    sqlx::query(
                        "UPDATE chat_sessions SET job_id = NULL, updated_at = now() WHERE chat_sessions.id = $1",
                    )
                    .bind(sid)
                    .execute(&mut *tx)
                    .await
                    .map_err(|e| e.to_string())?;
                }
                (true, got)
            }
        }
    };
    tx.commit().await.map_err(|e| e.to_string())?;
    let card = card_now(sid, sid_text).await?;
    if got.is_some() {
        return Ok(Some((StatusCode::OK, card_out(card, sid_text).await?)));
    }
    let reply = if over {
        card_view_rs::port::OLD_CARD
    } else {
        card_view_rs::port::RUN_GOING
    };
    Ok(Some((
        StatusCode::CONFLICT,
        json!({ "detail": { "message": reply, "card": card } }),
    )))
}

/// Whether the run is still going (`job_state.is_active` of its status; a run not kept is not), read in the lock's
/// transaction as `JobRepository.get_internal` reads it. None where Python raises reading the rest of it
/// (`run_facts.of_final_result`: a final result that is no dict).
pub(in crate::units) async fn live(
    tx: &mut sqlx::Transaction<'_, sqlx::Postgres>,
    run: &str,
) -> Result<Option<bool>, String> {
    let id = uuid::Uuid::parse_str(run).map_err(|e| e.to_string())?;
    let row = sqlx::query(
        "SELECT status::text AS status, final_result::text AS final_result FROM simulation_jobs \
         WHERE simulation_jobs.id = $1",
    )
    .bind(id)
    .fetch_optional(&mut **tx)
    .await
    .map_err(|e| e.to_string())?;
    let Some(r) = row else { return Ok(Some(false)) };
    let col = |e: sqlx::Error| e.to_string();
    if let Some(raw) = r
        .try_get::<Option<String>, _>("final_result")
        .map_err(col)?
    {
        let fits = stored_json::loads_for_ports(raw.as_bytes())
            .is_some_and(|v| !vocabulary_rs::port::truthy(&v) || stored_json::dict(&v).is_some());
        if !fits {
            return Ok(None);
        }
    }
    let status: Option<String> = r.try_get("status").map_err(col)?;
    Ok(Some(matches!(
        status.as_deref(),
        Some("pending" | "running" | "queued")
    )))
}

/// `CR.again` as `change_again`'s step keeps it: the card brought back (or back already), None when it is not (OLD,
/// NONE, LOCKED, or it could not be kept: BUSY).
async fn again(sid: &str, asked: &Pressing, part: Value) -> Result<Option<Value>, String> {
    let row = front(sid).await?;
    let new_id = format!("c_{}", &uuid::Uuid::new_v4().simple().to_string()[..12]);
    let (got, row, kept) = step_of(card_rules_rs::port::again_step(
        (!row.is_null()).then_some(row),
        json!(asked.id),
        json!(asked.revision),
        part,
        new_id,
    )?)?;
    if got != card_rules_rs::port::OK {
        return Ok(None);
    }
    if !kept {
        return Ok(Some(row));
    }
    if !keep(sid, &row).await {
        return Ok(None);
    }
    push_changed(sid).await;
    Ok(Some(row))
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn bodies_pydantic_takes_as_they_are() {
        let ct = Some("application/json");
        let got = press_in(
            ct,
            br#"{"id": "c_1", "revision": 2, "noted": true, "x": 1}"#,
        )
        .map(|p| (p.id, p.revision, p.noted));
        assert_eq!(got, Some(("c_1".to_owned(), 2, true)));
        assert!(press_in(ct, br#"{"id": "c_1", "revision": 2}"#).is_some_and(|p| !p.noted));
        for body in [
            &br#"{"id": "c_1", "revision": 2, "noted": 1}"#[..],
            br#"{"id": "c_1", "revision": 0}"#,
            br#"{"id": "", "revision": 1}"#,
            br#"{"id": "c_1", "revision": 2.0}"#,
            br#"{"id": "c_1", "revision": "2"}"#,
            br#"[1]"#,
        ] {
            assert!(press_in(ct, body).is_none());
        }
        assert!(press_in(Some("text/plain"), br#"{"id": "c_1", "revision": 2}"#).is_none());
        assert!(change_in(ct, br#"{"id": "c_1", "revision": 2, "noted": "x"}"#).is_some());
    }

    #[test]
    fn run_ids_read_as_uuid_reads_them() {
        let plain = "0a10b000-0000-4000-8000-000000000001";
        assert_eq!(uuid_of(plain), Ok(Some(plain.to_owned())));
        assert_eq!(
            uuid_of("{urn:uuid:0A10B000000040008000000000000001}"),
            Ok(Some(plain.to_owned()))
        );
        assert_eq!(uuid_of("j1"), Ok(None));
        assert!(uuid_of("0a10b000-0000-4000-8000-00000000000\u{661}").is_err());
        assert!(plain_uuid(plain) && !plain_uuid(&plain.to_uppercase()));
    }

    #[test]
    fn the_last_run_follows_the_chain() {
        let a = "0a10b000-0000-4000-8000-000000000001".to_owned();
        let b = "0a10b000-0000-4000-8000-000000000002";
        let msgs = json!([{"job_id": a}, {"role": "user"}, {"job_id": b}]);
        assert_eq!(
            last_run(Some(a.clone()), &msgs, &json!(null)),
            Ok(Some(b.to_owned()))
        );
        assert_eq!(
            last_run(Some(a.clone()), &json!([]), &json!({})),
            Ok(Some(a.clone()))
        );
        let gate = json!({"approval": {"job_id": a}});
        assert_eq!(
            last_run(None, &json!([{"job_id": "x"}]), &gate),
            Ok(Some(a.clone()))
        );
        assert_eq!(
            last_run(None, &json!([]), &json!({"approval": {}})),
            Ok(None)
        );
        assert!(last_run(None, &json!([]), &json!({"approval": [1]})).is_err());
        assert!(last_run(Some(a), &json!([]), &json!([1])).is_err());
    }
}
