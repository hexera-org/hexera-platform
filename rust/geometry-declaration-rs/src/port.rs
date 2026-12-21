//! The Rust port of `src/meshpipeline/application/geometry_declaration.py`: the geometry stage's declaration read back from
//! a conversation - which message is one, the case, unit and reasons it states - and the conversation with a new one.

#![forbid(unsafe_code)]

use std::sync::OnceLock;

use engine_text_rs::port::{compile, translate};
use fancy_regex::{Captures, Regex};
use ground_plane_rs::port::{iterate, type_name};
use said_kind_rs::port::{Words, fold, get};
use serde_json::{Value, json};
use vocabulary_rs::port::{str_or_empty, truthy};

const CONFIRMED_MARK: &str = "GEOMETRY CHECK (confirmed by the user):";
const THERMAL_LEAD: &str = "the thermal model";
const THERMAL_CASE: &str = "input_kind solid-assembly, for a conjugate heat-transfer solve.";
const FEA_LEAD: &str = "a solid part for structural analysis (FEA)";
const FEA_CASE: &str = "input_kind solid-body: the part itself is meshed, with no fluid around it.";
const ROLES: &str = r"Roles as the file declares them: ([^.]+)\.";
// `$` in Python is the end, or the newline that ends the text
const OPENINGS: &str = r"Openings: ([^\n]*?)\.(?: |\n?\z)";
const ROW: &str = r"([^\s;(]+) \((inlet|outlet|wall)\)";
const CHECK: &str = r#"The check told the user:((?: "[^"]+")+)\."#;
const DECLARED: &str = r"input_kind (body-surface|fluid-domain|solid-body|solid-assembly); the fluid flows (through|around) it\.";
/// `UNIT_WORDS`, by the words, each with the unit's own value.
const UNITS: [(&str, &str); 4] = [
    ("millimetres", "mm"),
    ("centimetres", "cm"),
    ("metres", "m"),
    ("inches", "in"),
];
const UNIT: &str = r"The file is in (millimetres|centimetres|metres|inches)\b";
const RESTATES: &str = concat!(
    r"fluid[ -]?(?:volume|domain|region)|body[ -]?surface|solid[ -]?body|input[ _-]?kind|\b(?:air|water|gas|",
    r"coolant)[ -]?(?:box|volume|domain|region|enclosure)\b|\b(?:another|second|extra|outer|own|",
    r"new)\s+(?:air\s+|fluid\s+|flow\s+)?(?:box|far[ -]?field|enclosure)\b|\b(?:file|part|geometry|model|it|",
    r"this)(?:'s| is| was)\s+(?:actually\s+|really\s+)?(?:the |a |an |just )?(?:wall|walls|solid|surface|",
    r"skin|shell|fluid|hollow|filled)\b|\bnot the (?:fluid|wall|solid|surface)|\b(?:internal|",
    r"external) (?:flow|cfd)\b|flows? (?:through|around|over|past|inside)"
);

/// A case-sensitive pattern of this module, compiled once, and its first match's groups.
macro_rules! first {
    ($pattern:ident, $text:expr) => {{
        static R: OnceLock<Regex> = OnceLock::new();
        let rx = R.get_or_init(|| compile(&translate($pattern, false)));
        rx.captures($text).ok().flatten()
    }};
}

fn group<'t>(m: &Captures<'t>, i: usize) -> &'t str {
    m.get(i).map_or("", |g| g.as_str())
}

/// `str(v)`.
fn py_str(v: &Value) -> Result<String, String> {
    if let Value::String(s) = v {
        return Ok(s.clone());
    }
    let list = str_or_empty(&json!([v]))?;
    Ok(list[1..list.len() - 1].to_owned())
}

/// `str(m.get("content", ""))`.
fn content(m: &Value) -> Result<String, String> {
    get(m, "content")
        .flatten()
        .map_or(Ok(String::new()), py_str)
}

/// `is_declaration`; Python's AttributeError for what is no mapping.
fn declares(m: &Value) -> Result<bool, String> {
    let role = get(m, "role").ok_or_else(|| {
        format!(
            "AttributeError: '{}' object has no attribute 'get'",
            type_name(m)
        )
    })?;
    Ok(
        role.and_then(Value::as_str) == Some("assistant")
            && content(m)?.starts_with(CONFIRMED_MARK),
    )
}

