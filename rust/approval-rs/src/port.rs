//! The Rust port of `src/meshpipeline/agents/intake/approval.py`'s approval gate: the user's answer to a summary, the
//! approval snapshot's states, what a new summary changed, and the check that a run is what was approved. The clock and
//! new ids are given (`now`, `new_id`); the database transaction stays Python.

#![forbid(unsafe_code)]

use std::sync::OnceLock;

use admission_rules_rs::port::py_int;
use admission_token_rs::port::{
    approved_intent_canonical_data, canonical_payload, fingerprint, num, py_float, truthy,
};
use engine_selection_rs::port::{expired, state};
use engine_text_rs::port::{compile, found, translate};
use fancy_regex::Regex;
use num_bigint::BigInt;
use patch_names_rs::port::casefold;
use serde_json::{Map, Value, json};
use turn_rs::port::py_str;
use unit_clarification_rs::port::{self as uc, get_in, items_of, lower, py_type};
use vocabulary_rs::port::{engine_spellings, engines_named_in, str_or_empty};

const APPROVAL_TTL_S: f64 = 1800.0;
const AWAITING: &str = "awaiting_confirmation";
const INVALIDATED: &str = "invalidated";
const DISPATCHED: &str = "dispatched";
const EXPECTED: &str = "expected_confirmation_msg_count";
const CHANGE_WORDS: &str = "make change set switch increase decrease raise lower add remove drop refine finer coarser \
    instead rather replace move rename turn enable disable include exclude more less fewer bigger smaller larger \
    different another other try redo edit";
const PROCEED_ASKS: [&str; 4] = [
    "Here's the plan. Tell me any mesh requirements here, then press Proceed on the card.",
    "Here's the repair plan. Press Proceed on the card to start it.",
    "Here's the plan. Tell me any mesh requirements here, then say go or press Proceed.",
    "Here's the repair plan. Say go or press Proceed.",
];
const ENGINEER_REQUEST: &str = concat!(
    "The mesh the AI mesh engineer planned with the user in the chat, as on the card the user pressed ",
    "Proceed on. The engineer builds that plan from its own record of the conversation."
);
const ENGINEER_BRIEF: &str = concat!(
    "Acceptance: a valid mesh of the uploaded part as planned, the engineer's own checks passed, no ",
    "fatal defects."
);
const CHANGE_LABELS: [(&str, &str); 8] = [
    ("mesh_engine", "engine"),
    ("purpose", "purpose"),
    ("input_kind", "input"),
    ("dimensionality", "dimensions"),
    ("mesh_fidelity", "detail level"),
    ("requested_extents", "domain size"),
    ("reference_length_m", "reference length"),
    ("flow_axis", "flow direction"),
];
const REPAIR_ONLY_ACCEPTED: &str = "We'll repair your CAD and give you a fixed STEP file.";
const CHOICES: [&str; 3] = ["meshing", "standalone", "off"];

// ------------------------------------------------------------------------------------------------
// Python's values

fn space(c: char) -> bool {
    c.is_whitespace() || ('\u{1C}'..='\u{1F}').contains(&c)
}

/// `str(v or "").strip()`.
fn word(v: &Value) -> Result<String, String> {
    Ok(str_or_empty(v)?.trim_matches(space).to_owned())
}

/// A dict's items, or Python's AttributeError for `v.<attribute>`.
fn items(v: &Value, attribute: &str) -> Result<Vec<(Value, Value)>, String> {
    items_of(v).ok_or_else(|| {
        format!(
            "AttributeError: '{}' object has no attribute '{attribute}'",
            py_type(v)
        )
    })
}

/// `v.get(key)`: the value when the key is there.
fn held(v: &Value, key: &str) -> Result<Option<Value>, String> {
    Ok(items(v, "get")?
        .into_iter()
        .find(|(k, _)| k.as_str() == Some(key))
        .map(|(_, x)| x))
}

fn get(v: &Value, key: &str) -> Result<Value, String> {
    Ok(held(v, key)?.unwrap_or_default())
}

