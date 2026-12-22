//! The Rust port of `src/meshpipeline/application/chat_extras_view.py`: what the chat history shows beside each
//! stored message - a message's context, a card and a "show it" view as the contract keeps them (pydantic-core 2.33's
//! lax rules for the fields `Card`, `Picture`, `ViewShow` and `PlotSpec` hold), a tool's status line said done, a
//! turn's question and answer, a reply's extras, the turns a Stop names, and the stored conversation decorated with
//! all of it. Chat text may hold a lone surrogate (half an emoji): every value is carried through
//! `turn_rs::port::carry`.

#![forbid(unsafe_code)]

use display_names_rs::port::py_space;
use ground_plane_rs::port::{iterate, type_name};
use measured_setup_rs::port::float;
use num_bigint::{BigInt, Sign};
use num_traits::FromPrimitive;
use serde_json::{Map, Value, json};
use turn_rs::port::carry::{answer, point, unlone};
use turn_rs::port::dicts::{dict_value, hashable, items_of, marker, py_dict};
use turn_rs::port::{
    at, equal, int, is_mapping, items, joined, number, py_int, py_str, sort_keys, str_or_empty,
};
use vocabulary_rs::port::truthy;

type R<T> = Result<T, String>;

/// The most step lines one turn keeps.
const MAX_STEPS: usize = 40;
/// The context fields a message may carry, and the longest text one holds.
const CONTEXT_FIELDS: [&str; 5] = ["build", "step", "input", "version", "study"];
const CONTEXT_CHARS: usize = 120;
/// A card's fields the history always carries.
const CARD_FIELDS: [&str; 6] = ["kind", "ref", "title", "rows", "more", "buttons"];
const CARD_KINDS: [&str; 8] = [
    "build", "step", "compare", "version", "study", "plot", "family", "picture",
];
/// The status words of tools that ARE the answer.
const NOT_STEPS: [&str; 3] = ["reply", "ask_user", "report"];
/// The status line of each engineer tool, said once it is done.
const PAST: &[(&str, &str)] = &[
    ("look_parts", "Looked at the part"),
    ("look_faces_edges", "Looked at the faces and edges"),
    ("look_picture", "Looked at a picture"),
    ("look_record", "Read what was built so far"),
    ("look_plan", "Read the plan"),
    ("look_engines", "Weighed the engines"),
    ("look_mesh_sizes", "Measured the element sizes"),
    ("look_bad_elements", "Looked at the worst elements"),
    ("state_plan", "Wrote the plan"),
    ("decide", "Checked the mesh against your request"),
];
/// Status lines that are not one tool's, said done.
const SAID_DONE: &[(&str, &str)] = &[("Setting up the mesh…", "Set up the mesh")];
/// engineer/session.DOING: the status line of each tool while it runs.
const DOING: &[(&str, &str)] = &[
    ("look_parts", "Looking at the part…"),
    ("look_faces_edges", "Looking at the faces and edges…"),
    ("look_picture", "Looking at the picture…"),
    ("look_record", "Reading what was built so far…"),
    ("look_plan", "Reading the plan…"),
    ("look_engines", "Weighing the engines…"),
    ("look_mesh_sizes", "Measuring the element sizes…"),
    ("look_bad_elements", "Looking at the worst elements…"),
    ("state_plan", "Writing the plan…"),
    ("decide", "Checking the mesh against your request…"),
    ("ask_user", "Writing a question…"),
    ("reply", "Checking the answer…"),
    ("report", "Checking the report…"),
    ("draw_picture", "Drawing a picture…"),
];

// ------------------------------------------------------------------------------- contracts/workspace's fields

