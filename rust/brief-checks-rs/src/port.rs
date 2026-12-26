//! The Rust port of `src/meshpipeline/application/brief_checks.py`: the checks a plan card's brief asserts (the
//! requirement captured, the engine x purpose x input gate, the boundary roles, the dimensionality, unique names, the
//! submission), each with what the card shows and what stays internal. The compatibility gate is validation-rs's
//! (`check_engine_compatibility`), the purposes' boundary roles admission-rules-rs's generated table, the words
//! registry-rs's, purposes-rs's and plan-words-rs's.

#![forbid(unsafe_code)]

use display_names_rs::port::py_space;
use serde_json::{Value, json};
use turn_rs::port::dicts::{items_of, iterate, py_type};
use turn_rs::port::{equal, py_str};
use unicode_general_category::{GeneralCategory as G, get_general_category};
use vocabulary_rs::port::truthy;

type R<T> = Result<T, String>;

const PASS: &str = "pass";
const FAIL: &str = "fail";
const UNKNOWN: &str = "unknown";
/// `engines/fea_review.FEA_PURPOSE`.
const FEA_PURPOSE: &str = "structural";
/// `pipeline/enums.Dimensionality`'s values.
const DIMENSIONALITIES: [&str; 2] = ["2D", "3D"];
/// `engines/cell_census.NO_CORE_PURPOSES` and `NO_CORE_WORDS`: the flows the CAD-fitted mesher builds no cube core for,
/// and what it builds there.
const NO_CORE_PURPOSES: [&str; 1] = ["internal_cfd"];
const NO_CORE_WORDS: &str = "wall-layer prisms and tetrahedra";
/// `_INTERNAL`'s plain alternatives (the last, `param '\w+'`, is read by `internal`).
const INTERNAL_WORDS: [&str; 4] = [
    "engine_params",
    "intake_params",
    "missing required param",
    "ask the user",
];

/// Python's `\w` in a `str` pattern: a letter, a number or `_` (Unicode 15, as CPython 3.12).
fn word_char(c: char) -> bool {
    use G::{
        DecimalNumber, LetterNumber, LowercaseLetter, ModifierLetter, OtherLetter, OtherNumber,
        TitlecaseLetter, UppercaseLetter,
    };
    c == '_'
        || matches!(
            get_general_category(c),
            UppercaseLetter
                | LowercaseLetter
                | TitlecaseLetter
                | ModifierLetter
                | OtherLetter
                | DecimalNumber
                | LetterNumber
                | OtherNumber
        )
}

/// `_INTERNAL.search(text)`.
fn internal(text: &str) -> bool {
    if INTERNAL_WORDS.iter().any(|w| text.contains(w)) {
        return true;
    }
    let lead = "param '";
    text.match_indices(lead).any(|(at, _)| {
        let rest = &text[at + lead.len()..];
        let n = rest.chars().take_while(|c| word_char(*c)).count();
        n > 0 && rest.chars().nth(n) == Some('\'')
    })
}

/// `user_detail(detail)`: (what the card shows, what stays internal).
fn shown_internal(detail: &Value) -> R<(String, String)> {
    let text = text_or_empty(detail)?.trim_matches(py_space).to_owned();
    if !text.is_empty() && internal(&text) {
        return Ok((String::new(), text));
    }
    Ok((text, String::new()))
}

/// Port of `user_detail`: (what the card shows, what stays internal) for a check's detail.
pub fn user_detail(detail: String) -> Result<Value, String> {
    let (shown, internal) = shown_internal(&json!(detail))?;
    Ok(json!({"$tuple": [shown, internal]}))
}

/// The checks as `add` appends them.
struct Checks(Vec<Value>);

impl Checks {
    fn add(&mut self, cid: &str, label: &str, status: &str, detail: &str) -> R<()> {
        let (shown, internal) = shown_internal(&json!(detail))?;
        let mut row = json!({"id": cid, "label": label, "status": status, "detail": shown, "stage": "intake",
                             "sequence": self.0.len() + 1});
        if !internal.is_empty() {
            row["internal"] = json!(internal);
        }
        self.0.push(row);
        Ok(())
    }
}

