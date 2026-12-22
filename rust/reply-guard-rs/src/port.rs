//! The Rust port of `src/meshpipeline/agents/intake/reply_guard.py`: the truth check of a chat reply - what in it claims
//! the app did something it did not - and the app's internal record kept out of what is said.

#![forbid(unsafe_code)]

use std::collections::BTreeSet;
use std::sync::LazyLock;
use turn_rs::port::{at, joined, number, text_at};

use ground_plane_rs::port::iterate;
use reply_did_rs::port::{SET, SET_DIFFERENTLY, sets};
use reply_rules_rs::port::dumps;
use said_kind_rs::port::{Words, fold, get};
use serde_json::{Value, json};
use vocabulary_rs::port::{str_or_empty, truthy};

const INTERNAL_MARKS: [&str; 2] = [
    "GEOMETRY CHECK (confirmed by the user):",
    "GEOMETRY CHECK (drawing your part):",
];
/// "2 elements through the wall" is talk about a wall, not a mesh size: a count is a size from here up.
const COUNT_FROM: f64 = 100.0;

macro_rules! rx {
    ($name:ident, $($pattern:expr),+) => {
        static $name: LazyLock<Words> = LazyLock::new(|| Words::new(concat!($($pattern),+)));
    };
}
rx!(
    INTERNAL,
    r"GEOMETRY CHECK \((?:confirmed by the user|drawing your part)\)|\binput_kind\b|",
    r"\bmesh_fidelity\b|\b(?:solid|fluid|body)-(?:body|assembly|domain|surface)\b"
);
rx!(PARAGRAPH, r"\n\s*\n");
rx!(NUMBER, r"\d+(?:[.,]\d+)?");
rx!(
    WITH_UNIT,
    r"(?<![\w.])(\d+(?:[.,]\d+)?)\s*(?:x\s*\d+(?:[.,]\d+)?\s*)*(",
    r"mm|millimet(?:re|er)s?|cm|µm|um|microns?|m/s|met(?:re|er)s?|m|inch(?:es)?|%|°\s*c|deg(?:rees)?|",
    r"sec(?:onds?)?|min(?:utes?)?|hours?|k|thousand|million|elements?|cells?|tets?|hexes|nodes?",
    r")(?![\w/])"
);
rx!(LENGTH, r"^(?:mm|millimet|cm|µm|um|micron|m$|met|in$|inch)");
rx!(MAGNITUDE, r"^(?:k|thousand|million)$");
rx!(COUNT_NOUN, r"^(?:elements?|cells?|tets?|hexes|nodes?)$");
rx!(
    CLAIM,
    r"\b(?:i(?:'| ha)ve (?:set|put|applied|added|changed|made|refined|coarsened)|i set|i applied|",
    r"i changed|i refined|(?:is|are) now (?:set|applied)|(?:is|are) (?:set|applied)(?! (?:when|once|at|",
    r"during|by|in|later|before))|has been (?:set|applied|changed)|have been (?:set|applied|changed))\b"
);
rx!(
    NEGATED,
    r"(?:n't|n’t|\bnot|\bnever|\bno|\bnothing|\bnone|\bcannot|\byet to)\b[^.;]{0,30}$"
);
rx!(
    CONDITION,
    r"(?:\bwhether|\bif|\bonce|\bwhen|\bwant me to|\bshall i|\bcould|\bwould)\b[^.;,]{0,40}$"
);
rx!(
    THIS_MESH,
    r"\b(?:the plan|this mesh|your mesh|the mesh will|it(?:'ll| will) (?:be|have|come)|",
    r"that(?:'ll| will) (?:be|give|come)|comes? to|you(?:'ll| will) get|planned|we(?:'ll| will) ",
    r"get)\b"
);
rx!(SENTENCE, r"(?<=[.?!])\s+");

/// `text.split()` at the places a pattern finds: the pieces between.
fn split<'a>(rx: &Words, text: &'a str) -> Vec<&'a str> {
    // a folded text has one ASCII character for each of the text's own: places in characters
    let bytes: Vec<usize> = text
        .char_indices()
        .map(|(i, _)| i)
        .chain([text.len()])
        .collect();
    let (mut out, mut from) = (Vec::new(), 0);
    for (a, b) in rx.spans(&fold(text)) {
        out.push(&text[bytes[from]..bytes[a]]);
        from = b;
    }
    out.push(&text[bytes[from]..]);
    out
}

