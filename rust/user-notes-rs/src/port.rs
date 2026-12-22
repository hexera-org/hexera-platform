//! The Rust port of `src/meshpipeline/contracts/user_notes.py`: the user's own notes for a run - how a conversation's
//! messages become notes, how stored notes are cleaned, merged and shown to each step, and the result's lines. The time
//! is given (`at`), and so is what the readers said of each turn (`capture_at`); the workspace's files stay Python.

#![forbid(unsafe_code)]

use std::sync::OnceLock;

use engine_text_rs::port::{compile, found, translate};
use fancy_regex::Regex;
use ground_plane_rs::port::{digit, iterate, type_name};
use measured_setup_rs::port::{float, float_caught};
use patch_names_rs::port::casefold;
pub use said_kind_rs::port::capital;
use said_kind_rs::port::{asks, get};
use serde_json::{Map, Value, json};
use turn_rs::port::carry::{call, out_err, relone, unlone};
use turn_rs::port::str_or_empty;

const QUESTION: &str = concat!(
    "Anything specific about this simulation? For example, a region that needs finer cells, a ",
    "layer count, an element type, or a solver you'll use. A spec can be pasted too; none is needed."
);
const SOURCE_CHAT: &str = "chat";
/// `SYSTEM_LEADS`, and the mark the browser is told for each (`CHECK_MARKS`).
const SYSTEM_LEADS: [(&str, &str); 2] = [
    ("GEOMETRY CHECK (confirmed by the user):", "confirmed"),
    ("GEOMETRY CHECK (drawing your part):", "drawing"),
];
const SYSTEM_TURN: &str = "I confirmed the geometry check. Go on.";
const MAX_NOTE_CHARS: usize = 20_000;
const PROMPT_CHARS: i64 = 8_000;
const ATTACHED_TEXT_MAX: usize = 40_000;
const MAX_ANSWERS_CHARS: usize = 300;
const MAX_COUNTS_BEFORE: usize = 6;
/// The names in `CONSUMERS`: who reads the notes.
const CONSUMERS: &str = "intake builder_workspace builder_model fea_ai fea_part_sizes mesh_requirements \
    flow_2d_parts reviewer delivery chat";
const ATTACHMENT_KEYS: &str = "id kind name mime bytes pages chars cut width height text";
const FACE_KEYS: &str = "id label sig";
const MARK_KINDS: &str = "finer coarser size quality layers look even smooth words";
const SKIP: &str = concat!(
    r"^(?:no|nope|nah|none|nothing|n/?a|skip|not really|all good|no notes?|nothing specific|",
    r"nothing else|no thanks?|no thank you|that'?s all|that'?s it|no that'?s (?:all|it)|",
    r"nothing thanks?|none thanks?|no (?:go ahead|proceed|continue|carry on|all good)|",
    r"no nothing(?: specific| else)?|go ahead|go on|carry on|proceed|continue|ok|okay|fine)",
    r"[.! ]*$"
);
const COUNT_SAID: &str = concat!(
    r"(?<![\w.,])(\d{1,3}(?:,\d{3})+|\d+(?:\.\d+)?)\s*(k|thousand|m|mio|million)?[\s-]*",
    r"(?:tet(?:rahedral)?\s+|hex(?:ahedral)?\s+|solid\s+|mesh\s+)?(?:elements?|cells?)\b"
);
const ASKS_SIZE: &str = concat!(
    r"\d\s*(?:mm|cm|m|µm|um|in|inch(?:es)?|millimet\w*|k|m)?\s*(?:elements?|cells?|nodes?)\b|",
    r"\d(?:\.\d+)?\s*(?:mm|cm|µm|um|millimet\w*)\b"
);
const INTERNAL: &str =
    r"\b(?:face|body|solid|shell|edge|part|id|zone|mid)_\d+\b|\bfeature id\b|\bzone id\b";
const GUIDANCE: &str = concat!(
    "Use them as GUIDANCE for how to mesh: where something in them fits a setting you control ",
    "(a region to refine, a layer count, an element type, a size or budget), use it within that ",
    "setting's limits. They are not acceptance criteria. Loads, supports, materials, time ",
    "histories and the outputs they want are solver settings - nothing to do in the mesh. What ",
    "you cannot do (for example removing holes from the CAD) you leave and carry on: a note never ",
    "stops or fails the mesh. Never invent a value the user did not give."
);
const COUNTS_BEFORE_MARK: &str = "[the application's message just before this one named these cell counts (not the user's words): ";

macro_rules! pattern {
    ($name:ident, $text:expr) => {
        fn $name() -> &'static Regex {
            static R: OnceLock<Regex> = OnceLock::new();
            R.get_or_init(|| compile(&$text))
        }
    };
}
pattern!(skip, SKIP);
pattern!(count_said, translate(COUNT_SAID, true));
pattern!(asks_size, micro(&translate(ASKS_SIZE, true)));
pattern!(internal, translate(INTERNAL, true));

/// Under re.IGNORECASE a micro sign is also the Greek mu, small or capital.
fn micro(pattern: &str) -> String {
    pattern.replace('µ', "[µμΜ]")
}

// ------------------------------------------------------------------------------------------------
// Python's values

fn space(c: char) -> bool {
    c.is_whitespace() || ('\u{1C}'..='\u{1F}').contains(&c)
}

fn truthy(v: &Value) -> Result<bool, String> {
    Ok(vocabulary_rs::port::truthy(v))
}

/// `str(v)`.
fn py_str(v: &Value) -> Result<String, String> {
    match v {
        Value::String(s) => Ok(s.clone()),
        v => {
            let list = str_or_empty(&json!([v]))?;
            Ok(list[1..list.len() - 1].to_owned())
        }
    }
}

/// `text[:n]`.
fn head(text: &str, n: usize) -> String {
    text.chars().take(n).collect()
}

/// `" ".join(text.split())`.
fn joined(text: &str) -> String {
    let words: Vec<&str> = text.split(space).filter(|w| !w.is_empty()).collect();
    words.join(" ")
}

/// `v.get(key)` on a mapping, None for a key it does not have; `v` is known to be one.
fn at(v: &Value, key: &str) -> Value {
    get(v, key).flatten().cloned().unwrap_or_default()
}

/// `str(v.get(key) or "")`.
fn text_at(v: &Value, key: &str) -> Result<String, String> {
    str_or_empty(&at(v, key))
}

fn mapping(v: &Value) -> bool {
    get(v, "").is_some()
}

/// `raw or ()`, iterated.
fn items(raw: &Value) -> Result<Vec<Value>, String> {
    if truthy(raw)? {
        iterate(raw)
    } else {
        Ok(Vec::new())
    }
}

/// `text[:limit]` for any limit.
fn cut(text: &str, limit: i64) -> String {
    let n = i64::try_from(text.chars().count()).unwrap_or(i64::MAX);
    let keep = if limit < 0 {
        n.saturating_add(limit)
    } else {
        limit
    };
    head(text, usize::try_from(keep).unwrap_or(0))
}

