//! The Rust port of `src/meshpipeline/agents/intake/agent_runs.py`: the turn's own system blocks - the confirmation
//! turn's, and the one of a turn after a run has ended, with what that run was approved with.

#![forbid(unsafe_code)]

use agent_tools_rs::port::submit_fields;
use chat_facts_rs::port::size_fact;
use reply_rules_rs::port::dumps;
use serde_json::{Value, json};
use turn_rs::port::dicts::{dict_value, items_of, py_dict, py_type};
use turn_rs::port::{at, equal, items, lone, py_str};
use vocabulary_rs::port::truthy;

/// `SESSION_COLUMN_OF`: where each submit_requirements argument lives on the session.
const SESSION_COLUMN_OF: [(&str, &str); 10] = [
    ("domain", "domain"),
    ("request_txt", "request_txt"),
    ("review_brief_txt", "review_brief_txt"),
    ("patches", "intake_patches"),
    ("dimensionality", "dimensionality"),
    ("purpose", "purpose"),
    ("input_kind", "input_kind"),
    ("mesh_engine", "engine"),
    ("engine_params", "engine_params"),
    ("mesh_fidelity", "requested_mesh_fidelity"),
];

const CONFIRMATION_HEAD: &str = concat!(
    "\n\n## CONFIRMATION TURN - the requirements below are ALREADY SUBMITTED\n",
    "You asked the user whether to proceed. Their latest message is the answer.\n\n",
);
const CONFIRMATION_RULES: &str = concat!(
    "THIS TURN STARTS NOTHING, and no message does: only the Proceed button on the card\n",
    "starts the run. A go typed in words is answered with one line: press Proceed on the card.\n",
    "Decide from the WHOLE conversation:\n",
    "- They ASK a question about the summary or their own solver set-up (how big, which\n",
    "  element type, which parts to bond, what units) → answer it from the summary and the\n",
    "  FACTS section, and submit NOTHING: the card they are looking at still stands, and\n",
    "  its Proceed starts the run. Never ask them to confirm it again.\n",
    "- They changed anything (a number, the engine, a patch, the domain size, the\n",
    "  dimensionality) → apply it, re-run preview_selected_admission on the FULL updated\n",
    "  payload, and call submit_requirements again. The application will show them a new\n",
    "  summary with what changed; you do not write it.\n",
    "- They changed the ENGINE → that is a new selection: call propose_engine_selection.\n",
    "- They refuse or hesitate → answer them.\n",
    "- It reads to you like pure agreement with no change → the application could not be\n",
    "  certain it was consent. Do not argue and do not announce progress: re-run\n",
    "  preview_selected_admission on the UNCHANGED payload and call submit_requirements\n",
    "  again, so the user gets a fresh summary to approve.\n",
    "- You are unsure what they meant → ask. Never guess.\n",
    "You cannot start the mesh yourself and must never claim it has started or will\n",
    "start.\n",
    "Do NOT re-ask for information already settled above.",
);
const FROM_RECORD: &str = concat!(
    "That run was approved with these submit_requirements arguments - the approval record\n",
    "itself, every argument it ran with except the single-use preview_token. An argument\n",
    "that is absent was not given, and stays absent for the same again:\n",
);
const NO_RECORD: &str = concat!(
    "No approval record survives for that run, so these are the conversation's last\n",
    "recorded requirements, and they are INCOMPLETE - not on record: ",
);
const NO_RECORD_TAIL: &str = concat!(
    "Establish each missing value that applies from the conversation before submitting;\n",
    "never invent one:\n",
);
const LAST_RUN_HEAD: &str =
    "\n\n## THE LAST RUN - it has ENDED; answer questions about it from this\n";
const DELIVERED: &str =
    " Its mesh WAS GENERATED and delivered: never say it has not been generated yet.";
