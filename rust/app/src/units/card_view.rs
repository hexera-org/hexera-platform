//! `GET /api/v1/chat/card/{session_id}` (api/v1/chat_card.read_card, application/card_press.current): the part's one
//! live card as the page draws it, and where the part's reading stands; its repair choice and its Save. On a part Opus
//! owns (engineer-owner-rs over the session's columns with the plan record's analysis, its upload and the stage's stored
//! choice) the card is read and drawn here (card-rules-rs, card-view-rs, card-part-rows-rs, fea-check-rs,
//! engineer-owner-rs `missing_of`): a waiting plan card holds the part as it is now (`card_rule.hold_part`, written
//! here), with the part's rows and the far field's defaults beside the plan's own. Agent II (2026-12-24): a plan record
//! from before it kept the analysis is settled here (`card_part.settle_record`: card-settle-rs, card_stage.rs), and a
//! check that would be drawn again - by that settle (`plan_record.draw`) or to read the part (`stage_inputs._stage`:
//! `restage`, `served_for_opus`) - is drawn by the geometry service (`draw`, `stage_of`); every `_opus(session)` after
//! `_row` reads the owner again once a settle moved the record. On a part no Opus path owns the card's reads and its
//! writes (repair choice, Save) are answered here when the older routes' sync writes nothing or takes the card back
//! (card_kept.rs). Agent QQ: a waiting plan card from before it held its plan's commands takes them from the plan's
//! record (`EC.plan_record`, `CF.with_commands`, `CR.hold_form`: card_commands.rs over cancel_restore.rs) on these
//! three routes. Python's, decided before counting from reads only: the older routes' sync putting a plan's card up
//! where card_kept.rs leaves it to Python (a card in front it would replace, a study, a brief plan_brief.rs leaves to
//! Python) or taking one back beside any study, a draw with no geometry service configured, an
//! older card whose plan record only Python reads (card_commands.rs says which), and a Save of the part's own rows
//! (the unit, the plan record, Opus asked again); after counting (the count given back) a sync, a draw or a plan record
//! that turned Python's since it was foreseen, or a geometry service that did not answer.

use std::collections::HashMap;

use axum::extract::Request;
use axum::http::StatusCode;
use axum::response::Response;
use serde_json::{Map, Value, json};
use sqlx::Row;

use super::build_ledger_record::contract::{LIVE_CARD, PART_READING, shaped};
use super::projects::{scope, to_python, unreachable_proxy};
use crate::auth::{self, Credential};
use crate::python_api::{self, json as respond};
use crate::storage::ReadError;
use crate::stored_json;

#[path = "card_press.rs"]
pub(super) mod card_press;

#[path = "card_stage.rs"]
mod card_stage;

#[path = "card_kept.rs"]
mod card_kept;

#[path = "card_commands.rs"]
mod card_commands;

/// `engineer/record.restore` read only: shared by an older card's commands (card_commands.rs) and the cancel's
/// follow-up (cancel_followup.rs).
#[path = "cancel_restore.rs"]
pub(in crate::units) mod cancel_restore;

/// The session's row as the card reads it.
pub(super) struct Session {
    /// `engineer_chat.session_fields`: the columns the ownership check reads.
    pub(super) fields: Value,
    pub(super) source_id: Option<uuid::Uuid>,
    pub(super) job_id: Option<uuid::Uuid>,
    pub(super) interpretation: Option<uuid::Uuid>,
    owner_id: String,
    organization_id: Option<uuid::Uuid>,
}

/// What the ownership check reads besides the session: its upload and the stage's stored choice.
#[derive(Clone)]
pub(super) struct Owner {
    pub(super) source: Option<Value>,
    pub(super) choice: String,
    pub(super) settled: bool,
    /// `engineer_chat.owns`, None when it could not be read as data (Python's to answer)
    pub(super) opus: Option<bool>,
}

pub async fn handle(route: &str, params: HashMap<String, String>, req: Request) -> Response {
    if route.ends_with("/approve") || route.ends_with("/change") {
        return card_press::handle(route, params, req).await;
    }
    // run to the end even when the client goes away (Python's handler is not cancelled by a disconnect): a record
    // settled is drawn, a card taken back or holding the part is pushed, a choice or a Save is kept and pushed
    let route = route.to_owned();
    let served = tokio::spawn(async move {
        if route.ends_with("/repair") {
            repair(params, req).await
        } else if route.ends_with("/save") {
            save(params, req).await
        } else {
            read(params, req).await
        }
    });
    match served.await {
        Ok(res) => res,
        Err(e) => python_api::server_error("card_view", e),
    }
}

/// Whether a step after counting turned out to be Python's (a draw with no geometry service or its answer, the older
/// routes' sync putting a card up): the request is then handed over whole.
fn python_now(e: &str) -> bool {
    e == card_stage::UNDRAWN || e == card_kept::UNSYNCED || e == card_commands::UNREAD
}

/// `GET /api/v1/chat/card/{session_id}`.
async fn read(params: HashMap<String, String>, req: Request) -> Response {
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
    let part = match opus_part_with(sid, &sid_text, true).await {
        Ok(part) => part.map(|(session, owner, card)| (session, owner, Some(card))),
        // a part no Opus path owns whose card sync writes nothing is read here too (`kept_part`); else the older
        // routes' card sync writes first, and on Opus's part a record to settle or a check to draw again: Python's
        Err(why) => match kept_part(sid, &sid_text).await {
            Ok(part) => Some(part),
            Err(kept_why) => {
                let why = if why == NOT_OPUS { kept_why } else { why };
                eprintln!("card view: left to Python - session={sid_text}: {why}");
                return to_python(req).await;
            }
        },
    };
    let counted = crate::rate_limit::plan(&req);
    // (a clone: on a hand-over, exactly the keys `enforce` incremented are given back)
    let given_back = counted.clone();
    let (method, uri, headers) = (
        req.method().clone(),
        req.uri().clone(),
        req.headers().clone(),
    );
    drop(req);
    if let Some(limited) = crate::rate_limit::enforce(counted).await {
        return limited;
    }
    let (p, plan_count) = match auth::resolve_counted(&headers).await {
        (Credential::Resolved(p), plan_count) => (p, plan_count),
        (Credential::Refused(res), _) => return res,
        (Credential::Proxy, _) => (unreachable_proxy(), auth::PlanCount::default()),
    };
    let Some((session, owner, card)) = part else {
        return not_found();
    };
    match owned(&p, sid).await {
        Ok(true) => {}
        Ok(false) => return not_found(),
        Err(e) => return python_api::server_error("card_view", e),
    }
    let read = match &card {
        Some(card) => current(&session, &sid_text, &owner, card).await,
        // (`_row`: the older routes' sync first)
        None => match card_kept::sync(&session, &sid_text).await {
            Ok(()) => kept_current(&session, &sid_text, &owner).await,
            Err(e) => Err(e),
        },
    };
    let got = match read {
        Ok(card) => card_out(card, &sid_text).await,
        Err(e) => Err(e),
    };
    match got {
        Ok(body) => respond(StatusCode::OK, &body),
        // the part moved on since it was foreseen: drawing it again is Python's here (no geometry service), and
        // Python counts the request again
        Err(e) if python_now(&e) => {
            eprintln!("card view: left to Python - session={sid_text}: {e} (after counting)");
            auth::give_back(given_back, plan_count).await;
            let mut again = Request::new(axum::body::Body::empty());
            *again.method_mut() = method;
            *again.uri_mut() = uri;
            *again.headers_mut() = headers;
            to_python(again).await
        }
        Err(e) => python_api::server_error("card_view", e),
    }
}

/// Whose card it is, read before counting (reads only): the session with what the ownership check and the card read,
/// none when there is no such session; Err when the part is not Opus's (or its row cannot be read): Python's, whose
/// older routes sync their plan card first; and Python's too when reading the card would write what is not written
/// here (`card_of`).
/// A part no Opus path owns, read before counting, when what its card's sync does is Rust's (card_kept `foresee`, the
/// clock read now and a few seconds on): the session and its owner (no Opus card: `kept_current` reads it after counting).
/// (Added by agent V.)
/// Err with why it is Python's.
async fn kept_part(
    sid: uuid::Uuid,
    sid_text: &str,
) -> Result<(Session, Owner, Option<Card>), String> {
    kept_synced_part(sid, sid_text)
        .await
        .map(|(session, owner, _)| (session, owner, None))
}

/// `kept_part`, with what the older routes' sync was foreseen to do (card_kept `foresee`). (Agent AJ: the card's
/// Proceed on such a part takes it only when the sync writes nothing, `kept_press_part`.)
async fn kept_synced_part(
    sid: uuid::Uuid,
    sid_text: &str,
) -> Result<(Session, Owner, card_kept::Sync), String> {
    if !CARD_READ_HERE {
        return Err("the card is not read here".into());
    }
    let session = session_of(sid)
        .await?
        .ok_or("the session went between two reads")?;
    let owner = owner_of(&session, sid_text).await?;
    if owner.opus != Some(false) {
        return Err("whether Opus owns the part is not read here".into());
    }
    // (the older routes' sync: nothing, or the card taken back - card_kept; putting a plan's card up is Python's)
    let sync = card_kept::foresee(&session, sid_text, KEPT_AHEAD_S).await?;
    if dates_out(sid).await.ok_or("the dates were not read")? {
        return Err("a date the ORM cannot hold".into());
    }
    Ok((session, owner, sync))
}

/// A part no Opus path owns, read before counting for the card's Proceed and its Change (card_press.rs; agent AJ):
/// `kept_part` with the card in front as a kept card (`row_of` runs the older routes' sync first). For the Proceed
/// (`still`) the sync must be foreseen to write nothing, so that the card `_row` leaves in front is the one read now:
/// a card the sync would put up or take back is Python's. Err with why it is Python's.
pub(super) async fn kept_press_part(
    sid: uuid::Uuid,
    sid_text: &str,
    still: bool,
) -> Result<(Session, Owner, Card), String> {
    let (session, owner, sync) = kept_synced_part(sid, sid_text).await?;
    if still && sync != card_kept::Sync::Nothing {
        return Err(card_kept::UNSYNCED.into());
    }
    let front = front(sid_text).await?;
    Ok((
        session,
        owner,
        Card {
            front,
            part: None,
            live: false,
            kept: true,
            older: false,
            opus_after: Default::default(),
        },
    ))
}