/// A float as the bindings carry it.
fn num(x: f64) -> Value {
    match x {
        x if x.is_infinite() => json!({ "$num": if x > 0.0 { "Infinity" } else { "-Infinity" } }),
        x if x == 0.0 && x.is_sign_negative() => json!({ "$num": "-0" }),
        x => json!(x),
    }
}

/// `int(x)` of a finite float.
fn int(x: f64) -> Value {
    let digits = format!("{:.0}", x.trunc());
    digits
        .parse::<i64>()
        .map_or_else(|_| json!({ "$int": digits }), |n| json!(n))
}

fn is_list(v: &Value) -> bool {
    matches!(type_name(v), "list" | "tuple")
}

/// An export's answer for the bindings: each lone surrogate it carried back as Python's own.
trait Back {
    fn back(self) -> Self;
}

impl Back for Value {
    fn back(self) -> Self {
        relone(self)
    }
}

impl Back for bool {
    fn back(self) -> Self {
        self
    }
}

impl Back for f64 {
    fn back(self) -> Self {
        self
    }
}

impl<T: Back> Back for Vec<T> {
    fn back(self) -> Self {
        self.into_iter().map(Back::back).collect()
    }
}

impl<T: Back> Back for Option<T> {
    fn back(self) -> Self {
        self.map(Back::back)
    }
}

/// An export's call, as turn-rs's `carry` makes one: its arguments with their lone surrogates carried, `f` run on
/// them, its answer or error with them given back as Python's own, and nothing it carried outliving it. Another port
/// calls the `_plain` functions instead, which take its values as they are.
fn export<const N: usize, T: Back>(
    mut args: [Value; N],
    f: impl FnOnce([Value; N]) -> Result<T, String>,
) -> Result<T, String> {
    let _call = call();
    for v in &mut args {
        *v = unlone(std::mem::take(v)).map_err(out_err)?;
    }
    f(args).map(Back::back).map_err(out_err)
}

// ------------------------------------------------------------------------------------------------
// capture (NOTE-1)

fn reader(consumer: &str) -> Result<(), String> {
    if CONSUMERS.split(' ').any(|c| c == consumer) {
        return Ok(());
    }
    let said = py_str(&json!([consumer]))?;
    let said = format!(
        "{} is not a declared user-notes consumer",
        &said[1..said.len() - 1]
    );
    let shown = py_str(&json!([said]))?;
    Err(format!("KeyError: {}", &shown[1..shown.len() - 1]))
}

/// `_norm`.
fn norm(v: &Value) -> Result<String, String> {
    Ok(casefold(&joined(&str_or_empty(v)?)))
}

fn lead_of(text: &str) -> Option<(&'static str, &'static str)> {
    SYSTEM_LEADS
        .into_iter()
        .find(|(lead, _)| text.starts_with(lead))
}

/// Port of `system_written`: whether a text is the application's own, never the user's words.
pub fn system_written(text: Value) -> Result<bool, String> {
    export([text], |[t]| system_written_plain(t))
}

/// `system_written` of a value as it is.
pub fn system_written_plain(text: Value) -> Result<bool, String> {
    let text = str_or_empty(&text)?;
    Ok(
        lead_of(text.trim_start_matches(space)).is_some()
            || text.trim_matches(space) == SYSTEM_TURN,
    )
}

/// `without_lead` of a text.
fn unmarked(text: &str) -> String {
    let whole = text.trim_start_matches(space);
    let mut left = whole;
    while let Some((lead, _)) = lead_of(left) {
        left = left[lead.len()..].trim_start_matches(space);
    }
    if left.len() == whole.len() {
        return text.to_owned();
    }
    capital(left)
}

/// Port of `without_lead`: a text with the application's own leads taken off its start.
pub fn without_lead(text: Value) -> Result<Value, String> {
    export([text], |[t]| Ok(json!(unmarked(&str_or_empty(&t)?))))
}

/// `_own`: the conversation as the user and the assistant said it, each message with whether it is the user's and its
/// words.
fn own(messages: &Value) -> Result<Vec<(Value, bool, String)>, String> {
    let mut out = Vec::new();
    for m in items(messages)? {
        if !mapping(&m) || truthy(&at(&m, "_synthetic"))? {
            continue;
        }
        let user = match at(&m, "role").as_str() {
            Some("user") => true,
            Some("assistant") => false,
            _ => continue,
        };
        if user && system_written_plain(at(&m, "content"))? {
            continue;
        }
        let text = text_at(&m, "content")?;
        out.push((m, user, text));
    }
    Ok(out)
}

/// `_OLD_QUESTIONS`: the question as conversations stored before 20 Dec asked it.
const OLD_QUESTION: &str = concat!(
    "Anything specific about this simulation we should know? For example, a region that ",
    "needs finer cells, a layer count, an element type, or a solver you'll use. You can ",
    "paste a spec. Say 'no' to skip."
);

fn is_question(text: &str) -> bool {
    [QUESTION, OLD_QUESTION].contains(&text.trim_matches(space))
}

/// Port of `asked`: whether the application already asked its question in this conversation.
pub fn asked(messages: Value) -> Result<bool, String> {
    export([messages], |[m]| {
        Ok(own(&m)?
            .iter()
            .any(|(_, user, text)| !user && is_question(text)))
    })
}

/// `answer`: (user turn, the user's words) answering the question.
fn answered(own: &[(Value, bool, String)]) -> Option<(usize, &str)> {
    let (mut turn, mut seen) = (0, false);
    for (_, user, text) in own {
        if *user {
            turn += 1;
            if seen {
                return Some((turn, text));
            }
        } else {
            seen |= is_question(text);
        }
    }
    None
}

/// Port of `answer`.
pub fn answer(messages: Value) -> Result<Option<Value>, String> {
    export([messages], |[m]| {
        Ok(answered(&own(&m)?).map(|(turn, text)| json!({ "$tuple": [turn, text] })))
    })
}

/// Port of `answers_now`: whether the user's latest message answers the question.
pub fn answers_now(messages: Value) -> Result<bool, String> {
    export([messages], |[m]| {
        Ok(matches!(own(&m)?.as_slice(), [.., (_, _, before), (_, true, _)] if is_question(before)))
    })
}

/// `is_skip` of a text.
fn skips(text: &str) -> bool {
    let low = casefold(text).replace('’', "'");
    let words: Vec<&str> = low
        .split(|c: char| space(c) || c == ',')
        .filter(|w| !w.is_empty())
        .collect();
    !words.is_empty() && found(skip(), &words.join(" "))
}

/// Port of `is_skip`: whether an answer to the question says there is nothing to add.
pub fn is_skip(text: Value) -> Result<bool, String> {
    export([text], |[t]| Ok(skips(&str_or_empty(&t)?)))
}

