//! The Rust port of `src/meshpipeline/agents/intake/flow.py`: the intake's standard questionnaire read back from a
//! conversation - which step each message is, the analysis and the flow conditions the user gave, what is due next, the
//! line an off-script answer closes with, and who does what this turn. Reading the stored check stays Python.

#![forbid(unsafe_code)]

use std::sync::OnceLock;

use engine_text_rs::port::{compile, found as finds, translate};
use fancy_regex::Regex;
use flow_conditions_rs::port::{FLUIDS, SPEED, WALL_FUNCTIONS, WALL_RESOLVED};
use flow_kind_rs::port::{answer, answer_reading_data, words_reading_data};
use geometry_declaration_rs::port as stage;
use ground_plane_rs::port::iterate;
use purpose_map_rs::port as purpose;
use said_kind_rs::port::{Words, fold, get};
use serde_json::{Value, json};
use unit_clarification_rs::port::lower;
use vocabulary_rs::port::{str_or_empty, truthy};

const EXTERNAL_LEAD: &str = "For the flow around it, I've assumed";
const INTERNAL_LEAD: &str = "For the flow through it, I've assumed";
const EXTERNAL_TAKEN: &str = "For the flow around it, I'm using";
const INTERNAL_TAKEN: &str = "For the flow through it, I'm using";
const LEADS: [&str; 6] = [
    EXTERNAL_LEAD,
    INTERNAL_LEAD,
    EXTERNAL_TAKEN,
    INTERNAL_TAKEN,
    "What flows around it, and how fast?",
    "What flows through it, and how fast?",
];
/// `CONDITIONS_CHOICES`: a button says what its click sends.
pub const CONDITIONS_CHOICES: [&str; 2] = ["OK", "Resolve the wall (y⁺ ≈ 1)"];
/// What a press of each earlier through-or-around button sent.
const FLOW_KIND_SENDS: [&str; 2] = [
    "The flow goes through the inside",
    "The flow goes around the outside",
];
/// `FLOW_KIND_ASKED`: the through-or-around question, now and as it was.
const FLOW_KIND_ASKED: [&str; 2] = [
    "Is the flow through it or around it?",
    "Is the flow through the inside or around the outside?",
];
const PURPOSE_QUESTIONS: [&str; 2] = [
    concat!(
        "Is this about cooling something with air or liquid, or about heat moving ",
        "through a solid part?"
    ),
    concat!(
        "Is this about a fluid flowing through or around the part (CFD), or about the ",
        "part's own strength, stress or vibration (FEA)?"
    ),
];
const PURPOSE_SENDS: [&str; 4] = [
    "A fluid flowing through or around the part (CFD)",
    "The part's strength, stress or vibration (FEA)",
    "Cooling with air or liquid",
    "Heat moving through a solid part",
];
const ANALYSIS_QUESTION: &str = "What will you analyze?";
const ANALYSIS_KEYS: [&str; 7] = [
    "static",
    "modal",
    "buckling",
    "thermal",
    "nonlinear",
    "impact",
    "fatigue",
];
const STAGE_CONTINUE: &str = "I confirmed the geometry check. Go on.";
const GREETINGS: [&str; 2] = [
    "Got your part. Say what you need, or click faces or bodies on it and tell me what to do with them.",
    "Geometry received. What are you meshing this for?",
];
const DRAWING_MARK: &str = "GEOMETRY CHECK (drawing your part):";
const CONFIRMED_MARK: &str = "GEOMETRY CHECK (confirmed by the user):";
const READING_FIRST_SAID: &str =
    "Reading your last requirement first; the run starts as soon as it's read.";
const PLAN_LINE: &str =
    "Here's the plan. Tell me any mesh requirements here, then press Proceed on the card.";
const REPAIR_PLAN_LINE: &str = "Here's the repair plan. Press Proceed on the card to start it.";
/// The plan step's shorter lines: the one go question, now and as it was, and what answers a wait, an OK and a go.
const PLAN_SAID: [&str; 5] = [
    "To start the mesh, press Proceed on the card.",
    "Start the mesh now?",
    "OK, I won't start yet. Tell me when you're ready, or add anything else you want first.",
    "OK, I'll keep those. Press Proceed when you're ready.",
    "Press Proceed on the card to start it.",
];
const NOTHING_CHANGED: &str = "Nothing in the setup changed with your last message.";
const ASKS: &str =
    r"^\s*(what|why|how|which|when|where|who|can|could|does|do|is|are|will|should|would)\b";
const FLOW_CASE: &str =
    r"input_kind (body-surface|fluid-domain|solid-body); the fluid flows (through|around) it\.";