/// A field's type as contracts/workspace declares it, read by pydantic-core 2.33's lax rules.
#[derive(Clone, Copy)]
enum T {
    Text,
    Int,
    Bool,
    /// `int | float`
    Num,
    /// `int | str | list[int] | None` (a card's `ref`)
    Ref,
    Lit(&'static [&'static str]),
    Opt(&'static T),
    List(&'static T),
    /// A model: each field with its type and its default as JSON ("" when it has none), and whether its dump leaves
    /// out None (`exclude_none=True`).
    Model(&'static [(&'static str, T, &'static str)], bool),
}

const WINDOWS: [&str; 7] = [
    "viewer", "compare", "plot", "builds", "versions", "study", "pipeline",
];
const TEXTS: T = T::List(&T::Text);
const INTS: T = T::List(&T::Int);
const OPT_TEXT: T = T::Opt(&T::Text);
const PICTURE: T = T::Model(&[("url", T::Text, ""), ("caption", T::Text, "\"\"")], false);
const CARD: T = T::Model(
    &[
        ("kind", T::Lit(&CARD_KINDS), ""),
        ("ref", T::Ref, ""),
        ("title", T::Text, ""),
        ("rows", T::List(&TEXTS), "[]"),
        ("more", T::Int, "0"),
        ("buttons", TEXTS, "[]"),
        ("pictures", T::List(&PICTURE), "[]"),
        ("round", T::Opt(&T::Int), "null"),
        ("state", T::Opt(&T::Lit(&["waiting", "replaced"])), "null"),
        ("builds", INTS, "[]"),
    ],
    false,
);
const PLOT: T = T::Model(
    &[
        ("kind", T::Lit(&["scatter", "line", "histogram", "bar"]), ""),
        ("x", OPT_TEXT, "null"),
        ("y", OPT_TEXT, "null"),
        ("colour_by", OPT_TEXT, "null"),
        ("lines_by", OPT_TEXT, "null"),
        ("builds", INTS, "[]"),
        ("checks", T::Bool, "true"),
        ("measure", OPT_TEXT, "null"),
    ],
    true,
);
const VIEW: T = T::Model(
    &[
        ("window", T::Lit(&WINDOWS), "\"viewer\""),
        ("builds", INTS, "[]"),
        ("colour_by", OPT_TEXT, "null"),
        ("range", T::Opt(&T::List(&T::Num)), "null"),
        ("parts", T::Opt(&TEXTS), "null"),
        ("camera", OPT_TEXT, "null"),
        ("step", OPT_TEXT, "null"),
        ("plot", T::Opt(&PLOT), "null"),
    ],
    true,
);

/// A float as the bindings carry it (NaN, the infinities and -0.0 as `$num`).
fn float_value(x: f64) -> Value {
    let named = match x {
        _ if x.is_nan() => "NaN",
        _ if x.is_infinite() => ["-Infinity", "Infinity"][usize::from(x > 0.0)],
        _ if x == 0.0 && x.is_sign_negative() => "-0",
        _ => return json!(x),
    };
    json!({ "$num": named })
}

/// A `str` field's text: a str, or bytes that are UTF-8.
fn lax_text(v: &Value) -> Option<String> {
    match (v, marker(v)) {
        (Value::String(s), _) => Some(s.clone()),
        (_, Some(("$bytes", Value::Array(b)))) => {
            let bytes = b.iter().map(|x| u8::try_from(x.as_u64()?).ok());
            String::from_utf8(bytes.collect::<Option<_>>()?).ok()
        }
        _ => None,
    }
}

/// pydantic-core's leading zeros (and the underscores among them) taken off a number without its sign.
fn strip_leading_zeros(s: &str) -> Option<&str> {
    if !s.starts_with('0') {
        return s.starts_with(|c: char| c.is_ascii_digit()).then_some(s);
    }
    for (i, c) in s.char_indices().skip(1) {
        match c {
            '0' | '_' => {}
            '1'..='9' | '-' | '+' => return Some(&s[i..]),
            '.' => return Some(&s[i - 1..]),
            _ => return None,
        }
    }
    Some(&s[s.len() - 1..])
}

/// Rust's own parse of a signed int, else jiter's int (`-?(0|[1-9][0-9]*)`) once the leading zeros after the sign
/// and the underscores between digits are gone.
fn parse_int(s: &str) -> Option<BigInt> {
    let digits = |b: &str| !b.is_empty() && b.bytes().all(|c| c.is_ascii_digit());
    if digits(s.strip_prefix(['+', '-']).unwrap_or(s)) {
        return s.parse().ok();
    }
    let (minus, body) = match s.strip_prefix('-') {
        Some(body) => ("-", body),
        None => ("", s.strip_prefix('+').unwrap_or(s)),
    };
    let z = strip_leading_zeros(body)?;
    if z.starts_with('_') || z.ends_with('_') || z.contains("__") {
        return None;
    }
    let n = format!("{minus}{}", z.replace('_', ""));
    let b = n.strip_prefix('-').unwrap_or(&n);
    (digits(b) && (b == "0" || !b.starts_with('0')))
        .then(|| n.parse().ok())
        .flatten()
}

/// An `int` field in lax mode (pydantic-core's `str_as_int` for text: trimmed, then again without `.000`).
fn lax_int(v: &Value) -> Option<BigInt> {
    match type_name(v) {
        "bool" | "int" => py_int(v).ok(),
        "float" => float(v)
            .filter(|x| x.is_finite() && x.fract() == 0.0 && x.abs() < 2f64.powi(63))
            .and_then(BigInt::from_f64),
        _ => {
            let text = lax_text(v)?;
            let t = text.trim();
            let whole = t
                .split_once('.')
                .filter(|(_, z)| !z.is_empty() && z.bytes().all(|b| b == b'0'));
            (t.len() <= 4300)
                .then(|| parse_int(t).or_else(|| parse_int(whole?.0)))
                .flatten()
        }
    }
}

/// A float from text in lax mode (pydantic-core's `str_as_float`).
fn str_float(s: &str) -> Option<f64> {
    let spaced = !(s.starts_with('_') || s.ends_with('_') || !s.contains('_') || s.contains("__"));
    let parsed = s.trim().parse().ok();
    parsed.or_else(|| spaced.then(|| s.replace('_', "").parse().ok()).flatten())
}

/// A `bool` field in lax mode.
fn lax_bool(v: &Value) -> Option<bool> {
    if let Value::Bool(b) = v {
        return Some(*b);
    }
    let x = match type_name(v) {
        "int" | "float" => float(v)?,
        _ => match lax_text(v)?.to_ascii_lowercase().as_str() {
            "0" | "f" | "n" | "no" | "off" | "false" => 0.0,
            "1" | "t" | "y" | "on" | "yes" | "true" => 1.0,
            _ => return None,
        },
    };
    (x == 0.0 || x == 1.0).then_some(x == 1.0)
}

/// A value checked against a field's type: what the model dump holds for it, None where validation fails. `forbid`:
/// a model refuses a key it does not name (the top-level models are given only their own fields).
fn check(t: T, v: &Value, forbid: bool) -> Option<Value> {
    let seq = match (v, marker(v)) {
        (Value::Array(a), _) | (_, Some(("$tuple" | "$set", Value::Array(a)))) => Some(a),
        _ => None,
    };
    Some(match t {
        T::Text => Value::String(lax_text(v)?),
        T::Int => int(&lax_int(v)?),
        T::Bool => Value::Bool(lax_bool(v)?),
        T::Num if type_name(v) == "float" => float_value(float(v)?),
        T::Num => match lax_int(v) {
            Some(n) => int(&n),
            None => float_value(str_float(&lax_text(v)?)?),
        },
        T::Ref if v.is_null() => Value::Null,
        T::Ref if v.is_string() => check(T::Text, v, true)?,
        T::Ref => check(T::Int, v, true)
            .or_else(|| check(T::Text, v, true))
            .or_else(|| check(INTS, v, true))?,
        T::Lit(all) => json!(v.as_str().filter(|s| all.contains(s))?),
        T::Opt(_) if v.is_null() => Value::Null,
        T::Opt(t) => check(*t, v, true)?,
        T::List(t) => json!(
            seq?.iter()
                .map(|x| check(*t, x, true))
                .collect::<Option<Vec<_>>>()?
        ),
        T::Model(fields, drop_none) => {
            let given = items_of(v)?;
            if forbid && given.iter().any(|(k, _)| !fields.iter().any(|f| k == f.0)) {
                return None;
            }
            let mut out = Map::new();
            for (name, t, default) in fields {
                let got = match given.iter().find(|(k, _)| k == name) {
                    Some((_, x)) => check(*t, x, true)?,
                    None => serde_json::from_str(default).ok()?,
                };
                if !(drop_none && got.is_null()) {
                    out.insert((*name).into(), got);
                }
            }
            Value::Object(out)
        }
    })
}

// ---------------------------------------------------------------------------------------------- Python's values

/// `v or {}`.
fn or_empty(v: Value) -> Value {
    if truthy(&v) { v } else { json!({}) }
}

fn strip(s: &str) -> &str {
    s.trim_matches(py_space)
}

/// `v.get(key)` of a dict; None for anything else.
fn field(v: &Value, key: &str) -> R<Value> {
    if is_mapping(v) {
        at(v, key)
    } else {
        Ok(Value::Null)
    }
}

/// `rec.get(key) or []`, iterated.
fn each(rec: &Value, key: &str) -> R<Vec<Value>> {
    items(&at(rec, key)?)
}

/// `v[-n:]` of a sequence, with Python's errors (`asked`: the key a dict is asked for).
fn tail_of(v: &Value, n: usize, asked: &str) -> R<Vec<Value>> {
    match type_name(v) {
        "list" | "tuple" | "str" | "bytes" => {
            let all = iterate(v)?;
            Ok(all[all.len().saturating_sub(n)..].to_vec())
        }
        "dict" => Err(format!("KeyError: {asked}")),
        kind => Err(format!("TypeError: '{kind}' object is not subscriptable")),
    }
}

/// `{**a, **b}`, with Python's TypeError for what is no mapping.
fn merged(a: &Value, b: &Value) -> R<Value> {
    let mut pairs = Vec::new();
    for v in [a, b] {
        let all = items_of(v)
            .ok_or_else(|| format!("TypeError: '{}' object is not a mapping", type_name(v)))?;
        pairs.extend(all.into_iter().map(|(k, x)| json!({ "$tuple": [k, x] })));
    }
    Ok(dict_value(py_dict(&Some(Value::Array(pairs)))?))
}

/// `x in v` for a str `x`, with Python's TypeError for what cannot hold it.
fn holds(v: &Value, x: &str) -> R<bool> {
    let keys = items_of(v).map(|all| all.into_iter().map(|(k, _)| k).collect());
    Ok(match (type_name(v), v) {
        ("str", Value::String(s)) => s.contains(x),
        ("dict" | "list" | "tuple" | "set", _) => {
            keys.map_or_else(|| iterate(v), Ok)?.iter().any(|y| y == x)
        }
        ("bytes", _) => return Err("TypeError: a bytes-like object is required, not 'str'".into()),
        (kind, _) => {
            return Err(format!(
                "TypeError: argument of type '{kind}' is not iterable"
            ));
        }
    })
}

/// `x in table` for a str-keyed table, with Python's TypeError for an unhashable `x`.
fn key_in<'a>(x: &Value, table: &[(&str, &'a str)]) -> R<Option<&'a str>> {
    hashable(x)?;
    Ok(table.iter().find(|(k, _)| x == k).map(|(_, v)| *v))
}

