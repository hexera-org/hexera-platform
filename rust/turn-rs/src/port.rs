//! The Rust port of `src/meshpipeline/agents/intake/turn.py`: one intake turn's budget, its nudges and its
//! transcript. The dataclasses (`TurnBudget`, `TurnContext`, `TurnRecord`) and what takes them stay Python;
//! `assess_budget_data` is the budget as plain data.

#![forbid(unsafe_code)]

pub use display_names_rs::port::{capitalize, known_case, title_case, unknown_letter};
use ground_plane_rs::port::{iterate, type_name};
use measured_setup_rs::port::float;
use num_bigint::BigInt;
use num_traits::FromPrimitive;
use serde_json::{Map, Value, json};
use vocabulary_rs::port::marker;

const MAX_TURNS: usize = 12;
const BUDGET_NUDGE: &str = concat!(
    "This conversation is getting long. Do NOT invent, assume, or guess any value, and do ",
    "NOT call submit_requirements unless every required field is genuinely established from ",
    "what the user actually told you. If nothing required is still missing, submit now. ",
    "Otherwise, identify the SINGLE most important piece of information still missing and ",
    "ask the user exactly that one question - do not re-ask anything already answered. If ",
    "the user cannot provide something that is genuinely required, explain precisely what ",
    "is still needed and why. 'Required' means only the fields submit_requirements marks ",
    "required: if the user has said to proceed with standard defaults, a question about anything ",
    "else is answered by that instruction - record the assumption in request_txt and submit.",
);
const REPEAT_NUDGE: &str = concat!(
    "[SYSTEM] You have already asked the user this, and their reply was their one answer to it. ",
    "Do not ask it again in any wording. Take your own proposal for it - request_txt notes it as ",
    "assumed, not stated by the user; your reply just uses it and never calls it an assumption - ",
    "and move on: ask the next thing you genuinely need (with a proposed answer), or call ",
    "submit_requirements if nothing required is missing. The ENGINE is never taken this way: if ",
    "that was the question, call propose_engine_selection with the engine you would use.",
);
const DEFAULT_NUDGE: &str = concat!(
    "[SYSTEM] The user's latest message leaves the open question to you. Do not ask it again, and ",
    "do not tell them a value cannot be defaulted - every value can. Choose the sensible default ",
    "yourself: for a choice between named candidates, the first one you listed unless the ",
    "geometry says otherwise; for a number, the engine's own default or the value you already ",
    "proposed. Say which in ONE short plain line ('The left opening is the second inlet.'), ",
    "with no 'I' or 'we' - never call it an assumption in the reply - carry it into request_txt as ",
    "'assumed, not stated by the user', and continue with the next thing you genuinely need - or ",
    "call submit_requirements if nothing required is missing. The two standing exceptions hold: ",
    "the ENGINE is settled by the application, never defaulted by you (if the open question was the engine, ",
    "call propose_engine_selection with the one you would use), and the file's UNIT is asked, ",
    "never guessed.",
);
pub const ENGINE_SETTLED_NUDGE: &str = concat!(
    "[SYSTEM] The engine is already settled earlier in this conversation. ",
    "Do not mention it again: no restating it, no 'for the <engine> setup', no 'using <engine>', ",
    "no note that it is assumed. Rewrite your reply without any engine name and ask only the ",
    "next thing you need.",
);
pub const ENGINE_UNSETTLED_NUDGE: &str = concat!(
    "[SYSTEM] Do not write an engine into your reply: the user has not chosen one, and the engine ",
    "is never assumed or carried as 'unconfirmed'. If you know what the mesh is for, call ",
    "propose_engine_selection now with the engine you would use and a one-line `reason` - the ",
    "application selects the engine itself, asking nobody. Otherwise leave the engine out and ask ",
    "the next thing you need.",
);
const GARBLED_NUDGE: &str = concat!(
    "[SYSTEM] Your reply was not sent: part of it is not written for the user - a note to ",
    "yourself (like 'Need avoid unclear. say 8 prism layers') or a gap where a value belongs ",
    "(like 'about  layers', the number missing). Write the same reply again as finished ",
    "sentences for the user: every value you propose written out as a number, and nothing ",
    "addressed to yourself.",
);
const THERMAL_WORDS_NUDGE: &str = concat!(
    "[SYSTEM] Your reply was not sent: this is an electronics thermal model the user confirmed on ",
    "its panel, and the reply used words from another kind of job: inlet, outlet, sticker, sure, ",
    "triangle, far field or 'flows through'. Write it again in an ",
    "electronics-cooling engineer's words - parts, layers, power, room air, the air box, the ",
    "detail level - and ask nothing the file or the panel already settled.",
);
const FEA_INVENTED_NUDGE: &str = concat!(
    "[SYSTEM] Your reply was not sent: this is an FEA part, and the reply proposed a load, a ",
    "support or a material the user never stated. Version 1 names every face of the part, so the ",
    "user sets supports, loads and materials in their own solver. Write it again without them: ",
    "ask only what is still open (the analysis type, if it is), and record only what the user said.",
);
const FEA_SETTLED_NUDGE: &str = concat!(
    "[SYSTEM] Your reply was not sent: this is an FEA part, and the reply asked something the FEA ",
    "path has already settled - the engine (selected for the user), the element order (quadratic ",
    "10-node tetrahedra), near-wall layers (a solid mesh has none), a detail level (the plan's ",
    "rules size the mesh) or the file's unit (the user settles it on the part's stage, beside its ",
    "size). Write it again without asking any of them: ask only what is still open ",
    "(the analysis type, if it is), or go on to the approval.",
);
const NOTES_NUDGE: &str = concat!(
    "[SYSTEM] The user's latest message answers the application's one optional question about ",
    "anything specific for this simulation. The application keeps their words exactly as typed ",
    "and hands them to every step that builds or checks the mesh - do not restate or summarise ",
    "them back. If they named something that fits a field the submission declares (the mesh ",
    "detail, an engine parameter, a named boundary, far-field margins), set it there; record ",
    "solver settings (loads, supports, materials, outputs) in request_txt as they said them. If ",
    "a note asks for something the mesher does not do, say so in one plain line. Then re-run ",
    "preview_selected_admission and call submit_requirements now. Do not ask the question again, ",
    "and ask nothing else unless their answer changed something required.",
);
const SYNTHETIC_NUDGES: [&str; 10] = [
    BUDGET_NUDGE,
    REPEAT_NUDGE,
    DEFAULT_NUDGE,
    ENGINE_SETTLED_NUDGE,
    ENGINE_UNSETTLED_NUDGE,
    GARBLED_NUDGE,
    THERMAL_WORDS_NUDGE,
    FEA_INVENTED_NUDGE,
    FEA_SETTLED_NUDGE,
    NOTES_NUDGE,
];
const DEFERRAL_PHRASES: &str = "i do not know|i dont know|i don t know|dont know|don t know|no idea|you decide|\
    you choose|you pick|your call|up to you|whatever you think|whatever you suggest|use a default|use the default|\
    use defaults|sensible default|reasonable default|standard default|whatever is standard|whatever is typical|\
    whatever is usual|as you suggest|as you suggested|as you proposed|go with your|your suggestion|your proposal";