/// `v[key]`.
fn index(v: &Value, key: &str) -> Result<Value, String> {
    if items_of(v).is_some() {
        return held(v, key)?.ok_or_else(|| format!("KeyError: '{key}'"));
    }
    Err(match py_type(v) {
        "str" => "TypeError: string indices must be integers, not 'str'".into(),
        kind @ ("list" | "tuple") => {
            format!("TypeError: {kind} indices must be integers or slices, not str")
        }
        kind => format!("TypeError: '{kind}' object is not subscriptable"),
    })
}

fn plain(items: Vec<(Value, Value)>) -> Result<Map<String, Value>, String> {
    let mut out = Map::new();
    for (k, v) in items {
        let k = k
            .as_str()
            .ok_or("NotImplementedError: a dict key that is no str")?;
        out.insert(k.to_owned(), v);
    }
    Ok(out)
}

/// `{**v, ...}`, before the new keys.
fn spread(v: &Value) -> Result<Map<String, Value>, String> {
    plain(
        items_of(v)
            .ok_or_else(|| format!("TypeError: '{}' object is not a mapping", py_type(v)))?,
    )
}

/// `{k: x for k, x in v.items() if k not in dropped}`.
fn without(v: &Value, dropped: &[&str]) -> Result<Map<String, Value>, String> {
    let kept = items(v, "items")?
        .into_iter()
        .filter(|(k, _)| !k.as_str().is_some_and(|k| dropped.contains(&k)));
    plain(kept.collect())
}

fn int(n: BigInt) -> Value {
    i64::try_from(&n).map_or_else(|_| json!({ "$int": n.to_string() }), |n| json!(n))
}

/// `int(v.get(key, default)) + 1`.
fn next(v: &Value, key: &str, default: i64) -> Result<Value, String> {
    Ok(int(py_int(&held(v, key)?.unwrap_or(json!(default)))? + 1))
}

/// `int(v.get(key, 0) or 0) + 1`.
fn count(v: &Value, key: &str) -> Result<Value, String> {
    let n = get(v, key)?;
    Ok(int(if truthy(&n)? {
        py_int(&n)?
    } else {
        BigInt::ZERO
    } + 1))
}

/// `a == b` of two values: numbers by value (a bool is one), dicts whatever their order.
fn equal(a: &Value, b: &Value) -> bool {
    let number = |v: &Value| matches!(py_type(v), "int" | "float" | "bool");
    if number(a) && number(b) {
        let whole = |v: &Value| py_int(v).ok().filter(|_| py_type(v) != "float");
        let float = |v: &Value| measured_setup_rs::port::float(v).or_else(|| py_float(v).ok());
        return match (whole(a), whole(b)) {
            (Some(x), Some(y)) => x == y,
            _ => float(a).is_some_and(|x| float(b) == Some(x)),
        };
    }
    if let (Some(x), Some(y)) = (items_of(a), items_of(b)) {
        let same = |(k, v): &(Value, Value)| y.iter().any(|(l, w)| equal(k, l) && equal(v, w));
        return x.len() == y.len() && x.iter().all(same);
    }
    match (uc::iterate(a), uc::iterate(b)) {
        (Some(x), Some(y)) if py_type(a) == py_type(b) && !a.is_string() => {
            x.len() == y.len() && x.iter().zip(&y).all(|(p, q)| equal(p, q))
        }
        _ => a == b,
    }
}

fn verdict(why: &str) -> Value {
    json!({ "$tuple": [why.is_empty(), why] })
}

// ------------------------------------------------------------------------------------------------
// the user's answer

fn asks_of_themselves(low: &str) -> bool {
    static R: OnceLock<Regex> = OnceLock::new();
    let pattern = r"\b(?:should|do|does|must)\s+i\b|\bi\s+(?:need|have)\s+to\b";
    found(R.get_or_init(|| compile(&translate(pattern, false))), low)
}

fn turns_something(low: &str) -> bool {
    static R: OnceLock<Regex> = OnceLock::new();
    let pattern = r"\bturn(?:s|ed)?\s+(?:\w+\s+){0,2}(?:on|off|up|down)\b";
    found(R.get_or_init(|| compile(&translate(pattern, false))), low)
}

