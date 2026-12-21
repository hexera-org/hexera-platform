//! The Rust port of `src/meshpipeline/agents/intake/question.py`: a question about the summary, told from a request to
//! change it.

#![forbid(unsafe_code)]

use std::sync::OnceLock;

use engine_text_rs::port::{compile, found, translate};
use fancy_regex::Regex;
use patch_names_rs::port::casefold;
use unit_clarification_rs::port::lower;
use vocabulary_rs::port::engines_named_in;

const CHANGE_WORDS: &str = "make change set switch increase decrease raise lower add remove drop refine finer coarser \
    instead rather replace move rename turn enable disable include exclude more less fewer bigger smaller larger \
    different another other try redo edit";

fn space(c: char) -> bool {
    c.is_whitespace() || ('\u{1C}'..='\u{1F}').contains(&c)
}

fn asks_of_themselves(low: &str) -> bool {
    static R: OnceLock<Regex> = OnceLock::new();
    let pattern = r"\b(?:should|do|does|must)\s+i\b|\bi\s+(?:need|have)\s+to\b";
    found(R.get_or_init(|| compile(&translate(pattern, false))), low)
}

fn turns_something(low: &str) -> bool {
    static R: OnceLock<Regex> = OnceLock::new();
    let pattern = r"\bturn(?:s|ed)?\s+(?:\w+\s+){0,2}(?:on|off|up|down)\b";
    found(R.get_or_init(|| compile(&translate(pattern, false))), low)
}

/// Port of `is_question`: whether the answer to a summary only asks something about it.
pub fn is_question(message: String, engine: String) -> Result<bool, String> {
    if !message.contains('?') {
        return Ok(false);
    }
    let low = casefold(&message);
    let mut words = low
        .split(|c: char| !c.is_ascii_lowercase())
        .filter(|w| !w.is_empty())
        .peekable();
    if words.peek().is_none()
        || !engines_named_in(message, lower(engine.trim_matches(space)))?.is_empty()
    {
        return Ok(false);
    }
    if asks_of_themselves(&low) {
        return Ok(true);
    }
    let turns = turns_something(&low);
    let changes = |w: &str| CHANGE_WORDS.split(' ').any(|c| c == w) && (w != "turn" || turns);
    Ok(!words.any(changes))
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn a_change_word_is_a_change_unless_it_is_the_users_own_action() {
        let ask = |t: &str| is_question(t.into(), "cfmesh".into()).unwrap();
        assert!(
            ask("how did the mesh turn out?")
                && ask("which parts should I set as bonded contacts?")
        );
        assert!(
            !ask("can you make it finer?")
                && !ask("could you turn the layers off?")
                && !ask("go ahead")
        );
    }
}