/// Port of `is_declaration`.
pub fn is_declaration(m: Value) -> Result<bool, String> {
    declares(&m)
}

/// `messages or []`, iterated.
fn items(messages: Option<Value>) -> Result<Vec<Value>, String> {
    messages
        .filter(truthy)
        .map_or(Ok(Vec::new()), |m| iterate(&m))
}

/// The latest declaration: its place among the messages, and its words.
fn latest(messages: &[Value]) -> Result<Option<(usize, String)>, String> {
    for (i, m) in messages.iter().enumerate().rev() {
        if get(m, "").is_some() && declares(m)? {
            return Ok(Some((i, content(m)?)));
        }
    }
    Ok(None)
}

/// Port of `roles_reason_of`: the reason the latest declaration gives for its openings' roles, or "".
pub fn roles_reason_of(
    messages: Option<Value>,
    assignments: Option<Value>,
) -> Result<String, String> {
    let Some((_, text)) = latest(&items(messages)?)? else {
        return Ok(String::new());
    };
    let Some(found) = first!(ROLES, &text) else {
        return Ok(String::new());
    };
    if let Some(assignments) = assignments.filter(|a| !a.is_null()) {
        let mut now: Vec<(String, String)> = Vec::new();
        for a in items(Some(assignments))?
            .iter()
            .filter(|a| get(a, "").is_some())
        {
            let at = |key: &str| get(a, key).flatten().unwrap_or(&Value::Null);
            let role = if truthy(at("role")) {
                at("role")
            } else {
                at("type")
            };
            now.push((py_str(at("name"))?, str_or_empty(role)?));
        }
        // each name once, its last row's role
        let role_in = |rows: &[(String, String)], name: &str| {
            rows.iter()
                .rev()
                .find(|(n, _)| n == name)
                .map(|(_, r)| r.clone())
        };
        static R: OnceLock<Regex> = OnceLock::new();
        let row = R.get_or_init(|| compile(&translate(ROW, false)));
        let openings = first!(OPENINGS, &text)
            .map(|m| group(&m, 1).to_owned())
            .unwrap_or_default();
        let declared = row.captures_iter(&openings).filter_map(Result::ok);
        let declared: Vec<_> = declared
            .map(|m| (group(&m, 1).to_owned(), group(&m, 2).to_owned()))
            .collect();
        let kept = |(name, _): &(String, String)| role_in(&now, name) == role_in(&declared, name);
        if declared.is_empty() || !declared.iter().all(kept) {
            return Ok(String::new());
        }
    }
    let space = |c: char| c.is_whitespace() || ('\u{1C}'..='\u{1F}').contains(&c);
    Ok(group(&found, 1).trim_matches(space).to_owned())
}

/// Port of `check_said_of`: the lines the latest declaration carries from the check, in order.
pub fn check_said_of(messages: Option<Value>) -> Result<Vec<String>, String> {
    let Some((_, text)) = latest(&items(messages)?)? else {
        return Ok(Vec::new());
    };
    // each line stands between its own two quotes: every second piece
    let lines = first!(CHECK, &text)
        .map(|m| group(&m, 1))
        .unwrap_or_default();
    Ok(lines
        .split('"')
        .skip(1)
        .step_by(2)
        .map(str::to_owned)
        .collect())
}

fn leads(text: &str, lead: &str) -> bool {
    let rest = text
        .strip_prefix(CONFIRMED_MARK)
        .and_then(|r| r.strip_prefix(' '));
    rest.is_some_and(|r| r.starts_with(lead))
}

/// Port of `fea_declared`: whether the latest declaration is an FEA part's.
pub fn fea_declared(messages: Option<Value>) -> Result<bool, String> {
    Ok(latest(&items(messages)?)?.is_some_and(|(_, text)| leads(&text, FEA_LEAD)))
}

/// Port of `thermal_declared`: whether the latest declaration is a whole thermal model's.
pub fn thermal_declared(messages: Option<Value>) -> Result<bool, String> {
    Ok(latest(&items(messages)?)?.is_some_and(|(_, text)| leads(&text, THERMAL_LEAD)))
}

