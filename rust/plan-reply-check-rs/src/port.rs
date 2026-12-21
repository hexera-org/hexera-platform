//! The Rust port of `src/meshpipeline/agents/intake/plan_reply_check.py`: the guard on the plan step's model-written
//! replies - why a reply to a requirement, or an answer to a question, may not be said, against the facts it was written
//! from.

#![forbid(unsafe_code)]

use std::collections::BTreeSet;
use std::sync::OnceLock;

use engine_text_rs::port::{compile, sub, translate};
use fancy_regex::Regex;
use ground_plane_rs::port::{iterate, type_name};
use patch_names_rs::port::casefold;
use reply_rules_rs::port::{cites_a_rule, dumps, is_banned, is_filler, numbers_in};
use said_kind_rs::port::{Words, fold, get};
use serde_json::{Value, json};
use user_notes_rs::port::is_digit;
use vocabulary_rs::port::{str_or_empty, truthy};

const MAX_CHARS: usize = 400;
/// `MAX_ANSWER_CHARS`: an answer may say a little more than a requirement's reply.
const MAX_ANSWER_CHARS: usize = 500;
/// `KEPT_SENTENCES`: the most sentences a kept reply has, one more when a picture came.
const KEPT_SENTENCES: usize = 2;
/// `_COUNT_WORDS`, from two to ten.
const COUNT_WORDS: [&str; 9] = [
    "two", "three", "four", "five", "six", "seven", "eight", "nine", "ten",
];
/// `_GENERIC`: words that name no ask by themselves.
const GENERIC: &str = "mesh meshes element elements cell cells size sizes global whole part every around about first \
    from with your notes shell solid each where they this that them than into only fit better";
/// `_BOUND_WORDS`: a count's bound in the reply's words.
const BOUND_WORDS: [(&str, &str); 3] = [
    (
        "at most",
        r"\b(?:under|below|at most|no more than|max\w*|less than|fewer than|cap\w*|within|limit\w*|ceiling)\b",
    ),
    (
        "at least",
        r"\b(?:at least|over|above|more than|min\w*|no fewer|no less|floor)\b",
    ),
    (
        "about",
        r"\b(?:about|around|roughly|approximately|close to|near|aim\w*|target\w*)\b",
    ),
];
const CLAIM: &str = concat!(
    r"\b(?:applied|applying|added|in place|done|i(?:'| ha)ve (?:set|made|added|put|gone|applied|noted|got)|",
    r"i set|i(?:'| wi)ll (?:go|use|set|make|hold|keep|put|add|apply)|is set|are set|now set|set to|set at|",
    r"set on|will use|now using|now uses|sized|gets?|getting)\b"
);
const CANT: &str = r"\b(?:can'?t|cannot|can not|won'?t|isn'?t|aren'?t|not|no)\b";
const GUESS_SAID: &str = concat!(
    r"\b(?:click|pick|guess\w*|took (?:that|it|this) as|assum\w*|another (?:spot|place|one)|somewhere else|",
    r"elsewhere|different (?:spot|place|one)|meant)\b"
);
const CLICK: &str = r"\b(?:click|pick|select)\w*\b";
const NONE_SAID: &str = concat!(
    r"\b(?:couldn'?t find|could not find|can'?t find|cannot find|didn'?t find|did not find|found no|find no|",
    r"doesn'?t have|does not have|has no|have no|there (?:are|is) no|there aren'?t|there isn'?t|",
    r"no \w+(?: \w+)? (?:on|in) (?:this|the) part|none)\b"
);
const UNREAD: &str = r"\b(?:couldn'?t|could not|can'?t|cannot|unable|didn'?t|did not)\b";
const KEPT: &str = concat!(
    r"\b(?:kept|keep(?:ing)?|noted|noting|saved|hold(?:ing)? on to|held|remember\w*|in mind|made a note|",
    r"take note|taken note)\b"
);
const PICKED_FACES: &str = concat!(
    r"\b(?:th(?:at|is|ose|ese|e) faces?|faces? you (?:picked|selected|clicked|chose)|(?:picked|selected|",
    r"clicked) faces?|both faces|each face|all \w+ faces)\b"
);
const WHOLE: &str =
    r"\b(?:whole|everywhere|entire|all over|overall|global\w*|throughout|rest of)\b";
