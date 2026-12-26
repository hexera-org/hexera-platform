//! The Rust port of `src/meshpipeline/application/shell_elements.py` (SHSTAGE-8: a shell's elements on the stage):
//! where the Quads | Triangles control starts (the user's notes, else the team's settings, else Quads), the stage's
//! view of it, what Proceed settles and the declaration's sentence. `confirmed` (a read of the stored confirmation)
//! stays in Python. The notes' element-kind phrases are engines/mesh_requirements' `kind_in_words` (notes-rules-rs);
//! system-written messages are contracts/user_notes' (user-notes-rs); `MS.switch_chosen` (engines/meshing_standard,
//! five lines over its own `pick_of`) is read here as written there.

#![forbid(unsafe_code)]

use std::sync::OnceLock;

use said_kind_rs::port::{Words, fold};
use serde_json::{Map, Value, json};
use turn_rs::port::dicts::{hashable, py_dict};
use turn_rs::port::{at, equal, is_mapping, items, str_or_empty};
use vocabulary_rs::port::truthy;

const QUESTION: &str = "Elements";
const QUADS: &str = "quads";
const TRIANGLES: &str = "triangles";
const DEFAULT: &str = QUADS;
/// `purpose_map.MESH_SHELL`.
const MESH_SHELL: &str = "shell";
/// `OPTIONS`: (key, label, words).
const OPTIONS: [(&str, &str, &str); 2] = [
    (
        QUADS,
        "Quads",
        "Mostly 4-node quads (CQUAD4, S4, SHELL181); a few triangles only where a quad cannot be well shaped.",
    ),
    (
        TRIANGLES,
        "Triangles",
        "All 3-node triangles (CTRIA3, S3, SHELL181 triangles), at the same element sizes.",
    ),
];
/// `CONFIRM_FROM`.
const CONFIRM_FROM: [&str; 2] = ["settings", "notes"];

/// `FROM_WORDS[key]`, None for a key it lacks.
fn from_words(key: &str) -> Option<&'static str> {
    match key {
        "notes" => Some("from your notes"),
        "settings" => Some("from your settings"),
        "default" => Some("the default"),
        "stage" => Some("chosen on the stage"),
        _ => None,
    }
}

/// `_WHOSE[by]`.
fn whose(by: &str) -> &'static str {
    if by == "settings" {
        "Your settings say"
    } else {
        "Your notes say"
    }
}

/// `_SHARE`: a share of triangles ("at most 5% trias"), under re.IGNORECASE.
fn share() -> &'static Words {
    static SHARE: OnceLock<Words> = OnceLock::new();
    SHARE.get_or_init(|| {
        Words::new(
            r"\b(?:at\s+most|max(?:imum)?|under|below|less\s+than)\s+\d+(?:\.\d+)?\s*%\s*(?:of\s+)?(?:triangles?|trias?|tris?)\b",
        )
    })
}

/// Python `str.strip()`.
fn strip(s: &str) -> &str {
    s.trim_matches(|c: char| c.is_whitespace() || ('\u{1c}'..='\u{1f}').contains(&c))
}

/// Port of `pick_of`: a pick read strictly, "quads", "triangles" or "".
pub fn pick_of(value: Value) -> Result<String, String> {
    let v = strip(&str_or_empty(&value)?).to_lowercase();
    Ok(if v == QUADS || v == TRIANGLES {
        v
    } else {
        String::new()
    })
}

/// Port of `said_in`: the element kind a piece of the user's words names, by the reader's own phrases; a share of
/// triangles is Quads.
pub fn said_in(text: Value) -> Result<String, String> {
    let got = notes_rules_rs::port::kind_in_words(text.clone())?;
    if truthy(&got) {
        return str_or_empty(&got);
    }
    let words = str_or_empty(&text)?;
    Ok(if share().found(&fold(&words)) {
        QUADS.to_owned()
    } else {
        String::new()
    })
}

/// `_user_texts(messages)`: what the user typed, system-written messages left out.
fn user_texts(messages: &Value) -> Result<Vec<String>, String> {
    let mut out = Vec::new();
    for m in items(messages)? {
        if !(is_dict(&m) && equal(&at(&m, "role")?, &json!("user"))) {
            continue;
        }
        let content = at(&m, "content")?;
        if !user_notes_rs::port::system_written(content.clone())? {
            out.push(str_or_empty(&content)?);
        }
    }
    Ok(out)
}

/// `isinstance(v, dict)` (a Mapping, as the bindings send one).
fn is_dict(v: &Value) -> bool {
    is_mapping(v)
}

/// Port of `notes_kind`: the element kind the user's own words name (their messages, then any notes), else "".
pub fn notes_kind(messages: Option<Value>, notes: Option<Value>) -> Result<String, String> {
    let mut texts = user_texts(&messages.unwrap_or_default())?;
    for n in items(&notes.unwrap_or_default())? {
        if is_mapping(&n) {
            texts.push(str_or_empty(&at(&n, "text")?)?);
        }
    }
    for text in texts {
        let got = said_in(json!(text))?;
        if !got.is_empty() {
            return Ok(got);
        }
    }
    Ok(String::new())
}

