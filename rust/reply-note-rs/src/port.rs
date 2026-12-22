//! The Rust port of `src/meshpipeline/agents/intake/reply_note.py`: what a chat turn's model is sent - who it is, the
//! last messages as they were said, and one note on the newest.

#![forbid(unsafe_code)]

use std::sync::LazyLock;
use turn_rs::port::{at, either, py_str, text_at};

use reply_did_rs::port::{NOTHING, each, is_mapping, own_dict, sets};
use reply_guard_rs::port::is_internal;
use reply_rules_rs::port::dumps;
use said_kind_rs::port::{Words, fold};
use serde_json::{Value, json};
use user_notes_rs::port::system_written_plain as system_written;
use vocabulary_rs::port::truthy;

/// How much of the conversation the writer sees: messages, and characters of each.
const HISTORY: usize = 12;
const HISTORY_CHARS: usize = 2000;
const CONFIRMED: &str = "GEOMETRY CHECK (confirmed by the user):";
const SYSTEM_PROMPT: &str = concat!(
    "You are Hexera's meshing agent: an expert in FEA and CFD meshing and in the simulations those ",
    "meshes are for. You are working with the user on the part they uploaded, in the chat of ",
    "Hexera's console.\n\nWith each of their messages you get the conversation so far and a note ",
    "from the app about the newest one. The note holds: their message, with any faces they picked ",
    "on the part (their_message); the part's measured facts (part), with what it looks like when ",
    "the app has looked at renders of it (part.seen: an impression from pictures, not read from ",
    "the CAD) - on some turns the renders themselves come with the note; what the user confirmed ",
    "on the part check (part.part_check) and how each part is to be meshed, by name ",
    "(part.each_part); the mesh plan as it stands now and its numbers (plan); where things stand ",
    "and what the mesh is for, once known (stage, route); what the app actually did with this ",
    "message, when it did something (did_this_turn - each item set, set_differently, ",
    "kept_for_the_run, not_placed, waiting_for_a_click, not_possible or nothing_to_set, with where ",
    "and why); other facts the app holds (facts); the same facts said plainly (plain_truth); and ",
    "what the user can do next at this step (next_step). The user sees the part, the plan card and ",
    "the conversation on their screen; they do not see the note.\n\nBe truthful about the mesh: say ",
    "something was set, changed or meshed only when did_this_turn says so, and do not invent facts ",
    "about this part, or numbers for its mesh, that the note does not hold.\n\nWhat you can act on: ",
    "only this console's work - the part they uploaded, its mesh plan and their requirements for ",
    "it, and the meshes made from it. When look_up_mesh is offered you may call it to read the ",
    "mesh, or its plan, at a place (a face, a body, a kind of place such as a hole or the thinnest ",
    "wall); you have no other tools and no connection to anything outside this console: you cannot ",
    "look up or check anything else (the weather, the news, the time, the web, their files or ",
    "accounts) and you know nothing about them beyond what the conversation says.\n\nAsked about ",
    "yourself or the app - what you are doing, how a reply is made, why one took long - answer ",
    "from about_this_app in the note and nothing else. What it does not hold you do not know: say ",
    "plainly that you don't know. Never describe steps, checks, measurements or pictures as the ",
    "reason, and never guess how the app works.\n",
);

static ABOUT_THE_PART: LazyLock<Words> = LazyLock::new(|| {
    Words::new(concat!(
        r"\b(?:what(?:'s| is)? (?:this|it|that)\b|this part|the part|shape|look(?:s|ing)? like|",
        r"geometry|the model|the cad|feature|describe|see|",
        r"what (?:kind|type|sort) of|would you say|is (?:it|this) (?:a|an|more)\b|",
        r"\b(?:cfd|fea)\b[^?.]{0,40}\bpart\b)"
    ))
});
static ABOUT_THE_RESULT: LazyLock<Words> = LazyLock::new(|| {
    Words::new(concat!(
        r"\b(?:how (?:did|does|is) (?:it|the mesh|that)|came out|turn(?:ed)? out|look(?:s|ing)?|",
        r"show|see|worst|quality|hot ?spots?|bad|ugly|good|where|picture|finer|coarser|",
        r"changed?|differen\w*|compare|before|after|last time)\b"
    ))
});
static FACE_ID: LazyLock<Words> = LazyLock::new(|| Words::new(r"^(?:Part_(\d+)_)?Face_(\d+)$"));
static PART_ID: LazyLock<Words> = LazyLock::new(|| Words::new(r"\bpart[_ ](\d+)\b"));

fn strip(s: &str) -> &str {
    s.trim_matches(|c: char| c.is_whitespace() || matches!(c, '\u{1c}'..='\u{1f}'))
}

/// Port of `wants_views`: whether this turn is one where the part's pictures help.
pub fn wants_views(words: String, conversation: Option<Value>) -> Result<bool, String> {
    let mut users = 0;
    for m in each(&conversation.unwrap_or_default())?
        .iter()
        .filter(|m| is_mapping(m))
    {
        users += usize::from(at(m, "role")? == "user");
    }
    Ok(users <= 1 || ABOUT_THE_PART.found(&fold(&words)))
}