/// Why `opus_part` hands over a part no Opus path owns, as card_press.rs compares it (`kept_press_part` then reads it).
pub(super) fn not_opus(why: &str) -> bool {
    why == NOT_OPUS
}

/// Why `opus_part` hands over a part no Opus path owns (`kept_part` then says why it is Python's).
const NOT_OPUS: &str = "a part no Opus path owns";

/// How long after the foresight a kept part's card is read by the GET (counting and the scope read between).
const KEPT_AHEAD_S: f64 = 5.0;

/// Whether a date the ORM cannot hold is on the session or its upload (`get_for_owner` raises: a 500) or on its run
/// (`_run_going` raises inside the card's reads): such a part is Python's. None when it cannot be read. (Agent V.)
async fn dates_out(sid: uuid::Uuid) -> Option<bool> {
    let pool = crate::db::pool()?;
    sqlx::query_scalar(&format!(
        "SELECT ({} OR {} OR {}) OR COALESCE((SELECT {} FROM simulation_jobs \
         WHERE simulation_jobs.id = chat_sessions.job_id), false) FROM chat_sessions WHERE chat_sessions.id = $1",
        super::trace_policy::date_out("chat_sessions.created_at"),
        super::trace_policy::date_out("chat_sessions.updated_at"),
        super::trace_policy::source_dates_out("chat_sessions"),
        super::trace_policy::job_dates_out()
    ))
    .bind(sid)
    .fetch_one(pool)
    .await
    .ok()
}

/// Err with why the request is Python's (`NOT_OPUS` for a part no Opus path owns). The card as `card_of` reads it.
async fn opus_part(
    sid: uuid::Uuid,
    sid_text: &str,
) -> Result<Option<(Session, Owner, Card)>, String> {
    opus_part_with(sid, sid_text, false).await
}

/// `opus_part`; `live`: the card as `card_live` reads it (a record settled and the part drawn after counting).
async fn opus_part_with(
    sid: uuid::Uuid,
    sid_text: &str,
    live: bool,
) -> Result<Option<(Session, Owner, Card)>, String> {
    if !CARD_READ_HERE {
        return Err("the card is not read here".into());
    }
    let Some(session) = session_of(sid).await? else {
        return Ok(None);
    };
    let owner = owner_of(&session, sid_text).await?;
    if owner.opus != Some(true) {
        return Err(NOT_OPUS.into());
    }
    if dates_out(sid).await != Some(false) {
        return Err("a date the ORM cannot hold".into());
    }
    let card = card_reads(&session, sid_text, live).await?;
    Ok(Some((session, owner, card)))
}

/// What reading Opus's card takes beyond its owner, read before counting: the card in front, and the part as
/// `card_part.part_of` reads it (None when reading it would draw the part check again).
pub(super) struct Card {
    front: Value,
    part: Option<Value>,
    /// Read by `card_live`: the record is settled and the part read when the card is (card_stage), not before counting.
    live: bool,
    /// A part no Opus path owns (`kept_part`): the older routes' sync runs when the card is read (card_kept).
    kept: bool,
    /// A waiting plan card from before it held its plan's commands, foreseen taken here (card_commands): the plan's
    /// record is read again before `_row` writes anything.
    older: bool,
    /// `engineer_chat.owns` read again once `_row` settled the plan's record here (the analysis it reads first moved):
    /// what every `_opus(session)` after `_row` answers. None while nothing was settled.
    opus_after: std::sync::Mutex<Option<Option<bool>>>,
}

/// A stored JSON object as Python's `json.loads(store.get_bytes(key))` reads it.
enum Stored {
    /// `ObjectNotFound`
    Missing,
    /// any other failure: the store's, or bytes `json.loads` refuses
    Failed,
    Got(Value),
}

/// Err when only Python reads the bytes (another encoding, nesting past the reader's depth, a key holding half of a
/// surrogate pair).
async fn stored(key: &str) -> Result<Stored, String> {
    match crate::storage::read_object(key).await {
        Err(ReadError::NotFound) => Ok(Stored::Missing),
        Err(ReadError::Storage) => Ok(Stored::Failed),
        Ok(raw) => match stored_json::loads_for_ports(&raw) {
            Some(v) => Ok(Stored::Got(v)),
            None => match crate::validation::py_json::loads(&raw) {
                crate::validation::py_json::Loaded::Invalid { .. } => Ok(Stored::Failed),
                _ => Err(format!("{key}: a record only Python reads")),
            },
        },
    }
}

/// Python's `==` on two documents `json.loads` made (the card's part, a plan record): as `turn_rs::port::equal`, but a
/// NaN inside them equals a NaN - `json.loads` gives every NaN as the one shared `float('nan')`, and a container's
/// `==` takes an object as equal to itself.
pub(super) fn same_json(a: &Value, b: &Value) -> bool {
    let nan = |v: &Value| {
        matches!(
            stored_json::marked(v),
            Some(stored_json::Marked::NonFinite("NaN"))
        )
    };
    if nan(a) && nan(b) {
        return true;
    }
    match (a, b) {
        (Value::Array(x), Value::Array(y)) => {
            x.len() == y.len() && x.iter().zip(y).all(|(v, w)| same_json(v, w))
        }
        (Value::Object(x), Value::Object(y))
            if stored_json::marked(a).is_none() && stored_json::marked(b).is_none() =>
        {
            x.len() == y.len()
                && x.iter()
                    .all(|(k, v)| y.get(k).is_some_and(|w| same_json(v, w)))
        }
        _ => turn_rs::port::equal(a, b),
    }
}

/// `geometry_check.read_opus_stage`: what Opus set for the stage (a non-dict or unreadable record is {}), none on a
/// part no Opus path owns.
async fn opus_stage(sid: &str) -> Result<Option<Value>, String> {
    Ok(
        match stored(&format!("sessions/{sid}/geometry_check/opus_stage.json")).await? {
            Stored::Missing => None,
            Stored::Got(v) if stored_json::dict(&v).is_some() => Some(v),
            Stored::Got(_) | Stored::Failed => Some(json!({})),
        },
    )
}

/// `plan_record.analysis` of a record (a dict).
fn analysis_in(record: &Value) -> String {
    let text = |name: &str| {
        let v = record.get(name).cloned().unwrap_or_default();
        if vocabulary_rs::port::truthy(&v) {
            turn_rs::port::py_str(&v).unwrap_or_default()
        } else {
            String::new()
        }
    };
    let got = text("analysis");
    if matches!(
        got.as_str(),
        "fea" | "external_cfd" | "internal_cfd" | "cfd"
    ) {
        return got;
    }
    match text("flow").as_str() {
        "external" => "external_cfd".into(),
        "internal" => "internal_cfd".into(),
        _ => String::new(),
    }
}

/// Whether `card_part.settle_record` writes the record now: one from before the record kept the analysis, on a part
/// whose analysis can be told (the record's flow, the route Opus set on the messages, or the session's purpose).
fn settles(session: &Session, record: &Value) -> bool {
    if record
        .get("analysis")
        .is_some_and(vocabulary_rs::port::truthy)
    {
        return false;
    }
    // (`EC.route_read` raising is caught there: nothing is settled)
    let Ok(read) = engineer_owner_rs::port::route_read_fields(session.fields.clone()) else {
        return false;
    };
    if !analysis_in(record).is_empty() {
        return true;
    }
    let reading = pair(&read).map(|(_, r)| r).unwrap_or_default();
    let field = |name: &str| {
        reading
            .get(name)
            .and_then(Value::as_str)
            .unwrap_or_default()
    };
    let to = match field("route") {
        "fea" => "fea",
        "flow" => match field("topology") {
            "external" => "external_cfd",
            "internal" => "internal_cfd",
            _ => "",
        },
        _ => "",
    };
    if !to.is_empty() {
        return true;
    }
    let purpose = session.fields["purpose"].as_str().unwrap_or_default();
    matches!(purpose, "structural" | "external_cfd" | "internal_cfd")
}

/// `card_part.part_of`: {"analysis", "unit", "scale_to_m", "stage"} - the part as the card holds it. Err when the
/// stage would be drawn again first (`stage_inputs._stage` calls `geometry_check.restage`, a write).
async fn part_of(session: &Session, sid: &str, opus: &Option<Value>) -> Result<Value, String> {
    let record = opus.clone().unwrap_or_else(|| json!({}));
    let analysis = analysis_in(&record);
    let flow = match analysis.as_str() {
        "external_cfd" => "external",
        "internal_cfd" => "internal",
        _ => "",
    };
    let mut stage = Map::new();
    if opus.is_some() && !flow.is_empty() {
        // `stage_inputs._stage`: the stored check, when drawn for the flow and the record set now (any failure to
        // read it is no stage: `stage_of`)
        let check = match stored(&format!("sessions/{sid}/geometry_check/scout.json")).await? {
            Stored::Got(v) if vocabulary_rs::port::truthy(&v) => Some(v),
            Stored::Got(_) | Stored::Missing => Some(json!({})),
            Stored::Failed => None,
        };
        if let Some(check) = check.filter(|c| stored_json::dict(c).is_some()) {
            let proposal = check.get("proposal").cloned().unwrap_or_default();
            let drawn = if vocabulary_rs::port::truthy(&proposal) {
                stored_json::dict(&proposal).map(|p| p.get("flow").cloned().unwrap_or_default())
            } else {
                Some(Value::Null)
            };
            if let Some(drawn) = drawn {
                let kept = check.get("opus_stage").cloned().unwrap_or_default();
                if drawn != json!(flow) || !same_json(&kept, &record) {
                    return Err(
                        "the part check would be drawn again (geometry_check.restage)".into(),
                    );
                }
                if let Some(p) = stored_json::dict(&proposal) {
                    for k in STAGE {
                        if let Some(v) = p.get(k).filter(|v| !v.is_null()) {
                            stage.insert(k.into(), v.clone());
                        }
                    }
                }
            }
        }
    }
    let unit = match session.interpretation {
        Some(id) => bound_unit(session, id).await,
        None => None,
    };
    let (unit, scale) = unit.unwrap_or((String::new(), Value::Null));
    Ok(json!({"analysis": analysis, "unit": unit, "scale_to_m": scale, "stage": stage}))
}

