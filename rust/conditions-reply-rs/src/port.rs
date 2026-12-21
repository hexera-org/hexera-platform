//! The Rust port of `src/meshpipeline/agents/intake/conditions_reply.py`: the flow conditions a user typed, said back
//! from the plan's own sentence - when, the facts, the code's sentence, the prompt the model gets and the guard on what
//! it writes. The model call stays Python.

#![forbid(unsafe_code)]

use std::collections::BTreeSet;
use std::sync::OnceLock;

use engine_text_rs::port::{compile, found, translate};
use fancy_regex::Regex;
use flow_conditions_rs::port::{FLUIDS, SPEED, WALL_RESOLVED, accepted, fluid_key, read};
use flow_rs::port as flow;
use ground_plane_rs::port::{iterate, type_name};
use measured_setup_rs::port::float;
use reply_rules_rs::port::{cites_a_rule, dumps, is_banned, numbers_in};
use said_kind_rs::port::{Words, fold, get};
use serde_json::{Value, json};
use unit_clarification_rs::port::{dict_value, lower, py_dict};
use vocabulary_rs::port::{str_or_empty, truthy};

const MAX_CHARS: usize = 400;
const TYPED: &str = "typed";
const CLICKED: &str = "clicked";
const EARLIER: &str = "from_earlier_words";
const WALL_FUNCTIONS: &str = "wall functions";
const AT_INLET: &str = " at the inlet";
const AT_20: &str = "20 °C";
const TEMP: &str = concat!(
    r"(-?\d+(?:[.,]\d+)?)\s*(°\s*[CFK]|º\s*[CFK]|[Dd]eg(?:rees?)?\b(?:\s*(?:[CF]\b|[Cc]elsius|",
    r"[Ff]ahrenheit))?|[Cc]elsius|[Ff]ahrenheit|C\b|F\b|K\b)"
);
const PARTS: &str = r";|,\s|\band\b|\bwith\b|\bbut\b|\bplus\b";
const NOT: &str = r"\bnot\b|n['’]t\b|\bonly\b|\binstead\b|\bignor\w*|\bleft out\b|\bunused\b";
const FUNCTIONS_SAID: &str = r"\bwall[- ]functions?\b";
const RESOLVED_SAID: &str = r"\bresolv\w*|\by\s*[+⁺]\s*(?:≈|~|=|of|about|around)?\s*1\b";
const PLAN_SAID: &str = r"\bproceed\b|\bhere['’]?s the plan\b|\bsay go\b";
const TASK: &str = concat!(
    "The engineer has just told you the flow conditions for their CFD mesh, and the plan card comes ",
    "right after your words (the app adds its own line about the plan: never mention the plan, Proceed ",
    "or what comes next). In ONE short sentence, say back the conditions taken - exactly the values in ",
    "`taken`: the fluid (with its temperature when it has one), the speed, the wall treatment - in their ",
    "natural short form ('air at 20 °C, 40 m/s, with wall functions'). Use those values as given, never ",
    "your own reading of their words. If how is 'from_earlier_words', they gave them earlier in the ",
    "chat: say these are taken from what they said. If from_their_words is empty, their words were taken ",
    "as an OK to the proposal: say so in a few words. For each item in not_taken add a short sentence ",
    "saying plainly that part isn't used, and why, in everyday words. If sizing is there, say in a few ",
    "words that the cells at the wall keep the mesher's own size, and why. Never ask a question.\n",
);
const EXAMPLES: &str = concat!(
    "Examples (the facts differ each time; never copy their numbers):\n",
    "They: 'Air at 20 °C, 40 m/s, wall functions is fine.' -> 'Using air at 20 °C, 40 m/s, with wall ",
    "functions.'\n",
    "They: 'water, 3 m/s, resolve the wall' (through a pipe) -> 'Water at 20 °C, 3 m/s at the inlet, ",
    "with a resolved wall (y⁺ ≈ 1).'\n",
    "They: 'air at 35 °C, 25 m/s' -> 'Air at 20 °C, 25 m/s, with wall functions. The mesh is sized for ",
    "air at 20 °C, so the 35 °C isn't used.'\n",
);

// ------------------------------------------------------------------------------------------------
// Python's values

fn space(c: char) -> bool {
    c.is_whitespace() || ('\u{1C}'..='\u{1F}').contains(&c)
}

/// `" ".join(text.split())`.
fn joined(text: &str) -> String {
    let words: Vec<&str> = text.split(space).filter(|w| !w.is_empty()).collect();
    words.join(" ")
}