/// Port of `is_internal`: a stored message that is the app's own record of a stage.
pub fn is_internal(m: Value) -> Result<bool, String> {
    let Some(said) = get(&m, "content") else {
        return Ok(false);
    };
    let said = said.map_or(Ok(String::new()), str_or_empty)?;
    let said =
        said.trim_start_matches(|c: char| c.is_whitespace() || matches!(c, '\u{1c}'..='\u{1f}'));
    Ok(INTERNAL_MARKS.iter().any(|mark| said.starts_with(mark)))
}

/// Port of `leaks`: the app's internal record quoted in a reply, "" when none is.
pub fn leaks(text: String) -> Result<String, String> {
    let first = INTERNAL.spans(&fold(&text)).into_iter().next();
    Ok(first.map_or_else(String::new, |(a, b)| {
        text.chars().skip(a).take(b - a).collect()
    }))
}

/// Port of `without_internal`: the text with any paragraph that quotes the internal record left out.
pub fn without_internal(text: String) -> Result<String, String> {
    let mut kept = Vec::new();
    for p in split(&PARAGRAPH, &text) {
        if leaks(p.to_owned())?.is_empty() {
            kept.push(p);
        }
    }
    let kept = kept.join("\n\n");
    Ok(kept
        .trim_matches(|c: char| c.is_whitespace() || matches!(c, '\u{1c}'..='\u{1f}'))
        .to_owned())
}

/// `_countish`: a number that states a mesh size - a magnitude, or a count of elements from `COUNT_FROM`.
fn countish(num: &str, unit: &str) -> bool {
    let u = fold(unit);
    let many = || number(&json!(num)).is_ok_and(|n| n >= COUNT_FROM);
    MAGNITUDE.found(&u) || COUNT_NOUN.found(&u) && many()
}

/// `_norm_num`: a number written one way ("2,50" is "2.5").
fn norm_num(n: &str) -> String {
    let n = n.replace(',', ".");
    let n = if n.contains('.') {
        n.trim_end_matches('0').trim_end_matches('.').to_owned()
    } else {
        n
    };
    if n.is_empty() { "0".to_owned() } else { n }
}

/// `_numbers`: the numbers a text holds, each written one way.
fn numbers_in(text: &str) -> BTreeSet<String> {
    let chars: Vec<char> = text.chars().collect();
    NUMBER
        .spans(&fold(text))
        .into_iter()
        .map(|(a, b)| norm_num(&chars[a..b].iter().collect::<String>()))
        .collect()
}

/// `_set_values`: the numbers really set this turn.
fn set_values(did: &[Value]) -> Result<BTreeSet<String>, String> {
    let mut out = BTreeSet::new();
    for i in did {
        let status = at(i, "status")?;
        if status == SET {
            out.extend(numbers_in(&dumps(i)?));
        } else if status == SET_DIFFERENTLY {
            out.extend(numbers_in(&format!(
                "{} {}",
                text_at(i, "why")?,
                text_at(i, "where")?
            )));
        }
    }
    Ok(out)
}

/// `_claims`: whether a sentence says the app did something, not denied nor put as a condition.
fn claims(sentence: &str) -> bool {
    let folded = fold(sentence);
    CLAIM.spans(&folded).iter().any(|(from, _)| {
        let before = &folded[..*from];
        !NEGATED.found(before) && !CONDITION.found(before)
    })
}

