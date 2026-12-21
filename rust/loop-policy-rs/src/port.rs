//! The Rust port of `src/meshpipeline/agents/intake/loop_policy.py`'s text rules: a question asked twice, a reply that
//! brings the engine up, and the reply without it. The loop's own state (`IntakeLoopPolicy`) stays Python; the clock is
//! given (`now`).

#![forbid(unsafe_code)]

use std::collections::BTreeSet;
use std::sync::OnceLock;

use admission_rules_rs::port::py_int;
use engine_selection_rs::port::{declines, state};
use engine_text_rs::port::{compile, found, translate};
use fancy_regex::Regex;
use num_bigint::BigInt;
use patch_names_rs::port::casefold;
use serde_json::{Value, json};
use turn_rs::port::{ENGINE_SETTLED_NUDGE, ENGINE_UNSETTLED_NUDGE, py_str};
use unit_clarification_rs::port::{get_in, items_of, iterate, py_type};
use vocabulary_rs::port::{engines_named_in, str_or_empty};

/// `_STOP`: words that carry no content when two questions are compared.
const STOP: &str = "a an and are as at be but by can do for from i if in is it of on or so that the this to we \
    what which will with would you your ok okay yes no go tell me differs right correct please \
    should want like also then now";
const MIN_WORDS: usize = 4;
const REPEAT_THRESHOLD: f64 = 0.6;

macro_rules! pattern {
    ($name:ident, $text:expr) => {
        fn $name() -> &'static Regex {
            static R: OnceLock<Regex> = OnceLock::new();
            R.get_or_init(|| compile(&$text))
        }
    };
}