/// `card_part._STAGE`: of the measured part, what the card's rows and its run are made from.
const STAGE: [&str; 15] = [
    "part",
    "input_kind",
    "flow",
    "openings",
    "seed_point_mm",
    "size_mm",
    "scale_to_m",
    "up_axis",
    "flow_axis",
    "grounded",
    "reference_length_mm",
    "reference_length_typed",
    "air_region",
    "leaks",
    "perforated_answer",
];

/// The records any of these routes reads (the check behind the part's size and the repair hint, the card in front,
/// the reading's marker and wake, the plan; and Opus's turn as the card reads it: the newest message's pointer, its
/// slot, its "nobody typed it" slot): Err for one only Python's `json.loads` reads (Python's, before anything is
/// counted).
pub(super) async fn records_read(sid: &str) -> Result<(), String> {
    for name in [
        "geometry_check/scout.json",
        "engineer/front_card.json",
        "engineer/preread.json",
        "engineer/wake.json",
        "engineer/preread-asked.json",
        "engineer/plan.json",
    ] {
        stored(&format!("sessions/{sid}/{name}")).await?;
    }
    if let Stored::Got(pointer) = stored(&format!("sessions/{sid}/engineer/owed.json")).await? {
        let newest = pointer
            .get("key")
            .and_then(Value::as_str)
            .unwrap_or_default();
        if !newest.is_empty() {
            for name in [
                format!("reply/{newest}.json"),
                format!("extras/unasked-{newest}.json"),
            ] {
                stored(&format!("sessions/{sid}/engineer/{name}")).await?;
            }
        }
    }
    Ok(())
}

/// What reading the card reads before counting: Err when it would write what is not written here - the plan's record
/// settled (`card_part.settle_record`), or the part check drawn again to read the part a card holds (`part_of`).
pub(super) async fn card_of(session: &Session, sid: &str) -> Result<Card, String> {
    card_reads(session, sid, false).await
}

/// `card_of` for this route's own reads (the card, its repair choice, its Save): the plan's record settled and the
/// part check drawn again are taken here too (card_stage), the drawing through the geometry service; Err only when
/// one would draw and no geometry service is configured, or for what `card_of` refuses besides.
pub(super) async fn card_live(session: &Session, sid: &str) -> Result<Card, String> {
    card_reads(session, sid, true).await
}

async fn card_reads(session: &Session, sid: &str, live: bool) -> Result<Card, String> {
    records_read(sid).await?;
    let opus = opus_stage(sid).await?;
    if !live && settles(session, opus.as_ref().unwrap_or(&json!({}))) {
        return Err("the plan's record is settled first (card_part.settle_record)".into());
    }
    let front = front(sid).await?;
    // a waiting plan card from before it held every command of its plan (`"commands": null`): `card_press._row` takes
    // them from the plan's record onto it (`EC.plan_record`, `CF.with_commands`, `CR.hold_form`): taken here on this
    // route's own reads when foreseen exactly (card_commands), else Python's
    let older = card_commands::older(&front)?;
    if older {
        if !live {
            return Err("an older card takes its plan's commands first (card_press._row)".into());
        }
        card_commands::foresee(sid, &front).await?;
    }
    let kind = front.get("kind").and_then(Value::as_str);
    // (a waiting plan card holds the part as it is now; any other card reads it for what it lacks)
    let needed = !front.is_null()
        && (kind != Some("plan") || front.get("state").and_then(Value::as_str) == Some("waiting"));
    if live {
        card_stage::foresee(session, sid, needed).await?;
        return Ok(Card {
            front,
            part: None,
            live: true,
            kept: false,
            older,
            opus_after: Default::default(),
        });
    }
    let part = part_of(session, sid, &opus).await;
    if needed && let Err(e) = &part {
        return Err(e.clone());
    }
    Ok(Card {
        front,
        part: part.ok(),
        live: false,
        kept: false,
        older: false,
        opus_after: Default::default(),
    })
}

impl Card {
    /// The owner as `_opus(session)` reads it after `_row`.
    fn owner_now(&self, owner: &Owner) -> Owner {
        let mut now = owner.clone();
        if let Ok(after) = self.opus_after.lock()
            && let Some(opus) = *after
        {
            now.opus = opus;
        }
        now
    }

    fn part(&self) -> Result<Value, String> {
        self.part
            .clone()
            .ok_or_else(|| "the part was not read before counting".into())
    }

    /// `card_part.part_of` where the card reads it: read before counting, or (`live`) now, drawn where it would be.
    async fn part_now(&self, session: &Session, sid: &str) -> Result<Value, String> {
        if self.live {
            card_stage::part_of(session, sid).await
        } else {
            self.part()
        }
    }
}

/// `card_press._row` on Opus's part: the plan's record settled (on a `card_of` card it needed none), the card in
/// front; an older card takes its plan's commands at its next revision (`CR.hold_form`, card_commands); a waiting plan
/// card whose part moved on under it holds the part as it is now, at its next revision (`card_rule.hold_part`).
async fn row_of(session: &Session, sid: &str, card: &Card) -> Result<Value, String> {
    if card.kept {
        // (a part no Opus path owns: `sync_plan`, then the card in front as it is)
        card_kept::sync(session, sid).await?;
        return front(sid).await;
    }
    // (an older card's plan record, read again before `_row` writes anything: Python's now hands the request over)
    let kept = if card.older {
        Some(card_commands::plan_record(sid).await.map_err(|e| {
            eprintln!("card view: {e} - session={sid}");
            card_commands::UNREAD.to_owned()
        })?)
    } else {
        None
    };
    let settled = card.live && card_stage::settle(session, sid).await?;
    // (the record read again once a settle took its time drawing: `_row` reads it after the settle; Python's now is
    // handed over, what the settle wrote being what Python's own settle writes)
    let kept = match kept {
        Some(_) if settled => Some(card_commands::plan_record(sid).await.map_err(|e| {
            eprintln!("card view: {e} - session={sid}");
            card_commands::UNREAD.to_owned()
        })?),
        kept => kept,
    };
    if settled {
        // (`_row` stays on Opus's path; every `_opus(session)` after it reads the record's analysis again)
        let id = uuid::Uuid::parse_str(sid).map_err(|e| e.to_string())?;
        let again = session_of(id)
            .await?
            .ok_or("the session went between two reads")?;
        let opus = owner_of(&again, sid).await?.opus;
        if let Ok(mut after) = card.opus_after.lock() {
            *after = Some(opus);
        }
    }
    let mut row = front(sid).await?;
    let waiting = row.get("kind").and_then(Value::as_str) == Some("plan")
        && row.get("state").and_then(Value::as_str) == Some("waiting");
    if !waiting {
        return Ok(row);
    }
    // A CARD FROM BEFORE IT HELD EVERY COMMAND OF ITS PLAN: they are taken onto it, once (what was not foreseen, or
    // what Python raises on, is Python's: nothing of this step written yet)
    if card_commands::older(&row).map_err(|_| card_commands::UNREAD.to_owned())? {
        let Some(kept) = kept else {
            return Err(card_commands::UNREAD.into());
        };
        if let Some((s, facts)) = kept {
            let (id, revision, form) = card_commands::held_form(&mut row, s, facts)
                .map_err(|_| card_commands::UNREAD.to_owned())?;
            if card_commands::hold(sid, &id, revision, form).await? {
                row = front(sid).await?;
                if row.is_null() {
                    return Ok(row);
                }
            }
        }
    }
    let part = card.part_now(session, sid).await?;
    if same_json(&part, row.get("part").unwrap_or(&Value::Null)) {
        return Ok(row);
    }
    let id = row.get("id").ok_or("KeyError: 'id'")?;
    let id = turn_rs::port::py_str(id)?;
    let revision = row.get("revision").cloned().unwrap_or_default();
    let revision = if vocabulary_rs::port::truthy(&revision) {
        turn_rs::port::int(&turn_rs::port::py_int(&revision)?)
    } else {
        json!(0)
    };
    if hold_part(sid, &id, revision, part).await? {
        return front(sid).await;
    }
    Ok(row)
}

/// `card_rule.hold_part`: the waiting card holds the part at its next revision, kept and pushed; false when the card
/// is not the one read (or it could not be kept).
async fn hold_part(sid: &str, id: &str, revision: Value, part: Value) -> Result<bool, String> {
    let now = front(sid).await?;
    let held = card_rules_rs::port::hold_part_row(
        (!now.is_null()).then_some(now),
        json!(id),
        revision,
        part,
    )?;
    if held.is_null() {
        return Ok(false);
    }
    Ok(keep_held(sid, held).await)
}

/// The card a `hold_*_row` made, kept (`CR._write`: `json.dumps(row, default=str)`, a failure logged and answered
/// False) and pushed.
async fn keep_held(sid: &str, held: Value) -> bool {
    let body = stored_json::dumps(&stored_json::from_port(held));
    if let Err(e) = crate::storage::put_bytes(
        &key(sid, "front_card.json"),
        body.into_bytes(),
        "application/json",
    )
    .await
    {
        eprintln!("card rule: front_card.json was not kept - session={sid}: {e}");
        return false;
    }
    push_changed(sid).await;
    true
}

pub(super) fn not_found() -> Response {
    respond(
        StatusCode::NOT_FOUND,
        &json!({ "detail": "Session not found" }),
    )
}

/// `SessionRepository.get_for_owner`: the caller's own session (its tenant's scope).
pub(super) async fn owned(p: &auth::Principal, sid: uuid::Uuid) -> Result<bool, String> {
    let pool = crate::db::pool().ok_or("database settings unreadable")?;
    let (where_, arg) = scope("chat_sessions", p);
    sqlx::query(&format!(
        "SELECT chat_sessions.id FROM chat_sessions WHERE chat_sessions.id = $2 AND {where_}"
    ))
    .bind(arg)
    .bind(sid)
    .fetch_optional(pool)
    .await
    .map(|row| row.is_some())
    .map_err(|e| e.to_string())
}