const ASKING_PHRASES: &str = "explain|you mean|mean by|what is|what are|what does|which is|which one is|how do|\
    how does|why";

// ------------------------------------------------------------------------------------------------
// Python's values as the bindings send them

/// `str(v or "")`.
fn text(v: &Value) -> Result<String, String> {
    vocabulary_rs::port::str_or_empty(v)
}

fn truthy(v: &Value) -> Result<bool, String> {
    Ok(vocabulary_rs::port::truthy(v))
}

/// `str(v)`, a falsy value included.
pub fn py_str(v: &Value) -> Result<String, String> {
    if truthy(v)? {
        return text(v);
    }
    Ok(match (v, v.as_object().and_then(marker).map(|(k, _)| k)) {
        (Value::Null, _) => "None",
        (Value::Bool(_), _) => "False",
        (Value::Number(n), _) if n.is_f64() => "0.0",
        (Value::Number(_), _) => "0",
        (Value::String(_), _) => "",
        (Value::Array(_), _) => "[]",
        (_, Some("$tuple")) => "()",
        (_, Some("$set")) => "set()",
        (_, Some("$bytes")) => "b''",
        (_, Some("$num")) => "-0.0",
        _ => "{}",
    }
    .to_owned())
}

/// A dict's str-keyed items, when the value is a dict (`{"$object": ...}` and `{"$dict": pairs}` included).
fn dict(v: &Value) -> Option<Map<String, Value>> {
    let m = v.as_object()?;
    match marker(m) {
        None => Some(m.clone()),
        Some(("$object", Value::Object(inner))) => Some(inner.clone()),
        Some(("$dict", Value::Array(pairs))) => Some(
            pairs
                .iter()
                .filter_map(|p| match p.as_array().map(Vec::as_slice) {
                    Some([Value::String(k), x]) => Some((k.clone(), x.clone())),
                    _ => None,
                })
                .collect(),
        ),
        _ => None,
    }
}

fn get<'a>(m: &'a Map<String, Value>, key: &str) -> &'a Value {
    m.get(key).unwrap_or(&Value::Null)
}

/// The dicts among the items `for m in value` visits.
fn dicts(v: &Value) -> Result<Vec<Map<String, Value>>, String> {
    Ok(measured_setup_rs::port::iterate(v)?
        .iter()
        .filter_map(dict)
        .collect())
}

fn tuple(items: Vec<String>) -> Value {
    json!({ "$tuple": items })
}

/// The `content` of each message from `role` that the application did not write.
fn texts_from(state_messages: &Value, role: &str) -> Result<Vec<String>, String> {
    let mut out = Vec::new();
    for m in dicts(state_messages)? {
        if !truthy(get(&m, "_synthetic"))? && get(&m, "role") == role {
            out.push(match m.get("content") {
                Some(c) => py_str(c)?,
                None => String::new(),
            });
        }
    }
    Ok(out)
}

// ------------------------------------------------------------------------------------------------

/// Port of `defers_to_default`: whether the message hands the open question back.
pub fn defers_to_default(text: Value) -> Result<bool, String> {
    let raw = self::text(&text)?;
    if raw.contains('?') {
        return Ok(false);
    }
    let t = format!(" {} ", consent_rs::port::folded_words(&raw).join(" "));
    let says = |phrases: &str| phrases.split('|').any(|p| t.contains(&format!(" {p} ")));
    Ok(!says(ASKING_PHRASES) && says(DEFERRAL_PHRASES))
}

/// Port of `latest_user_text`.
pub fn latest_user_text(state_messages: Value) -> Result<String, String> {
    Ok(texts_from(&state_messages, "user")?
        .pop()
        .unwrap_or_default())
}

/// Port of `user_texts`: every message the user wrote, oldest first.
pub fn user_texts(state_messages: Value) -> Result<Value, String> {
    Ok(tuple(texts_from(&state_messages, "user")?))
}

fn nudged(llm: &Value, state: &Value, note: &str) -> Result<Value, String> {
    let (mut llm, mut state) = (
        measured_setup_rs::port::iterate(llm)?,
        measured_setup_rs::port::iterate(state)?,
    );
    llm.push(json!({ "role": "user", "content": note }));
    state.push(json!({ "role": "user", "content": note, "_synthetic": true }));
    Ok(json!({ "$tuple": [llm, state] }))
}

/// Port of `apply_budget_nudge`.
pub fn apply_budget_nudge(llm_messages: Value, state_messages: Value) -> Result<Value, String> {
    nudged(&llm_messages, &state_messages, BUDGET_NUDGE)
}

/// Port of `apply_default_nudge`.
pub fn apply_default_nudge(llm_messages: Value, state_messages: Value) -> Result<Value, String> {
    nudged(&llm_messages, &state_messages, DEFAULT_NUDGE)
}

