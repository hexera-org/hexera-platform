//! `POST /api/v1/geometry/{session_id}/check/confirm` (api/v1/geometry.confirm_check): what the user confirmed on the
//! part check, recorded. Rust serves the SILENT confirm, on a part Opus owns (engineer_chat.owns, read as card_view
//! reads it): the stored copy (`confirmed.json`), the session's input kind and patches and, when the unit box corrected
//! it, the unit (a user-confirmed interpretation bound to the session, a live run proposal withdrawn), all in one
//! transaction whose failure takes the stored copy back. Nothing joins the conversation and no turn runs. On Opus's
//! part whose stage is neither FEA nor thermal (a flow part, or one whose purpose is still open) the plan record holds
//! what the part is meshed for and its openings: the confirm then records the unit the box corrected, alone, and
//! answers.
//!
//! An upload whose converter fixed the unit (an ECXML model: `intake_formats.unit_fixing_format`, intake-formats-rs
//! `unit_fixing_data`) has that unit bound first, in a transaction committed before anything else is read
//! (`gh.ensure_fixed_unit`: the owner's file-declared interpretation found or recorded, bound, and a live run proposal
//! withdrawn when another unit was bound); a unit on the box that is not the fixed one is then the 409 `UNIT_FIXED`.
//! An FEA part that is a surface file, or whose surface reading is still to come, is settled a shell by what it is
//! (confirm_shell.rs: the surface's line, surface-lines-rs; its elements as the team's standard starts them,
//! shell-elements-rs; the model's per-part mix). A check not named yet is shown as `served_for_opus` draws it again
//! for Opus's part: by the geometry service (`served_proposal`, Python's own `_proposal`), else the request is
//! Python's. (Agent AE, 2026-12-25.)
//!
//! Python's blameless 500 is answered here where the handler raises uncaught: a recorded unit whose scale is not its
//! unit's (`GeometryInterpretationRef.from_domain`, nothing written), and an `AttributeError` a ported piece of the
//! handler's own (`raising`) or a `.get` on a stored record (`get`) raises - after the writes Python made before it
//! (the fixed unit's binding; the mid-surface's stop once an FEA part was settled solid: `settle` makes it).
//!
//! Every decision is a port (confirm-scale-rs, confirmation-openings/-holds/-records/-words-rs, fea-check-rs,
//! engineer-owner-rs, geometry-units-rs, approval-rs, intake-formats-rs, surface-lines-rs, shell-elements-rs,
//! shell-thickness-rs, model-spec-view-rs); this file reads and writes.
//!
//! Python's, decided from reads before anything is written: a part no Opus path owns (the older route runs a chat
//! turn, starts the shell check and asks the unit in the chat), a body validation.rs leaves to pydantic (`ConfirmIn`
//! with its nested models and field validators is judged there as pydantic-core 2.33.2 lax mode judges it - the 422
//! with every error, or the values it converts - bar a non-JSON content type, a lone surrogate, NaN/Infinity, an int
//! past 64 bits or a float that is not finite where a value is kept, a margin that is no finite number, a refusal
//! echoing a dict keyed `$`), a check not named yet with no geometry service (or none answering), a form re-read in
//! the unit that pydantic would convert or refuse, a form carrying the user's edits on the part with no geometry
//! service configured (`stage_inputs.user_openings` draws the stage again: `geometry_check.restage`; with one, Opus's
//! flow part's edits are kept through it, the service's `user_openings`, after the unit is recorded - agent II), and
//! any other read or port that raises, or that a `*_data` port over the request's dicts stands for (Python answers the
//! same request whole). The hand-overs made after the request was counted give the count back; one made after the
//! fixed unit's binding leaves Python's run to find that unit bound already, so its own `ensure_fixed_unit` writes
//! nothing more (the state its own commit would have left at that point).

use std::collections::HashMap;

use axum::extract::Request;
use axum::http::{HeaderMap, Method, StatusCode, Uri};
use axum::response::Response;
use serde_json::{Map, Value, json};
use sqlx::Row;

use super::super::card_view::{self, Owner, Session};
use super::super::projects::{scope, to_python, unreachable_proxy};
use crate::auth::{self, Credential};
use crate::python_api;
use crate::storage::{self, ReadError};
use crate::stored_json;
use crate::validation::Checked;

/// The form as `ConfirmIn.model_dump()` gives it: every field, in the model's order.
type Form = Map<String, Value>;

/// Where the glue stops before the end: an answer, the request is Python's (nothing written yet but what Python's own
/// run finds already written: `ensure_fixed_unit`'s binding), or Python's handler raises here.
enum Stop {
    Answer(Response),
    Python(String),
    /// An `AttributeError` the handler does not catch (a stored record of a shape Python reads with `.get`): Python's
    /// blameless 500, answered here after the same writes Python made before it (the fixed unit's binding; the
    /// mid-surface's stop once an FEA part was settled solid - `settle` makes that one).
    Raised(String),
}

type R<T> = Result<T, Stop>;

/// A port's answer; any error is left to Python (the ports over dicts, `*_data`, stand for functions the handler calls
/// on its models: where those raise is not proven the same).
fn python<T>(got: Result<T, String>) -> R<T> {
    got.map_err(Stop::Python)
}

/// The answer of a port of the very function the handler calls, uncaught: its error is Python's own exception (the gate
/// compares them). An `AttributeError` is raised there (`Raised`); any other is left to Python.
fn raising<T>(got: Result<T, String>) -> R<T> {
    got.map_err(|e| {
        if e.starts_with("AttributeError: ") {
            Stop::Raised(e)
        } else {
            Stop::Python(e)
        }
    })
}

/// `type(v).__name__` of a value as the store holds it.
fn type_name(v: &Value) -> &'static str {
    match stored_json::marked(v) {
        Some(stored_json::Marked::NonFinite(_)) => "float",
        Some(stored_json::Marked::Int(_)) => "int",
        Some(stored_json::Marked::HalfPair) => "str",
        None => match v {
            Value::Null => "NoneType",
            Value::Bool(_) => "bool",
            Value::Number(n) if n.is_f64() => "float",
            Value::Number(_) => "int",
            Value::String(_) => "str",
            Value::Array(_) => "list",
            Value::Object(_) => "dict",
        },
    }
}

/// An `HTTPException` (Starlette's `JSONResponse`: `json.dumps` floats).
fn refusal(status: StatusCode, text: &str) -> Response {
    python_api::json_dumps(status, &json!({ "detail": text }))
}

const DISPATCHED: &str = "This session has already been dispatched";
const REPAIR_BYPASS_NOT_ALLOWED: &str = "Your organisation does not allow repairs to be accepted without review. Its \
owner can allow it in the settings, or leave \"auto-accept repairs\" off.";
const UNIT_FIRST: &str = "The file's unit is not settled yet: tell Hexera in the chat whether it is millimetres, \
centimetres, metres or inches. The sizes cannot be confirmed in a unit nobody has named.";
/// `unit_change.WITHDRAWN_REASON`.
const WITHDRAWN_REASON: &str = "the file's unit changed after the run was proposed";
/// `contracts/geometry_fields.UP_AXES`.
const UP_AXES: [&str; 6] = ["+z", "-z", "+y", "-y", "+x", "-x"];
const OCTETS: &str = "application/octet-stream";

// ------------------------------------------------------------------------------------------------ the form

/// A value holding a dict keyed `$...` (a marker for a value serde does not hold, or the user's own dict that reads
/// like one): Python's.
fn marked(v: &Value) -> bool {
    match v {
        Value::Object(m) => m.keys().any(|k| k.starts_with('$')) || m.values().any(marked),
        Value::Array(items) => items.iter().any(marked),
        _ => false,
    }
}