const QUESTION_RULES: &str = concat!(
    "A QUESTION about that run (how it turned out, whether anything needs attention before the\n",
    "solver, its size, its files, its quality figures) is ANSWERED from the lines above, in\n",
    "plain words, naming each figure past its limit - and nothing else happens: no question, no\n",
    "new summary, no submit_requirements. Only when the user asks for another run does the part\n",
    "below apply.\n\n",
    "## ANOTHER RUN ON THE SAME GEOMETRY\n",
);
const ANOTHER_RUN_RULES: &str = concat!(
    "The uploaded geometry and its confirmed unit are unchanged; never ask about them again.\n",
    "NOTHING above is recorded for the new run - it is your proposal, and the user's latest\n",
    "message says what they want. Decide from it:\n",
    "- The same again ('run it again', 'same as last time', a bare yes) → re-run\n",
    "  preview_selected_admission on the payload above and call submit_requirements with\n",
    "  EVERY argument above exactly as it is, plus the new preview_token. The application\n",
    "  shows the summary and takes a fresh approval; you do not write the summary.\n",
    "- A change (a number, a patch, the fluid, the domain size, the mesh detail) → apply it\n",
    "  to the arguments above and keep every other one as it is (request_txt and\n",
    "  review_brief_txt must both state the change, worded identically), re-run\n",
    "  preview_selected_admission on the FULL updated payload, and call submit_requirements.\n",
    "- A different ENGINE → that is a new selection: call propose_engine_selection.\n",
    "- The verdict above ends with an OFFER ('Reply \"use ...\"') and the user takes it → the\n",
    "  offer IS the change and nothing else moves: an offered engine is a new selection of\n",
    "  that engine (propose_engine_selection, quoting their words); an offered setting\n",
    "  (fewer layers) is a change like any other. Never re-ask what the offer settled.\n",
    "- The verdict above blames the request itself → say in one line what it needs, propose\n",
    "  the specific change that addresses it, and ask whether to go with that.\n",
    "- You cannot tell what they want → ask ONE question whose proposal is the same settings\n",
    "  again.\n",
    "If a tool answers that the engine selection is no longer confirmed, call\n",
    "propose_engine_selection again: the application selects it, and nobody is asked.\n",
    "You cannot start the mesh yourself and must never claim it has started or will start.\n",
    "Do NOT re-ask for information already settled above.",
);

/// A dict's items, in order, with keys of any kind.
type Pairs = Vec<(Value, Value)>;
type R<T> = Result<T, String>;

// ------------------------------------------------------------------------------------------------
// lone surrogates: U+D800+k travels inside the port as U+10F800+k, since a Rust str cannot hold one

const LONE: u32 = 0x10F800;
const SURROGATE: u32 = 0xD800;
const REFUSED: &str = "ValueError: a str holding U+10F800..U+10FFFF is not read by this port";

/// Every str of a value, dict keys too, through `f` (a dict whose keys stop being strs crosses as `$dict`).
fn walk(v: Value, f: &dyn Fn(Value) -> R<Value>) -> R<Value> {
    if v.is_string() || lone(&v).is_some() {
        return f(v);
    }
    if let Some(pairs) = items_of(&v) {
        let pairs = pairs
            .into_iter()
            .map(|(k, x)| Ok((walk(k, f)?, walk(x, f)?)));
        return Ok(dict_value(pairs.collect::<R<_>>()?));
    }
    Ok(match v {
        Value::Array(a) => Value::Array(a.into_iter().map(|x| walk(x, f)).collect::<R<_>>()?),
        Value::Object(m) => Value::Object(
            m.into_iter()
                .map(|(k, x)| Ok((k, walk(x, f)?)))
                .collect::<R<_>>()?,
        ),
        other => other,
    })
}

/// A value from the bindings with each lone surrogate carried; a str holding the carried range itself is refused.
fn unlone(v: Value) -> R<Value> {
    let refused = |t: &str| t.chars().any(|c| u32::from(c) >= LONE);
    walk(v, &|s| match lone(&s) {
        Some(points) => Ok(json!(
            points.into_iter().filter_map(carry).collect::<String>()
        )),
        None if s.as_str().is_some_and(refused) => Err(REFUSED.into()),
        None => Ok(s),
    })
}