const PLANNABLE: &str = r"The fluid travels along [+-][xyz]\.|; the fluid flows through it\.";
pub const RESOLVED: &str = concat!(
    r"y\s*\+?\s*⁺?\s*(?:≈|~|=|of|below|under|<=?|around)?\s*1\b|resolve(?:d)? (?:the )?wall|wall[- ]resolved|",
    r"low[- ]re\b|no wall functions"
);
pub const FUNCTIONS: &str = r"wall functions?|y\s*\+?\s*⁺?\s*(?:≈|~|=|of)?\s*30";
pub const OK_WORDS: &str = concat!(
    r"^\s*(ok|okay|yes|yep|fine|sure|sounds good|looks good|go ahead|that'?s fine|correct|default|",
    r"use (?:the )?defaults?)\b[.! ]*$"
);
pub const GO_ANSWER: &str = concat!(
    r"^\s*(?:proceed|go|go on|go ahead|continue|carry on|next|ok|okay|yes|yep|sure|fine|default|",
    r"(?:use )?(?:the )?defaults?|whatever|any|skip|you (?:choose|pick|decide))\s*[.!]*\s*$"
);
pub const SPECIFIC_WORDS: &str = concat!(
    r"\d|\b(mm|cm|metres?|meters?|inch|element|elements|mesh|size|sizes|refine\w*|finer|coarser|layers?|",
    r"fixed|fix|load\w*|support\w*|material|steel|alumin\w*|solver|nastran|abaqus|ansys|calculix|femap|",
    r"fluent|openfoam|star-?ccm\+?|bolt\w*|holes?|fillets?|contact|bonded|second[- ]order|first[- ]order|",
    r"quadratic|linear|hex\w*|tet\w*|prism|wake|bend|gap|cells?|turbulen\w*|k-?(?:omega|epsilon|ω|ε)|sst)\b"
);
const TEMPERATURE: &str =
    r"-?\d+(?:[.,]\d+)?\s*(?:°\s*[CFK]|º\s*[CFK]|deg\w*(?:\s*[CF]\b)?|celsius|fahrenheit|kelvin)";
const BARE_NUMBER: &str = r"\d+(?:[.,]\d+)?";
const KEEP: &str = concat!(
    r"^\s*(ok|okay|fine|sounds good|looks good|that'?s fine|correct|default|use (?:the )?defaults?|",
    r"keep (?:it|them|that|those|the defaults?))\b[.! ]*$"
);

/// Whether a pattern of this module is in a text, re.IGNORECASE; compiled once.
macro_rules! rx {
    ($pattern:ident) => {{
        static R: OnceLock<Words> = OnceLock::new();
        R.get_or_init(|| Words::new($pattern))
    }};
}

/// The same for a pattern that tells capitals apart.
macro_rules! exact {
    ($pattern:ident, $text:expr) => {{
        static R: OnceLock<Regex> = OnceLock::new();
        finds(
            R.get_or_init(|| compile(&translate($pattern, false))),
            $text,
        )
    }};
}

// ------------------------------------------------------------------------------------------------
// Python's values

fn space(c: char) -> bool {
    c.is_whitespace() || ('\u{1C}'..='\u{1F}').contains(&c)
}

/// `str(v or "").strip()`.
fn text_of(v: &Value) -> Result<String, String> {
    Ok(str_or_empty(v)?.trim_matches(space).to_owned())
}

/// `str(m.get("content") or "")`.
fn content(m: &Value) -> Result<String, String> {
    str_or_empty(get(m, "content").flatten().unwrap_or(&Value::Null))
}

fn role(m: &Value) -> &str {
    get(m, "role")
        .flatten()
        .and_then(Value::as_str)
        .unwrap_or_default()
}

/// `[m for m in messages or () if isinstance(m, dict)]`.
fn dicts(messages: &Value) -> Result<Vec<Value>, String> {
    let all = if truthy(messages) {
        iterate(messages)?
    } else {
        Vec::new()
    };
    Ok(all.into_iter().filter(|m| get(m, "").is_some()).collect())
}

fn joined(text: &str) -> String {
    let words: Vec<&str> = text.split(space).filter(|w| !w.is_empty()).collect();
    words.join(" ")
}

/// A set of strs, as the bindings carry it.
fn set(all: Vec<String>) -> Value {
    json!({ "$set": all })
}

fn some(messages: &[Value]) -> Option<Value> {
    Some(json!(messages))
}

/// The conversation without its last message.
fn before_last(messages: &[Value]) -> &[Value] {
    &messages[..messages.len().saturating_sub(1)]
}

// ------------------------------------------------------------------------------------------------
// the steps

/// Port of `conditions_question`: the flow-conditions question for this conversation, with its proposal.
pub fn conditions_question(messages: Value) -> Result<String, String> {
    let got = conditions(&dicts(&messages)?)?;
    let inside = got.kind == "internal";
    let lead = match (inside, got.said_fluid || got.said_speed) {
        (true, true) => INTERNAL_TAKEN,
        (true, false) => INTERNAL_LEAD,
        (false, true) => EXTERNAL_TAKEN,
        (false, false) => EXTERNAL_LEAD,
    };
    let inlet = if inside { " at the inlet" } else { "" };
    let wall = if got.resolved {
        WALL_RESOLVED
    } else {
        WALL_FUNCTIONS
    };
    let proposal = format!(" {} at {}{inlet}, with {wall}", got.fluid, got.speed);
    Ok([lead, &proposal, " - OK, or tell me what to change."].concat())
}

/// `is_conditions_question` of a stripped text.
fn asks_conditions(t: &str) -> bool {
    LEADS
        .iter()
        .any(|lead| t.starts_with(lead) || t.contains(&format!("\n\n{lead}")))
}

/// Port of `is_conditions_question`.
pub fn is_conditions_question(text: Value) -> Result<bool, String> {
    Ok(asks_conditions(&text_of(&text)?))
}