/// Port of `is_question`: whether the answer to a summary only asks something about it.
pub fn is_question(message: String, engine: String) -> Result<bool, String> {
    if !message.contains('?') {
        return Ok(false);
    }
    let low = casefold(&message);
    let mut words = low
        .split(|c: char| !c.is_ascii_lowercase())
        .filter(|w| !w.is_empty())
        .peekable();
    if words.peek().is_none()
        || !engines_named_in(message, lower(engine.trim_matches(space)))?.is_empty()
    {
        return Ok(false);
    }
    if asks_of_themselves(&low) {
        return Ok(true);
    }
    let changes =
        |w: &str| CHANGE_WORDS.split(' ').any(|c| c == w) && (w != "turn" || turns_something(&low));
    Ok(!words.any(changes))
}

/// Port of `classify`: the user's answer to a summary - "approve", "ambiguous", "question" or "correction".
pub fn classify(message: String, engine: String) -> Result<String, String> {
    let mut named = Vec::new();
    if !engine.is_empty() {
        let spellings = uc::iterate(&engine_spellings(engine.clone())?).unwrap_or_default();
        let spellings: Vec<&str> = std::iter::once(engine.as_str())
            .chain(spellings.iter().filter_map(Value::as_str))
            .collect();
        named.extend(
            spellings
                .iter()
                .flat_map(|s| ["the", "an", "a"].map(|art| format!("{art} {s}"))),
        );
        named.extend(spellings.iter().map(|s| (*s).to_owned()));
    }
    let reading = consent_rs::port::reading(message.clone(), Some(json!({ "$tuple": named })))?;
    if reading == "approve" || reading == "ambiguous" {
        return Ok(reading);
    }
    Ok(if is_question(message, engine)? {
        "question"
    } else {
        "correction"
    }
    .to_owned())
}

/// Port of `ends_with_proceed_ask`.
pub fn ends_with_proceed_ask(text: Value) -> Result<bool, String> {
    let text = str_or_empty(&text)?;
    Ok(PROCEED_ASKS
        .iter()
        .any(|line| text.trim_end_matches(space).ends_with(line)))
}

// ------------------------------------------------------------------------------------------------
// the snapshot

/// Port of `create_at`.
#[expect(clippy::too_many_arguments, reason = "the original's parameters")]
pub fn create_at(
    owner_id: String,
    session_id: String,
    selection_id: String,
    token_id: String,
    canonical: Value,
    fingerprint: String,
    payload: Value,
    summary: String,
    proposal_revision: String,
    proposal_msg_count: i64,
    intent_canonical: Option<Value>,
    intent_fingerprint: String,
    now: f64,
    new_id: String,
) -> Result<Value, String> {
    let intent = intent_canonical.unwrap_or_default();
    Ok(json!({
        "id": new_id, "owner": owner_id, "session": session_id, "selection_id": selection_id, "token_id": token_id,
        "canonical": canonical, "fingerprint": fingerprint,
        "intent_canonical": if truthy(&intent)? { intent } else { json!({}) }, "intent_fingerprint": intent_fingerprint,
        "payload": payload, "summary": summary, "proposal_revision": proposal_revision,
        "proposal_msg_count": proposal_msg_count, EXPECTED: int(BigInt::from(proposal_msg_count) + 1),
        "created_at": num(now), "expires_at": num(now + APPROVAL_TTL_S), "status": AWAITING,
    }))
}

