//! The Rust port of `src/meshpipeline/agents/intake/executor_case.py`: the case the user wants meshed now (the
//! latest word on the analysis), the input kind the stage confirmed over the model's word and the user's own
//! correction of it (KIND-1), a submission told from the one before, and the identity of what is authorized.

#![forbid(unsafe_code)]

use display_names_rs::port::{INPUT_KINDS, py_space};
use geometry_declaration_rs::port::is_declaration;
use patch_names_rs::port::casefold;
use serde_json::{Value, json};
use turn_rs::port::dicts::{dict_value, hashable, items_of, iterate, py_type};
use turn_rs::port::{at, at_or, equal, is_mapping, items, joined, lone, mappings, py_str, text_at};
use vocabulary_rs::port::{str_or_empty, truthy};

/// `INTAKE_CATEGORIES`: each intake tool's category.
const INTAKE_CATEGORIES: [(&str, &str); 7] = [
    ("web_search", "research"),
    ("recommend_compatible_engines", "recommendation"),
    ("propose_engine_selection", "selection"),
    ("preview_selected_admission", "admission"),
    ("submit_requirements", "submission"),
    ("look_up_mesh", "research"),
    ("send_back_change", "change"),
];
/// `SOME_FLOW`: a flow whose words say neither through nor around it.
const SOME_FLOW: &str = "flow";
/// `STRUCTURAL_KEPT`: the input kinds a structural request keeps as written.
const STRUCTURAL_KEPT: [&str; 3] = ["solid-body", "planar-domain", ""];
const STRUCTURAL: &str = "structural";
const SOLID_BODY: &str = "solid-body";
/// `application/purpose_map.ROUTE_FEA` and `ROUTES`: what a settled reading's route is.
const ROUTE_FEA: &str = "fea";
const ROUTES: [&str; 3] = ["flow", ROUTE_FEA, "electronics"];
/// `plan_submission.REPAIR_CASE`'s purpose and input kind.
const REPAIR_CASE: (&str, &str) = (STRUCTURAL, SOLID_BODY);
/// What `_plain_words` strips from both ends.
const QUOTE_ENDS: &str = " \"'.,;:!?";
/// A lone surrogate U+D800+k travels inside the port as U+10F800+k, which a Rust str can hold.
const CARRIED: u32 = 0x10F800;
const SHIFT: u32 = CARRIED - 0xD800;

// ------------------------------------------------------------------------------------------------
// Python's values

fn carry(p: u32) -> Option<char> {
    char::from_u32(if (0xD800..0xE000).contains(&p) {
        p + SHIFT
    } else {
        p
    })
}

/// A str as the port carries it; one holding the carried range itself is refused (the two could not be told apart).
fn own(s: String) -> Result<String, String> {
    match s.chars().any(|c| u32::from(c) >= CARRIED) {
        true => Err("ValueError: a str holding U+10F800..U+10FFFF is not read by this port".into()),
        false => Ok(s),
    }
}

/// A value from the bindings with every str holding a lone surrogate carried.
fn carried(v: Value) -> Result<Value, String> {
    if let Some(points) = lone(&v) {
        return Ok(Value::String(
            points.into_iter().filter_map(carry).collect(),
        ));
    }
    let pair = |(k, x): (String, Value)| -> Result<_, String> { Ok((own(k)?, carried(x)?)) };
    Ok(match v {
        Value::String(s) => Value::String(own(s)?),
        Value::Array(a) => Value::Array(a.into_iter().map(carried).collect::<Result<_, _>>()?),
        Value::Object(m) => Value::Object(m.into_iter().map(pair).collect::<Result<_, String>>()?),
        other => other,
    })
}

/// A value for the bindings: every carried lone surrogate back as Python's own (`$codepoints`).
fn back(v: Value) -> Value {
    let point = |c: char| u32::from(c) - if u32::from(c) >= CARRIED { SHIFT } else { 0 };
    let held = |s: &str| s.chars().any(|c| u32::from(c) >= CARRIED);
    let keyed = |p: &Vec<(Value, Value)>| p.iter().any(|(k, _)| k.as_str().is_some_and(held));
    match v {
        Value::String(s) if held(&s) => {
            json!({ "$codepoints": s.chars().map(point).collect::<Vec<_>>() })
        }
        Value::Array(a) => Value::Array(a.into_iter().map(back).collect()),
        Value::Object(m) => match items_of(&Value::Object(m.clone())).filter(keyed) {
            Some(p) => {
                json!({ "$dict": p.into_iter().map(|(k, x)| [back(k), back(x)]).collect::<Vec<_>>() })
            }
            None => Value::Object(m.into_iter().map(|(k, x)| (k, back(x))).collect()),
        },
        other => other,
    }
}

