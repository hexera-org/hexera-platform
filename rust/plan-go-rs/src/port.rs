//! The Rust port of `src/meshpipeline/agents/intake/plan_go.py`: whether a message at the plan step means "start the
//! mesh" - what the code decides alone (`decided`), the one-word question put to the model, and what its answer and the
//! code's reading come to (`settled`). The call itself, and its time limit, stay Python.

#![forbid(unsafe_code)]

use std::sync::OnceLock;

use ground_plane_rs::port::{iterate, type_name};
use patch_names_rs::port::casefold;
use plan_talk_rs::port as talk;
use said_kind_rs::port::{Words, get};
use serde_json::{Value, json};
use vocabulary_rs::port::{str_or_empty, truthy};

const LABELS: [&str; 6] = ["go", "wait", "question", "requirement", "chat", "other"];
const CONTROL_WORDS: usize = 4;
const PLAIN_GO: &str = concat!(
    r"^(?:go|go go|go ahead|go on|lets go|let s go|proceed|start|start it|start the mesh|",
    r"start meshing|mesh it|run it|do it)(?: now| please)?$"
);
const ADVICE_LEAD: &str =
    r"^(?:is|are|would|will|should|does|do|can|could|how|what|why|whats|hows)\b";
const EVALUATES: &str = r"^(?:is|are|would|should|does|do|how|what|why|whats|hows|which)\b";
/// `compose_system()`: the prompt's three blocks, in their order.
const SYSTEM: &str = concat!(
    "You sort one chat message from an engineer at the last step before a mesh is generated. The plan is on ",
    "screen; they can still add mesh requirements, ask questions, or say to start.\n",
    "Answer with exactly one word from this set and nothing else:\n",
    "go - they mean: start meshing now / I'm done with this step (\"ok I'm good to mesh\", \"yep run it\", ",
    "\"that's everything\", \"looks good, start\", \"send it\").\n",
    "wait - they mean: not yet, hold on, don't start.\n",
    "question - they are asking something (\"is it good to mesh like this?\", \"what happens if I proceed?\"), ",
    "above all anything they ask ABOUT the mesh: its size, element count, how fine, how long it takes, what ",
    "was set, what will happen (\"so what wud the elemnt size be roughly\", \"how many elements will that ",
    "be\", \"how long will it tak\", \"what did i set so far\"), with or without a question mark.\n",
    "Asking for advice is a question too, numbers and all (\"is 5 mm a sensible size for this bracket?\", ",
    "\"would 2 mm be too coarse here\", \"how does a tet mesh differ from hex\", \"why did you pick that ",
    "engine\", \"can you do 1 mm?\", \"what happens if I use 2 mm?\", \"would hex be better here?\").\n",
    "requirement - they ask FOR something about the mesh, a thing to set (\"go finer on the bore\", ",
    "\"proceed with 2 mm\", \"1 mm on the bore please\", \"use hex\"). Asking what something will be, whether ",
    "a value is a good idea, or whether it can be done, is a question, not a requirement.\n",
    "chat - small talk or anything not about this mesh: thanks, a greeting, a joke, \"lol\", \"who are ",
    "you\", \"what's the weather\".\n",
    "other - anything else, or you are not sure. A plain \"ok\" or \"yes\" that answers a question the app asked ",
    "that was not about starting is other.\n",
    "Use the assistant's last line to understand short replies. Typos, missing spaces, lower case and no ",
    "question mark are normal: read what they mean. If in doubt between go and anything else, answer other; ",
    "if in doubt between question and requirement, answer question.\n",
);

/// A pattern of this module, compiled once.
macro_rules! rx {
    ($pattern:ident) => {{
        static R: OnceLock<Words> = OnceLock::new();
        R.get_or_init(|| Words::new($pattern))
    }};
}

/// Port of `compose_system`.
pub fn compose_system() -> Result<String, String> {
    Ok(SYSTEM.to_owned())
}

/// A str as `json.dumps(..., ensure_ascii=False)` writes it.
fn text(s: &str) -> String {
    json!(s).to_string()
}