/// Port of `apply_notes_nudge`.
pub fn apply_notes_nudge(llm_messages: Value, state_messages: Value) -> Result<Value, String> {
    nudged(&llm_messages, &state_messages, NOTES_NUDGE)
}

/// Port of `prior_assistant_texts`: what the assistant has already said, the application's own lines included.
pub fn prior_assistant_texts(state_messages: Value) -> Result<Value, String> {
    Ok(tuple(texts_from(&state_messages, "assistant")?))
}

/// `_words_of`: a message's words as kept, each picture named, never its data.
fn words_of(content: &Value) -> Result<String, String> {
    let Value::Array(parts) = content else {
        return py_str(content);
    };
    let mut out = Vec::new();
    for p in parts.iter().filter_map(dict) {
        out.push(if get(&p, "type") == "text" {
            text(get(&p, "text"))?
        } else {
            "[picture]".into()
        });
    }
    Ok(out.join("\n"))
}

/// Port of `serialise_transcript`: the turn's messages as kept, nudges marked as the application's.
pub fn serialise_transcript(
    llm_messages: Value,
    assistant_text: String,
) -> Result<Vec<Value>, String> {
    let mut messages = measured_setup_rs::port::iterate(&llm_messages)?;
    if !assistant_text.is_empty() {
        messages.push(json!({ "role": "assistant", "content": assistant_text }));
    }
    let mut out = Vec::new();
    for m in messages.iter().filter_map(dict) {
        let role = get(&m, "role");
        if role == "system" {
            continue;
        }
        let content = words_of(m.get("content").unwrap_or(&json!("")))?;
        let mut entry = Map::new();
        entry.insert("role".into(), role.clone());
        entry.insert("content".into(), json!(content));
        for carried in ["tool_calls", "tool_call_id"] {
            if truthy(get(&m, carried))? {
                entry.insert(carried.into(), m[carried].clone());
            }
        }
        if truthy(get(&m, "_synthetic"))?
            || (role == "user" && SYNTHETIC_NUDGES.contains(&content.as_str()))
        {
            entry.insert("_synthetic".into(), json!(true));
        }
        out.push(Value::Object(entry));
    }
    Ok(out)
}

/// Port of `provider_failure_patch`.
pub fn provider_failure_patch(failure_marker: String, agent_run: Value) -> Result<Value, String> {
    Ok(json!({
        "api_failure": failure_marker,
        "_intake_agent_run_event": { "type": "agent_run", "payload": agent_run },
    }))
}

/// Port of `assess_budget_data`: the turn budget as its fields.
pub fn assess_budget_data(
    state_messages: Value,
    awaiting_confirmation: bool,
) -> Result<Value, String> {
    let turns = dicts(&state_messages)?
        .iter()
        .filter(|m| get(m, "role") == "assistant")
        .count();
    Ok(json!({
        "turn_count": turns,
        "exhausted": turns >= MAX_TURNS && !awaiting_confirmation,
        "turn_number": turns + 1,
    }))
}

/// The text Python's `int()` reads, as ASCII: any script's digits and spaces as the ASCII ones.
fn int_text(text: &str) -> String {
    let one = |c: char| match ground_plane_rs::port::digit(c) {
        _ if c < '\u{7F}' => c,
        Some(d) => char::from(b'0' + d),
        None if c.is_whitespace() => ' ',
        None => c,
    };
    text.chars().map(one).collect()
}

/// `int(text)` of an ASCII text: None for no int, Python's error for one past its digit limit.
fn int_of(text: &str) -> Result<Option<BigInt>, String> {
    let body = text.trim_matches([' ', '\t', '\n', '\r', '\u{b}', '\u{c}']);
    let digits = body.strip_prefix(['+', '-']).unwrap_or(body);
    let shaped = digits.starts_with(|c: char| c.is_ascii_digit())
        && digits.chars().all(|c| c.is_ascii_digit() || c == '_')
        && !digits.ends_with('_')
        && !digits.contains("__");
    let clean = digits.replace('_', "");
    if shaped && clean.len() > 4300 {
        return Err(format!(
            "ValueError: Exceeds the limit (4300 digits) for integer string conversion: value has {} digits; use \
             sys.set_int_max_str_digits() to increase the limit",
            clean.len()
        ));
    }
    let n: Option<BigInt> = clean.parse().ok().filter(|_| shaped);
    Ok(n.map(|n| if body.starts_with('-') { -n } else { n }))
}

/// `repr(b"...")`.
fn repr_bytes(bytes: &[u8]) -> String {
    let quote = if bytes.contains(&b'\'') && !bytes.contains(&b'"') {
        '"'
    } else {
        '\''
    };
    let one = |b: &u8| match *b {
        b'\t' => "\\t".to_owned(),
        b'\n' => "\\n".to_owned(),
        b'\r' => "\\r".to_owned(),
        b'\\' => "\\\\".to_owned(),
        b if char::from(b) == quote => format!("\\{quote}"),
        b' '..=b'~' => char::from(*b).to_string(),
        b => format!("\\x{b:02x}"),
    };
    format!(
        "b{quote}{}{quote}",
        bytes.iter().map(one).collect::<String>()
    )
}

/// The code points of a `str` holding half of a surrogate pair (`$utf16` / `$codepoints`), None of anything else.
pub fn lone(v: &Value) -> Option<Vec<u32>> {
    let (kind, held) = marker(v.as_object()?)?;
    let ints = held
        .as_array()?
        .iter()
        .map(|u| u.as_u64().and_then(|u| u32::try_from(u).ok()));
    let points: Vec<u32> = ints.collect::<Option<_>>()?;
    match kind {
        "$codepoints" => Some(points),
        "$utf16" => {
            let units = points.into_iter().filter_map(|u| u16::try_from(u).ok());
            let read = char::decode_utf16(units);
            Some(
                read.map(|r| r.map_or_else(|e| e.unpaired_surrogate().into(), u32::from))
                    .collect(),
            )
        }
        _ => None,
    }
}