const SURE: &str =
    r"\b(?:guarantee\w*|promise\w*|for sure|definitely|no matter what|whatever happens)\b";
const MAY: &str = concat!(
    r"\b(?:if|may|might|could|can'?t|cannot|won'?t|unless|depend\w*|result|wins?|first|gives? way|gave way|",
    r"priority)\b"
);
const SET_CLAIM: &str = concat!(
    r"\b(?:applied|applying|in place|locked in|i(?:'| ha)ve (?:set|made|added|put|applied|gone)|i set|i(?:'|",
    r" wi)ll (?:set|use|apply|make|put|add|go|hold)|is set|are set|now set|set to|set at|set on|sized|",
    r"guarantee\w*|will be (?:applied|set|used)|done)\b"
);
const NEGATED: &str = r"(?:n't|n’t|\bnot|\bnever|\bno|\bcannot)\b[^.;]{0,25}$";
const FORM_WORDS: &str = r"\b(?:checklist|lock(?:ed)? (?:it |that |this )?in)\b";
const MENU: &str = concat!(
    r"\b(?:(?:i|you) can (?:set|give|type|click|pick|add)|click\w*|quality limit|element count|",
    r"if you want something)\b"
);
const RESULT: &str = r"\bresults?\b";
const QUOTED: &str = r#"[\"“”]([^\"“”]+)[\"“”]"#;
const NOTHING_SAID: &str = concat!(
    r"\b(?:nothing|doesn'?t|does not|don'?t|do not|won'?t|will not|can'?t|cannot|isn'?t|",
    r"no (?:\w+ ){0,3}(?:setting|change))\b"
);
const IF_BEFORE: &str = concat!(
    r"(?:\bwhether|\bif)\b[^.;,]{0,40}$|\b(?:may|might|could|would|can)(?:\s+not)?(?:\s+(?:be|have been|get|",
    r"have))?\s*$"
);
const IF_AFTER: &str = r"^[^.;,]{0,30}\b(?:if|whether|unless)\b";
const FINER_WHOLE: &str = concat!(
    r"\b(?:finer|coarser)\b[^.]{0,40}\b(?:whole|entire|everywhere|all over)\b|\b(?:whole|",
    r"entire)\b[^.]{0,40}\b(?:finer|coarser)\b"
);
const BIGGER: &str = r"\b(?:bigger|larger|faster|more powerful)\s+machine\b";
const BIG_WORDS: &str = r"\b(?:hundreds?|thousands?|millions?|billions?|dozens?)\b";
const SET_NOW: &str =
    r"\bi(?:'| ha)ve (?:set|added|put|applied|made)\b|\bi(?:'| wi)ll (?:set|add|apply)\b";

// ------------------------------------------------------------------------------------------------
// Python's values and its `re`

fn space(c: char) -> bool {
    c.is_whitespace() || ('\u{1C}'..='\u{1F}').contains(&c)
}

/// `" ".join(text.split())`.
fn joined(text: &str) -> String {
    let words: Vec<&str> = text.split(space).filter(|w| !w.is_empty()).collect();
    words.join(" ")
}

/// `v.get(key)`, null for a key that is not there; Python's AttributeError for what is no mapping.
fn at(v: &Value, key: &str) -> Result<Value, String> {
    let held = get(v, key);
    let held = held.ok_or_else(|| {
        format!(
            "AttributeError: '{}' object has no attribute 'get'",
            type_name(v)
        )
    })?;
    Ok(held.cloned().unwrap_or_default())
}