/// `str(v)`.
fn py_str(v: &Value) -> Result<String, String> {
    if let Value::String(s) = v {
        return Ok(s.clone());
    }
    let list = str_or_empty(&json!([v]))?;
    Ok(list[1..list.len() - 1].to_owned())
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

/// `v[key]`.
fn index(v: &Value, key: &str) -> Result<Value, String> {
    if let Some(held) = get(v, key) {
        return held.cloned().ok_or_else(|| format!("KeyError: '{key}'"));
    }
    Err(match type_name(v) {
        "str" => "TypeError: string indices must be integers, not 'str'".to_owned(),
        kind @ ("list" | "tuple") => {
            format!("TypeError: {kind} indices must be integers or slices, not str")
        }
        kind => format!("TypeError: '{kind}' object is not subscriptable"),
    })
}

/// `str(v[key])`.
fn text_at(v: &Value, key: &str) -> Result<String, String> {
    py_str(&index(v, key)?)
}

/// `v or ()`, gone through.
fn each(v: Value) -> Result<Vec<Value>, String> {
    if truthy(&v) {
        iterate(&v)
    } else {
        Ok(Vec::new())
    }
}

/// `words in v`.
fn within(words: &str, v: &Value) -> Result<bool, String> {
    if let Value::String(s) = v {
        return Ok(s.contains(words));
    }
    let all = iterate(v).map_err(|_| {
        format!(
            "TypeError: argument of type '{}' is not iterable",
            type_name(v)
        )
    })?;
    Ok(all.iter().any(|x| x == words))
}

/// A pattern of this module or flow_conditions, re.IGNORECASE, compiled once.
macro_rules! rx {
    ($pattern:expr) => {{
        static R: OnceLock<Words> = OnceLock::new();
        R.get_or_init(|| Words::new($pattern))
    }};
}

/// The texts of the places where a pattern matches.
fn found_in(text: &str, places: Vec<(usize, usize)>) -> Vec<String> {
    let chars: Vec<char> = text.chars().collect();
    places
        .into_iter()
        .map(|(from, to)| chars[from..to].iter().collect())
        .collect()
}

/// `_PARTS.split(text)`.
fn parts(text: &str) -> Vec<String> {
    let mut places = Vec::new();
    let mut last = 0;
    for (from, to) in rx!(PARTS).spans(&fold(text)) {
        places.push((last, from));
        last = to;
    }
    places.push((last, text.chars().count()));
    found_in(text, places)
}

// ------------------------------------------------------------------------------------------------
// when, and from which words

fn given(messages: &Value, first_plan: bool) -> Result<(&'static str, Vec<String>), String> {
    let mut msgs = each(messages.clone())?;
    msgs.retain(|m| get(m, "").is_some());
    let by = |who: &str| -> Vec<usize> {
        let of = |m: &Value| get(m, "role").flatten().is_some_and(|r| r == who);
        (0..msgs.len()).filter(|i| of(&msgs[*i])).collect()
    };
    let users = by("user");
    let (Some(at), Some(latest)) = (users.last(), flow::user_texts(json!(msgs))?.pop()) else {
        return Ok(("", Vec::new()));
    };
    if latest == flow::CONDITIONS_CHOICES[1] {
        return Ok((CLICKED, vec![latest]));
    }
    let button = iterate(&flow::step_buttons()?)?
        .iter()
        .any(|b| *b == latest);
    let folded = fold(&latest);
    let nothing =
        button || rx!(flow::OK_WORDS).found(&folded) || flow::asks_something(json!(latest))?;
    let counts = !nothing && flow::condition_words(&msgs)?.contains(&latest);
    let mut asked = None;
    for i in by("assistant") {
        if flow::is_conditions_question(
            get(&msgs[i], "content")
                .flatten()
                .cloned()
                .unwrap_or_default(),
        )? {
            asked = Some(i);
        }
    }
    let answering = match asked {
        Some(q) => {
            let first = users.iter().find(|i| **i > q) == Some(at);
            let place = i64::try_from(q).unwrap_or(i64::MAX);
            first && !flow::asked_after_plan(json!(msgs), place)?
        }
        None => false,
    };
    if counts && (answering || flow::names_conditions(&folded)) {
        return Ok((TYPED, vec![latest]));
    }
    if asked.is_none() && first_plan {
        let mut said = flow::condition_words(&msgs)?;
        said.retain(|t| flow::names_conditions(&fold(t)));
        if !said.is_empty() {
            return Ok((EARLIER, said));
        }
    }
    Ok(("", Vec::new()))
}

/// Port of `how_given`: how this turn's latest message gave the conditions, and the words.
pub fn how_given(messages: Value, first_plan: bool) -> Result<Value, String> {
    let (how, words) = given(&messages, first_plan)?;
    Ok(json!({ "$tuple": [how, words] }))
}

// ------------------------------------------------------------------------------------------------
// the facts

/// `_celsius`.
fn celsius(value: &str, unit: &str) -> f64 {
    let v = float(&json!(value.replace(',', "."))).unwrap_or(f64::NAN);
    let u = lower(unit);
    if u.ends_with('f') || u.contains("fahrenheit") {
        (v - 32.0) * 5.0 / 9.0
    } else if u.ends_with('k') && !u.contains("deg") {
        v - 273.15
    } else {
        v
    }
}

/// `_not_taken`: the parts of the user's words the plan did not take.
fn not_taken(words: &[String], how: &str, fluid: &str, speed: &str) -> Vec<Value> {
    static TEMPERATURE: OnceLock<Regex> = OnceLock::new();
    let temperature = TEMPERATURE.get_or_init(|| compile(&translate(TEMP, false)));
    let mut out = Vec::new();
    let mut leave = |words: &str, why: String| out.push(json!({ "words": words, "why": why }));
    let sized_at_20 = fluid.contains(AT_20);
    let stored = lower(&joined(speed));
    for part in words.iter().flat_map(|t| parts(t)) {
        let part = part.trim_matches([' ', '.', '!']);
        let folded = fold(part);
        if !rx!(r"\d").found(&folded) {
            continue;
        }
        let mut accounted = false;
        for t in temperature.captures_iter(part).filter_map(Result::ok) {
            accounted = true;
            if !(sized_at_20 && (celsius(&t[1], &t[2]) - 20.0).abs() < 0.5) {
                let why = if sized_at_20 {
                    format!("the mesh is sized for {fluid}, so this temperature is not used")
                } else {
                    "the mesh does not use a temperature for this fluid".to_owned()
                };
                leave(&joined(&t[0]), why);
            }
        }
        for s in found_in(part, rx!(SPEED).spans(&folded)) {
            accounted = true;
            let said = joined(&s);
            if lower(&said) != stored {
                leave(&said, format!("another speed than the one taken ({speed})"));
            }
        }
        accounted =
            accounted || rx!(flow::RESOLVED).found(&folded) || rx!(flow::FUNCTIONS).found(&folded);
        if !accounted && how == TYPED {
            leave(part, "not read as a flow condition".to_owned());
        }
    }
    out
}

/// Port of `facts`: how the conditions came, the values the plan carries, the parts not taken, and the plain sentence.
pub fn facts(
    messages: Value,
    request_txt: String,
    patches: Option<Value>,
    first_plan: bool,
) -> Result<Option<Value>, String> {
    let (how, words) = given(&messages, first_plan)?;
    if how.is_empty() {
        return Ok(None);
    }
    let Some(got) = read(request_txt.clone(), patches)? else {
        return Ok(None);
    };
    let internal = flow::flow_kind_of(messages)? == "internal";
    let (fluid, speed) = (text_at(&got, "fluid_words")?, text_at(&got, "speed_words")?);
    let left = iterate(&accepted(request_txt)?)?;
    let theirs = [
        ("fluid", "the fluid"),
        ("speed", "its speed"),
        ("wall treatment", "the wall treatment"),
    ];
    let theirs = theirs
        .iter()
        .filter(|(_, key)| !left.iter().any(|l| l == key));
    let wall = if got["wall"] == "resolved" {
        WALL_RESOLVED
    } else {
        WALL_FUNCTIONS
    };
    let inlet = if internal { AT_INLET } else { "" };
    let mut out = json!({
        "how": how,
        "their_words": words,
        "taken": { "fluid": fluid, "speed": format!("{speed}{inlet}"), "wall": wall },
        "from_their_words": theirs.map(|(w, _)| *w).collect::<Vec<_>>(),
        "not_taken": not_taken(&words, how, &fluid, &speed),
        "sizing": str_or_empty(&at(&got, "why")?)?,
    });
    out["plain_version_that_is_exactly_right"] = json!(sentence(&out)?);
    Ok(Some(out))
}

/// `plain`: the code's own sentence.
fn sentence(f: &Value) -> Result<String, String> {
    let t = index(f, "taken")?;
    let values = format!(
        "{}, {}, with {}",
        text_at(&t, "fluid")?,
        text_at(&t, "speed")?,
        text_at(&t, "wall")?
    );
    let mut out = if index(f, "how")? == EARLIER {
        format!("From what you said: {values}.")
    } else if !truthy(&at(f, "from_their_words")?) && index(f, "how")? == TYPED {
        format!("Taken as an OK to {values}.")
    } else {
        format!("Using {values}.")
    };
    for n in each(at(f, "not_taken")?)? {
        let why = index(&n, "why")?;
        let no_text = || {
            format!(
                "AttributeError: '{}' object has no attribute 'startswith'",
                type_name(&why)
            )
        };
        let why = why.as_str().ok_or_else(no_text)?;
        let another = why.starts_with("another speed");
        let sized = !another && why.contains("temperature") && within(AT_20, &index(&t, "fluid")?)?;
        let words = text_at(&n, "words")?;
        out += &if another {
            format!(" The speed is {}, not {words}.", text_at(&t, "speed")?)
        } else if sized {
            let fluid = text_at(&t, "fluid")?;
            format!(" The mesh is sized for {fluid}, so the {words} you gave isn't used.")
        } else if why.contains("temperature") {
            format!(" The mesh doesn't use a temperature, so {words} isn't used.")
        } else {
            format!(" “{words}” isn't read as a flow condition, so it isn't used.")
        };
    }
    let sizing = at(f, "sizing")?;
    if truthy(&sizing) {
        out += &format!(
            " The cells at the wall keep the mesher's own size, because {}.",
            py_str(&sizing)?
        );
    }
    Ok(out)
}

/// Port of `plain`.
pub fn plain(f: Value) -> Result<String, String> {
    sentence(&f)
}

// ------------------------------------------------------------------------------------------------
// the model's sentence

/// Port of `compose_system`.
pub fn compose_system() -> Result<String, String> {
    let [voice, language] = [
        reply_rules_rs::port::block_voice()?,
        reply_rules_rs::port::block_language()?,
    ];
    Ok([&voice, TASK, EXAMPLES, &language].concat())
}

/// Port of `messages_for`.
pub fn messages_for(f: Value) -> Result<Vec<Value>, String> {
    if get(&f, "").is_none() && !truthy(&f) {
        iterate(&f)?;
    }
    let facts = dumps(&json!({ "facts": dict_value(py_dict(&Some(f))?) }))?;
    Ok(vec![
        json!({ "role": "system", "content": compose_system()? }),
        json!({ "role": "user", "content": format!("Write the sentence for this answer.\n{facts}") }),
    ])
}

/// `_squash`.
fn squash(text: &str) -> String {
    lower(&text.replace(space, ""))
}

/// `RR.numbers(v)` for any value.
fn numbers_of(v: &Value) -> Result<BTreeSet<String>, String> {
    Ok(numbers_in(&str_or_empty(v)?))
}

fn list(items: BTreeSet<String>) -> String {
    items.into_iter().collect::<Vec<_>>().join(", ")
}

/// Port of `check`: why a model-written sentence may not be said, "" when it may.
pub fn check(reply: String, f: Value) -> Result<String, String> {
    let text = joined(&reply);
    let folded = fold(&text);
    let wrong = if text.is_empty() {
        "empty"
    } else if text.chars().count() > MAX_CHARS {
        "too long"
    } else if text.contains('?') {
        "asks something"
    } else if cites_a_rule(text.clone())? {
        "a rule id"
    } else if is_banned(text.clone())? {
        "an exclamation, filler or emoji"
    } else if rx!(PLAN_SAID).found(&folded) {
        "says the plan line"
    } else {
        ""
    };
    if !wrong.is_empty() {
        return Ok(wrong.to_owned());
    }
    let t = index(&f, "taken")?;
    let [left, sizing] = [at(&f, "not_taken")?, at(&f, "sizing")?];
    let mut allowed = numbers_in(&dumps(
        &json!({ "taken": t, "not_taken": left, "sizing": sizing }),
    )?);
    allowed.extend(["30", "300", "1"].map(str::to_owned));
    let said = numbers_in(&text);
    let stray: BTreeSet<String> = said.difference(&allowed).cloned().collect();
    if !stray.is_empty() {
        return Ok(format!("a number not in the facts ({})", list(stray)));
    }
    let speed = text_at(&t, "speed")?;
    let speed = speed.strip_suffix(AT_INLET).unwrap_or(&speed);
    if !squash(&text).contains(&squash(speed)) {
        return Ok(format!("the speed taken ({speed}) not said"));
    }
    let fluid = index(&t, "fluid")?;
    let key = fluid_key(str_or_empty(&fluid)?)?;
    if !key.is_empty() && !names(&key, &text) {
        return Ok(format!("the fluid taken ({key}) not said"));
    }
    if !numbers_of(&fluid)?.is_subset(&said) {
        return Ok("the fluid's temperature not said".to_owned());
    }
    let others = rx!(FLUIDS)
        .groups(&folded)
        .into_iter()
        .filter_map(|g| g[1])
        .collect();
    let mut others: BTreeSet<String> = found_in(&text, others).iter().map(|m| lower(m)).collect();
    others.remove(&key);
    if !others.is_empty() {
        return Ok(format!("another fluid said ({})", list(others)));
    }
    let resolved = index(&t, "wall")? == WALL_RESOLVED;
    let says = [
        rx!(FUNCTIONS_SAID).found(&folded),
        rx!(RESOLVED_SAID).found(&folded),
    ];
    if says != [!resolved, resolved] {
        let wall = if resolved {
            "a resolved wall"
        } else {
            WALL_FUNCTIONS
        };
        return Ok(format!("the wall treatment taken ({wall}) not said"));
    }
    let not = rx!(NOT).found(&folded);
    for n in each(left)? {
        let words = index(&n, "words")?;
        if !not || !numbers_of(&words)?.is_subset(&said) {
            return Ok(format!("a part not taken ({}) not said", py_str(&words)?));
        }
    }
    if truthy(&sizing) && !not && !rx!(r"\bown\b").found(&folded) {
        return Ok("the wall cells' own size not said".to_owned());
    }
    Ok(String::new())
}

/// Whether a text names the fluid as a word of its own, re.IGNORECASE: a dotless i and a long s are an i and an s there.
fn names(key: &str, text: &str) -> bool {
    if key.chars().all(|c| matches!(c, ' '..='~')) {
        let folded = fold(text);
        let letter = |c: Option<char>| c.is_some_and(|c| c.is_ascii_alphanumeric() || c == '_');
        // `\b`: a letter on one side of the place only
        let edge = |at: usize| {
            letter(folded[..at].chars().next_back()) != letter(folded[at..].chars().next())
        };
        return folded
            .match_indices(key)
            .any(|(at, _)| edge(at) && edge(at + key.len()));
    }
    let edge = translate(r"\b", true);
    let mut words = edge.clone();
    for c in key.chars() {
        match c {
            'ı' => words += &translate("i", true),
            'ſ' => words += &translate("s", true),
            c if r"\.+*?()|[]{}^$#&-~".contains(c) => words.extend(['\\', c]),
            c if c.is_ascii() => words += &translate(&c.to_string(), true),
            // a letter outside ASCII matches its other cases too: re.IGNORECASE reads a str by Unicode
            c => words += &format!("(?i:{c})"),
        }
    }
    found(&compile(&(words + &edge)), text)
}

#[cfg(test)]
mod tests {
    use super::*;

    fn taken(not_taken: Value, theirs: Value) -> Value {
        json!({
            "how": TYPED,
            "taken": { "fluid": "air at 20 °C", "speed": "40 m/s", "wall": WALL_FUNCTIONS },
            "from_their_words": theirs,
            "not_taken": not_taken,
        })
    }

    #[test]
    fn a_temperature_the_mesh_is_not_sized_for_is_said_as_not_used() {
        let left = not_taken(
            &["air at 35 °C, 25 m/s".to_owned()],
            TYPED,
            "air at 20 °C",
            "25 m/s",
        );
        assert_eq!(left.len(), 1);
        assert_eq!(left[0]["words"], "35 °C");
        assert!(
            not_taken(
                &["68 °F, 293.15 K".to_owned()],
                TYPED,
                "air at 20 °C",
                "25 m/s"
            )
            .is_empty()
        );
    }

    #[test]
    fn a_sentence_must_say_the_stored_values() {
        let f = taken(json!([]), json!(["speed"]));
        assert_eq!(
            plain(f.clone()).as_deref(),
            Ok("Using air at 20 °C, 40 m/s, with wall functions.")
        );
        assert_eq!(
            check(plain(f.clone()).unwrap(), f.clone()).as_deref(),
            Ok("")
        );
        let got = check("Air at 20 °C, 45 m/s, with wall functions.".into(), f).unwrap();
        assert_eq!(got, "a number not in the facts (45)");
        assert!(
            plain(taken(json!([]), json!([])))
                .unwrap()
                .starts_with("Taken as an OK")
        );
    }
}