/// `repr(s)` of a `str` given as code points: half a pair is escaped.
fn repr_points(points: &[u32]) -> String {
    let has = |c: char| points.contains(&u32::from(c));
    let quote = if has('\'') && !has('"') { '"' } else { '\'' };
    let one = |p: &u32| match char::from_u32(*p) {
        None => format!("\\u{p:04x}"),
        Some(c) if c == quote => format!("\\{c}"),
        Some(c @ ('\'' | '"')) => c.to_string(),
        Some(c) => {
            let shown =
                vocabulary_rs::port::str_or_empty(&json!([c.to_string()])).unwrap_or_default();
            shown
                .get(2..shown.len().saturating_sub(2))
                .unwrap_or_default()
                .to_owned()
        }
    };
    let body: String = points.iter().map(one).collect();
    format!("{quote}{body}{quote}")
}

/// `int(v)`: the value (unbounded), or Python's error with its class.
pub fn py_int(v: &Value) -> Result<BigInt, String> {
    let from_float = |f: f64| match BigInt::from_f64(f.trunc()) {
        Some(n) => Ok(n),
        None if f.is_nan() => Err("ValueError: cannot convert float NaN to integer".to_owned()),
        None => Err("OverflowError: cannot convert float infinity to integer".to_owned()),
    };
    let no_int = |repr: String| {
        let repr: String = repr.chars().take(200).collect();
        format!("ValueError: invalid literal for int() with base 10: {repr}")
    };
    if let Some(points) = lone(v) {
        return Err(no_int(repr_points(&points)));
    }
    match (type_name(v), v) {
        ("bool", _) => Ok(BigInt::from(u8::from(v == &Value::Bool(true)))),
        ("float", _) => from_float(float(v).unwrap_or(f64::NAN)),
        ("int", Value::Object(m)) => {
            let digits = marker(m).and_then(|(_, n)| n.as_str());
            digits
                .and_then(|n| n.parse().ok())
                .ok_or_else(|| no_int(String::new()))
        }
        ("int", _) => v.to_string().parse().map_err(|_| no_int(v.to_string())),
        (_, Value::String(s)) => match int_of(&int_text(s))? {
            Some(n) => Ok(n),
            None => Err(no_int(
                vocabulary_rs::port::str_or_empty(&json!([v]))
                    .map(|l| l[1..l.len() - 1].to_owned())?,
            )),
        },
        ("bytes", Value::Object(m)) => {
            let held = marker(m)
                .and_then(|(_, a)| a.as_array())
                .into_iter()
                .flatten();
            let bytes: Vec<u8> = held
                .filter_map(|b| u8::try_from(b.as_u64()?).ok())
                .collect();
            let text = std::str::from_utf8(&bytes).ok().filter(|t| t.is_ascii());
            text.map_or(Ok(None), int_of)?
                .ok_or_else(|| no_int(repr_bytes(&bytes)))
        }
        (kind, _) => Err(format!(
            "TypeError: int() argument must be a string, a bytes-like object or a real number, not '{kind}'"
        )),
    }
}

/// A whole number as its digits, whatever type of number holds it.
fn digits(v: &Value) -> Option<String> {
    match (type_name(v), v) {
        // (minus zero is zero)
        ("float" | "bool", _) => float(v)
            .filter(|x| x.fract() == 0.0)
            .map(|x| format!("{:.0}", x + 0.0)),
        (_, Value::Object(m)) => marker(m).and_then(|(_, n)| n.as_str().map(str::to_owned)),
        _ => Some(v.to_string()),
    }
}

/// A dict's items, those with keys that are no str too.
fn pairs(v: &Value) -> Option<Vec<(Value, &Value)>> {
    if let Some(m) = ground_plane_rs::port::dict(v) {
        return Some(m.iter().map(|(k, x)| (json!(k), x)).collect());
    }
    let held = v
        .as_object()
        .and_then(marker)
        .filter(|(k, _)| *k == "$dict")?
        .1;
    let all = held.as_array()?.iter().filter_map(Value::as_array);
    Some(
        all.filter(|p| p.len() == 2)
            .map(|p| (p[0].clone(), &p[1]))
            .collect(),
    )
}

/// `a == b` of two values: numbers exactly by value (a bool is one, NaN equals nothing), dicts whatever their order.
pub fn equal(a: &Value, b: &Value) -> bool {
    let number = |v: &Value| matches!(type_name(v), "int" | "float" | "bool");
    if number(a) && number(b) {
        return match (digits(a), digits(b)) {
            (None, None) => float(a).is_some_and(|x| float(b) == Some(x)),
            (x, y) => x == y,
        };
    }
    if let (Some(x), Some(y)) = (pairs(a), pairs(b)) {
        let same = |(k, v): &(Value, &Value)| y.iter().any(|(l, w)| equal(k, l) && equal(v, w));
        return x.len() == y.len() && x.iter().all(same);
    }
    match (iterate(a), iterate(b)) {
        (Ok(x), Ok(y)) if type_name(a) == type_name(b) && !a.is_string() => {
            x.len() == y.len() && x.iter().zip(&y).all(|(p, q)| equal(p, q))
        }
        _ => a == b,
    }
}

// ------------------------------------------------------------------------------------------------
// a mapping's fields and numbers, for the modules built on this one

/// `v.get(key)` on a mapping; None when `v` is none.
fn held<'a>(v: &'a Value, key: &str) -> Option<Option<&'a Value>> {
    if let Some(m) = ground_plane_rs::port::dict(v) {
        return Some(m.get(key));
    }
    let (kind, pairs) = marker(v.as_object()?)?;
    let at = |p: &&Value| p.get(0).and_then(Value::as_str) == Some(key);
    let pairs = pairs.as_array().filter(|_| kind == "$dict")?;
    Some(pairs.iter().find(at).and_then(|p| p.get(1)))
}

fn no_attribute(v: &Value) -> String {
    format!(
        "AttributeError: '{}' object has no attribute 'get'",
        type_name(v)
    )
}

/// `v.get(key)`: null for a key that is not there; Python's AttributeError for what is no mapping.
pub fn at(v: &Value, key: &str) -> Result<Value, String> {
    Ok(held(v, key)
        .ok_or_else(|| no_attribute(v))?
        .cloned()
        .unwrap_or_default())
}