/// Port of `step_choices`: the buttons under a step this module asks, [] for any other reply.
pub fn step_choices(reply: Value) -> Result<Vec<Value>, String> {
    let button = |said: &str| json!({ "label": said, "send": said, "soon": false });
    let asked = asks_conditions(&text_of(&reply)?);
    Ok(CONDITIONS_CHOICES
        .into_iter()
        .filter(|_| asked)
        .map(button)
        .collect())
}

/// Port of `is_upload_greeting`: the upload's greeting, today's or an earlier one.
pub fn is_upload_greeting(text: Value) -> Result<bool, String> {
    Ok(GREETINGS.contains(&text_of(&text)?.as_str()))
}

/// `plan_line`: a "Repair CAD only" plan's never asks for mesh requirements.
fn plan_said(messages: &[Value], payload: &Value) -> Result<&'static str, String> {
    let goal = match get(payload, "repair_goal").flatten() {
        Some(goal) => lower(&text_of(goal)?),
        None => String::new(),
    };
    let standalone = match goal.as_str() {
        "standalone" => true,
        "meshing" | "off" => false,
        _ => only_repairs(messages)?,
    };
    Ok(if standalone {
        REPAIR_PLAN_LINE
    } else {
        PLAN_LINE
    })
}

/// Port of `plan_line`.
pub fn plan_line(messages: Option<Value>, payload: Option<Value>) -> Result<String, String> {
    let messages = dicts(&messages.unwrap_or_default())?;
    plan_said(&messages, &payload.unwrap_or_default()).map(str::to_owned)
}

/// `_ends_with` of a stripped text: the line alone, or closing a longer one.
fn ends_with(t: &str, line: &str) -> bool {
    let before = t.strip_suffix(line).filter(|_| !line.is_empty());
    before.is_some_and(|b| b.is_empty() || b.ends_with("\n\n"))
}

/// `_plan_lead`: the plan's own lead lines, what changed or a coming-soon note.
fn plan_lead(head: &str) -> Result<bool, String> {
    if head.is_empty() || head.starts_with("Changed from the ") || head.starts_with(NOTHING_CHANGED)
    {
        return Ok(true);
    }
    for key in ANALYSIS_KEYS {
        if purpose::coming_soon_note(key.to_owned())? == head {
            return Ok(true);
        }
    }
    Ok(false)
}

/// `step_of`: the step or steps one assistant message is.
fn step(text: &Value) -> Result<Vec<&'static str>, String> {
    let t = text_of(text)?;
    let t = t.as_str();
    if t.is_empty() {
        return Ok(Vec::new());
    }
    let alone = if GREETINGS.contains(&t) {
        "purpose"
    } else if t.starts_with(DRAWING_MARK) {
        "stage"
    } else if t.starts_with(CONFIRMED_MARK) {
        "confirmed"
    } else if t == READING_FIRST_SAID {
        "reading_notes"
    } else if PLAN_SAID.contains(&t) {
        "plan"
    } else if LEADS.iter().any(|lead| t.starts_with(lead)) {
        "flow_conditions"
    } else {
        ""
    };
    if !alone.is_empty() {
        return Ok(vec![alone]);
    }
    if asks_conditions(t) {
        return Ok(vec!["answer", "flow_conditions"]);
    }
    let lines = PURPOSE_QUESTIONS
        .map(|q| (q, "purpose_clarify"))
        .into_iter()
        .chain(FLOW_KIND_ASKED.map(|q| (q, "flow_kind")))
        .chain([
            (ANALYSIS_QUESTION, "analysis"),
            (PLAN_LINE, "plan"),
            (REPAIR_PLAN_LINE, "plan"),
        ]);
    for (line, step) in lines {
        if ends_with(t, line) {
            let head = t[..t.len() - line.len()].trim_matches(space);
            let whole = head.is_empty() || (step == "plan" && plan_lead(head)?);
            return Ok(if whole {
                vec![step]
            } else {
                vec!["answer", step]
            });
        }
    }
    Ok(vec!["answer"])
}

/// Port of `step_of`.
pub fn step_of(text: Value) -> Result<Value, String> {
    Ok(json!({ "$tuple": step(&text)? }))
}

fn declared(messages: &[Value]) -> Result<String, String> {
    for m in messages.iter().rev() {
        if stage::is_declaration(m.clone())? {
            return content(m);
        }
    }
    Ok(String::new())
}

/// Port of `latest_declaration`: the stage's latest declaration, "" when no part was confirmed.
pub fn latest_declaration(messages: Value) -> Result<String, String> {
    declared(&dicts(&messages)?)
}

/// `purpose_map.reading_for`, its fields.
fn purpose_of(messages: &[Value]) -> Result<Value, String> {
    purpose::reading_for_data(json!(messages))
}

/// Port of `route_of`: FEA or CFD, by the stage's declaration, else the words.
pub fn route_of(messages: Value) -> Result<String, String> {
    let messages = dicts(&messages)?;
    let fea = if declared(&messages)?.is_empty() {
        purpose_of(&messages)?["route"] == "fea"
    } else {
        stage::fea_declared(some(&messages))?
    };
    Ok(if fea { "fea" } else { "cfd" }.to_owned())
}