/// Port of `declared_case`: (purpose, input kind) as the user confirmed them, unless the chat may have corrected it.
pub fn declared_case(messages: Option<Value>) -> Result<Option<Value>, String> {
    let messages = items(messages)?;
    let Some((at, text)) = latest(&messages)? else {
        return Ok(None);
    };
    let case = if let Some(m) = first!(DECLARED, &text) {
        match (group(&m, 1), group(&m, 2)) {
            (kind @ "solid-assembly", _) => ("conjugate_heat_transfer", kind.to_owned()),
            (kind, "through") => ("internal_cfd", kind.to_owned()),
            (kind, _) => ("external_cfd", kind.to_owned()),
        }
    } else if leads(&text, THERMAL_LEAD) && text.contains(THERMAL_CASE) {
        ("conjugate_heat_transfer", "solid-assembly".to_owned())
    } else if leads(&text, FEA_LEAD) && text.contains(FEA_CASE) {
        ("structural", "solid-body".to_owned())
    } else {
        return Ok(None);
    };
    static R: OnceLock<Words> = OnceLock::new();
    let restates = R.get_or_init(|| Words::new(RESTATES));
    for m in &messages[at + 1..] {
        let user = get(m, "role").flatten().and_then(Value::as_str) == Some("user");
        if user && restates.found(&fold(&content(m)?)) {
            return Ok(None);
        }
    }
    Ok(Some(json!({ "$tuple": [case.0, case.1] })))
}

/// Port of `declared_unit`: the file's unit as the user confirmed it, "" when the latest declaration states none.
pub fn declared_unit(messages: Option<Value>) -> Result<String, String> {
    let Some((_, text)) = latest(&items(messages)?)? else {
        return Ok(String::new());
    };
    let words = first!(UNIT, &text)
        .map(|m| group(&m, 1))
        .unwrap_or_default();
    Ok(UNITS
        .iter()
        .find(|(w, _)| *w == words)
        .map_or("", |(_, unit)| unit)
        .to_owned())
}

fn declaration(message: String) -> Value {
    json!({ "role": "assistant", "content": message })
}

/// Port of `with_declaration`: the conversation with this confirmation as its only one.
pub fn with_declaration(messages: Option<Value>, message: String) -> Result<Vec<Value>, String> {
    let mut out = Vec::new();
    for m in items(messages)? {
        if !declares(&m)? {
            out.push(m);
        }
    }
    out.push(declaration(message));
    Ok(out)
}

/// Port of `replace_declaration`: the conversation with its declaration re-worded where it stands, appended when none.
pub fn replace_declaration(messages: Option<Value>, message: String) -> Result<Vec<Value>, String> {
    let mut out = Vec::new();
    let mut new = Some(declaration(message));
    for m in items(messages)? {
        if declares(&m)? {
            out.extend(new.take());
        } else {
            out.push(m);
        }
    }
    out.extend(new);
    Ok(out)
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn a_declaration_gives_its_case_until_the_user_corrects_it() {
        let said = format!(
            "{CONFIRMED_MARK} the file is a tube, input_kind body-surface; the fluid flows through it."
        );
        let mut all = vec![declaration(said)];
        let case = |all: &[Value]| declared_case(Some(json!(all))).unwrap();
        assert_eq!(case(&all).unwrap()["$tuple"][0], "internal_cfd");
        all.push(json!({"role": "user", "content": "thanks"}));
        assert!(case(&all).is_some());
        all.push(json!({"role": "user", "content": "the part is actually solid"}));
        assert_eq!(case(&all), None);
    }

    #[test]
    fn a_new_declaration_takes_the_old_ones_place() {
        let user = json!({"role": "user", "content": "hi"});
        let old = declaration(format!("{CONFIRMED_MARK} The file is in metres."));
        let all = Some(json!([user, old, old, user]));
        assert_eq!(declared_unit(all.clone()).as_deref(), Ok("m"));
        let new = replace_declaration(all.clone(), "new".into()).unwrap();
        assert_eq!(new, [user.clone(), declaration("new".into()), user.clone()]);
        assert_eq!(
            with_declaration(all, "new".into()).unwrap(),
            [user.clone(), user, declaration("new".into())]
        );
    }
}