/// `(v or {}).get(key)`.
pub fn at_or(v: &Value, key: &str) -> Result<Value, String> {
    if vocabulary_rs::port::truthy(v) {
        at(v, key)
    } else {
        Ok(Value::Null)
    }
}

/// `str(v.get(key) or "")`.
pub fn text_at(v: &Value, key: &str) -> Result<String, String> {
    vocabulary_rs::port::str_or_empty(&at(v, key)?)
}

/// `str(v.get(first) or v.get(second) or "")`.
pub fn either(v: &Value, first: &str, second: &str) -> Result<String, String> {
    let said = text_at(v, first)?;
    if said.is_empty() {
        text_at(v, second)
    } else {
        Ok(said)
    }
}

pub fn is_mapping(v: &Value) -> bool {
    held(v, "").is_some()
}

/// `raw or ()`, iterated.
pub fn items(raw: &Value) -> Result<Vec<Value>, String> {
    if vocabulary_rs::port::truthy(raw) {
        iterate(raw)
    } else {
        Ok(Vec::new())
    }
}

/// The mappings among `raw or ()`.
pub fn mappings(raw: &Value) -> Result<Vec<Value>, String> {
    Ok(items(raw)?.into_iter().filter(is_mapping).collect())
}

/// `float(v)`, or Python's error.
pub fn number(v: &Value) -> Result<f64, String> {
    match (float(v), v) {
        (Some(f), _) => Ok(f),
        (None, Value::String(s)) => Err(format!(
            "ValueError: could not convert string to float: {}",
            py_str(&json!([s])).map(|list| list[1..list.len() - 1].to_owned())?
        )),
        (None, _) if type_name(v) == "int" => {
            Err("OverflowError: int too large to convert to float".into())
        }
        (None, _) => Err(format!(
            "TypeError: float() argument must be a string or a real number, not '{}'",
            type_name(v)
        )),
    }
}

/// `float(n)`, or Python's error.
pub fn as_float(n: &BigInt) -> Result<f64, String> {
    let x: Option<f64> = n.to_string().parse().ok();
    let x = x.filter(|x| x.is_finite());
    x.ok_or_else(|| "OverflowError: int too large to convert to float".into())
}

/// An int as the bindings carry it.
pub fn int(n: &BigInt) -> Value {
    i64::try_from(n).map_or_else(|_| json!({ "$int": n.to_string() }), |n| json!(n))
}

/// `f"{n:,}"`.
pub fn commas(n: &BigInt) -> String {
    let all = n.to_string();
    let (sign, digits) = all
        .strip_prefix('-')
        .map_or(("", all.as_str()), |d| ("-", d));
    let first = (digits.len() + 2) % 3 + 1;
    let mut out = format!("{sign}{}", &digits[..first]);
    for at in (first..digits.len()).step_by(3) {
        out.push(',');
        out.push_str(&digits[at..at + 3]);
    }
    out
}

/// `f"{v:g}"` of a number.
pub fn general(v: &Value) -> Result<String, String> {
    match type_name(v) {
        "int" | "float" | "bool" => Ok(measured_setup_rs::port::g(number(v)?, 6)),
        "str" => Err("ValueError: Unknown format code 'g' for object of type 'str'".into()),
        kind => Err(format!(
            "TypeError: unsupported format string passed to {kind}.__format__"
        )),
    }
}

/// `" ".join(text.split())`.
pub fn joined(text: &str) -> String {
    let words: Vec<&str> = text
        .split(|c: char| c.is_whitespace() || matches!(c, '\u{1c}'..='\u{1f}'))
        .filter(|w| !w.is_empty())
        .collect();
    words.join(" ")
}

/// Python's dict and its keys as the bindings carry them: `dict(v or {})`, `v.get(key)`, `iter(v)`, `hash(k)`, shared by
/// the ports (first written for unit-clarification-rs, which re-exports them).
pub mod dicts {
    use serde_json::{Map, Value, json};

    fn truthy(v: &Value) -> Result<bool, String> {
        Ok(vocabulary_rs::port::truthy(v))
    }

    /// The bindings' single-key marker an object is, if it is one (`{"$tuple": [...]}`, `{"$num": "NaN"}`, ...).
    pub fn marker(v: &Value) -> Option<(&str, &Value)> {
        v.as_object().and_then(vocabulary_rs::port::marker)
    }