/// `str.strip()`.
fn strip(s: &str) -> &str {
    s.trim_matches(py_space)
}

/// `str(v.get(key) or "").strip()`.
fn stripped_at(v: &Value, key: &str) -> Result<String, String> {
    Ok(strip(&text_at(v, key)?).to_owned())
}

/// `{**args, key: value}`.
fn with_key(args: &Value, key: &str, value: Value) -> Value {
    let mut pairs = items_of(args).unwrap_or_default();
    match pairs.iter_mut().find(|(k, _)| k.as_str() == Some(key)) {
        Some(slot) => slot.1 = value,
        None => pairs.push((json!(key), value)),
    }
    dict_value(pairs)
}

/// `(tuple(declared_case) + ("", ""))[:2]`.
fn first_two(declared: &Value) -> Result<(Value, Value), String> {
    let mut all = items(declared)?.into_iter().chain([json!(""), json!("")]);
    let purpose = all.next().unwrap_or_default();
    Ok((purpose, all.next().unwrap_or_default()))
}

fn is_input_kind(kind: &Value) -> bool {
    kind.as_str()
        .is_some_and(|k| INPUT_KINDS.iter().any(|(key, _)| *key == k))
}

fn is_purpose(purpose: &str) -> Result<bool, String> {
    let keys = purposes_rs::port::purpose_keys()?;
    let keys = keys.get("$tuple").and_then(Value::as_array);
    Ok(keys.is_some_and(|k| k.iter().any(|p| p.as_str() == Some(purpose))))
}

fn tuple(items: Vec<Value>) -> Value {
    json!({ "$tuple": items })
}

// ------------------------------------------------------------------------------------------------
// the exports

/// Port of `same_submission`: every value equal, and the same notes in the same words.
pub fn same_submission(a: Value, b: Value) -> Result<bool, String> {
    fn plain(p: Value) -> Result<Vec<(Value, Value)>, String> {
        let mut p = turn_rs::port::dicts::py_dict(&Some(carried(p)?))?;
        let notes = p.iter().find(|(k, _)| k.as_str() == Some("user_notes"));
        let notes = notes.map_or(Value::Null, |(_, v)| v.clone());
        let mut texts = Vec::new();
        for n in items(&notes)? {
            if is_mapping(&n) {
                texts.push(at(&n, "text")?);
            }
        }
        match p.iter_mut().find(|(k, _)| k.as_str() == Some("user_notes")) {
            Some(slot) => slot.1 = Value::Array(texts),
            None => p.push((json!("user_notes"), Value::Array(texts))),
        }
        Ok(p)
    }
    let (a, b) = (dict_value(plain(a)?), dict_value(plain(b)?));
    Ok(same(&a, &b))
}

/// `a == b` inside a container, where Python compares by identity first: the bindings make every NaN the one
/// `math.nan`, so a NaN equals a NaN there (two distinct NaN objects cross the bindings alike).
fn same(a: &Value, b: &Value) -> bool {
    let nan = |v: &Value| {
        v.as_object().and_then(vocabulary_rs::port::marker) == Some(("$num", &json!("NaN")))
    };
    if nan(a) && nan(b) {
        return true;
    }
    if let (Some(x), Some(y)) = (items_of(a), items_of(b)) {
        let found = |(k, v): &(Value, Value)| y.iter().any(|(l, w)| same(k, l) && same(v, w));
        return x.len() == y.len() && x.iter().all(found);
    }
    let kind = py_type(a);
    match (iterate(a), iterate(b)) {
        (Some(x), Some(y)) if kind == py_type(b) && kind == "set" => {
            x.len() == y.len() && x.iter().all(|p| y.iter().any(|q| same(p, q)))
        }
        (Some(x), Some(y)) if kind == py_type(b) && matches!(kind, "list" | "tuple") => {
            x.len() == y.len() && x.iter().zip(&y).all(|(p, q)| same(p, q))
        }
        _ => equal(a, b),
    }
}

/// Port of `category_of`: `INTAKE_CATEGORIES.get(tool, "unknown")`.
pub fn category_of(tool: Value) -> Result<String, String> {
    let tool = carried(tool)?;
    hashable(&tool)?;
    let found = INTAKE_CATEGORIES.iter().find(|(t, _)| tool == *t);
    Ok(found.map_or("unknown", |(_, c)| c).to_owned())
}