/// `read_messages`: each message with the steps it is, none for a user's.
fn read(messages: &Value) -> Result<Vec<(Value, Vec<&'static str>)>, String> {
    let (mut out, mut said) = (Vec::new(), String::new());
    for m in dicts(messages)? {
        if role(&m) != "assistant" {
            if role(&m) == "user" {
                said = content(&m)?;
            }
            out.push((m, Vec::new()));
            continue;
        }
        let words = content(&m)?;
        let mut got = step(&json!(words))?;
        if got == ["answer", "plan"] && !asks(&said) && !words.contains('?') {
            got = vec!["plan"];
        }
        out.push((m, got));
    }
    Ok(out)
}

/// Port of `read_messages`.
pub fn read_messages(messages: Value) -> Result<Vec<Value>, String> {
    let row = |(m, steps): (Value, Vec<&str>)| json!({ "$tuple": [m, { "$tuple": steps }] });
    Ok(read(&messages)?.into_iter().map(row).collect())
}

/// Port of `steps`: the conversation read back as steps, in order.
pub fn steps(messages: Value) -> Result<Vec<String>, String> {
    let all = read(&messages)?.into_iter().flat_map(|(_, steps)| steps);
    Ok(all.map(str::to_owned).collect())
}

// ------------------------------------------------------------------------------------------------
// the user's words

/// Port of `stage_continue`: what the stage's Proceed sends as the user's turn.
pub fn stage_continue() -> Result<String, String> {
    Ok(STAGE_CONTINUE.to_owned())
}

fn analysis_sends() -> Result<Vec<String>, String> {
    let choices = purpose::own_choices(ANALYSIS_QUESTION.to_owned())?.unwrap_or_default();
    choices.iter().map(|c| text_of(&c["send"])).collect()
}

/// Port of `analysis_buttons`.
pub fn analysis_buttons() -> Result<Value, String> {
    analysis_sends().map(set)
}

/// Port of `purpose_buttons`.
pub fn purpose_buttons() -> Result<Value, String> {
    Ok(set(PURPOSE_SENDS.map(str::to_owned).to_vec()))
}

fn is_step_button(t: &str) -> bool {
    CONDITIONS_CHOICES.contains(&t) || FLOW_KIND_SENDS.contains(&t)
}

/// Port of `step_buttons`.
pub fn step_buttons() -> Result<Value, String> {
    let all = CONDITIONS_CHOICES.into_iter().chain(FLOW_KIND_SENDS);
    Ok(set(all.map(str::to_owned).collect()))
}

/// `user_texts`: the user's own messages, stripped.
fn users(messages: &[Value]) -> Result<Vec<String>, String> {
    let mine = messages.iter().filter(|m| role(m) == "user");
    mine.map(|m| Ok(content(m)?.trim_matches(space).to_owned()))
        .collect()
}

/// Port of `user_texts`.
pub fn user_texts(messages: Value) -> Result<Vec<String>, String> {
    users(&dicts(&messages)?)
}

fn latest(messages: &[Value]) -> Result<String, String> {
    Ok(users(messages)?.pop().unwrap_or_default())
}

/// Port of `latest_user`.
pub fn latest_user(messages: Value) -> Result<String, String> {
    latest(&dicts(&messages)?)
}

/// `asks_something`: whether the user's message asks something.
fn asks(text: &str) -> bool {
    text.contains('?') || rx!(ASKS).found(&fold(text))
}

/// Port of `asks_something`.
pub fn asks_something(text: Value) -> Result<bool, String> {
    Ok(asks(&str_or_empty(&text)?))
}

/// `analysis_said`: the FEA analysis the user has given, or "".
fn analysis(messages: &[Value]) -> Result<String, String> {
    let mut picked = String::new();
    for said in users(messages)? {
        let button = PURPOSE_SENDS.contains(&said.as_str())
            || is_step_button(&said)
            || said == STAGE_CONTINUE;
        if button || asks(&said) {
            continue;
        }
        let got = purpose::analysis_of(said.clone())?;
        let own = |said: String| -> Result<bool, String> {
            Ok(answers_step(&said)? || purpose::named_analysis_data(said)?["analysis"] != "")
        };
        if !got.is_empty() && (picked.is_empty() || own(said)?) {
            picked = got;
        }
    }
    if picked.is_empty() && (defaulted(messages)? || stage::fea_declared(some(messages))?) {
        picked = "static".to_owned();
    }
    Ok(picked)
}

/// Port of `analysis_said`.
pub fn analysis_said(messages: Value) -> Result<String, String> {
    analysis(&dicts(&messages)?)
}

/// `analysis_defaulted`: the open analysis question was answered with a go and nothing else.
fn defaulted(messages: &[Value]) -> Result<bool, String> {
    let (mut asked, mut took) = (false, false);
    for m in messages {
        let text = content(m)?;
        let text = text.trim_matches(space);
        if role(m) == "assistant" && text.ends_with(ANALYSIS_QUESTION) {
            asked = true;
        } else if role(m) == "user" && asked {
            if !purpose::analysis_of(text.to_owned())?.is_empty() && !asks(text) {
                return Ok(false);
            }
            took |= rx!(GO_ANSWER).found(&fold(text)) || text == STAGE_CONTINUE;
        }
    }
    Ok(took)
}