// ---------------------------------------------------------------------------------------------------- the shapes

fn context_of(raw: &Value) -> R<Value> {
    if !is_mapping(raw) {
        return Ok(Value::Null);
    }
    let mut out = Map::new();
    let b = at(raw, "build")?;
    if type_name(&b) == "int" && py_int(&b)?.sign() == Sign::Plus {
        out.insert("build".into(), b);
    }
    for f in &CONTEXT_FIELDS[1..] {
        if let Value::String(v) = at(raw, f)?
            && !strip(&v).is_empty()
        {
            let said: String = joined(&v).chars().take(CONTEXT_CHARS).collect();
            out.insert((*f).into(), json!(said));
        }
    }
    Ok(Some(Value::Object(out)).filter(truthy).unwrap_or_default())
}

fn context_words(ctx: &Value) -> R<Value> {
    let ctx = context_of(ctx)?;
    if ctx.is_null() {
        return Ok(Value::Null);
    }
    let mut bits = Vec::new();
    if let Some(b) = ctx.get("build") {
        bits.push(format!("build #{}", py_str(b)?));
    }
    let said = [
        ("step", "its step \""),
        ("input", "the input \""),
        ("version", "the version \""),
        ("study", "the study \""),
    ];
    for (k, words) in said {
        if let Some(v) = ctx.get(k) {
            bits.push(format!("{words}{}\"", py_str(v)?));
        }
    }
    let text = "The user sent this message from the workspace about ".to_owned() + &bits.join(", ");
    Ok(json!(text + ". Read their words with that in mind."))
}