/// `engines/meshing_standard.switch_chosen`: the page's switch when the user set it, else "".
fn switch_chosen(std: &Value) -> Result<String, String> {
    let got = pick_of(at(std, "shell_elements")?)?;
    if got == TRIANGLES {
        return Ok(TRIANGLES.to_owned());
    }
    Ok(
        if got == QUADS && at(std, "shell_elements_set")? == json!(true) {
            QUADS.to_owned()
        } else {
            String::new()
        },
    )
}

/// Port of `settings_kind`: the settings' shell element kind (STD-4), else "".
pub fn settings_kind(standard: Option<Value>) -> Result<String, String> {
    let standard = standard.unwrap_or_default();
    if !is_mapping(&standard) {
        return Ok(String::new());
    }
    let chosen = switch_chosen(&standard)?;
    if !chosen.is_empty() {
        return Ok(chosen);
    }
    said_in(json!(str_or_empty(&at(&standard, "text")?)?))
}

/// Port of `confirm_words`: the one short question asked before the stage overrides where the control started.
pub fn confirm_words(started: Value) -> Result<Value, String> {
    let by = str_or_empty(&at(&started, "from")?)?;
    let value = pick_of(at(&started, "value")?)?;
    if !CONFIRM_FROM.contains(&by.as_str()) || value.is_empty() {
        return Ok(json!({}));
    }
    let mut out = Map::new();
    for (key, label, _) in OPTIONS {
        if key != value {
            let said = format!(
                "{} {}. Use {label} for this run?",
                whose(&by),
                capitalize(&value)
            );
            out.insert(key.to_owned(), json!(said));
        }
    }
    Ok(Value::Object(out))
}

/// `str.capitalize()` of a pick (ASCII).
fn capitalize(s: &str) -> String {
    let mut c = s.chars();
    c.next()
        .map(|f| f.to_ascii_uppercase().to_string() + &c.as_str().to_ascii_lowercase())
        .unwrap_or_default()
}

/// Port of `start`: where the control starts, {"value", "from": "notes" | "settings" | "default"}.
pub fn start(
    messages: Option<Value>,
    standard: Option<Value>,
    notes: Option<Value>,
) -> Result<Value, String> {
    let got = notes_kind(messages, notes)?;
    if !got.is_empty() {
        return Ok(json!({"value": got, "from": "notes"}));
    }
    let got = settings_kind(standard)?;
    if !got.is_empty() {
        return Ok(json!({"value": got, "from": "settings"}));
    }
    Ok(json!({"value": DEFAULT, "from": "default"}))
}

/// Port of `view`: the control on the shell line, only when the part will be meshed as a shell.
pub fn view(
    shell: Option<Value>,
    messages: Option<Value>,
    standard: Option<Value>,
) -> Result<Option<Value>, String> {
    let shell = shell.unwrap_or_default();
    if !is_mapping(&shell) || !equal(&at(&shell, "mesh_as")?, &json!(MESH_SHELL)) {
        return Ok(None);
    }
    let s = start(messages, standard, None)?;
    let from = str_or_empty(&s["from"])?;
    let options: Vec<Value> = OPTIONS
        .iter()
        .map(|(key, label, words)| json!({"key": key, "label": label, "words": words}))
        .collect();
    Ok(Some(json!({
        "question": QUESTION,
        "options": options,
        "value": s["value"],
        "from": s["from"],
        "from_words": from_words(&from).unwrap_or_default(),
        "confirm": confirm_words(s.clone())?,
    })))
}

/// Port of `settle`: what Proceed settles, {"by", "value", "words"}.
pub fn settle(started: Option<Value>) -> Result<Value, String> {
    let started = started.unwrap_or_default();
    let pairs = if truthy(&started) {
        py_dict(&Some(started))?
    } else {
        vec![
            (json!("value"), json!(DEFAULT)),
            (json!("from"), json!("default")),
        ]
    };
    let get = |key: &str| {
        pairs
            .iter()
            .rev()
            .find(|(k, _)| k == &json!(key))
            .map(|(_, v)| v.clone())
            .unwrap_or_default()
    };
    let by = {
        let from = get("from");
        if truthy(&from) {
            str_or_empty(&from)?
        } else {
            "default".to_owned()
        }
    };
    let mut value = pick_of(get("value"))?;
    if value.is_empty() {
        value = DEFAULT.to_owned();
    }
    let words = if by == "default" {
        String::new()
    } else {
        declaration_words(json!(value), json!(by))?
    };
    Ok(json!({"by": by, "value": value, "words": words}))
}

/// Port of `declaration_words`: "Elements: triangles, chosen on the stage." ("" with no value).
pub fn declaration_words(value: Value, by: Value) -> Result<String, String> {
    let v = pick_of(value)?;
    if v.is_empty() {
        return Ok(String::new());
    }
    hashable(&by)?;
    let said = by.as_str().and_then(from_words).unwrap_or("the default");
    Ok(format!("Elements: {v}, {said}."))
}