// ------------------------------------------------------------------------------------------------ small readings

fn truthy(v: &Value) -> bool {
    vocabulary_rs::port::truthy(v)
}

fn now() -> f64 {
    std::time::SystemTime::now()
        .duration_since(std::time::UNIX_EPOCH)
        .map_or(0.0, |d| d.as_secs_f64())
}

/// `geometry_check.check_object_key`.
fn key(sid: &str, name: &str) -> String {
    format!("sessions/{sid}/geometry_check/{name}")
}

/// A port's tuple's items.
fn items(v: &Value) -> Vec<Value> {
    v.get("$tuple")
        .and_then(Value::as_array)
        .or_else(|| v.as_array())
        .cloned()
        .unwrap_or_default()
}

/// `x or y`.
fn or(x: Value, y: Value) -> Value {
    if truthy(&x) { x } else { y }
}

/// A value as an optional argument: `None` for null.
fn given(v: &Value) -> Option<Value> {
    (!v.is_null()).then(|| v.clone())
}

/// `d.get(name)` of a value Python holds as a dict; the `AttributeError` Python raises when it is none (callers call
/// it only where Python's handler reads it, uncaught).
fn get(d: &Value, name: &str) -> R<Value> {
    match stored_json::dict(d) {
        Some(m) => Ok(m.get(name).cloned().unwrap_or(Value::Null)),
        None => Err(Stop::Raised(format!(
            "AttributeError: '{}' object has no attribute 'get' (reading {name:?})",
            type_name(d)
        ))),
    }
}

/// Python `str.strip()`.
fn py_strip(s: &str) -> &str {
    s.trim_matches(|c: char| c.is_whitespace() || ('\u{1c}'..='\u{1f}').contains(&c))
}

/// `json.loads` of a stored object; None when there is none. Python's when the store or the JSON fails (it raises).
async fn stored(object_key: &str) -> R<Option<Value>> {
    match storage::read_object(object_key).await {
        Ok(raw) => match stored_json::loads_for_ports(&raw) {
            Some(v) => Ok(Some(v)),
            None => Err(Stop::Python(format!(
                "{object_key} is not JSON as Python reads it"
            ))),
        },
        Err(ReadError::NotFound) => Ok(None),
        Err(e) => Err(Stop::Python(format!("{object_key}: {}", e.class()))),
    }
}

/// `_read_json(check_object_key(sid, "scout.json")) or {}`.
async fn scout(sid: &str) -> R<Value> {
    Ok(or(
        stored(&key(sid, "scout.json"))
            .await?
            .unwrap_or(Value::Null),
        json!({}),
    ))
}

/// `(_read_json(check_object_key(sid, "scout.json")) or {}).get("facts") or {}`.
async fn scout_facts(sid: &str) -> R<Value> {
    Ok(or(get(&scout(sid).await?, "facts")?, json!({})))
}

// ------------------------------------------------------------------------------------------------ the route

/// The request as it came, to hand to Python after it was counted.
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

pub async fn handle(route: &str, params: HashMap<String, String>, req: Request) -> Response {
    // run to the end even when the client goes away (Python's handler is not cancelled by a disconnect): the stored
    // copy and the transaction are written together, or the copy is taken back
    let route = route.to_owned();
    match tokio::spawn(async move { served(&route, params, req).await }).await {
        Ok(res) => res,
        Err(e) => python_api::server_error("confirm_check", e),
    }
}

/// The route as validation.rs names its signature.
const ROUTE: &str = "POST /api/v1/geometry/{session_id}/check/confirm";

async fn served(_route: &str, params: HashMap<String, String>, req: Request) -> Response {
    // the path's `uuid.UUID` and the `ConfirmIn` body as FastAPI judges them, before the handler runs
    let Some(spec) = crate::validation::spec(ROUTE) else {
        return to_python(req).await;
    };
    let (req, checked) = match crate::validation::check_request(req, spec, &params).await {
        Ok(got) => got,
        Err(too_large) => return too_large,
    };
    if auth::left_to_python(req.headers()) {
        return to_python(req).await;
    }
    let values = match checked {
        Checked::Valid(values) => values,
        // (an input dict keyed `$...` would be rendered as one of the bindings' markers)
        Checked::Refused(refusal) if !refusal.items.iter().any(marked) => {
            return crate::validation::refused_behind_owner(req, refusal).await;
        }
        other => {
            let why = match other {
                Checked::Python => "a body only pydantic reads",
                _ => "a refusal echoing a dict keyed $",
            };
            eprintln!(
                "geometry confirm: left to Python - session={}: {why}",
                params.get("session_id").map_or("", String::as_str)
            );
            return to_python(req).await;
        }
    };
    let Some(sid) = values.uuid("session_id") else {
        return to_python(req).await;
    };
    let sid_text = sid.hyphenated().to_string();
    let form = values.body_dumped().filter(|f| !f.values().any(marked));
    let Some(form) = form else {
        eprintln!(
            "geometry confirm: left to Python - session={sid_text}: a form value serde does not hold"
        );
        return to_python(req).await;
    };
    // (an edit on the part is kept by `stage_inputs.user_openings`, which draws the stage again -
    // `geometry_check.restage`: through the geometry service, else a form that carries one is Python's)
    if form["opening_edits"]
        .as_array()
        .is_some_and(|e| !e.is_empty())
        && !crate::geometry::configured()
    {
        eprintln!(
            "geometry confirm: left to Python - session={sid_text}: edits on the part with no geometry service"
        );
        return to_python(req).await;
    }
    let (parts, body) = req.into_parts();
    let Ok(bytes) = axum::body::to_bytes(body, 16 * 1024 * 1024).await else {
        return python_api::json(
            StatusCode::PAYLOAD_TOO_LARGE,
            &json!({ "detail": "body too large" }),
        );
    };
    let asked = Asked {
        method: parts.method.clone(),
        uri: parts.uri.clone(),
        headers: parts.headers.clone(),
        bytes: bytes.clone(),
    };
    let req = Request::from_parts(parts, axum::body::Body::from(bytes));
    let part = match opus_part(sid, &sid_text).await {
        Ok(part) => part,
        Err(why) => {
            eprintln!("geometry confirm: left to Python - session={sid_text}: {why}");
            return to_python(req).await;
        }
    };
    let counted = crate::rate_limit::plan(&req);
    // (a clone: on a hand-over, exactly the keys `enforce` incremented are given back)
    let given_back = counted.clone();
    let headers = req.headers().clone();
    drop(req);
    if let Some(limited) = crate::rate_limit::enforce(counted).await {
        return limited;
    }
    let (p, plan_count) = match auth::resolve_counted(&headers).await {
        (Credential::Resolved(p), plan_count) => (p, plan_count),
        (Credential::Refused(res), _) => return res,
        (Credential::Proxy, _) => (unreachable_proxy(), auth::PlanCount::default()),
    };
    let Some((session, owner)) = part else {
        return card_view::not_found();
    };
    match card_view::owned(&p, sid).await {
        Ok(true) => {}
        Ok(false) => return card_view::not_found(),
        Err(e) => return python_api::server_error("confirm_check", e),
    }
    match confirm(&p, sid, &sid_text, form, &session, &owner).await {
        Ok(res) | Err(Stop::Answer(res)) => res,
        // (Python's middleware counted it as this side did: nothing is given back)
        Err(Stop::Raised(why)) => python_api::server_error("confirm_check", why),
        Err(Stop::Python(why)) => {
            // Python answers the same request whole: its middleware counts it, so the count made here is given back
            eprintln!("geometry confirm: left to Python - session={sid_text}: {why}");
            auth::give_back(given_back, plan_count).await;
            to_python(asked.request()).await
        }
    }
}