/// `_rows`: the rows with an id, kept only with `keys`.
fn rows(raw: &Value, keys: &str) -> Result<Vec<Value>, String> {
    let mut out = Vec::new();
    for r in items(raw)? {
        if !mapping(&r) || text_at(&r, "id")?.is_empty() {
            continue;
        }
        let mut row = Map::new();
        for k in keys.split(' ') {
            match get(&r, k).flatten() {
                Some(v) if k == "text" => {
                    let text = head(&str_or_empty(v)?, ATTACHED_TEXT_MAX);
                    if !text.is_empty() {
                        row.insert(k.to_owned(), json!(text));
                    }
                }
                Some(v) => {
                    row.insert(k.to_owned(), v.clone());
                }
                None => {}
            }
        }
        out.push(Value::Object(row));
    }
    Ok(out)
}

/// `carried`: the attachments and faces a stored note or message carries, cleaned.
fn carries(note: &Value) -> Result<Map<String, Value>, String> {
    let mut out = Map::new();
    if mapping(note) {
        for (key, keys) in [("attachments", ATTACHMENT_KEYS), ("faces", FACE_KEYS)] {
            let rows = rows(&at(note, key), keys)?;
            if !rows.is_empty() {
                out.insert(key.to_owned(), json!(rows));
            }
        }
    }
    Ok(out)
}

/// Port of `carried`.
pub fn carried(note: Value) -> Result<Value, String> {
    export([note], |[n]| carries(&n).map(Value::Object))
}

/// `shown`: what a note or message carries, as the browser may see it.
fn shows(note: &Value) -> Result<Map<String, Value>, String> {
    let mut out = carries(note)?;
    if let Some(Value::Array(rows)) = out.get_mut("attachments") {
        for row in rows.iter_mut().filter_map(Value::as_object_mut) {
            row.shift_remove("text");
        }
    }
    Ok(out)
}

/// Port of `shown`.
pub fn shown(note: Value) -> Result<Value, String> {
    export([note], |[n]| shows(&n).map(Value::Object))
}

/// Port of `check_mark`: which of the app's marks a text begins with, as the browser is told it.
pub fn check_mark(text: Value) -> Result<Value, String> {
    export([text], |[t]| Ok(json!(mark_name(&str_or_empty(&t)?))))
}

fn mark_name(text: &str) -> &'static str {
    lead_of(text.trim_start_matches(space)).map_or("", |(_, name)| name)
}

/// Port of `for_browser`: one stored chat message as the browser receives it.
pub fn for_browser(message: Value) -> Result<Value, String> {
    export([message], |[m]| for_browser_plain(m))
}

fn for_browser_plain(message: Value) -> Result<Value, String> {
    if !mapping(&message) {
        return Ok(message);
    }
    let mut new = Map::new();
    if at(&message, "role") == "assistant" {
        let text = text_at(&message, "content")?;
        let plain = unmarked(&text);
        if plain != text {
            new.insert("content".to_owned(), json!(plain));
            new.insert("check_mark".to_owned(), json!(mark_name(&text)));
        }
    }
    if truthy(&at(&message, "attachments"))? {
        new.extend(shows(&message)?);
    }
    if new.is_empty() {
        return Ok(message);
    }
    let whole = ground_plane_rs::port::dict(&message);
    let mut out = whole
        .cloned()
        .ok_or("NotImplementedError: a message with keys other than str")?;
    out.extend(new);
    Ok(Value::Object(out))
}

/// `_num`: a finite float, or None. An int past a float's range is Python's OverflowError.
fn finite(v: &Value) -> Result<Option<f64>, String> {
    Ok(float_caught(v)?.filter(|f| f.is_finite()))
}

/// `_ask`: what one mark asks.
fn ask(raw: &Value) -> Result<Option<Value>, String> {
    if !mapping(raw) {
        return Ok(None);
    }
    let kind = text_at(raw, "kind")?;
    if !MARK_KINDS.split(' ').any(|k| k == kind) {
        return Ok(None);
    }
    let mut out = Map::new();
    out.insert("kind".to_owned(), json!(kind));
    for k in ["factor", "size_mm", "first_mm", "first_factor"] {
        if let Some(v) = finite(&at(raw, k))?.filter(|v| *v > 0.0) {
            out.insert(k.to_owned(), num(v));
        }
    }
    for k in ["layers", "layers_more"] {
        if let Some(v) = finite(&at(raw, k))?.filter(|v| v.fract() == 0.0 && v.abs() <= 60.0) {
            out.insert(k.to_owned(), int(v));
        }
    }
    for k in ["metric", "words", "source", "by", "understood", "intent"] {
        let said = text_at(raw, k)?;
        if !said.is_empty() {
            let most = if matches!(k, "words" | "understood") {
                MAX_NOTE_CHARS
            } else {
                40
            };
            out.insert(k.to_owned(), json!(head(&said, most)));
        }
    }
    if truthy(&at(raw, "cannot"))? {
        out.insert("cannot".to_owned(), json!(true));
    }
    let mut also = Vec::new();
    for x in items(&at(raw, "also"))? {
        also.extend(ask(&x)?);
    }
    also.truncate(4);
    if !also.is_empty() {
        out.insert("also".to_owned(), json!(also));
    }
    Ok(Some(Value::Object(out)))
}

/// The first three of a list of three numbers or more; `whole`: every one of its items is read.
fn three(v: &Value, whole: bool) -> Result<Option<Vec<Value>>, String> {
    let all = if is_list(v) { iterate(v)? } else { Vec::new() };
    if all.len() < 3 {
        return Ok(None);
    }
    let mut read = Vec::new();
    for x in all.iter().take(if whole { all.len() } else { 3 }) {
        let x = finite(x)?;
        if x.is_none() && !whole {
            return Ok(None);
        }
        read.push(x.map(num));
    }
    Ok(read.into_iter().take(3).collect())
}

/// `_mark`: the mark a note was made from, or None.
fn mark(raw: &Value) -> Result<Option<Value>, String> {
    if !mapping(raw) {
        return Ok(None);
    }
    let Some(centre) = three(&at(raw, "center_m"), true)? else {
        return Ok(None);
    };
    let ordinal = int(finite(&at(raw, "ordinal"))?.unwrap_or(0.0));
    let radius = finite(&at(raw, "radius_m"))?
        .filter(|r| *r > 0.0)
        .unwrap_or(0.0);
    let mut out = Map::new();
    out.insert("ordinal".to_owned(), ordinal);
    out.insert("center_m".to_owned(), json!(centre));
    out.insert("radius_m".to_owned(), num(radius));
    if let Some(normal) = three(&at(raw, "normal"), false)? {
        out.insert("normal".to_owned(), json!(normal));
    }
    if let Some(ask) = ask(&at(raw, "ask"))? {
        out.insert("ask".to_owned(), ask);
    }
    if truthy(&at(raw, "picked"))? {
        out.insert("picked".to_owned(), json!(true));
    }
    Ok(Some(Value::Object(out)))
}