fn card_of(card: &Value) -> R<Value> {
    let kind = field(card, "kind")?;
    if !is_mapping(card) || !kind.as_str().is_some_and(|k| CARD_KINDS.contains(&k)) {
        return Ok(Value::Null);
    }
    // (`str()` of bytes is their repr, never blank: only empty bytes, which are falsy, say nothing)
    let title = at(card, "title")?;
    let worded = match type_name(&title) {
        "bytes" => truthy(&title),
        _ => !strip(&str_or_empty(&title)?).is_empty(),
    };
    let Some(Value::Object(mut shaped)) = check(CARD, card, false).filter(|_| worded) else {
        return Ok(Value::Null);
    };
    // (the contract's fields in its order: those the history always carries, then pictures and round when set)
    let card_field = |k: &str| CARD_FIELDS.contains(&k);
    shaped.retain(|k, x| {
        card_field(k) || (k == "pictures" && truthy(x)) || (k == "round" && !x.is_null())
    });
    Ok(Value::Object(shaped))
}

fn view_of(view: &Value) -> Value {
    check(VIEW, view, false).unwrap_or_default()
}

fn words_of(doing: &Value, tool: &Value) -> R<String> {
    hashable(tool)?;
    if tool.as_str().is_some_and(|t| NOT_STEPS.contains(&t)) {
        return Ok(String::new());
    }
    if let Some(words) = key_in(tool, PAST)? {
        return Ok(words.to_owned());
    }
    if let Some(words) = key_in(doing, SAID_DONE)? {
        return Ok(words.to_owned());
    }
    if let Some((name, _)) = DOING.iter().find(|(_, words)| equal(&json!(words), doing)) {
        let past = PAST.iter().find(|(k, _)| k == name).map_or("", |(_, v)| *v);
        return Ok(if NOT_STEPS.contains(name) { "" } else { past }.to_owned());
    }
    let text = str_or_empty(doing)?;
    Ok(strip(strip(&text).trim_end_matches('…').trim_end_matches('.')).to_owned())
}