/// Whether the confirm is served here (it follows main #650-#652: no `set_flow` override, the early answer on Opus's
/// flow part, main's UNIT_FIRST).
const CONFIRM_READ_HERE: bool = true;

/// The part, read before counting: none when there is no such session; Err when the request is Python's - the part is
/// not Opus's, or a column holds a shape this glue does not read as Python does.
async fn opus_part(sid: uuid::Uuid, sid_text: &str) -> Result<Option<(Session, Owner)>, String> {
    if !CONFIRM_READ_HERE {
        return Err("the confirm is not served here".into());
    }
    let Some(session) = card_view::session_of(sid).await? else {
        return Ok(None);
    };
    let owner = card_view::owner_of(&session, sid_text).await?;
    if owner.opus != Some(true) {
        return Err("a part no Opus path owns".into());
    }
    let messages = &session.fields["messages"];
    let gate = &session.fields["intake_gate"];
    if (truthy(messages) && !messages.is_array())
        || (truthy(gate) && stored_json::dict(gate).is_none())
    {
        return Err("a column shape read only by Python".into());
    }
    Ok(Some((session, owner)))
}

/// What the confirmation records, settled before anything is written.
struct Ready {
    form: Form,
    message: Value,
    patches: Value,
    scale: f64,
    corrected: Option<String>,
}

/// The steps after the session was found, in the original's order.
async fn confirm(
    p: &auth::Principal,
    sid: uuid::Uuid,
    sid_text: &str,
    mut form: Form,
    session: &Session,
    owner: &Owner,
) -> R<Response> {
    if session.job_id.is_some() {
        return Err(Stop::Answer(refusal(StatusCode::CONFLICT, DISPATCHED)));
    }
    // THE REVIEW BYPASS IS THE ORGANISATION'S TO ALLOW
    let bypass = form["repair_auto_accept"] == json!(true);
    if bypass && form["repair_goal"] != json!("off") && !bypass_allowed(p).await {
        return Err(Stop::Answer(refusal(
            StatusCode::FORBIDDEN,
            REPAIR_BYPASS_NOT_ALLOWED,
        )));
    }
    if form["repair_goal"] == json!("off") && bypass {
        form["repair_auto_accept"] = json!(false);
    }
    if form["flow"] == json!("external") && truthy(&form["openings"]) {
        form["openings"] = json!([]);
    }
    let openings = form["openings"].clone();
    let named = python(confirmation_openings_rs::port::distinct_opening_names_data(
        openings.clone(),
    ))?;
    let renamed = python(
        confirmation_openings_rs::port::renamed_openings_sentence_data(openings, json!(named)),
    )?;
    form["openings"] = json!(named);
    // A UNIT THE CONVERTER FIXED (an ECXML model's millimetre geometry): bound to the session as the file's when
    // another or none is (`gh.ensure_fixed_unit`, committed here, before the rest is read)
    let fixing = unit_fixing(p, session).await;
    let read = match &fixing {
        Some((unit, reason)) => ensure_fixed_unit(p, sid, session, unit, reason).await,
        None => interpretation(p, session).await,
    };
    let interpretation = match read {
        Ok(got) => got,
        // `GeometryInterpretationRef.from_domain` refuses a recorded scale that is not its unit's: the handler raises
        // here, with nothing written (the fixed unit's transaction is not committed) - Python's blameless 500
        Err(e) if e.starts_with("scale ") && e.contains(" does not match ") => {
            return Ok(python_api::server_error("confirm_check", e));
        }
        Err(e) => return Err(Stop::Python(e)),
    };
    if let Some((unit, reason)) = &fixing
        && truthy(&form["unit"])
        && form["unit"] != json!(unit)
    {
        let said =
            format!("This file's unit is fixed at {unit}: {reason}. The sizes are already right.");
        return Err(Stop::Answer(refusal(StatusCode::CONFLICT, &said)));
    }
    form["unit_fixed"] = json!(fixing.is_some());
    form["unit_fixed_reason"] = json!(fixing.as_ref().map_or("", |(_, reason)| reason.as_str()));
    let edits = (form["opening_edits"].clone(), form["scale_to_m"].clone());
    let (ready, cancel) =
        match settle(p, sid_text, form, interpretation, renamed, session, owner).await? {
            Settled::Flow(unit) => return flow_unit(p, sid, unit, edits).await,
            Settled::Record(ready, cancel) => (*ready, cancel),
        };
    // nothing is written before here: the mid-surface stops when an FEA part was settled solid
    if cancel {
        cancel_quietly(sid_text).await;
    }
    let ready = match ready {
        Ok(ready) => ready,
        Err(res) => return Ok(res),
    };
    write(p, sid, sid_text, ready, session).await
}

/// What the steps after the unit's read settled, nothing written yet.
enum Settled {
    /// The confirmation to record, or the answer that ends it after the mid-surface stopped; whether it stops.
    Record(Box<Result<Ready, Response>>, bool),
    /// Opus's flow part: the unit the box corrected, to record alone (None: nothing to record).
    Flow(Option<String>),
}

