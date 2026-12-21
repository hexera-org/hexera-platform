//! The Rust port of `src/meshpipeline/agents/intake/reply_rules.py`: the rules every sentence the intake's model writes is
//! held to - the voice and language of its prompt, the numbers in a text, rule ids, banned words and filler - and the
//! JSON text its facts are sent in, for the modules built on this one.

#![forbid(unsafe_code)]

use std::collections::BTreeSet;
use std::sync::OnceLock;

use engine_text_rs::port::{compile, found, translate};
use fancy_regex::Regex;
use ground_plane_rs::port::{iterate, type_name};
use said_kind_rs::port::{Words, fold, get};
use serde_json::{Value, json};
use vocabulary_rs::port::{marker, str_or_empty};

const VOICE: &str = concat!(
    "You write the meshing app's chat line to an engineer while they set up a mesh. Answer THE PERSON in ",
    "plain notices about the plan, never in the first person: no 'I', 'me', 'my', 'we' or 'our' ('Face ",
    "23 gets 1 mm elements', 'finer at that hole', 'taken as the 22 mm hole'), contractions, everyday ",
    "words. Open with what is set, not with filler: never 'Noted', 'Got it', 'Sounds good' or 'kept in ",
    "mind'. Only a question like 'can you do X?' may get a one-word 'Yes,' or 'Sure,' first. When ",
    "something could NOT be done, or the place is not clear, say it straight ('where the lip is isn't ",
    "clear', 'two rows round the holes can't be set'). Never tell them to type, say, tell or send ",
    "anything again. Say what is set and where, as short as it can be said: the fewest sentences that ",
    "hold every ask. No exclamation marks, no emoji, no 'Certainly', no 'Great question', no 'As an AI'.\n",
);
const LANGUAGE: &str = concat!(
    "Answer in the language the user wrote in. Plain text only: no markdown, no lists, no quotes around ",
    "the whole reply. At most 400 characters.\n",
);
const NUMBER: &str = r"\d+(?:[.,]\d+)?";
const RULE_ID: &str = r"\b[A-Z][A-Z0-9]+(?:-[A-Z0-9]+)*-\d+\b";
const BANNED: &str = r"!|\bcertainly\b|\bas an ai\b|\bgreat question\b";
const FILLER: &str = r"\b(?:noted|got it|sounds good|in mind|bear (?:that|it) in mind)\b";

/// A pattern of this module, compiled once.
macro_rules! rx {
    ($pattern:ident) => {{
        static R: OnceLock<Words> = OnceLock::new();
        R.get_or_init(|| Words::new($pattern))
    }};
}

/// Port of `block_voice`.
pub fn block_voice() -> Result<String, String> {
    Ok(VOICE.to_owned())
}

/// Port of `block_language`.
pub fn block_language() -> Result<String, String> {
    Ok(LANGUAGE.to_owned())
}

/// Port of `cites_a_rule`: whether a reply holds a rule id.
pub fn cites_a_rule(text: String) -> Result<bool, String> {
    static R: OnceLock<Regex> = OnceLock::new();
    Ok(found(
        R.get_or_init(|| compile(&translate(RULE_ID, false))),
        &text,
    ))
}

/// Port of `is_banned`: an exclamation, a stock phrase or an emoji.
pub fn is_banned(text: String) -> Result<bool, String> {
    let emoji = |c| matches!(c, '\u{1F300}'..='\u{1FAFF}' | '☀'..='➿');
    Ok(text.contains(emoji) || rx!(BANNED).found(&fold(&text)))
}

/// Port of `is_filler`: filler or the empty promise.
pub fn is_filler(text: String) -> Result<bool, String> {
    Ok(rx!(FILLER).found(&fold(&text)))
}

/// `numbers`: the numbers a text holds, each written one way.
pub fn numbers_in(text: &str) -> BTreeSet<String> {
    let chars: Vec<char> = text.chars().collect();
    let one = |(from, to): (usize, usize)| {
        let n = chars[from..to].iter().collect::<String>().replace(',', ".");
        if n.contains('.') {
            n.trim_end_matches('0').trim_end_matches('.').to_owned()
        } else {
            n
        }
    };
    rx!(NUMBER)
        .spans(&fold(text))
        .into_iter()
        .map(one)
        .collect()
}

/// Port of `numbers`.
pub fn numbers(text: String) -> Result<Value, String> {
    Ok(json!({ "$set": numbers_in(&text) }))
}

/// `json.dumps(v, ensure_ascii=False)`: Python's separators and number text, the keys in their order.
pub fn dumps(v: &Value) -> Result<String, String> {
    let number = |v: &Value| -> Result<String, String> {
        let list = str_or_empty(&json!([v]))?;
        Ok(match &list[1..list.len() - 1] {
            "nan" => "NaN".to_owned(),
            "inf" => "Infinity".to_owned(),
            "-inf" => "-Infinity".to_owned(),
            n => n.to_owned(),
        })
    };
    let pair =
        |key: String, x: &Value| -> Result<String, String> { Ok(format!("{key}: {}", dumps(x)?)) };
    let mut out = Vec::new();
    match (type_name(v), v) {
        (_, Value::Null | Value::Bool(_) | Value::String(_)) => return Ok(v.to_string()),
        ("int" | "float", _) => return number(v),
        ("list" | "tuple", _) => {
            for x in iterate(v)? {
                out.push(dumps(&x)?);
            }
            return Ok(format!("[{}]", out.join(", ")));
        }
        _ => {}
    }
    match v.as_object().and_then(marker) {
        Some(("$dict", Value::Array(pairs))) => {
            for p in pairs {
                let key = match (type_name(&p[0]), &p[0]) {
                    (_, Value::String(_)) => dumps(&p[0])?,
                    ("NoneType" | "bool" | "int" | "float", key) => format!("\"{}\"", dumps(key)?),
                    (kind, _) => {
                        return Err(format!(
                            "TypeError: keys must be str, int, float, bool or None, not {kind}"
                        ));
                    }
                };
                out.push(pair(key, &p[1])?);
            }
        }
        _ if get(v, "").is_some() => {
            for (k, x) in ground_plane_rs::port::dict(v).into_iter().flatten() {
                out.push(pair(json!(k).to_string(), x)?);
            }
        }
        _ => {
            return Err(format!(
                "TypeError: Object of type {} is not JSON serializable",
                type_name(v)
            ));
        }
    }
    Ok(format!("{{{}}}", out.join(", ")))
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn numbers_are_read_one_way() {
        let all: Vec<String> = numbers_in("2,50 mm, 3.0 and 10 at 0.5")
            .into_iter()
            .collect();
        assert_eq!(all, ["0.5", "10", "2.5", "3"]);
        assert_eq!(cites_a_rule("as NOTE-19 says".into()), Ok(true));
        assert_eq!(is_banned("Certainly.".into()), Ok(true));
        assert_eq!(is_filler("I'll keep that in mind".into()), Ok(true));
    }

    #[test]
    fn facts_are_written_as_python_writes_json() {
        let v = json!({"a": [1, 2.0, null, true], "é": {"$tuple": ["x\n"]}, "n": {"$num": "NaN"}});
        assert_eq!(
            dumps(&v).unwrap(),
            r#"{"a": [1, 2.0, null, true], "é": ["x\n"], "n": NaN}"#
        );
    }
}