/// Port of `check`: what in the reply claims the app did something it did not, "" when nothing does.
pub fn check(reply: String, b: Value, conversation: Option<Value>) -> Result<String, String> {
    let text = joined(&reply);
    if text.is_empty() {
        return Ok("the reply was empty".into());
    }
    let leaked = leaks(text.clone())?;
    if !leaked.is_empty() {
        return Ok(format!(
            "it quotes the app's internal record ('{leaked}'), which the user never sees - say what it means in {}",
            "your own words (part.part_check and part.each_part hold it)"
        ));
    }
    let did = at(&b, "did_this_turn")?;
    let did = if truthy(&did) {
        iterate(&did)?
    } else {
        Vec::new()
    };
    let set_now = set_values(&did)?;
    let mut any_set = false;
    for i in &did {
        any_set = any_set || sets(i)?;
    }
    let mut held = numbers_in(&dumps(&b)?);
    let mut said = Vec::new();
    let talked = conversation
        .filter(truthy)
        .map_or(Ok(Vec::new()), |c| iterate(&c))?;
    for m in talked.iter().filter(|m| get(m, "").is_some()) {
        said.push(text_at(m, "content")?);
    }
    held.extend(numbers_in(&said.join(" ")));
    for sentence in split(&SENTENCE, &text) {
        let claim = claims(sentence);
        if claim && !any_set {
            return Ok(format!(
                "'{sentence}' says the app set or changed something, but nothing was set by this {}",
                "message (did_this_turn)"
            ));
        }
        let folded = fold(sentence);
        let chars: Vec<char> = sentence.chars().collect();
        for m in WITH_UNIT.groups(&folded) {
            let part = |k: usize| {
                let place = m.get(k).copied().flatten();
                place.map_or_else(String::new, |(a, b)| chars[a..b].iter().collect::<String>())
            };
            let (whole, unit) = (part(0), part(2));
            let num = norm_num(&part(1));
            if claim && LENGTH.found(&fold(&unit)) && !set_now.contains(&num) {
                let values = if set_now.is_empty() {
                    "none".into()
                } else {
                    str_or_empty(&json!(set_now))?
                };
                return Ok(format!(
                    "'{whole}' is said as set, but the values set this turn are {values} (did_this_turn)"
                ));
            }
            if !held.contains(&num) && countish(&num, &unit) && THIS_MESH.found(&folded) {
                return Ok(format!(
                    "'{whole}' is given as this mesh's count, but the note does not hold that number (the {}",
                    "plan's own count, if any, is in plan)"
                ));
            }
        }
    }
    Ok(String::new())
}

#[cfg(test)]
mod tests {
    use super::*;

    fn said(reply: &str, did: Value) -> String {
        check(
            reply.into(),
            json!({ "did_this_turn": did, "plan": { "elements": 360000 } }),
            None,
        )
        .unwrap()
    }

    #[test]
    fn numbers_are_read_one_way() {
        let all: Vec<String> = numbers_in("2,50 mm, 3.0 and 10 at 0.5 or 0.0")
            .into_iter()
            .collect();
        assert_eq!(all, ["0", "0.5", "10", "2.5", "3"]);
        assert_eq!(norm_num("00,00"), "00");
    }

    #[test]
    fn a_claim_with_nothing_set_is_named() {
        assert!(
            said("I've set 2 mm there.", json!([]))
                .starts_with("'I've set 2 mm there.' says the app set")
        );
        assert_eq!(
            said(
                "I haven't set anything; once it is set, you'll see.",
                json!([])
            ),
            ""
        );
        let set = json!([{ "what": "1 mm", "status": "set" }]);
        assert_eq!(said("I've set 1 mm on it.", set.clone()), "");
        assert_eq!(
            said("I've set 1.50 mm on it.", set),
            "'1.50 mm' is said as set, but the values set this turn are ['1'] (did_this_turn)"
        );
    }

    #[test]
    fn a_count_nobody_holds_is_named_and_a_textbook_one_is_not() {
        assert!(said("The plan comes to 2 million elements.", json!([])).contains("'2 million'"));
        assert_eq!(said("The plan has 360000 elements.", json!([])), "");
        assert_eq!(said("People often use 5 million cells.", json!([])), "");
    }

    #[test]
    fn the_internal_record_is_never_quoted() {
        assert!(
            said("It is a solid-body part.", json!([]))
                .starts_with("it quotes the app's internal record ('solid-body')")
        );
        assert_eq!(
            without_internal("One.\n \nThe input_kind is x.\n\nTwo. ".into()).unwrap(),
            "One.\n\nTwo."
        );
        assert!(
            is_internal(json!({ "content": "  GEOMETRY CHECK (drawing your part): x" })).unwrap()
        );
    }
}