/// Port of `analysis_defaulted`.
pub fn analysis_defaulted(messages: Value) -> Result<bool, String> {
    defaulted(&dicts(&messages)?)
}

/// `plain_step_answer`: only the answer to a standard step, nothing else for the model to read.
fn answers_step(text: &str) -> Result<bool, String> {
    let t = joined(text);
    if t.is_empty() {
        return Ok(false);
    }
    if t == STAGE_CONTINUE || is_step_button(&t) || analysis_sends()?.contains(&t) {
        return Ok(true);
    }
    const WORD: &str = r"[\w'-]+";
    const DIGIT: &str = r"\d";
    let folded = fold(&t);
    Ok(!purpose::analysis_of(t.clone())?.is_empty()
        && rx!(WORD).spans(&folded).len() <= 4
        && !t.contains('?')
        && !rx!(DIGIT).found(&folded))
}

/// Port of `plain_step_answer`.
pub fn plain_step_answer(text: Value) -> Result<bool, String> {
    answers_step(&str_or_empty(&text)?)
}

// ------------------------------------------------------------------------------------------------
// the CFD conditions

/// `flow_kind_of`: "internal" or "external" by the declaration, else the words; "" when nothing says.
fn kind_of(messages: &[Value]) -> Result<String, String> {
    let said = declared(messages)?;
    if said.contains("; the fluid flows through it.") {
        return Ok("internal".to_owned());
    }
    if said.contains("; the fluid flows around it.") {
        return Ok("external".to_owned());
    }
    str_or_empty(&purpose_of(messages)?["topology"])
}

/// Port of `flow_kind_of`.
pub fn flow_kind_of(messages: Value) -> Result<String, String> {
    kind_of(&dicts(&messages)?)
}

/// The CFD conditions as the user gave them, with the proposal for what they left.
struct Conditions {
    kind: String,
    fluid: String,
    speed: String,
    resolved: bool,
    said_fluid: bool,
    said_speed: bool,
    said_wall: bool,
    accepted: bool,
}

/// `_condition_words`: the user's messages that can carry conditions - no other step's button, no question.
pub fn condition_words(messages: &[Value]) -> Result<Vec<String>, String> {
    let other = analysis_sends()?;
    let mut out = users(messages)?;
    out.retain(|t| {
        let button = PURPOSE_SENDS.contains(&t.as_str()) || FLOW_KIND_SENDS.contains(&t.as_str());
        !button && !other.contains(t) && t != STAGE_CONTINUE && !asks(t)
    });
    Ok(out)
}

/// Whether folded words name a fluid, a speed or a wall treatment.
pub fn names_conditions(folded: &str) -> bool {
    let said = [rx!(FLUIDS), rx!(SPEED), rx!(RESOLVED), rx!(FUNCTIONS)];
    said.iter().any(|rx| rx.found(folded))
}

/// `flow_conditions`: the latest word on each wins.
fn conditions(messages: &[Value]) -> Result<Conditions, String> {
    let kind = kind_of(messages)?;
    let inside = kind == "internal";
    let mut out = Conditions {
        kind,
        fluid: if inside {
            "water at 20 °C"
        } else {
            "air at 20 °C"
        }
        .to_owned(),
        speed: if inside { "1 m/s" } else { "10 m/s" }.to_owned(),
        resolved: false,
        said_fluid: false,
        said_speed: false,
        said_wall: false,
        accepted: false,
    };
    for t in condition_words(messages)? {
        let folded = fold(&t);
        let part =
            |(from, to): (usize, usize)| t.chars().skip(from).take(to - from).collect::<String>();
        if let Some([_, Some(name), ..]) = rx!(FLUIDS).groups(&folded).first().map(Vec::as_slice) {
            let name = lower(&part(*name));
            let plain = name == "air" || name == "water";
            out.fluid = if plain {
                format!("{name} at 20 °C")
            } else {
                name
            };
            out.said_fluid = true;
        }
        if let Some(speed) = rx!(SPEED).spans(&folded).first() {
            out.speed = joined(&part(*speed));
            out.said_speed = true;
        }
        let resolved = rx!(RESOLVED).found(&folded);
        if resolved || rx!(FUNCTIONS).found(&folded) {
            (out.resolved, out.said_wall) = (resolved, true);
        }
        out.accepted |= rx!(OK_WORDS).found(&folded);
    }
    Ok(out)
}

/// Port of `flow_conditions`.
pub fn flow_conditions(messages: Value, answered_only: bool) -> Result<Value, String> {
    // the original takes it and reads it nowhere
    let _ = answered_only;
    let c = conditions(&dicts(&messages)?)?;
    Ok(json!({
        "fluid": c.fluid, "speed": c.speed, "wall": if c.resolved { "resolved" } else { "functions" },
        "said_fluid": c.said_fluid, "said_speed": c.said_speed, "said_wall": c.said_wall, "accepted": c.accepted,
    }))
}

/// `conditions_given`: the words give a flow condition, and ask nothing.
fn gives(text: &str) -> bool {
    let t = text.trim_matches(space);
    !t.is_empty() && !asks(t) && (t == CONDITIONS_CHOICES[1] || names_conditions(&fold(t)))
}