/// A value for the bindings: each carried lone surrogate back as Python's own (`$codepoints`).
fn relone(v: Value) -> Value {
    let back = |s: Value| {
        let text = s.as_str().unwrap_or_default();
        Ok(match text.chars().any(|c| u32::from(c) >= LONE) {
            true => json!({ "$codepoints": text.chars().map(point).collect::<Vec<_>>() }),
            false => s,
        })
    };
    walk(v.clone(), &back).unwrap_or(v)
}

/// A character's code point as Python's str holds it.
fn point(c: char) -> u32 {
    let n = u32::from(c);
    if n >= LONE { n - LONE + SURROGATE } else { n }
}

/// A code point as the port carries it.
fn carry(p: u32) -> Option<char> {
    char::from_u32(p + u32::from((SURROGATE..0xE000).contains(&p)) * (LONE - SURROGATE))
}

/// `str(v)`: in a repr, a carried lone surrogate written as Python writes it (`\ud83d`).
fn text(v: &Value) -> R<String> {
    let s = py_str(v)?;
    if v.is_string() {
        return Ok(s);
    }
    let fix = |piece: &str| {
        let mut parts = piece.split("\\U");
        let mut out = parts.next().unwrap_or_default().to_owned();
        for part in parts {
            let p = part.get(..8).and_then(|h| u32::from_str_radix(h, 16).ok());
            match p.filter(|p| *p >= LONE) {
                Some(p) => out += &format!("\\u{:04x}{}", p - LONE + SURROGATE, &part[8..]),
                None => out += &format!("\\U{part}"),
            }
        }
        out
    };
    Ok(s.split("\\\\").map(fix).collect::<Vec<_>>().join("\\\\"))
}

/// Python's `str.isspace`.
fn space(c: char) -> bool {
    c.is_whitespace() || ('\u{1c}'..='\u{1f}').contains(&c)
}

/// `str(v or "").strip()`.
fn stripped(v: &Value) -> Result<String, String> {
    Ok(or_text(v, "")?.trim_matches(space).to_owned())
}

/// `str(v or alt)`.
fn or_text(v: &Value, alt: &str) -> Result<String, String> {
    if truthy(v) {
        text(v)
    } else {
        Ok(alt.to_owned())
    }
}

/// `v or {}`.
fn or_dict(v: Value) -> Value {
    if truthy(&v) { v } else { json!({}) }
}

/// `s.splitlines()`.
fn splitlines(s: &str) -> Vec<&str> {
    let breaks = |c: char| {
        matches!(
            c,
            '\n' | '\r'
                | '\u{b}'
                | '\u{c}'
                | '\u{1c}'
                | '\u{1d}'
                | '\u{1e}'
                | '\u{85}'
                | '\u{2028}'
                | '\u{2029}'
        )
    };
    let mut out = Vec::new();
    let mut rest = s;
    while let Some(at) = rest.find(breaks) {
        out.push(&rest[..at]);
        let end = if rest[at..].starts_with("\r\n") {
            at + 2
        } else {
            at + rest[at..].chars().next().map_or(1, char::len_utf8)
        };
        rest = &rest[end..];
    }
    if !rest.is_empty() {
        out.push(rest);
    }
    out
}

/// `json.dumps(v)`: printable ASCII only, every other character as its `\uXXXX` escape.
fn ascii_dumps(v: &Value) -> Result<String, String> {
    let mut out = String::new();
    for c in dumps(v)?.chars() {
        if (' '..='~').contains(&c) {
            out.push(c);
            continue;
        }
        let mut units = [0u16; 2];
        let units = match u16::try_from(point(c)) {
            Ok(lone) if u32::from(c) >= LONE => vec![lone],
            _ => c.encode_utf16(&mut units).to_vec(),
        };
        for u in units {
            out.push_str(&format!("\\u{u:04x}"));
        }
    }
    Ok(out)
}