/// `bool(v.get(key))`.
fn has(v: &Value, key: &str) -> Result<bool, String> {
    Ok(truthy(&at(v, key)?))
}

/// `str(v.get(key) or "")`.
fn text_at(v: &Value, key: &str) -> Result<String, String> {
    str_or_empty(&at(v, key)?)
}

/// `v.get(key) or ()`, gone through.
fn each(v: &Value, key: &str) -> Result<Vec<Value>, String> {
    let held = at(v, key)?;
    if truthy(&held) {
        iterate(&held)
    } else {
        Ok(Vec::new())
    }
}

/// `f.get("message") or {}`.
fn message(f: &Value) -> Result<Value, String> {
    let message = at(f, "message")?;
    Ok(if truthy(&message) { message } else { json!({}) })
}

/// A pattern of this module under re.IGNORECASE, compiled once.
macro_rules! rx {
    ($pattern:ident) => {{
        static R: OnceLock<Words> = OnceLock::new();
        R.get_or_init(|| Words::new($pattern))
    }};
}

/// A pattern matched as it is written, compiled once.
macro_rules! exact {
    ($pattern:expr) => {{
        static R: OnceLock<Regex> = OnceLock::new();
        R.get_or_init(|| compile(&translate($pattern, false)))
    }};
}

/// `rx.findall(text)`: the group the pattern has, or the whole match.
fn all(rx: &Regex, text: &str) -> Vec<String> {
    let found = rx.captures_iter(text).filter_map(Result::ok);
    found
        .filter_map(|c| c.iter().last().flatten().map(|m| m.as_str().to_owned()))
        .collect()
}

/// `rx.split(text)`.
fn split<'t>(rx: &Regex, text: &'t str) -> Vec<&'t str> {
    let (mut out, mut last) = (Vec::new(), 0);
    for m in rx.find_iter(text).filter_map(Result::ok) {
        out.push(&text[last..m.start()]);
        last = m.end();
    }
    out.push(&text[last..]);
    out
}

/// Whether a casefolded text holds a word on its own.
fn holds_word(low: &str, word: &str) -> bool {
    let letter = |c: char| {
        fold(c.encode_utf8(&mut [0; 4]))
            .starts_with(|c: char| c.is_ascii_alphanumeric() || c == '_')
    };
    low.match_indices(word).any(|(at, _)| {
        let (before, after) = (
            low[..at].chars().next_back(),
            low[at + word.len()..].chars().next(),
        );
        !before.is_some_and(letter) && !after.is_some_and(letter)
    })
}

/// A reply as the checks read it: single-spaced, with its folded text.
struct Reply {
    text: String,
    folded: String,
    low: String,
}

impl Reply {
    fn new(reply: &str) -> Self {
        let text = joined(reply);
        Self {
            folded: fold(&text),
            low: casefold(&text),
            text,
        }
    }

    fn says(&self, rx: &Words) -> bool {
        rx.found(&self.folded)
    }

    /// The checks every reply has, "" when they pass.
    fn general(&self, limit: usize) -> Result<&'static str, String> {
        Ok(if self.text.is_empty() {
            "empty"
        } else if self.text.chars().count() > limit {
            "too long"
        } else if cites_a_rule(self.text.clone())? {
            "a rule id"
        } else if is_banned(self.text.clone())? {
            "an exclamation, filler or emoji"
        } else {
            ""
        })
    }
}

fn no_such_number(words: Vec<String>) -> String {
    format!("a number not in the facts ({})", words.join(", "))
}

// ------------------------------------------------------------------------------------------------
// where a fact is

