//! The Rust port of `src/meshpipeline/agents/intake/admission_token.py`: the fingerprint of what the user approved, so
//! a run cannot change meaning after approval. A fingerprint is the SHA-256 of Python's own
//! `json.dumps(..., sort_keys=True)`, so [`dumps`] writes those bytes exactly. The reference objects cross as their
//! `identity()`; the clock and the new token are given (`now`, `new_id`).

#![forbid(unsafe_code)]

use admission_rules_rs::port::py_int;
use engine_selection_rs::port::{expired, state};
use serde_json::{Map, Value, json};
use sha2::{Digest, Sha256};
use turn_rs::port::py_str;
use unicode_normalization::UnicodeNormalization;
use unit_clarification_rs::port::{self as uc, get_in, items_of, lower, marker, py_type};
use vocabulary_rs::port::str_or_empty;

const TOKEN_TTL_S: f64 = 900.0;
const SELECTED: &str = "selected";
const APPROVED_INTENT_SCHEMA_VERSION: f64 = 5.0;
const FIDELITY_POLICY_VERSION: &str = "3tier-v1";
const TIERS: [&str; 3] = ["draft", "standard", "max"];
const DEFAULT_TIER: &str = "standard";
const TIERS_SHOWN: &str = "['draft', 'standard', 'max']";

// ------------------------------------------------------------------------------------------------
// Python's values

fn space(c: char) -> bool {
    c.is_whitespace() || ('\u{1C}'..='\u{1F}').contains(&c)
}

pub fn truthy(v: &Value) -> Result<bool, String> {
    Ok(vocabulary_rs::port::truthy(v))
}

/// `(v or "").strip()`: Python's AttributeError for a truthy value that is no str.
fn stripped(v: &Value) -> Result<String, String> {
    match v.as_str() {
        Some(s) => Ok(s.trim_matches(space).to_owned()),
        None if !truthy(v)? => Ok(String::new()),
        None => Err(format!(
            "AttributeError: '{}' object has no attribute 'strip'",
            py_type(v)
        )),
    }
}

/// `str(v).strip().lower()`.
fn word(v: &Value) -> Result<String, String> {
    Ok(lower(py_str(v)?.trim_matches(space)))
}

fn repr(v: &Value) -> Result<String, String> {
    let list = str_or_empty(&json!([v]))?;
    Ok(list[1..list.len() - 1].to_owned())
}

/// `iter(v or [])`.
fn items(v: &Value) -> Result<Vec<Value>, String> {
    if !truthy(v)? {
        return Ok(Vec::new());
    }
    uc::iterate(v).ok_or_else(|| format!("TypeError: '{}' object is not iterable", py_type(v)))
}

/// A dict of the user's own keys, as the bindings carry it back.
fn dict_of(items: Vec<(String, Value)>) -> Value {
    uc::dict_value(items.into_iter().map(|(k, x)| (json!(k), x)).collect())
}

/// A dict's items with their keys as str, sorted by key: what `sorted(d)` gives for the dicts JSON holds.
fn sorted_items(v: &Value) -> Result<Vec<(String, Value)>, String> {
    let mut out = Vec::new();
    for (k, x) in items_of(v).unwrap_or_default() {
        match k {
            Value::String(k) => out.push((k, x)),
            k => {
                return Err(format!(
                    "NotImplementedError: a dict key that is no str ({})",
                    py_type(&k)
                ));
            }
        }
    }
    out.sort_by(|a, b| a.0.cmp(&b.0));
    Ok(out)
}

/// `float(v)`, or Python's error.
pub fn py_float(v: &Value) -> Result<f64, String> {
    if let Some(f) = measured_setup_rs::port::float(v) {
        return Ok(f);
    }
    match (marker(v), v) {
        // an int past the bindings' own: its nearest float, or Python's OverflowError
        (Some(("$int", Value::String(s))), _) => {
            let near = s.parse().ok().filter(|f: &f64| f.is_finite());
            near.ok_or_else(|| "OverflowError: int too large to convert to float".into())
        }
        (_, Value::String(_)) => Err(format!(
            "ValueError: could not convert string to float: {}",
            repr(v)?
        )),
        _ => Err(format!(
            "TypeError: float() argument must be a string or a real number, not '{}'",
            py_type(v)
        )),
    }
}