/// Steps 9-20: the stored check, the hold, the stage's fields, the unit, the form re-read in it, the words and the
/// patches - read and decided, nothing written.
async fn settle(
    p: &auth::Principal,
    sid: &str,
    mut form: Form,
    interpretation: Option<Value>,
    renamed: Value,
    session: &Session,
    owner: &Owner,
) -> R<Settled> {
    let messages = session.fields["messages"].clone();
    let mut check = scout(sid).await?;
    let opus = json!(opus_stage(session, owner));
    let stage = raising(fea_check_rs::port::stage_route(
        Some(check.clone()),
        messages.clone(),
        Some(opus.clone()),
    ))?;
    let fea_words = json!(stage == json!("fea"));
    let held_now = |check: &Value| {
        raising(confirmation_holds_rs::port::preview_hold(
            Some(check.clone()),
            json!(now()),
            Some(fea_words.clone()),
        ))
    };
    for _ in 0..5 {
        if held_now(&check)?.is_empty() {
            break;
        }
        tokio::time::sleep(std::time::Duration::from_secs(2)).await;
        check = scout(sid).await?;
    }
    let held = held_now(&check)?;
    if !held.is_empty() {
        return Err(Stop::Answer(refusal(StatusCode::CONFLICT, &held)));
    }
    let fea = raising(fea_check_rs::port::stage_route(
        Some(check.clone()),
        messages,
        Some(opus),
    ))? == json!("fea");
    let check_mode = if get(&check, "check_mode")? == json!("thermal") {
        "thermal"
    } else if fea {
        "fea"
    } else {
        ""
    };
    form["check_mode"] = json!(check_mode);
    if check_mode.is_empty() {
        return flow_part(&form, interpretation.as_ref());
    }
    let mut cancel = false;
    let tail: R<Settled> = async {
        if check_mode == "fea" {
            let facts = or(get(&check, "facts")?, json!({}));
            let live = matches!(get(&check, "status")?.as_str(), Some("pending" | "scouted"));
            let blocked = items(&raising(fea_check_rs::port::blocker(
                Some(facts.clone()),
                None,
                Some(json!(live)),
                Some(json!(true)),
            ))?);
            let text = |at: usize| {
                python(turn_rs::port::py_str(
                    blocked.get(at).unwrap_or(&Value::Null),
                ))
            };
            let (stop, way_out) = (text(0)?, text(2)?);
            if !stop.is_empty() {
                let said = format!("{stop} {way_out}");
                return Err(Stop::Answer(refusal(StatusCode::CONFLICT, py_strip(&said))));
            }
            let asm = raising(fea_check_rs::port::assembly_view(Some(facts.clone()), None))?;
            let (parts, joints) = if truthy(&asm) {
                let words = raising(fea_check_rs::port::parts_words(Some(asm.clone())))?;
                let joints = raising(fea_check_rs::port::joints_words(get(&asm, "interfaces")?))?;
                (or(words, json!("several parts")), joints)
            } else {
                (json!(""), json!(""))
            };
            form["parts_summary"] = parts;
            form["joints_summary"] = joints;
            form["parts_apart"] = json!(raising(confirmation_records_rs::port::parts_apart(
                given(&asm)
            ))?);
            // `surface_check.view(facts, None, live)`: a surface file, or one whose surface reading is still to come, is
            // settled a shell by what it is (SURF-6; confirm_shell.rs), anything else a solid
            let pending = raising(fea_check_rs::port::surface::reading_pending(&facts, live))?;
            let surface = pending
                || raising(fea_check_rs::port::surface::is_surface(
                    &facts,
                    &Value::Null,
                ))?;
            if surface {
                let shell = match super::confirm_shell::surface(
                    sid,
                    &p.organization_id,
                    &facts,
                    pending,
                    &asm,
                )
                .await
                {
                    Ok(shell) => shell,
                    Err(super::confirm_shell::Stop::Raised(e)) => return Err(Stop::Raised(e)),
                    Err(super::confirm_shell::Stop::Python(e)) => return Err(Stop::Python(e)),
                };
                if let Some(gap) = shell.gap_summary {
                    form["joined_by_rule"] = json!(true);
                    form["gap_summary"] = gap;
                }
                form["fea_mesh_as"] = shell.fea_mesh_as;
                form["fea_mix_summary"] = shell.fea_mix_summary;
                form["fea_shell_thickness_mm"] = shell.fea_shell_thickness_mm;
                form["fea_mesh_as_picked"] = shell.fea_mesh_as_picked;
                form["mesh_as_summary"] = shell.mesh_as_summary;
            } else {
                // `shell_check.settle(None)`: a solid, nothing picked, said in no words; the mid-surface stops
                cancel = true;
                form["fea_mesh_as"] = json!("solid");
                form["fea_mix_summary"] = json!("");
                form["fea_shell_thickness_mm"] = Value::Null;
                form["fea_mesh_as_picked"] = json!("");
                form["mesh_as_summary"] = json!("");
            }
            let proposed = or(get(&check, "proposal")?, json!({}));
            form["input_kind"] = json!("solid-body");
            form["flow"] = Value::Null;
            form["openings"] = json!([]);
            form["seed_point_mm"] = Value::Null;
            form["flow_axis"] = Value::Null;
            form["extents"] = Value::Null;
            form["grounded"] = json!(false);
            // (`body.size_mm or proposed.get("size_mm")`: read only when the form says none)
            if !truthy(&form["size_mm"]) {
                form["size_mm"] = get(&proposed, "size_mm")?;
            }
            // (`body.scale_to_m or proposed.get("scale_to_m") or facts.get("scale_to_m")`, as lazily)
            if !truthy(&form["scale_to_m"]) {
                let proposed_scale = get(&proposed, "scale_to_m")?;
                form["scale_to_m"] = if truthy(&proposed_scale) {
                    proposed_scale
                } else {
                    get(&facts, "scale_to_m")?
                };
            }
            form["bodies"] = raising(fea_check_rs::port::body_count(Some(facts.clone())))?;
            form["clean_summary"] = raising(fea_check_rs::port::declared_clean(
                Some(facts),
                None,
                Some(json!(true)),
            ))?;
        } else if check_mode == "thermal" {
            let fields = raising(confirmation_records_rs::port::thermal_fields(
                form["part"].clone(),
                given(&form["size_mm"]),
                given(&form["scale_to_m"]),
                check.clone(),
            ))?;
            update(&mut form, &fields)?;
        }
        let settled = settle_words(sid, form, interpretation, renamed, &check).await?;
        Ok(Settled::Record(Box::new(settled), cancel))
    }
    .await;
    // (Python stops the mid-surface before it reads on: a raise after that point leaves it stopped)
    if cancel && matches!(tail, Err(Stop::Raised(_))) {
        cancel_quietly(sid).await;
    }
    tail
}

/// OPUS'S FLOW PART: what it is meshed for and its openings are the plan record's; the form says the unit (and the
/// edits on the part, kept by the geometry service: `flow_unit`). No unit anywhere is a 409; a unit the box changed is
/// recorded.
fn flow_part(form: &Form, interpretation: Option<&Value>) -> R<Settled> {
    // `str(interpretation.get("unit")) if interpretation else None`
    let now = match interpretation {
        Some(i) if truthy(i) => Some(python(turn_rs::port::py_str(&get(i, "unit")?))?),
        _ => None,
    };
    let unit = form["unit"].as_str().filter(|u| !u.is_empty());
    if unit.is_none() && now.is_none() {
        return Err(Stop::Answer(refusal(StatusCode::CONFLICT, UNIT_FIRST)));
    }
    Ok(Settled::Flow(
        unit.filter(|u| Some(*u) != now.as_deref())
            .map(str::to_owned),
    ))
}

/// Opus's flow part, answered: the corrected unit recorded in one transaction (`get_for_owner`, `gh.record_unit`, the
/// commit), nothing stored, no patches.
async fn flow_unit(
    p: &auth::Principal,
    sid: uuid::Uuid,
    unit: Option<String>,
    (edits, scale): (Value, Value),
) -> R<Response> {
    if let Some(unit) = unit
        && let Err(failed) = transaction(p, sid, Some(&unit), None).await
    {
        return Ok(match failed {
            Failed::NotFound => card_view::not_found(),
            Failed::Error(e) => python_api::server_error("confirm_check", e),
        });
    }
    if let Some(edits) = edits.as_array().filter(|e| !e.is_empty()) {
        // `stage_inputs.user_openings` (the geometry service's: the form was read only with one configured) with the
        // edits as `model_dump(exclude_none=True)` gives them; its RuntimeError is the 503
        let dumped: Vec<Value> = edits
            .iter()
            .map(|e| match e {
                Value::Object(m) => Value::Object(
                    m.iter()
                        .filter(|(_, v)| !v.is_null())
                        .map(|(k, v)| (k.clone(), v.clone()))
                        .collect(),
                ),
                other => other.clone(),
            })
            .collect();
        let sid_text = sid.hyphenated().to_string();
        let args = json!({ "session_id": sid_text, "edits": dumped, "scale_to_m": scale });
        match crate::geometry::call("user_openings", &args).await {
            Ok(got) if got.get("not_kept") == Some(&json!(true)) => {
                return Ok(refusal(
                    StatusCode::SERVICE_UNAVAILABLE,
                    "The change did not reach the server. Try it again.",
                ));
            }
            Ok(_) => {}
            // (no answer from the service: Python takes the request whole - the unit it finds recorded already, so it
            // records nothing again and keeps the edits in process)
            Err(e) => {
                return Err(Stop::Python(format!(
                    "the geometry service did not keep the edits: {e}"
                )));
            }
        }
        // (the card that waits shows it)
        card_view::push_changed(&sid_text).await;
    }
    let out = json!({ "ok": true, "message": "", "patches": [], "next": null });
    Ok(python_api::json(StatusCode::OK, &out))
}