/// `_places`: the words that name where each applied fact is, in their natural short forms.
fn places(f: &Value) -> Result<Vec<String>, String> {
    const FACE: &str = r"\bFace \d+\b";
    static LEAD: OnceLock<Regex> = OnceLock::new();
    let lead = LEAD.get_or_init(|| compile(&translate(r"^(?:the|a|an)\s+", true)));
    let mut out = Vec::new();
    for a in each(f, "applied")? {
        let place = text_at(&a, "where")?;
        out.extend(all(exact!(FACE), &place));
        let bare = sub(exact!(r"\([^)]*\)"), &place, |_| String::new());
        for piece in split(exact!(r",\s*|\s+and\s+"), &bare) {
            let piece = sub(lead, piece.trim_matches(space), |_| String::new());
            let piece = piece.trim_matches(space);
            if piece.chars().count() >= 3 {
                out.push(piece.to_owned());
                let noun = piece.rsplit(space).next().unwrap_or_default();
                if noun.chars().count() >= 3 && !noun.chars().all(is_digit) {
                    out.push(noun.to_owned());
                }
            }
        }
        let sizes = all(exact!(r"\((?:[^)]*?)(\d+(?:\.\d+)?) ?mm"), &place);
        out.extend(sizes.iter().map(|m| format!("{m} mm")));
    }
    for label in each(&message(f)?, "faces_picked")? {
        out.extend(all(exact!(FACE), &as_text(&label)?));
    }
    Ok(out)
}

/// `str(v)`.
fn as_text(v: &Value) -> Result<String, String> {
    if let Value::String(s) = v {
        return Ok(s.clone());
    }
    let list = str_or_empty(&json!([v]))?;
    Ok(list[1..list.len() - 1].to_owned())
}

fn place_named(reply: &Reply, f: &Value) -> Result<bool, String> {
    if places(f)?.iter().any(|p| reply.low.contains(&casefold(p))) {
        return Ok(true);
    }
    let applied = each(f, "applied")?;
    let picked = each(&message(f)?, "faces_picked")?.len();
    let mut on_faces = false;
    for a in applied.iter().filter(|_| picked > 0) {
        let named = |place: &str| engine_text_rs::port::found(exact!(r"\bFace \d+"), place);
        on_faces = on_faces
            || text_at(a, "where")?.contains("faces you picked")
            || named(&as_text(&at(a, "where")?)?);
    }
    if on_faces {
        let how_many = |n: String| holds_word(&reply.low, &n);
        let in_words = || {
            COUNT_WORDS
                .get(picked.wrapping_sub(2))
                .is_some_and(|w| how_many((*w).to_owned()))
        };
        let counted = || {
            picked > 1 && (how_many(picked.to_string()) || in_words()) && reply.low.contains("face")
        };
        if reply.says(rx!(PICKED_FACES)) || counted() {
            return Ok(true);
        }
    }
    let mut whole = false;
    for a in &applied {
        whole = whole || text_at(a, "place")? == "the whole model";
    }
    Ok(whole && reply.says(rx!(WHOLE)))
}

// ------------------------------------------------------------------------------------------------
// what a reply claims

/// `_claims_set`: a claim that something is or was set - not one negated or said as a condition.
fn claims_set(reply: &Reply) -> bool {
    let folded = &reply.folded;
    rx!(SET_CLAIM).spans(folded).into_iter().any(|(from, to)| {
        let (before, after) = (&folded[..from], &folded[to..]);
        !(rx!(NEGATED).found(before) || rx!(IF_BEFORE).found(before) || rx!(IF_AFTER).found(after))
    })
}

/// `_quotes_them`: a quoted span of three words or more that is their own sentence.
fn quotes_them(reply: &Reply, f: &Value) -> Result<bool, String> {
    let said = joined(&casefold(&text_at(&message(f)?, "words")?));
    Ok(all(exact!(QUOTED), &reply.text).iter().any(|quoted| {
        let span = joined(casefold(quoted).trim_matches([' ', '.', ',', '!', '?']));
        span.split(' ').count() >= 3 && said.contains(&span)
    }))
}