/// Port of `said_after_stage`: the user's own messages after the latest stage confirmation; None without one.
pub fn said_after_stage(conversation: Value) -> Result<Value, String> {
    Ok(back(json!(after_stage(&carried(conversation)?)?)))
}

/// `said_after_stage` of a carried conversation.
fn after_stage(conversation: &Value) -> Result<Option<Vec<String>>, String> {
    let msgs = mappings(conversation)?;
    let mut last = None;
    for (i, m) in msgs.iter().enumerate() {
        if is_declaration(m.clone())? {
            last = Some(i);
        }
    }
    let Some(last) = last else {
        return Ok(None);
    };
    let mut out = Vec::new();
    for m in &msgs[last + 1..] {
        if at(m, "role")? == "user" {
            let text = text_at(m, "content")?;
            if !strip(&text).is_empty() {
                out.push(text);
            }
        }
    }
    Ok(Some(out))
}

/// Port of `plan_line`: the plan step's line for this plan (`flow.plan_line`).
pub fn plan_line(conversation: Value, payload: Option<Value>) -> Result<String, String> {
    let conversation = carried(conversation)?;
    let conversation = if truthy(&conversation) {
        conversation
    } else {
        tuple(Vec::new())
    };
    flow_rs::port::plan_line(Some(conversation), payload.map(carried).transpose()?)
}

/// Port of `fea_part_kind`: a structural request's input kind is the part itself, whatever the model wrote.
pub fn fea_part_kind(given: Value) -> Result<Value, String> {
    let args = carried(given.clone())?;
    if is_mapping(&args)
        && text_at(&args, "purpose")? == STRUCTURAL
        && !STRUCTURAL_KEPT.contains(&text_at(&args, "input_kind")?.as_str())
    {
        return Ok(back(with_key(&args, "input_kind", json!(SOLID_BODY))));
    }
    Ok(given)
}

/// Port of `stage_part_kind`: the input kind the user confirmed on the stage, over any other word the model wrote
/// for it; (args, note).
pub fn stage_part_kind(given: Value, declared_case: Value) -> Result<Value, String> {
    let (args, declared_case) = (carried(given.clone())?, carried(declared_case)?);
    let unchanged = Ok(tuple(vec![given, json!("")]));
    if !is_mapping(&args) || !truthy(&declared_case) {
        return unchanged;
    }
    let (d_purpose, d_kind) = first_two(&declared_case)?;
    let purpose = stripped_at(&args, "purpose")?;
    let kind = stripped_at(&args, "input_kind")?;
    if kind.is_empty()
        || d_kind == kind.as_str()
        || d_purpose != purpose.as_str()
        || !is_purpose(&purpose)?
        || !is_input_kind(&d_kind)
    {
        return unchanged;
    }
    if purpose == STRUCTURAL && STRUCTURAL_KEPT.contains(&kind.as_str()) {
        return unchanged;
    }
    let d_kind = d_kind.as_str().unwrap_or_default();
    let note = format!(
        "input_kind is '{d_kind}', as the user confirmed on the geometry stage - the payload said \
         '{kind}', which the user never said. The stage's kind is what is meshed; keep it as the \
         stage has it, and do not mention the change unless the user asks. Only if the USER said \
         otherwise in the chat after the stage, call again with input_kind '{kind}' and \
         input_kind_user_words set to their words, copied exactly."
    );
    let args = with_key(&args, "input_kind", json!(d_kind));
    Ok(back(tuple(vec![args, json!(note)])))
}

/// `_plain_words`: casefolded, curly quotes made straight, spaces collapsed, quote marks and punctuation stripped.
fn plain_words(text: &str) -> String {
    let t = casefold(&text.replace(['\u{2019}', '\u{2018}'], "'"));
    joined(&t)
        .trim_matches(|c| QUOTE_ENDS.contains(c))
        .to_owned()
}

