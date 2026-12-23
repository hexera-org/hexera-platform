//! The Rust port of `src/meshpipeline/application/dispatch_build.py`: the dispatch payload as data - what may be handed
//! to a pipeline run, validated (`validate_with`, `build_with`, `to_run_kwargs_with`), and the fields the card's Proceed
//! dispatches (`dispatch_payload_data`). The run entry's accepted and required keys are handed in. The checks read the
//! approved patch contract (`approved_patch_contract.ApprovedPatchContract`), the geometry refs
//! (`contracts/geometry_source`, `from_payload`) and the repair goal (`pipeline/repair_goal.parse`) as those do.

#![forbid(unsafe_code)]

use admission_token_rs::port::{approved_intent_canonical_data, canonical_payload, fingerprint};
use display_names_rs::port::{lower, py_space};
use ground_plane_rs::port::type_name;
use num_bigint::BigInt;
use serde_json::{Map, Value, json};
use turn_rs::port::dicts::{dict_value, hashable, items_of, iterate, py_dict};
use turn_rs::port::{equal, int, number, py_int, py_str, str_or_empty};
use vocabulary_rs::port::truthy;

type R<T> = Result<T, String>;
type Pairs = Vec<(Value, Value)>;
type Patches = Vec<(String, String)>;

// Python's error classes
const DISPATCH: &str = "meshpipeline.application.dispatch_build.DispatchContractError";
const PATCH: &str = "meshpipeline.application.approved_patch_contract.PatchContractError";
const SOURCE: &str = "meshpipeline.contracts.geometry_source.GeometrySourceError";
const GOAL: &str = "meshpipeline.pipeline.repair_goal.GoalRequestError";
const ATTRIBUTE: &str = "AttributeError";
const TYPE: &str = "TypeError";

/// `DISPATCH_SCHEMA_VERSION`, `PATCH_CONTRACT_SCHEMA_VERSION`, and `_ENVELOPE_KEYS` (one key).
const DISPATCH_SCHEMA_VERSION: i64 = 2;
const PATCH_CONTRACT_SCHEMA_VERSION: i64 = 1;
const ENVELOPE_KEY: &str = "schema_version";
/// `LengthUnit` -> `SCALE_TO_METRES`, and `ResolutionBasis`.
const UNITS: [(&str, f64); 4] = [("m", 1.0), ("mm", 1e-3), ("cm", 1e-2), ("in", 0.0254)];
const BASES: [&str; 2] = ["file_declared", "user_confirmed"];
/// `repair_goal.CHOICES`, `MAX_AUTO_ACCEPT_MM`, `THRESHOLD_FIELD` and `BYPASS_FIELD`.
const CHOICES: [&str; 3] = ["meshing", "standalone", "off"];
const MAX_AUTO_ACCEPT_MM: f64 = 1.0;
const THRESHOLD: &str = "auto_accept_deviation_mm";
const BYPASS: &str = "auto_accept_repairs";