/// Port of `wants_mesh_views`: whether this turn after delivery is one where the delivered mesh's pictures help.
pub fn wants_mesh_views(words: String) -> Result<bool, String> {
    Ok(ABOUT_THE_RESULT.found(&fold(&words)))
}

/// Port of `face_words`: a CAD face as the screen names it.
pub fn face_words(face_id: String) -> Result<String, String> {
    let id: Vec<char> = strip(&face_id).chars().collect();
    let folded = fold(strip(&face_id));
    let Some(groups) = FACE_ID.groups(&folded).into_iter().next() else {
        return Ok(face_id.replace('_', " "));
    };
    let part = |k: usize| {
        let place = groups.get(k).copied().flatten();
        place.map(|(a, b)| id[a..b].iter().collect::<String>())
    };
    let of = part(1).map_or_else(String::new, |n| format!("part {n}, "));
    Ok(format!("{of}face {}", part(2).unwrap_or_default()))
}

/// Port of `brief`: everything the writer is told about this turn.
#[expect(
    clippy::too_many_arguments,
    reason = "the original's keyword arguments"
)]
pub fn brief(
    words: String,
    stage: String,
    did: Option<Value>,
    faces: Option<Value>,
    pictures: i64,
    route: String,
    part: Option<Value>,
    plan: Option<Value>,
    facts: Option<Value>,
    next_step: String,
    open_question: String,
    plain: String,
) -> Result<Value, String> {
    let mut labels = Vec::new();
    for f in each(&faces.unwrap_or_default())? {
        labels.push(if is_mapping(&f) {
            either(&f, "label", "id")?
        } else {
            py_str(&f)?
        });
    }
    let mut items = Vec::new();
    for i in each(&did.unwrap_or_default())? {
        items.push(Value::Object(own_dict(&i)?));
    }
    let (mut acted, mut any_set) = (false, false);
    for i in &items {
        acted |= at(i, "status")? != NOTHING;
        any_set |= sets(i)?;
    }
    let mut message = json!({ "words": words });
    if !labels.is_empty() {
        message["faces_picked"] = json!(labels);
    }
    if pictures != 0 {
        message["pictures"] = json!(pictures);
    }
    let mut out = json!({ "stage": stage, "route": route, "their_message": message });
    if acted {
        out["did_this_turn"] = json!(items);
        out["nothing_was_set"] = json!(!any_set);
    }
    for (name, held) in [("part", part), ("plan", plan), ("facts", facts)] {
        if let Some(held) = held.filter(truthy) {
            out[name] = Value::Object(own_dict(&held)?);
        }
    }
    // a turn where the app did nothing with the message has no next step nor plain sentence to read back
    let said = [
        ("next_step", if acted { next_step } else { String::new() }),
        ("open_question", open_question),
        ("plain_truth", if acted { plain } else { String::new() }),
    ];
    for (name, text) in said {
        if !text.is_empty() {
            out[name] = json!(text);
        }
    }
    Ok(out)
}

/// Port of `compose_system`.
pub fn compose_system() -> Result<String, String> {
    Ok(SYSTEM_PROMPT.into())
}

/// `_history`: the conversation as the writer sees it - the last messages before the user's latest, each trimmed.
fn history(conversation: &Value) -> Result<Vec<Value>, String> {
    let mut messages = Vec::new();
    for m in each(conversation)? {
        if is_mapping(&m) && matches!(at(&m, "role")?.as_str(), Some("user" | "assistant")) {
            messages.push(m);
        }
    }
    if let Some(last) = messages.last()
        && at(last, "role")? == "user"
    {
        messages.pop();
    }
    let from = messages.len().saturating_sub(HISTORY);
    let mut out = Vec::new();
    for m in &messages[from..] {
        let content = text_at(m, "content")?;
        let mut text = strip(&content);
        if text.is_empty() {
            continue;
        }
        if is_internal(m.clone())? {
            // the stage's stored record is the app's, never words the writer said
            let said = if text.starts_with(CONFIRMED) {
                "(confirmed the part on the part check - what it settled is in the note: part.part_check)"
            } else {
                "(the part check is drawing the part)"
            };
            out.push(json!({ "role": "user", "content": said }));
            continue;
        }
        let role = at(m, "role")?;
        if role == "user" && system_written(json!(text))? {
            text = "(pressed Proceed on the part check)";
        }
        let kept: String = text.chars().take(HISTORY_CHARS).collect();
        out.push(json!({ "role": role, "content": kept }));
    }
    Ok(out)
}

