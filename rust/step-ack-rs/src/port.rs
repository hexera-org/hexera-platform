//! The Rust port of `src/meshpipeline/agents/intake/step_ack.py`: a typed answer said back before the next step's line -
//! the facts it was taken as, the code's own sentence, the prompt the model gets and the guard on what it writes. The
//! model call stays Python.

#![forbid(unsafe_code)]

use std::collections::HashMap;
use std::sync::OnceLock;

use engine_text_rs::port::{compile, found, translate};
use fancy_regex::Regex;
use flow_rs::port as flow;
use ground_plane_rs::port::{dict, iterate, type_name};
use purpose_map_rs::port::{analysis_of, mesh_as_of_data};
use reply_rules_rs::port::{cites_a_rule, dumps, is_banned, is_filler};
use said_kind_rs::port::{Words, capital, fold, get};
use serde_json::{Map, Value, json};
use unit_clarification_rs::port::lower;
use vocabulary_rs::port::{str_or_empty, truthy};

const MAX_CHARS: usize = 160;
const PLAIN: &str = "plain_version_that_is_exactly_right";
const DRAWING_MARK: &str = "GEOMETRY CHECK (drawing your part):";
/// `_ROUTE_WORDS` and `_FLOW_WORDS`: how each value taken is said.
const ROUTE_WORDS: [(&str, &str); 3] = [
    ("flow", "CFD"),
    ("fea", "FEA"),
    ("electronics", "electronics cooling"),
];
const FLOW_WORDS: [(&str, &str); 2] = [
    ("internal", "through the part"),
    ("external", "around the part"),
];
/// `_SAYS`: what says each value.
const SAYS: [(&str, &str); 5] = [
    ("CFD", r"\bCFD\b|\bflow\b|\bfluid\b"),
    (
        "FEA",
        r"\bFEA\b|\bstructural\b|\bstrength\b|\bstress\b|\bvibration\b|\bmodal\b|\bbuckling\b",
    ),
    ("electronics cooling", r"\bcool\w*"),
    ("through the part", r"\bthrough\b|\binside\b|\binternal\b"),
    (
        "around the part",
        r"\baround\b|\boutside\b|\bexternal\b|\bover\b",
    ),
];
/// `_ANALYSIS_SAYS`, in the order of their names.
const ANALYSIS_SAYS: [(&str, &str); 7] = [
    ("buckling", r"\bbuckl\w*"),
    ("fatigue", r"\bfatigue\b"),
    ("impact", r"\bimpact\b|\bcrash\b"),
    ("modal", r"\bmodal\b|\bvibration\b|\bfrequenc\w*"),
    ("nonlinear", r"\bnonlinear\b|\bnon-linear\b|\bcontact\b"),
    ("static", r"\bstatic\b|\bstress\b"),
    ("thermal", r"\bthermal\b|\bheat\b"),
];
/// `pm.ANALYSIS_LABELS`.
const LABELS: [(&str, &str); 7] = [
    ("static", "Static stress"),
    ("modal", "Vibration (modal)"),
    ("buckling", "Buckling"),
    ("thermal", "Thermal or thermal stress"),
    ("nonlinear", "Nonlinear or contact"),
    ("impact", "Impact or crash"),
    ("fatigue", "Fatigue"),
];
const STEP_SAID: &str =
    r"\bproceed\b|\bpress\b|\bplan\b|\bconfirm\w*|\bon the right\b|\bpanel\b|\bsay go\b";