/// Port of `mark_of`: the mark a note was made from, or None.
pub fn mark_of(note: Value) -> Result<Option<Value>, String> {
    export([note], |[n]| match mapping(&n) {
        true => mark(&at(&n, "mark")),
        false => Ok(None),
    })
}

/// Port of `counts_said`: the cell or element counts a text names, each once, in order.
pub fn counts_said(text: Value) -> Result<Vec<f64>, String> {
    export([text], |[t]| counts_said_plain(t))
}

fn counts_said_plain(text: Value) -> Result<Vec<f64>, String> {
    let text = str_or_empty(&text)?;
    let mut out = Vec::new();
    for m in count_said().captures_iter(&text).filter_map(Result::ok) {
        let group = |i| m.get(i).map_or("", |g| g.as_str());
        let times = match group(2).to_lowercase().as_str() {
            "k" | "thousand" => 1e3,
            "m" | "mio" | "million" => 1e6,
            _ => 1.0,
        };
        let Some(v) = float(&json!(group(1).replace(',', ""))).map(|v| v * times) else {
            continue;
        };
        if v >= 1000.0 && !out.contains(&v) {
            out.push(v);
        }
    }
    out.truncate(MAX_COUNTS_BEFORE);
    Ok(out)
}

/// `_answers`, `_change_of`, `_mark` and `_counts_before` of a note, as its own keys.
fn beside(
    answers: &Value,
    change_of: &Value,
    marked: &Value,
    counts: &Value,
) -> Result<Map<String, Value>, String> {
    let mut out = Map::new();
    let words = head(&joined(&str_or_empty(answers)?), MAX_ANSWERS_CHARS);
    let job = head(str_or_empty(change_of)?.trim_matches(space), 64);
    for (key, text) in [("answers", words), ("change_of", job)] {
        if !text.is_empty() {
            out.insert(key.to_owned(), json!(text));
        }
    }
    if let Some(mark) = mark(marked)? {
        out.insert("mark".to_owned(), mark);
    }
    let mut got = Vec::new();
    for v in items(counts)? {
        if matches!(type_name(&v), "int" | "float") {
            // `v >= 1000` first: only a count, never a deep negative, can be past a float's range; NaN is no count
            let below = str_or_empty(&v)?.starts_with('-');
            let v = if below { None } else { float_caught(&v)? };
            got.extend(v.filter(|v| *v >= 1000.0).map(num));
        }
    }
    got.truncate(MAX_COUNTS_BEFORE);
    if !got.is_empty() {
        out.insert("counts_before".to_owned(), json!(got));
    }
    Ok(out)
}

/// Port of `make_at`: one note, the user's words exactly as typed, with what they attached, picked and marked.
#[expect(clippy::too_many_arguments, reason = "the original's parameters")]
pub fn make_at(
    text: String,
    source: String,
    turn: Option<i64>,
    at: String,
    attachments: Option<Value>,
    faces: Option<Value>,
    answers: String,
    change_of: String,
    mark: Option<Value>,
    counts_before: Option<Value>,
) -> Result<Value, String> {
    let [files, faces, mark, counts] =
        [attachments, faces, mark, counts_before].map(Option::unwrap_or_default);
    export([files, faces, mark, counts], |[a, f, m, c]| {
        let held = (text, source, turn, at, answers, change_of);
        make_at_plain(held, &a, &f, &m, &c)
    })
}

/// `make_at` of values as they are: (text, source, turn, at, answers, change_of), then what it carries and marks.
fn make_at_plain(
    (text, source, turn, at, answers, change_of): (
        String,
        String,
        Option<i64>,
        String,
        String,
        String,
    ),
    attachments: &Value,
    faces: &Value,
    mark: &Value,
    counts_before: &Value,
) -> Result<Value, String> {
    let mut out = Map::new();
    out.insert("text".to_owned(), json!(head(&text, MAX_NOTE_CHARS)));
    out.insert("source".to_owned(), json!(source));
    out.insert("turn".to_owned(), json!(turn));
    out.insert("at".to_owned(), json!(at));
    out.extend(carries(&json!({
        "attachments": items(attachments)?, "faces": items(faces)?,
    }))?);
    out.extend(beside(
        &json!(answers),
        &json!(change_of),
        mark,
        counts_before,
    )?);
    Ok(Value::Object(out))
}

/// Port of `said`: the words a note stands for, its own and the earlier ones its click answers.
pub fn said(note: Value) -> Result<Value, String> {
    export([note], |[n]| said_plain(n).map(Value::from))
}

/// `said` of a value as it is.
pub fn said_plain(note: Value) -> Result<String, String> {
    if !mapping(&note) {
        return Ok(String::new());
    }
    let (text, answers) = (text_at(&note, "text")?, text_at(&note, "answers")?);
    Ok(if answers.is_empty() {
        text
    } else {
        format!("{text} {answers}").trim_matches(space).to_owned()
    })
}

/// Port of `clicked_among`: whether a message is one offered button's own words.
pub fn clicked_among(text: Value, choices: Value) -> Result<bool, String> {
    export([text, choices], |[t, c]| clicked_among_plain(t, c))
}

/// `clicked_among` of values as they are.
pub fn clicked_among_plain(text: Value, choices: Value) -> Result<bool, String> {
    let said = norm(&text)?;
    if said.is_empty() {
        return Ok(false);
    }
    for c in iterate(&choices)?.iter().filter(|c| mapping(c)) {
        if [norm(&at(c, "send"))?, norm(&at(c, "label"))?].contains(&said) {
            return Ok(true);
        }
    }
    Ok(false)
}

/// The user's own turns: (the message, their words, what the assistant said last before them).
fn turns_of(own: &[(Value, bool, String)]) -> Vec<(&Value, &str, &str)> {
    let (mut turns, mut before) = (Vec::new(), "");
    for (m, user, text) in own {
        if *user {
            turns.push((m, text.as_str(), before));
        } else {
            before = text;
        }
    }
    turns
}

/// Port of `user_turns`.
pub fn user_turns(messages: Value) -> Result<Vec<Value>, String> {
    export([messages], |[m]| {
        let own = own(&m)?;
        let pair = |(_, text, before): (&Value, &str, &str)| json!({ "$tuple": [text, before] });
        Ok(turns_of(&own).into_iter().map(pair).collect())
    })
}

/// `str.isdigit()` for one character: a decimal digit, or one of Unicode 15.0's other digits.
pub fn is_digit(c: char) -> bool {
    digit(c).is_some()
        || matches!(c, '\u{B2}'..='\u{B3}' | '\u{B9}' | '\u{1369}'..='\u{1371}' | '\u{19DA}' | '\u{2070}' | '\u{2074}'..='\u{2079}' | '\u{2080}'..='\u{2089}' | '\u{2460}'..='\u{2468}' | '\u{2474}'..='\u{247C}' | '\u{2488}'..='\u{2490}' | '\u{24EA}' | '\u{24F5}'..='\u{24FD}' | '\u{24FF}' | '\u{2776}'..='\u{277E}' | '\u{2780}'..='\u{2788}' | '\u{278A}'..='\u{2792}' | '\u{10A40}'..='\u{10A43}' | '\u{10E60}'..='\u{10E68}' | '\u{11052}'..='\u{1105A}' | '\u{1F100}'..='\u{1F10A}')
}