/// `str(m.get(key) or "")`.
fn field(m: &Value, key: &str) -> Result<String, String> {
    str_or_empty(get(m, key).flatten().unwrap_or(&Value::Null))
}

/// Port of `messages_for`: the question put to the model, with our last line and the conversation's last few.
pub fn messages_for(
    text_: String,
    last_line: String,
    recent: Option<Value>,
) -> Result<Vec<Value>, String> {
    let recent = recent.filter(truthy).map(|r| match type_name(&r) {
        "list" | "tuple" | "str" => iterate(&r),
        "dict" => Err("KeyError: slice(-6, None, None)".to_owned()),
        kind => Err(format!("TypeError: '{kind}' object is not subscriptable")),
    });
    let mut parts = Vec::new();
    if let Some(recent) = recent.transpose()? {
        let mut rows = Vec::new();
        for m in recent[recent.len().saturating_sub(6)..]
            .iter()
            .filter(|m| get(m, "").is_some())
        {
            let said: String = field(m, "content")?.chars().take(300).collect();
            rows.push(format!(
                "{{\"role\": {}, \"said\": {}}}",
                text(&field(m, "role")?),
                text(&said)
            ));
        }
        parts.push(format!("\"conversation_before\": [{}]", rows.join(", ")));
    }
    let skip = last_line.chars().count().saturating_sub(600);
    let last: String = last_line.chars().skip(skip).collect();
    parts.push(format!("\"assistant_last_line\": {}", text(&last)));
    parts.push(format!("\"user_message\": {}", text(&text_)));
    let body = ["{", &parts.join(", "), "}"].concat();
    Ok(vec![
        json!({ "role": "system", "content": SYSTEM }),
        json!({ "role": "user", "content": body }),
    ])
}

/// Port of `label_of`: the one label in the model's answer, or "".
pub fn label_of(answer: String) -> Result<String, String> {
    let low = casefold(&answer);
    let mut words = low
        .split(|c: char| !c.is_ascii_lowercase())
        .filter(|w| !w.is_empty());
    let one = words
        .next()
        .filter(|w| words.next().is_none() && LABELS.contains(w));
    Ok(one.unwrap_or_default().to_owned())
}

/// `_safe_go`: no question mark, no negation or condition, and not a plain "ok" to another question of ours.
fn safe_go(text: &str, last_line: &str) -> Result<bool, String> {
    Ok(!text.contains('?')
        && !talk::never_go(text.to_owned())?
        && !talk::answers_another_question(text.to_owned(), last_line.to_owned())?)
}

/// Port of `asks_advice`: the words read as a question, so a number in them may be its subject.
pub fn asks_advice(text: String) -> Result<bool, String> {
    let words = talk::words_of(text.clone())?;
    Ok(text.contains('?') || talk::asks(text)? || rx!(ADVICE_LEAD).found(&words))
}

/// `Read` as its fields.
fn read(reading: &str, by: &str, raw: &str, why: &str) -> Value {
    json!({ "reading": reading, "by": by, "raw": raw, "why": why })
}

/// Port of `decided_data`: what the code alone says a message means, None when the model is asked.
pub fn decided_data(
    text: String,
    carries: bool,
    asked: bool,
    consent: String,
    engine: String,
    last_line: String,
    analysis: String,
) -> Result<Option<Value>, String> {
    let by_code = |reading: &str, why: &str| Ok(Some(read(reading, "code", "", why)));
    let code = talk::reading(text.clone(), carries, asked, consent, engine)?;
    let words = talk::words_of(text.clone())?;
    if code == "go" && rx!(PLAIN_GO).found(&words) && safe_go(&text, &last_line)? {
        return by_code("go", "a plain go");
    }
    if code == "hold" && words.split(' ').filter(|w| !w.is_empty()).count() <= CONTROL_WORDS {
        return by_code("hold", "a plain hold");
    }
    if code == "question" {
        return by_code(&code, "a question about the mesh");
    }
    let advice = !carries && asks_advice(text.clone())?;
    let requirement = talk::requirement_content(text.clone(), carries)?;
    if requirement && !(advice && code == "note") {
        return by_code(&code, "requirement content");
    }
    if talk::exact_go(text.clone())? {
        return by_code("go", "the button's text");
    }
    if !requirement && talk::context_statement(text.clone(), analysis)? {
        return by_code("note", "context about the part");
    }
    if words.is_empty() {
        return by_code(&code, "no words");
    }
    if talk::plan_change(text)? && !advice {
        return by_code(&code, "a plan word");
    }
    Ok(None)
}