/// Port of `kind_said_by_user` (KIND-1): the user's own correction of the stage's input kind wins, when the model
/// quotes their words for it and the words are in a message they wrote after the stage.
pub fn kind_said_by_user(
    args: Value,
    declared_case: Value,
    quote: Value,
    said_after: Value,
) -> Result<bool, String> {
    let (args, declared_case) = (carried(args)?, carried(declared_case)?);
    let (quote, said_after) = (carried(quote)?, carried(said_after)?);
    if !is_mapping(&args) || !truthy(&declared_case) || !truthy(&said_after) {
        return Ok(false);
    }
    let (d_purpose, d_kind) = first_two(&declared_case)?;
    let kind = stripped_at(&args, "input_kind")?;
    if d_purpose != stripped_at(&args, "purpose")?.as_str()
        || kind.is_empty()
        || d_kind == kind.as_str()
        || !is_input_kind(&json!(kind))
    {
        return Ok(false);
    }
    let q = plain_words(&str_or_empty(&quote)?);
    if q.chars().count() < 8 || q.split(py_space).filter(|w| !w.is_empty()).count() < 2 {
        return Ok(false);
    }
    for text in items(&said_after)? {
        if plain_words(&str_or_empty(&text)?).contains(&q) {
            return Ok(true);
        }
    }
    Ok(false)
}

/// Port of `authorization_signature_of`: the identity of what the session has authorized.
pub fn authorization_signature_of(
    selection: Value,
    pending: Value,
    approval: Value,
) -> Result<Value, String> {
    let (selection, pending, approval) =
        (carried(selection)?, carried(pending)?, carried(approval)?);
    let field = |v: &Value, key: &str| str_or_empty(&at_or(v, key)?);
    let signature = [
        field(&selection, "id")?,
        field(&selection, "confirmed")?,
        field(&pending, "fingerprint")?,
        field(&pending, "revision")?,
        field(&pending, "verdict")?,
        field(&approval, "id")?,
        field(&approval, "status")?,
    ]
    .join("|");
    Ok(back(json!(signature)))
}

// ------------------------------------------------------------------------------------------------
// the session's case

/// The session's fields `current_purpose`, `fea_path` and `case_now` read: `tuple(declared_case or ())`, the
/// conversation, and the user's texts as given.
struct Session {
    declared: Value,
    conversation: Value,
    user_texts: Value,
}

impl Session {
    fn of(case: Value, conversation: Value, user_texts: Value) -> Result<Self, String> {
        Ok(Self {
            declared: carried(case)?,
            conversation: carried(conversation)?,
            user_texts: carried(user_texts)?,
        })
    }

    /// The user's words as messages; `reading_for` of them.
    fn reading(&self) -> Result<Option<Value>, String> {
        let mut said = Vec::new();
        for t in items(&self.user_texts)? {
            said.push(json!({ "role": "user", "content": py_str(&t)? }));
        }
        if said.is_empty() {
            return Ok(None);
        }
        purpose_map_rs::port::reading_for_data(Value::Array(said)).map(Some)
    }

    /// `tuple(declared_case or ())`.
    fn case(&self) -> Result<Vec<Value>, String> {
        items(&self.declared)
    }

    /// `current_purpose`: a purpose key, SOME_FLOW, "" - or the stage's own value.
    fn purpose(&self) -> Result<Value, String> {
        if let Some(stage) = self.case()?.first() {
            let structural = *stage == STRUCTURAL;
            for text in after_stage(&self.conversation)?
                .unwrap_or_default()
                .into_iter()
                .rev()
            {
                let reading = purpose_map_rs::port::named_analysis_data(text)?;
                let (route, topology) = route_of(&reading);
                if !ROUTES.contains(&route.as_str()) {
                    continue;
                }
                if (route == ROUTE_FEA) == structural {
                    return Ok(stage.clone());
                }
                let now = if route == ROUTE_FEA {
                    STRUCTURAL
                } else {
                    flow_purpose(&topology)
                };
                return Ok(json!(now));
            }
            return Ok(stage.clone());
        }
        let Some(reading) = self.reading()? else {
            return Ok(json!(""));
        };
        let (route, topology) = route_of(&reading);
        Ok(json!(if route == ROUTE_FEA {
            STRUCTURAL
        } else if ROUTES.contains(&route.as_str()) {
            flow_purpose(&topology)
        } else {
            ""
        }))
    }
}

/// A reading's route and topology.
fn route_of(reading: &Value) -> (String, String) {
    let field = |key: &str| {
        reading
            .get(key)
            .and_then(Value::as_str)
            .unwrap_or_default()
            .to_owned()
    };
    (field("route"), field("topology"))
}

/// `_flow_purpose`.
fn flow_purpose(topology: &str) -> &'static str {
    match topology {
        "internal" => "internal_cfd",
        "external" => "external_cfd",
        _ => SOME_FLOW,
    }
}

/// Port of `current_purpose_data`: what the user wants the mesh for now.
pub fn current_purpose_data(
    declared_case: Value,
    conversation: Value,
    user_texts: Value,
) -> Result<Value, String> {
    Ok(back(
        Session::of(declared_case, conversation, user_texts)?.purpose()?,
    ))
}

