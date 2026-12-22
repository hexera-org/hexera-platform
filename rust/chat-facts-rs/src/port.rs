//! The Rust port of `src/meshpipeline/agents/intake/chat_facts.py`: the facts the application measured, as every chat
//! turn is given them, and the guard that holds a reply to them. The `Held` class stays Python (`held_data` is its data).

#![forbid(unsafe_code)]

use std::sync::OnceLock;
use turn_rs::port::{as_float, at, at_or, commas, int, py_int};

use engine_text_rs::port::{compile, found, sub, translate};
use fancy_regex::Regex;
use geometry_declaration_rs::port::{declared_unit, fea_declared};
use ground_plane_rs::port::iterate;
use measured_setup_rs::port::float;
use mesh_units_rs::port::export_units_words;
use num_bigint::BigInt;
use question_rs::port::is_question;
use said_kind_rs::port::{Words, fold};
use serde_json::{Value, json};
use user_notes_rs::port::chat_block_plain as chat_block;
use vocabulary_rs::port::{str_or_empty, truthy};

/// `_CLOSE`: how far a stated size may sit from the measured one and still be that size.
const CLOSE: f64 = 1.35;

/// `_CLAIM` (thousands are set apart by a comma or U+202F, never by a plain space): "10-30 million cells", "100,000 to 1,000,000 elements", "**200,000-800,000** quadratic tetrahedra".
const CLAIM: &str = concat!(
    r"(?P<a>\d+(?:[,\x{202F}]\d{3})*(?:\.\d+)?)(?P<am>(?:\s*(?:million|thousand|mil|[kKM])\b)?)",
    r"(?:\s*(?:–|—|-|to)\s*(?P<b>\d+(?:[,\x{202F}]\d{3})*(?:\.\d+)?)(?P<bm>(?:\s*(?:million|thousand|mil|[kKM])\b)?))?",
    r"(?:\*\*)?\s*(?:\(?[A-Za-z][A-Za-z\-]*\)?\s+){0,3}?(?:\*\*)?",
    r"(?:cells?|elements?|tetrahedra|tets?|hexahedra|hexes|polyhedra)\b"
);
const BARE_MAGNITUDE: &str = concat!(
    r"\b\d+(?:[,\x{202F}]\d{3})*(?:\.\d+)?\s*(?:million|thousand)\b|",
    r"\b\d+(?:[,\x{202F}]\d{3})*(?:\.\d+)?\s*[kM]\b(?!\s*/)"
);
const FILE_NOUN: &str = concat!(
    r"\b(?:files?|coordinates|mesh|deck|exports?|exported|delivered|solver files?|",
    r"\.inp|\.bdf|\.cdb|openfoam|case)\b"
);
const OTHER_UNIT: &str = concat!(
    r"\b(?:in|remains? in|stays? in|written in|kept in|use|uses|using)\s+(?:\*\*)?",
    r"(?:millimet(?:re|er)s?|mm|centimet(?:re|er)s?|cm|inch(?:es)?)\b(?:\*\*)?"
);
const METRES: &str = r"\bmet(?:re|er)s\b|\bin (?:\*\*)?m(?:\*\*)?\b";
const SENTENCE: &str = r#"(?<=[.!?])\s+(?=[A-Z*("'])"#;
const LIST_ITEM: &str = r"^\s*(?:[-*•]|\d+[.)])\s+";

/// A pattern of this module, as it is written, compiled once.
macro_rules! rx {
    ($pattern:ident) => {{
        static R: OnceLock<Regex> = OnceLock::new();
        R.get_or_init(|| compile(&translate($pattern, false)))
    }};
}

/// Whether a pattern is in folded text, re.IGNORECASE.
macro_rules! says {
    ($pattern:ident, $folded:expr) => {{
        static R: OnceLock<Words> = OnceLock::new();
        R.get_or_init(|| Words::new($pattern)).found($folded)
    }};
}

/// `int(v or 0)`.
fn int_or_0(v: &Value) -> Result<BigInt, String> {
    if truthy(v) {
        py_int(v)
    } else {
        Ok(BigInt::ZERO)
    }
}

fn space(c: char) -> bool {
    c.is_whitespace() || ('\u{1C}'..='\u{1F}').contains(&c)
}

fn blank(text: &str) -> bool {
    text.chars().all(space)
}

// ------------------------------------------------------------------------------------------------
// the facts

fn previous(state: &Value) -> Result<Value, String> {
    let prev = at(state, "previous_run")?;
    Ok(if truthy(&prev) { prev } else { json!({}) })
}