/// The session's row with the columns the card reads, whoever owns it (the caller's scope is read after counting).
/// JSON columns are read as their text and parsed as the driver's `json.loads` parses them.
pub(super) async fn session_of(sid: uuid::Uuid) -> Result<Option<Session>, String> {
    let pool = crate::db::pool().ok_or("database settings unreadable")?;
    let row = sqlx::query(
        "SELECT job_id, purpose, dimensionality, input_kind, messages::text AS messages, \
         intake_gate::text AS intake_gate, intake_patches::text AS intake_patches, geometry_source_id, \
         geometry_interpretation_id, owner_id, organization_id \
         FROM chat_sessions WHERE chat_sessions.id = $1",
    )
    .bind(sid)
    .fetch_optional(pool)
    .await
    .map_err(|e| e.to_string())?;
    let Some(r) = row else { return Ok(None) };
    let col = |e: sqlx::Error| e.to_string();
    let job_id: Option<uuid::Uuid> = r.try_get("job_id").map_err(col)?;
    let source_id: Option<uuid::Uuid> = r.try_get("geometry_source_id").map_err(col)?;
    let text = |name: &str| -> Result<Value, String> {
        Ok(json!(r.try_get::<Option<String>, _>(name).map_err(col)?))
    };
    let doc = |name: &str| -> Result<Value, String> {
        match r.try_get::<Option<String>, _>(name).map_err(col)? {
            None => Ok(Value::Null),
            Some(raw) => stored_json::loads_for_ports(raw.as_bytes())
                .ok_or_else(|| format!("{name}: not JSON as stored")),
        }
    };
    // (the plan's record, whose analysis the ownership check reads first: one only Python's `json.loads` reads - a key
    // holding half of a surrogate pair - is Python's, never taken for no record)
    opus_stage(&sid.hyphenated().to_string()).await?;
    let fields = json!({
        "id": sid.hyphenated().to_string(),
        "job_id": job_id.map(|j| j.hyphenated().to_string()),
        "purpose": text("purpose")?,
        "dimensionality": text("dimensionality")?,
        "input_kind": text("input_kind")?,
        "messages": doc("messages")?,
        "intake_gate": doc("intake_gate")?,
        "intake_patches": doc("intake_patches")?,
        "geometry_source_id": source_id.map(|s| s.hyphenated().to_string()),
        "analysis": analysis_of(&sid.hyphenated().to_string()).await,
    });
    Ok(Some(Session {
        fields,
        source_id,
        job_id,
        interpretation: r.try_get("geometry_interpretation_id").map_err(col)?,
        owner_id: r.try_get("owner_id").map_err(col)?,
        organization_id: r.try_get("organization_id").map_err(col)?,
    }))
}

/// The upload (`engineer_chat.source_fields`) and the stage's stored choice (`shell_check._stored_choice`).
/// Whether the ownership check is read here (engineer-owner-rs follows main #650-#652: the plan record's analysis).
const OWNERS_READ_HERE: bool = true;

/// Whether the card is drawn here (main #650-#652 followed: the plan record's analysis, the part each revision holds,
/// the live rows and `due`, the "missed" and "lacks" facts; a Save of the part's own rows is Python's).
pub(super) const CARD_READ_HERE: bool = true;

/// `plan_record.analysis(plan_record.read(sid))`: what the plan record says the part is meshed for - its "analysis"
/// when it is one of the four, else its older "flow" (external, internal) as the analysis - "" when none is kept or
/// it cannot be read (`geometry_check.read_opus_stage`: any failure, or no dict, is `{}`).
async fn analysis_of(sid: &str) -> String {
    let raw =
        crate::storage::get_bytes(&format!("sessions/{sid}/geometry_check/opus_stage.json")).await;
    let record = raw
        .ok()
        .and_then(|raw| stored_json::loads_for_ports(&raw))
        .filter(|v| stored_json::dict(v).is_some());
    let Some(record) = record else {
        return String::new();
    };
    let text = |name: &str| record.get(name).and_then(Value::as_str).unwrap_or_default();
    let got = text("analysis");
    if matches!(got, "fea" | "external_cfd" | "internal_cfd" | "cfd") {
        return got.to_owned();
    }
    match text("flow") {
        "external" => "external_cfd".into(),
        "internal" => "internal_cfd".into(),
        _ => String::new(),
    }
}

pub(super) async fn owner_of(session: &Session, sid: &str) -> Result<Owner, String> {
    if !OWNERS_READ_HERE {
        return Err(
            "the ownership check is Python's until engineer-owner-rs follows main #650-#652".into(),
        );
    }
    let source = match session.source_id {
        None => None,
        Some(id) => {
            let pool = crate::db::pool().ok_or("database settings unreadable")?;
            let row = sqlx::query(
                "SELECT suffix_hint, original_filename FROM geometry_sources WHERE id = $1",
            )
            .bind(id)
            .fetch_optional(pool)
            .await
            .map_err(|e| e.to_string())?;
            let col = |e: sqlx::Error| e.to_string();
            match row {
                Some(r) => Some(json!({
                    "suffix_hint": r.try_get::<String, _>("suffix_hint").map_err(col)?,
                    "original_filename": r.try_get::<String, _>("original_filename").map_err(col)?,
                })),
                None => None,
            }
        }
    };
    let (choice, settled) = stage_choice(sid).await?;
    let opus = engineer_owner_rs::port::owns_data(
        session.fields.clone(),
        source.clone(),
        json!(choice),
        json!([choice, settled]),
    )
    .ok();
    Ok(Owner {
        source,
        choice,
        settled,
        opus,
    })
}

/// `shell_check._stored_choice`: ("shell" | "mixed", true) as confirmed, else ("solid", a shell picked that could not
/// be made); ("solid", false) when nothing says.
/// Err for a record `json.loads` reads that this side does not hold as Python does (another encoding, nested past the
/// reader's depth, a key holding half of a surrogate pair): the owner is then Python's to read.
async fn stage_choice(sid: &str) -> Result<(String, bool), String> {
    let raw =
        crate::storage::get_bytes(&format!("sessions/{sid}/geometry_check/confirmed.json")).await;
    let Ok(raw) = raw else {
        return Ok(("solid".into(), false));
    };
    let Some(record) = stored_json::loads_for_ports(&raw) else {
        return match crate::validation::py_json::loads(&raw) {
            crate::validation::py_json::Loaded::Invalid { .. } => Ok(("solid".into(), false)),
            _ => Err("confirmed.json: a record only Python reads".into()),
        };
    };
    let empty = Map::new();
    let m = stored_json::dict(&record).unwrap_or(&empty);
    if let Some(got @ ("shell" | "mixed")) = m.get("fea_mesh_as").and_then(Value::as_str) {
        return Ok((got.to_owned(), true));
    }
    let picked = match m
        .get("fea_mesh_as_picked")
        .filter(|v| vocabulary_rs::port::truthy(v))
    {
        Some(v) => match turn_rs::port::py_str(v) {
            Ok(s) => s,
            Err(_) => return Ok(("solid".into(), false)), // (an `except` around the whole read)
        },
        None => String::new(),
    };
    Ok(("solid".into(), picked.starts_with("shell")))
}

/// `artifact_keys.engineer_chat_key`.
fn key(sid: &str, name: &str) -> String {
    format!("sessions/{sid}/engineer/{name}")
}

fn now() -> f64 {
    std::time::SystemTime::now()
        .duration_since(std::time::UNIX_EPOCH)
        .map_or(0.0, |d| d.as_secs_f64())
}

/// `card_press._store_json`: `exists`, then `json.loads` of the object, a dict or none; Err when the store or the JSON
/// fails.
async fn store_json(key: &str) -> Result<Option<Value>, String> {
    if !crate::storage::exists(key).await? {
        return Ok(None);
    }
    let raw = crate::storage::get_bytes(key).await?;
    let got = stored_json::loads_for_ports(&raw).ok_or("JSONDecodeError")?;
    Ok(stored_json::dict(&got).is_some().then_some(got))
}

/// `card_press.part_reading`: where the part's reading stands, none when no reading was begun. Its marker's read and
/// the wake's are caught; drawing the view from a marker it cannot read raises, as in Python (outside every try).
async fn part_reading(sid: &str) -> Result<Value, String> {
    let Ok(m) = store_json(&key(sid, "preread.json")).await else {
        return Ok(Value::Null); // not known now; the page asks again
    };
    let state = card_view_rs::port::reading_state(m.clone())?;
    if state.is_null() {
        return Ok(Value::Null);
    }
    let m = m.unwrap_or(Value::Null);
    let at = now();
    let (mut known, mut woke) = (json!(true), Value::Null);
    // (stopped by the user: no turn is woken)
    let stopped = stored_json::dict(&m)
        .and_then(|d| d.get("stopped"))
        .is_some_and(vocabulary_rs::port::truthy);
    if state != json!("running")
        && !stopped
        && let Ok(Some((k, w))) = woken(sid, &m, at).await
    {
        (known, woke) = (k, w);
    }
    card_view_rs::port::reading_view(m, state, json!(at), Some(known), Some(woke))
}

/// A `(known, key)` pair as a port returns it.
fn pair(v: &Value) -> Option<(Value, Value)> {
    let items = v
        .get("$tuple")
        .and_then(Value::as_array)
        .or_else(|| v.as_array())?;
    match items.as_slice() {
        [a, b] => Some((a.clone(), b.clone())),
        _ => None,
    }
}

/// `card_press._woken`: (known, the key of the turn the reading's end woke).
async fn woken(sid: &str, m: &Value, at: f64) -> Result<Option<(Value, Value)>, String> {
    let since = match stored_json::dict(m)
        .and_then(|m| m.get("since"))
        .filter(|v| vocabulary_rs::port::truthy(v))
    {
        Some(v) => turn_rs::port::number(v)?,
        None => 0.0,
    };
    let wake = store_json(&key(sid, "wake.json"))
        .await?
        .unwrap_or_else(|| json!({}));
    let got = card_view_rs::port::wake_key(wake, json!(since))?;
    if !got.is_null() {
        return Ok(pair(&got));
    }
    let asked = store_json(&key(sid, "preread-asked.json"))
        .await?
        .unwrap_or_else(|| json!({}));
    Ok(pair(&card_view_rs::port::asked_wait(
        asked,
        m.clone(),
        json!(at),
    )?))
}