/// Port of `engineer_payload`: the payload of a plan made before the intake's plan step.
pub fn engineer_payload(
    route: String,
    domain: String,
    patches: Option<Value>,
    through: bool,
    input_kind: String,
) -> Result<Value, String> {
    let domain = if domain.is_empty() {
        "the uploaded part"
    } else {
        &domain
    };
    let (purpose, kind, engine) = match (route.as_str(), through) {
        ("cfd", true) if input_kind.trim_matches(space).is_empty() => {
            return Err(
                "ValueError: flow through a part needs the input kind the part check confirmed"
                    .into(),
            );
        }
        ("cfd", true) => ("internal_cfd", input_kind.as_str(), "bodyfit"),
        ("cfd", false) => ("external_cfd", "body-surface", "bodyfit"),
        _ => ("structural", "solid-body", "gmsh"),
    };
    let flow = engine == "bodyfit";
    // `list(patches or [])`, read only for a flow
    let patches = patches.filter(|_| flow).unwrap_or_default();
    let all = if truthy(&patches)? {
        uc::iterate(&patches)
    } else {
        Some(Vec::new())
    };
    let patches =
        all.ok_or_else(|| format!("TypeError: '{}' object is not iterable", py_type(&patches)))?;
    let mut out = json!({
        "domain": domain.chars().take(120).collect::<String>(), "request_txt": ENGINEER_REQUEST,
        "review_brief_txt": ENGINEER_BRIEF, "dimensionality": "3D", "mesh_fidelity": "standard",
        "engine_source": "suggested_confirmed", "purpose": purpose, "input_kind": kind, "mesh_engine": engine,
        "engine_params": if flow { json!({}) } else { json!({ "element_order": "2" }) },
        "patches": patches,
    });
    if flow {
        out["requirements_strict"] = json!(false);
    }
    Ok(out)
}

/// Port of `is_live_at`.
pub fn is_live_at(approval: Option<Value>, now: f64) -> Result<bool, String> {
    let approval = approval.unwrap_or_default();
    if !truthy(&approval)? || get(&approval, "status")? != AWAITING {
        return Ok(false);
    }
    let expires = held(&approval, "expires_at")?.unwrap_or(json!(0));
    let kind = py_type(&expires);
    if !matches!(kind, "float" | "int" | "bool") {
        return Err(format!(
            "TypeError: '<=' not supported between instances of 'float' and '{kind}'"
        ));
    }
    Ok(measured_setup_rs::port::float(&expires).is_some_and(|at| now <= at))
}

/// Port of `verify_at`: (whether this answer may start the run, why not).
pub fn verify_at(
    approval: Option<Value>,
    owner_id: String,
    session_id: String,
    selection: Option<Value>,
    user_msg_count: i64,
    now: f64,
) -> Result<Value, String> {
    let (approval, selection) = (approval.unwrap_or_default(), selection.unwrap_or_default());
    let is = |key: &str, want: &str| -> Result<bool, String> { Ok(get(&approval, key)? == want) };
    let why = if !truthy(&approval)? {
        "there is nothing awaiting your approval"
    } else if is("status", DISPATCHED)? {
        "that configuration has already been dispatched"
    } else if !is("status", AWAITING)? {
        "that configuration is no longer awaiting approval"
    } else if !is("owner", &owner_id)? || !is("session", &session_id)? {
        "that configuration belongs to a different session or owner"
    } else if expired(&approval, now)? {
        "that summary has expired - I will re-check and show you a fresh one"
    } else if state(&selection, now)? != "confirmed_selection" {
        "the engine selection behind that summary is no longer confirmed"
    } else if !equal(&get(&approval, "selection_id")?, &get(&selection, "id")?) {
        "the engine changed after that summary was shown"
    } else if py_int(&held(&approval, EXPECTED)?.unwrap_or(json!(-1)))?
        != BigInt::from(user_msg_count)
    {
        concat!(
            "that summary is stale - you have said something else since, so I will ",
            "re-check and show you a fresh one"
        )
    } else {
        ""
    };
    Ok(verdict(why))
}

/// Port of `defer`: the snapshot waits for one message more.
pub fn defer(approval: Option<Value>) -> Result<Option<Value>, String> {
    let approval = approval.unwrap_or_default();
    if !truthy(&approval)? {
        return Ok(None);
    }
    let mut out = spread(&approval)?;
    out.insert(EXPECTED.into(), next(&approval, EXPECTED, 0)?);
    out.insert(
        "deferred_count".into(),
        next(&approval, "deferred_count", 0)?,
    );
    Ok(Some(Value::Object(out)))
}