/// `told[key]`: what the readers said of a turn.
fn reading(told: &Value, key: &str) -> Result<Value, String> {
    match get(told, key) {
        Some(v) => v.cloned().ok_or_else(|| format!("KeyError: '{key}'")),
        None => Err(match type_name(told) {
            "str" => "TypeError: string indices must be integers, not 'str'".into(),
            t @ ("list" | "tuple") => {
                format!("TypeError: {t} indices must be integers or slices, not str")
            }
            t => format!("TypeError: '{t}' object is not subscriptable"),
        }),
    }
}

/// Port of `capture_at`: the conversation's notes, and the quotes that matched no message of the user's.
pub fn capture_at(
    messages: Value,
    quotes: Value,
    turns: Value,
    at: String,
) -> Result<Value, String> {
    export([messages, quotes, turns], |[m, q, t]| {
        capture_at_plain(&m, &q, &t, &at)
    })
}

fn capture_at_plain(
    messages: &Value,
    quotes: &Value,
    turns: &Value,
    at: &str,
) -> Result<Value, String> {
    let own = own(messages)?;
    let (said, told) = (turns_of(&own), iterate(turns)?);
    let (mut clicks, mut picked) = (Vec::new(), std::collections::BTreeMap::new());
    for (i, ((_, text, _), told)) in said.iter().zip(&told).enumerate() {
        let is = |key: &str| truthy(&reading(told, key)?);
        let route = is("route")?;
        let mut more = route && is("asks_more")?;
        if i == 0 && !route && !reading(told, "asks_more")?.is_null() {
            more = is("asks_more")? || found(asks_size(), text);
        }
        if more {
            picked.insert(i, *text);
        }
        if is("clicked")? || (route && !more && !text.chars().any(is_digit)) {
            clicks.push(i);
        }
    }
    if said.len() != told.len() {
        let which = if told.len() < said.len() {
            "shorter"
        } else {
            "longer"
        };
        return Err(format!(
            "ValueError: zip() argument 2 is {which} than argument 1"
        ));
    }
    let mut files = Vec::new();
    for (m, _, _) in &said {
        files.push(carries(m)?);
    }
    if let Some((turn, text)) = answered(&own)
        && !text.chars().all(space)
        && !skips(text)
        && !clicks.contains(&(turn - 1))
    {
        picked.insert(turn - 1, text);
    }
    let mut unmatched = Vec::new();
    let mut normed = Vec::new();
    for (_, text, _) in &said {
        normed.push(norm(&json!(text))?);
    }
    for q in items(quotes)? {
        let quote = norm(&q)?;
        if quote.is_empty() {
            continue;
        }
        match normed.iter().position(|text| text.contains(&quote)) {
            None => unmatched.push(py_str(&q)?),
            Some(i) if !skips(said[i].1) && !clicks.contains(&i) => {
                picked.insert(i, said[i].1);
            }
            Some(_) => {}
        }
    }
    for (i, (_, text, _)) in said.iter().enumerate() {
        if !files[i].is_empty() && !clicks.contains(&i) {
            picked.entry(i).or_insert(text);
        }
    }
    let mut notes = Vec::new();
    for (i, text) in picked {
        let files = &files[i];
        if !asks(reading(&told[i], "kind")?)? && !files.contains_key("attachments") {
            continue;
        }
        let counts: Vec<Value> = counts_said_plain(json!(said[i].2))?
            .into_iter()
            .map(num)
            .collect();
        let turn = i64::try_from(i + 1).ok();
        let held = (
            text.to_owned(),
            SOURCE_CHAT.to_owned(),
            turn,
            at.to_owned(),
            String::new(),
            String::new(),
        );
        let file = |key: &str| files.get(key).cloned().unwrap_or_default();
        notes.push(make_at_plain(
            held,
            &file("attachments"),
            &file("faces"),
            &Value::Null,
            &json!(counts),
        )?);
    }
    Ok(json!({ "$tuple": [notes, unmatched] }))
}

/// `clean`: stored notes as notes, their ids numbered; each as its map, its id first.
fn cleaned(raw: &Value) -> Result<Vec<Map<String, Value>>, String> {
    let mut out = Vec::new();
    for n in items(raw)?.iter().filter(|n| mapping(n)) {
        let text = text_at(n, "text")?;
        let files = carries(n)?;
        let marked = at(n, "mark");
        if text.chars().all(space) && files.is_empty() && mark(&marked)?.is_none() {
            continue;
        }
        let source = text_at(n, "source")?;
        let turn = Some(at(n, "turn")).filter(|t| matches!(type_name(t), "int" | "bool"));
        let mut note = Map::new();
        note.insert("id".to_owned(), json!(format!("n{}", out.len() + 1)));
        note.insert("text".to_owned(), json!(head(&text, MAX_NOTE_CHARS)));
        note.insert(
            "source".to_owned(),
            json!(if source.is_empty() {
                SOURCE_CHAT
            } else {
                &source
            }),
        );
        note.insert("turn".to_owned(), json!(turn));
        note.insert("at".to_owned(), json!(text_at(n, "at")?));
        note.extend(files);
        note.extend(beside(
            &at(n, "answers"),
            &at(n, "change_of"),
            &marked,
            &at(n, "counts_before"),
        )?);
        out.push(note);
    }
    Ok(out)
}

/// Port of `clean`.
pub fn clean(raw: Value) -> Result<Vec<Value>, String> {
    export([raw], |[r]| clean_plain(&r))
}

fn clean_plain(raw: &Value) -> Result<Vec<Value>, String> {
    Ok(cleaned(raw)?.into_iter().map(Value::Object).collect())
}

/// A cleaned note's text under `key`, "" for none.
fn field<'n>(note: &'n Map<String, Value>, key: &str) -> &'n str {
    note.get(key).and_then(Value::as_str).unwrap_or_default()
}

fn rows_of<'n>(note: &'n Map<String, Value>, key: &str) -> &'n [Value] {
    note.get(key)
        .and_then(Value::as_array)
        .map_or(&[], Vec::as_slice)
}

/// Port of `merge`: the notes so far, then each new one not already among them.
pub fn merge(existing: Value, new: Value) -> Result<Vec<Value>, String> {
    export([existing, new], |[e, n]| merge_plain(&e, &n))
}