/// Port of `conditions_given`.
pub fn conditions_given(text: Value) -> Result<bool, String> {
    Ok(gives(&str_or_empty(&text)?))
}

/// `conditions_only`: flow conditions and nothing else for the model to read.
fn gives_only(text: &str) -> bool {
    if !gives(text) {
        return false;
    }
    let mut rest = fold(text);
    let parts = [
        rx!(TEMPERATURE),
        rx!(SPEED),
        rx!(FLUIDS),
        rx!(RESOLVED),
        rx!(FUNCTIONS),
        rx!(BARE_NUMBER),
    ];
    for part in parts {
        for (from, to) in part.spans(&rest).into_iter().rev() {
            rest.replace_range(from..to, " ");
        }
    }
    !rx!(SPECIFIC_WORDS).found(&rest)
}

/// Port of `conditions_only`.
pub fn conditions_only(text: Value) -> Result<bool, String> {
    Ok(gives_only(&str_or_empty(&text)?))
}

/// Port of `conditions_changed_at_plan`: words at the plan card of a CFD part that give flow conditions.
pub fn conditions_changed_at_plan(text: Value, messages: Value) -> Result<bool, String> {
    let messages = dicts(&messages)?;
    if !is_cfd(&messages)? {
        return Ok(false);
    }
    let t = str_or_empty(&text)?;
    if gives_only(&t) {
        return Ok(true);
    }
    let folded = fold(&t);
    let said = [rx!(SPEED), rx!(RESOLVED), rx!(FUNCTIONS)];
    Ok(open(before_last(&messages))? && gives(&t) && said.iter().any(|rx| rx.found(&folded)))
}

/// `conditions_asked`.
fn asked(messages: &[Value]) -> Result<bool, String> {
    for m in messages.iter().filter(|m| role(m) == "assistant") {
        if asks_conditions(content(m)?.trim_matches(space)) {
            return Ok(true);
        }
    }
    Ok(false)
}

/// Port of `conditions_asked`.
pub fn conditions_asked(messages: Value) -> Result<bool, String> {
    asked(&dicts(&messages)?)
}

fn open(messages: &[Value]) -> Result<bool, String> {
    Ok(asked(messages)? && !answered(messages)?)
}

/// Port of `conditions_open`: the conditions question was asked and nothing said since answers it.
pub fn conditions_open(messages: Value) -> Result<bool, String> {
    open(&dicts(&messages)?)
}

/// Port of `conditions_kept_at_plan`: "OK" to the conditions question standing under the plan.
pub fn conditions_kept_at_plan(text: Value, messages: Value) -> Result<bool, String> {
    let messages = dicts(&messages)?;
    Ok(is_cfd(&messages)?
        && open(before_last(&messages))?
        && rx!(KEEP).found(&fold(&text_of(&text)?)))
}

/// Port of `asked_after_plan`: whether the message before index `at` is the plan's.
pub fn asked_after_plan(messages: Value, at: i64) -> Result<bool, String> {
    let all = if truthy(&messages) {
        iterate(&messages)?
    } else {
        Vec::new()
    };
    let n = usize::try_from(at.unsigned_abs()).unwrap_or(usize::MAX);
    let end = if at < 0 {
        all.len().saturating_sub(n)
    } else {
        n.min(all.len())
    };
    match all[..end].iter().rev().find(|m| role(m) == "assistant") {
        Some(m) => Ok(ends_with(content(m)?.trim_matches(space), PLAN_LINE)),
        None => Ok(false),
    }
}

fn ask_after(messages: &[Value]) -> Result<bool, String> {
    Ok(is_cfd(messages)? && !only_repairs(messages)? && !asked(messages)? && !answered(messages)?)
}

/// Port of `conditions_ask_after_plan`: the conditions question follows this plan.
pub fn conditions_ask_after_plan(messages: Value) -> Result<bool, String> {
    ask_after(&dicts(&messages)?)
}

/// `conditions_answered`: the question was answered, or a fluid and its speed were named already.
fn answered(messages: &[Value]) -> Result<bool, String> {
    let mut asked = false;
    for m in messages {
        let text = content(m)?;
        let said = text.trim_matches(space);
        if role(m) == "assistant" && asks_conditions(said) {
            asked = true;
        } else if asked && role(m) == "user" && !asks(&text) && said != STAGE_CONTINUE {
            return Ok(true);
        }
    }
    let got = conditions(messages)?;
    Ok(got.said_fluid && got.said_speed)
}

/// Port of `conditions_answered`.
pub fn conditions_answered(messages: Value) -> Result<bool, String> {
    answered(&dicts(&messages)?)
}

/// Port of `conditions_due`: the flow-conditions question comes before any plan.
pub fn conditions_due(messages: Value) -> Result<bool, String> {
    let messages = dicts(&messages)?;
    Ok(ask_after(&messages)? && !plan_first(&messages)?)
}

/// `_plan_first`: the stage's own turn on a declaration the application can plan from.
fn plan_first(messages: &[Value]) -> Result<bool, String> {
    Ok(latest(messages)? == STAGE_CONTINUE && exact!(PLANNABLE, &declared(messages)?))
}

fn is_cfd(messages: &[Value]) -> Result<bool, String> {
    Ok(exact!(FLOW_CASE, &declared(messages)?))
}