// the messages, as the originals word them (`{}` is filled in order)
const NO_ATTRIBUTE: &str = "'{}' object has no attribute '{}'";
const NOT_ITERABLE: &str = "'{}' object is not iterable";
const UNORDERED: &str = "'<' not supported between instances of '{}' and '{}'";
const NO_FIELD: &str = "geometry {} snapshot is missing {}";
const NOT_A_REF: &str = "geometry {} snapshot is missing or malformed";
const MALFORMED: &str = "geometry {} snapshot is malformed: {}";
const BAD_SHA: &str = "source sha256 must be 64 lowercase hex characters";
const BAD_SIZE: &str = "source size_bytes must be positive";
const BAD_UNIT: &str = "unsupported geometry unit {}";
const BAD_BASIS: &str = "unsupported resolution basis {}";
const BAD_SCALE: &str = "scale {} does not match {} ({})";
const NOT_A_SET: &str = "patch set must be a list, got {}";
const NOT_AN_ENTRY: &str = "patch entry must be a dict, got {}";
const NO_NAME: &str = "a patch entry has no name - malformed contract";
const TWICE: &str = "duplicate patch name {} - a boundary is declared twice";
const NOT_A_CONTRACT: &str = "contract must be a dict, got {}";
const CONTRACT_VERSION: &str = "approved_patch_contract schema_version {} is not supported by this code ({}) - refusing to run it";
const REQUIRED_EMPTY: &str = "contract marked required but declares no patches";
const TAMPERED: &str = "approved_patch_contract fingerprint does not match its patches - the contract was altered between approval and execution (tampered patches or a stale fingerprint)";
const UNDECLARED: &str = "{}: approved snapshot declared NO patch contract, but the run carries {} patch(es) - the execution set does not match the approval";
const NOT_EXACT: &str = "{}: the execution patch set does not match the approved contract exactly (missing={}, added={}, role_changed={}). The declared boundaries were altered between approval and execution - refusing to run.";
const GOAL_NOT_OBJECT: &str = "a repair goal request must be an object with a `goal`, not {}";
const BYPASS_NOT_BOOL: &str = "{} must be true or false, not {}";
const NOT_MILLIMETRES: &str = "{} must be a number of millimetres or omitted, not {}";
const NOT_FINITE: &str = "{} must be a finite number, not {}";
const NEGATIVE: &str = "{} may not be negative ({})";
const OVER_BOUND: &str = "{} {} is over the {} mm bound - a wider threshold is a request to skip the reviewer, which is a person's decision";
const NO_SUCH_GOAL: &str = "`goal` must be one of {}, not {}";
const SOURCE_ALONE: &str = "{}: payload carries geometry_source but no geometry_interpretation - the physical scale of those bytes is unknown, so this run cannot be meshed. A geometry source and its interpretation are one approved fact and must be dispatched together.";
const INTERPRETATION_ALONE: &str = "{}: payload carries geometry_interpretation but no geometry_source - an interpretation describes specific bytes and is meaningless without them.";
const OTHER_SOURCE: &str = "{}: the geometry interpretation describes source {} but the payload carries source {} - meshing these bytes at another file's scale.";
const NO_TYPED_CONTRACT: &str = "{}: this run comes from an approved snapshot ({}) but carries no typed approved_patch_contract - its exact boundary set cannot be verified. Refusing to run (an approved job must ship its fingerprinted patch contract).";
const NO_INTENT_FINGERPRINT: &str = "{}: this run comes from an approved snapshot ({}) but carries no approved_intent_fingerprint - its complete approved intent cannot be verified. Refusing to run.";
const INTENT_ALTERED: &str = "{}: the run's approved intent does not match its fingerprint - engine/purpose/input_kind/dimensionality/patches/engine_params/mesh_fidelity/geometry were altered between approval and execution. Refusing to run.";
const NOT_A_PAYLOAD: &str = "{}: payload must be a dict, got {}";
const OLD_SCHEMA: &str = "{}: payload schema_version {} is not {} - refusing to run it. Dispatch payloads are built by dispatch_contract.build(), which stamps the current version; there is no upgrade path from an earlier form.";
const UNKNOWN_KEYS: &str = "{}: payload has key(s) the run entry does not accept: {}. Add them to run_pipeline (and the contract) or stop producing them - run_pipeline takes no **kwargs on purpose.";
const MISSING_KEYS: &str = "{}: payload is missing required key(s): {}";
const NOT_A_MAPPING: &str = "'{}' object is not a mapping";