/// `list(state.get("messages") or [])`.
fn messages(state: &Value) -> Result<Option<Value>, String> {
    let all = at(state, "messages")?;
    Ok(Some(json!(if truthy(&all) {
        iterate(&all)?
    } else {
        Vec::new()
    })))
}

/// Port of `counted_as`: an FEA mesh is counted in elements, a flow mesh in cells.
pub fn counted_as(state: Value) -> Result<String, String> {
    let mut purpose = at(&previous(&state)?, "purpose")?;
    if !truthy(&purpose) {
        purpose = at(&state, "purpose")?;
    }
    let purpose = str_or_empty(&purpose)?;
    let fea = if purpose.is_empty() {
        fea_declared(messages(&state)?)?
    } else {
        purpose == "structural"
    };
    Ok(if fea { "elements" } else { "cells" }.to_owned())
}

/// `delivered_count`: the last run's delivered mesh size, None when no run delivered one.
fn delivered(state: &Value) -> Result<Option<BigInt>, String> {
    match int_or_0(&at_or(&previous(state)?, "cells")?) {
        Ok(n) => Ok(Some(n).filter(|n| *n > BigInt::ZERO)),
        Err(e) if e.starts_with("TypeError") || e.starts_with("ValueError") => Ok(None),
        Err(e) => Err(e),
    }
}

/// Port of `delivered_count`.
pub fn delivered_count(state: Value) -> Result<Option<Value>, String> {
    Ok(delivered(&state)?.as_ref().map(int))
}

/// Port of `size_fact`.
pub fn size_fact(state: Value) -> Result<String, String> {
    let n = delivered(&state)?;
    let what = counted_as(state)?;
    Ok(match n {
        Some(n) => format!("The mesh the last run delivered has {} {what}.", commas(&n)),
        None => [
            "The mesh's size is not computed yet: the run works it out from your measured part when it starts, ",
            "and its estimate of how many ",
            &what,
            " then shows in the run box. It is not guessed beforehand.",
        ]
        .concat(),
    })
}

/// Port of `units_fact`.
pub fn units_fact(state: Value) -> Result<String, String> {
    let unit = declared_unit(messages(&state)?)?;
    export_units_words((!unit.is_empty()).then(|| json!(unit)), None)
}

/// Port of `facts_block`: the section every chat turn's instructions end with.
pub fn facts_block(state: Value) -> Result<String, String> {
    let mut out = [
        "\n\n## FACTS THE APPLICATION HOLDS - answer from these, never from general knowledge\n- MESH SIZE: ",
        &size_fact(state.clone())?,
        "\n- FILE UNITS: ",
        &units_fact(state.clone())?,
        "\nNever state a cell or element count, or a range of them, that is not the one above - not as ",
        "an estimate, a typical figure or an example. Asked how big the mesh will be before a run, say ",
        "the size line above. Asked what unit the files are in, say the units line above.",
    ]
    .concat();
    let notes = at(&state, "user_notes")?;
    let notes = if truthy(&notes) { notes } else { json!([]) };
    let notes = chat_block(notes, "chat".to_owned(), None)?;
    if !notes.is_empty() {
        out = format!("{out}\n{notes}");
    }
    Ok(out)
}

/// Port of `asks_about_last_run`: the user only asks about the run that ended.
pub fn asks_about_last_run(state: Value, latest_user_msg: String) -> Result<bool, String> {
    Ok(truthy(&at(&state, "previous_run")?) && is_question(latest_user_msg, String::new())?)
}

// ------------------------------------------------------------------------------------------------
// the guards

/// `_value`: a number as typed, with its magnitude.
fn value(num: &str, mult: &str) -> f64 {
    let factor = match mult.trim_matches(space) {
        "k" | "K" | "thousand" => 1e3,
        "M" | "million" | "mil" => 1e6,
        _ => 1.0,
    };
    float(&json!(num.replace([',', '\u{202F}'], ""))).unwrap_or(f64::NAN) * factor
}

/// `_claims`: every count claim in a text, as (low, high).
fn claims(text: &str) -> Vec<(f64, f64)> {
    let mut out = Vec::new();
    for m in rx!(CLAIM).captures_iter(text).filter_map(Result::ok) {
        let of = |name: &str| m.name(name).map_or("", |g| g.as_str());
        let (mut am, b, bm) = (of("am"), of("b"), of("bm"));
        if !b.is_empty() && blank(am) {
            am = bm;
        }
        let low = value(of("a"), am);
        let high = if b.is_empty() { low } else { value(b, bm) };
        if low.max(high) >= 1000.0 || !blank(am) || !blank(bm) {
            out.push((low.min(high), low.max(high)));
        }
    }
    out
}