/// `a == b` of two values: numbers exactly by value (a bool is one, NaN equals nothing), dicts whatever their order.
pub fn equal(a: &Value, b: &Value) -> bool {
    let number = |v: &Value| matches!(py_type(v), "int" | "float" | "bool");
    if number(a) && number(b) {
        let float = measured_setup_rs::port::float;
        let whole = |v: &Value| {
            let is = py_type(v) != "float" || float(v).is_some_and(|x| x.fract() == 0.0);
            py_int(v).ok().filter(|_| is)
        };
        return match (whole(a), whole(b)) {
            (None, None) => float(a).is_some_and(|x| float(b) == Some(x)),
            (x, y) => x == y,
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

/// A float as the bindings carry it.
pub fn num(x: f64) -> Value {
    match x {
        x if x.is_nan() => json!({ "$num": "NaN" }),
        x if x.is_infinite() => json!({ "$num": if x > 0.0 { "Infinity" } else { "-Infinity" } }),
        x if x == 0.0 && x.is_sign_negative() => json!({ "$num": "-0" }),
        x => json!(x),
    }
}

// ------------------------------------------------------------------------------------------------
// the fingerprint

fn json_str(t: &str) -> String {
    let mut out = String::from('"');
    for c in t.chars() {
        match c {
            '"' => out.push_str("\\\""),
            '\\' => out.push_str("\\\\"),
            '\n' => out.push_str("\\n"),
            '\r' => out.push_str("\\r"),
            '\t' => out.push_str("\\t"),
            '\u{8}' => out.push_str("\\b"),
            '\u{c}' => out.push_str("\\f"),
            ' '..='~' => out.push(c),
            c => {
                for unit in c.encode_utf16(&mut [0; 2]) {
                    out.push_str(&format!("\\u{unit:04x}"));
                }
            }
        }
    }
    out.push('"');
    out
}

/// `json.dumps(_no_negative_zero(v), sort_keys=True)`: Python's separators, float repr and ASCII escapes, a zero
/// without its sign.
fn dumps(v: &Value) -> Result<String, String> {
    let list = |a: &[Value]| -> Result<String, String> {
        Ok(format!(
            "[{}]",
            a.iter()
                .map(dumps)
                .collect::<Result<Vec<_>, _>>()?
                .join(", ")
        ))
    };
    match (marker(v), v) {
        (Some(("$num", Value::String(s))), _) => Ok(if s == "-0" { "0.0" } else { s }.to_owned()),
        (Some(("$int", Value::String(s))), _) => Ok(s.clone()),
        (Some(("$tuple", Value::Array(a))), _) | (None, Value::Array(a)) => list(a),
        (None, Value::Null) => Ok("null".into()),
        (None, Value::Bool(b)) => Ok(b.to_string()),
        (None, Value::Number(n)) if n.as_f64() == Some(0.0) => {
            Ok(if n.is_f64() { "0.0" } else { "0" }.to_owned())
        }
        (None, Value::Number(_)) => str_or_empty(v),
        (None, Value::String(s)) => Ok(json_str(s)),
        _ if items_of(v).is_some() => {
            let pairs = sorted_items(v)?;
            let one = |(k, x): &(String, Value)| Ok(format!("{}: {}", json_str(k), dumps(x)?));
            Ok(format!(
                "{{{}}}",
                pairs
                    .iter()
                    .map(one)
                    .collect::<Result<Vec<_>, String>>()?
                    .join(", ")
            ))
        }
        _ => Err(format!(
            "TypeError: Object of type {} is not JSON serializable",
            py_type(v)
        )),
    }
}

fn sha256(text: &str) -> String {
    Sha256::digest(text.as_bytes())
        .iter()
        .map(|b| format!("{b:02x}"))
        .collect()
}

/// Port of `fingerprint`.
pub fn fingerprint(canonical: Value) -> Result<String, String> {
    Ok(sha256(&dumps(&canonical)?))
}

/// Port of `approved_request_digest`: the approved wording, whatever its line breaks and spacing.
pub fn approved_request_digest(request_txt: Value) -> Result<String, String> {
    let raw = str_or_empty(&request_txt)?
        .replace("\r\n", "\n")
        .replace('\r', "\n");
    let norm: String = raw.nfc().collect();
    let norm = norm
        .split(space)
        .filter(|w| !w.is_empty())
        .collect::<Vec<_>>()
        .join(" ");
    Ok(if norm.is_empty() { norm } else { sha256(&norm) })
}

/// Port of `revision_of`: the user's messages as one short digest.
pub fn revision_of(messages: Value) -> Result<String, String> {
    let mut users = Vec::new();
    for m in items(&messages)? {
        let Some(fields) = items_of(&m) else { continue };
        if get_in(&m, "role")? == "user" {
            let content = fields.iter().find(|(k, _)| k.as_str() == Some("content"));
            users.push(content.map_or(Ok(String::new()), |(_, c)| py_str(c))?);
        }
    }
    Ok(sha256(&users.join("\0"))[..16].to_owned())
}

// ------------------------------------------------------------------------------------------------
// the approved intent

fn role_of(p: &Value) -> Result<String, String> {
    let role = get_in(p, "role")?;
    stripped(&if truthy(&role)? {
        role
    } else {
        get_in(p, "type")?
    })
}

/// Port of `canonical_payload`: the fields the admission preview decides on, in one order.
pub fn canonical_payload(
    engine: Value,
    purpose: Value,
    input_kind: Value,
    dimensionality: Value,
    patches: Value,
    engine_params: Value,
) -> Result<Value, String> {
    let mut pats = Vec::new();
    for p in items(&patches)?.iter().filter(|p| items_of(p).is_some()) {
        pats.push((stripped(&get_in(p, "name")?)?, role_of(p)?));
    }
    pats.sort();
    let pats: Vec<Value> = pats
        .into_iter()
        .map(|(name, role)| json!({ "name": name, "role": role }))
        .collect();
    Ok(json!({
        "engine": lower(&stripped(&engine)?),
        "purpose": stripped(&purpose)?,
        "input_kind": stripped(&input_kind)?,
        "dimensionality": stripped(&dimensionality)?,
        "patches": pats,
        "engine_params": dict_of(sorted_items(&engine_params)?),
    }))
}

/// Port of `required_output_classes`.
pub fn required_output_classes(engine: Value) -> Result<Vec<String>, String> {
    artifact_policy_rs::port::required_output_classes(engine, None)
}

fn contract<T>(message: String) -> Result<T, String> {
    Err(format!(
        "meshpipeline.pipeline.enums.FidelityContractError: {message}"
    ))
}

/// `enums.canonical_mesh_fidelity`: the tier a preference names, None for none.
fn tier(v: &Value) -> Result<Option<&'static str>, String> {
    if v.is_null() {
        return Ok(None);
    }
    let raw = word(v)?;
    match TIERS.iter().find(|t| **t == raw) {
        Some(t) => Ok(Some(t)),
        None if raw.is_empty() => Ok(None),
        None => contract(format!(
            "mesh detail preference {} is not one of {TIERS_SHOWN}",
            repr(v)?
        )),
    }
}

/// `enums.assert_fidelity_consistent`, for a requested tier already canonical.
fn assert_fidelity_consistent(
    req: Option<&str>,
    eff: &str,
    src: &str,
    policy: &str,
) -> Result<(), String> {
    let shown = |s: Option<&str>| repr(&json!(s));
    if src != "user" && src != "default" {
        return contract(format!(
            "mesh_fidelity_source {} is not user|default",
            shown(Some(src))?
        ));
    }
    if !TIERS.contains(&eff) {
        let first = format!(
            "effective_mesh_fidelity {} is not one of ",
            shown(Some(eff))?
        );
        return contract(first + TIERS_SHOWN);
    }
    if src == "user" && req.is_none() {
        return contract("source=user requires a non-null requested_mesh_fidelity".into());
    }
    if src == "user" && req != Some(eff) {
        let got = format!("(got {} vs {})", shown(Some(eff))?, shown(req)?);
        return contract(format!("source=user requires effective == requested {got}"));
    }
    if src == "default" && req.is_some() {
        return contract(format!(
            "source=default requires a null requested_mesh_fidelity (got {})",
            shown(req)?
        ));
    }
    if src == "default" && eff != DEFAULT_TIER {
        let got = format!("(got {})", shown(Some(eff))?);
        return contract(format!(
            "source=default requires effective == {} {got}",
            shown(Some(DEFAULT_TIER))?
        ));
    }
    if policy != FIDELITY_POLICY_VERSION {
        let (given, held) = (shown(Some(policy))?, shown(Some(FIDELITY_POLICY_VERSION))?);
        let first = format!("fidelity_policy_version {given} is not {held} - the ");
        return contract(first + "default/alias policy changed after this job was approved");
    }
    Ok(())
}

/// `requested_extents` as its stated numbers, by direction, or None when it states none.
fn extents(v: &Value) -> Result<Value, String> {
    if !items_of(v).is_some_and(|d| d.iter().any(|(_, x)| !x.is_null())) {
        return Ok(Value::Null);
    }
    let mut out = Vec::new();
    for (k, x) in sorted_items(v)?.into_iter().filter(|(_, x)| !x.is_null()) {
        out.push((k, num(py_float(&x)?)));
    }
    Ok(dict_of(out))
}

/// The internal-flow openings as declared: what binds each name to the opening it was approved for.
fn port_declaration(patches: &Value) -> Result<Vec<Value>, String> {
    let mut ports = Vec::new();
    for p in items(patches)?.iter().filter(|p| items_of(p).is_some()) {
        let role = role_of(p)?;
        if role != "inlet" && role != "outlet" {
            continue;
        }
        let mut port = Map::new();
        port.insert("name".into(), json!(stripped(&get_in(p, "name")?)?));
        port.insert("role".into(), json!(role));
        for k in [
            "diameter_mm",
            "area_mm2",
            "inner_diameter_mm",
            "outer_diameter_mm",
            "width_mm",
            "height_mm",
        ] {
            port.insert(k.into(), get_in(p, k)?);
        }
        let near = get_in(p, "near_mm")?;
        let near = if matches!(py_type(&near), "list" | "tuple") {
            json!(uc::iterate(&near))
        } else {
            Value::Null
        };
        port.insert("near_mm".into(), near);
        let mut twins = Vec::new();
        for x in items(&get_in(p, "interchangeable_with")?)? {
            twins.push(py_str(&x)?.trim_matches(space).to_owned());
        }
        twins.sort();
        port.insert("interchangeable_with".into(), json!(twins));
        ports.push(port);
    }
    ports.sort_by(|a, b| a["name"].as_str().cmp(&b["name"].as_str()));
    Ok(ports.into_iter().map(Value::Object).collect())
}

/// `geometry_identity`, its references as their identities.
fn geometry_identity(
    revision_id: Option<&str>,
    identities: [Option<Value>; 2],
) -> Result<Value, String> {
    let mut ident = json!({
        "identity_schema_version": 1, "source_id": "", "sha256": "", "size_bytes": 0, "suffix_hint": "",
        "revision_id": revision_id.unwrap_or_default().trim_matches(space),
    });
    for identity in identities.into_iter().flatten() {
        if matches!(py_type(&identity), "bool" | "int" | "float") {
            return Err(format!(
                "TypeError: '{}' object is not iterable",
                py_type(&identity)
            ));
        }
        for (k, v) in uc::py_dict(&Some(identity))? {
            match k.as_str() {
                Some(k) => ident[k] = v,
                None => return Err("NotImplementedError: an identity key that is no str".into()),
            }
        }
    }
    Ok(ident)
}

/// Port of `approved_intent_canonical_data`: everything approved that can change what runs or is delivered.
#[expect(clippy::too_many_arguments, reason = "the original's parameters")]
pub fn approved_intent_canonical_data(
    engine: Option<String>,
    purpose: Option<String>,
    input_kind: Option<String>,
    dimensionality: Option<String>,
    patches: Option<Value>,
    engine_params: Option<Value>,
    request_txt: Option<Value>,
    source_identity: Option<Value>,
    interpretation_identity: Option<Value>,
    requested_mesh_fidelity: Option<Value>,
    effective_mesh_fidelity: Option<Value>,
    mesh_fidelity_source: Option<Value>,
    fidelity_policy_version: Option<Value>,
    geometry: Option<Value>,
    geometry_revision_id: Option<String>,
    requested_extents: Option<Value>,
    reference_length_m: Option<Value>,
    requirements_strict: bool,
    flow_axis: Option<Value>,
) -> Result<Value, String> {
    let patches = patches.unwrap_or_default();
    let base = canonical_payload(
        json!(engine),
        json!(purpose),
        json!(input_kind),
        json!(dimensionality),
        patches.clone(),
        engine_params.unwrap_or_default(),
    )?;
    let req = tier(&requested_mesh_fidelity.unwrap_or_default())?;
    let (eff, src) = match (effective_mesh_fidelity, mesh_fidelity_source) {
        (Some(eff), Some(src)) => (word(&eff)?, word(&src)?),
        _ => (
            req.unwrap_or(DEFAULT_TIER).to_owned(),
            if req.is_some() { "user" } else { "default" }.to_owned(),
        ),
    };
    let policy = str_or_empty(&fidelity_policy_version.unwrap_or_default())?;
    let policy = if policy.is_empty() {
        FIDELITY_POLICY_VERSION
    } else {
        policy.as_str()
    };
    assert_fidelity_consistent(req, &eff, &src, policy)?;

    let mut out = Map::new();
    out.insert("schema_version".into(), json!(5));
    out.extend(base.as_object().cloned().unwrap_or_default());
    let flow_axis = flow_axis.unwrap_or_default();
    let reference = reference_length_m.filter(|v| !v.is_null());
    let rest = json!({
        "requested_mesh_fidelity": req,
        "effective_mesh_fidelity": eff,
        "mesh_fidelity_source": src,
        "fidelity_policy_version": policy,
        "required_outputs": required_output_classes(base["engine"].clone())?,
        "artifact_policy_version": artifact_policy_rs::port::ARTIFACT_POLICY_VERSION,
        "approved_request_digest": approved_request_digest(request_txt.unwrap_or_default())?,
        "requested_extents": extents(&requested_extents.unwrap_or_default())?,
        "reference_length_m": reference.map(|v| py_float(&v).map(num)).transpose()?,
        "flow_axis": if truthy(&flow_axis)? { Some(word(&flow_axis)?) } else { None },
        "requirements_strict": requirements_strict,
        "port_declaration": port_declaration(&patches)?,
        "geometry": match geometry {
            Some(g) => g,
            None => geometry_identity(geometry_revision_id.as_deref(), [source_identity, interpretation_identity])?,
        },
    });
    out.extend(rest.as_object().cloned().unwrap_or_default());
    Ok(Value::Object(out))
}

/// Port of `verify_approved_intent`: whether a stored canonical is this version's and still its fingerprint.
pub fn verify_approved_intent(
    stored_canonical: Value,
    stored_fingerprint: String,
) -> Result<bool, String> {
    let version = get_in(&stored_canonical, "schema_version")?;
    Ok(version.as_f64() == Some(APPROVED_INTENT_SCHEMA_VERSION)
        && fingerprint(stored_canonical)? == stored_fingerprint)
}

/// Port of `execution_fidelity_for`.
pub fn execution_fidelity_for(stored_canonical: Value) -> Result<String, String> {
    let eff = get_in(&stored_canonical, "effective_mesh_fidelity")?;
    let tier = if truthy(&eff)? { tier(&eff)? } else { None };
    Ok(tier.unwrap_or(DEFAULT_TIER).to_owned())
}

// ------------------------------------------------------------------------------------------------
// the preview token

/// Port of `issue_at`.
#[expect(clippy::too_many_arguments, reason = "the original's parameters")]
pub fn issue_at(
    session_id: String,
    owner_id: String,
    revision: String,
    canonical: Value,
    verdict: String,
    mode: String,
    selection_id: String,
    now: f64,
    new_id: String,
) -> Result<Value, String> {
    Ok(json!({
        "token": new_id, "session": session_id, "owner": owner_id, "revision": revision, "selection_id": selection_id,
        "fingerprint": fingerprint(canonical.clone())?, "canonical": canonical, "verdict": verdict, "mode": mode,
        "expires_at": num(now + TOKEN_TTL_S),
    }))
}

fn selection_binding(pending: &Value, selection: &Value, now: f64) -> Result<&'static str, String> {
    if state(selection, now)? != "confirmed_selection" {
        return Ok(concat!(
            "the engine selection backing that preview is no longer confirmed - the user ",
            "must select and confirm an engine again"
        ));
    }
    if !equal(&get_in(pending, "selection_id")?, &get_in(selection, "id")?) {
        return Ok(concat!(
            "the engine selection changed after that preview - re-run ",
            "preview_selected_admission for the confirmed engine"
        ));
    }
    let previewed = get_in(&get_in(pending, "canonical")?, "engine")?;
    if !equal(&previewed, &get_in(selection, "engine")?) {
        return Ok("that preview is for a different engine than the confirmed selection");
    }
    Ok("")
}

/// (whether it holds, why not).
fn verdict(why: &str) -> Value {
    json!({ "$tuple": [why.is_empty(), why] })
}

/// Port of `verify_for_submit_at`: whether the preview authorizes exactly this submission.
#[expect(clippy::too_many_arguments, reason = "the original's parameters")]
pub fn verify_for_submit_at(
    pending: Option<Value>,
    token: String,
    session_id: String,
    owner_id: String,
    revision: String,
    submitted_canonical: Value,
    selection: Option<Value>,
    now: f64,
) -> Result<Value, String> {
    let (pending, selection) = (pending.unwrap_or_default(), selection.unwrap_or_default());
    let is = |key: &str, want: &str| -> Result<bool, String> { Ok(get_in(&pending, key)? == want) };
    let why = if !truthy(&pending)? || token.is_empty() {
        concat!(
            "no admission preview authorizes this - call preview_selected_admission with ",
            "the FULL declared payload (including every patch) and submit its exact result"
        )
    } else if !is("token", &token)? {
        "that preview token does not match the current preview"
    } else if !is("session", &session_id)? || !is("owner", &owner_id)? {
        "that preview token belongs to a different session or owner"
    } else if expired(&pending, now)? {
        "the preview expired - re-run preview_admission"
    } else if !is("mode", SELECTED)? {
        "that token did not come from a confirmed-engine admission preview"
    } else if !is("verdict", "supported")? {
        "the previewed requirements were not admissible - resolve that first"
    } else if !is("revision", &revision)? {
        concat!(
            "the requirements changed after the preview - re-run ",
            "preview_selected_admission on the current message"
        )
    } else if !is("fingerprint", &fingerprint(submitted_canonical)?)? {
        concat!(
            "the submission differs from what was previewed - re-run ",
            "preview_selected_admission on the EXACT payload you are submitting ",
            "(patches included)"
        )
    } else {
        selection_binding(&pending, &selection, now)?
    };
    Ok(verdict(why))
}

/// Port of `verify_for_confirm_at`.
pub fn verify_for_confirm_at(
    pending: Option<Value>,
    token: String,
    selection: Option<Value>,
    now: f64,
) -> Result<Value, String> {
    let (pending, selection) = (pending.unwrap_or_default(), selection.unwrap_or_default());
    let why = if !truthy(&pending)? || token.is_empty() {
        "no approved snapshot to confirm - submit the requirements first"
    } else if get_in(&pending, "token")? != token.as_str() {
        "that snapshot is stale (the requirements changed) - re-confirm the current one"
    } else if get_in(&pending, "verdict")? != "supported" || get_in(&pending, "mode")? != SELECTED {
        "the current snapshot is not an admissible, submitted selection"
    } else {
        selection_binding(&pending, &selection, now)?
    };
    Ok(verdict(why))
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn a_fingerprint_is_the_hash_of_pythons_json() {
        let v = json!({"b": [1, 1.0, -0.0, 1e-7, true, null], "a": "é\u{1F600}\u{7f}\"", "c": {"$tuple": [{"$num": "-0"}]}});
        let want = r#"{"a": "\u00e9\ud83d\ude00\u007f\"", "b": [1, 1.0, 0.0, 1e-07, true, null], "c": [0.0]}"#;
        assert_eq!(dumps(&v).unwrap(), want);
        assert_eq!(
            fingerprint(json!({})).unwrap(),
            "44136fa355b3678a1146ad16f7e8649e94fb4fc21fe77e8310c060f61caaff8a"
        );
        assert_eq!(
            approved_request_digest(json!(" a\r\nb ")),
            approved_request_digest(json!("a b"))
        );
    }
}
