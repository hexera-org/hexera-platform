//! The Rust port of `src/meshpipeline/agents/intake/message_words.py`: the words of one chat message, read as values -
//! whether they are owed an answer while the part is drawn, the plan step's line, the route and analysis the
//! conversation holds, a typed answer to the purpose question, a turn that is ours, and the asks since the last run.

#![forbid(unsafe_code)]

use std::sync::OnceLock;

use flow_rs::port::{asks_something, is_upload_greeting, latest_declaration, stage_continue};
use geometry_declaration_rs::port::fea_declared;
use ground_plane_rs::port::{iterate, type_name};
use plan_talk_rs::port::words_of;
use purpose_map_rs::port::{opus_route_data, own_choices, reading_for_data};
use said_kind_rs::port::Words;
use serde_json::{Value, json};
use turn_rs::port::dicts::{dict_value, items_of, marker};
use turn_rs::port::{at, at_or, is_mapping, lone, text_at};
use user_notes_rs::port::{clicked_among, system_written};
use vocabulary_rs::port::{str_or_empty, truthy};

/// `_ACKS`: the words a bare acknowledgement is made of.
const ACKS: [&str; 12] = [
    "ok", "okay", "k", "yes", "yep", "sure", "fine", "cool", "go", "proceed", "continue", "next",
];
/// `purpose_map.ROUTE_FEA`, `purpose_map.ROUTE_FLOW`.
const ROUTE_FEA: &str = "fea";
const ROUTE_FLOW: &str = "flow";
/// `plan_go._PLAIN_GO`.
const PLAIN_GO: &str = concat!(
    r"^(?:go|go go|go ahead|go on|lets go|let s go|proceed|start|start it|start the mesh|",
    r"start meshing|mesh it|run it|do it)(?: now| please)?$"
);
/// `geometry_hold.CHECK_FAILED_LINE` and `CHECK_FAILED_CHOICES` (geometry_hold is not ported yet): what
/// `purpose_map.choices_for` offers under the line of a part check that did not finish.
const CHECK_FAILED_LINE: &str =
    "The part check did not finish. Check it again, or carry on without it."; // recorded-literal: geometry_hold.CHECK_FAILED_LINE, a constant the original takes from an unported module
const CHECK_FAILED_CHOICES: [(&str, &str); 2] = [
    ("Check again", "Check again"),
    ("Carry on without it", "Carry on without the part check"),
];

/// A lone surrogate (a message cut mid-emoji) travels inside the port as U+10F800+k, as card-form-edit-rs carries it.
const LONE: u32 = 0x10F800;
const SURROGATE: u32 = 0xD800;

/// A value from the bindings with its lone-surrogate strs (`$utf16`, `$codepoints`) carried; a str holding a character
/// of the carrying range itself is refused, since the port could not tell the two apart.
fn unlone(v: Value) -> Result<Value, String> {
    let own = |s: String| match s.chars().any(|c| u32::from(c) >= LONE) {
        true => {
            Err("ValueError: a str holding U+10F800..U+10FFFF is not read by this port".to_owned())
        }
        false => Ok(s),
    };
    if let Some(points) = lone(&v) {
        let carry = |p: u32| match p {
            SURROGATE..=0xDFFF => char::from_u32(p - SURROGATE + LONE),
            _ => char::from_u32(p),
        };
        let carried: Option<String> = points.into_iter().map(carry).collect();
        return carried
            .map(Value::String)
            .ok_or_else(|| "ValueError: not a code point".to_owned());
    }
    if let Some(pairs) = items_of(&v).filter(|_| marker(&v).is_some_and(|(k, _)| k == "$dict")) {
        let pairs: Result<Vec<_>, String> = pairs
            .into_iter()
            .map(|(k, x)| Ok((unlone(k)?, unlone(x)?)))
            .collect();
        return Ok(dict_value(pairs?));
    }
    Ok(match v {
        Value::String(s) => Value::String(own(s)?),
        Value::Array(a) => Value::Array(a.into_iter().map(unlone).collect::<Result<_, _>>()?),
        Value::Object(m) => Value::Object(
            m.into_iter()
                .map(|(k, x)| Ok((own(k)?, unlone(x)?)))
                .collect::<Result<_, String>>()?,
        ),
        other => other,
    })
}