fn step_for(steps: &Value, doing: &Value, tool: &Value) -> R<String> {
    let words = words_of(doing, tool)?;
    let no_len = |_| {
        format!(
            "TypeError: object of type '{}' has no len()",
            type_name(steps)
        )
    };
    let same = |s: &Value| Ok::<_, String>(equal(&tail_of(s, 1, "-1")?[0], &json!(words)));
    if words.is_empty()
        || truthy(steps) && same(steps)?
        || iterate(steps).map_err(no_len)?.len() >= MAX_STEPS
    {
        return Ok(String::new());
    }
    Ok(words)
}

fn asked(question: &Value, choices: &Value) -> R<Value> {
    let q = joined(&str_or_empty(question)?);
    if q.is_empty() {
        return Ok(Value::Null);
    }
    let said: Vec<String> = items(choices)?.iter().map(py_str).collect::<R<_>>()?;
    let kept: Vec<&String> = said
        .iter()
        .filter(|c| !strip(c).is_empty())
        .take(6)
        .collect();
    Ok(json!({"question": q, "choices": kept}))
}

fn answered(rec: &Value, ans: &Value) -> R<Value> {
    let asked = at(rec, "asked")?;
    if !is_mapping(&asked) || !truthy(&at(&asked, "question")?) {
        return Ok(Value::Null);
    }
    let question = py_str(&at(&asked, "question")?)?;
    let choices = each(&asked, "choices")?;
    let said = Some(field(ans, "answer")?).filter(truthy);
    let said = said.map(|s| py_str(&s)).transpose()?;
    Ok(json!({"question": question, "choices": choices, "answer": said}))
}

fn extras(rec: &Value, ans: &Value) -> R<Value> {
    let about = context_of(&at(rec, "context")?)?;
    let views: Vec<Value> = each(rec, "views")?
        .iter()
        .map(view_of)
        .filter(truthy)
        .collect();
    let steps: Vec<String> = each(rec, "steps")?.iter().map(py_str).collect::<R<_>>()?;
    let cards: Vec<Value> = each(rec, "cards")?.iter().map(card_of).collect::<R<_>>()?;
    let cards: Vec<Value> = cards.into_iter().filter(truthy).collect();
    let mut out = Map::new();
    out.insert("steps".into(), json!(steps));
    out.insert("cards".into(), json!(cards));
    out.insert("answered".into(), answered(rec, ans)?);
    for (k, x) in [("views", json!(views)), ("about", about)] {
        if truthy(&x) {
            out.insert(k.into(), x);
        }
    }
    Ok(Value::Object(out))
}

fn ended(rows: &Value) -> R<Value> {
    let replied = |r: &Value| at(r, "reply").map(|x| truthy(&x));
    let mut keyed = Vec::new();
    for r in iterate(rows)?
        .into_iter()
        .map(|r| Ok((replied(&r)?, r)))
        .collect::<R<Vec<_>>>()?
    {
        let (true, r) = r else { continue };
        let e = at(&r, "ended")?;
        keyed.push((float_value(if truthy(&e) { number(&e)? } else { 0.0 }), r));
    }
    sort_keys(&mut keyed)?;
    Ok(Value::Array(keyed.into_iter().map(|(_, r)| r).collect()))
}