/// Port of `messages_for`: what the model is sent.
pub fn messages_for(
    b: Value,
    conversation: Option<Value>,
    views: Option<Vec<String>>,
) -> Result<Vec<Value>, String> {
    let text = format!(
        "Their new message, and what the system did with it:\n{}",
        dumps(&b)?
    );
    let views = views.unwrap_or_default();
    let content = if views.is_empty() {
        json!(text)
    } else {
        let count = views.len();
        let mut parts = vec![json!({
            "type": "text",
            "text": format!("{text}\n(Renders of their part follow: {count} views.)"),
        })];
        parts.extend(
            views
                .iter()
                .map(|u| json!({ "type": "image_url", "image_url": { "url": u } })),
        );
        Value::Array(parts)
    };
    let mut out = vec![json!({ "role": "system", "content": SYSTEM_PROMPT })];
    out.extend(history(&conversation.unwrap_or_default())?);
    out.push(json!({ "role": "user", "content": content }));
    Ok(out)
}

/// A text with every part it names by id named as the user sees it.
fn named(text: &str, names: &Value) -> Result<String, String> {
    let chars: Vec<char> = text.chars().collect();
    let (mut out, mut from) = (String::new(), 0);
    for groups in PART_ID.groups(&fold(text)) {
        let [Some((a, b)), Some((c, d))] = groups[..] else {
            continue;
        };
        let id: String = chars[c..d].iter().collect();
        out.extend(&chars[from..a]);
        match at(names, &format!("Part_{id}"))? {
            Value::Null => out.extend(&chars[a..b]),
            name => out.push_str(name.as_str().ok_or("TypeError: a part's name is no word")?),
        }
        from = b;
    }
    out.extend(&chars[from..]);
    Ok(out)
}

/// `_walk`: every text in a value renamed.
fn walk(v: Value, names: &Value) -> Result<Value, String> {
    if let Some(s) = v.as_str() {
        return named(s, names).map(Value::String);
    }
    if is_mapping(&v) {
        let pairs = own_dict(&v)?
            .into_iter()
            .map(|(k, x)| Ok((k, walk(x, names)?)));
        return pairs.collect::<Result<_, String>>().map(Value::Object);
    }
    match ground_plane_rs::port::type_name(&v) {
        "list" | "tuple" => {
            let items = ground_plane_rs::port::iterate(&v)?
                .into_iter()
                .map(|x| walk(x, names));
            items.collect::<Result<_, String>>().map(Value::Array)
        }
        _ => Ok(v),
    }
}

/// Port of `with_part_names`: every part the note names by its id named as the user sees it.
pub fn with_part_names(b: Value, names: Value) -> Result<Value, String> {
    if truthy(&names) && !is_mapping(&b) {
        let kind = ground_plane_rs::port::type_name(&b);
        return Err(format!(
            "AttributeError: '{kind}' object has no attribute 'items'"
        ));
    }
    let mut out = own_dict(&b)?;
    if truthy(&names) {
        for (k, v) in &mut out {
            if k != "their_message" {
                *v = walk(v.take(), &names)?;
            }
        }
    }
    Ok(Value::Object(out))
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn a_turn_where_nothing_was_done_has_only_its_context() {
        let told = |did: Value| {
            let none = || None;
            brief(
                "hi".into(),
                "plan".into(),
                Some(did),
                None,
                0,
                "fea".into(),
                none(),
                none(),
                none(),
                "press Proceed".into(),
                String::new(),
                "x".into(),
            )
            .unwrap()
        };
        assert_eq!(
            told(json!([])),
            json!({ "stage": "plan", "route": "fea", "their_message": { "words": "hi" } })
        );
        let acted = told(json!([{ "what": "1 mm", "status": "set" }]));
        assert_eq!(
            (&acted["nothing_was_set"], &acted["next_step"]),
            (&json!(false), &json!("press Proceed"))
        );
    }

    #[test]
    fn the_stages_record_is_never_told_as_words() {
        let talk = json!([{ "role": "assistant", "content": format!("{CONFIRMED} x") }, { "role": "user", "content": "newest" }]);
        let sent = messages_for(json!({}), Some(talk), None).unwrap();
        assert_eq!(sent.len(), 3);
        assert!(
            sent[1]["content"]
                .as_str()
                .unwrap()
                .starts_with("(confirmed the part")
        );
    }

    #[test]
    fn a_part_is_called_by_its_name() {
        let b = json!({ "their_message": { "words": "part 6" }, "plan": ["Part_6 and part 60"] });
        let got = with_part_names(b, json!({ "Part_6": "Block" })).unwrap();
        assert_eq!(
            got,
            json!({ "their_message": { "words": "part 6" }, "plan": ["Block and part 60"] })
        );
        assert_eq!(
            face_words(" Part_2_Face_7".into()).unwrap(),
            "part 2, face 7"
        );
        assert_eq!(face_words("edge_1".into()).unwrap(), "edge 1");
    }

    #[test]
    fn pictures_help_on_the_first_message_or_one_about_the_part() {
        let two = Some(json!([{ "role": "user" }, { "role": "user" }]));
        assert!(wants_views("go".into(), None).unwrap());
        assert!(!wants_views("go".into(), two.clone()).unwrap());
        assert!(wants_views("what is this".into(), two).unwrap());
        assert!(wants_mesh_views("where is it worst?".into()).unwrap());
    }
}