/// Port of `cfd_declared`: a part confirmed on the flow stage for a flow through or around it.
pub fn cfd_declared(messages: Value) -> Result<bool, String> {
    is_cfd(&dicts(&messages)?)
}

// ------------------------------------------------------------------------------------------------
// the flow kind

/// `_flow_words` of `_short_answers_spelled_out`: the user's messages that can state a flow, a short answer right after
/// the question standing for the full words it means.
fn flow_words(messages: &Value) -> Result<Vec<String>, String> {
    let (mut asked, mut out) = (false, Vec::new());
    let other = analysis_sends()?;
    for m in dicts(messages)? {
        let said = content(&m)?;
        if role(&m) == "assistant" {
            asked = FLOW_KIND_ASKED.iter().any(|q| said.contains(q));
        }
        if role(&m) != "user" {
            continue;
        }
        let mut t = said.trim_matches(space).to_owned();
        if asked && words_reading_data(said.clone())?["tier"] != "said" {
            let short = answer_reading_data(said)?;
            if short["tier"] == "said" {
                t = FLOW_KIND_SENDS[usize::from(short["kind"] != "internal")].to_owned();
            }
        }
        asked = false;
        let skip = PURPOSE_SENDS.contains(&t.as_str()) || CONDITIONS_CHOICES.contains(&t.as_str());
        let skip = skip || other.contains(&t) || t == STAGE_CONTINUE || asks(&t);
        if FLOW_KIND_SENDS.contains(&t.as_str()) || !skip {
            out.push(t);
        }
    }
    Ok(out)
}

/// The record the naming wrote, when the facts hold one.
fn record_of(facts: &Value) -> Option<&Value> {
    get(facts, "flow_kind")
        .flatten()
        .filter(|r| get(r, "").is_some())
}

/// Port of `stated_flow_kind`: a flow the user stated, decided again over the same facts; None when none is stated.
pub fn stated_flow_kind(facts: Value, messages: Value) -> Result<Option<Value>, String> {
    let Some(record) = record_of(&facts) else {
        return Ok(None);
    };
    for text in flow_words(&messages)?.into_iter().rev() {
        if words_reading_data(text.clone())?["tier"] == "said" {
            return answer(record.clone(), facts.clone(), text).map(Some);
        }
    }
    Ok(None)
}

/// Port of `geometry_flow_kind`: the flow kind that stands for this conversation, {} before the naming has landed.
pub fn geometry_flow_kind(facts: Value, messages: Option<Value>) -> Result<Value, String> {
    let Some(record) = record_of(&facts).cloned() else {
        return Ok(json!({}));
    };
    let stated = stated_flow_kind(facts, messages.unwrap_or_default())?;
    Ok(stated.filter(truthy).unwrap_or(record))
}

/// `str(record.get(key) or "")`; Python's AttributeError for what is no mapping.
fn held(record: &Value, key: &str) -> Result<String, String> {
    let v = get(record, key).ok_or_else(|| {
        let kind = ground_plane_rs::port::type_name(record);
        format!("AttributeError: '{kind}' object has no attribute 'get'")
    })?;
    str_or_empty(v.unwrap_or(&Value::Null))
}

/// Port of `stage_flow`: what the stage's form takes from a record.
pub fn stage_flow(record: Value) -> Result<Value, String> {
    Ok(json!({ "flow": held(&record, "flow")?, "input_kind": held(&record, "input_kind")? }))
}

/// Port of `flow_kind_question_due`: the flow-kind step is next.
pub fn flow_kind_question_due(messages: Value, record: Value) -> Result<bool, String> {
    let messages = dicts(&messages)?;
    let is = |key: &str, want: &str| get(&record, key).flatten().is_some_and(|v| v == want);
    if !is("kind", "undecided") || is("by", "words") {
        return Ok(false);
    }
    let reading = purpose_of(&messages)?;
    if reading["route"] != "flow" || reading["topology"] != "" || !declared(&messages)?.is_empty() {
        return Ok(false);
    }
    for m in messages.iter().filter(|m| role(m) == "assistant") {
        let said = content(m)?;
        if FLOW_KIND_ASKED
            .iter()
            .any(|q| ends_with(said.trim_matches(space), q))
        {
            return Ok(false);
        }
    }
    Ok(true)
}

// ------------------------------------------------------------------------------------------------
// what is due

/// Port of `fea_plan_due`: the FEA route's plan is the next step.
pub fn fea_plan_due(messages: Value, approval_live: bool) -> Result<bool, String> {
    let messages = dicts(&messages)?;
    Ok(stage::fea_declared(some(&messages))? && !approval_live && !analysis(&messages)?.is_empty())
}

/// Port of `cfd_plan_due`: the CFD route's plan is the next step.
pub fn cfd_plan_due(messages: Value, approval_live: bool) -> Result<bool, String> {
    let messages = dicts(&messages)?;
    Ok(is_cfd(&messages)?
        && !approval_live
        && exact!(PLANNABLE, &declared(&messages)?)
        && (answered(&messages)? || plan_first(&messages)?))
}

fn only_repairs(messages: &[Value]) -> Result<bool, String> {
    Ok(declared(messages)?.contains("(repair_goal standalone)"))
}

