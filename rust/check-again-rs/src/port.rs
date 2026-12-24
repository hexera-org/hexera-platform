//! The Rust port of `src/meshpipeline/application/check_again.py`: whether the user's words ask to run the part check
//! again (`asks_check_again`), and whether they went on without a check that did not finish (`carried_on`). Python's
//! text rules as CPython 3.12 (Unicode 15.0) applies them: `str.lower` (display-names-rs), `str.isalnum`, `str.split`
//! and `str.strip`; `str()` of a stored value and `m.get(...)` with their errors (turn-rs).

#![forbid(unsafe_code)]

use serde_json::Value;
use turn_rs::port::carry::{call, out_err, unlone};
use turn_rs::port::{at, items, py_str, str_or_empty};
use unicode_general_category::{GeneralCategory as G, get_general_category};

/// `CHECK_FAILED_LINE`: what the chat says when the part check did not finish.
const CHECK_FAILED_LINE: &str =
    "The part check did not finish. Check it again, or carry on without it.";
/// The whole answers that ask for the check again, folded.
const AGAIN_SAID: [&str; 7] = [
    "check again",
    "retry",
    "try again",
    "rerun",
    "re run",
    "run it again",
    "check it again",
];
/// The words that, with "again", ask for the check again.
const AGAIN_WITH: [&str; 5] = ["check", "checking", "retry", "run", "try"];

/// `str.isalnum` of one character: a letter or a number (every L* and N* category, and only those).
fn alnum(c: char) -> bool {
    use G::{
        DecimalNumber, LetterNumber, LowercaseLetter, ModifierLetter, OtherLetter, OtherNumber,
        TitlecaseLetter, UppercaseLetter,
    };
    matches!(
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

/// `str.isspace` of one character: Unicode's White_Space and U+001C..U+001F.
fn space(c: char) -> bool {
    c.is_whitespace() || ('\u{1C}'..='\u{1F}').contains(&c)
}

/// `_fold`: the words lowered, every run of what is not a letter or a number one space.
fn fold(text: &str) -> String {
    let low = display_names_rs::port::lower(text);
    let kept: String = low
        .chars()
        .map(|c| if alnum(c) { c } else { ' ' })
        .collect();
    kept.split(space)
        .filter(|w| !w.is_empty())
        .collect::<Vec<_>>()
        .join(" ")
}

fn asks(text: &str) -> bool {
    let said = fold(text);
    if AGAIN_SAID.contains(&said.as_str()) {
        return true;
    }
    let words: Vec<&str> = said.split(space).filter(|w| !w.is_empty()).collect();
    words.contains(&"again") && AGAIN_WITH.iter().any(|w| words.contains(w))
}

/// Port of `asks_check_again` (`src/meshpipeline/application/check_again.py:21`).
pub fn asks_check_again(text: Value) -> Result<bool, String> {
    let _call = call();
    let got = unlone(text).and_then(|t| Ok(asks(&str_or_empty(&t)?)));
    got.map_err(out_err)
}

fn role_is(m: &Value, role: &str) -> Result<bool, String> {
    Ok(at(m, "role")?.as_str() == Some(role))
}

fn went_on(messages: &Value) -> Result<bool, String> {
    let said = items(messages)?;
    let mut last = None;
    for (i, m) in said.iter().enumerate() {
        if role_is(m, "assistant")?
            && str_or_empty(&at(m, "content")?)?.trim_matches(space) == CHECK_FAILED_LINE
        {
            last = Some(i);
        }
    }
    let Some(last) = last else {
        return Ok(false);
    };
    for m in &said[last + 1..] {
        if role_is(m, "user")?
            && !str_or_empty(&at(m, "content")?)?
                .trim_matches(space)
                .is_empty()
            && !asks(&py_str(&at(m, "content")?)?)
        {
            return Ok(true);
        }
    }
    Ok(false)
}

/// Port of `carried_on` (`src/meshpipeline/application/check_again.py:30`).
pub fn carried_on(messages: Option<Value>) -> Result<bool, String> {
    let _call = call();
    let got = unlone(messages.unwrap_or_default()).and_then(|m| went_on(&m));
    got.map_err(out_err)
}