    /// Python's type name for a value as the bindings send it.
    pub fn py_type(v: &Value) -> &'static str {
        ground_plane_rs::port::type_name(v)
    }

    /// A dict's items, in order, when the value is one (a dict with other keys than str crosses as `{"$dict": pairs}`).
    pub fn items_of(v: &Value) -> Option<Vec<(Value, Value)>> {
        let str_keyed =
            |m: &Map<String, Value>| m.iter().map(|(k, x)| (json!(k), x.clone())).collect();
        match (marker(v), v) {
            (Some(("$object", Value::Object(m))), _) => Some(str_keyed(m)),
            (Some(("$dict", Value::Array(ps))), _) => Some(
                ps.iter()
                    .filter_map(Value::as_array)
                    .filter(|p| p.len() == 2)
                    .map(|p| (p[0].clone(), p[1].clone()))
                    .collect(),
            ),
            (Some(_), _) => None,
            (None, Value::Object(m)) => Some(str_keyed(m)),
            _ => None,
        }
    }

    /// `iter(v)` for the values the bindings send: a list's or tuple's items, a str's characters, a dict's keys.
    pub fn iterate(v: &Value) -> Option<Vec<Value>> {
        if let Some(items) = items_of(v) {
            return Some(items.into_iter().map(|(k, _)| k).collect());
        }
        match (marker(v), v) {
            (Some(("$tuple" | "$set" | "$bytes", Value::Array(a))), _)
            | (None, Value::Array(a)) => Some(a.clone()),
            (None, Value::String(s)) => Some(s.chars().map(|c| json!(c.to_string())).collect()),
            _ => None,
        }
    }

    /// `hash(k)` raising for what cannot be a key.
    pub fn hashable(k: &Value) -> Result<(), String> {
        match marker(k) {
            Some(("$tuple", Value::Array(a))) => a.iter().try_for_each(hashable),
            Some(("$set", _)) => Err("TypeError: unhashable type: 'set'".into()),
            Some(_) => Ok(()),
            None if k.is_array() || k.is_object() => {
                Err(format!("TypeError: unhashable type: '{}'", py_type(k)))
            }
            None => Ok(()),
        }
    }

    /// A number's value for key equality (`1 == 1.0 == True`); NaN equals nothing.
    fn number(v: &Value) -> Option<f64> {
        match (marker(v), v) {
            (None, Value::Bool(b)) => Some(f64::from(u8::from(*b))),
            (None, Value::Number(n)) => n.as_f64(),
            (Some(("$num", Value::String(s))), _) => match s.as_str() {
                "Infinity" => Some(f64::INFINITY),
                "-Infinity" => Some(f64::NEG_INFINITY),
                "-0" => Some(0.0),
                _ => None,
            },
            (Some(("$int", Value::String(s))), _) => s.parse().ok(),
            _ => None,
        }
    }

    /// `a == b` for two dict keys.
    fn key_eq(a: &Value, b: &Value) -> bool {
        match (number(a), number(b), marker(a), marker(b)) {
            (Some(x), Some(y), _, _) => x == y,
            (_, _, Some(("$tuple", Value::Array(x))), Some(("$tuple", Value::Array(y)))) => {
                x.len() == y.len() && x.iter().zip(y).all(|(p, q)| key_eq(p, q))
            }
            _ => {
                number(a).is_none()
                    && number(b).is_none()
                    && !matches!(marker(a), Some(("$num", _)))
                    && a == b
            }
        }
    }

    /// `(v or {}).get(key)`: Python's AttributeError for a truthy value that is no dict.
    pub fn get_in(v: &Value, key: &str) -> Result<Value, String> {
        if !truthy(v)? {
            return Ok(Value::Null);
        }
        let items = items_of(v).ok_or_else(|| {
            format!(
                "AttributeError: '{}' object has no attribute 'get'",
                py_type(v)
            )
        })?;
        Ok(items
            .into_iter()
            .find(|(k, _)| k.as_str() == Some(key))
            .map_or(Value::Null, |(_, x)| x))
    }

    /// `dict(v or {})`, with Python's errors for a value that is neither a mapping nor a sequence of pairs.
    pub fn py_dict(v: &Option<Value>) -> Result<Vec<(Value, Value)>, String> {
        let v = v.clone().unwrap_or(Value::Null);
        if !truthy(&v)? {
            return Ok(Vec::new());
        }
        if let Some(items) = items_of(&v) {
            return Ok(items);
        }
        let seq = iterate(&v)
            .ok_or_else(|| format!("TypeError: '{}' object is not iterable", py_type(&v)))?;
        let mut out: Vec<(Value, Value)> = Vec::new();
        for (i, el) in seq.iter().enumerate() {
            let pair = iterate(el).ok_or_else(|| {
                format!(
                    "TypeError: cannot convert dictionary update sequence element #{i} to a sequence"
                )
            })?;
            if pair.len() != 2 {
                let n = pair.len();
                return Err(format!(
                    "ValueError: dictionary update sequence element #{i} has length {n}; 2 is required"
                ));
            }
            hashable(&pair[0])?;
            match out.iter_mut().find(|(k, _)| key_eq(k, &pair[0])) {
                Some(slot) => slot.1 = pair[1].clone(),
                None => out.push((pair[0].clone(), pair[1].clone())),
            }
        }
        Ok(out)
    }

    /// A dict as the bindings carry it back: one that reads like a marker goes as `{"$object": {...}}`.
    pub fn dict_value(items: Vec<(Value, Value)>) -> Value {
        if items.iter().any(|(k, _)| !k.is_string()) {
            return json!({ "$dict": items.into_iter().map(|(k, x)| json!([k, x])).collect::<Vec<_>>() });
        }
        let m: Map<String, Value> = items
            .into_iter()
            .map(|(k, x)| (k.as_str().unwrap_or_default().to_owned(), x))
            .collect();
        let plain = Value::Object(m);
        if marker(&plain).is_some() {
            json!({ "$object": plain })
        } else {
            plain
        }
    }
}

/// A lone surrogate (a text cut mid-emoji) as the ports carry it: U+D800+k travels as U+10F800+k, which a Rust str can
/// hold, and goes back to the bindings as Python's own (`$codepoints`). A str holding that range itself is refused,
/// since the two could not be told apart.
pub mod carry {
    use super::dicts::{dict_value, items_of, marker};
    use serde_json::{Value, json};

    pub const LONE: u32 = 0x10F800;
    /// The UTF-16 surrogates, Unicode's own range.
    const SURROGATES: std::ops::Range<u32> = 0xD800..0xE000; // recorded-literal: Unicode's surrogate range
    const SHIFT: u32 = LONE - SURROGATES.start;
    const REFUSED: &str = "ValueError: a str holding U+10F800..U+10FFFF is not read by this port";

    /// A character's code point as Python's str holds it.
    pub fn point(c: char) -> u32 {
        let n = u32::from(c);
        if n >= LONE { n - SHIFT } else { n }
    }

    fn held(s: &str) -> bool {
        s.chars().any(|c| u32::from(c) >= LONE)
    }

    fn own(s: String) -> Result<String, String> {
        if held(&s) { Err(REFUSED.into()) } else { Ok(s) }
    }