/// A value for the bindings: each carried lone surrogate back as Python's own (`$codepoints`).
fn relone(v: Value) -> Value {
    let point = |c: char| match u32::from(c) {
        n if n >= LONE => n - LONE + SURROGATE,
        n => n,
    };
    let carries = |s: &str| s.chars().any(|c| u32::from(c) >= LONE);
    if let Some(pairs) =
        items_of(&v).filter(|p| p.iter().any(|(k, _)| k.as_str().is_some_and(carries)))
    {
        let pairs: Vec<Value> = pairs
            .into_iter()
            .map(|(k, x)| json!([relone(k), relone(x)]))
            .collect();
        return json!({ "$dict": pairs });
    }
    match v {
        Value::String(s) if carries(&s) => {
            json!({ "$codepoints": s.chars().map(point).collect::<Vec<u32>>() })
        }
        Value::Array(a) => Value::Array(a.into_iter().map(relone).collect()),
        Value::Object(m) => Value::Object(m.into_iter().map(|(k, x)| (k, relone(x))).collect()),
        other => other,
    }
}

/// `str.isspace` for one character.
fn space(c: char) -> bool {
    c.is_whitespace() || ('\u{1C}'..='\u{1F}').contains(&c)
}

fn strip(text: &str) -> &str {
    text.trim_matches(space)
}

/// `messages[:-1]`.
fn before_last(messages: &[Value]) -> &[Value] {
    &messages[..messages.len().saturating_sub(1)]
}

/// `messages[:-1]` of any value, as far as its dicts go: a str or bytes slice holds none; Python's error for a value
/// that takes no slice.
fn but_last(messages: &Value) -> Result<Vec<Value>, String> {
    if is_mapping(messages) {
        return Err("KeyError: slice(None, -1, None)".to_owned());
    }
    match (messages, type_name(messages)) {
        (Value::Array(all), _) => Ok(before_last(all).to_vec()),
        (_, "tuple") => Ok(before_last(&iterate(messages)?).to_vec()),
        (_, "str" | "bytes") => Ok(Vec::new()),
        (_, kind) => Err(format!("TypeError: '{kind}' object is not subscriptable")),
    }
}

/// What the assistant said last among `messages`: `str(m.get("content") or "")` of the newest assistant message.
fn said_last(messages: &[Value]) -> Result<String, String> {
    for m in messages.iter().rev() {
        if is_mapping(m) && at(m, "role")? == "assistant" {
            return text_at(m, "content");
        }
    }
    Ok(String::new())
}

/// Port of `words_owed_an_answer`.
pub fn words_owed_an_answer(text: Value) -> Result<bool, String> {
    let text = str_or_empty(&unlone(text)?)?;
    let t = strip(&text);
    let said = words_of(t.to_owned())?;
    let words: Vec<&str> = said.split(' ').filter(|w| !w.is_empty()).collect();
    let ack = words.len() <= 2 && words.iter().all(|w| ACKS.contains(w));
    Ok(!words.is_empty() && t != stage_continue()? && !ack)
}

/// Port of `plan_line`.
pub fn plan_line(messages: Value, approval: Option<Value>) -> Result<Value, String> {
    let (messages, approval) = (unlone(messages)?, unlone(approval.unwrap_or_default())?);
    let messages = if truthy(&messages) {
        messages
    } else {
        json!({ "$tuple": [] })
    };
    let payload = if is_mapping(&approval) {
        at_or(&approval, "payload")?
    } else {
        Value::Null
    };
    flow_rs::port::plan_line(Some(messages), Some(payload)).map(|line| relone(json!(line)))
}

/// Port of `fea_words`.
pub fn fea_words(messages: Value) -> Result<bool, String> {
    Ok(reading_for_data(unlone(messages)?)?["route"] == ROUTE_FEA)
}

/// Port of `typed_purpose_answer`.
pub fn typed_purpose_answer(content: Value, messages: Value) -> Result<bool, String> {
    let (content, messages) = (str_or_empty(&unlone(content)?)?, unlone(messages)?);
    let t = strip(&content);
    if t.is_empty() || t == stage_continue()? || asks_something(json!(t))? {
        return Ok(false);
    }
    let asked = said_last(&but_last(&messages)?)?;
    let asked = strip(&asked);
    // `own_choices` answers [] exactly when the text closes with one of `purpose_map.QUESTIONS` (checked first)
    let question = || -> Result<bool, String> {
        Ok(own_choices(asked.to_owned())?.is_some_and(|buttons| buttons.is_empty()))
    };
    Ok(asked.ends_with("What are you meshing this for?")
        || is_upload_greeting(json!(asked))?
        || question()?)
}