/// Port of `invalidate_at`.
pub fn invalidate_at(
    approval: Option<Value>,
    reason: String,
    now: f64,
) -> Result<Option<Value>, String> {
    let approval = approval.unwrap_or_default();
    if !truthy(&approval)? {
        return Ok(None);
    }
    let mut out = spread(&approval)?;
    out.insert("status".into(), json!(INVALIDATED));
    out.insert("invalidated_reason".into(), json!(reason));
    out.insert("invalidated_at".into(), num(now));
    Ok(Some(Value::Object(out)))
}

/// Port of `part_reopened`.
pub fn part_reopened(approval: Option<Value>) -> Result<Option<Value>, String> {
    let held = approval.clone().unwrap_or_default();
    if !truthy(&get_in(&held, "payload")?)? {
        return Ok(approval);
    }
    let mut out = spread(&held)?;
    out.insert("part_reopened".into(), json!(true));
    Ok(Some(Value::Object(out)))
}

/// Port of `revivable_at`: whether the summary this turn's message withdrew may stand again.
pub fn revivable_at(
    approval: Option<Value>,
    user_msg_count: i64,
    now: f64,
) -> Result<bool, String> {
    let approval = approval.unwrap_or_default();
    if !truthy(&approval)? || get(&approval, "status")? != INVALIDATED {
        return Ok(false);
    }
    if !str_or_empty(&get(&approval, "invalidated_reason")?)?.starts_with("user replied with a ") {
        return Ok(false);
    }
    let expires = get(&approval, "expires_at")?;
    if now
        > if truthy(&expires)? {
            py_float(&expires)?
        } else {
            0.0
        }
    {
        return Ok(false);
    }
    Ok(py_int(&held(&approval, EXPECTED)?.unwrap_or(json!(-1)))? == BigInt::from(user_msg_count))
}

/// Port of `revive`: a withdrawn summary stands again.
pub fn revive(approval: Value, user_msg_count: i64) -> Result<Value, String> {
    let mut out = without(&approval, &["invalidated_reason", "invalidated_at"])?;
    out.insert("status".into(), json!(AWAITING));
    out.insert(EXPECTED.into(), int(BigInt::from(user_msg_count) + 1));
    out.insert("revived_count".into(), count(&approval, "revived_count")?);
    Ok(Value::Object(out))
}

/// Port of `rearm_at`: the plan offered again, with no trace of a run.
pub fn rearm_at(
    approval: Value,
    user_msg_count: i64,
    now: f64,
    new_id: String,
) -> Result<Value, String> {
    let mut out = without(
        &approval,
        &[
            "job_id",
            "invalidated_reason",
            "invalidated_at",
            "dispatched_at",
            "approved_at",
        ],
    )?;
    out.insert("id".into(), json!(new_id));
    out.insert("status".into(), json!(AWAITING));
    out.insert("created_at".into(), num(now));
    out.insert("expires_at".into(), num(now + APPROVAL_TTL_S));
    out.insert(EXPECTED.into(), int(BigInt::from(user_msg_count) + 1));
    out.insert("rearmed_count".into(), count(&approval, "rearmed_count")?);
    Ok(Value::Object(out))
}

// ------------------------------------------------------------------------------------------------
// what changed

fn shown(v: &Value) -> Result<String, String> {
    let joined = |parts: Vec<String>| match parts.join(", ") {
        text if text.is_empty() => "none".to_owned(),
        text => text,
    };
    match py_type(v) {
        "float" => Ok(measured_setup_rs::port::g(
            measured_setup_rs::port::float(v).unwrap_or(f64::NAN),
            6,
        )),
        "list" | "tuple" => {
            let all = uc::iterate(v).unwrap_or_default();
            Ok(joined(all.iter().map(shown).collect::<Result<_, _>>()?))
        }
        "dict" => {
            let mut all: Vec<(String, Value)> = plain(items_of(v).unwrap_or_default())?
                .into_iter()
                .collect();
            all.sort_by(|a, b| a.0.cmp(&b.0));
            let one =
                |(k, x): &(String, Value)| Ok(format!("{} {}", k.replace('_', " "), shown(x)?));
            Ok(joined(all.iter().map(one).collect::<Result<_, String>>()?))
        }
        _ if v.is_null() || v == "" => Ok("none".into()),
        _ => py_str(v),
    }
}