/// `card_press.repair_hint`: whether the part check suggests repairing first; (false, "") when it cannot be read.
async fn repair_hint(sid: &str) -> Value {
    let no = json!({ "$tuple": [false, ""] });
    let stored =
        match crate::storage::read_object(&format!("sessions/{sid}/geometry_check/scout.json"))
            .await
        {
            Ok(raw) => match stored_json::loads_for_ports(&raw) {
                Some(v) => v,
                None => return no,
            },
            Err(ReadError::NotFound) => json!({}), // (read_check: no check stored is None)
            Err(_) => return no,
        };
    let facts = match stored_json::dict(&stored) {
        Some(m) => m
            .get("facts")
            .filter(|v| vocabulary_rs::port::truthy(v))
            .cloned()
            .unwrap_or_else(|| json!({})),
        None => json!({}),
    };
    let Ok(codes) = fea_check_rs::port::problem_codes(Some(facts)) else {
        return no;
    };
    card_view_rs::port::hint_of(codes).unwrap_or(no)
}

/// `engineer_part.bound_unit`: the unit of the interpretation bound to the session (in the session owner's scope) and
/// its scale to metres, none when it cannot be read.
async fn bound_unit(session: &Session, id: uuid::Uuid) -> Option<(String, Value)> {
    let pool = crate::db::pool()?;
    let (where_, arg) = match session.organization_id {
        Some(org) => ("organization_id = $2::uuid", org.to_string()),
        None => ("owner_id = $2", session.owner_id.clone()),
    };
    let row = sqlx::query(&format!(
        "SELECT unit, basis, scale_to_metres FROM geometry_interpretations WHERE id = $1 AND {where_}"
    ))
    .bind(id)
    .bind(arg)
    .fetch_optional(pool)
    .await;
    let r = row.ok()??;
    let unit: Option<String> = r.try_get("unit").ok();
    let basis: Option<String> = r.try_get("basis").ok();
    let scale: f64 = r.try_get("scale_to_metres").ok()?;
    // (`LengthUnit(row.unit)` and `ResolutionBasis(row.basis)` refuse any other value: the read fails)
    match (unit.as_deref(), basis.as_deref()) {
        (Some(u @ ("m" | "mm" | "cm" | "in")), Some("file_declared" | "user_confirmed")) => {
            Some((u.to_owned(), card_form_edit_rs::port::fv(scale)))
        }
        _ => None,
    }
}

/// `card_press.missing`: the one thing the card still lacks, "" when nothing (or when a fact cannot be read). Err only
/// with `card_stage::UNDRAWN` (a live card whose part would be drawn, with no geometry service: Python's).
async fn missing(
    session: &Session,
    sid: &str,
    row: &Option<Value>,
    owner: &Owner,
    card: &Card,
) -> Result<Value, String> {
    let mut facts = Map::new();
    loop {
        let got = match card_view_rs::port::missing_of(row.clone(), Value::Object(facts.clone())) {
            Ok(got) => got,
            Err(e) => {
                eprintln!("card press: what the card lacks was not read - session={sid}: {e}");
                return Ok(json!(""));
            }
        };
        if let Some(say) = got.get("say") {
            return Ok(say.clone());
        }
        let Some(name) = got.get("read").and_then(Value::as_str).map(str::to_owned) else {
            return Ok(json!(""));
        };
        match fact(&name, session, sid, row, owner, card).await {
            Ok(f) => {
                facts.insert(name, f);
            }
            Err(e) if e == card_stage::UNDRAWN => return Err(e),
            Err(e) => {
                eprintln!("card press: what the card lacks was not read - session={sid}: {e}");
                return Ok(json!(""));
            }
        }
    }
}

/// `card_press._fact`: one fact `missing_of` asks for, read only when it is asked.
async fn fact(
    name: &str,
    session: &Session,
    sid: &str,
    row: &Option<Value>,
    owner: &Owner,
    card: &Card,
) -> Result<Value, String> {
    Ok(match name {
        "opus" => json!(
            owner
                .opus
                .ok_or("whether Opus owns the part was not read")?
        ),
        // `engineer_chat.busy`: the newest message's slot still queued or being answered; unknown is nothing going
        "answering" => json!(busy(sid).await),
        "missed" => card_form_edit_rs::port::fv(missed(sid).await),
        "reading" => part_reading(sid).await?,
        "lacks" => {
            let row = row
                .clone()
                .ok_or("AttributeError: 'NoneType' object has no attribute 'get'")?;
            let kind = row.get("kind").cloned().unwrap_or_default();
            let plan = kind == json!("plan");
            // (a study builds the part as it is set now)
            let part = if !plan && owner.opus == Some(true) {
                card.part_now(session, sid).await?
            } else {
                row.get("part").cloned().unwrap_or_default()
            };
            let form = if plan { row.get("form").cloned() } else { None };
            let got = card_part_rows_rs::port::lacks(form, Some(part))?;
            pair(&got).map(|(say, _)| say).unwrap_or_default()
        }
        "run" => json!(run_going(session.job_id).await?),
        "study" => json!(running_study(sid).await),
        // `unit_clarification.needs_confirmation`
        _ => json!(session.source_id.is_some() && session.interpretation.is_none()),
    })
}

/// `engineer_chat.missed`: when the newest message was sent, if Opus never answered it (its turn failed or was lost);
/// 0 when it was answered, is being answered, or nobody typed it. Any failure reads as 0.
async fn missed(sid: &str) -> f64 {
    let Ok(row) = super::engineer_state::owed(sid).await else {
        return 0.0;
    };
    if !vocabulary_rs::port::truthy(&row) {
        return 0.0;
    }
    if engineer_state_rs::port::going_at(Some(row.clone()), now()).unwrap_or(true) {
        return 0.0;
    }
    let text = |name: &str| turn_rs::port::text_at(&row, name);
    let Ok(status) = text("status") else {
        return 0.0;
    };
    if !matches!(status.as_str(), "queued" | "thinking" | "failed") {
        return 0.0;
    }
    let Ok(k) = text("key") else { return 0.0 };
    // `chat_extras.unasked`: the turn's slot when nobody typed it (a dict), else None
    if !k.is_empty()
        && let Ok(Stored::Got(slot)) = stored(&key(sid, &format!("extras/unasked-{k}.json"))).await
        && stored_json::dict(&slot).is_some()
    {
        return 0.0;
    }
    let since = row.get("since").cloned().unwrap_or_default();
    if !vocabulary_rs::port::truthy(&since) {
        return 0.0;
    }
    turn_rs::port::number(&since).unwrap_or(0.0)
}

/// `engineer_chat.busy`: the newest message's slot still queued or being answered; unknown is nothing going.
async fn busy(sid: &str) -> bool {
    match super::engineer_state::owed(sid).await {
        Ok(owed) => {
            let owed = (!owed.is_null()).then_some(owed);
            engineer_state_rs::port::going_at(owed, now()).unwrap_or(false)
        }
        Err(_) => false,
    }
}

/// `card_press._run_going`: the session's job is still in flight (`job_state.is_active`).
async fn run_going(job: Option<uuid::Uuid>) -> Result<bool, String> {
    let Some(job) = job else { return Ok(false) };
    let pool = crate::db::pool().ok_or("database settings unreadable")?;
    let status: Option<Option<String>> =
        sqlx::query_scalar("SELECT status::text FROM simulation_jobs WHERE id = $1")
            .bind(job)
            .fetch_optional(pool)
            .await
            .map_err(|e| e.to_string())?;
    Ok(matches!(
        status.flatten().as_deref(),
        Some("pending" | "running" | "queued")
    ))
}

/// `study_lead.running_study`: the name (else the id) of the newest study of this part building now, "" when none is
/// or the studies cannot be read.
async fn running_study(sid: &str) -> String {
    let Ok(id) = uuid::Uuid::parse_str(sid) else {
        return String::new();
    };
    let Ok(listed) = super::build_ledger_record::studies::list(id).await else {
        return String::new();
    };
    let studies = listed["studies"].as_array().cloned().unwrap_or_default();
    let Some(going) = studies
        .iter()
        .rev()
        .find(|s| s.get("status") == Some(&json!("running")))
    else {
        return String::new();
    };
    let id = going.get("id").cloned().unwrap_or(Value::Null);
    let name = going
        .get("name")
        .filter(|v| vocabulary_rs::port::truthy(v))
        .unwrap_or(&id);
    turn_rs::port::py_str(name).unwrap_or_default()
}

/// `card_press.current`: the part's live card as `live_card` draws it (not yet through the `LiveCard` model: a 409
/// carries it as it is), null with none. On Opus's part only: the notes left on the session are an older route's.
pub(super) async fn current(
    session: &Session,
    sid: &str,
    owner: &Owner,
    card: &Card,
) -> Result<Value, String> {
    let row = row_of(session, sid, card).await?;
    let row = (!row.is_null()).then_some(row);
    // (`_opus(session)` from here on: the owner read again when `_row` settled the record)
    let owner = &card.owner_now(owner);
    let opus = owner.opus == Some(true);
    let hint = match &row {
        Some(_) => repair_hint(sid).await,
        None => json!({ "$tuple": [false, ""] }),
    };
    let lacks = missing(session, sid, &row, owner, card).await?;
    let mut extra = json!([]);
    let mut live = json!([]);
    let mut due = json!({ "$tuple": ["", ""] });
    if let Some(r) = &row
        && r.get("kind") == Some(&json!("plan"))
    {
        if !opus {
            // (Opus's card holds what it took from the words; notes left on the session are an older route's)
            extra = said_rows(session, sid, r.get("rows").cloned().unwrap_or(Value::Null)).await;
        }
        let rows = if opus {
            live_rows(session, r)?
        } else {
            Vec::new()
        };
        if !rows.is_empty() {
            let form = r.get("form").cloned().ok_or("KeyError: 'form'")?;
            let shown = card_form_edit_rs::port::with_live(form, json!(rows))?;
            due = card_part_rows_rs::port::lacks(Some(shown), r.get("part").cloned())?;
            live = json!(rows);
        }
    }
    // (`note` is `_note`'s on Opus's part, `changeable` is `opus and CR.can_change(row) and not _run_going`)
    let note = json!(if opus { note_of(sid, &row).await? } else { "" });
    let changeable = opus
        && vocabulary_rs::port::truthy(&card_rules_rs::port::can_change(row.clone())?)
        && !run_going(session.job_id).await?;
    Ok(stored_json::from_port(card_view_rs::port::live_card(
        row,
        extra,
        Some(lacks),
        Some(hint),
        Some(live),
        Some(due),
        Some(note),
        Some(json!(changeable)),
    )?))
}