/// A dict key as `json.dumps` writes it.
fn key_text(k: &Value) -> Result<String, String> {
    match py_type(k) {
        "str" => dumps(k),
        "NoneType" | "bool" | "int" | "float" => Ok(format!("\"{}\"", dumps(k)?)),
        kind => Err(format!(
            "TypeError: keys must be str, int, float, bool or None, not {kind}"
        )),
    }
}

/// `str(v)` for what JSON cannot hold: a set as Python writes one, anything else as `str`.
fn default_str(v: &Value) -> Result<String, String> {
    match v.as_object().and_then(vocabulary_rs::port::marker) {
        Some(("$set", Value::Array(held))) if held.is_empty() => Ok("set()".to_owned()),
        Some(("$set", Value::Array(held))) => {
            let list = text(&Value::Array(held.clone()))?;
            Ok(format!("{{{}}}", &list[1..list.len() - 1]))
        }
        _ => text(v),
    }
}

/// `json.dumps(v, indent=2, ensure_ascii=False, default=str)` at a nesting level.
fn pretty(v: &Value, level: usize) -> Result<String, String> {
    let inner = "  ".repeat(level + 1);
    let close = "  ".repeat(level);
    if let Some(pairs) = items_of(v) {
        if pairs.is_empty() {
            return Ok("{}".to_owned());
        }
        let mut lines = Vec::new();
        for (k, x) in &pairs {
            lines.push(format!(
                "{inner}{}: {}",
                key_text(k)?,
                pretty(x, level + 1)?
            ));
        }
        return Ok(format!("{{\n{}\n{close}}}", lines.join(",\n")));
    }
    match py_type(v) {
        "list" | "tuple" => {
            let all = items(v)?;
            if all.is_empty() {
                return Ok("[]".to_owned());
            }
            let mut lines = Vec::new();
            for x in &all {
                lines.push(format!("{inner}{}", pretty(x, level + 1)?));
            }
            Ok(format!("[\n{}\n{close}]", lines.join(",\n")))
        }
        "NoneType" | "bool" | "int" | "float" | "str" => dumps(v),
        _ => dumps(&json!(default_str(v)?)),
    }
}

/// Port of `confirmation_block`: the confirmation turn's block.
pub fn confirmation_block(state: Value) -> Result<Value, String> {
    let state = unlone(state)?;
    let mut patches = Vec::new();
    for p in items(&at(&state, "intake_patches")?)? {
        patches.push(format!(
            "{}({})",
            text(&at(&p, "name")?)?,
            text(&at(&p, "type")?)?
        ));
    }
    let patches = match patches.join(", ") {
        joined if joined.is_empty() => "(none)".to_owned(),
        joined => joined,
    };
    let unset = |key: &str| -> Result<String, String> { or_text(&at(&state, key)?, "(unset)") };
    let engine = unset("engine")?;
    let params = ascii_dumps(&or_dict(at(&state, "engine_params")?))?;
    let purpose = unset("purpose")?;
    let input_kind = unset("input_kind")?;
    let dimensionality = unset("dimensionality")?;
    let request = unset("request_txt")?;
    Ok(format!(
        "{CONFIRMATION_HEAD}  engine:         {engine}\n  engine_params:  {params}\n  purpose:        {purpose}\n  \
         input_kind:     {input_kind}\n  dimensionality: {dimensionality}\n  patches:        {patches}\n  \
         request_txt:    {request}\n\n{CONFIRMATION_RULES}"
    ))
    .map(|out: String| relone(json!(out)))
}

/// `approved_last_time` as its two values.
fn last_time(state: &Value) -> Result<(Pairs, bool), String> {
    let fields = items(&submit_fields()?)?;
    let approval = or_dict(at(&or_dict(at(state, "intake_gate")?), "approval")?);
    if truthy(&at(&approval, "job_id")?) && truthy(&at(&approval, "payload")?) {
        let payload = py_dict(&Some(or_dict(at(&approval, "payload")?)))?;
        let mut kept = Pairs::new();
        for k in fields {
            if let Some((_, x)) = payload.iter().find(|(p, _)| *p == k) {
                kept.push((k, x.clone()));
            }
        }
        return Ok((kept, true));
    }
    let empty = [json!(null), json!(""), json!([]), json!({})];
    let mut recorded = Pairs::new();
    for (arg, column) in SESSION_COLUMN_OF {
        let value = at(state, column)?;
        if !empty.iter().any(|e| equal(&value, e)) {
            recorded.push((json!(arg), value));
        }
    }
    Ok((recorded, false))
}