/// `_kept_check`: a reply to words that set nothing reads like a person, "" when it may be said.
fn kept_check(reply: &Reply, f: &Value) -> Result<&'static str, String> {
    if reply.says(rx!(FORM_WORDS)) {
        return Ok("our form words ('checklist', 'lock in')");
    }
    if reply.says(rx!(MENU)) {
        return Ok("a list of what can be set");
    }
    let mut words: Vec<&str> = reply.text.split(' ').collect();
    words.pop();
    let sentences = 1 + words.iter().filter(|w| w.ends_with(['.', '?'])).count();
    if sentences > KEPT_SENTENCES + usize::from(has(&message(f)?, "pictures")?) {
        return Ok("words that set nothing said in more than two sentences");
    }
    if quotes_them(reply, f)? {
        return Ok("their sentence quoted back");
    }
    Ok(if reply.says(rx!(RESULT)) {
        "a promise about the result for words that set nothing"
    } else {
        ""
    })
}

/// `_count_check`: a count is said with its own number and bound, and never as sure when it may not hold.
fn count_check(reply: &Reply, f: &Value) -> Result<&'static str, String> {
    static R: OnceLock<[Words; 3]> = OnceLock::new();
    let bounds = R.get_or_init(|| BOUND_WORDS.map(|(_, words)| Words::new(words)));
    let said = numbers_in(&reply.text);
    for a in each(f, "applied")? {
        let c = at(&a, "count")?;
        if get(&c, "").is_none() {
            continue;
        }
        if !numbers_in(&text_at(&c, "number_as_typed")?).is_subset(&said) {
            return Ok("the count not said as typed");
        }
        let bound = text_at(&c, "bound")?;
        let own = BOUND_WORDS.iter().position(|(k, _)| *k == bound);
        if own.is_some_and(|i| !reply.says(&bounds[i])) && bounds.iter().any(|b| reply.says(b)) {
            return Ok("a count said with another bound");
        }
    }
    let unsure = has(f, "count_may_not_hold")? && (reply.says(rx!(SURE)) || !reply.says(rx!(MAY)));
    Ok(if unsure {
        "a count that may not hold said as sure"
    } else {
        ""
    })
}

/// `_cost_check`: a cost worth saying is said, and a bigger machine only when it is needed.
fn cost_check(reply: &Reply, f: &Value) -> Result<&'static str, String> {
    let cost = at(f, "what_it_costs")?;
    if get(&cost, "").is_none() {
        return Ok("");
    }
    if !numbers_in(&text_at(&cost, "elements_after")?).is_subset(&numbers_in(&reply.text)) {
        return Ok("the cost not said");
    }
    let bigger = reply.says(rx!(BIGGER)) && !has(&cost, "needs_a_bigger_machine")?;
    Ok(if bigger {
        "a bigger machine said when none is needed"
    } else {
        ""
    })
}

/// The words of four letters or more in a casefolded text, as 4-letter stems.
fn stems(low: &str, but: &str) -> BTreeSet<String> {
    let words = low
        .split(|c: char| !c.is_ascii_lowercase())
        .filter(|w| w.len() >= 4);
    words
        .filter(|w| !but.split_whitespace().any(|b| b == *w))
        .map(|w| w[..4].to_owned())
        .collect()
}

/// `_asks_check`: every ask in the message is answered, one that is not applied as not possible.
fn asks_check(reply: &Reply, f: &Value) -> Result<String, String> {
    let (words, said) = (stems(&reply.low, ""), numbers_in(&reply.text));
    for a in each(f, "asks_in_this_message")? {
        let what = text_at(&a, "what")?;
        let asked = numbers_in(&what);
        let keys = stems(&casefold(&what), GENERIC);
        if !asked.is_subset(&said)
            || (asked.is_empty() && !keys.is_empty() && keys.is_disjoint(&words))
        {
            return Ok(format!("an ask left out ({what})"));
        }
        if !is_set(&a)? && !reply.says(rx!(CANT)) {
            return Ok(format!(
                "an ask that is not applied, not said as such ({what})"
            ));
        }
    }
    Ok(String::new())
}