fn merge_plain(existing: &Value, new: &Value) -> Result<Vec<Value>, String> {
    let (mut out, mut seen) = (Vec::new(), Vec::new());
    for n in cleaned(existing)?.into_iter().chain(cleaned(new)?) {
        // a turn is an int, or a bool that counts as one
        let turn = match &n["turn"] {
            _ if n["source"] != SOURCE_CHAT => Value::Null,
            Value::Bool(b) => json!(i64::from(*b)),
            t => t.clone(),
        };
        let ids = |key: &str| {
            rows_of(&n, key)
                .iter()
                .map(|r| text_at(r, "id"))
                .collect::<Result<Vec<_>, _>>()
        };
        let marked = n
            .get("mark")
            .map(|m| (m["ordinal"].clone(), n.get("change_of").cloned()));
        let key = (
            n["source"].clone(),
            turn,
            norm(&n["text"])?,
            ids("attachments")?,
            ids("faces")?,
            marked,
        );
        if !seen.contains(&key) {
            seen.push(key);
            out.push(Value::Object(n));
        }
    }
    clean_plain(&json!(out))
}

// ------------------------------------------------------------------------------------------------
// reading them (NOTE-2)

/// `_where`: where a note was given.
fn given(note: &Map<String, Value>) -> Result<String, String> {
    Ok(match field(note, "source") {
        "console" => "typed in the notes box".to_owned(),
        "settings" => "the team's meshing standard, from settings".to_owned(),
        "team_settings" => concat!(
            "your team's saved meshing settings - guidance for every run; where this run's own notes below say ",
            "otherwise, the run's notes win"
        )
        .to_owned(),
        _ if truthy(&note["turn"])? => format!("said in the chat, message {}", py_str(&note["turn"])?),
        _ => "said in the chat".to_owned(),
    })
}

/// Port of `own_notes`: the notes that are the user's own words.
pub fn own_notes(notes: Value) -> Result<Vec<Value>, String> {
    export([notes], |[n]| own_notes_plain(n))
}

/// `own_notes` of a value as it is.
pub fn own_notes_plain(notes: Value) -> Result<Vec<Value>, String> {
    let mut own = Vec::new();
    for n in clean_plain(&notes)? {
        if !system_written_plain(at(&n, "text"))? {
            own.push(n);
        }
    }
    clean_plain(&json!(own))
}

/// `f"{int(v):,}"`.
fn with_commas(v: &Value) -> Result<String, String> {
    let v = float(v).unwrap_or(0.0);
    if v.is_infinite() {
        return Err("OverflowError: cannot convert float infinity to integer".into());
    }
    let digits = format!("{:.0}", v.trunc());
    let first = (digits.len() + 2) % 3 + 1;
    let mut out = digits[..first].to_owned();
    for group in digits.as_bytes()[first..].chunks(3) {
        out.push(',');
        out.extend(group.iter().map(|b| char::from(*b)));
    }
    Ok(out)
}

/// `_carried_lines`: under a note's words, the files attached and the faces picked with it.
fn carried_lines(note: &Map<String, Value>) -> Result<String, String> {
    let mut lines = Vec::new();
    for a in rows_of(note, "attachments") {
        let name = at(a, "name");
        let name = py_str(&if truthy(&name)? { name } else { at(a, "id") })?;
        let text = text_at(a, "text")?;
        let text = if text.is_empty() {
            text
        } else {
            format!("\n(the file's text - the user's own words)\n<<<\n{text}\n>>>")
        };
        lines.push(format!("[attached: {name}]{text}"));
    }
    let mut faces = Vec::new();
    for f in rows_of(note, "faces") {
        let (id, label) = (py_str(&at(f, "id"))?, text_at(f, "label")?);
        faces.push(if label.is_empty() {
            id
        } else {
            format!("{id} ({label})")
        });
    }
    if !faces.is_empty() {
        lines.push(format!("[picked on the model: {}]", faces.join(", ")));
    }
    let answers = field(note, "answers");
    if !answers.is_empty() {
        lines.push(format!(
            "[this click answers the user's earlier words: “{answers}”]"
        ));
    }
    let counts = rows_of(note, "counts_before");
    if !counts.is_empty() {
        let said: Vec<String> = counts.iter().map(with_commas).collect::<Result<_, _>>()?;
        lines.push(format!("{COUNTS_BEFORE_MARK}{}]", said.join(", ")));
    }
    Ok(lines.into_iter().map(|line| format!("\n{line}")).collect())
}

/// Port of `render`: the notes as a model reads them, each verbatim between markers.
pub fn render(notes: Value, limit: Option<i64>) -> Result<Value, String> {
    export([notes], |[n]| render_plain(n, limit).map(Value::from))
}

/// `render` of a value as it is.
pub fn render_plain(notes: Value, limit: Option<i64>) -> Result<String, String> {
    let mut all = Vec::new();
    for n in cleaned(&notes)? {
        let (id, text) = (field(&n, "id"), field(&n, "text"));
        all.push(format!(
            "[{id}] ({})\n<<<\n{text}\n>>>{}",
            given(&n)?,
            carried_lines(&n)?
        ));
    }
    let text = all.join("\n\n");
    let long = |l: &i64| i64::try_from(text.chars().count()).is_ok_and(|n| n > *l);
    Ok(match limit.filter(long).filter(|_| !text.is_empty()) {
        Some(l) => cut(&text, l) + "\n... (cut here; the full notes are in user_notes.txt)",
        None => text,
    })
}

/// A block of the notes between its lead and its end, "" with no notes.
fn block(
    notes: Value,
    consumer: &str,
    limit: Option<i64>,
    lead: &str,
    end: &str,
) -> Result<String, String> {
    reader(consumer)?;
    let text = render_plain(notes, Some(limit.unwrap_or(PROMPT_CHARS)))?;
    Ok(if text.is_empty() {
        text
    } else {
        [lead, &text, end].concat()
    })
}

/// Port of `prompt_block`: the notes block a step's prompt carries.
pub fn prompt_block(notes: Value, consumer: String, limit: Option<i64>) -> Result<Value, String> {
    let lead = "THE USER'S OWN NOTES - word for word, as they typed them:\n";
    let end = format!("\n\n{GUIDANCE}");
    export([notes], |[n]| {
        block(n, &consumer, limit, lead, &end).map(Value::from)
    })
}

/// Port of `context_block`: the notes for a step that judges, as context and never a criterion.
pub fn context_block(notes: Value, consumer: String, limit: Option<i64>) -> Result<Value, String> {
    let lead = concat!(
        "THE USER'S OWN NOTES (CONTEXT ONLY - not acceptance criteria). Word for word, what the ",
        "user said about their simulation; the builder used them as guidance:\n"
    );
    let end = concat!(
        "\n\nRead them to understand what matters to this user. Never fail an axis, ask for a ",
        "rebuild or call the mesh the wrong problem because something in a note was not done - ",
        "a note is never a requirement you judge against. You may mention one in a finding as ",
        "context."
    );
    export([notes], |[n]| {
        block(n, &consumer, limit, lead, end).map(Value::from)
    })
}