const DIGIT: &str = r"\d";
const SHELL_SAID: &str = r"\bshells?\b|\bmid-?surface";
const TASK: &str = concat!(
    "The engineer has just answered one of the setup questions by typing, and the app's own next line ",
    "comes right after your words (never mention the plan, the panel, Proceed or what comes next). In ",
    "ONE short sentence, say back what you took from their answer - exactly the values in `taken`, in ",
    "natural short words: the route (CFD, FEA or electronics cooling), the flow (through or around the ",
    "part), the analysis, the mesh (a shell) and why when `taken` gives a reason. Use those values as ",
    "given, never your own reading of their words, and say nothing that is not in `taken`. No numbers. ",
    "Never ask a question.\n",
);
const EXAMPLES: &str = concat!(
    "Examples (the facts differ each time):\n",
    "They: 'CFD, external aero over this car' (route CFD, flow around the part) -> 'Okay, a CFD mesh ",
    "with the flow around the part.'\n",
    "They: 'it goes through it, it is a pipe' (flow through the part) -> 'Okay, the flow goes through ",
    "the part.'\n",
    "They: 'a modal one please' (analysis vibration (modal)) -> 'Right, a vibration (modal) analysis.'\n",
    "They: 'FEA shell mesh for static stress' (route FEA, mesh shell, analysis static stress) -> 'Okay, ",
    "an FEA shell mesh for a static stress analysis.'\n",
    "They: 'stress analysis of this bracket' (route FEA, analysis static stress) -> 'All right, an FEA ",
    "mesh for a static stress analysis.'\n",
);
const LANGUAGE: &str = concat!(
    "Answer in the language the user wrote in. Plain text only: no markdown, no quotes around the reply. ",
    "At most 160 characters.\n",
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

/// `repr(s)` of a str.
fn repr(s: &str) -> Result<String, String> {
    py_str(&json!([s])).map(|list| list[1..list.len() - 1].to_owned())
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

/// The words of a table's row.
fn of(table: &[(&str, &'static str)], key: &str) -> Option<&'static str> {
    table
        .iter()
        .find(|(k, _)| *k == key)
        .map(|(_, words)| *words)
}

/// Whether a text says one of this module's values, re.IGNORECASE; each pattern is compiled once.
fn says(pattern: &'static str, folded: &str) -> bool {
    static R: OnceLock<HashMap<&str, Words>> = OnceLock::new();
    let tables = SAYS.iter().chain(&ANALYSIS_SAYS).map(|(_, words)| *words);
    let all = tables.chain([STEP_SAID, SHELL_SAID, DIGIT, flow::GO_ANSWER]);
    let rx = R.get_or_init(|| all.map(|p| (p, Words::new(p))).collect());
    rx.get(pattern).is_some_and(|words| words.found(folded))
}

// ------------------------------------------------------------------------------------------------
// the facts

/// Port of `facts`: the step, their words, and the values taken, with the plain sentence that says exactly that.
pub fn facts(
    step: String,
    words: String,
    route: String,
    flow: String,
    analysis: String,
    analysis_label: String,
    the_file: Option<Value>,
) -> Result<Value, String> {
    let purpose = step == "purpose";
    let mut taken = Map::new();
    let mut take = |key: &str, said: &str| taken.insert(key.to_owned(), json!(said));
    let route = of(&ROUTE_WORDS, &route).filter(|_| purpose);
    if let Some(route) = route {
        take("route", route);
    }
    if let Some(flow) = of(&FLOW_WORDS, &flow).filter(|_| purpose || step == "flow_kind")
        && route.is_none_or(|r| r == "CFD")
    {
        take("flow", flow);
    }
    let known = ANALYSIS_SAYS.iter().any(|(key, _)| *key == analysis);
    if known && (purpose || step == "analysis") && route.is_none_or(|r| r == "FEA") {
        let label = if analysis_label.is_empty() {
            &analysis
        } else {
            &analysis_label
        };
        take("analysis", &lower(label));
        take("analysis_key", &analysis);
    }
    let mut file_said = Map::new();
    if route == Some("FEA") {
        if mesh_as_of_data(words.clone())?["value"] == "shell" {
            take("mesh", "shell");
        }
        let file = the_file.unwrap_or_default();
        if get(&file, "meshed_as")
            .flatten()
            .is_some_and(|v| v == "shell")
        {
            take("mesh", "shell");
            take(
                "why_shell",
                "the file holds surfaces only - no closed solid",
            );
            for key in ["no_closed_solid", "what_that_means", "surface_reading"] {
                if let Some(v) = get(&file, key).flatten().filter(|v| !v.is_null()) {
                    file_said.insert(key.to_owned(), v.clone());
                }
            }
        }
    }
    let mut out = Map::new();
    out.insert("step".to_owned(), json!(step));
    out.insert("their_words".to_owned(), json!(words));
    out.insert("taken".to_owned(), Value::Object(taken));
    if !file_said.is_empty() {
        out.insert("the_file".to_owned(), Value::Object(file_said));
    }
    let said = sentence(&Value::Object(out.clone()))?;
    out.insert(PLAIN.to_owned(), json!(said));
    Ok(Value::Object(out))
}

/// Port of `analysis_facts`: the facts for an FEA plan whose turn's latest words typed the analysis, or None.
pub fn analysis_facts(messages: Value, submit_args: Value) -> Result<Option<Value>, String> {
    let all = if truthy(&messages) {
        iterate(&messages)?
    } else {
        Vec::new()
    };
    let messages = json!(
        all.into_iter()
            .filter(|m| get(m, "").is_some())
            .collect::<Vec<_>>()
    );
    let latest = flow::latest_user(messages.clone())?;
    if latest.is_empty() {
        return Ok(None);
    }
    let carried = |label: &str| -> Result<bool, String> {
        Ok(lower(&str_or_empty(&at(&submit_args, "request_txt")?)?).contains(&lower(label)))
    };
    let taken = |key: &str, label: &str| {
        let none = String::new;
        facts(
            "analysis".to_owned(),
            latest.clone(),
            none(),
            none(),
            key.to_owned(),
            label.to_owned(),
            None,
        )
    };
    if says(flow::GO_ANSWER, &fold(&latest))
        && flow::analysis_defaulted(messages.clone())?
        && flow::analysis_said(messages.clone())? == "static"
    {
        let label = LABELS[0].1;
        if !carried(label)? {
            return Ok(None);
        }
        let mut out = taken("static", label)?;
        out["defaulted"] = json!(true);
        out[PLAIN] = json!(defaulted_plain(label.to_owned())?);
        return Ok(Some(out));
    }
    let mut buttons = vec![json!(flow::stage_continue()?)];
    buttons.extend(iterate(&flow::analysis_buttons()?)?);
    buttons.extend(iterate(&flow::purpose_buttons()?)?);
    if buttons.iter().any(|b| *b == latest) || flow::asks_something(json!(latest))? {
        return Ok(None);
    }
    let key = analysis_of(latest.clone())?;
    if key.is_empty() || key != flow::analysis_said(messages)? {
        return Ok(None);
    }
    let label = of(&LABELS, &key).unwrap_or_default();
    if label.is_empty() || !carried(label)? {
        return Ok(None);
    }
    taken(&key, label).map(Some)
}

/// Port of `defaulted_plain`: the code's sentence when a go answered the analysis question.
pub fn defaulted_plain(label: String) -> Result<String, String> {
    Ok(format!(
        "No analysis picked, so I've taken {}, the usual one.",
        lower(&label)
    ))
}

/// `_a`: the words with their article.
fn article(words: &str) -> String {
    let first: String = words.chars().take(1).collect();
    let vowel = "aeiou".contains(&lower(&first));
    format!("{} {words}", if vowel { "an" } else { "a" })
}

/// `f.get("taken") or {}`.
fn taken_of(f: &Value) -> Result<Value, String> {
    let taken = at(f, "taken")?;
    Ok(if truthy(&taken) { taken } else { json!({}) })
}

/// `plain`: the code's own sentence, "" when nothing was taken.
fn sentence(f: &Value) -> Result<String, String> {
    let t = taken_of(f)?;
    let step = at(f, "step")?;
    let said = |key: &str| -> Result<Option<String>, String> {
        let v = at(&t, key)?;
        if truthy(&v) {
            py_str(&v).map(Some)
        } else {
            Ok(None)
        }
    };
    if let Some(flow) = said("flow")?.filter(|_| step == "flow_kind") {
        return Ok(format!("Okay, flow {flow}."));
    }
    if let Some(analysis) = said("analysis")?.filter(|_| step == "analysis") {
        return Ok(format!("Okay, {} analysis.", article(&analysis)));
    }
    if said("route")?.is_none() {
        return Ok(String::new());
    }
    let route = at(&t, "route")?;
    if route == "CFD" {
        let flow = said("flow")?
            .map(|f| format!(" with the flow {f}"))
            .unwrap_or_default();
        return Ok(format!("Okay, a CFD mesh{flow}."));
    }
    if route == "FEA" {
        let kind = if at(&t, "mesh")? == "shell" {
            "an FEA shell mesh"
        } else {
            "an FEA mesh"
        };
        let analysis = said("analysis")?
            .map(|a| format!(" for {} analysis", article(&a)))
            .unwrap_or_default();
        let why = said("why_shell")?
            .map(|w| format!(" - {w}"))
            .unwrap_or_default();
        return Ok(format!("Okay, {kind}{analysis}{why}."));
    }
    Ok("Okay, an electronics cooling case.".to_owned())
}

/// Port of `plain`.
pub fn plain(f: Value) -> Result<String, String> {
    sentence(&f)
}

// ------------------------------------------------------------------------------------------------
// the model's sentence

/// Port of `compose_system`.
pub fn compose_system() -> Result<String, String> {
    let voice = reply_rules_rs::port::block_voice()?;
    Ok([&voice, TASK, EXAMPLES, LANGUAGE].concat())
}

/// `{k: x for k, x in v.items() if k != dropped}`.
fn without(v: &Value, dropped: &str, call: &str) -> Result<Map<String, Value>, String> {
    let mut held = dict(v).cloned().ok_or_else(|| match get(v, "") {
        Some(_) => "NotImplementedError: a dict with keys other than str".to_owned(),
        None => format!(
            "AttributeError: '{}' object has no attribute '{call}'",
            type_name(v)
        ),
    })?;
    held.shift_remove(dropped);
    Ok(held)
}

/// Port of `messages_for`.
pub fn messages_for(f: Value) -> Result<Vec<Value>, String> {
    // `dict(f)`: a sequence of pairs is one too, and any other value is Python's error
    let f = match get(&f, "") {
        Some(_) => f,
        None => {
            if !truthy(&f) {
                iterate(&f)?;
            }
            let held = unit_clarification_rs::port::py_dict(&Some(f.clone()))?;
            let made = unit_clarification_rs::port::dict_value(held);
            without(&made, "", "items")?;
            return Err(format!(
                "AttributeError: '{}' object has no attribute 'get'",
                type_name(&f)
            ));
        }
    };
    let mut shown = without(&f, PLAIN, "items")?;
    shown.insert(
        "taken".to_owned(),
        Value::Object(without(&taken_of(&f)?, "analysis_key", "items")?),
    );
    shown.insert(PLAIN.to_owned(), at(&f, PLAIN)?);
    let facts = dumps(&json!({ "facts": shown }))?;
    Ok(vec![
        json!({ "role": "system", "content": compose_system()? }),
        json!({ "role": "user", "content": format!("Write the sentence for this answer.\n{facts}") }),
    ])
}

/// `re.sub(re.escape(label), " ", text, flags=re.I)`: the taken label's own words out of the text, folded.
fn without_label(folded: &str, label: &str) -> String {
    if label.is_empty() {
        let spaced: String = folded.chars().flat_map(|c| [' ', c]).collect();
        return spaced + " ";
    }
    folded.replace(&fold(label), " ")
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
    } else if is_filler(text.clone())? {
        "filler or an empty promise ('noted', 'got it', 'in mind')"
    } else if says(STEP_SAID, &folded) {
        "says the next step's line"
    } else if says(DIGIT, &folded) {
        "a number"
    } else {
        ""
    };
    if !wrong.is_empty() {
        return Ok(wrong.to_owned());
    }
    let t = taken_of(&f)?;
    let table =
        |table: &[(&'static str, &'static str)], key: &Value| -> Result<&'static str, String> {
            let known = key.as_str().and_then(|k| of(table, k));
            known.ok_or_else(|| match (type_name(key), key.as_str()) {
                (kind @ ("list" | "dict" | "set"), _) => {
                    format!("TypeError: unhashable type: '{kind}'")
                }
                (_, Some(s)) => repr(s).map_or_else(|e| e, |s| format!("KeyError: {s}")),
                _ => py_str(key).map_or_else(|e| e, |s| format!("KeyError: {s}")),
            })
        };
    let route = at(&t, "route")?;
    if truthy(&route) {
        if !says(table(&SAYS, &route)?, &folded) {
            return Ok(format!("the route taken ({}) not said", py_str(&route)?));
        }
        static R: OnceLock<[Regex; 2]> = OnceLock::new();
        let named =
            R.get_or_init(|| [r"\bCFD\b", r"\bFEA\b"].map(|p| compile(&translate(p, false))));
        for (other, rx) in ["CFD", "FEA"].into_iter().zip(named) {
            if route != other && found(rx, &text) {
                return Ok(format!("another route said ({other})"));
            }
        }
    }
    let shell = at(&t, "mesh")? == "shell";
    match (shell, says(SHELL_SAID, &folded)) {
        (true, false) => return Ok("the shell mesh asked for not said".to_owned()),
        (false, true) => return Ok("a shell mesh said that was not asked for".to_owned()),
        _ => {}
    }
    let flow = at(&t, "flow")?;
    if truthy(&flow) {
        let other = FLOW_WORDS
            .iter()
            .map(|(_, w)| *w)
            .find(|w| flow != *w)
            .unwrap_or_default();
        if !says(table(&SAYS, &flow)?, &folded) {
            return Ok(format!("the flow taken ({}) not said", py_str(&flow)?));
        }
        if says(of(&SAYS, other).unwrap_or_default(), &folded) {
            return Ok(format!("the other flow said ({other})"));
        }
    }
    let key = at(&t, "analysis_key")?;
    if truthy(&key) {
        let analysis = at(&t, "analysis")?;
        if !says(table(&ANALYSIS_SAYS, &key)?, &folded) {
            return Ok(format!(
                "the analysis taken ({}) not said",
                py_str(&analysis)?
            ));
        }
        let rest = without_label(&folded, &str_or_empty(&analysis)?);
        let others = ANALYSIS_SAYS
            .iter()
            .filter(|(k, p)| key != *k && says(p, &rest));
        let others: Vec<&str> = others.map(|(k, _)| *k).collect();
        if !others.is_empty() {
            return Ok(format!("another analysis said ({})", others.join(", ")));
        }
    } else if route == "CFD" || (!truthy(&route) && truthy(&flow)) {
        let mut named = ANALYSIS_SAYS.iter().filter(|(k, _)| *k != "thermal");
        if named.any(|(_, p)| says(p, &folded)) {
            return Ok("an analysis said that was not taken".to_owned());
        }
    }
    Ok(String::new())
}

/// Port of `before_stage_line`: the stage line with the sentence first, inside its drawing mark.
pub fn before_stage_line(reply: String, said: String) -> Result<String, String> {
    if said.is_empty() {
        return Ok(reply);
    }
    if let Some(rest) = reply.strip_prefix(DRAWING_MARK) {
        return Ok(format!(
            "{DRAWING_MARK} {said} {}",
            capital(rest.trim_matches(space))
        ));
    }
    Ok(if reply.is_empty() {
        said
    } else {
        format!("{said}\n\n{reply}")
    })
}

/// Port of `before_plan_line`: the plan's message with the sentence before its last line.
pub fn before_plan_line(reply: String, said: String) -> Result<String, String> {
    if said.is_empty() {
        return Ok(reply);
    }
    Ok(match reply.rsplit_once("\n\n") {
        Some((head, line)) if !head.chars().all(space) => format!("{head}\n\n{said}\n\n{line}"),
        _ => format!("{said}\n\n{reply}"),
    })
}

#[cfg(test)]
mod tests {
    use super::*;

    fn purpose(words: &str, route: &str, flow: &str, analysis: &str, label: &str) -> Value {
        let [words, route, flow, analysis, label] =
            [words, route, flow, analysis, label].map(str::to_owned);
        facts("purpose".into(), words, route, flow, analysis, label, None).unwrap()
    }

    #[test]
    fn what_was_taken_is_said_and_nothing_else() {
        let f = purpose(
            "FEA shell mesh, static",
            "fea",
            "",
            "static",
            "Static stress",
        );
        assert_eq!(
            f[PLAIN],
            "Okay, an FEA shell mesh for a static stress analysis."
        );
        assert_eq!(
            check("Okay, an FEA mesh.".into(), f).unwrap(),
            "the shell mesh asked for not said"
        );
        let f = purpose("cfd", "flow", "external", "", "");
        assert_eq!(
            check(
                "Okay, a CFD mesh with the flow around the part.".into(),
                f.clone()
            )
            .unwrap(),
            ""
        );
        assert_eq!(
            check("CFD, through the part.".into(), f).unwrap(),
            "the flow taken (around the part) not said"
        );
    }

    #[test]
    fn the_sentence_stands_before_the_steps_own_line() {
        let got = before_stage_line(format!("{DRAWING_MARK} checking."), "Okay.".into()).unwrap();
        assert_eq!(got, format!("{DRAWING_MARK} Okay. Checking."));
        assert_eq!(
            before_plan_line("a\n\nplan".into(), "Okay.".into()).as_deref(),
            Ok("a\n\nOkay.\n\nplan")
        );
    }
}