/// Port of `approved_last_time`: what the previous run was approved with, and whether that is the approval record.
pub fn approved_last_time(state: Value) -> Result<Value, String> {
    let (last, from_record) = last_time(&unlone(state)?)?;
    Ok(relone(json!({ "$tuple": [dict_value(last), from_record] })))
}

/// Port of `previous_run_block`: the block of a turn after the conversation's run has ended.
pub fn previous_run_block(state: Value) -> Result<Value, String> {
    let state = unlone(state)?;
    let prev = or_dict(at(&state, "previous_run")?);
    let (last, from_record) = last_time(&state)?;
    let ended = stripped(&at(&prev, "status")?)?;
    let outcome = stripped(&at(&prev, "outcome")?)?;
    let outcome_lines = if outcome.is_empty() {
        "  (no verdict text is on record for it)".to_owned()
    } else {
        let kept = splitlines(&outcome).into_iter();
        let kept = kept.filter(|ln| !ln.trim_matches(space).is_empty());
        kept.map(|ln| format!("  {ln}"))
            .collect::<Vec<_>>()
            .join("\n")
    };
    let provenance = if from_record {
        FROM_RECORD.to_owned()
    } else {
        let mut missing = Vec::new();
        for k in items(&submit_fields()?)? {
            if !last.iter().any(|(l, _)| *l == k) {
                missing.push(text(&k)?);
            }
        }
        let missing = match missing.join(", ") {
            joined if joined.is_empty() => "(nothing)".to_owned(),
            joined => joined,
        };
        format!("{NO_RECORD}{missing}.\n{NO_RECORD_TAIL}")
    };
    let delivered = ended == "succeeded";
    let job = or_text(&at(&prev, "job_id")?, "unknown")?;
    let ended_as = if ended.is_empty() {
        "the record of it is gone"
    } else {
        &ended
    };
    let mut out = format!(
        "{LAST_RUN_HEAD}This conversation already approved a run (job {job}), and it ended: {ended_as}."
    );
    if delivered {
        out += DELIVERED;
    }
    if truthy(&at(&prev, "engine")?) {
        out += &format!(" Engine that built it: {}.", text(&at(&prev, "engine")?)?);
    }
    let size = if delivered {
        size_fact(state.clone())?
    } else {
        String::new()
    };
    out += format!(" {size}").trim_end_matches(space);
    let last = pretty(&dict_value(last), 0)?;
    Ok(format!(
        "{out}\nThe user was told:\n{outcome_lines}\n\n{QUESTION_RULES}{provenance}{last}\n\n{ANOTHER_RUN_RULES}"
    ))
    .map(|out: String| relone(json!(out)))
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn lines_split_as_python_splits_them() {
        assert_eq!(splitlines("a\r\nb\u{2028}c\n"), vec!["a", "b", "c"]);
        assert_eq!(splitlines("a\n\nb"), vec!["a", "", "b"]);
    }

    #[test]
    fn json_is_written_as_python_writes_it() {
        assert_eq!(
            ascii_dumps(&json!({"a": "é"})).unwrap(),
            "{\"a\": \"\\u00e9\"}"
        );
        assert_eq!(
            pretty(&json!({"a": [1, {}], "b": []}), 0).unwrap(),
            "{\n  \"a\": [\n    1,\n    {}\n  ],\n  \"b\": []\n}"
        );
    }

    #[test]
    fn a_run_without_its_record_names_what_is_missing() {
        let state = json!({"previous_run": {"status": "failed"}, "domain": "pipe flow"});
        let block = previous_run_block(state).unwrap();
        let block = block.as_str().unwrap_or_default();
        assert!(block.contains("not on record: request_txt, review_brief_txt"));
    }
}