/// Port of `chat_block`: the notes for the step that talks to the user about their run.
pub fn chat_block(notes: Value, consumer: String, limit: Option<i64>) -> Result<Value, String> {
    export([notes], |[n]| {
        chat_block_plain(n, consumer, limit).map(Value::from)
    })
}

/// `chat_block` of a value as it is.
pub fn chat_block_plain(
    notes: Value,
    consumer: String,
    limit: Option<i64>,
) -> Result<String, String> {
    let lead = concat!(
        "THE USER'S OWN NOTES - word for word, as they typed them. They are part of what the user ",
        "asked for, and every step that builds the mesh is given them as guidance:\n"
    );
    let end = concat!(
        "\n\nWhen the user asks what the mesh will do about something a note mentions (a region ",
        "to refine, a layer count, a hole, a fillet), say what the note asks and that the steps ",
        "that build the mesh are given it; never say the requirements do not mention it. A note ",
        "is guidance, not a promise: do not claim a size or a count the note does not give."
    );
    block(notes, &consumer, limit, lead, end)
}

// ------------------------------------------------------------------------------------------------
// the result's line

/// Port of `says_internal_ids`: whether a remark names the CAD's own ids or internal ids.
pub fn says_internal_ids(text: Value) -> Result<bool, String> {
    export([text], |[t]| Ok(found(internal(), &str_or_empty(&t)?)))
}

/// Port of `given_remark`: the result's line when no step said what it did with the notes.
pub fn given_remark(engines: Value) -> Result<Value, String> {
    export([engines], |[e]| given_remark_plain(&e).map(Value::from))
}

fn given_remark_plain(engines: &Value) -> Result<String, String> {
    let mut seen: Vec<String> = Vec::new();
    for e in items(engines)? {
        let name = str_or_empty(&e)?.trim_matches(space).to_owned();
        if !name.is_empty() && !seen.contains(&name) {
            seen.push(name);
        }
    }
    Ok(if seen.len() > 1 {
        let all = seen.join(", then ");
        format!(
            "they went to every attempt of this run ({all}); no step reported a specific change for them."
        )
    } else {
        "they were used to build this mesh; no separate change was reported for them.".to_owned()
    })
}

/// Port of `result_lines`: the result's "From your notes" lines, one per remark.
pub fn result_lines(remarks: Value, consumer: String) -> Result<Vec<Value>, String> {
    export([remarks], |[r]| result_lines_plain(&r, &consumer))
}

fn result_lines_plain(remarks: &Value, consumer: &str) -> Result<Vec<Value>, String> {
    reader(consumer)?;
    let mut out = Vec::new();
    for r in items(remarks)? {
        let said = py_str(&r)?;
        let said = said.trim_matches(space);
        let own = [
            "From your ",
            "From the plan you accepted:",
            "Default",
            "Our default",
        ];
        if own.iter().any(|lead| said.starts_with(lead)) {
            out.push(json!(said));
        } else if !said.is_empty() {
            out.push(json!(format!("From your notes: {said}")));
        }
    }
    Ok(out)
}

/// Python's values as the ports read them, shared (first written for card-rules-rs and card-view-rs): `v.get(key)`,
/// `str(v)`, `int(v or n)`, `{**v, ...}`, `for x in v`, `v[key]`, `a, b = x`, and an export's arguments and answer with
/// lone surrogates carried (turn-rs's `carry`).
pub mod py {
    use num_bigint::BigInt;
    use serde_json::{Value, json};
    use turn_rs::port::carry::{answer, unlone};
    use turn_rs::port::dicts::{dict_value, items_of, iterate};
    use turn_rs::port::{at, equal, number, py_int, py_str, str_or_empty};
    use vocabulary_rs::port::truthy;

    pub type R<T> = Result<T, String>;
    pub type Pairs = Vec<(Value, Value)>;

    /// An argument as the port carries it (`None` when it was not given), or with its default.
    pub fn arg(v: Option<Value>) -> R<Value> {
        unlone(v.unwrap_or_default())
    }

    pub fn arg_or(v: Option<Value>, default: Value) -> R<Value> {
        unlone(v.unwrap_or(default))
    }

    /// A port's answer for the bindings: lone surrogates back as Python's own.
    pub fn go(got: R<Value>) -> R<Value> {
        answer(got)
    }