/// `model_copy(update=fields)`: each field replaced where it stands.
fn update(form: &mut Form, fields: &Value) -> R<()> {
    let Some(m) = stored_json::dict(fields) else {
        return Err(Stop::Python("an update that is no dict".into()));
    };
    for (k, v) in m {
        form.insert(k.clone(), v.clone());
    }
    Ok(())
}

/// Steps 12-20, after the stage's fields: the leaks, what the stage showed, the regions, the openings' reason, the unit,
/// the form re-read in it, the up axis, the reference length, the words and the patches.
async fn settle_words(
    sid: &str,
    mut form: Form,
    interpretation: Option<Value>,
    renamed: Value,
    check: &Value,
) -> R<Result<Ready, Response>> {
    let plain = form["check_mode"] == json!("");
    let leaks = if form["flow"] == json!("internal") && plain {
        get(&or(get(check, "facts")?, json!({})), "leaks")?
    } else {
        Value::Null
    };
    let answer = items(&raising(confirmation_words_rs::port::leak_closing_answer(
        given(&leaks),
        given(&form["close_leaks_mm"]),
    ))?);
    form["close_leaks_mm"] = answer.first().cloned().unwrap_or(Value::Null);
    form["leaks_summary"] = answer.get(1).cloned().unwrap_or(Value::Null);
    // what the stage showed: the record as stored, or a check not named yet drawn again for Opus's part. (On an FEA part
    // the flow is None, so `setup_said` and `check_said` say "" whatever the proposal: the stored one stands in and the
    // service is not asked; `_shown.get("proposal")` reads a dict either way.)
    let proposal = if form["check_mode"] == json!("fea") {
        given(&get(check, "proposal")?)
    } else {
        given(&shown_proposal(sid, check).await?)
    };
    let body = Value::Object(form.clone());
    let setup = python(confirmation_words_rs::port::setup_said_data(
        body.clone(),
        proposal.clone(),
    ))?;
    let said = python(confirmation_words_rs::port::check_said_data(body, proposal))?;
    form["setup_said"] = setup;
    form["check_said"] = said;
    if form["input_kind"] == json!("solid-assembly") && !truthy(&form["regions"]) {
        let names = raising(confirmation_records_rs::port::source_regions(
            scout_facts(sid).await?,
        ))?;
        if truthy(&names) {
            form["regions"] = names;
        }
    }
    let why = python(confirmation_openings_rs::port::declared_reason_kept_data(
        scout_facts(sid).await?,
        form["openings"].clone(),
    ))?;
    if truthy(&why) {
        form["openings_reason"] = why;
    }
    // THE UNIT, SETTLED
    let corrected = raising(confirmation_records_rs::port::unit_corrected(
        interpretation.clone(),
        given(&form["unit"]),
    ))?;
    if corrected.is_null() && interpretation.is_none() {
        return Ok(Err(refusal(StatusCode::CONFLICT, UNIT_FIRST)));
    }
    let scale = if truthy(&corrected) {
        python(geometry_units_rs::port::scale_to_metres(corrected.clone()))?
    } else {
        interpretation
            .as_ref()
            .and_then(|i| i.get("scale_to_metres"))
            .and_then(Value::as_f64)
            .ok_or_else(|| Stop::Python("the interpretation's scale".into()))?
    };
    // `in_confirmed_unit`: the form re-read in the unit that stands, built again as `ConfirmIn(**plain)`
    if let Some(plain) = python(confirm_scale_rs::port::confirmed_unit_form(
        Value::Object(form.clone()),
        Some(scale),
    ))? {
        form = plain
            .as_object()
            .filter(|_| !marked(&plain))
            .and_then(|m| crate::validation::model_again(crate::validation::CONFIRM_IN, m))
            .ok_or_else(|| Stop::Python("the form re-read in the unit".into()))?;
    }
    let in_force = raising(confirmation_records_rs::port::unit_in_force(
        given(&corrected),
        interpretation,
    ))?;
    if truthy(&in_force) && form["unit"] != in_force {
        form["unit"] = in_force;
    }
    if form["up_axis"].is_null() {
        form["up_axis"] = stored_up_axis(sid).await?;
    }
    let mut note = json!("");
    if form["flow"] == json!("external") && !truthy(&form["reference_length_typed"]) {
        let record = stored(&key(sid, "scout.json")).await?;
        let lengths = items(&raising(confirm_scale_rs::port::stored_lengths(
            record, scale,
        ))?);
        let got = items(&python(
            confirmation_words_rs::port::reference_length_along_the_flow_data(
                Value::Object(form.clone()),
                lengths.first().and_then(given),
                lengths.get(1).cloned(),
            ),
        )?);
        match (got.first().and_then(Value::as_object), got.get(1)) {
            (Some(m), Some(n)) => {
                form = m.clone();
                note = n.clone();
            }
            _ => return Err(Stop::Python("the reference length's answer".into())),
        }
    }
    let declaration = python(confirmation_words_rs::port::confirmation_message_data(
        Value::Object(form.clone()),
    ))?;
    let message = raising(confirmation_words_rs::port::declared_message(
        declaration,
        renamed,
        note,
        given(&form["repair_goal"]),
        form["repair_auto_accept"].clone(),
    ))?;
    let patches = json!(python(confirmation_openings_rs::port::patches_from_data(
        Value::Object(form.clone())
    ))?);
    if marked(&Value::Object(form.clone())) || marked(&patches) || marked(&message) {
        return Err(Stop::Python(
            "a value serde does not hold as Python does".into(),
        ));
    }
    Ok(Ok(Ready {
        form,
        message,
        patches,
        scale,
        corrected: corrected.as_str().map(str::to_owned),
    }))
}

/// `geometry_check.served_for_opus`'s own test: whether it serves the record as stored (a named check, one with no facts
/// or proposal as dicts, a thermal model, one drawn for Opus already). It never raises: what it cannot read is served as
/// stored.
fn served_as_stored(check: &Value) -> bool {
    let Some(m) = stored_json::dict(check) else {
        return true;
    };
    let at = |k: &str| m.get(k).cloned().unwrap_or(Value::Null);
    let facts = at("facts");
    truthy(&at("named"))
        || stored_json::dict(&facts).is_none_or(|f| f.get("check_mode") == Some(&json!("thermal")))
        || stored_json::dict(&at("proposal")).is_none()
        || !at("opus_stage").is_null()
}

/// `served_for_opus(sid, record).get("proposal")`: the stored proposal, or, for a check not named yet, the proposal the
/// geometry service draws again with what Opus set (`served_proposal`: `_proposal` and `read_opus_stage`, Python's own;
/// its JSON text read as `json.loads` reads it). With no service, or no answer from it, the confirm is Python's.
async fn shown_proposal(sid: &str, check: &Value) -> R<Value> {
    if served_as_stored(check) {
        return get(check, "proposal");
    }
    if !crate::geometry::configured() {
        return Err(Stop::Python(
            "served_for_opus draws the check again and no geometry service is configured".into(),
        ));
    }
    let record = stored_json::dumps(&stored_json::from_port(check.clone()));
    let args = json!({ "session_id": sid, "record": record });
    match crate::geometry::call("served_proposal", &args).await {
        Ok(Value::String(text)) => stored_json::loads_for_ports(text.as_bytes()).ok_or_else(|| {
            Stop::Python("the served proposal is not JSON as Python reads it".into())
        }),
        Ok(_) => Err(Stop::Python("the served proposal is no JSON text".into())),
        Err(e) => Err(Stop::Python(format!(
            "the geometry service did not draw the served proposal: {e}"
        ))),
    }
}