fn is_set(ask: &Value) -> Result<bool, String> {
    Ok(at(ask, "will_be")? == "applied as a setting")
}

/// The checks of what was applied, "" when they pass.
fn applied_check(reply: &Reply, f: &Value, applied: &[Value]) -> Result<&'static str, String> {
    let mut placed = false;
    for a in applied {
        placed = placed || !has(a, "count")?;
    }
    if placed && !place_named(reply, f)? {
        return Ok("no place named");
    }
    for why in [count_check(reply, f)?, cost_check(reply, f)?] {
        if !why.is_empty() {
            return Ok(why);
        }
    }
    if has(f, "the_count_sets_how_fine")? && reply.says(rx!(FINER_WHOLE)) {
        return Ok("a finer mesh on the whole part said beside a count (the count sets how fine)");
    }
    let mut guessed = false;
    for a in applied {
        guessed = guessed || text_at(a, "place")?.starts_with("YOUR guess");
    }
    Ok(if guessed && !reply.says(rx!(GUESS_SAID)) {
        "a guessed place not said as a guess"
    } else {
        ""
    })
}

/// The checks of what was not applied, "" when they pass.
fn other_checks(reply: &Reply, f: &Value, applied: &[Value]) -> Result<&'static str, String> {
    let mut any = !applied.is_empty() || !each(f, "flow_lines")?.is_empty();
    if !any {
        for a in each(f, "asks_in_this_message")? {
            any = is_set(&a)? || any;
        }
    }
    let kept = has(f, "kept_for_the_run")?;
    let sets_nothing = has(f, "sets_nothing")?;
    if sets_nothing || has(f, "not_by_meshing")? {
        if claims_set(reply) {
            return Ok("claims something was applied when nothing was (words that set nothing)");
        }
        if !reply.says(rx!(NOTHING_SAID)) {
            return Ok("words that set nothing, not said as setting nothing");
        }
        let why = if sets_nothing {
            kept_check(reply, f)?
        } else {
            ""
        };
        if !why.is_empty() {
            return Ok(why);
        }
    } else if kept && !any {
        if claims_set(reply) {
            return Ok("claims something was applied when nothing was (kept for the run)");
        }
    } else if !any && reply.says(rx!(CLAIM)) {
        return Ok("claims something was applied when nothing was");
    }
    if kept && (reply.says(rx!(UNREAD)) || !reply.says(rx!(KEPT))) {
        return Ok("a kept requirement not said as kept");
    }
    if has(f, "which_one")? && !reply.says(rx!(CLICK)) {
        return Ok("one place among several, and no click asked for");
    }
    if !has(f, "none_found")? {
        return Ok("");
    }
    Ok(if !reply.says(rx!(NONE_SAID)) {
        "a kind the part has none of, not said as none found"
    } else if !reply.says(rx!(CLICK)) {
        "a kind the part has none of, and no click asked for"
    } else if applied.is_empty() && claims_set(reply) {
        "claims something was applied when nothing was (none found)"
    } else {
        ""
    })
}

/// Port of `check`: why a model-written reply may not be said, "" when it may.
pub fn check(reply: String, f: Value, last_reply: String) -> Result<String, String> {
    let _ = last_reply;
    let reply = Reply::new(&reply);
    let mut why = reply.general(MAX_CHARS)?;
    if why.is_empty() && is_filler(reply.text.clone())? {
        why = "filler or an empty promise ('noted', 'got it', 'in mind')";
    }
    if !why.is_empty() {
        return Ok(why.to_owned());
    }
    let mut allowed = numbers_in(&dumps(&f)?);
    let picked = each(&message(&f)?, "faces_picked")?.len();
    if picked > 0 {
        allowed.insert(picked.to_string());
    }
    let stray: Vec<String> = numbers_in(&reply.text)
        .difference(&allowed)
        .cloned()
        .collect();
    if !stray.is_empty() {
        return Ok(no_such_number(stray));
    }
    let left_out = asks_check(&reply, &f)?;
    if !left_out.is_empty() {
        return Ok(left_out);
    }
    let applied = each(&f, "applied")?;
    why = if applied.is_empty() {
        ""
    } else {
        applied_check(&reply, &f, &applied)?
    };
    if why.is_empty() {
        why = other_checks(&reply, &f, &applied)?;
    }
    Ok(why.to_owned())
}

