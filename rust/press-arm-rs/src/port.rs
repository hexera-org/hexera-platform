//! The Rust port of `src/meshpipeline/agents/intake/press_arm.py`: the plan card's Proceed on a part Opus owns,
//! between the card and the job, with the clock and the new ids handed in. What approval.py holds itself
//! (engineer_payload, create_at, rearm_at and its constants) the caller computes with approval-rs and hands in.

#![forbid(unsafe_code)]

use admission_token_rs::port::{
    approved_intent_canonical_data, canonical_payload, fingerprint, num, truthy,
};
use engine_selection_rs::port::select_from_structured_input_at;
use num_bigint::BigInt;
use serde_json::{Value, json};
use turn_rs::port::dicts::{dict_value, get_in, items_of, iterate, py_type};
use turn_rs::port::{at, int, number, py_int};

type Items = Vec<(Value, Value)>;

/// `{**v}`: a mapping's items, or Python's TypeError.
fn spread(v: &Value) -> Result<Items, String> {
    items_of(v).ok_or_else(|| format!("TypeError: '{}' object is not a mapping", py_type(v)))
}

/// `iter(v)`, or Python's TypeError.
fn iter_of(v: &Value) -> Result<Vec<Value>, String> {
    iterate(v).ok_or_else(|| format!("TypeError: '{}' object is not iterable", py_type(v)))
}

/// `dict(v)` for the gate.
fn copied(v: &Value) -> Result<Items, String> {
    iter_of(v)?;
    turn_rs::port::dicts::py_dict(&Some(v.clone()))
}

/// `d[key] = value`: a key already there keeps its place.
fn set(items: &mut Items, key: &str, value: Value) {
    match items.iter_mut().find(|(k, _)| k.as_str() == Some(key)) {
        Some(slot) => slot.1 = value,
        None => items.push((json!(key), value)),
    }
}

/// Python's TypeError for `v["key"]` on what is no mapping.
fn unsubscriptable(v: &Value) -> String {
    match py_type(v) {
        kind @ ("list" | "tuple") => {
            format!("TypeError: {kind} indices must be integers or slices, not str")
        }
        "str" => "TypeError: string indices must be integers, not 'str'".to_owned(),
        kind => format!("TypeError: '{kind}' object is not subscriptable"),
    }
}

/// `payload[key]`, or Python's KeyError.
fn item(items: &Items, key: &str) -> Result<Value, String> {
    let found = items.iter().find(|(k, _)| k.as_str() == Some(key));
    found
        .map(|(_, v)| v.clone())
        .ok_or_else(|| format!("KeyError: '{key}'"))
}

/// `(v or "").strip()` reached: a str, "" for anything falsy, Python's AttributeError for the rest.
fn text(v: &Value) -> Result<String, String> {
    match v {
        Value::String(s) => Ok(s.clone()),
        v if !truthy(v)? => Ok(String::new()),
        v => Err(format!(
            "AttributeError: '{}' object has no attribute 'strip'",
            py_type(v)
        )),
    }
}

/// A field `canonical_payload` already read as a str (or falsy, which reads as none).
fn field(v: &Value) -> Option<String> {
    v.as_str().map(str::to_owned)
}

/// `v + n` for a time and a whole number of seconds: an int stays an int, as in Python.
fn plus(v: &Value, n: f64) -> Result<Value, String> {
    match py_type(v) {
        "int" | "bool" => Ok(int(&(py_int(v)? + BigInt::from(n as i64)))),
        "float" => Ok(num(number(v)? + n)),
        kind @ ("str" | "list" | "tuple") => Err(format!(
            "TypeError: can only concatenate {kind} (not \"int\") to {kind}"
        )),
        kind => Err(format!(
            "TypeError: unsupported operand type(s) for +: '{kind}' and 'int'"
        )),
    }
}