/// The session's `user_notes` column as the driver's `json.loads` reads it (null when none).
pub(in crate::units) async fn user_notes_of(sid: &str) -> Result<Value, String> {
    let pool = crate::db::pool().ok_or("database settings unreadable")?;
    let id = uuid::Uuid::parse_str(sid).map_err(|e| e.to_string())?;
    let raw: Option<Option<String>> =
        sqlx::query_scalar("SELECT user_notes::text FROM chat_sessions WHERE id = $1")
            .bind(id)
            .fetch_optional(pool)
            .await
            .map_err(|e| e.to_string())?;
    match raw.flatten() {
        None => Ok(Value::Null),
        Some(raw) => stored_json::loads_for_ports(raw.as_bytes())
            .ok_or_else(|| "user_notes: not JSON as stored".into()),
    }
}

/// Before counting, for a turn after which the card of a part no Opus path owns is read (`card_press.current`: `_row`'s
/// `sync_plan`, then the card in front): Ok when what the sync does then is Rust's - nothing, the card taken back, or
/// the plan's card put up (card_kept.rs `foresee`, the clock read now and `ahead` seconds on) - every record it reads
/// readable as Python reads it; Err with why it is Python's. Reads only. (Agent V for the kept routes' chat turn,
/// units/message_runs/intake_turn.rs; the put up by agent AB.)
pub(super) async fn kept_foresee(session: &Session, sid: &str, ahead: f64) -> Result<(), String> {
    card_kept::foresee(session, sid, ahead).await.map(|_| ())
}

/// `card_press.current` after a turn on a part no Opus path owns: `sync_plan` (card_kept.rs `sync`: nothing, the card
/// taken back or the plan's card put up, kept and pushed), then the card as `kept_current` reads it. Err with
/// card_kept's `UNSYNCED` when the sync turned Python's since `kept_foresee` (nothing written).
pub(super) async fn kept_synced(
    session: &Session,
    sid: &str,
    owner: &Owner,
) -> Result<Value, String> {
    card_kept::sync(session, sid).await?;
    kept_current(session, sid, owner).await
}

/// `card_press.current` on a part no Opus path owns, read once `sync_plan` has run (or found it writes nothing): the card in front, the repair hint, what it lacks, and on a plan card the user's notes and the part's unit
/// beside its rows (`said_rows`); no live rows, no note, never changeable (those are Opus's). Null with no card.
pub(super) async fn kept_current(
    session: &Session,
    sid: &str,
    owner: &Owner,
) -> Result<Value, String> {
    let row = front(sid).await?;
    let row = (!row.is_null()).then_some(row);
    let hint = match &row {
        Some(_) => repair_hint(sid).await,
        None => json!({ "$tuple": [false, ""] }),
    };
    let card = Card {
        front: row.clone().unwrap_or(Value::Null),
        part: None,
        live: false,
        kept: false,
        older: false,
        opus_after: Default::default(),
    };
    let lacks = missing(session, sid, &row, owner, &card).await?;
    let mut extra = json!([]);
    if let Some(r) = &row
        && r.get("kind") == Some(&json!("plan"))
    {
        extra = said_rows(session, sid, r.get("rows").cloned().unwrap_or(Value::Null)).await;
    }
    Ok(stored_json::from_port(card_view_rs::port::live_card(
        row,
        extra,
        Some(lacks),
        Some(hint),
        Some(json!([])),
        Some(json!({ "$tuple": ["", ""] })),
        Some(json!("")),
        Some(json!(false)),
    )?))
}

/// `card_press.said_rows`: each note the user typed and the part's unit, the rows the card does not have already; what
/// was made before a failure stands (its `except` keeps `out`).
async fn said_rows(session: &Session, sid: &str, rows: Value) -> Value {
    let mut out: Vec<Value> = Vec::new();
    let notes = match user_notes_of(sid).await {
        Ok(n) if vocabulary_rs::port::truthy(&n) => n,
        Ok(_) => json!([]),
        Err(_) => return json!(out),
    };
    let Ok(clean) = user_notes_rs::port::clean(notes) else {
        return json!(out);
    };
    match card_view_rs::port::note_rows(json!(clean), rows.clone()) {
        Ok(Value::Array(got)) => out.extend(got),
        _ => return json!(out),
    }
    let unit = match session.interpretation {
        Some(id) => bound_unit(session, id)
            .await
            .map_or(Value::Null, |(u, _)| json!(u)),
        None => Value::Null,
    };
    if let Ok(Value::Array(got)) = card_view_rs::port::unit_rows(unit, rows) {
        out.extend(got);
    }
    json!(out)
}

/// `card_press._note`: the user stopped Opus on a message sent since this waiting card was made (or saved), "" else.
async fn note_of(sid: &str, row: &Option<Value>) -> Result<&'static str, String> {
    let Some(row) = row
        .as_ref()
        .filter(|r| r.get("state") == Some(&json!("waiting")))
    else {
        return Ok("");
    };
    let at = row.get("at").cloned().unwrap_or_default();
    let at = if vocabulary_rs::port::truthy(&at) {
        turn_rs::port::number(&at)?
    } else {
        0.0
    };
    Ok(if stopped_on(sid).await > at {
        card_view_rs::port::OPUS_STOPPED
    } else {
        ""
    })
}

/// `engineer_chat.stopped_on`: when the newest message was sent, if the user stopped Opus while it was answering it;
/// 0 otherwise, or when nobody typed it. Any failure reads as 0.
async fn stopped_on(sid: &str) -> f64 {
    let Ok(row) = super::engineer_state::owed(sid).await else {
        return 0.0;
    };
    let text = |name: &str| turn_rs::port::text_at(&row, name);
    let Ok(status) = text("status") else {
        return 0.0;
    };
    if status != engineer_state_rs::port::STOPPED {
        return 0.0;
    }
    let Ok(k) = text("key") else { return 0.0 };
    // `chat_extras.unasked`: the turn's slot when nobody typed it (a dict), else None
    if !k.is_empty()
        && let Ok(Stored::Got(slot)) = stored(&key(sid, &format!("extras/unasked-{k}.json"))).await
        && stored_json::dict(&slot).is_some()
    {
        return 0.0;
    }
    let since = row.get("since").cloned().unwrap_or_default();
    if !vocabulary_rs::port::truthy(&since) {
        return 0.0;
    }
    turn_rs::port::number(&since).unwrap_or(0.0)
}

/// `card_press._live_rows` on Opus's part: the part's rows and the flow's defaults beside the plan's own
/// (`card_part.live_rows`), [] on a card with no plan form.
fn live_rows(session: &Session, row: &Value) -> Result<Vec<Value>, String> {
    let form = row.get("form").cloned().unwrap_or_default();
    if row.get("kind") != Some(&json!("plan")) || !vocabulary_rs::port::truthy(&form) {
        return Ok(Vec::new());
    }
    let job = json!(session.job_id.map(|j| j.hyphenated().to_string()));
    card_part_rows_rs::port::live_rows_of(job, Some(form), row.get("part").cloned())
}

/// `chat_card._out`: {card, part_reading}, as `CardOut` dumps them.
async fn card_out(card: Value, sid: &str) -> Result<Value, String> {
    let card = if card.is_null() {
        Value::Null
    } else {
        shaped(&card, LIVE_CARD, "LiveCard")?
    };
    let reading = stored_json::from_port(part_reading(sid).await?);
    let reading = if reading.is_null() {
        Value::Null
    } else {
        shaped(&reading, PART_READING, "PartReading")?
    };
    Ok(json!({ "card": card, "part_reading": reading }))
}

/// `RepairIn` as pydantic takes it without converting anything: {id: 1-64 characters, revision: an int >= 1, choice:
/// "direct" | "repair"} (other fields ignored). None for any other body: Python answers it (its 422 lists every
/// error, the path's with the body's, and pydantic's lax conversions are its own).
fn repair_in(content_type: Option<&str>, bytes: &[u8]) -> Option<(String, i64, String)> {
    if !json_body(content_type) {
        return None;
    }
    let Ok(Value::Object(m)) = serde_json::from_slice::<Value>(bytes) else {
        return None;
    };
    let id = m.get("id")?.as_str()?;
    let revision = m.get("revision")?.as_i64()?;
    let choice = m.get("choice")?.as_str()?;
    let chars = id.chars().count();
    ((1..=64).contains(&chars) && revision >= 1 && matches!(choice, "direct" | "repair"))
        .then(|| (id.to_owned(), revision, choice.to_owned()))
}

/// The steps a card write takes before its own, as the original orders them: the path and the body as FastAPI reads
/// them (any it refuses or converts is Python's: its 422 lists every error), the part's owner (a part no Opus path owns
/// is Python's: its card sync writes first), the rate limit, the caller, the owner-scoped 404. Err with the answer when
/// it ends there.
async fn write_prelude<T>(
    params: HashMap<String, String>,
    req: Request,
    read: impl FnOnce(Option<&str>, &[u8]) -> Option<T>,
    python_writes: impl FnOnce(&T, &Value) -> bool,
) -> Result<(uuid::Uuid, String, T, Session, Owner, Card, Kit), Response> {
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
        return Err(respond(
            StatusCode::PAYLOAD_TOO_LARGE,
            &json!({ "detail": "body too large" }),
        ));
    };
    let content_type = parts
        .headers
        .get("content-type")
        .and_then(|v| v.to_str().ok());
    let asked = read(content_type, &bytes);
    let req = Request::from_parts(parts, axum::body::Body::from(bytes));
    let Some(asked) = asked else {
        return Err(to_python(req).await);
    };
    if auth::left_to_python(req.headers()) {
        return Err(to_python(req).await);
    }
    let sid_text = sid.hyphenated().to_string();
    let part = match opus_part_with(sid, &sid_text, true).await {
        Ok(part) => part,
        // (a part no Opus path owns: its card as the GET reads it, the older routes' sync foreseen)
        Err(why) if why == NOT_OPUS => {
            let kept = match kept_part(sid, &sid_text).await {
                Ok((session, owner, _)) => {
                    front(&sid_text).await.map(|front| (session, owner, front))
                }
                Err(e) => Err(e),
            };
            match kept {
                Ok((session, owner, front)) => Some((
                    session,
                    owner,
                    Card {
                        front,
                        part: None,
                        live: false,
                        kept: true,
                        older: false,
                        opus_after: Default::default(),
                    },
                )),
                Err(why) => {
                    eprintln!("card write: left to Python - session={sid_text}: {why}");
                    return Err(to_python(req).await);
                }
            }
        }
        Err(why) => {
            eprintln!("card write: left to Python - session={sid_text}: {why}");
            return Err(to_python(req).await);
        }
    };
    // (a write whose own path Rust does not take, decided from the card in front)
    if let Some((_, _, card)) = &part
        && python_writes(&asked, &card.front)
    {
        eprintln!("card write: left to Python - session={sid_text}: a Save of the part's own rows");
        return Err(to_python(req).await);
    }
    let counted = crate::rate_limit::plan(&req);
    let given_back = counted.clone();
    let (parts, body) = req.into_parts();
    let bytes = axum::body::to_bytes(body, usize::MAX)
        .await
        .unwrap_or_default();
    let headers = parts.headers.clone();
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
    let kit = Kit {
        given_back,
        plan_count,
        parts,
        bytes,
    };
    match owned(&p, sid).await {
        Ok(true) => Ok((sid, sid_text, asked, session, owner, card, kit)),
        Ok(false) => Err(not_found()),
        Err(e) => Err(python_api::server_error("card_view", e)),
    }
}