    /// A value from the bindings with its lone-surrogate strs (`$utf16`, `$codepoints`) carried.
    pub fn unlone(v: Value) -> Result<Value, String> {
        if let Some(points) = super::lone(&v) {
            let carry = |p: u32| char::from_u32(p + u32::from(SURROGATES.contains(&p)) * SHIFT);
            let text: Option<String> = points.into_iter().map(carry).collect();
            return text
                .map(Value::String)
                .ok_or_else(|| "ValueError: not a code point".into());
        }
        if matches!(marker(&v), Some(("$dict", _))) {
            let pairs = items_of(&v)
                .unwrap_or_default()
                .into_iter()
                .map(|(k, x)| Ok((unlone(k)?, unlone(x)?)));
            return Ok(dict_value(pairs.collect::<Result<_, String>>()?));
        }
        Ok(match v {
            Value::String(s) => Value::String(own(s)?),
            Value::Array(a) => Value::Array(a.into_iter().map(unlone).collect::<Result<_, _>>()?),
            Value::Object(m) => Value::Object(
                m.into_iter()
                    .map(|(k, x)| Ok((own(k)?, unlone(x)?)))
                    .collect::<Result<_, String>>()?,
            ),
            other => other,
        })
    }

    /// A value for the bindings: each carried lone surrogate back as Python's own (`$codepoints`).
    pub fn relone(v: Value) -> Value {
        if let Some(p) =
            items_of(&v).filter(|p| p.iter().any(|(k, _)| k.as_str().is_some_and(held)))
        {
            return json!({ "$dict": p.into_iter().map(|(k, x)| json!([relone(k), relone(x)])).collect::<Vec<_>>() });
        }
        match v {
            Value::String(s) if held(&s) => {
                json!({ "$codepoints": s.chars().map(point).collect::<Vec<_>>() })
            }
            Value::Array(a) => Value::Array(a.into_iter().map(relone).collect()),
            Value::Object(m) => Value::Object(m.into_iter().map(|(k, x)| (k, relone(x))).collect()),
            other => other,
        }
    }

    /// A repr's text with each carried lone surrogate written as Python writes it (`\ud83d`, not `\U0010f83d`).
    pub fn reprs_back(text: &str) -> String {
        let chars: Vec<char> = text.chars().collect();
        let (mut out, mut i) = (String::new(), 0);
        while i < chars.len() {
            let escaped = chars[..i].iter().rev().take_while(|c| **c == '\\').count() % 2 == 1;
            let hex: String = chars[i..].iter().skip(2).take(8).collect();
            let p = u32::from_str_radix(&hex, 16)
                .ok()
                .filter(|p| *p >= LONE && hex.len() == 8);
            match p.filter(|_| chars[i] == '\\' && chars.get(i + 1) == Some(&'U') && !escaped) {
                Some(p) => (out, i) = (out + &format!("\\u{:04x}", p - SHIFT), i + 10),
                None => (out, i) = (out + &chars[i].to_string(), i + 1),
            }
        }
        out
    }

    /// An error for the bindings: lone surrogates in a repr as Python writes them; held in the message itself, the
    /// error travels as the bindings' `$error`.
    pub fn out_err(e: String) -> String {
        let out = reprs_back(&e);
        match out.split_once(": ").filter(|_| held(&out)) {
            Some((kind, message)) => {
                json!({"$error": {"type": kind, "message": relone(json!(message))}}).to_string()
            }
            None => out,
        }
    }

    /// An export's answer for the bindings: its value and its error with lone surrogates back as Python's own.
    pub fn answer(got: Result<Value, String>) -> Result<Value, String> {
        got.map(relone).map_err(out_err)
    }
}

/// `json.dumps(v, sort_keys=True)` (with `default=str` when `default`): Python's separators, float repr and ASCII
/// escapes, keys sorted as CPython 3.12's list sort compares them, so keys that cannot be compared raise on the same pair.
pub fn dumps_sorted(v: &Value, default: bool) -> Result<String, String> {
    let quoted = |t: &str| {
        let one = |c: char| match c {
            '"' | '\\' => format!("\\{c}"),
            '\n' | '\r' | '\t' | '\u{8}' | '\u{c}' => {
                let i = "\n\r\t\u{8}\u{c}".find(c).unwrap_or_default();
                format!("\\{}", &"nrtbf"[i..=i])
            }
            ' '..='~' => c.into(),
            c if u32::from(c) >= carry::LONE => format!("\\u{:04x}", carry::point(c)),
            c => c
                .encode_utf16(&mut [0; 2])
                .iter()
                .map(|u| format!("\\u{u:04x}"))
                .collect(),
        };
        format!("\"{}\"", t.chars().map(one).collect::<String>())
    };
    let seq = |a: &[Value]| -> Result<String, String> {
        Ok(format!(
            "[{}]",
            a.iter()
                .map(|x| dumps_sorted(x, default))
                .collect::<Result<Vec<_>, _>>()?
                .join(", ")
        ))
    };
    match (dicts::marker(v), v) {
        (Some(("$tuple", Value::Array(a))), _) | (None, Value::Array(a)) => seq(a),
        (Some(("$num", n)), _) if n == "-0" => Ok("-0.0".into()),
        (Some(("$num" | "$float" | "$int", Value::String(n))), _) => Ok(n.clone()),
        (Some(("$dict" | "$object", _)), _) | (None, Value::Object(_)) => {
            let mut items = dicts::items_of(v).unwrap_or_default();
            sort_keys(&mut items)?;
            let mut body = Vec::new();
            for (k, x) in &items {
                let key = match (type_name(k), k) {
                    (_, Value::String(s)) => s.clone(),
                    ("float" | "int" | "bool" | "NoneType", _) => dumps_sorted(k, default)?,
                    (t, _) => {
                        return Err(format!(
                            "TypeError: keys must be str, int, float, bool or None, not {t}"
                        ));
                    }
                };
                body.push(format!("{}: {}", quoted(&key), dumps_sorted(x, default)?));
            }
            Ok(format!("{{{}}}", body.join(", ")))
        }
        (None, Value::String(s)) => Ok(quoted(s)),
        (None, Value::Null) => Ok("null".into()),
        (None, Value::Bool(b)) => Ok(b.to_string()),
        (None, Value::Number(_)) => py_str(v),
        (Some(("$bytes", Value::Array(b))), _) if default => Ok(quoted(&repr_bytes(
            &b.iter()
                .filter_map(|x| u8::try_from(x.as_u64()?).ok())
                .collect::<Vec<_>>(),
        ))),
        _ if default => Ok(quoted(&py_str(v)?)),
        _ => Err(format!(
            "TypeError: Object of type {} is not JSON serializable",
            type_name(v)
        )),
    }
}