    /// Python's type name.
    pub fn kind(v: &Value) -> &'static str {
        ground_plane_rs::port::type_name(v)
    }

    pub fn is_number(v: &Value) -> bool {
        matches!(kind(v), "int" | "float" | "bool")
    }

    /// `v.get(key)`.
    pub fn get(v: &Value, key: &str) -> R<Value> {
        at(v, key)
    }

    /// `str.strip()` and `" ".join(s.split())`.
    pub fn strip(s: &str) -> &str {
        s.trim_matches(display_names_rs::port::py_space)
    }

    pub fn words(s: &str) -> String {
        s.split(display_names_rs::port::py_space)
            .filter(|w| !w.is_empty())
            .collect::<Vec<_>>()
            .join(" ")
    }

    /// `v == "text"`.
    pub fn is(v: &Value, text: &str) -> bool {
        v.as_str() == Some(text)
    }

    /// `v.get(key) in words`.
    pub fn among(v: &Value, key: &str, words: &[&str]) -> R<bool> {
        let got = get(v, key)?;
        Ok(words.iter().any(|w| is(&got, w)))
    }

    /// `str(v)` and `str(v or "")`.
    pub fn text(v: &Value) -> R<String> {
        py_str(v)
    }

    pub fn text_or(v: &Value) -> R<String> {
        str_or_empty(v)
    }

    /// `int(v or default)`.
    pub fn int_or(v: &Value, default: i64) -> R<BigInt> {
        if truthy(v) {
            py_int(v)
        } else {
            Ok(BigInt::from(default))
        }
    }

    /// `float(v or 0.0)`.
    pub fn float_or0(v: &Value) -> R<f64> {
        if truthy(v) { number(v) } else { Ok(0.0) }
    }

    /// `now - x` for a number `now`: Python's float of an int, or its TypeError.
    pub fn minus(now: &Value, x: f64) -> R<f64> {
        match is_number(now) {
            true => Ok(number(now)? - x),
            false => Err(format!(
                "TypeError: unsupported operand type(s) for -: '{}' and 'float'",
                kind(now)
            )),
        }
    }

    /// `{**v}`: a mapping's items, or Python's TypeError.
    pub fn spread(v: &Value) -> R<Pairs> {
        items_of(v).ok_or_else(|| format!("TypeError: '{}' object is not a mapping", kind(v)))
    }

    /// `{**row, key: x, ...}`, less the keys in `drop`.
    pub fn with(row: &Value, drop: &[&str], set: Vec<(&str, Value)>) -> R<Value> {
        let mut p: Pairs = spread(row)?
            .into_iter()
            .filter(|(k, _)| !drop.iter().any(|d| is(k, d)))
            .collect();
        for (key, x) in set {
            match p.iter_mut().find(|(k, _)| is(k, key)) {
                Some(slot) => slot.1 = x,
                None => p.push((json!(key), x)),
            }
        }
        Ok(dict_value(p))
    }

    /// `for x in v` and `for x in v or []`, or Python's TypeError.
    pub fn each(v: &Value) -> R<Vec<Value>> {
        iterate(v).ok_or_else(|| format!("TypeError: '{}' object is not iterable", kind(v)))
    }

    pub fn each_or(v: &Value) -> R<Vec<Value>> {
        if truthy(v) { each(v) } else { Ok(Vec::new()) }
    }

    /// `for a, b in v`: each item unpacked into two, or Python's error.
    pub fn pairs_of(v: &Value) -> R<Vec<(Value, Value)>> {
        let mut out = Vec::new();
        for item in each(v)? {
            let got = iterate(&item).ok_or_else(|| {
                format!(
                    "TypeError: cannot unpack non-iterable {} object",
                    kind(&item)
                )
            })?;
            match got.len() {
                2 => out.push((got[0].clone(), got[1].clone())),
                n if n > 2 => {
                    return Err("ValueError: too many values to unpack (expected 2)".into());
                }
                n => {
                    return Err(format!(
                        "ValueError: not enough values to unpack (expected 2, got {n})"
                    ));
                }
            }
        }
        Ok(out)
    }

    /// `v[key]`: a dict's value, or a sequence's item at an int; Python's error otherwise.
    pub fn subscript(v: &Value, key: &Value) -> R<Value> {
        let (k, t) = (kind(v), kind(key));
        if k == "dict" {
            let found = items_of(v)
                .unwrap_or_default()
                .into_iter()
                .find(|(x, _)| is_number(x) == is_number(key) && equal(x, key));
            let shown = || str_or_empty(&json!([key])).map(|l| l[1..l.len() - 1].to_owned());
            return found
                .map(|(_, x)| x)
                .ok_or_else(|| shown().map_or_else(|e| e, |s| format!("KeyError: {s}")));
        }
        let items = match k {
            "str" | "list" | "tuple" | "bytes" => iterate(v).unwrap_or_default(),
            _ => return Err(format!("TypeError: '{k}' object is not subscriptable")),
        };
        let at = match (t, k) {
            ("int" | "bool", _) => py_int(key)?,
            (_, "str") => {
                return Err(format!(
                    "TypeError: string indices must be integers, not '{t}'"
                ));
            }
            (_, "bytes") => {
                return Err(format!(
                    "TypeError: byte indices must be integers or slices, not {t}"
                ));
            }
            _ => {
                return Err(format!(
                    "TypeError: {k} indices must be integers or slices, not {t}"
                ));
            }
        };
        let at = if at < BigInt::from(0) {
            at + items.len()
        } else {
            at
        };
        let found = usize::try_from(at).ok().and_then(|i| items.get(i).cloned());
        let named = match k {
            "str" => "string ",
            "bytes" => "",
            _ => k,
        };
        found.ok_or_else(|| {
            format!(
                "IndexError: {named}{}index out of range",
                if k == "list" || k == "tuple" { " " } else { "" }
            )
        })
    }
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn python_values_as_the_ports_read_them() {
        use py::*;
        let row = json!({"a": 1, "b": [1, 2]});
        assert_eq!(
            with(&row, &["a"], vec![("c", json!(2))]).unwrap(),
            json!({"b": [1, 2], "c": 2})
        );
        assert_eq!(subscript(&row, &json!("z")).unwrap_err(), "KeyError: 'z'");
        assert_eq!(subscript(&json!([1, 2]), &json!(-1)).unwrap(), json!(2));
        assert_eq!(
            subscript(&json!("ab"), &json!(5)).unwrap_err(),
            "IndexError: string index out of range"
        );
        assert_eq!(
            subscript(&json!([1]), &json!("k")).unwrap_err(),
            "TypeError: list indices must be integers or slices, not str"
        );
        assert_eq!(
            pairs_of(&json!([[1, 2], [3]])).unwrap_err(),
            "ValueError: not enough values to unpack (expected 2, got 1)"
        );
        assert_eq!(
            minus(&json!("x"), 1.0).unwrap_err(),
            "TypeError: unsupported operand type(s) for -: 'str' and 'float'"
        );
        // a carried lone surrogate inside a container is written as Python writes it, not as its stand-in
        let half = arg(Some(json!({"$utf16": [0xd83d]}))).unwrap();
        assert_eq!(text_or(&json!([half])).unwrap(), r"['\ud83d']");
        let key = subscript(&json!({"k": 1}), &json!({"$tuple": [half]}));
        assert_eq!(key.unwrap_err(), r"KeyError: ('\ud83d',)");
        assert_eq!(go(Ok(json!(0))), Ok(json!(0)));
        assert_eq!(text_or(&json!(["\u{10f83d}"])).unwrap(), r"['\U0010f83d']");
    }

    #[test]
    fn a_question_is_no_note_and_an_answer_is_kept_as_typed() {
        let said = json!([
            {"role": "assistant", "content": QUESTION},
            {"role": "user", "content": "Use  2 mm on the bore"},
            {"role": "user", "content": "how fine is that?"},
        ]);
        let turn =
            |kind: &str| json!({"clicked": false, "route": false, "asks_more": null, "kind": kind});
        let turns = json!([turn("ask"), turn("question")]);
        let got = capture_at(said, json!(["HOW fine", "never said"]), turns, "t".into()).unwrap();
        let note = json!({"text": "Use  2 mm on the bore", "source": "chat", "turn": 1, "at": "t"});
        assert_eq!(got, json!({"$tuple": [[note], ["never said"]]}));
    }

    #[test]
    fn the_apps_mark_is_taken_off_and_a_count_is_read() {
        let marked = format!("{} {} the bracket", SYSTEM_LEADS[0].0, SYSTEM_LEADS[1].0);
        assert_eq!(without_lead(json!(marked)), Ok(json!("The bracket")));
        assert_eq!(
            counts_said(json!("about 800,000 elements, or 1.2 million cells")),
            Ok(vec![800_000.0, 1_200_000.0])
        );
        assert_eq!(with_commas(&json!(1_234_567.9)).as_deref(), Ok("1,234,567"));
    }

    #[test]
    fn a_lone_surrogate_in_a_container_is_carried() {
        let half = json!({"$utf16": [0xd83d]});
        assert_eq!(without_lead(json!([half])), Ok(json!(r"['\ud83d']")));
        let note = json!({"text": [half, "keep it"], "answers": ""});
        assert_eq!(said(note), Ok(json!(r"['\ud83d', 'keep it']")));
        assert_eq!(
            said(json!({"text": half})),
            Ok(json!({"$codepoints": [0xd83d]}))
        );
        // nothing carried outlives the call
        assert!(!turn_rs::port::carry::carrying());
    }
}