/// `_patch_roles`: each named patch and its role, a repeated name keeping its place and taking the later role.
fn patch_roles(payload: &Value) -> Result<Vec<(String, String)>, String> {
    let patches = get(payload, "patches")?;
    let all = if truthy(&patches)? {
        uc::iterate(&patches)
    } else {
        Some(Vec::new())
    };
    let mut out: Vec<(String, String)> = Vec::new();
    for p in
        all.ok_or_else(|| format!("TypeError: '{}' object is not iterable", py_type(&patches)))?
    {
        if items_of(&p).is_none() || word(&get(&p, "name")?)?.is_empty() {
            continue;
        }
        let (name, role) = (word(&get(&p, "name")?)?, get(&p, "role")?);
        let role = word(&if truthy(&role)? {
            role
        } else {
            get(&p, "type")?
        })?;
        match out.iter_mut().find(|(n, _)| *n == name) {
            Some(slot) => slot.1 = role,
            None => out.push((name, role)),
        }
    }
    Ok(out)
}

/// Port of `changes_between`: what a new summary changed against the one it replaces, in plain words.
pub fn changes_between(
    before: Option<Value>,
    after: Option<Value>,
    limit: i64,
) -> Result<Vec<String>, String> {
    let dict =
        |v: Option<Value>| -> Result<Value, String> { Ok(Value::Object(plain(uc::py_dict(&v)?)?)) };
    let (a, b) = (dict(before)?, dict(after)?);
    let (pa, pb) = (
        dict(Some(get(&a, "engine_params")?))?,
        dict(Some(get(&b, "engine_params")?))?,
    );
    let of = |v: &Value, k: &str| v.get(k).cloned().unwrap_or_default();
    let mut out = Vec::new();
    let switched = !equal(&of(&a, "mesh_engine"), &of(&b, "mesh_engine"));
    let keys: std::collections::BTreeSet<&String> = pa
        .as_object()
        .into_iter()
        .chain(pb.as_object())
        .flat_map(Map::keys)
        .collect();
    for key in keys {
        let (x, y) = (of(&pa, key), of(&pb, key));
        if !(switched && pb.get(key).is_none() || equal(&x, &y)) {
            out.push(format!(
                "{}: {} -> {}",
                key.replace('_', " "),
                shown(&x)?,
                shown(&y)?
            ));
        }
    }
    for (key, label) in CHANGE_LABELS {
        let (x, y) = (of(&a, key), of(&b, key));
        if !equal(&x, &y) && (truthy(&x)? || truthy(&y)?) {
            out.push(format!("{label}: {} -> {}", shown(&x)?, shown(&y)?));
        }
    }
    let (ra, rb) = (patch_roles(&a)?, patch_roles(&b)?);
    let role = |roles: &[(String, String)], n: &str| {
        roles.iter().find(|(m, _)| m == n).map(|(_, r)| r.clone())
    };
    for (n, r) in rb.iter().filter(|(n, _)| role(&ra, n).is_none()) {
        let kind = if r.is_empty() {
            String::new()
        } else {
            format!(" ({r})")
        };
        out.push(format!("{n} added") + &kind);
    }
    out.extend(
        ra.iter()
            .filter(|(n, _)| role(&rb, n).is_none())
            .map(|(n, _)| format!("{n} removed")),
    );
    for (n, was) in &ra {
        if let Some(now) = role(&rb, n).filter(|now| now != was) {
            let said = |r: &str| {
                if r.is_empty() {
                    "no role".to_owned()
                } else {
                    r.to_owned()
                }
            };
            out.push(format!("{n}: {} -> {}", said(was), said(&now)));
        }
    }
    if out.is_empty() && word(&of(&a, "request_txt"))? != word(&of(&b, "request_txt"))? {
        out.push("the written requirements".into());
    }
    let len = i64::try_from(out.len()).unwrap_or(i64::MAX);
    if len > limit {
        let kept = if limit < 0 {
            len.saturating_add(limit).max(0)
        } else {
            limit
        };
        out.truncate(usize::try_from(kept).unwrap_or(usize::MAX));
        out.push(format!("and {} more", i128::from(len) - i128::from(limit)));
    }
    Ok(out)
}