/// Port of `declared_analysis`.
pub fn declared_analysis(messages: Value) -> Result<String, String> {
    let messages = unlone(messages)?;
    if fea_declared(Some(messages.clone()))? {
        return Ok("fea".to_owned());
    }
    let said = latest_declaration(messages)?;
    Ok(if said.contains("the fluid flows around it") {
        "external_cfd"
    } else if said.contains("the fluid flows through it") {
        "internal_cfd"
    } else {
        "cfd"
    }
    .to_owned())
}

/// Port of `route_said`.
pub fn route_said(messages: Value) -> Result<String, String> {
    let set = opus_route_data(unlone(messages)?)?;
    let route = &set["$tuple"][1]["route"];
    Ok(match route.as_str() {
        Some(r @ (ROUTE_FEA | ROUTE_FLOW)) => r.to_owned(),
        _ => String::new(),
    })
}

/// `purpose_map.choices_for`: the buttons under an application question, by its exact words.
fn choices_for(reply: &str) -> Result<Vec<Value>, String> {
    if let Some(own) = own_choices(reply.to_owned())? {
        return Ok(own);
    }
    if strip(reply) == CHECK_FAILED_LINE {
        let button =
            |(label, send): &(&str, &str)| json!({"label": label, "send": send, "soon": false});
        return Ok(CHECK_FAILED_CHOICES.iter().map(button).collect());
    }
    Ok(Vec::new())
}

/// `ours` with `messages[:-1]` given.
fn ours_in(content: &Value, before: &[Value]) -> Result<bool, String> {
    if system_written(content.clone())? {
        return Ok(true);
    }
    let asked = said_last(before)?;
    // `clicked`: a question whose buttons cannot be read offered none
    let Ok(choices) = choices_for(&asked) else {
        return Ok(false);
    };
    clicked_among(content.clone(), Value::Array(choices))
}

/// Port of `ours`.
pub fn ours(content: Value, messages: Value) -> Result<bool, String> {
    let content = unlone(content)?;
    if system_written(content.clone())? {
        return Ok(true);
    }
    ours_in(&content, &but_last(&unlone(messages)?)?)
}

/// Port of `asks_since_run`.
pub fn asks_since_run(messages: Value) -> Result<Vec<Value>, String> {
    static PLAIN: OnceLock<Words> = OnceLock::new();
    let plain = PLAIN.get_or_init(|| Words::new(PLAIN_GO));
    let mut own = Vec::new();
    for m in iterate(&unlone(messages)?)? {
        if is_mapping(&m) && !truthy(&at(&m, "_synthetic")?) {
            own.push(m);
        }
    }
    let mut last_mark = None;
    for (i, m) in own.iter().enumerate() {
        if truthy(&at(m, "job_id")?) {
            last_mark = Some(i);
        }
    }
    let Some(last_mark) = last_mark else {
        return Ok(Vec::new());
    };
    let (mut out, mut turn) = (Vec::new(), 0_u64);
    for (i, m) in own.iter().enumerate() {
        if at(m, "role")? != "user" || system_written(at(m, "content")?)? {
            continue;
        }
        turn += 1;
        let text = text_at(m, "content")?;
        let carries =
            !strip(&text).is_empty() || truthy(&at(m, "faces")?) || truthy(&at(m, "attachments")?);
        if i <= last_mark || !carries {
            continue;
        }
        if ours_in(&json!(text), &own[..i])? || plain.found(&words_of(text)?) {
            continue;
        }
        out.push(json!({ "$tuple": [turn, relone(m.clone())] }));
    }
    Ok(out)
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn a_bare_ok_is_owed_nothing() {
        assert!(!words_owed_an_answer(json!("ok")).unwrap());
        assert!(!words_owed_an_answer(json!("")).unwrap());
        assert!(words_owed_an_answer(json!("hello?")).unwrap());
    }

    #[test]
    fn a_click_on_check_again_is_ours() {
        let messages = vec![
            json!({"role": "assistant", "content": CHECK_FAILED_LINE}),
            json!({"role": "user"}),
        ];
        assert!(ours(json!("check  again"), json!(messages.clone())).unwrap());
        assert!(!ours(json!("check it once more"), json!(messages)).unwrap());
    }

    #[test]
    fn a_lone_surrogate_is_carried_and_given_back() {
        let cut = json!({"$utf16": [104, 105, 32, 0xD83D]});
        assert!(words_owed_an_answer(cut.clone()).unwrap());
        assert_eq!(
            relone(unlone(cut).unwrap()),
            json!({"$codepoints": [104, 105, 32, 0xD83D]})
        );
    }

    #[test]
    fn the_analysis_follows_the_declaration() {
        assert_eq!(declared_analysis(json!([])).unwrap(), "cfd");
    }
}