fn no_get(v: &Value) -> String {
    let kind = py_type(v);
    format!("AttributeError: '{kind}' object has no attribute 'get'")
}

fn unhashable(v: &Value) -> String {
    let kind = py_type(v);
    format!("TypeError: unhashable type: '{kind}'")
}

/// `str(v or "")`.
fn text_or_empty(v: &Value) -> R<String> {
    if truthy(v) {
        py_str(v)
    } else {
        Ok(String::new())
    }
}

/// `for x in v` with Python's error for what is not iterable.
fn each(v: &Value) -> R<Vec<Value>> {
    iterate(v).ok_or_else(|| format!("TypeError: '{}' object is not iterable", py_type(v)))
}

/// `brief.get(key)` of a dict's items.
fn get<'a>(d: &'a [(Value, Value)], key: &str) -> &'a Value {
    d.iter()
        .find(|(k, _)| k.as_str() == Some(key))
        .map_or(&Value::Null, |(_, v)| v)
}

/// `_is_fea(purpose)`: `str(purpose or "").strip() == FEA_PURPOSE`.
fn is_fea(purpose: &Value) -> R<bool> {
    Ok(text_or_empty(purpose)?.trim_matches(py_space) == FEA_PURPOSE)
}

/// Whether a value can be a set member or dict key (`hash(v)` does not raise).
fn hashable(v: &Value) -> bool {
    !matches!(py_type(v), "list" | "dict" | "set")
}

/// `set(kinds or ())`'s strs; Err as `set` raises on an item it cannot hold or a value it cannot iterate.
fn kinds_of(kinds: &Value) -> R<Option<Vec<String>>> {
    if !truthy(kinds) {
        return Ok(None);
    }
    let mut out = Vec::new();
    for item in each(kinds)? {
        if !hashable(&item) {
            return Err(unhashable(&item));
        }
        if let Value::String(s) = item {
            out.push(s);
        }
    }
    Ok(Some(out))
}

/// `who[:1].upper() + who[1:]`.
fn upper_first(who: &str) -> String {
    let mut chars = who.chars();
    chars.next().map_or_else(String::new, |c| {
        c.to_uppercase().chain(chars).collect::<String>()
    })
}

/// The engine row's label and verdict inside its `try` (any Err there is the gate that could not be evaluated).
fn engine_row(
    brief: &[(Value, Value)],
    engine: &Value,
    purpose: &Value,
    input_kind: &Value,
    loose_said: Option<&str>,
) -> R<(String, bool, String)> {
    let (engine, purpose) = (py_str(engine)?, py_str(purpose)?);
    let r = validation_rs::port::check_engine_compatibility(
        engine.clone(),
        purpose.clone(),
        py_str(input_kind)?,
    )?;
    let r = items_of(&r).ok_or_else(|| no_get(&r))?;
    let ok = get(&r, "result").as_str() == Some("supported");
    let detail = if ok {
        String::new()
    } else {
        text_or_empty(get(&r, "explanation"))?
    };
    let label = registry_rs::port::engine_label(engine.clone(), true, String::new())?;
    if get(brief, "check_mode").as_str() == Some("thermal") {
        let said = format!("{label} meshes this thermal model for a conjugate heat-transfer solve");
        return Ok((said, ok, detail));
    }
    // `planned_engine_words(engine, purpose, label)`
    let mut who = if engine == "bodyfit" && NO_CORE_PURPOSES.contains(&purpose.as_str()) {
        NO_CORE_WORDS.to_owned()
    } else {
        label.clone()
    };
    let named = plan_words_rs::port::plan_engine_words(kinds_of(get(brief, "model_kinds"))?)?;
    if !named.is_empty() {
        who = named;
    }
    if who != label {
        who = upper_first(&who);
    }
    let mut said = format!(
        "{who} can mesh this part for {}",
        purposes_rs::port::purpose_label(purpose.clone())?
    );
    if ok && truthy(get(brief, "loose_surfaces")) && purpose == "external_cfd" {
        said = loose_said
            .ok_or("ValueError: the loose surfaces' words could not be made")?
            .to_owned();
    }
    Ok((said, ok, detail))
}