/// Port of `check_answer`: why a model-written answer to a question may not be said, "" when it may.
pub fn check_answer(reply: String, f: Value) -> Result<String, String> {
    let reply = Reply::new(&reply);
    let why = reply.general(MAX_ANSWER_CHARS)?;
    if !why.is_empty() {
        return Ok(why.to_owned());
    }
    let held = Reply::new(&dumps(&f)?);
    let numbers = numbers_in(&held.text);
    let stray: Vec<String> = numbers_in(&reply.text)
        .difference(&numbers)
        .cloned()
        .collect();
    if !stray.is_empty() {
        return Ok(no_such_number(stray));
    }
    // "a million", "a few thousand"
    let big = |r: &Reply| -> BTreeSet<String> {
        let chars: Vec<char> = r.text.chars().collect();
        let word = |(from, to): (usize, usize)| {
            let word: String = chars[from..to].iter().collect();
            casefold(&word).trim_end_matches('s').to_owned()
        };
        rx!(BIG_WORDS)
            .spans(&r.folded)
            .into_iter()
            .map(word)
            .collect()
    };
    let mut words: Vec<String> = big(&reply).difference(&big(&held)).cloned().collect();
    let small = COUNT_WORDS.iter().zip(2..).filter(|(w, n)| {
        holds_word(&reply.low, w) && !numbers.contains(&n.to_string()) && !holds_word(&held.low, w)
    });
    let mut small: Vec<String> = small.map(|(w, _)| (*w).to_owned()).collect();
    small.sort();
    words.append(&mut small);
    if !words.is_empty() {
        return Ok(no_such_number(words));
    }
    if !has(&f, "your_requirements")? && reply.says(rx!(SET_NOW)) {
        return Ok("claims something is set when nothing is".to_owned());
    }
    Ok(String::new())
}

#[cfg(test)]
mod tests {
    use super::*;

    fn said(reply: &str, f: &Value) -> String {
        check(reply.into(), f.clone(), String::new()).unwrap()
    }

    #[test]
    fn a_place_a_number_and_a_guess_must_be_said() {
        let mut f = json!({ "applied": [{ "what": "2 mm elements", "where": "the hole (22 mm across)", "place": "picked" }] });
        assert_eq!(said("I've set 2 mm elements at that hole.", &f), "");
        assert_eq!(said("I've set 2 mm elements.", &f), "no place named");
        assert_eq!(
            said("I've set 3 mm at the hole.", &f),
            "a number not in the facts (3)"
        );
        f["applied"][0]["place"] = json!("YOUR guess from their words");
        assert_eq!(
            said("I've set 2 mm elements at that hole.", &f),
            "a guessed place not said as a guess"
        );
        assert_eq!(said("I took that as the hole: 2 mm there.", &f), "");
    }

    #[test]
    fn nothing_applied_is_never_claimed() {
        let f = json!({ "kept_for_the_run": true });
        assert_eq!(
            said("I've kept it; the result will say if it was applied.", &f),
            ""
        );
        let why = "claims something was applied when nothing was (kept for the run)";
        assert_eq!(said("I've kept it and it is set.", &f), why);
        let answer = check_answer(
            "About six million.".into(),
            json!({ "plan": "about 5 million" }),
        );
        assert_eq!(answer.as_deref(), Ok("a number not in the facts (six)"));
    }
}