fn stopping(owed_row: &Value, rows: &Value) -> R<Value> {
    let o = or_empty(owed_row.clone());
    let mut keys = Vec::new();
    let running = str_or_empty(&at(&o, "status")?)? == engineer_state_rs::port::RUNNING;
    if running && truthy(&at(&o, "key")?) {
        keys.push(json!(py_str(&at(&o, "key")?)?));
    }
    for r in tail_of(rows, 10, "slice(-10, None, None)")? {
        if !truthy(&at(&r, "reply")?) {
            let key = items_of(&r).and_then(|all| all.into_iter().find(|(k, _)| k == "key"));
            keys.push(key.ok_or("KeyError: 'key'")?.1);
        }
    }
    Ok(Value::Array(keys))
}

/// The reply keys the messages carry, each once, in their order.
fn keys_of(messages: &[Value]) -> R<Vec<String>> {
    let mut keys: Vec<String> = Vec::new();
    for m in messages.iter().filter(|m| is_mapping(m)) {
        let k = at(m, "reply_key")?;
        if truthy(&k) && !keys.contains(&py_str(&k)?) {
            keys.push(py_str(&k)?);
        }
    }
    Ok(keys)
}

fn loose_msg(card: &Value) -> Value {
    json!({"role": "assistant", "content": "", "by": "card", "steps": [], "cards": [card], "answered": null})
}

fn decorate(messages: &Value, contexts: &Value, loose: &Value, extras_of: &Value) -> R<Value> {
    let msgs = items(messages)?;
    let loose = Some(loose)
        .filter(|l| type_name(l) == "list")
        .map(iterate)
        .transpose()?;
    // each loose card with its side and the key it is anchored to ("" with none), in the order they came
    let mut slots: Vec<(&str, String, Value)> = Vec::new();
    for row in loose.unwrap_or_default().into_iter().map(or_empty) {
        let card = card_of(&at(&row, "card")?)?;
        if !card.is_null() {
            let a = or_empty(at(&row, "anchor")?);
            let k = str_or_empty(&at(&a, "key")?)?;
            slots.push((
                ["after", "before"][usize::from(truthy(&at(&a, "running")?))],
                k,
                card,
            ));
        }
    }
    let keys = keys_of(&msgs)?;
    // the last cards: those with no key, then each slot whose reply never came, slot by slot
    let first = |s: &&(&str, String, Value)| slots.iter().position(|t| (t.0, &t.1) == (s.0, &s.1));
    let mut gone: Vec<_> = slots
        .iter()
        .filter(|s| !s.1.is_empty() && !keys.contains(&s.1))
        .collect();
    gone.sort_by_key(first);
    let tail = slots.iter().filter(|s| s.1.is_empty()).chain(gone);
    let at_slot = |side: &str, k: &str| {
        let here = slots
            .iter()
            .filter(|s| !k.is_empty() && s.0 == side && s.1 == k);
        here.map(|s| loose_msg(&s.2)).collect::<Vec<_>>()
    };
    let (mut out, mut users, mut about) = (Vec::new(), 0, Value::Null);
    for m in msgs {
        let role = field(&m, "role")?;
        if role == "user" {
            users += 1;
            let ctx = field(contexts, &users.to_string())?;
            about = Some(ctx.clone()).filter(truthy).unwrap_or_default();
            out.push(if truthy(&ctx) {
                merged(&m, &json!({ "context": ctx }))?
            } else {
                m
            });
        } else if role != "assistant" {
            out.push(m);
        } else {
            let k = str_or_empty(&at(&m, "reply_key")?)?;
            out.extend(at_slot("before", &k));
            let mut extra = Some(at(extras_of, &k)?).filter(truthy);
            let mut extra = extra
                .take()
                .unwrap_or_else(|| json!({"steps": [], "cards": [], "answered": null}));
            if truthy(&about) && !holds(&extra, "about")? {
                extra = merged(&extra, &json!({ "about": about }))?;
            }
            about = Value::Null;
            out.push(merged(&m, &extra)?);
            out.extend(at_slot("after", &k));
        }
    }
    out.extend(tail.map(|s| loose_msg(&s.2)));
    Ok(Value::Array(out))
}