/// The boundary-roles row inside its `try`: (label, status, detail); Err is the vocabulary that could not be resolved.
fn roles_row(purpose: &Value, patches: &Value) -> R<(String, &'static str, String)> {
    if !hashable(purpose) {
        return Err(unhashable(purpose));
    }
    let keys = purposes_rs::port::purpose_keys()?;
    let known = iterate(&keys)
        .unwrap_or_default()
        .iter()
        .any(|k| equal(k, purpose));
    if !known {
        let said = format!("{} is not a known purpose", py_str(purpose)?);
        return Ok((ROLES_ANY.into(), UNKNOWN, said));
    }
    let key = purpose.as_str().unwrap_or_default();
    let allowed: &[&str] = admission_rules_rs::port::tables::PURPOSES
        .iter()
        .find(|p| p.0 == key)
        .map(|p| p.4)
        .unwrap_or_default();
    let items = each(patches)?;
    // `sorted({p["role"] for p in patches if p.get("role") not in allowed})`
    let mut bad: Vec<String> = Vec::new();
    for p in &items {
        let d = items_of(p).ok_or_else(|| no_get(p))?;
        let role = get(&d, "role");
        if !hashable(role) {
            return Err(unhashable(role));
        }
        if role.as_str().is_some_and(|r| allowed.contains(&r)) {
            continue;
        }
        if !d.iter().any(|(k, _)| k.as_str() == Some("role")) {
            return Err("KeyError: 'role'".into());
        }
        match role {
            Value::String(s) if !bad.contains(s) => bad.push(s.clone()),
            Value::String(_) => {}
            // (a role that is no str fails the join, or the sort beside a str)
            other => return Err(format!("TypeError: {} in the roles", py_type(other))),
        }
    }
    bad.sort();
    let label = format!(
        "{} boundary assignment(s) valid for {}",
        items.len(),
        purposes_rs::port::purpose_label(py_str(purpose)?)?
    );
    if bad.is_empty() {
        return Ok((label, PASS, String::new()));
    }
    let detail = format!("roles not admitted by {key}: {}", bad.join(", "));
    Ok((label, FAIL, detail))
}

/// `p["name"]` of a patch, with Python's errors.
fn name_of(p: &Value) -> R<Value> {
    if let Some(d) = items_of(p) {
        return d
            .iter()
            .find(|(k, _)| k.as_str() == Some("name"))
            .map(|(_, v)| v.clone())
            .ok_or_else(|| "KeyError: 'name'".to_owned());
    }
    Err(match py_type(p) {
        "str" => "TypeError: string indices must be integers, not 'str'".to_owned(),
        "list" => "TypeError: list indices must be integers or slices, not str".to_owned(),
        "tuple" => "TypeError: tuple indices must be integers or slices, not str".to_owned(),
        kind => format!("TypeError: '{kind}' object is not subscriptable"),
    })
}

/// The checks' ids and the words of the rows that say nothing of the part.
const REQ: &str = "requirements_captured";
const ENGINE: &str = "engine_compatible";
const ENGINE_ANY: &str = "Engine, purpose and input are compatible";
const ROLES: &str = "boundary_roles_valid";
const ROLES_ANY: &str = "Boundary roles are valid for the purpose";
const DIM: &str = "dimensionality_known";
const NAMES: &str = "boundary_names_unique";
const SUBMITTED: &str = "submission_authorized";

/// `sorted({n for n in names if names.count(n) > 1})` of the boundaries' names, with Python's errors.
fn dupes_of(names: &[Value]) -> R<Vec<String>> {
    let mut dupes: Vec<String> = Vec::new();
    for n in names {
        if names.iter().filter(|m| equal(m, n)).count() < 2 {
            continue;
        }
        match n {
            Value::String(s) if !dupes.contains(s) => dupes.push(s.clone()),
            Value::String(_) => {}
            other if !hashable(other) => return Err(unhashable(other)),
            other => {
                let kind = py_type(other);
                let said = format!("TypeError: a duplicated {kind} name is not read by this port");
                return Err(said);
            }
        }
    }
    dupes.sort();
    Ok(dupes)
}