/// Port of `engineer_record_at`: (the confirmed selection, approval.create's keyword arguments for the record).
#[expect(clippy::too_many_arguments, reason = "the original's parameters")]
pub fn engineer_record_at(
    owner_id: String,
    session_id: String,
    payload: Value,
    source_identity: Option<Value>,
    revision: String,
    proposal_msg_count: i64,
    token_id: String,
    selection_now: f64,
    selection_id: String,
) -> Result<Value, String> {
    let fields = items_of(&payload).ok_or_else(|| unsubscriptable(&payload))?;
    let engine = item(&fields, "mesh_engine")?;
    let sel = select_from_structured_input_at(
        text(&engine)?,
        session_id.clone(),
        owner_id.clone(),
        revision.clone(),
        selection_now,
        selection_id,
    )?;
    let purpose = item(&fields, "purpose")?;
    let input_kind = item(&fields, "input_kind")?;
    let dimensionality = item(&fields, "dimensionality")?;
    let patches = item(&fields, "patches")?;
    let engine_params = item(&fields, "engine_params")?;
    let canon = canonical_payload(
        engine.clone(),
        purpose.clone(),
        input_kind.clone(),
        dimensionality.clone(),
        patches.clone(),
        engine_params.clone(),
    )?;
    let fidelity = item(&fields, "mesh_fidelity")?;
    let got = |key: &str| get_in(&payload, key);
    let strict = truthy(&got("requirements_strict")?)?;
    let request_txt = item(&fields, "request_txt")?;
    let intent = approved_intent_canonical_data(
        field(&engine),
        field(&purpose),
        field(&input_kind),
        field(&dimensionality),
        Some(patches),
        Some(engine_params),
        Some(request_txt),
        source_identity,
        None,
        Some(fidelity),
        None,
        None,
        None,
        None,
        None,
        Some(got("requested_extents")?),
        Some(got("reference_length_m")?),
        strict,
        Some(got("flow_axis")?),
    )?;
    let kw = json!({
        "owner_id": owner_id, "session_id": session_id, "selection_id": sel["id"], "token_id": token_id,
        "canonical": canon, "fingerprint": fingerprint(canon.clone())?, "intent_canonical": intent,
        "intent_fingerprint": fingerprint(intent.clone())?, "payload": dict_value(fields), "summary": "",
        "proposal_revision": revision, "proposal_msg_count": proposal_msg_count,
    });
    Ok(json!({ "$tuple": [sel, kw] }))
}

/// Port of `user_count`: `sum(1 for m in messages if isinstance(m, dict) and m.get("role") == "user")`.
pub fn user_count(messages: Value) -> Result<i64, String> {
    let mut n = 0;
    for m in iter_of(&messages)? {
        if items_of(&m).is_some() && get_in(&m, "role")?.as_str() == Some("user") {
            n += 1;
        }
    }
    Ok(n)
}

/// Port of `plan_at_press`: whether the press has a plan to arm.
pub fn plan_at_press(approval: Option<Value>, reopened_key: String) -> Result<bool, String> {
    let approval = approval.unwrap_or_default();
    Ok(truthy(&approval)?
        && truthy(&at(&approval, "payload")?)?
        && !truthy(&at(&approval, &reopened_key)?)?)
}

/// Port of `pressed_gate_at`: the gate with the re-armed plan stamped by the press. `gate` is left as it was.
pub fn pressed_gate_at(
    gate: &mut Value,
    approval: Value,
    rearmed: Value,
    pressed_at: Value,
    selection_now: Value,
) -> Result<Value, String> {
    let mut out = copied(gate)?;
    let mut armed = spread(&rearmed)?;
    set(&mut armed, "pressed_at", pressed_at);
    set(&mut out, "approval", dict_value(armed));
    let sel = item(&out, "selection").unwrap_or_default();
    if items_of(&sel).is_some() {
        let id = get_in(&sel, "id")?;
        // (the state and lifetime a confirmed selection has: engine_selection's own CONFIRMED and CONFIRMED_TTL_S)
        let e = String::new;
        let confirmed = select_from_structured_input_at(e(), e(), e(), e(), 0.0, e())?;
        if truthy(&id)?
            && turn_rs::port::equal(&id, &at(&approval, "selection_id")?)
            && turn_rs::port::equal(&get_in(&sel, "state")?, &confirmed["state"])
        {
            let mut kept = spread(&sel)?;
            let ttl = number(&confirmed["expires_at"])?;
            set(&mut kept, "expires_at", plus(&selection_now, ttl)?);
            set(&mut out, "selection", dict_value(kept));
        }
    }
    Ok(dict_value(out))
}

/// Port of `dispatched_gate_at`: the gate with the approval dispatched to its job. `gate` is left as it was.
pub fn dispatched_gate_at(
    gate: &mut Value,
    snapshot: Value,
    job_id: String,
    now: Value,
    card: Option<Value>,
    status: String,
    card_key: String,
) -> Result<Value, String> {
    let mut out = copied(gate)?;
    let mut approval = spread(&snapshot)?;
    set(&mut approval, "status", json!(status));
    set(&mut approval, "job_id", json!(job_id));
    set(&mut approval, "dispatched_at", now);
    if let Some(card) = card
        && truthy(&card)?
    {
        set(&mut approval, &card_key, card);
    }
    set(&mut out, "approval", dict_value(approval));
    Ok(dict_value(out))
}