pattern!(word_char, translate(r"[\w+⁺⁻₊₋]", false));
pattern!(
    engine_talk,
    translate(
        r"\b(?:engines?|meshers?|toolchains?|meshing (?:tool|program|software)s?)\b",
        true
    )
);
// `[^\W\d]` is a word character that is no digit
pattern!(
    sentence_break,
    translate(r#"(?:(?<=[\w--\d][.!?])|(?<=[)\]*`'"”’][.!?]))\s+"#, false)
);

fn space(c: char) -> bool {
    c.is_whitespace() || ('\u{1C}'..='\u{1F}').contains(&c)
}

/// `_words`: the content words of a question, one spelling for its math.
fn words(text: &str) -> Result<BTreeSet<String>, String> {
    let plain = casefold(&engineering_text_rs::port::plain(text.to_owned())?);
    let mut utf8 = [0; 4];
    let spaced: String = plain
        .chars()
        .map(|c| match c {
            '_' => ' ',
            c if found(word_char(), c.encode_utf8(&mut utf8)) => c,
            _ => ' ',
        })
        .collect();
    let content = |w: &&str| !w.is_empty() && !STOP.split(' ').any(|s| s == *w);
    Ok(spaced
        .split(' ')
        .filter(content)
        .map(str::to_owned)
        .collect())
}

/// Port of `repeats_a_question`: whether a reply asks what an earlier assistant message asked.
pub fn repeats_a_question(candidate: String, prior: Value) -> Result<bool, String> {
    if !candidate.contains('?') {
        return Ok(false);
    }
    let mine = words(&candidate)?;
    if mine.is_empty() {
        return Ok(false);
    }
    let prior = iterate(&prior)
        .ok_or_else(|| format!("TypeError: '{}' object is not iterable", py_type(&prior)))?;
    for text in prior {
        let text = str_or_empty(&text)?;
        if !text.contains('?') {
            continue;
        }
        let theirs = words(&text)?;
        if theirs.is_empty() {
            continue;
        }
        let both = mine.intersection(&theirs).count();
        let any = mine.len() + theirs.len() - both;
        let enough = mine.len() >= MIN_WORDS && theirs.len() >= MIN_WORDS;
        if mine == theirs || enough && both as f64 / any as f64 >= REPEAT_THRESHOLD {
            return Ok(true);
        }
    }
    Ok(false)
}

/// Port of `user_raised_the_engine`: whether the user's message names an engine or asks about the mesher.
pub fn user_raised_the_engine(text: String) -> Result<bool, String> {
    Ok(found(engine_talk(), &text) || !engines_named_in(text, String::new())?.is_empty())
}

/// Port of `engine_nudge_at`: the note a finished reply earns for how it speaks of the engine, or None.
pub fn engine_nudge_at(
    reply: String,
    selection: Option<Value>,
    latest_user_msg: String,
    revision: Option<String>,
    user_msg_count: Option<i64>,
    now: f64,
) -> Result<Option<String>, String> {
    let named = engines_named_in(reply.clone(), String::new())?;
    if named.is_empty() || user_raised_the_engine(latest_user_msg.clone())? {
        return Ok(None);
    }
    let selection = selection.unwrap_or_default();
    let state = state(&selection, now)?;
    if let ("proposed_selection", Some(count)) = (state.as_str(), user_msg_count) {
        let holds = |(k, _): &(Value, Value)| k == "proposed_msg_count";
        let asked = items_of(&selection)
            .unwrap_or_default()
            .into_iter()
            .find(holds);
        let asked = py_int(&asked.map_or(json!(-2), |(_, v)| v))?;
        if asked + 1 == BigInt::from(count)
            && (latest_user_msg.contains('?')
                || declines(
                    str_or_empty(&get_in(&selection, "engine")?)?,
                    latest_user_msg,
                )?)
        {
            return Ok(None);
        }
    }
    if state == "confirmed_selection" {
        let settled = get_in(&selection, "confirmed_revision")?;
        let settled_now = revision.is_some_and(|r| settled == r.as_str());
        let left_alone = settled_now || casefold(&reply).contains("heads-up");
        return Ok((!left_alone).then(|| ENGINE_SETTLED_NUDGE.to_owned()));
    }
    Ok((named.len() == 1).then(|| ENGINE_UNSETTLED_NUDGE.to_owned()))
}

/// `_SENTENCE_BREAK.split(line)`, the blank pieces left out.
fn sentences(line: &str) -> Vec<&str> {
    let (mut out, mut from) = (Vec::new(), 0);
    for m in sentence_break().find_iter(line).filter_map(Result::ok) {
        out.push(&line[from..m.start()]);
        from = m.end();
    }
    out.push(&line[from..]);
    out.retain(|s| !s.chars().all(space));
    out
}

/// Port of `without_engine_sentences`: the reply without its sentences that name an engine, or None when nothing, or
/// not its question, is left.
pub fn without_engine_sentences(reply: String) -> Result<Option<String>, String> {
    let mut kept_lines = Vec::new();
    for line in reply.split('\n') {
        let all = sentences(line);
        let mut kept = Vec::new();
        for s in &all {
            if engines_named_in((*s).to_owned(), String::new())?.is_empty() {
                kept.push(*s);
            }
        }
        if all.is_empty() {
            kept_lines.push(line.to_owned());
        } else if !kept.is_empty() {
            kept_lines.push(kept.join(" "));
        }
    }
    // `\n{3,}` as two
    let mut text = kept_lines.join("\n");
    while text.contains("\n\n\n") {
        text = text.replace("\n\n\n", "\n\n");
    }
    let text = text.trim_matches(space);
    let asks_no_more = reply.contains('?') && !text.contains('?');
    Ok((!text.is_empty() && !asks_no_more).then(|| text.to_owned()))
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn a_question_asked_again_in_other_words_is_the_same_question() {
        let asked = json!(["Which fluid flows through the duct, air or water?"]);
        let again = |q: &str| repeats_a_question(q.to_owned(), asked.clone()).unwrap();
        assert!(again(
            "Is the fluid that flows through the duct air or water?"
        ));
        assert!(!again("How fast is the inlet flow, in m/s?"));
    }

    #[test]
    fn a_sentence_naming_the_engine_goes_and_a_numbered_line_stays_whole() {
        let left = |t: &str| without_engine_sentences(t.to_owned()).unwrap();
        assert_eq!(
            left("I'll keep Gmsh. 1. Air at 15 °C - ok?").as_deref(),
            Some("1. Air at 15 °C - ok?")
        );
        assert_eq!(left("Should Gmsh do it? Fine."), None);
    }
}