/// Port of `checks_of`: the checks the brief asserts.
pub fn checks_of(brief: Value, loose_said: Option<String>) -> Result<Vec<Value>, String> {
    let brief = items_of(&brief).ok_or_else(|| no_get(&brief))?;
    let mut checks = Checks(Vec::new());
    let (purpose, engine) = (get(&brief, "purpose"), get(&brief, "engine"));
    let (input_kind, dimensionality) = (get(&brief, "input_kind"), get(&brief, "dimensionality"));
    let patches = match get(&brief, "boundary_assignments") {
        v if truthy(v) => v.clone(),
        _ => json!([]),
    };
    let thermal = get(&brief, "check_mode").as_str() == Some("thermal");

    // 1. the requirement text and the reviewer's criteria both exist
    let both = truthy(get(&brief, "requirements_text")) && truthy(get(&brief, "review_brief_text"));
    let missing = "the submission is missing its requirement summary or its reviewer criteria";
    let label = "Requirements captured and acceptance criteria written";
    let (status, why) = if both { (PASS, "") } else { (FAIL, missing) };
    checks.add(REQ, label, status, why)?;

    // 2. engine x purpose x input admissibility
    if truthy(engine) && truthy(purpose) && truthy(input_kind) {
        match engine_row(&brief, engine, purpose, input_kind, loose_said.as_deref()) {
            Ok((said, ok, detail)) => {
                checks.add(ENGINE, &said, if ok { PASS } else { FAIL }, &detail)?
            }
            Err(_) => {
                let why = "the compatibility gate could not be evaluated";
                checks.add(ENGINE, ENGINE_ANY, UNKNOWN, why)?;
            }
        }
    } else {
        let why = "engine, purpose or input kind was never settled";
        checks.add(ENGINE, ENGINE_ANY, UNKNOWN, why)?;
    }

    // 3. boundary roles are the ones this purpose admits
    if truthy(purpose) && truthy(&patches) {
        match roles_row(purpose, &patches) {
            Ok((label, status, detail)) => checks.add(ROLES, &label, status, &detail)?,
            Err(_) => {
                let why = "the boundary vocabulary could not be resolved";
                checks.add(ROLES, ROLES_ANY, UNKNOWN, why)?;
            }
        }
    } else if truthy(purpose) && is_fea(purpose)? {
        let label = "Supports and loads: set in your own solver (every face is named)";
        checks.add(ROLES, label, PASS, "")?;
    } else if truthy(purpose) && thermal {
        let label = "The air box's sides are kept as the file has them";
        checks.add(ROLES, label, PASS, "")?;
    } else if truthy(purpose) {
        let why = "no boundary assignments were declared";
        checks.add(ROLES, ROLES_ANY, UNKNOWN, why)?;
    }

    // 4. dimensionality is one the system models
    if truthy(dimensionality) && hashable(dimensionality) {
        let ok = dimensionality
            .as_str()
            .is_some_and(|d| DIMENSIONALITIES.contains(&d));
        let said = py_str(dimensionality)?;
        let label = format!("Dimensionality {said} is supported");
        let why = format!("{said} is not a modelled dimensionality");
        let (status, why) = if ok { (PASS, "") } else { (FAIL, why.as_str()) };
        checks.add(DIM, &label, status, why)?;
    } else if truthy(dimensionality) {
        checks.add(DIM, "Dimensionality is supported", UNKNOWN, "")?;
    }

    // 5. names are unique - the viewer maps a selection back by name
    let names: Vec<Value> = each(&patches)?.iter().map(name_of).collect::<R<_>>()?;
    if !names.is_empty() {
        let dupes = dupes_of(&names)?;
        let why = format!("duplicated: {}", dupes.join(", "));
        let fine = dupes.is_empty();
        let (status, why) = if fine { (PASS, "") } else { (FAIL, &*why) };
        checks.add(NAMES, "Boundary names are unique", status, why)?;
    }

    // 6. the brief was structurally admitted
    let submitted = truthy(get(&brief, "submitted"));
    let label = "Submission authorized for dispatch";
    let why = "the brief has not been submitted yet";
    let status = if submitted { PASS } else { UNKNOWN };
    checks.add(SUBMITTED, label, status, if submitted { "" } else { why })?;
    Ok(checks.0)
}