/// Whether some claim is not the measured size.
fn unbacked(claims: &[(f64, f64)], known: Option<&BigInt>) -> Result<bool, String> {
    let Some(known) = known.filter(|_| !claims.is_empty()) else {
        return Ok(!claims.is_empty());
    };
    let known = as_float(known)?;
    Ok(claims
        .iter()
        .any(|(low, high)| !(known / CLOSE <= *low && *high <= known * CLOSE)))
}

/// `_wrong_unit`: a sentence that says the delivered files are in a unit other than metres.
fn wrong_unit(sentence: &str) -> bool {
    let folded = fold(sentence);
    says!(FILE_NOUN, &folded) && says!(OTHER_UNIT, &folded) && !says!(METRES, &folded)
}

/// Port of `held_data`: the reply without what the facts do not back, each fact said once in its place.
pub fn held_data(reply: String, state: Value) -> Result<Value, String> {
    if blank(&reply) {
        return Ok(json!({ "text": reply, "dropped": [] }));
    }
    let known = delivered(&state)?;
    let any_claim = unbacked(&claims(&reply), known.as_ref())?;
    let is_item = |line: &str| found(rx!(LIST_ITEM), line);
    let (mut dropped, mut kept) = (Vec::new(), Vec::new());
    let (mut size_dropped, mut unit_dropped) = (false, false);
    for line in reply.split('\n') {
        let parts: Vec<&str> = if is_item(line) || blank(line) {
            vec![line]
        } else {
            rx!(SENTENCE).split(line).filter_map(Result::ok).collect()
        };
        let mut kept_parts: Vec<&str> = Vec::new();
        for part in parts {
            let claims = claims(part);
            let size = unbacked(&claims, known.as_ref())?
                || (any_claim && claims.is_empty() && found(rx!(BARE_MAGNITUDE), part));
            if size || wrong_unit(part) {
                dropped.push(part.trim_matches(space).to_owned());
                size_dropped = size_dropped || size;
                unit_dropped = unit_dropped || !size;
            } else {
                let first = kept_parts.is_empty();
                kept_parts.push(if first {
                    part.trim_end_matches(space)
                } else {
                    part.trim_matches(space)
                });
            }
        }
        if !kept_parts.is_empty() {
            kept.push(kept_parts.join(" "));
        }
    }
    if dropped.is_empty() {
        return Ok(json!({ "text": reply, "dropped": [] }));
    }
    // a lead-in left with nothing to lead into ("A reasonable rough estimate is:")
    let mut cleaned: Vec<&str> = Vec::new();
    for (i, line) in kept.iter().enumerate() {
        let next = kept[i + 1..].iter().find(|x| !blank(x));
        if line.trim_end_matches(space).ends_with(':') && !next.is_some_and(|x| is_item(x)) {
            dropped.push(line.trim_matches(space).to_owned());
        } else {
            cleaned.push(line);
        }
    }
    const GAPS: &str = r"\n{3,}";
    let body = cleaned.join("\n");
    let body = sub(rx!(GAPS), body.trim_matches(space), |_| "\n\n".to_owned());
    let mut said = Vec::new();
    if !body.is_empty() {
        said.push(body);
    }
    // (the original works both out, said or not)
    for (fact, dropped) in [
        (size_fact(state.clone())?, size_dropped),
        (units_fact(state)?, unit_dropped),
    ] {
        if dropped {
            said.push(fact);
        }
    }
    Ok(json!({ "text": said.join("\n\n"), "dropped": dropped }))
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn a_size_the_run_did_not_measure_is_replaced_by_the_one_it_did() {
        let state = json!({ "previous_run": { "purpose": "structural", "cells": 3_660_268 } });
        let held = |reply: &str| held_data(reply.into(), state.clone()).unwrap();
        assert_eq!(held("It has about 3.7M elements.")["dropped"], json!([]));
        let got = held("Expect 10-30 million elements. It is a solid mesh.");
        assert_eq!(got["dropped"], json!(["Expect 10-30 million elements."]));
        assert_eq!(
            got["text"],
            "It is a solid mesh.\n\nThe mesh the last run delivered has 3,660,268 elements."
        );
    }

    #[test]
    fn a_unit_the_files_are_not_in_is_taken_out() {
        let got = held_data("The files stay in millimetres.".into(), json!({})).unwrap();
        assert_eq!(got["dropped"], json!(["The files stay in millimetres."]));
        assert_eq!(
            delivered_count(json!({ "previous_run": { "cells": "x" } })),
            Ok(None)
        );
    }
}
