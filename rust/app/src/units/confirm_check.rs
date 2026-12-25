//! `POST /api/v1/geometry/{session_id}/check/confirm` (api/v1/geometry.confirm_check): what the user confirmed on the
//! part check, recorded. Rust serves the SILENT confirm, on a part Opus owns (engineer_chat.owns, read as card_view
//! reads it): the stored copy (`confirmed.json`), the session's input kind and patches and, when the unit box corrected
//! it, the unit (a user-confirmed interpretation bound to the session, a live run proposal withdrawn), all in one
//! transaction whose failure takes the stored copy back. Nothing joins the conversation and no turn runs. On Opus's
//! part whose stage is neither FEA nor thermal (a flow part, or one whose purpose is still open) the plan record holds what the part is meshed for and its openings: the confirm
//! then records the unit the box corrected, alone, and answers.
//!
//! Every decision is a port (confirm-scale-rs, confirmation-openings/-holds/-records/-words-rs, fea-check-rs,
//! engineer-owner-rs, geometry-units-rs, approval-rs); this file reads and writes.
//!
//! Python's, decided from reads before anything is written: a part no Opus path owns (the older route runs a chat
//! turn, starts the shell check and asks the unit in the chat), an upload whose converter fixed the unit (ECXML:
//! `ensure_fixed_unit` writes first), a body pydantic refuses or converts (its 422 lists every error), an FEA part
//! that is a surface file or whose surface reading is still to come (the shell settle reads the meshing standard and
//! the workspace spec), a check not named yet that `served_for_opus` would draw again, a form re-read in the unit that
//! pydantic would convert or refuse, a form carrying the user's edits on the part with no geometry service configured
//! (`stage_inputs.user_openings` draws the stage again: `geometry_check.restage`; with one, Opus's flow part's edits
//! are kept through it, the service's `user_openings`, after the unit is recorded - agent II), and any read or port
//! that raises (Python answers the same request whole). The hand-overs made after the request was counted give the
//! count back.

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

/// The form as `ConfirmIn.model_dump()` gives it: every field, in the model's order.
type Form = Map<String, Value>;

/// Where the glue stops before the end: an answer, or the request is Python's (nothing written yet).
enum Stop {
    Answer(Response),
    Python(String),
}

type R<T> = Result<T, Stop>;

fn python<T>(got: Result<T, String>) -> R<T> {
    got.map_err(Stop::Python)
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

/// A field's type as pydantic takes it here without converting anything but an int into a float.
#[derive(Clone, Copy)]
enum Ty {
    Lit(&'static [&'static str]),
    /// `str` with `min_length` / `max_length` in code points.
    Str(usize, Option<usize>),
    Bool,
    /// `float`: `gt=0` (1), `ge=0` (2) or none (0).
    Float(u8),
    Int,
    Floats,
    Strs,
    FloatDict,
    Openings,
    /// `list[OpeningEdit]`: read here when a geometry service keeps them (`stage_inputs.user_openings`).
    Edits,
    /// `int` with `gt=0`.
    Id,
    /// `OpeningEdit.add`: a dict, through `_measured_only`.
    Add,
}