/// `a < b` of two dict keys, or Python's TypeError.
fn key_lt(a: &Value, b: &Value) -> Result<bool, String> {
    let number = |v: &Value| matches!(type_name(v), "int" | "float" | "bool");
    match (a, b) {
        (Value::String(x), Value::String(y)) => {
            Ok(x.chars().map(carry::point).lt(y.chars().map(carry::point)))
        }
        _ if number(a) && number(b) && type_name(a) != "float" && type_name(b) != "float" => {
            Ok(py_int(a)? < py_int(b)?)
        }
        _ if number(a) && number(b) => Ok(self::number(a)? < self::number(b)?),
        _ => {
            let (x, y) = (type_name(a), type_name(b));
            Err(format!(
                "TypeError: '<' not supported between instances of '{x}' and '{y}'"
            ))
        }
    }
}

/// A dict's items sorted by key as CPython 3.12's list sort does it (a run, then binary insertion), so a key that
/// cannot be compared raises on the same pair as in Python. (Past 64 keys CPython merges runs: the order is the same.)
pub fn sort_keys(xs: &mut [(Value, Value)]) -> Result<(), String> {
    let (n, mut run) = (xs.len(), xs.len().min(2));
    let down = n > 1 && key_lt(&xs[1].0, &xs[0].0)?;
    while run < n && key_lt(&xs[run].0, &xs[run - 1].0)? == down {
        run += 1;
    }
    if down {
        xs[..run].reverse();
    }
    for start in run..n {
        let (mut l, mut r) = (0, start);
        while l < r {
            let p = l + (r - l) / 2;
            let before = key_lt(&xs[start].0, &xs[p].0)?;
            (l, r) = if before { (l, p) } else { (p + 1, r) };
        }
        xs[l..=start].rotate_right(1);
    }
    Ok(())
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn shared_helpers_read_as_python_does() {
        let carried = carry::unlone(json!({"$utf16": [0x63, 0xd83d]})).unwrap();
        assert_eq!(
            carry::relone(carried),
            json!({"$codepoints": [0x63, 0xd83d]})
        );
        assert_eq!(
            carry::reprs_back("'c\\U0010f83d' \\\\U0010f83d"),
            "'c\\ud83d' \\\\U0010f83d"
        );
        assert!(carry::unlone(json!("\u{10f800}")).is_err());
        let mixed = "TypeError: '<' not supported between instances of 'str' and 'int'";
        let cases = [
            (
                json!({"$dict": [[2, "b"], [1.5, {"z": [1, 2.0], "a": "é\n\u{8}"}]]}),
                false,
                r#"{"1.5": {"a": "\u00e9\n\b", "z": [1, 2.0]}, "2": "b"}"#,
            ),
            (json!({"$dict": [[1, "a"], ["b", 2]]}), true, mixed),
            (
                json!({"$set": []}),
                false,
                "TypeError: Object of type set is not JSON serializable",
            ),
            (
                json!([{"$bytes": [104, 39]}, {"$set": []}, null]),
                true,
                r#"["b\"h'\"", "set()", null]"#,
            ),
        ];
        for (v, default, said) in cases {
            assert_eq!(dumps_sorted(&v, default).unwrap_or_else(|e| e), said);
        }
    }

    #[test]
    fn a_turn_reads_its_messages() {
        let msgs = json!([
            {"role": "user", "content": "hi"},
            {"role": "assistant", "content": "hello"},
            {"role": "user", "content": BUDGET_NUDGE, "_synthetic": true},
            "not a message",
            {"role": "user", "content": 0},
        ]);
        assert_eq!(latest_user_text(msgs.clone()).unwrap(), "0");
        assert_eq!(
            user_texts(msgs.clone()).unwrap(),
            json!({"$tuple": ["hi", "0"]})
        );
        assert_eq!(
            assess_budget_data(msgs, false).unwrap()["turn_number"],
            json!(2)
        );
        assert!(defers_to_default(json!("I do not know, use a sensible default")).unwrap());
        assert!(!defers_to_default(json!("what is a default? up to you")).unwrap());
    }

    #[test]
    fn numbers_are_equal_by_value_and_dicts_in_any_order() {
        let big = json!({ "$int": "100000000000000000000" });
        assert!(
            equal(&json!(1), &json!(1.0))
                && equal(&json!(true), &json!(1))
                && equal(&json!(-0.0), &json!(0))
        );
        assert!(equal(&big, &json!(1e20)) && !equal(&big, &json!(1e21)));
        assert!(equal(
            &json!({ "a": 1, "b": [2] }),
            &json!({ "b": [2.0], "a": true })
        ));
        assert!(
            !equal(&json!({ "$num": "NaN" }), &json!({ "$num": "NaN" }))
                && !equal(&json!("1"), &json!(1))
        );
        assert!(!equal(
            &json!(9007199254740993_i64),
            &json!(9007199254740992.0)
        ));
    }

    #[test]
    fn ints_are_read_as_python_reads_them() {
        let read = |v: Value| py_int(&v).map(|n| n.to_string());
        assert_eq!(read(json!(" 1_0 ")).as_deref(), Ok("10"));
        assert_eq!(read(json!({ "$bytes": [32, 45, 51] })).as_deref(), Ok("-3"));
        assert_eq!(read(json!(-2.9)).as_deref(), Ok("-2"));
        let why = "ValueError: invalid literal for int() with base 10: ";
        assert_eq!(read(json!("1__0")), Err(format!("{why}'1__0'")));
        assert_eq!(
            read(json!({ "$bytes": [200, 39] })),
            Err(format!("{why}b\"\\xc8'\""))
        );
        assert_eq!(
            read(json!("x".repeat(300))).unwrap_err().len(),
            why.len() + 200
        );
    }
}