/// `_OPTIONAL_DISPATCH_DEFAULTS`: what a direct dispatch may omit, and its default.
fn optional_defaults() -> [(&'static str, Value); 2] {
    let snapshot = ("approved_snapshot_id", json!(""));
    [snapshot, ("approved_patch_contract", Value::Null)]
}

/// Python's error of `class` (its dotted path or a built-in's name) with its message.
fn fail(class: &str, message: impl std::fmt::Display) -> String {
    format!("{class}: {message}")
}

/// `template` with each `{}` filled by the next of `args`.
fn says(template: &str, args: &[&dyn std::fmt::Display]) -> String {
    let mut parts = template.split("{}");
    let mut out = parts.next().unwrap_or_default().to_owned();
    for (part, arg) in parts.zip(args) {
        out.push_str(&format!("{arg}{part}"));
    }
    out
}

/// `raise <class>(f"...")`: the message's template and what fills it.
macro_rules! raise {
    ($class:expr, $template:expr $(, $arg:expr)* $(,)?) => {
        return Err(fail($class, says($template, &[$(&$arg),*])))
    };
}

/// `raise DispatchContractError(f"{where}: {lead}{exc}") from exc` for an error of `class`; any other as it is.
fn rewrap(e: String, class: &str, place: &str, lead: &str) -> String {
    match e.strip_prefix(class).and_then(|r| r.strip_prefix(": ")) {
        Some(message) => fail(DISPATCH, format!("{place}: {lead}{message}")),
        None => e,
    }
}

// ------------------------------------------------------------------------------------------------
// Python's values

/// `repr(v)`.
fn repr(v: &Value) -> R<String> {
    let list = py_str(&json!([v]))?;
    Ok(list[1..list.len() - 1].to_owned())
}

/// `repr(x)` of a float.
fn float_repr(x: f64) -> R<String> {
    match x {
        _ if x.is_nan() => Ok("nan".to_owned()),
        _ if x.is_infinite() => Ok((if x > 0.0 { "inf" } else { "-inf" }).to_owned()),
        _ => py_str(&json!(x)),
    }
}

/// `str(v)` (a uuid by its text).
fn text(v: &Value) -> R<String> {
    match v.as_object().and_then(vocabulary_rs::port::marker) {
        Some(("$uuid", Value::String(u))) => Ok(u.clone()),
        _ => py_str(v),
    }
}

fn strip(s: &str) -> &str {
    s.trim_matches(py_space)
}

/// `(v or "").strip()`: Python's AttributeError for a truthy value that is no str.
fn stripped(v: &Value) -> R<String> {
    match v {
        _ if !truthy(v) => Ok(String::new()),
        Value::String(s) => Ok(strip(s).to_owned()),
        _ => raise!(ATTRIBUTE, NO_ATTRIBUTE, type_name(v), "strip"),
    }
}

/// `v or empty`.
fn or(v: Value, empty: Value) -> Value {
    if truthy(&v) { v } else { empty }
}

/// `d.get(key, default)` of a dict's items.
fn get_or(pairs: &Pairs, key: &str, default: Value) -> Value {
    let hit = pairs.iter().find(|(k, _)| k.as_str() == Some(key));
    hit.map_or(default, |(_, v)| v.clone())
}

fn get(pairs: &Pairs, key: &str) -> Value {
    get_or(pairs, key, Value::Null)
}

/// `v.get(key, default)`: Python's AttributeError for what is no dict.
fn get_in(v: &Value, key: &str, default: Value) -> R<Value> {
    match items_of(v) {
        Some(pairs) => Ok(get_or(&pairs, key, default)),
        None => raise!(ATTRIBUTE, NO_ATTRIBUTE, type_name(v), "get"),
    }
}

/// `list(v)`.
fn list(v: &Value) -> R<Vec<Value>> {
    match iterate(v) {
        Some(items) => Ok(items),
        None => raise!(TYPE, NOT_ITERABLE, type_name(v)),
    }
}

/// `frozenset(v)`.
fn frozenset(v: &Value) -> R<Vec<Value>> {
    let all = list(v)?;
    all.iter().try_for_each(hashable)?;
    Ok(all)
}

/// `a < b`, or Python's TypeError for two values that do not order.
fn less(a: &Value, b: &Value) -> R<bool> {
    let numeric = |v: &Value| matches!(type_name(v), "int" | "float" | "bool");
    match (a, b) {
        (Value::String(x), Value::String(y)) => Ok(x < y),
        _ if numeric(a) && numeric(b) => Ok(number(a)? < number(b)?),
        _ => raise!(TYPE, UNORDERED, type_name(a), type_name(b)),
    }
}

/// `sorted(a set of keys)` as a list's repr. The set is iterated as CPython keeps a small one: ints (whose hash is
/// their value) first, by value, then the rest as given; each item is placed by binary insertion, compared as the
/// later item against the earlier (`list.sort` on a short list), so mixed types raise as there.
fn sorted_keys(keys: Vec<Value>) -> R<String> {
    let mut set: Vec<Value> = Vec::new();
    for k in keys {
        if !set.iter().any(|s| equal(s, &k)) {
            set.push(k);
        }
    }
    let is_int = |k: &Value| matches!(type_name(k), "int" | "bool");
    let (ints, rest): (Vec<Value>, Vec<Value>) = set.into_iter().partition(is_int);
    let keyed = ints.into_iter().map(|k| Ok((py_int(&k)?, k)));
    let mut ints: Vec<(BigInt, Value)> = keyed.collect::<R<_>>()?;
    ints.sort_by(|a, b| a.0.cmp(&b.0));
    let mut out: Vec<Value> = Vec::new();
    for item in ints.into_iter().map(|(_, k)| k).chain(rest) {
        let (mut lo, mut hi) = (0, out.len());
        while lo < hi {
            let mid = (lo + hi) / 2;
            let before = less(&item, &out[mid])?;
            (lo, hi) = if before { (lo, mid) } else { (mid + 1, hi) };
        }
        out.insert(lo, item);
    }
    repr(&Value::Array(out))
}

/// `sorted(names)` of str names, as a list's repr.
fn sorted_names(mut names: Vec<String>) -> R<String> {
    names.sort();
    repr(&json!(names))
}

// ------------------------------------------------------------------------------------------------
// the geometry refs (contracts/geometry_source `from_payload`)

/// A ref's field as `from_payload` reads it (`payload[key]`), Python's KeyError as the ref's own error.
fn field(pairs: &Pairs, key: &str, what: &str) -> R<Value> {
    match pairs.iter().find(|(k, _)| k.as_str() == Some(key)) {
        Some((_, v)) => Ok(v.clone()),
        None => raise!(SOURCE, NO_FIELD, what, repr(&json!(key))?),
    }
}

/// A ValueError or TypeError of `int(...)`/`float(...)` inside `from_payload` is the ref's own error.
fn malformed(e: String, what: &str) -> String {
    let classes = ["ValueError: ", "TypeError: "];
    let inner = classes.iter().find_map(|class| e.strip_prefix(class));
    inner.map_or(e.clone(), |msg| {
        fail(SOURCE, says(MALFORMED, &[&what, &msg]))
    })
}

/// `from_payload`'s reads of `keys`: `str(payload[key])` of each.
fn ids<const N: usize>(pairs: &Pairs, keys: [&str; N], what: &str) -> R<[String; N]> {
    let mut out: [String; N] = std::array::from_fn(|_| String::new());
    for (slot, key) in out.iter_mut().zip(keys) {
        *slot = text(&field(pairs, key, what)?)?;
    }
    Ok(out)
}

/// The ids `__post_init__` requires: none blank.
fn required_ids(keys: &[&str], values: &[String], what: &str) -> R<()> {
    match keys.iter().zip(values).find(|(_, v)| strip(v).is_empty()) {
        Some((key, _)) => raise!(SOURCE, "{} {} is required", what, key),
        None => Ok(()),
    }
}

/// `GeometrySourceRef.from_payload(...).identity()`.
fn source_identity(payload: &Value) -> R<Value> {
    const WHAT: &str = "source";
    let Some(pairs) = items_of(payload) else {
        raise!(SOURCE, NOT_A_REF, WHAT)
    };
    let keys = ["source_id", "owner_id", "object_key", "sha256"];
    let refs = ids(&pairs, keys, WHAT)?;
    let size = field(&pairs, "size_bytes", WHAT)?;
    let size = py_int(&size).map_err(|e| malformed(e, WHAT))?;
    text(&get_or(&pairs, "original_filename", json!("")))?;
    let suffix_hint = text(&get_or(&pairs, "suffix_hint", json!("")))?;
    // `_HEX64.match`: 64 lowercase hex characters, `$` also matching before a final newline
    let hex = refs[3].strip_suffix('\n').unwrap_or(&refs[3]);
    let hex_digit = |b: u8| b.is_ascii_digit() || (b'a'..=b'f').contains(&b);
    if hex.len() != 64 || !hex.bytes().all(hex_digit) {
        raise!(SOURCE, BAD_SHA);
    }
    if size <= BigInt::from(0) {
        raise!(SOURCE, BAD_SIZE);
    }
    required_ids(&keys[..3], &refs[..3], WHAT)?;
    let [source_id, _, _, sha256] = refs;
    let mut identity = Map::new();
    identity.insert("source_id".into(), json!(source_id));
    identity.insert("sha256".into(), json!(sha256));
    identity.insert("size_bytes".into(), int(&size));
    identity.insert("suffix_hint".into(), json!(suffix_hint));
    Ok(Value::Object(identity))
}

/// `GeometryInterpretationRef.from_payload`, as its `geometry_source_id`.
fn interpretation_source(payload: &Value) -> R<String> {
    const WHAT: &str = "interpretation";
    let Some(pairs) = items_of(payload) else {
        raise!(SOURCE, NOT_A_REF, WHAT)
    };
    let keys = ["interpretation_id", "geometry_source_id", "unit"];
    let [interpretation, source, unit] = ids(&pairs, keys, WHAT)?;
    let scale = field(&pairs, "scale_to_metres", WHAT)?;
    let scale = number(&scale).map_err(|e| malformed(e, WHAT))?;
    let basis = text(&field(&pairs, "basis", WHAT)?)?;
    text(&get_or(&pairs, "evidence", json!("")))?;
    required_ids(&keys[..2], &[interpretation, source.clone()], WHAT)?;
    let unit_of = UNITS.iter().find(|(u, _)| *u == unit);
    let Some(&(_, expected)) = unit_of else {
        raise!(SOURCE, BAD_UNIT, repr(&json!(unit))?)
    };
    if !BASES.contains(&basis.as_str()) {
        raise!(SOURCE, BAD_BASIS, repr(&json!(basis))?);
    }
    if scale != expected {
        let (scale, expected) = (float_repr(scale)?, float_repr(expected)?);
        raise!(SOURCE, BAD_SCALE, scale, unit, expected);
    }
    Ok(source)
}

// ------------------------------------------------------------------------------------------------
// the approved patch contract (application/approved_patch_contract)

/// `normalize_patches`.
fn normalize_patches(raw: &Value) -> R<Patches> {
    if raw.is_null() {
        return Ok(Vec::new());
    }
    if !matches!(type_name(raw), "list" | "tuple") {
        raise!(PATCH, NOT_A_SET, type_name(raw));
    }
    let mut out: Patches = Vec::new();
    for entry in list(raw)? {
        let Some(fields) = items_of(&entry) else {
            raise!(PATCH, NOT_AN_ENTRY, type_name(&entry))
        };
        let name = stripped(&get(&fields, "name"))?;
        let role = stripped(&or(get(&fields, "role"), get(&fields, "type")))?;
        if name.is_empty() {
            raise!(PATCH, NO_NAME);
        }
        if out.iter().any(|(n, _)| *n == name) {
            raise!(PATCH, TWICE, repr(&json!(name))?);
        }
        out.push((name, role));
    }
    out.sort();
    Ok(out)
}

/// `compute_fingerprint`.
fn compute_fingerprint(required: bool, patches: &Patches) -> R<String> {
    let pairs: Vec<Value> = patches.iter().map(|(n, r)| json!([n, r])).collect();
    fingerprint(json!({ "required": required, "patches": pairs }))
}

/// `ApprovedPatchContract.from_dict(d).assert_satisfied_by(execution, where=place)`.
fn check_contract(d: &Value, execution: &Value, place: &str) -> R<()> {
    let Some(fields) = items_of(d) else {
        raise!(PATCH, NOT_A_CONTRACT, type_name(d))
    };
    let version = get(&fields, "schema_version");
    if !equal(&version, &json!(PATCH_CONTRACT_SCHEMA_VERSION)) {
        let version = repr(&version)?;
        raise!(
            PATCH,
            CONTRACT_VERSION,
            version,
            PATCH_CONTRACT_SCHEMA_VERSION
        );
    }
    let required = truthy(&get_or(&fields, "required", json!(false)));
    let approved = normalize_patches(&get(&fields, "patches"))?;
    if required && approved.is_empty() {
        raise!(PATCH, REQUIRED_EMPTY);
    }
    let stored = get(&fields, "fingerprint");
    if stored.as_str() != Some(compute_fingerprint(required, &approved)?.as_str()) {
        raise!(PATCH, TAMPERED);
    }
    let exec_norm = normalize_patches(execution)?;
    if !required && !exec_norm.is_empty() {
        raise!(PATCH, UNDECLARED, place, exec_norm.len());
    }
    if required && exec_norm != approved {
        let names = |ps: &Patches| ps.iter().map(|(n, _)| n.clone()).collect::<Vec<_>>();
        let (want, got) = (names(&approved), names(&exec_norm));
        let missing = sorted_names(want.iter().filter(|n| !got.contains(n)).cloned().collect())?;
        let added = sorted_names(got.iter().filter(|n| !want.contains(n)).cloned().collect())?;
        let changed = exec_norm
            .iter()
            .filter(|p| want.contains(&p.0) && !approved.contains(p));
        let role_changed = sorted_names(changed.map(|(n, _)| n.clone()).collect())?;
        raise!(PATCH, NOT_EXACT, place, missing, added, role_changed);
    }
    Ok(())
}

/// `ApprovedPatchContract.build(raw).to_dict()`.
fn contract_dict(raw: &Value) -> R<Value> {
    let patches = normalize_patches(raw)?;
    let required = !patches.is_empty();
    let listed: Vec<Value> = patches
        .iter()
        .map(|(n, r)| json!({ "name": n, "role": r }))
        .collect();
    let fingerprint = compute_fingerprint(required, &patches)?;
    let mut out = Map::new();
    out.insert(
        "schema_version".into(),
        json!(PATCH_CONTRACT_SCHEMA_VERSION),
    );
    out.insert("required".into(), json!(required));
    out.insert("patches".into(), json!(listed));
    out.insert("fingerprint".into(), json!(fingerprint));
    Ok(Value::Object(out))
}

// ------------------------------------------------------------------------------------------------
// the repair goal (pipeline/repair_goal.parse)

/// `parse` (with `_bypass` and `_threshold`): whether a producer's repair goal request may be run.
fn parse_goal(payload: &Value) -> R<()> {
    let goal = |v: &Value| json!({ "goal": v });
    let payload = if payload.is_string() {
        goal(payload)
    } else {
        payload.clone()
    };
    let Some(fields) = items_of(&payload) else {
        raise!(GOAL, GOAL_NOT_OBJECT, type_name(&payload))
    };
    let name = get(&fields, "goal");
    let (bypass, value) = (get(&fields, BYPASS), get(&fields, THRESHOLD));
    if !bypass.is_null() && !bypass.is_boolean() {
        raise!(GOAL, BYPASS_NOT_BOOL, BYPASS, type_name(&bypass));
    }
    if !value.is_null() {
        if !matches!(type_name(&value), "int" | "float") {
            raise!(GOAL, NOT_MILLIMETRES, THRESHOLD, type_name(&value));
        }
        let x = number(&value)?;
        if !x.is_finite() {
            raise!(GOAL, NOT_FINITE, THRESHOLD, repr(&value)?);
        }
        if x < 0.0 {
            raise!(GOAL, NEGATIVE, THRESHOLD, float_repr(x)?);
        }
        if x > MAX_AUTO_ACCEPT_MM {
            let (x, bound) = (float_repr(x)?, float_repr(MAX_AUTO_ACCEPT_MM)?);
            raise!(GOAL, OVER_BOUND, THRESHOLD, x, bound);
        }
    }
    if !CHOICES.iter().any(|c| name.as_str() == Some(c)) {
        raise!(GOAL, NO_SUCH_GOAL, repr(&json!(CHOICES))?, repr(&name)?);
    }
    Ok(())
}

// ------------------------------------------------------------------------------------------------
// the checks

/// `_check_geometry_pair`.
fn check_geometry_pair(payload: &Pairs, place: &str) -> R<()> {
    let source = get(payload, "geometry_source");
    let interpretation = get(payload, "geometry_interpretation");
    match (truthy(&source), truthy(&interpretation)) {
        (true, false) => raise!(DISPATCH, SOURCE_ALONE, place),
        (false, true) => raise!(DISPATCH, INTERPRETATION_ALONE, place),
        (false, false) => return Ok(()),
        (true, true) => {}
    }
    let pair = |s: Value| Ok((s, interpretation_source(&interpretation)?));
    let refs = source_identity(&source).and_then(pair);
    let (identity, described) = refs.map_err(|e| rewrap(e, SOURCE, place, ""))?;
    let source_id = text(&identity["source_id"])?;
    if described != source_id {
        raise!(DISPATCH, OTHER_SOURCE, place, described, source_id);
    }
    Ok(())
}

/// `recompute_intent_fingerprint`.
fn recompute_intent_fingerprint(payload: &Pairs) -> R<String> {
    let at = |key: &str| get_or(payload, key, json!(""));
    let given = |key: &str| Some(get(payload, key));
    let words = ["mesh_engine", "purpose", "input_kind", "dimensionality"].map(at);
    let patches = or(get(payload, "intake_patches"), json!([]));
    let params = or(get(payload, "engine_params"), json!({}));
    // the canonical's own reads first, so its errors come in the original's order
    let [e, p, i, d] = words.clone();
    canonical_payload(e, p, i, d, patches.clone(), params.clone())?;
    // what `(v or "").strip()` took is a str or falsy (read as "")
    let [e, p, i, d] = words.map(|w| w.as_str().map(str::to_owned));
    let source = get(payload, "geometry_source");
    let source = if truthy(&source) {
        Some(source_identity(&source)?)
    } else {
        None
    };
    let canonical = approved_intent_canonical_data(
        e,
        p,
        i,
        d,
        Some(patches),
        Some(params),
        Some(at("request_txt")),
        source,
        None,
        given("requested_mesh_fidelity"),
        given("effective_mesh_fidelity").filter(|v| !v.is_null()),
        given("mesh_fidelity_source").filter(|v| !v.is_null()),
        given("fidelity_policy_version"),
        None,
        None,
        given("requested_extents"),
        given("reference_length_m"),
        truthy(&get(payload, "requirements_strict")),
        given("flow_axis"),
    )?;
    fingerprint(canonical)
}

/// `_check_patch_contract` and `_check_intent_fingerprint`.
fn check_approval(payload: &Pairs, place: &str) -> R<()> {
    let raw = get(payload, "approved_patch_contract");
    let exec = or(get(payload, "intake_patches"), json!([]));
    let snapshot_id = stripped(&get(payload, "approved_snapshot_id"))?;
    if !raw.is_null() {
        let checked = check_contract(&raw, &exec, place);
        checked.map_err(|e| rewrap(e, PATCH, place, ""))?;
    } else if !snapshot_id.is_empty() {
        raise!(DISPATCH, NO_TYPED_CONTRACT, place, snapshot_id);
    }
    let stored = stripped(&get(payload, "approved_intent_fingerprint"))?;
    if stored.is_empty() && !snapshot_id.is_empty() {
        raise!(DISPATCH, NO_INTENT_FINGERPRINT, place, snapshot_id);
    }
    if !stored.is_empty() && recompute_intent_fingerprint(payload)? != stored {
        raise!(DISPATCH, INTENT_ALTERED, place);
    }
    Ok(())
}

/// `validate_with` of the payload's items.
fn validate(payload: &Value, place: &str, accepted: &[Value], required: &[Value]) -> R<Pairs> {
    let Some(pairs) = items_of(payload) else {
        raise!(DISPATCH, NOT_A_PAYLOAD, place, type_name(payload))
    };
    let version = get(&pairs, ENVELOPE_KEY);
    if !equal(&version, &json!(DISPATCH_SCHEMA_VERSION)) {
        let version = repr(&version)?;
        raise!(
            DISPATCH,
            OLD_SCHEMA,
            place,
            version,
            DISPATCH_SCHEMA_VERSION
        );
    }
    let keys = pairs.iter().map(|(k, _)| k.clone());
    let fields: Vec<Value> = keys.filter(|k| k.as_str() != Some(ENVELOPE_KEY)).collect();
    let unknown: Vec<Value> = fields
        .iter()
        .filter(|k| !accepted.contains(k))
        .cloned()
        .collect();
    if !unknown.is_empty() {
        raise!(DISPATCH, UNKNOWN_KEYS, place, sorted_keys(unknown)?);
    }
    let optional = |k: &Value| {
        optional_defaults()
            .iter()
            .any(|(o, _)| k.as_str() == Some(o))
    };
    let wanted = |k: &&Value| !fields.contains(k) && !optional(k);
    let missing: Vec<Value> = required.iter().filter(wanted).cloned().collect();
    if !missing.is_empty() {
        raise!(DISPATCH, MISSING_KEYS, place, sorted_keys(missing)?);
    }
    check_geometry_pair(&pairs, place)?;
    check_approval(&pairs, place)?;
    let goal = get(&pairs, "repair_goal");
    if truthy(&goal) {
        parse_goal(&goal).map_err(|e| rewrap(e, GOAL, place, "repair_goal: "))?;
    }
    Ok(pairs)
}

// ------------------------------------------------------------------------------------------------
// the exports

/// `validate_with`: `dispatch_contract.validate`, the run entry's accepted and required keys handed in.
pub fn validate_with(payload: Value, r#where: String, accepted: Value, required: Value) -> R<()> {
    let (accepted, required) = (frozenset(&accepted)?, frozenset(&required)?);
    validate(&payload, &r#where, &accepted, &required).map(|_| ())
}

/// Port of `validate_data`: `validate_with` as data, true for a payload it accepts.
pub fn validate_data(payload: Value, r#where: String, accepted: Value, required: Value) -> R<bool> {
    validate_with(payload, r#where, accepted, required).map(|()| true)
}

/// Port of `build_with`: `{"schema_version": 2, **fields}`, validated.
pub fn build_with(fields: Value, accepted: Value, required: Value) -> R<Value> {
    let Some(given) = items_of(&fields) else {
        raise!(TYPE, NOT_A_MAPPING, type_name(&fields))
    };
    let mut payload: Pairs = vec![(json!(ENVELOPE_KEY), json!(DISPATCH_SCHEMA_VERSION))];
    for (k, v) in given {
        match payload.iter_mut().find(|(have, _)| *have == k) {
            Some(slot) => slot.1 = v,
            None => payload.push((k, v)),
        }
    }
    let payload = dict_value(payload);
    let place = "dispatch build".to_owned();
    validate_with(payload.clone(), place, accepted, required)?;
    Ok(payload)
}

/// Port of `to_run_kwargs_with`: the run's keyword arguments, the envelope off and the optional defaults in.
pub fn to_run_kwargs_with(
    payload: Value,
    r#where: String,
    accepted: Value,
    required: Value,
) -> R<Value> {
    let accepted = frozenset(&accepted)?;
    let pairs = validate(&payload, &r#where, &accepted, &frozenset(&required)?)?;
    let kept = pairs
        .into_iter()
        .filter(|(k, _)| k.as_str() != Some(ENVELOPE_KEY));
    let mut kwargs: Pairs = kept.collect();
    for (key, default) in optional_defaults() {
        let accepts = accepted.iter().any(|k| k.as_str() == Some(key));
        if !kwargs.iter().any(|(k, _)| k.as_str() == Some(key)) && accepts {
            kwargs.push((json!(key), default));
        }
    }
    Ok(dict_value(kwargs))
}

/// `dict(v or {})`, as the bindings carry a dict.
fn own_dict(v: &Value) -> R<Value> {
    Ok(dict_value(py_dict(&Some(v.clone()))?))
}

/// Port of `dispatch_payload_data`: the fields of the payload the card's Proceed dispatches.
#[expect(clippy::too_many_arguments, reason = "the original's parameters")]
pub fn dispatch_payload_data(
    job_id: Value,
    owner_id: String,
    session_id: Value,
    notes: Value,
    intake_events: Value,
    snapshot: Value,
    source_payload: Value,
    interp_payload: Value,
    meshing_standard: Option<Value>,
    repair_goal: Option<Value>,
) -> R<Value> {
    // `approval.builder_payload`: the approved payload as a dict
    let approved = py_dict(&Some(get_in(&snapshot, "payload", Value::Null)?))?;
    let intent = or(get_in(&snapshot, "intent_canonical", json!({}))?, json!({}));
    let mut out = Map::new();
    let mut put = |key: &str, v: Value| out.insert(key.into(), v);
    if truthy(&notes) {
        put("user_notes", notes);
    }
    // a None the caller left out is None
    for (key, given) in [
        ("meshing_standard", meshing_standard),
        ("repair_goal", repair_goal),
    ] {
        if let Some(v) = given.filter(truthy) {
            put(key, own_dict(&v)?);
        }
    }
    let from = |key: &str| get_or(&approved, key, json!(""));
    let patches = or(get(&approved, "patches"), json!([]));
    put("job_id", json!(text(&job_id)?));
    put("geometry_source", source_payload);
    put("geometry_interpretation", interp_payload);
    put("owner_id", json!(owner_id));
    put("session_id", json!(text(&session_id)?));
    put("request_txt", from("request_txt"));
    put("review_brief_txt", from("review_brief_txt"));
    put("intake_patches", json!(list(&patches)?));
    for key in ["dimensionality", "purpose", "input_kind"] {
        put(key, from(key));
    }
    let fidelity = ["requested_mesh_fidelity", "effective_mesh_fidelity"];
    let fidelity = fidelity
        .into_iter()
        .chain(["mesh_fidelity_source", "fidelity_policy_version"]);
    for (n, key) in fidelity.enumerate() {
        let default = if n == 0 { Value::Null } else { json!("") };
        put(key, get_in(&intent, key, default)?);
    }
    put("mesh_engine", from("mesh_engine"));
    put("domain", from("domain"));
    put("engine_params", own_dict(&get(&approved, "engine_params"))?);
    // the buffered intake records, then `approval.engine_provenance_event(approved)`: who chose the engine
    let mut events = if truthy(&intake_events) {
        list(&intake_events)?
    } else {
        Vec::new()
    };
    let said = |key: &str| -> R<String> { Ok(lower(strip(&str_or_empty(&get(&approved, key))?))) };
    let provenance =
        json!({ "mesh_engine": said("mesh_engine")?, "engine_source": said("engine_source")? });
    events.push(json!({ "type": "engine_provenance", "payload": provenance }));
    put("intake_events", Value::Array(events));
    let snapshot_id = text(&get_in(&snapshot, "id", Value::Null)?)?;
    put("approved_snapshot_id", json!(snapshot_id));
    put("approved_patch_contract", contract_dict(&patches)?);
    let fp = get_in(&snapshot, "intent_fingerprint", Value::Null)?;
    put("approved_intent_fingerprint", or(fp, json!("")));
    for key in ["requested_extents", "reference_length_m", "flow_axis"] {
        put(key, get(&approved, key));
    }
    let schema = or(get_in(&intent, "schema_version", Value::Null)?, json!(0));
    let current = py_int(&schema)? >= BigInt::from(5);
    let strict = !current || truthy(&get(&approved, "requirements_strict"));
    put("requirements_strict", json!(strict));
    Ok(Value::Object(out))
}