/// What a card write keeps to hand its request to Python after counting (the count given back), before it writes.
struct Kit {
    given_back: Option<crate::rate_limit::Plan>,
    plan_count: auth::PlanCount,
    parts: axum::http::request::Parts,
    bytes: axum::body::Bytes,
}

/// The prefix of a write's error when the step before its own write moved on since it was foreseen (the older routes'
/// sync, a draw with no geometry service): Python's, nothing written yet.
const BEFORE_WRITING: &str = "left to Python before writing: ";

/// `row_of` before a write's own: a step that is Python's now is said as such (`BEFORE_WRITING`).
async fn row_before_writing(session: &Session, sid: &str, card: &Card) -> Result<Value, String> {
    row_of(session, sid, card).await.map_err(before_writing)
}

/// A step's error where nothing of the write's own was written yet: `BEFORE_WRITING` when it is Python's now.
fn before_writing(e: String) -> String {
    if python_now(&e) {
        format!("{BEFORE_WRITING}{e}")
    } else {
        e
    }
}

impl Kit {
    /// The write's answer, or its request handed to Python when the step before its write moved on.
    async fn answer(self, sid: &str, got: Result<(StatusCode, Value), String>) -> Response {
        match got {
            Err(e) if e.starts_with(BEFORE_WRITING) => {
                eprintln!("card write: left to Python - session={sid}: {e} (after counting)");
                auth::give_back(self.given_back, self.plan_count).await;
                to_python(Request::from_parts(
                    self.parts,
                    axum::body::Body::from(self.bytes),
                ))
                .await
            }
            got => answered(got),
        }
    }
}

/// A card write's answer: 200 with `CardOut`, or the `HTTPException` whose detail carries the card as it is (written
/// by Starlette's `JSONResponse` with `json.dumps`: allow_nan=False, the text as UTF-8, so a NaN or half of a
/// surrogate pair is a 500 there).
fn answered(got: Result<(StatusCode, Value), String>) -> Response {
    match got {
        Ok((StatusCode::OK, body)) => respond(StatusCode::OK, &body),
        Ok((status, body)) if !stored_json::unsendable(&body, false) => {
            python_api::json_dumps(status, &body)
        }
        Ok(_) => {
            python_api::server_error("card_view", "the refusal's card cannot be written as JSON")
        }
        Err(e) => python_api::server_error("card_view", e),
    }
}

/// `POST /api/v1/chat/card/{session_id}/repair` (chat_card.choose_repair, card_press.choose_repair): the card's repair
/// choice taken at once as its next revision, on the revision the user saw, under the session's row lock; 409 with the
/// reason and the card as it is now when it was not taken.
async fn repair(params: HashMap<String, String>, req: Request) -> Response {
    match write_prelude(params, req, repair_in, |_, _| false).await {
        Ok((sid, sid_text, (card_id, revision, choice), session, _, card, kit)) => {
            let got = chosen(
                sid,
                &sid_text,
                (&card_id, revision, &choice),
                &session,
                &card,
            )
            .await;
            kit.answer(&sid_text, got).await
        }
        Err(res) => res,
    }
}

/// `card_press.choose_repair` after the session was found: the choice under the session's row lock, then the card as
/// it is now (read again, as `current(await held())` reads it).
async fn chosen(
    sid: uuid::Uuid,
    sid_text: &str,
    (card_id, revision, choice): (&str, i64, &str),
    session: &Session,
    card: &Card,
) -> Result<(StatusCode, Value), String> {
    // `_row(session)` first: a waiting plan card holds the part as it is now
    row_before_writing(session, sid_text, card).await?;
    let pool = crate::db::pool().ok_or("database settings unreadable")?;
    let mut tx = pool.begin().await.map_err(|e| e.to_string())?;
    // `msg.under_session_lock`: `SessionRepository.get_for_update`, the step, the commit
    sqlx::query(
        "SELECT chat_sessions.id FROM chat_sessions WHERE chat_sessions.id = $1 FOR UPDATE",
    )
    .bind(sid)
    .fetch_optional(&mut *tx)
    .await
    .map_err(|e| e.to_string())?;
    let (got, row) = set_repair(sid_text, card_id, revision, choice).await?;
    tx.commit().await.map_err(|e| e.to_string())?;
    // (a refusal kept nothing: a card read that is Python's now hands the request over)
    let card = match card_now(sid, sid_text).await {
        Err(e) if got != card_rules_rs::port::OK => return Err(before_writing(e)),
        got => got?,
    };
    if got == card_rules_rs::port::OK {
        return Ok((StatusCode::OK, card_out(card, sid_text).await?));
    }
    let reply = card_view_rs::port::repair_refusal(got, (!row.is_null()).then_some(row))?;
    Ok((
        StatusCode::CONFLICT,
        json!({ "detail": { "message": stored_json::from_port(reply), "card": card } }),
    ))
}

/// `CardRule.front`: the part's card record, as the ports take it (none when there is none or it cannot be read).
pub(in crate::units) async fn front(sid: &str) -> Result<Value, String> {
    let raw = crate::storage::get_bytes(&key(sid, "front_card.json"))
        .await
        .ok()
        .and_then(|raw| stored_json::loads_for_ports(&raw))
        .filter(|v| stored_json::dict(v).is_some());
    let got = card_rules_rs::port::as_front(json!(sid), raw)?;
    if got.is_null() {
        return Ok(got);
    }
    // `card_older.card`: the stored card as today's, whatever version kept it; a card it cannot read is none
    match card_older_rs::port::card(got) {
        Ok(card) => Ok(card.unwrap_or(Value::Null)),
        Err(e) => {
            eprintln!("card rule: the kept card was not read - session={sid}: {e}");
            Ok(Value::Null)
        }
    }
}

/// `CardRule.set_repair` (by the page, no why): (OK | OLD | NONE | BUSY | LOCKED, the card as it stands).
async fn set_repair(
    sid: &str,
    card_id: &str,
    revision: i64,
    choice: &str,
) -> Result<(String, Value), String> {
    let row = front(sid).await?;
    let got = card_rules_rs::port::repair_set(
        (!row.is_null()).then_some(row),
        json!(card_id),
        json!(revision),
        json!(choice),
        Some(json!("")),
        Some(json!("page")),
        json!(now()),
    )?;
    let items = got
        .get("$tuple")
        .and_then(Value::as_array)
        .or_else(|| got.as_array())
        .cloned()
        .unwrap_or_default();
    let [got, row, keep] = items.as_slice() else {
        return Err(format!("repair_set answered {got}"));
    };
    let got = got.as_str().unwrap_or_default().to_owned();
    if !vocabulary_rs::port::truthy(keep) {
        return Ok((got, row.clone()));
    }
    // `_write`: `json.dumps(row, default=str)` kept as the card record
    let body = stored_json::dumps(&stored_json::from_port(row.clone()));
    if let Err(e) = crate::storage::put_bytes(
        &key(sid, "front_card.json"),
        body.into_bytes(),
        "application/json",
    )
    .await
    {
        eprintln!("card rule: front_card.json was not kept - session={sid}: {e}");
        return Ok((card_rules_rs::port::BUSY.to_owned(), front(sid).await?));
    }
    push_changed(sid).await;
    Ok((card_rules_rs::port::OK.to_owned(), row.clone()))
}

/// `CardRule.push_changed`: the page watching this part is told its card changed (`chat_push.publish_event` of
/// `changed_push`, on the conversation's channel). Never fails: the page reads the card with every answer.
pub(super) async fn push_changed(sid: &str) {
    let row = match front(sid).await {
        Ok(row) if !row.is_null() => row,
        Ok(_) => json!({}),
        Err(e) => return eprintln!("card rule: the card's push failed - session={sid}: {e}"),
    };
    let got = card_rules_rs::port::changed_push(row)
        .and_then(|body| chat_push_payloads_rs::port::event_payload(json!("live_card"), body));
    let got = match got {
        Ok(None) => {
            return eprintln!(
                "chat push: a live_card event was not sent (a field the socket does not forward) - session={sid}"
            );
        }
        Ok(Some(got)) => got,
        Err(e) => return eprintln!("card rule: the card's push failed - session={sid}: {e}"),
    };
    let body = stored_json::dumps(&stored_json::from_port(got));
    // `redis.publish_chat`: one message on `chat:{sid}:live` (no key prefix)
    let sent = async {
        let client = crate::redis_client::open_profile(crate::redis_client::SYNC)
            .map_err(|e| e.to_string())?;
        let mut conn = client
            .get_multiplexed_async_connection()
            .await
            .map_err(|e| e.to_string())?;
        redis::cmd("PUBLISH")
            .arg(format!("chat:{sid}:live"))
            .arg(body)
            .query_async::<i64>(&mut conn)
            .await
            .map_err(|e| e.to_string())
    };
    if let Err(e) = sent.await {
        eprintln!("chat push: live_card event not sent - session={sid}: {e}");
    }
}

/// A body FastAPI reads as JSON without question.
fn json_body(content_type: Option<&str>) -> bool {
    content_type
        .and_then(|v| v.split(';').next())
        .is_some_and(|t| t.trim().eq_ignore_ascii_case("application/json"))
}