/// (name, type, takes `null`, default when left out; `None` = required)
type Spec = (&'static str, Ty, bool, Option<fn() -> Value>);

fn null() -> Value {
    Value::Null
}
fn empty() -> Value {
    json!("")
}
fn no() -> Value {
    json!(false)
}
fn none_yet() -> Value {
    json!([])
}

const KINDS: &[&str] = &[
    "body-surface",
    "fluid-domain",
    "solid-body",
    "solid-assembly",
];
const TEXT: Ty = Ty::Str(0, None);

/// `ConfirmIn`, field for field.
const CONFIRM_IN: &[Spec] = &[
    ("input_kind", Ty::Lit(KINDS), true, Some(null)),
    ("flow", Ty::Lit(&["internal", "external"]), true, Some(null)),
    (
        "detail",
        Ty::Lit(&["draft", "standard", "max"]),
        true,
        Some(null),
    ),
    ("openings", Ty::Openings, false, Some(none_yet)),
    ("opening_edits", Ty::Edits, false, Some(none_yet)),
    ("seed_point_mm", Ty::Floats, true, Some(null)),
    ("size_mm", Ty::Floats, true, Some(null)),
    ("part", Ty::Str(0, Some(80)), false, Some(empty)),
    (
        "flow_axis",
        Ty::Lit(&["+x", "-x", "+y", "-y", "+z", "-z", "unknown"]),
        true,
        Some(null),
    ),
    ("reference_length_mm", Ty::Float(1), true, Some(null)),
    ("reference_length_typed", Ty::Bool, false, Some(no)),
    ("extents", Ty::FloatDict, true, Some(null)),
    ("grounded", Ty::Bool, false, Some(no)),
    ("air_region", Ty::Bool, true, Some(null)),
    ("setup_said", TEXT, false, Some(empty)),
    ("check_said", TEXT, false, Some(empty)),
    ("up_axis", Ty::Lit(&UP_AXES), true, Some(null)),
    ("scale_to_m", Ty::Float(1), true, Some(null)),
    ("unit", Ty::Lit(&["mm", "cm", "m", "in"]), true, Some(null)),
    ("unit_fixed", Ty::Bool, false, Some(no)),
    ("unit_fixed_reason", TEXT, false, Some(empty)),
    ("regions", Ty::Strs, true, Some(null)),
    ("openings_reason", TEXT, false, Some(empty)),
    ("check_mode", TEXT, false, Some(empty)),
    ("bodies", Ty::Int, true, Some(null)),
    ("clean_summary", TEXT, false, Some(empty)),
    ("parts_summary", TEXT, false, Some(empty)),
    ("joints_summary", TEXT, false, Some(empty)),
    ("parts_apart", Ty::Bool, false, Some(no)),
    ("joined_by_rule", Ty::Bool, false, Some(no)),
    ("gap_summary", TEXT, false, Some(empty)),
    ("fea_mesh_as", TEXT, false, Some(empty)),
    ("fea_mesh_as_picked", TEXT, false, Some(empty)),
    ("mesh_as_summary", TEXT, false, Some(empty)),
    ("fea_mix_summary", TEXT, false, Some(empty)),
    ("fea_shell_thickness_mm", Ty::Float(0), true, Some(null)),
    ("close_leaks_mm", Ty::Float(2), true, Some(null)),
    ("leaks_summary", TEXT, false, Some(empty)),
    (
        "repair_goal",
        Ty::Lit(&["meshing", "standalone", "off"]),
        true,
        Some(null),
    ),
    ("repair_auto_accept", Ty::Bool, false, Some(no)),
    ("amend", Ty::Bool, false, Some(no)),
];

/// `ConfirmedOpening`, field for field.
const OPENING: &[Spec] = &[
    ("id", Ty::Int, false, None),
    ("name", Ty::Str(1, Some(40)), false, None),
    (
        "role",
        Ty::Lit(&["inlet", "outlet", "not_an_opening"]),
        false,
        None,
    ),
    ("centroid_mm", Ty::Floats, true, Some(null)),
    ("diameter_mm", Ty::Float(0), true, Some(null)),
    ("width_mm", Ty::Float(0), true, Some(null)),
    ("height_mm", Ty::Float(0), true, Some(null)),
    ("inner_diameter_mm", Ty::Float(0), true, Some(null)),
    ("flow_area_mm2", Ty::Float(0), true, Some(null)),
    ("normal", Ty::Floats, true, Some(null)),
];

/// `OpeningEdit`, field for field.
const OPENING_EDIT: &[Spec] = &[
    ("id", Ty::Id, false, None),
    ("name", Ty::Str(0, Some(40)), true, Some(null)),
    (
        "role",
        Ty::Lit(&["inlet", "outlet", "not_an_opening"]),
        true,
        Some(null),
    ),
    ("gone", Ty::Bool, false, Some(no)),
    ("add", Ty::Add, true, Some(null)),
];

/// `OpeningEdit._measured_only`: the place as numbers and short words, nothing else; None for one with no centre (its
/// `ValueError`, pydantic's 422).
fn measured_only(v: &Value) -> Option<Value> {
    let m = v.as_object()?;
    // `isinstance(x, int | float) and not isinstance(x, bool) and math.isfinite(x)`
    let fine = |x: &Value| x.as_f64().is_some_and(f64::is_finite);
    let mut out = Map::new();
    for k in ["shape", "kind"] {
        if let Some(Value::String(s)) = m.get(k) {
            out.insert(k.into(), json!(s.chars().take(20).collect::<String>()));
        }
    }
    for k in [
        "diameter_mm",
        "width_mm",
        "height_mm",
        "inner_diameter_mm",
        "flow_area_mm2",
    ] {
        if let Some(x) = m.get(k).filter(|x| fine(x) && x.as_f64() > Some(0.0)) {
            out.insert(k.into(), x.clone());
        }
    }
    for k in ["centroid_m", "centroid_mm", "normal"] {
        if let Some(Value::Array(xs)) = m.get(k)
            && xs.len() == 3
            && xs.iter().all(fine)
        {
            out.insert(
                k.into(),
                json!(xs.iter().filter_map(Value::as_f64).collect::<Vec<_>>()),
            );
        }
    }
    out.contains_key("centroid_mm")
        .then_some(Value::Object(out))
}

/// A JSON number as the float pydantic makes of it (an int converted exactly as `float(int)` does).
fn float_of(v: &Value) -> Option<f64> {
    match v {
        Value::Number(n) => n.as_f64().filter(|x| x.is_finite()),
        _ => None,
    }
}

/// One field's value as pydantic validates it, after the field's own validator; None for anything this model does not
/// take as it is (a refusal, a conversion it does not hold, a validator's `ValueError`): Python's.
fn field(ty: Ty, nullable: bool, v: &Value, name: &str) -> Option<Value> {
    if v.is_null() {
        return nullable.then_some(Value::Null);
    }
    let got = match ty {
        Ty::Lit(options) => json!(options.iter().find(|o| v.as_str() == Some(**o))?),
        Ty::Str(min, max) => {
            let s = v.as_str()?;
            let n = s.chars().count();
            if n < min || max.is_some_and(|m| n > m) {
                return None;
            }
            json!(s)
        }
        Ty::Bool => json!(v.as_bool()?),
        Ty::Float(bound) => {
            let x = float_of(v)?;
            let fits = match bound {
                1 => x > 0.0,
                2 => x >= 0.0,
                _ => true,
            };
            if !fits {
                return None;
            }
            if matches!(name, "inner_diameter_mm" | "flow_area_mm2") {
                // ConfirmedOpening._a_positive_size
                return Some(json!(confirm_scale_rs::port::positive_size(Some(x)).ok()?));
            }
            json!(x)
        }
        Ty::Int => json!(v.as_i64()?),
        Ty::Floats => {
            let xs: Vec<f64> = v.as_array()?.iter().map(float_of).collect::<Option<_>>()?;
            if name == "normal" {
                // ConfirmedOpening._normal_is_a_direction
                return Some(json!(
                    confirm_scale_rs::port::normal_direction(Some(xs)).ok()?
                ));
            }
            json!(xs)
        }
        Ty::Strs => {
            let items = v.as_array()?;
            if !items.iter().all(Value::is_string) {
                return None;
            }
            Value::Array(items.clone())
        }
        Ty::FloatDict => {
            let m = v.as_object()?;
            let mut out = Map::new();
            for (k, x) in m {
                out.insert(k.clone(), json!(float_of(x)?));
            }
            // ConfirmIn._extents_are_positive_lengths (its ValueError is pydantic's 422)
            confirm_scale_rs::port::extents_checked(Some(Value::Object(out)))
                .ok()?
                .unwrap_or(Value::Null)
        }
        Ty::Openings => {
            let items = v.as_array()?;
            let mut out = Vec::new();
            for o in items {
                out.push(Value::Object(model(OPENING, o.as_object()?)?));
            }
            Value::Array(out)
        }
        Ty::Edits => {
            // (an edit on the part is kept by `stage_inputs.user_openings`, which draws the stage again -
            // `geometry_check.restage`: through the geometry service, else a form that carries one is Python's)
            let items = v.as_array()?;
            if !items.is_empty() && (items.len() > 200 || !crate::geometry::configured()) {
                return None;
            }
            let mut out = Vec::new();
            for e in items {
                out.push(Value::Object(model(OPENING_EDIT, e.as_object()?)?));
            }
            Value::Array(out)
        }
        Ty::Id => json!(v.as_i64().filter(|n| *n > 0)?),
        Ty::Add => measured_only(v)?,
    };
    Some(got)
}

/// A model's fields as `model_dump()` gives them, every one in declaration order; None for anything Python answers.
fn model(spec: &[Spec], given: &Map<String, Value>) -> Option<Form> {
    let mut out = Map::new();
    for (name, ty, nullable, default) in spec {
        let v = match given.get(*name) {
            Some(v) => field(*ty, *nullable, v, name)?,
            None => (*default)?(),
        };
        out.insert((*name).to_owned(), v);
    }
    Some(out)
}

/// A value holding a dict keyed `$...` (a marker for a value serde does not hold, or the user's own dict that reads
/// like one): Python's.
fn marked(v: &Value) -> bool {
    match v {
        Value::Object(m) => m.keys().any(|k| k.starts_with('$')) || m.values().any(marked),
        Value::Array(items) => items.iter().any(marked),
        _ => false,
    }
}

/// A JSON content type, as FastAPI reads a body.
fn json_body(content_type: Option<&str>) -> bool {
    let ctype = content_type
        .and_then(|v| v.split(';').next())
        .unwrap_or("")
        .trim_matches([' ', '\t'])
        .to_ascii_lowercase();
    match ctype.split_once('/') {
        Some((main, sub)) if !sub.contains('/') => {
            main == "application" && (sub == "json" || sub.ends_with("+json"))
        }
        _ => false,
    }
}

/// `ConfirmIn` from the request's body, as the endpoint receives it; None for any body Python answers.
fn confirm_in(content_type: Option<&str>, bytes: &[u8]) -> Option<Form> {
    if !json_body(content_type) {
        return None;
    }
    let doc = stored_json::loads_for_ports(bytes)?;
    if marked(&doc) {
        return None;
    }
    model(CONFIRM_IN, doc.as_object()?)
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

/// `d.get(name)` of a value Python holds as a dict; Python's when it is none (an `AttributeError` there).
fn get(d: &Value, name: &str) -> R<Value> {
    match stored_json::dict(d) {
        Some(m) => Ok(m.get(name).cloned().unwrap_or(Value::Null)),
        None => Err(Stop::Python(format!(
            "`.get({name:?})` of a value that is no dict"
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

async fn served(_route: &str, params: HashMap<String, String>, req: Request) -> Response {
    // the `uuid.UUID` path parameter as FastAPI reads it (one it refuses is Python's: its 422 lists the body's too)
    let canonical = crate::validation::path_uuids(&params, &["session_id"]).ok();
    let Some(sid) = canonical
        .as_ref()
        .and_then(|p| p.get("session_id"))
        .and_then(|s| uuid::Uuid::parse_str(s).ok())
    else {
        return to_python(req).await;
    };
    if auth::left_to_python(req.headers()) {
        return to_python(req).await;
    }
    let (parts, body) = req.into_parts();
    let Ok(bytes) = axum::body::to_bytes(body, 16 * 1024 * 1024).await else {
        return python_api::json(
            StatusCode::PAYLOAD_TOO_LARGE,
            &json!({ "detail": "body too large" }),
        );
    };
    let form = confirm_in(
        parts
            .headers
            .get("content-type")
            .and_then(|v| v.to_str().ok()),
        &bytes,
    );
    let asked = Asked {
        method: parts.method.clone(),
        uri: parts.uri.clone(),
        headers: parts.headers.clone(),
        bytes: bytes.clone(),
    };
    let req = Request::from_parts(parts, axum::body::Body::from(bytes));
    let sid_text = sid.hyphenated().to_string();
    let Some(form) = form else {
        eprintln!(
            "geometry confirm: left to Python - session={sid_text}: a body pydantic refuses or converts"
        );
        return to_python(req).await;
    };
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
/// not Opus's, its upload's converter fixed the unit (`gh.ensure_fixed_unit` writes first), or a column holds a shape
/// this glue does not read as Python does.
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
    // `intake_formats.unit_fixing_format(suffix)`: the formats whose converter fixes the unit are whole thermal
    // models, none of the generic check's (a superset is left to Python: the stored suffix or its last dotted part)
    if let Some(hint) = owner
        .source
        .as_ref()
        .and_then(|s| s.get("suffix_hint"))
        .and_then(Value::as_str)
    {
        // (only a plain `.ext`, as the upload writes it: `str.strip()` and `PurePosixPath(...).suffix` read anything
        // else - a slash, a control character - their own way, so such a hint is Python's)
        let plain = hint.strip_prefix('.').is_some_and(|ext| {
            !ext.is_empty()
                && ext
                    .chars()
                    .all(|c| c.is_ascii_alphanumeric() || c == '_' || c == '-')
        });
        if !plain {
            // (an empty hint too: the suffix is then read off the file's name)
            return Err("an upload suffix read only by Python".into());
        }
        let hint = hint.to_ascii_lowercase();
        if !intake_formats_rs::port::generic_check(hint, String::new()).unwrap_or(false) {
            return Err("a converter that fixes the unit (ensure_fixed_unit)".into());
        }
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
    let interpretation = interpretation(p, session).await.map_err(Stop::Python)?;
    form["unit_fixed"] = json!(false);
    form["unit_fixed_reason"] = json!("");
    let edits = (form["opening_edits"].clone(), form["scale_to_m"].clone());
    let (ready, cancel) =
        match settle(sid_text, form, interpretation, renamed, session, owner).await? {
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
    let stage = python(fea_check_rs::port::stage_route(
        Some(check.clone()),
        messages.clone(),
        Some(opus.clone()),
    ))?;
    let fea_words = json!(stage == json!("fea"));
    let held_now = |check: &Value| {
        python(confirmation_holds_rs::port::preview_hold(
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
    let fea = python(fea_check_rs::port::stage_route(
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
    if check_mode == "fea" {
        let facts = or(get(&check, "facts")?, json!({}));
        let live = matches!(get(&check, "status")?.as_str(), Some("pending" | "scouted"));
        let blocked = items(&python(fea_check_rs::port::blocker(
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
        let asm = python(fea_check_rs::port::assembly_view(Some(facts.clone()), None))?;
        let (parts, joints) = if truthy(&asm) {
            let words = python(fea_check_rs::port::parts_words(Some(asm.clone())))?;
            let joints = python(fea_check_rs::port::joints_words(get(&asm, "interfaces")?))?;
            (or(words, json!("several parts")), joints)
        } else {
            (json!(""), json!(""))
        };
        form["parts_summary"] = parts;
        form["joints_summary"] = joints;
        form["parts_apart"] = json!(python(confirmation_records_rs::port::parts_apart(given(
            &asm
        )))?);
        // `surface_check.view(facts, None, live)`: a surface file, or one whose surface reading is still to come, is
        // settled a shell (shell_elements and the model's mix, not read here): Python's
        let surface = python(fea_check_rs::port::surface::reading_pending(&facts, live))?
            || python(fea_check_rs::port::surface::is_surface(
                &facts,
                &Value::Null,
            ))?;
        if surface {
            return Err(Stop::Python("a surface file's shell settle".into()));
        }
        // `shell_check.settle(None)`: a solid, nothing picked, said in no words
        cancel = true;
        form["fea_mesh_as"] = json!("solid");
        form["fea_mix_summary"] = json!("");
        form["fea_shell_thickness_mm"] = Value::Null;
        form["fea_mesh_as_picked"] = json!("");
        form["mesh_as_summary"] = json!("");
        let proposed = or(get(&check, "proposal")?, json!({}));
        form["input_kind"] = json!("solid-body");
        form["flow"] = Value::Null;
        form["openings"] = json!([]);
        form["seed_point_mm"] = Value::Null;
        form["flow_axis"] = Value::Null;
        form["extents"] = Value::Null;
        form["grounded"] = json!(false);
        form["size_mm"] = or(form["size_mm"].clone(), get(&proposed, "size_mm")?);
        let scale = or(form["scale_to_m"].clone(), get(&proposed, "scale_to_m")?);
        form["scale_to_m"] = if truthy(&scale) {
            scale
        } else {
            get(&facts, "scale_to_m")?
        };
        form["bodies"] = python(fea_check_rs::port::body_count(Some(facts.clone())))?;
        form["clean_summary"] = python(fea_check_rs::port::declared_clean(
            Some(facts),
            None,
            Some(json!(true)),
        ))?;
    } else if check_mode == "thermal" {
        let fields = python(confirmation_records_rs::port::thermal_fields(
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
    let answer = items(&python(confirmation_words_rs::port::leak_closing_answer(
        given(&leaks),
        given(&form["close_leaks_mm"]),
    ))?);
    form["close_leaks_mm"] = answer.first().cloned().unwrap_or(Value::Null);
    form["leaks_summary"] = answer.get(1).cloned().unwrap_or(Value::Null);
    // what the stage showed: the record as stored unless `served_for_opus` would draw a check not named yet again
    let facts = get(check, "facts")?;
    let as_stored = truthy(&get(check, "named")?)
        || stored_json::dict(&facts).is_none()
        || stored_json::dict(&get(check, "proposal")?).is_none()
        || get(&facts, "check_mode")? == json!("thermal")
        || !get(check, "opus_stage")?.is_null();
    if !as_stored {
        return Err(Stop::Python("served_for_opus draws the check again".into()));
    }
    let proposal = given(&get(check, "proposal")?);
    let body = Value::Object(form.clone());
    let setup = python(confirmation_words_rs::port::setup_said_data(
        body.clone(),
        proposal.clone(),
    ))?;
    let said = python(confirmation_words_rs::port::check_said_data(body, proposal))?;
    form["setup_said"] = setup;
    form["check_said"] = said;
    if form["input_kind"] == json!("solid-assembly") && !truthy(&form["regions"]) {
        let names = python(confirmation_records_rs::port::source_regions(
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
    let corrected = python(confirmation_records_rs::port::unit_corrected(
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
            .and_then(|m| model(CONFIRM_IN, m))
            .ok_or_else(|| Stop::Python("the form re-read in the unit".into()))?;
    }
    let in_force = python(confirmation_records_rs::port::unit_in_force(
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
        let lengths = items(&python(confirm_scale_rs::port::stored_lengths(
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
    let message = python(confirmation_words_rs::port::declared_message(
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
    Ok(Some(json!({
        "interpretation_id": id.hyphenated().to_string(),
        "geometry_source_id": source.hyphenated().to_string(),
        "unit": unit,
        "scale_to_metres": scale,
        "basis": basis,
        "evidence": evidence.unwrap_or_default(),
    })))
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

/// `gh.record_unit`'s interpretation: the owner's user-confirmed one for this upload and unit (`find`, the unique
/// constraint's own key), else a new one. Its id.
async fn record_unit(
    tx: &mut sqlx::Transaction<'_, sqlx::Postgres>,
    p: &auth::Principal,
    source: Option<uuid::Uuid>,
    unit: &str,
) -> Result<uuid::Uuid, String> {
    let same_source = if source.is_some() {
        "geometry_interpretations.geometry_source_id = $2"
    } else {
        "geometry_interpretations.geometry_source_id IS NULL AND $2::uuid IS NULL"
    };
    let found: Vec<uuid::Uuid> = sqlx::query_scalar(&format!(
        "SELECT geometry_interpretations.id FROM geometry_interpretations WHERE \
         geometry_interpretations.owner_id = $1 AND {same_source} AND geometry_interpretations.unit = $3 \
         AND geometry_interpretations.basis = 'user_confirmed'"
    ))
    .bind(&p.owner_id)
    .bind(source)
    .bind(unit)
    .fetch_all(&mut **tx)
    .await
    .map_err(|e| e.to_string())?;
    match found.as_slice() {
        [id] => return Ok(*id),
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
    let id = uuid::Uuid::new_v4();
    sqlx::query(
        "INSERT INTO geometry_interpretations (id, owner_id, organization_id, geometry_source_id, unit, \
         scale_to_metres, basis, evidence) VALUES ($1, $2, $3, $4, $5, $6, 'user_confirmed', \
         'confirmed on the geometry stage')",
    )
    .bind(id)
    .bind(&p.owner_id)
    .bind(org)
    .bind(source)
    .bind(unit)
    .bind(scale)
    .execute(&mut **tx)
    .await
    .map_err(|e| e.to_string())?;
    Ok(id)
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