/// Port of `changed_line`.
pub fn changed_line(changes: Vec<String>, since_run: bool) -> Result<String, String> {
    if changes.is_empty() {
        return Ok(String::new());
    }
    let from = if since_run {
        "last run"
    } else {
        "last summary"
    };
    Ok(format!("Changed from the {from}: {}.", changes.join("; ")))
}

// ------------------------------------------------------------------------------------------------
// the run

/// Port of `builder_payload`.
pub fn builder_payload(approval: Value) -> Result<Value, String> {
    Ok(Value::Object(plain(uc::py_dict(&Some(get(
        &approval, "payload",
    )?))?)?))
}

/// Port of `dispatched_card`: the plan card the session's last run was approved with.
pub fn dispatched_card(gate: Value) -> Result<Option<Value>, String> {
    let dict = |v: Value| Some(v).filter(|v| items_of(v).is_some());
    let Some(approval) = dict(gate)
        .map(|g| get(&g, "approval"))
        .transpose()?
        .and_then(dict)
    else {
        return Ok(None);
    };
    let card = get(&approval, "card")?;
    if get(&approval, "status")? != DISPATCHED || items_of(&card).is_none_or(|c| c.is_empty()) {
        return Ok(None);
    }
    let mut out = spread(&card)?;
    out.insert(
        "job_id".into(),
        json!(str_or_empty(&get(&approval, "job_id")?)?),
    );
    Ok(Some(Value::Object(out)))
}

/// Port of `engine_provenance_event`.
pub fn engine_provenance_event(approved: Value) -> Result<Value, String> {
    let engine = lower(&word(&get(&approved, "mesh_engine")?)?);
    let source = lower(&word(&get(&approved, "engine_source")?)?);
    Ok(
        json!({ "type": "engine_provenance", "payload": { "mesh_engine": engine, "engine_source": source } }),
    )
}

/// Port of `payload_mismatch_data`: None when the run is what was approved, else the refusal.
pub fn payload_mismatch_data(
    payload: Value,
    snapshot: Value,
    source_identity: Option<Value>,
) -> Result<Option<Value>, String> {
    let refused = |message: &str| {
        Ok(Some(
            json!({ "status": "inconsistent", "message": message }),
        ))
    };
    let drifted = concat!(
        "Internal consistency error: the approved configuration and the run payload do ",
        "not match. Nothing was started."
    );
    get(&snapshot, "id")?;
    let at = |key: &str| index(&payload, key);
    let canonical = canonical_payload(
        at("mesh_engine")?,
        at("purpose")?,
        at("input_kind")?,
        at("dimensionality")?,
        at("intake_patches")?,
        at("engine_params")?,
    )?;
    if get(&snapshot, "fingerprint")? != fingerprint(canonical)? {
        return refused(drifted);
    }
    let stored = get(&snapshot, "intent_canonical")?;
    let approved = get(&snapshot, "intent_fingerprint")?;
    if !truthy(&approved)? {
        return refused(concat!(
            "Internal consistency error: the approved configuration is incomplete. Nothing was ",
            "started."
        ));
    }
    // canonical_payload has refused a truthy non-str, so what is left that is no str reads as ""
    let text =
        |key: &str| -> Result<Option<String>, String> { Ok(at(key)?.as_str().map(str::to_owned)) };
    let run = approved_intent_canonical_data(
        text("mesh_engine")?,
        text("purpose")?,
        text("input_kind")?,
        text("dimensionality")?,
        Some(at("intake_patches")?),
        Some(at("engine_params")?),
        {
            for key in [
                "requested_mesh_fidelity",
                "effective_mesh_fidelity",
                "mesh_fidelity_source",
                "fidelity_policy_version",
            ] {
                at(key)?;
            }
            Some(at("request_txt")?)
        },
        source_identity,
        None,
        Some(at("requested_mesh_fidelity")?),
        Some(at("effective_mesh_fidelity")?).filter(|v| !v.is_null()),
        Some(at("mesh_fidelity_source")?).filter(|v| !v.is_null()),
        Some(at("fidelity_policy_version")?),
        None,
        None,
        Some(get(&payload, "requested_extents")?),
        Some(get(&payload, "reference_length_m")?),
        truthy(&get(&payload, "requirements_strict")?)?,
        Some(get(&payload, "flow_axis")?),
    )?;
    if approved == fingerprint(run)? {
        return Ok(None);
    }
    // the original names the drifted fields in its log: `set(stored) ... stored.get(k)`
    if truthy(&stored)? && items_of(&stored).is_none() {
        let all = uc::iterate(&stored)
            .ok_or_else(|| format!("TypeError: '{}' object is not iterable", py_type(&stored)))?;
        all.iter().try_for_each(uc::hashable)?;
        get(&stored, "")?;
    }
    refused(drifted)
}