/// `geometry_check.stored_up_axis(sid, confirmed=False)`: what the check proposed, None when nothing says.
async fn stored_up_axis(sid: &str) -> R<Value> {
    let Some(record) = stored(&key(sid, "scout.json")).await? else {
        return Ok(Value::Null);
    };
    if stored_json::dict(&record).is_none() {
        return Ok(Value::Null);
    }
    let axis = get(&or(get(&record, "proposal")?, json!({})), "up_axis")?;
    Ok(match axis.as_str() {
        Some(a) if UP_AXES.contains(&a) => axis,
        _ => Value::Null,
    })
}

/// `fea_check.opus_stage`: the route the ownership check stands on, "" while the purpose is open. Never fails.
fn opus_stage(session: &Session, owner: &Owner) -> &'static str {
    let fields = session.fields.clone();
    let choice = json!(owner.choice);
    let settled = json!([owner.choice, owner.settled]);
    match engineer_owner_rs::port::early_route_data(
        fields.clone(),
        owner.source.clone(),
        choice.clone(),
        settled,
    ) {
        Err(_) => "",
        Ok(Some(early)) => match early.as_str() {
            "fea" => "fea",
            "cfd" => "flow",
            _ => "",
        },
        Ok(None) => {
            match engineer_owner_rs::port::cfd_path_data(fields.clone(), owner.source.clone()) {
                Err(_) => "",
                Ok(true) => "flow",
                Ok(false) => match engineer_owner_rs::port::solid_path_data(fields, choice) {
                    Ok(true) => "fea",
                    _ => "",
                },
            }
        }
    }
}

/// `repair_settings.bypass_allowed`: fails closed.
async fn bypass_allowed(p: &auth::Principal) -> bool {
    let parsed = tenant_scope_rs::port::parsed_organization_id(p.organization_id.clone())
        .ok()
        .flatten()
        .and_then(|v| {
            v["$uuid"]
                .as_str()
                .and_then(|s| uuid::Uuid::parse_str(s).ok())
        });
    let (Some(org), Some(pool)) = (parsed, crate::db::pool()) else {
        return false;
    };
    let got: Result<Option<Option<bool>>, _> = sqlx::query_scalar(
        "SELECT repair_auto_accept_allowed FROM organizations WHERE organizations.id = $1",
    )
    .bind(org)
    .fetch_optional(pool)
    .await;
    matches!(got, Ok(Some(Some(true))))
}

/// `gh.interpretation_payload`: the unit bound to the session (in the caller's scope) as the worker reads it, None
/// when none is. Err where Python raises (a row `GeometryInterpretationRef` refuses, a database error).
async fn interpretation(p: &auth::Principal, session: &Session) -> Result<Option<Value>, String> {
    let Some(id) = session.interpretation else {
        return Ok(None);
    };
    let pool = crate::db::pool().ok_or("database settings unreadable")?;
    let (where_, arg) = scope("geometry_interpretations", p);
    let row = sqlx::query(&format!(
        "SELECT id, geometry_source_id, unit, scale_to_metres, basis, evidence FROM geometry_interpretations \
         WHERE geometry_interpretations.id = $2 AND {where_}"
    ))
    .bind(arg)
    .bind(id)
    .fetch_optional(pool)
    .await
    .map_err(|e| e.to_string())?;
    let Some(r) = row else { return Ok(None) };
    interpretation_ref(&r).map(Some)
}

/// `asdict(GeometryInterpretationRef.from_domain(_to_domain(row)))`: a `geometry_interpretations` row as the worker
/// reads it. Err where Python raises (a basis it does not know, a scale that is not its unit's).
fn interpretation_ref(r: &sqlx::postgres::PgRow) -> Result<Value, String> {
    let col = |e: sqlx::Error| e.to_string();
    let unit: String = r.try_get("unit").map_err(col)?;
    let basis: String = r.try_get("basis").map_err(col)?;
    let scale: f64 = r.try_get("scale_to_metres").map_err(col)?;
    if !matches!(basis.as_str(), "file_declared" | "user_confirmed") {
        return Err(format!("unsupported resolution basis {basis:?}"));
    }
    // `LengthUnit(row.unit)`, and the factor the unit defines
    let expected = geometry_units_rs::port::scale_to_metres(json!(unit))?;
    if scale != expected {
        return Err(format!("scale {scale} does not match {unit}"));
    }
    let id: uuid::Uuid = r.try_get("id").map_err(col)?;
    let source: uuid::Uuid = r.try_get("geometry_source_id").map_err(col)?;
    let evidence: Option<String> = r.try_get("evidence").map_err(col)?;
    Ok(json!({
        "interpretation_id": id.hyphenated().to_string(),
        "geometry_source_id": source.hyphenated().to_string(),
        "unit": unit,
        "scale_to_metres": scale,
        "basis": basis,
        "evidence": evidence.unwrap_or_default(),
    }))
}

/// `gh.unit_fixing_format`: the fixed unit and its reason when the session's upload (read in the caller's scope:
/// `_upload_suffix`) is of a format whose converter fixes the unit (`intake_formats.unit_fixing_format`), else None -
/// also with no upload, and when the upload's row cannot be read (Python logs that and goes on).
async fn unit_fixing(p: &auth::Principal, session: &Session) -> Option<(String, String)> {
    let source = session.source_id?;
    let pool = crate::db::pool()?;
    let (where_, arg) = scope("geometry_sources", p);
    let row: Result<Option<Option<String>>, _> = sqlx::query_scalar(&format!(
        "SELECT geometry_sources.suffix_hint FROM geometry_sources WHERE geometry_sources.id = $2 AND {where_}"
    ))
    .bind(arg)
    .bind(source)
    .fetch_optional(pool)
    .await;
    let suffix = match row {
        Ok(Some(hint)) => hint.unwrap_or_default(),
        Ok(None) => return None,
        Err(e) => {
            eprintln!("geometry unit: the upload's format could not be read ({e})");
            return None;
        }
    };
    let fixed = intake_formats_rs::port::unit_fixing_data(suffix)
        .ok()
        .flatten()?;
    let pair = items(&fixed);
    match (
        pair.first().and_then(Value::as_str),
        pair.get(1).and_then(Value::as_str),
    ) {
        (Some(unit), Some(reason)) => Some((unit.to_owned(), reason.to_owned())),
        _ => None,
    }
}