/// Port of `settled_data`: what a message means once the model was asked.
#[expect(clippy::too_many_arguments, reason = "the original's parameters")]
pub fn settled_data(
    text: String,
    raw: String,
    label: String,
    carries: bool,
    asked: bool,
    consent: String,
    engine: String,
    last_line: String,
) -> Result<Value, String> {
    let code = talk::reading(text.clone(), carries, asked, consent.clone(), engine)?;
    let asker = if label.is_empty() {
        "fallback"
    } else {
        "model"
    };
    let by = |reading: &str, why: &str| Ok(read(reading, asker, &raw, why));
    if talk::requirement_content(text.clone(), carries)? {
        if code == "note" && label == "question" {
            return by("question", "a question with a number in it");
        }
        if code == "note" && label.is_empty() && rx!(EVALUATES).found(&talk::words_of(text)?) {
            return by("question", "asks whether a value is good");
        }
        return by(&code, "requirement content");
    }
    if talk::plan_change(text.clone())? {
        let why = if label == "question" {
            "a question about the plan"
        } else {
            "a plan word"
        };
        return by(&code, why);
    }
    if label == "chat" && code != "hold" {
        return by("chat", "small talk or off topic");
    }
    // what a message that is no go comes to
    let other =
        if code == "intake" || talk::answers_another_question(text.clone(), last_line.clone())? {
            "intake"
        } else if !talk::goish(text.clone(), consent)? {
            "note"
        } else if asked {
            "intake"
        } else {
            "ask"
        };
    match label.as_str() {
        "" => {
            let got = if code == "note" { other } else { &code };
            let got = if got == "go" && !safe_go(&text, &last_line)? {
                other
            } else {
                got
            };
            by(got, "the phrase reading")
        }
        "go" if code == "hold" => by("hold", "go, but the words say not yet"),
        "go" if !safe_go(&text, &last_line)? => {
            by(other, "go, but a negation or another question's answer")
        }
        "go" => by("go", "go"),
        "wait" => by("hold", "wait"),
        "question" if code == "ask" => by("ask", "question: a go asked back"),
        "question" => {
            let ours = talk::about_the_mesh(text)?;
            by(if ours { "question" } else { "intake" }, "question")
        }
        "requirement" if talk::asks(text)? => {
            by("question", "requirement, but the words ask a question")
        }
        "requirement" => by("note", "requirement"),
        _ => by(other, "other"),
    }
}

#[cfg(test)]
mod tests {
    use super::*;

    fn alone(text: &str) -> Option<Value> {
        let none = String::new;
        decided_data(text.into(), false, false, none(), none(), none(), none()).unwrap()
    }

    #[test]
    fn the_code_decides_the_safe_cases_and_the_model_the_rest() {
        assert_eq!(alone("go ahead now").unwrap()["why"], "a plain go");
        assert_eq!(alone("wait").unwrap()["reading"], "hold");
        assert_eq!(alone("2 mm on the bore").unwrap()["reading"], "note");
        assert_eq!(alone("ok we are all sorted then"), None);
        assert_eq!(alone("is 5 mm sensible here?"), None);
    }

    #[test]
    fn only_one_word_of_the_set_is_an_answer() {
        assert_eq!(label_of(" Go.".into()).as_deref(), Ok("go"));
        assert_eq!(label_of("go now".into()).as_deref(), Ok(""));
        assert_eq!(label_of("start".into()).as_deref(), Ok(""));
    }
}