/// Port of `repair_only`: a part confirmed on the stage for "Repair CAD only".
pub fn repair_only(messages: Value) -> Result<bool, String> {
    only_repairs(&dicts(&messages)?)
}

/// Port of `repair_plan_due`.
pub fn repair_plan_due(messages: Value, approval_live: bool) -> Result<bool, String> {
    Ok(repair_only(messages)? && !approval_live)
}

/// Port of `plan_due`.
pub fn plan_due(messages: Value, approval_live: bool) -> Result<bool, String> {
    Ok(repair_plan_due(messages.clone(), approval_live)?
        || fea_plan_due(messages.clone(), approval_live)?
        || cfd_plan_due(messages, approval_live)?)
}

fn owns(messages: &[Value]) -> Result<bool, String> {
    if declared(messages)?.is_empty() {
        return Ok(purpose_of(messages)?["route"] == "");
    }
    Ok(stage::fea_declared(some(messages))? || is_cfd(messages)?)
}

/// Port of `owned`: whether the conversation is on a step the questionnaire owns.
pub fn owned(messages: Value) -> Result<bool, String> {
    owns(&dicts(&messages)?)
}

/// Port of `return_line`: the fixed words an off-script answer closes with, "" when nothing is open.
pub fn return_line(messages: Value, approval_live: bool, silent: bool) -> Result<String, String> {
    // the original takes it and reads it nowhere
    let _ = silent;
    let messages = dicts(&messages)?;
    if approval_live {
        return plan_said(&messages, &Value::Null).map(str::to_owned);
    }
    if only_repairs(&messages)? {
        return Ok(String::new());
    }
    if stage::fea_declared(some(&messages))? {
        let open = analysis(&messages)?.is_empty();
        return Ok(if open { ANALYSIS_QUESTION } else { "" }.to_owned());
    }
    if is_cfd(&messages)? && !answered(&messages)? {
        return conditions_question(json!(messages));
    }
    Ok(String::new())
}

/// Port of `closed_with`: the reply closed with the step's line, once.
pub fn closed_with(reply: String, line: String) -> Result<String, String> {
    let r = reply.trim_matches(space);
    if line.is_empty() || ends_with(r, &line) {
        return Ok(if r.is_empty() { line } else { r.to_owned() });
    }
    let r = r
        .strip_suffix(line.as_str())
        .map_or(r, |head| head.trim_end_matches(space));
    Ok(if r.is_empty() {
        line
    } else {
        format!("{r}\n\n{line}")
    })
}

/// Port of `route_question`: whether the application's message is one of the route's own questions.
pub fn route_question(text: Value) -> Result<bool, String> {
    let t = str_or_empty(&text)?;
    let own = [
        "What are you meshing this for?",
        PURPOSE_QUESTIONS[1],
        ANALYSIS_QUESTION,
    ];
    Ok(own.iter().chain(&FLOW_KIND_ASKED).any(|q| t.contains(q)))
}

/// Port of `turn_mode`: who does what this turn.
pub fn turn_mode(
    messages: Value,
    approval_live: bool,
    plan_was_shown: bool,
) -> Result<String, String> {
    let messages = dicts(&messages)?;
    if !owns(&messages)? {
        return Ok("free".to_owned());
    }
    let latest = latest(&messages)?;
    let due = plan_due(json!(messages), approval_live)?;
    let mode = if asks(&latest) {
        if due { "answer_then_plan" } else { "answer" }
    } else if due {
        let read_first = !only_repairs(&messages)?
            && plan_was_shown
            && is_cfd(&messages)?
            && !answers_step(&latest)?
            && !rx!(OK_WORDS).found(&fold(&latest))
            && !gives_only(&latest);
        if read_first { "read_then_plan" } else { "plan" }
    } else if stage::fea_declared(some(&messages))?
        && analysis(&messages)?.is_empty()
        && !approval_live
    {
        "answer"
    } else {
        "free"
    };
    Ok(mode.to_owned())
}

#[cfg(test)]
mod tests {
    use super::*;

    fn said(role: &str, content: &str) -> Value {
        json!({ "role": role, "content": content })
    }

    #[test]
    fn a_conversation_is_read_back_as_its_steps() {
        let part = "the file is a tube, input_kind body-surface; the fluid flows through it.";
        let all = json!([
            said("assistant", GREETINGS[0]),
            said("user", "CFD, water at 3 m/s"),
            said("assistant", &format!("{CONFIRMED_MARK} {part}")),
            said("user", STAGE_CONTINUE),
        ]);
        assert_eq!(steps(all.clone()).unwrap(), ["purpose", "confirmed"]);
        assert_eq!(turn_mode(all.clone(), false, false).as_deref(), Ok("plan"));
        let got = flow_conditions(all, true).unwrap();
        assert_eq!(
            (&got["fluid"], &got["speed"]),
            (&json!("water at 20 °C"), &json!("3 m/s"))
        );
    }

    #[test]
    fn conditions_alone_are_told_from_a_mesh_ask() {
        assert!(gives_only("no, oil at 3 m/s"));
        assert!(!gives_only("water at 3 m/s and 2 mm cells"));
        assert!(!gives("what if it is air?"));
        assert_eq!(
            closed_with("Sure.".into(), "Go?".into()).as_deref(),
            Ok("Sure.\n\nGo?")
        );
    }
}