/// Port of `repair_goal_for`: the repair choice a run is dispatched with, or {} for the default.
pub fn repair_goal_for(
    approved: Value,
    confirmed: Value,
    bypass_allowed: bool,
    chosen: Option<String>,
) -> Result<Value, String> {
    let said = lower(&word(&get(&approved, "repair_goal")?)?);
    let mut goal = if CHOICES.contains(&said.as_str()) {
        said.clone()
    } else {
        Some(str_or_empty(&get(&confirmed, "goal")?)?)
            .filter(|g| !g.is_empty())
            .unwrap_or_else(|| "meshing".into())
    };
    if let Some(chosen) = chosen.filter(|c| CHOICES.contains(&c.as_str())) {
        goal = if chosen == "meshing" && said == "standalone" {
            said
        } else {
            chosen
        };
    }
    let bypass =
        truthy(&get(&confirmed, "auto_accept_repairs")?)? && bypass_allowed && goal != "off";
    Ok(match (goal.as_str(), bypass) {
        ("meshing", false) => json!({}),
        (goal, false) => json!({ "goal": goal }),
        (goal, true) => json!({ "goal": goal, "auto_accept_repairs": true }),
    })
}

/// Port of `accepted_line`: the line a dispatched run is answered with.
pub fn accepted_line(
    filename: String,
    job_id: Value,
    repair_goal: Option<Value>,
) -> Result<String, String> {
    let _ = job_id;
    if get_in(&repair_goal.unwrap_or_default(), "goal")? == "standalone" {
        return Ok(format!("{REPAIR_ONLY_ACCEPTED} File: {filename}."));
    }
    Ok(format!("Started the mesh of {filename}."))
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn only_the_expected_answer_starts_the_run() {
        let read = |m: &str| classify(m.into(), "snappy".into()).unwrap();
        assert_eq!(read("yes, go ahead with snappyHexMesh"), "approve");
        assert_eq!(read("which mesher will you use?"), "question");
        assert_eq!(read("could we use cfMesh?"), "correction");
        assert_eq!(
            shown(&json!({"up_stream": 5.0, "b": []})).unwrap(),
            "b none, up stream 5"
        );
        let sel = json!({"id": "e", "state": "confirmed_selection", "expires_at": 99});
        let snap = json!({"status": AWAITING, "owner": "o", "session": "s", "expires_at": 50, "selection_id": "e", EXPECTED: 3});
        let go = |n: i64, now: f64| {
            verify_at(
                Some(snap.clone()),
                "o".into(),
                "s".into(),
                Some(sel.clone()),
                n,
                now,
            )
            .unwrap()
        };
        assert_eq!(go(3, 50.0), verdict(""));
        assert!(go(4, 50.0) != verdict("") && go(3, 50.5) != verdict(""));
    }
}