/// `gh.ensure_fixed_unit` and the commit after it: the interpretation in force once the converter's unit is bound. The
/// one bound already when it is that unit (nothing written); else the owner's file-declared one for this upload and
/// unit, recorded when there is none, bound to the session, and - when another unit was bound - a live run proposal
/// withdrawn (`withdraw_proposal_for_unit_change` on the gate as the request read it), in one transaction. Err where
/// Python raises (nothing committed).
async fn ensure_fixed_unit(
    p: &auth::Principal,
    sid: uuid::Uuid,
    session: &Session,
    unit: &str,
    reason: &str,
) -> Result<Option<Value>, String> {
    let current = interpretation(p, session).await?;
    if let Some(c) = &current
        && turn_rs::port::py_str(c.get("unit").unwrap_or(&Value::Null))? == unit
    {
        return Ok(current);
    }
    let pool = crate::db::pool().ok_or("database settings unreadable")?;
    let mut tx = pool.begin().await.map_err(|e| e.to_string())?;
    let evidence: String = format!("fixed by the conversion: {reason}")
        .chars()
        .take(256)
        .collect();
    let recorded = record(
        &mut tx,
        p,
        session.source_id,
        unit,
        "file_declared",
        &evidence,
    )
    .await?;
    let id = recorded["interpretation_id"]
        .as_str()
        .and_then(|i| uuid::Uuid::parse_str(i).ok())
        .ok_or("the recorded interpretation's id")?;
    // `bind_geometry_interpretation` and `set_intake_gate` (each `get_internal`: the row by its id alone)
    let row = sqlx::query(
        "SELECT chat_sessions.intake_gate::text AS intake_gate, chat_sessions.geometry_interpretation_id \
         FROM chat_sessions WHERE chat_sessions.id = $1",
    )
    .bind(sid)
    .fetch_optional(&mut *tx)
    .await
    .map_err(|e| e.to_string())?;
    if let Some(r) = row {
        let loaded_gate = column(&r, "intake_gate")?;
        let loaded_id: Option<uuid::Uuid> = r
            .try_get("geometry_interpretation_id")
            .map_err(|e| e.to_string())?;
        let gate = match &current {
            Some(_) => withdrawn(&session.fields["intake_gate"])?,
            None => None,
        };
        let mut sets: Vec<String> = Vec::new();
        let mut texts: Vec<Option<String>> = Vec::new();
        if let Some(gate) = gate.filter(|g| !turn_rs::port::equal(g, &loaded_gate)) {
            texts.push(if gate.is_null() {
                None
            } else {
                Some(stored_json::dumps(&stored_json::from_port(gate)))
            });
            sets.push(format!("intake_gate = ${}::jsonb", texts.len() + 1));
        }
        if loaded_id != Some(id) {
            texts.push(Some(id.hyphenated().to_string()));
            sets.push(format!(
                "geometry_interpretation_id = ${}::uuid",
                texts.len() + 1
            ));
        }
        if !sets.is_empty() {
            let sql = format!(
                "UPDATE chat_sessions SET {}, updated_at = now() WHERE chat_sessions.id = $1",
                sets.join(", ")
            );
            let mut q = sqlx::query(&sql).bind(sid);
            for t in texts {
                q = q.bind(t);
            }
            q.execute(&mut *tx).await.map_err(|e| e.to_string())?;
        }
    }
    tx.commit().await.map_err(|e| e.to_string())?;
    Ok(Some(recorded))
}

/// `shell_check.cancel_quietly`: a mid-surface still measuring is stopped (its cancel asked, its status cancelled).
/// Never fails: anything that goes wrong leaves it as it is.
async fn cancel_quietly(sid: &str) {
    let Ok(raw) = storage::read_object(&key(sid, "shell/status.json")).await else {
        return;
    };
    let Some(status) = stored_json::loads_for_ports(&raw) else {
        return;
    };
    let Some(m) = stored_json::dict(&status) else {
        return;
    };
    if m.get("status") != Some(&json!("measuring")) {
        return;
    }
    // `str(status.get("run") or "")`
    let run = match m.get("run").filter(|v| truthy(v)) {
        Some(v) => match turn_rs::port::py_str(v) {
            Ok(run) => run,
            Err(_) => return,
        },
        None => String::new(),
    };
    // `geometry_check._store_json`: `json.dump(payload)`, uploaded as a file
    for (name, payload) in [
        (
            "shell/cancel.json",
            json!({ "run": run, "written_at": now() }),
        ),
        (
            "shell/status.json",
            json!({ "status": "cancelled", "written_at": now() }),
        ),
    ] {
        let body = stored_json::dumps(&payload).into_bytes();
        if storage::put_bytes(&key(sid, name), body, OCTETS)
            .await
            .is_err()
        {
            return;
        }
    }
}

/// Why the transaction did not land.
enum Failed {
    NotFound,
    Error(String),
}

/// Steps 21-23: the stored copy first, then one transaction; on its failure the stored copy goes back.
async fn write(
    p: &auth::Principal,
    sid: uuid::Uuid,
    sid_text: &str,
    ready: Ready,
    session: &Session,
) -> R<Response> {
    let object_key = key(sid_text, "confirmed.json");
    let earlier = match storage::read_object(&object_key).await {
        Ok(raw) => Some(raw),
        Err(ReadError::NotFound) => None,
        Err(e) => {
            return Ok(python_api::server_error("confirm_check", e.class()));
        }
    };
    let source = session
        .source_id
        .map(|s| s.hyphenated().to_string())
        .unwrap_or_default();
    let record = match confirmation_records_rs::port::confirmed_record(
        json!(now()),
        json!(p.owner_id),
        ready.message.clone(),
        ready.patches.clone(),
        Value::Object(ready.form.clone()),
        json!(ready.scale),
        json!(source),
    ) {
        Ok(record) => record,
        Err(e) => return Ok(python_api::server_error("confirm_check", e)),
    };
    let ours = stored_json::dumps(&stored_json::from_port(record)).into_bytes();
    if let Err(e) = storage::put_bytes(&object_key, ours.clone(), OCTETS).await {
        return Ok(python_api::server_error("confirm_check", e));
    }
    let columns = (&ready.form["input_kind"], &ready.patches);
    match transaction(p, sid, ready.corrected.as_deref(), Some(columns)).await {
        Ok(()) => {}
        Err(failed) => {
            take_back(&object_key, &ours, earlier).await;
            return Ok(match failed {
                Failed::NotFound => card_view::not_found(),
                Failed::Error(e) => python_api::server_error("confirm_check", e),
            });
        }
    }
    let mut out = json!({ "ok": true, "message": "", "patches": ready.patches, "next": null });
    if ready.form["amend"] == json!(true) {
        out["amended"] = json!(true);
    }
    Ok(python_api::json(
        StatusCode::OK,
        &stored_json::from_port(out),
    ))
}

/// `_take_back`: the stored copy as it stood before, when it is still ours. Best effort.
async fn take_back(object_key: &str, ours: &[u8], earlier: Option<Vec<u8>>) {
    let now = match storage::read_object(object_key).await {
        Ok(raw) => Some(raw),
        Err(ReadError::NotFound) => None,
        Err(_) => return eprintln!("geometry check: could not take back the stored confirmation"),
    };
    if now.as_deref() != Some(ours) {
        return;
    }
    let done = match earlier {
        None => storage::delete_object(object_key).await,
        Some(raw) => storage::put_bytes(object_key, raw, OCTETS).await,
    };
    if done.is_err() {
        eprintln!("geometry check: could not take back the stored confirmation");
    }
}

/// The session's row in the transaction, as SQLAlchemy loaded it (the columns this confirmation may change).
struct Loaded {
    input_kind: Value,
    patches: Value,
    gate: Value,
    interpretation: Option<uuid::Uuid>,
    source: Option<uuid::Uuid>,
}

/// The JSON column as the driver's `json.loads` reads it.
fn column(r: &sqlx::postgres::PgRow, name: &str) -> Result<Value, String> {
    match r
        .try_get::<Option<String>, _>(name)
        .map_err(|e| e.to_string())?
    {
        None => Ok(Value::Null),
        Some(raw) => {
            stored_json::loads_for_ports(raw.as_bytes()).ok_or_else(|| format!("{name}: not JSON"))
        }
    }
}