/// `SaveIn` as pydantic takes it without converting anything: {id: 1-64 characters, revision: an int >= 1, ops: 1-40
/// dicts} (other fields ignored), the ops as `json.loads` reads them (NaN, long ints and half pairs as the ports take
/// them). None for any other body: Python answers it.
fn save_in(content_type: Option<&str>, bytes: &[u8]) -> Option<(String, i64, Value)> {
    if !json_body(content_type) {
        return None;
    }
    let body = stored_json::loads_for_ports(bytes)?;
    let m = body.as_object().filter(|m| !m.contains_key("$object"))?;
    let id = m.get("id")?.as_str()?;
    let revision = m.get("revision")?.as_i64()?;
    let ops = m.get("ops")?.as_array()?;
    let fits = (1..=64).contains(&id.chars().count())
        && revision >= 1
        && (1..=40).contains(&ops.len())
        && ops.iter().all(|op| stored_json::dict(op).is_some());
    fits.then(|| (id.to_owned(), revision, Value::Array(ops.clone())))
}

/// `POST /api/v1/chat/card/{session_id}/save` (chat_card.save_card, card_press.save_card): the user's edits on the
/// card's form, on the card and revision they saw, taken as its next revision under the session's row lock (no chat
/// message, no Opus turn, nothing started). 422 with the rows whose values can't work and the card as it is; 409 with
/// the reason and the card as it is when it was not taken.
async fn save(params: HashMap<String, String>, req: Request) -> Response {
    // a log of Saves `json.loads` reads and Rust does not (a key holding half of a surrogate pair, nesting past
    // py_json's depth: a Save Python took): Python's, so the next Save appends to it rather than starting it afresh
    let canonical = crate::validation::path_uuids(&params, &["session_id"]).ok();
    if let Some(sid) = canonical.as_ref().and_then(|p| p.get("session_id")) {
        let raw = crate::storage::get_bytes(&key(sid, "card_changes.json")).await;
        if raw.is_ok_and(|raw| stored_json::loads_for_ports(&raw).is_none()) {
            return to_python(req).await;
        }
    }
    match write_prelude(params, req, save_in, part_saved).await {
        Ok((sid, sid_text, (card_id, revision, ops), session, owner, card, kit)) => {
            let got = saved(
                sid,
                &sid_text,
                &card_id,
                revision,
                ops,
                (&session, &owner, &card),
            )
            .await;
            kit.answer(&sid_text, got).await
        }
        Err(res) => res,
    }
}

/// Whether a Save keeps rows of the part itself (`card_press._save_part`: the unit through the intake authority, the
/// rest on the plan's record, then Opus asked to plan again): any op on a `part.*` row while the card waits. Those are
/// Python's, decided before counting from the card in front.
fn part_saved(asked: &(String, i64, Value), front: &Value) -> bool {
    let waiting = front.get("state").and_then(Value::as_str) == Some("waiting");
    let parts = asked
        .2
        .as_array()
        .into_iter()
        .flatten()
        .any(|op| card_part_rows_rs::port::is_part(op.clone()).unwrap_or(true));
    waiting && parts
}

/// The card as it is now, read again (`current(await held())`).
async fn card_now(sid: uuid::Uuid, sid_text: &str) -> Result<Value, String> {
    match session_of(sid).await? {
        Some(session) => {
            let owner = owner_of(&session, sid_text).await?;
            if owner.opus == Some(false) {
                // (the older routes' sync, then the card as the GET reads it on such a part)
                card_kept::sync(&session, sid_text).await?;
                return kept_current(&session, sid_text, &owner).await;
            }
            let card = card_live(&session, sid_text).await?;
            current(&session, sid_text, &owner, &card).await
        }
        None => Ok(Value::Null),
    }
}

/// `card_press.save_card` after the session was found.
async fn saved(
    sid: uuid::Uuid,
    sid_text: &str,
    card_id: &str,
    revision: i64,
    ops: Value,
    (session, owner, card): (&Session, &Owner, &Card),
) -> Result<(StatusCode, Value), String> {
    // (every refusal keeps nothing of the Save - `_row` may have held the part or an older card's commands, as Python's
    // own `_row` would on taking the request over - so a card read that is Python's now hands the request over)
    let refused = |why: Value, rows: Option<Value>| async move {
        let card = card_now(sid, sid_text).await.map_err(before_writing)?;
        Ok::<_, String>(match rows {
            Some(rows) if vocabulary_rs::port::truthy(&rows) => (
                StatusCode::UNPROCESSABLE_ENTITY,
                json!({ "detail": { "message": why, "rows": stored_json::from_port(rows), "card": card } }),
            ),
            _ => (
                StatusCode::CONFLICT,
                json!({ "detail": { "message": stored_json::from_port(why), "card": card } }),
            ),
        })
    };
    // `_row(session)`: a waiting plan card holds the part as it is now
    let row = row_before_writing(session, sid_text, card).await?;
    // (`_opus(session)` after `_row`: read again when it settled the record)
    let owner = &card.owner_now(owner);
    if !row.is_null()
        && vocabulary_rs::port::truthy(&card_view_rs::port::_is(
            Some(row.clone()),
            json!(card_id),
            json!(revision),
        )?)
    {
        let kind = row.get("kind").and_then(Value::as_str);
        if matches!(kind, Some("plan" | "change")) && run_going(session.job_id).await? {
            return refused(json!(card_view_rs::port::RUN_GOING), None).await;
        }
        if owner.opus == Some(true) && busy(sid_text).await {
            // (the turn going now ends by putting its plan on the card: it would go over the Save)
            return refused(json!(card_view_rs::port::SAVE_WHILE_OPUS), None).await;
        }
    }
    // (`_live_rows`: on Opus's plan card only)
    let live = if row.is_null() || owner.opus != Some(true) {
        Vec::new()
    } else {
        live_rows(session, &row)?
    };
    // (a new unit reads every length again: nothing is held against the old one)
    let unit = ops.as_array().into_iter().flatten().any(|op| {
        stored_json::dict(op)
            .is_some_and(|m| m.get("key") == Some(&json!(card_part_rows_rs::port::UNIT)))
    });
    let size = if unit {
        json!({})
    } else {
        let stage = turn_rs::port::at_or(&turn_rs::port::at_or(&row, "part")?, "stage")?;
        let stage = if vocabulary_rs::port::truthy(&stage) {
            stage
        } else {
            json!({})
        };
        part_size(sid_text, stage).await?
    };
    // (a Save of the part's own rows went to Python before counting: no part is kept here, none held)
    let pool = crate::db::pool().ok_or("database settings unreadable")?;
    let mut tx = pool.begin().await.map_err(|e| e.to_string())?;
    // `msg.under_session_lock`: `SessionRepository.get_for_update`, the step, the commit
    sqlx::query(
        "SELECT chat_sessions.id FROM chat_sessions WHERE chat_sessions.id = $1 FOR UPDATE",
    )
    .bind(sid)
    .fetch_optional(&mut *tx)
    .await
    .map_err(|e| e.to_string())?;
    let (got, why) = form_save(sid_text, card_id, revision, ops, live, size).await?;
    tx.commit().await.map_err(|e| e.to_string())?;
    if got == card_rules_rs::port::OK {
        let card = card_now(sid, sid_text).await?;
        return Ok((StatusCode::OK, card_out(card, sid_text).await?));
    }
    if why.is_array() {
        return refused(json!(card_view_rs::port::SAVE_ROWS), Some(why)).await;
    }
    refused(card_view_rs::port::save_refusal(got, Some(why))?, None).await
}

/// `card_part.part_size`: the part's own size, for the values it cannot have; the part check read only when the stage
/// has no size, and any failure to read it is {}.
async fn part_size(sid: &str, stage: Value) -> Result<Value, String> {
    let check = match card_part_rows_rs::port::_size(stage.clone()) {
        Err(_) => return Ok(json!({})),
        Ok(Some(_)) => Value::Null,
        Ok(None) => match stored(&format!("sessions/{sid}/geometry_check/scout.json")).await? {
            Stored::Missing => Value::Null,
            Stored::Failed => return Ok(json!({})),
            Stored::Got(v) => v,
        },
    };
    card_part_rows_rs::port::part_size_of(stage, check)
}

/// `card_form.save` (the caller holds the session's row lock): the Save checked and taken as the card's next revision
/// (card-form-save-rs `save_step`), the log of Saves then the card kept, the page told. (OK | OLD | NONE | BUSY |
/// "refused", the plain reason: a string, or the rows' list).
async fn form_save(
    sid: &str,
    card_id: &str,
    revision: i64,
    ops: Value,
    live: Vec<Value>,
    size: Value,
) -> Result<(String, Value), String> {
    let row = front(sid).await?;
    // `CR._read(sid, LOG)`: the stored record when it is a dict (one Rust cannot read went to Python before counting)
    let kept = crate::storage::get_bytes(&key(sid, "card_changes.json"))
        .await
        .ok()
        .and_then(|raw| stored_json::loads_for_ports(&raw))
        .filter(|v| stored_json::dict(v).is_some());
    let change_id = uuid::Uuid::new_v4().simple().to_string()[..12].to_owned();
    let got = card_form_save_rs::port::save_step(
        (!row.is_null()).then_some(row),
        json!(card_id),
        json!(revision),
        ops,
        kept,
        json!(now()),
        json!(change_id),
        Some(json!(live)),
        Some(size),
        None,
    )?;
    let said = got
        .get("got")
        .and_then(Value::as_str)
        .unwrap_or_default()
        .to_owned();
    if said != card_rules_rs::port::OK {
        return Ok((said, got.get("why").cloned().unwrap_or(Value::Null)));
    }
    let busy = (card_rules_rs::port::BUSY.to_owned(), json!(""));
    for (name, record) in [
        ("card_changes.json", &got["log"]),
        ("front_card.json", &got["new"]),
    ] {
        // `CR._write`: `json.dumps(row, default=str)`, a failure logged and answered BUSY
        let body = stored_json::dumps(&stored_json::from_port(record.clone()));
        if let Err(e) =
            crate::storage::put_bytes(&key(sid, name), body.into_bytes(), "application/json").await
        {
            eprintln!("card rule: {name} was not kept - session={sid}: {e}");
            return Ok(busy);
        }
    }
    push_changed(sid).await;
    Ok((said, json!("")))
}