/// The arguments with their lone surrogates carried.
fn carried<const N: usize>(args: [Value; N]) -> R<[Value; N]> {
    let all: Vec<Value> = args.into_iter().map(unlone).collect::<R<_>>()?;
    all.try_into()
        .map_err(|_| "SystemError: an argument was lost".to_owned())
}

/// Port of `clean_context` (`src/meshpipeline/application/chat_extras_view.py:42`).
pub fn clean_context(raw: Value) -> Result<Value, String> {
    answer(unlone(raw).and_then(|r| context_of(&r)))
}

/// Port of `context_text` (`src/meshpipeline/application/chat_extras_view.py:55`).
pub fn context_text(ctx: Value) -> Result<Value, String> {
    answer(unlone(ctx).and_then(|c| context_words(&c)))
}

/// Port of `clean_card` (`src/meshpipeline/application/chat_extras_view.py:75`).
pub fn clean_card(card: Value) -> Result<Value, String> {
    answer(unlone(card).and_then(|c| card_of(&c)))
}

/// Port of `step_words` (`src/meshpipeline/application/chat_extras_view.py:96`).
///
/// `tool` defaults to `""` in the source.
pub fn step_words(doing: Value, tool: Option<Value>) -> Result<Value, String> {
    let got = carried([doing, tool.unwrap_or_else(|| json!(""))]);
    answer(got.and_then(|[d, t]| words_of(&d, &t).map(Value::String)))
}

/// Port of `clean_view` (`src/meshpipeline/application/chat_extras_view.py:116`).
pub fn clean_view(view: Value) -> Result<Value, String> {
    answer(unlone(view).map(|v| view_of(&v)))
}

/// Port of `step_to_add` (`src/meshpipeline/application/chat_extras_view.py:131`).
///
/// `tool` defaults to `""` in the source.
pub fn step_to_add(steps: Value, doing: Value, tool: Option<Value>) -> Result<Value, String> {
    let got = carried([steps, doing, tool.unwrap_or_else(|| json!(""))]);
    answer(got.and_then(|[s, d, t]| step_for(&s, &d, &t).map(Value::String)))
}

/// Port of `asked_of` (`src/meshpipeline/application/chat_extras_view.py:140`).
pub fn asked_of(question: Value, choices: Option<Value>) -> Result<Value, String> {
    let got = carried([question, choices.unwrap_or_default()]);
    answer(got.and_then(|[q, c]| asked(&q, &c)))
}

/// Port of `answered_of` (`src/meshpipeline/application/chat_extras_view.py:149`).
pub fn answered_of(rec: Value, ans: Value) -> Result<Value, String> {
    answer(carried([rec, ans]).and_then(|[r, a]| answered(&r, &a)))
}

/// Port of `reply_extras` (`src/meshpipeline/application/chat_extras_view.py:158`).
pub fn reply_extras(rec: Value, ans: Value) -> Result<Value, String> {
    answer(carried([rec, ans]).and_then(|[r, a]| extras(&r, &a)))
}

/// Port of `ended_in_order` (`src/meshpipeline/application/chat_extras_view.py:173`).
pub fn ended_in_order(rows: Value) -> Result<Value, String> {
    answer(unlone(rows).and_then(|r| ended(&r)))
}

/// Port of `stop_keys` (`src/meshpipeline/application/chat_extras_view.py:179`).
pub fn stop_keys(owed_row: Value, rows: Value) -> Result<Value, String> {
    answer(carried([owed_row, rows]).and_then(|[o, r]| stopping(&o, &r)))
}

/// Port of `reply_keys` (`src/meshpipeline/application/chat_extras_view.py:189`).
pub fn reply_keys(messages: Value) -> Result<Value, String> {
    let sorted = |m: Value| -> R<Value> {
        let mut keys = keys_of(&iterate(&m)?)?;
        keys.sort_by(|a, b| a.chars().map(point).cmp(b.chars().map(point)));
        Ok(json!(keys))
    };
    answer(unlone(messages).and_then(sorted))
}

/// Port of `decorated` (`src/meshpipeline/application/chat_extras_view.py:194`).
pub fn decorated(
    messages: Value,
    contexts: Value,
    loose: Value,
    extras_of: Value,
) -> Result<Value, String> {
    let got = carried([messages, contexts, loose, extras_of]);
    answer(got.and_then(|[m, c, l, e]| decorate(&m, &c, &l, &e)))
}