/// Port of `fea_path_data`: whether the session is an FEA part.
pub fn fea_path_data(
    declared_case: Value,
    conversation: Value,
    user_texts: Value,
) -> Result<bool, String> {
    let st = Session::of(declared_case, conversation, user_texts)?;
    let case = st.case()?;
    if let Some(stage) = case.first() {
        let now = st.purpose()?;
        if truthy(&now) && !equal(&now, stage) && (now == STRUCTURAL) != (*stage == STRUCTURAL) {
            return Ok(now == STRUCTURAL);
        }
        let solid = |k: &Value| *k == SOLID_BODY || *k == "";
        return Ok(*stage == STRUCTURAL && case.get(1).is_none_or(solid));
    }
    Ok(st.reading()?.is_some_and(|r| route_of(&r).0 == ROUTE_FEA))
}

/// Port of `case_now_data`: (purpose, input kind) of the case the user wants meshed now.
pub fn case_now_data(
    declared_case: Value,
    conversation: Value,
    user_texts: Value,
) -> Result<Option<Value>, String> {
    let st = Session::of(declared_case, conversation, user_texts)?;
    let pair = |p: &Value, k: &Value| Ok(Some(back(tuple(vec![p.clone(), k.clone()]))));
    let said = match truthy(&st.conversation) {
        true => st.conversation.clone(),
        false => tuple(Vec::new()),
    };
    if flow_rs::port::repair_only(said)? {
        return pair(&json!(REPAIR_CASE.0), &json!(REPAIR_CASE.1));
    }
    let now = st.purpose()?;
    let case = &st.case()?;
    if let Some(stage) = case.first().filter(|s| equal(&now, s)) {
        return pair(stage, case.get(1).unwrap_or(&json!("")));
    }
    if now == STRUCTURAL {
        return pair(&now, &json!(SOLID_BODY));
    }
    hashable(&now)?;
    if now.as_str().map(is_purpose).transpose()? == Some(true) {
        return pair(&now, &json!(""));
    }
    match case.first() {
        Some(p) if !truthy(&now) => {
            let k = case.get(1).ok_or("IndexError: tuple index out of range")?;
            pair(p, k)
        }
        _ => Ok(None),
    }
}

/// Port of `analysis_changed_since_naming_data`: whether the user wants another case now than when they last named
/// `engine` in their own words.
pub fn analysis_changed_since_naming_data(
    declared_case: Value,
    conversation: Value,
    user_texts: Value,
    engine: Value,
) -> Result<bool, String> {
    let st = Session::of(declared_case, conversation, user_texts)?;
    let engine = carried(engine)?;
    let conv = mappings(&st.conversation)?;
    let mut named = None;
    for (i, m) in conv.iter().enumerate() {
        if at(m, "role")? == "user" {
            let engines =
                vocabulary_rs::port::engines_named_in(text_at(m, "content")?, String::new())?;
            if engines.iter().any(|e| engine == e.as_str()) {
                named = Some(i);
            }
        }
    }
    let Some(named) = named else {
        return Ok(false);
    };
    let then_conv = conv[..=named].to_vec();
    let case = geometry_declaration_rs::port::declared_case(Some(Value::Array(then_conv.clone())))?;
    let mut user_texts = Vec::new();
    for m in &then_conv {
        if at(m, "role")? == "user" {
            user_texts.push(json!(text_at(m, "content")?));
        }
    }
    let then = Session {
        declared: case.unwrap_or_default(),
        conversation: Value::Array(then_conv),
        user_texts: Value::Array(user_texts),
    };
    Ok(!equal(&then.purpose()?, &st.purpose()?))
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn a_flow_named_without_its_way_is_some_flow() {
        assert_eq!(flow_purpose("around"), SOME_FLOW);
        let lone = json!({"$utf16": [104, 55357]});
        assert_eq!(
            carried(lone).map(back),
            Ok(json!({"$codepoints": [104, 55357]}))
        );
        assert_eq!(flow_purpose("internal"), "internal_cfd");
    }

    #[test]
    fn the_quote_is_compared_in_plain_words() {
        assert_eq!(
            plain_words("  \u{201c}The  AIR box\u{2019}s!! "),
            "\u{201c}the air box's"
        );
        assert_eq!(plain_words("Stra\u{df}e"), "strasse");
    }

    #[test]
    fn a_tool_with_no_category_is_unknown() {
        assert_eq!(category_of(json!("x")).as_deref(), Ok("unknown"));
    }
}