/// The session's columns written in one transaction (`get_for_owner`, `gh.record_unit` when the unit was `corrected`,
/// the input kind and patches when `columns` are given, the commit): an UPDATE only of what changed, as SQLAlchemy's
/// flush writes it.
async fn transaction(
    p: &auth::Principal,
    sid: uuid::Uuid,
    corrected: Option<&str>,
    columns: Option<(&Value, &Value)>,
) -> Result<(), Failed> {
    let err = |e: String| Failed::Error(e);
    let pool = crate::db::pool().ok_or_else(|| err("database settings unreadable".into()))?;
    let mut tx = pool.begin().await.map_err(|e| err(e.to_string()))?;
    let (where_, arg) = scope("chat_sessions", p);
    let row = sqlx::query(&format!(
        "SELECT chat_sessions.input_kind, chat_sessions.intake_patches::text AS intake_patches, \
         chat_sessions.intake_gate::text AS intake_gate, chat_sessions.geometry_interpretation_id, \
         chat_sessions.geometry_source_id FROM chat_sessions WHERE chat_sessions.id = $2 AND {where_}"
    ))
    .bind(arg)
    .bind(sid)
    .fetch_optional(&mut *tx)
    .await
    .map_err(|e| err(e.to_string()))?;
    let Some(r) = row else {
        return Err(Failed::NotFound);
    };
    let loaded = Loaded {
        input_kind: json!(
            r.try_get::<Option<String>, _>("input_kind")
                .map_err(|e| err(e.to_string()))?
        ),
        patches: column(&r, "intake_patches").map_err(err)?,
        gate: column(&r, "intake_gate").map_err(err)?,
        interpretation: r
            .try_get("geometry_interpretation_id")
            .map_err(|e| err(e.to_string()))?,
        source: r
            .try_get("geometry_source_id")
            .map_err(|e| err(e.to_string()))?,
    };
    let mut interpretation = loaded.interpretation;
    let mut gate = loaded.gate.clone();
    if let Some(unit) = corrected {
        interpretation = Some(
            record_unit(&mut tx, p, loaded.source, unit)
                .await
                .map_err(err)?,
        );
        if let Some(withdrawn) = withdrawn(&loaded.gate).map_err(err)? {
            gate = withdrawn;
        }
    }
    // (SQLAlchemy compares each attribute set with the value loaded, as Python's `==`)
    let mut sets: Vec<String> = Vec::new();
    let mut texts: Vec<Option<String>> = Vec::new();
    if let Some((input_kind, patches)) = columns {
        if !turn_rs::port::equal(input_kind, &loaded.input_kind) {
            texts.push(input_kind.as_str().map(str::to_owned));
            sets.push(format!("input_kind = ${}", texts.len() + 1));
        }
        if !turn_rs::port::equal(patches, &loaded.patches) {
            texts.push(Some(stored_json::dumps(&stored_json::from_port(
                patches.clone(),
            ))));
            sets.push(format!("intake_patches = ${}::jsonb", texts.len() + 1));
        }
    }
    if !turn_rs::port::equal(&gate, &loaded.gate) {
        texts.push(if gate.is_null() {
            None
        } else {
            // (as json.dumps writes it: a long int or a dict of the user's own that reads like a marker, as itself)
            Some(stored_json::dumps(&stored_json::from_port(gate.clone())))
        });
        sets.push(format!("intake_gate = ${}::jsonb", texts.len() + 1));
    }
    if interpretation != loaded.interpretation {
        texts.push(interpretation.map(|i| i.hyphenated().to_string()));
        sets.push(format!(
            "geometry_interpretation_id = ${}::uuid",
            texts.len() + 1
        ));
    }
    if !sets.is_empty() {
        let sql = format!(
            "UPDATE chat_sessions SET {}, updated_at = now() WHERE chat_sessions.id = $1",
            sets.join(", ")
        );
        let mut q = sqlx::query(&sql).bind(sid);
        for t in texts {
            q = q.bind(t);
        }
        let done = q.execute(&mut *tx).await.map_err(|e| err(e.to_string()))?;
        if done.rows_affected() != 1 {
            return Err(err("the session's row was not updated".into()));
        }
    }
    tx.commit().await.map_err(|e| err(e.to_string()))
}

/// `gh.record_unit`'s interpretation: the owner's user-confirmed one for this upload and unit, else a new one. Its id.
async fn record_unit(
    tx: &mut sqlx::Transaction<'_, sqlx::Postgres>,
    p: &auth::Principal,
    source: Option<uuid::Uuid>,
    unit: &str,
) -> Result<uuid::Uuid, String> {
    let recorded = record(
        tx,
        p,
        source,
        unit,
        "user_confirmed",
        "confirmed on the geometry stage",
    )
    .await?;
    recorded["interpretation_id"]
        .as_str()
        .and_then(|i| uuid::Uuid::parse_str(i).ok())
        .ok_or_else(|| "the recorded interpretation's id".into())
}

/// `GeometryInterpretationRepository.record` and the `from_domain` its callers make of it: the owner's interpretation
/// of this upload in this unit and basis (`find`, the unique constraint's own key), else a new one (evidence cut to 256
/// code points), as the worker reads it.
async fn record(
    tx: &mut sqlx::Transaction<'_, sqlx::Postgres>,
    p: &auth::Principal,
    source: Option<uuid::Uuid>,
    unit: &str,
    basis: &str,
    evidence: &str,
) -> Result<Value, String> {
    let same_source = if source.is_some() {
        "geometry_interpretations.geometry_source_id = $2"
    } else {
        "geometry_interpretations.geometry_source_id IS NULL AND $2::uuid IS NULL"
    };
    let found = sqlx::query(&format!(
        "SELECT id, geometry_source_id, unit, scale_to_metres, basis, evidence FROM geometry_interpretations WHERE \
         geometry_interpretations.owner_id = $1 AND {same_source} AND geometry_interpretations.unit = $3 \
         AND geometry_interpretations.basis = $4"
    ))
    .bind(&p.owner_id)
    .bind(source)
    .bind(unit)
    .bind(basis)
    .fetch_all(&mut **tx)
    .await
    .map_err(|e| e.to_string())?;
    match found.as_slice() {
        [row] => return interpretation_ref(row),
        [] => {}
        _ => return Err("MultipleResultsFound".into()),
    }
    let org =
        tenant_scope_rs::port::parsed_organization_id(p.organization_id.clone())?.and_then(|v| {
            v["$uuid"]
                .as_str()
                .and_then(|s| uuid::Uuid::parse_str(s).ok())
        });
    let scale = geometry_units_rs::port::scale_to_metres(json!(unit))?;
    let evidence: String = evidence.chars().take(256).collect();
    let id = uuid::Uuid::new_v4();
    let row = sqlx::query(
        "INSERT INTO geometry_interpretations (id, owner_id, organization_id, geometry_source_id, unit, \
         scale_to_metres, basis, evidence) VALUES ($1, $2, $3, $4, $5, $6, $7, $8) \
         RETURNING id, geometry_source_id, unit, scale_to_metres, basis, evidence",
    )
    .bind(id)
    .bind(&p.owner_id)
    .bind(org)
    .bind(source)
    .bind(unit)
    .bind(scale)
    .bind(basis)
    .bind(&evidence)
    .fetch_one(&mut **tx)
    .await
    .map_err(|e| e.to_string())?;
    interpretation_ref(&row)
}

/// `message.withdraw_proposal_for_unit_change`: the gate with a live run proposal withdrawn (empty entries pruned, NULL
/// when none is left), None when nothing was live.
fn withdrawn(gate: &Value) -> Result<Option<Value>, String> {
    let mut out = if truthy(gate) {
        stored_json::dict(gate)
            .cloned()
            .ok_or("dict() of the intake gate")?
    } else {
        Map::new()
    };
    let approval = out.get("approval").cloned();
    if !approval_rs::port::is_live_at(approval.clone(), now())? {
        return Ok(None);
    }
    let invalidated =
        approval_rs::port::invalidate_at(approval, WITHDRAWN_REASON.to_owned(), now())?;
    out.insert("approval".into(), invalidated.unwrap_or(Value::Null));
    let kept: Map<String, Value> = out.into_iter().filter(|(_, v)| truthy(v)).collect();
    Ok(Some(if kept.is_empty() {
        Value::Null
    } else {
        Value::Object(kept)
    }))
}
