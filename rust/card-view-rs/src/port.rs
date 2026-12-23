//! The Rust port of `src/meshpipeline/application/card_view.py`: the live card as the page and the chat say it - the
//! card the page draws from the card as read, where the part's reading stands, the rows the user gave, what the older
//! routes' plan card does, why a press, a repair choice or a Save was refused, and what a press that started says.
//!
//! The card record's own rules, the lone-surrogate carry and Python's values are card-rules-rs's.

#![forbid(unsafe_code)]

use card_rules_rs::port::{
    AGAIN, APPROVED, BUSY, NONE, OF_DELIVERED, OLD, R, STARTING, STARTING_S, WAITING, among, arg,
    arg_or, each, each_or, float_or0, get, go, int_or, is, is_number, kind, locked_words, mark,
    minus, pairs_of, shown_card, strip, subscript, text, text_or, words,
};
use controls_rs::port::holds;
use display_names_rs::port::lower;
use serde_json::{Value, json};
use turn_rs::port::carry::unlone;
use turn_rs::port::dicts::iterate;
use turn_rs::port::{equal, known_case, number, py_int};
use vocabulary_rs::port::truthy;

/// What a card still lacks, and why a press, a repair choice or a Save was refused, in the page's words.
pub const RUN_GOING: &str = "This part's mesh is still being made. Proceed opens when it ends.";
pub const STUDY_GOING: &str = "The study “{name}” is still building. Proceed opens when it ends.";
pub const OPUS_ANSWERING: &str = "Opus is still reading your last message. The card may change.";
pub const OPUS_MISSED: &str =
    "Opus did not get to your last message, so the card doesn't have it. Send it again.";
pub const SAVE_WHILE_OPUS: &str =
    "Opus is still answering. Save when it has, so its plan does not go over your changes.";
pub const SAVE_ROWS: &str = "Some values can't work. They are said on their rows.";
pub const NOT_REPLANNED: &str = "It is saved, but Opus could not be asked for the new plan just now. Say anything in the chat to get it.";
pub const PART_NOT_KEPT: &str =
    "The part's settings could not be saved just now. Nothing changed. Save again.";
pub const UNIT_FIRST: &str = "The file's unit is not settled yet (mm, cm, m or inches). Tell Hexera in the chat which it is.";
pub const UNIT_TO_OPUS: &str =
    "The file's unit is not settled yet (mm, cm, m or inches): tell Opus in the chat which it is.";
pub const OLD_CARD: &str =
    "The card has changed since. This is the plan now: check it, then press Proceed.";
pub const NO_CARD: &str = "There is no plan to start yet.";
pub const STILL_STARTING: &str = "It is starting. Give it a moment.";
pub const READING_FIRST: &str = "The part is still being read. Proceed opens when it is done.";
/// The plan on it is from an older version that can't be read now (application/card_older).
pub const OLDER_PLAN: &str =
    "This plan is from an older version. Ask Opus in the chat to plan it again.";
/// The user stopped Opus on it: said beside Proceed, which still starts it.
pub const OPUS_STOPPED: &str =
    "You stopped Opus on your last message, so this card may not have it.";
/// `NOT_STARTED` and `REPAIR_FIXED`, filled with their reason as `.format(why=...)` fills them.
const NOT_STARTED: &str =
    "It did not start: {why}. Nothing is running. Press Proceed to try again.";
const REPAIR_FIXED: &str = "This card's repair can't be changed: {why}";
/// `_REPAIR_HINTS`: the part check's findings that suggest repairing first, in words.
const REPAIR_HINTS: [(&[&str], &str); 3] = [
    (&["open_shell", "open_boundary"], "open edges"),
    (&["loose_tolerance"], "gaps"),
    (
        &["bodies_overlap", "self_intersection"],
        "overlapping bodies",
    ),
];
/// `_READING_STATE`: the reading marker's states as the page is told them.
const READING_STATE: [(&str, &str); 6] = [
    ("queued", "running"),
    ("reading", "running"),
    ("waits_check", "running"),
    ("lost", "running"),
    ("done", "done"),
    ("failed", "failed"),
];
/// How long after the reading ended the page waits for the turn it woke.
pub const WAKE_WAIT_S: f64 = 30.0;
/// `_UNIT_WORDS`: the part's unit, in words.
const UNIT_WORDS: [(&str, &str); 4] = [
    ("mm", "millimetres"),
    ("cm", "centimetres"),
    ("m", "metres"),
    ("in", "inches"),
];
/// agents/intake/approval's `AWAITING` and `PART_REOPENED`.
const AWAITING: &str = "awaiting_confirmation";
const PART_REOPENED: &str = "part_reopened";
/// user_notes' `SOURCE_CHAT` and `SOURCE_CONSOLE`: the notes the user typed.
const TYPED: [&str; 2] = ["chat", "console"];

/// `_norm(text)` of card_press: lower case, runs of spaces made one.
fn norm(v: &Value) -> R<String> {
    Ok(words(&lower(&text_or(v)?)))
}

/// `_is(row, card_id, revision)`.
fn is_card(row: &Value, card_id: &Value, revision: &Value) -> R<bool> {
    Ok(!row.is_null()
        && text(&get(row, "id")?)? == text(card_id)?
        && int_or(&get(row, "revision")?, 0)? == py_int(revision)?)
}

/// `[*v]`, or Python's TypeError.
fn star(v: &Value) -> R<Vec<Value>> {
    iterate(v).ok_or_else(|| {
        format!(
            "TypeError: Value after * must be an iterable, not {}",
            kind(v)
        )
    })
}

/// `x op y` of two numbers, or Python's TypeError.
fn compare(x: f64, op: &str, y: &Value) -> R<bool> {
    match is_number(y) {
        true => Ok(if op == ">=" {
            x >= number(y)?
        } else {
            x > number(y)?
        }),
        false => Err(format!(
            "TypeError: '{op}' not supported between instances of 'float' and '{}'",
            kind(y)
        )),
    }
}

/// `round(x, 1)`: the nearest tenth, a tie to the even one, as Python reads its digits.
fn round1(x: f64) -> f64 {
    format!("{x:.1}").parse().unwrap_or(x)
}

/// `str(v).rstrip(".")`.
fn trimmed(v: &Value) -> R<String> {
    Ok(text(v)?.trim_end_matches('.').to_owned())
}

/// `NOT_STARTED.format(why=...)`.
fn not_started(why: &str) -> String {
    NOT_STARTED.replace("{why}", why)
}

/// `n > 1`, or Python's TypeError.
fn more_than_one(n: &Value) -> R<bool> {
    match is_number(n) {
        true => Ok(number(n)? > 1.0),
        false => Err(format!(
            "TypeError: '>' not supported between instances of '{}' and 'int'",
            kind(n)
        )),
    }
}

/// A float as the bindings carry it (what JSON cannot hold as a `$num`).
fn float_value(x: f64) -> Value {
    match x {
        _ if x.is_nan() => json!({"$num": "NaN"}),
        _ if x.is_infinite() => json!({"$num": if x > 0.0 { "Infinity" } else { "-Infinity" }}),
        _ if x == 0.0 && x.is_sign_negative() => json!({"$num": "-0"}),
        _ => json!(x),
    }
}

// ------------------------------------------------------------------------------------------------
// the exports

/// Port of `_is` (`src/meshpipeline/application/card_view.py:72`).
pub fn _is(row: Option<Value>, card_id: Value, revision: Value) -> Result<Value, String> {
    go((|| {
        Ok(json!(is_card(
            &arg(row)?,
            &unlone(card_id)?,
            &unlone(revision)?
        )?))
    })())
}

/// Port of `live_card` (`src/meshpipeline/application/card_view.py:93`).
pub fn live_card(
    row: Option<Value>,
    extra: Value,
    missing: Option<Value>,
    hint: Option<Value>,
    live: Option<Value>,
    due: Option<Value>,
    note: Option<Value>,
    changeable: Option<Value>,
) -> Result<Value, String> {
    let (no, none) = (json!({"$tuple": [false, ""]}), json!({"$tuple": ["", ""]}));
    go((|| {
        let (mut row, extra) = (arg(row)?, unlone(extra)?);
        let (mut missing, hint) = (arg_or(missing, json!(""))?, arg_or(hint, no)?);
        let (live, due, mut there) = (arg(live)?, arg_or(due, none)?, json!(""));
        if !row.is_null() && is(&get(&row, "kind")?, "plan") {
            let rows = get(&row, "rows")?;
            let mut all = star(&Some(rows).filter(truthy).unwrap_or(json!([])))?;
            all.extend(star(&extra)?);
            row = card_rules_rs::port::with(&row, &[], vec![("rows", Value::Array(all))])?;
            if truthy(&live) {
                let form = card_form_edit_rs::port::live(&subscript(&row, &json!("form"))?, &live)?;
                row = card_rules_rs::port::with(&row, &[], vec![("form", form)])?;
                // (what is missing is set on the card itself when it has the row for it)
                let mine = [star(&due)?, vec![missing.clone()]].concat();
                for c in [
                    mine,
                    [UNIT_TO_OPUS, UNIT, SET_UNIT].map(|w| json!(w)).to_vec(),
                ] {
                    let [lack, key, words] = three(c)?;
                    if truthy(&lack) && equal(&missing, &lack) && editable(&live, &key)? {
                        (missing, there) = (words, key);
                    }
                }
            }
        }
        let said = (arg_or(note, json!(""))?, arg_or(changeable, json!(false))?);
        shown_card(&row, &missing, &there, (&said.0, &said.1), &hint)
    })())
}

/// application/card_part: the unit's row, and what is said when the card has it to set.
const UNIT: &str = "part.unit";
const SET_UNIT: &str = "Choose the file's unit. Proceed opens then.";

/// `lack, key, words = c`.
fn three(c: Vec<Value>) -> R<[Value; 3]> {
    let n = c.len();
    <[Value; 3]>::try_from(c).map_err(|_| match n {
        n if n > 3 => "ValueError: too many values to unpack (expected 3)".to_owned(),
        n => format!("ValueError: not enough values to unpack (expected 3, got {n})"),
    })
}

/// `any(r["key"] == key and r.get("editable") for r in live)`.
fn editable(live: &Value, key: &Value) -> R<bool> {
    for r in star(live)? {
        if equal(&subscript(&r, &json!("key"))?, key) && truthy(&get(&r, "editable")?) {
            return Ok(true);
        }
    }
    Ok(false)
}

/// Port of `plan_step` (`src/meshpipeline/application/card_view.py:103`).
pub fn plan_step(
    a: Value,
    row: Option<Value>,
    user_notes: Value,
    now: Value,
) -> Result<Value, String> {
    let nothing = json!({"$tuple": ["", ""]});
    go((|| {
        let (a, row, notes) = (unlone(a)?, arg(row)?, unlone(user_notes)?);
        let held = !row.is_null() && is(&get(&row, "state")?, STARTING);
        if held && minus(&now, float_or0(&get(&row, "pressed_at")?)?)? < STARTING_S {
            return Ok(nothing);
        }
        let status = get(&a, "status")?;
        if !truthy(&get(&a, "payload")?)
            || !is(&status, AWAITING)
            || truthy(&get(&a, PART_REOPENED)?)
        {
            let plan = !row.is_null() && is(&get(&row, "kind")?, "plan");
            let gone = plan && among(&row, "state", &[WAITING, STARTING])?;
            return Ok(if gone {
                json!({"$tuple": ["withdraw", ""]})
            } else {
                nothing
            });
        }
        let mut said = Vec::new();
        for n in each_or(&notes)? {
            if kind(&n) == "dict" {
                said.push(json!(text_or(&get(&n, "text")?)?));
            }
        }
        let what = mark(&[get(&a, "payload")?, Value::Array(said)])?;
        if !row.is_null() && is(&get(&row, "last_plan")?, &what) {
            let plan = is(&get(&row, "kind")?, "plan");
            if !plan || is(&get(&row, "state")?, APPROVED) {
                return Ok(nothing);
            }
        }
        Ok(json!({"$tuple": ["put", what]}))
    })())
}

/// Port of `brief_rows` (`src/meshpipeline/application/card_view.py:122`).
pub fn brief_rows(brief: Value) -> Result<Value, String> {
    go((|| {
        let b = unlone(brief)?;
        let mesh = Some(get(&b, "mesh_as")?)
            .filter(truthy)
            .map_or_else(|| get(&b, "label"), Ok)?;
        let rows = [
            ("Mesh", mesh),
            ("For", get(&b, "purpose")?),
            ("Mesher", get(&b, "engine")?),
            ("Detail", get(&b, "mesh_fidelity")?),
        ];
        let mut out = Vec::new();
        for (k, v) in rows.iter().filter(|(_, v)| truthy(v)) {
            out.push(json!([
                k,
                engine_text_rs::port::without_tool_names(text(v)?)?.replace('_', " ")
            ]));
        }
        Ok(Value::Array(out))
    })())
}

/// Port of `hint_of` (`src/meshpipeline/application/card_view.py:131`).
pub fn hint_of(codes: Value) -> Result<Value, String> {
    go((|| {
        let codes = unlone(codes)?;
        if kind(&codes) != "set" {
            let kind = kind(&codes);
            return Err(format!(
                "TypeError: unsupported operand type(s) for &: '{kind}' and 'set'"
            ));
        }
        let have = iterate(&codes).unwrap_or_default();
        let found: Vec<&str> = REPAIR_HINTS
            .iter()
            .filter(|(keys, _)| have.iter().any(|c| keys.iter().any(|k| is(c, k))))
            .map(|(_, w)| *w)
            .collect();
        let said = match found.split_last() {
            None => return Ok(json!({"$tuple": [false, ""]})),
            Some((last, [])) => (*last).to_owned(),
            Some((last, rest)) => format!("{} and {last}", rest.join(", ")),
        };
        Ok(json!({"$tuple": [true, format!("The part check found {said}.")]}))
    })())
}

/// Port of `reading_state` (`src/meshpipeline/application/card_view.py:140`).
pub fn reading_state(m: Option<Value>) -> Result<Value, String> {
    go((|| {
        let m = arg(m)?;
        let state = text_or(&if truthy(&m) {
            get(&m, "state")?
        } else {
            Value::Null
        })?;
        Ok(READING_STATE
            .iter()
            .find(|(k, _)| *k == state)
            .map_or(Value::Null, |(_, s)| json!(s)))
    })())
}

/// Port of `wake_key` (`src/meshpipeline/application/card_view.py:145`).
pub fn wake_key(wake: Value, since: Value) -> Result<Value, String> {
    go((|| {
        let w = unlone(wake)?;
        if !truthy(&w) || !compare(float_or0(&get(&w, "at")?)?, ">=", &since)? {
            return Ok(Value::Null);
        }
        let key = get(&w, "key")?;
        let key = if truthy(&key) {
            json!(text(&subscript(&w, &json!("key"))?)?)
        } else {
            Value::Null
        };
        Ok(json!({"$tuple": [true, key]}))
    })())
}

/// Port of `asked_wait` (`src/meshpipeline/application/card_view.py:152`).
pub fn asked_wait(asked: Value, m: Value, now: Value) -> Result<Value, String> {
    go((|| {
        let (asked, m) = (unlone(asked)?, unlone(m)?);
        if !truthy(&asked) || !equal(&get(&asked, "sha")?, &get(&m, "sha")?) {
            return Ok(json!({"$tuple": [true, null]}));
        }
        let ended = float_or0(&get(&m, "since")?)? + float_or0(&get(&m, "seconds")?)?;
        Ok(json!({"$tuple": [minus(&now, ended)? > WAKE_WAIT_S, null]}))
    })())
}

/// Port of `reading_view` (`src/meshpipeline/application/card_view.py:162`).
pub fn reading_view(
    m: Value,
    state: Value,
    now: Value,
    known: Option<Value>,
    key: Option<Value>,
) -> Result<Value, String> {
    go((|| {
        let (m, key) = (unlone(m)?, arg(key)?);
        let known = known.is_none_or(|k| truthy(&k));
        let state = if known {
            unlone(state)?
        } else {
            json!("running")
        };
        let since = float_or0(&get(&m, "since")?)?;
        let seconds = if is(&state, "running") {
            (since != 0.0)
                .then(|| minus(&now, since).map(|x| round1(if x > 0.0 { x } else { 0.0 })))
                .transpose()?
        } else {
            let held = get(&m, "seconds")?;
            let number = is_number(&held);
            number.then(|| number_of(&held)).transpose()?
        };
        let why = if is(&state, "failed") {
            text_or(&get(&m, "why")?)?
        } else {
            String::new()
        };
        let seconds = seconds.map_or(Value::Null, float_value);
        Ok(json!({"state": state, "why": why, "seconds": seconds, "reply_key": key}))
    })())
}

/// `round(float(v), 1)`.
fn number_of(v: &Value) -> R<f64> {
    Ok(round1(number(v)?))
}

/// Port of `note_rows` (`src/meshpipeline/application/card_view.py:178`).
pub fn note_rows(notes: Value, rows: Value) -> Result<Value, String> {
    go((|| {
        let (notes, rows) = (unlone(notes)?, unlone(rows)?);
        let mut have = Vec::new();
        for (_, v) in pairs_of(&Some(rows).filter(truthy).unwrap_or(json!([])))? {
            if truthy(&v) {
                have.push(norm(&v)?);
            }
        }
        let mut out = Vec::new();
        for n in each(&notes)? {
            let said = strip(&text_or(&get(&n, "text")?)?).to_owned();
            let typed = TYPED
                .iter()
                .any(|s| is(&get(&n, "source").unwrap_or_default(), s));
            if said.is_empty() || !typed || user_notes_rs::port::system_written_plain(json!(said))?
            {
                continue;
            }
            let t = norm(&json!(said))?;
            if have
                .iter()
                .any(|h| !h.is_empty() && (t.contains(h.as_str()) || h.contains(t.as_str())))
            {
                continue;
            }
            let mut faces: Vec<String> = Vec::new();
            for f in each_or(&get(&n, "faces")?)?
                .iter()
                .filter(|f| kind(f) == "dict")
            {
                let name = Some(get(f, "label")?)
                    .filter(truthy)
                    .map_or_else(|| get(f, "name"), Ok)?;
                let name = text_or(&name)?;
                if !name.is_empty() && !faces.contains(&name) {
                    faces.push(name);
                }
            }
            let label = if faces.is_empty() {
                "Your note".to_owned()
            } else {
                faces.join(", ")
            };
            let mut chars = label.chars();
            let first: String = chars
                .next()
                .map(|c| known_case(c, c.to_uppercase().collect()))
                .unwrap_or_default();
            out.push(json!([
                first + chars.as_str(),
                said.chars().take(200).collect::<String>()
            ]));
        }
        Ok(Value::Array(out))
    })())
}

/// Port of `unit_rows` (`src/meshpipeline/application/card_view.py:197`).
pub fn unit_rows(unit: Value, rows: Value) -> Result<Value, String> {
    go((|| {
        let (unit, rows) = (unlone(unit)?, unlone(rows)?);
        if !truthy(&unit) {
            return Ok(json!([]));
        }
        for item in each_or(&rows)? {
            let (k, _) = pairs_of(&json!([item]))?.remove(0);
            if lower(&text(&k)?) == "unit" {
                return Ok(json!([]));
            }
        }
        let unit = text(&unit)?;
        let words = UNIT_WORDS
            .iter()
            .find(|(k, _)| *k == unit)
            .map_or(unit.as_str(), |(_, w)| w);
        Ok(json!([["Unit", words]]))
    })())
}

/// Port of `repair_refusal` (`src/meshpipeline/application/card_view.py:206`).
pub fn repair_refusal(got: String, row: Option<Value>) -> Result<Value, String> {
    go((|| {
        let row = arg(row)?;
        let kind = if truthy(&row) {
            get(&row, "kind")?
        } else {
            Value::Null
        };
        let fixed =
            REPAIR_FIXED.replace("{why}", &lower(locked_words(&kind)?.trim_end_matches('.')));
        Ok(json!(match got.as_str() {
            NONE => NO_CARD.to_owned(),
            OLD => OLD_CARD.to_owned(),
            BUSY => STILL_STARTING.to_owned(),
            _ => fixed,
        }))
    })())
}

/// Port of `save_refusal` (`src/meshpipeline/application/card_view.py:212`).
pub fn save_refusal(got: String, why: Option<Value>) -> Result<Value, String> {
    go((|| {
        let why = arg_or(why, json!(""))?;
        Ok(match got.as_str() {
            _ if truthy(&why) => why,
            NONE => json!(NO_CARD),
            BUSY => json!(STILL_STARTING),
            _ => json!(OLD_CARD),
        })
    })())
}

/// Port of `press_refusal` (`src/meshpipeline/application/card_view.py:217`).
pub fn press_refusal(got: String) -> Result<Value, String> {
    Ok(json!(match got.as_str() {
        NONE => NO_CARD,
        OLD => OLD_CARD,
        _ => STILL_STARTING,
    }))
}

/// Port of `busy_after` (`src/meshpipeline/application/card_view.py:222`).
pub fn busy_after(row: Option<Value>, card_id: Value, revision: Value) -> Result<Value, String> {
    go((|| {
        let row = arg(row)?;
        if !row.is_null() && is(&get(&row, "state")?, STARTING) {
            return Ok(json!(BUSY));
        }
        let mine = is_card(&row, &unlone(card_id)?, &unlone(revision)?)?;
        let approved = mine
            && is(
                &if truthy(&row) {
                    get(&row, "state")?
                } else {
                    Value::Null
                },
                APPROVED,
            );
        Ok(json!(if approved { AGAIN } else { OLD }))
    })())
}

/// Port of `answer_of` (`src/meshpipeline/application/card_view.py:229`).
pub fn answer_of(row: Value, what: Value) -> Result<Value, String> {
    go((|| {
        let no = (&json!(""), &json!(false));
        let card = shown_card(
            &unlone(row)?,
            &json!(""),
            &json!(""),
            no,
            &json!({"$tuple": [false, ""]}),
        )?;
        let w = unlone(what)?;
        let reply = text_or(&get(&w, "reply")?)?;
        let (job, study, change) = (
            get(&w, "job_id")?,
            get(&w, "study_id")?,
            get(&w, "change_of")?,
        );
        Ok(
            json!({"card": card, "reply": reply, "job_id": job, "study_id": study, "change_of": change}),
        )
    })())
}

/// Port of `failed_words` (`src/meshpipeline/application/card_view.py:235`).
pub fn failed_words(detail: Value) -> Result<Value, String> {
    go((|| {
        let why = text_or(&unlone(detail)?)?;
        let why = if why.is_empty() {
            "something went wrong on our side".to_owned()
        } else {
            why
        };
        Ok(json!(not_started(why.trim_end_matches('.'))))
    })())
}

/// Port of `not_started_why` (`src/meshpipeline/application/card_view.py:241`).
pub fn not_started_why(why: Value) -> Result<Value, String> {
    go((|| Ok(json!(not_started(&trimmed(&unlone(why)?)?))))())
}

/// Port of `not_saved` (`src/meshpipeline/application/card_view.py:246`).
pub fn not_saved(why: Value) -> Result<Value, String> {
    go((|| {
        Ok(json!(format!(
            "It was not saved: {}. Press Proceed to try again.",
            trimmed(&unlone(why)?)?
        )))
    })())
}

/// Port of `plan_started` (`src/meshpipeline/application/card_view.py:251`).
pub fn plan_started(row: Value, reply: Value, job_id: Value, of: Value) -> Result<Value, String> {
    go((|| {
        let (row, of, job) = (unlone(row)?, unlone(of)?, text(&unlone(job_id)?)?);
        let data = get(&row, "data")?;
        let delivered = truthy(&if truthy(&data) {
            get(&data, OF_DELIVERED)?
        } else {
            Value::Null
        });
        let changes = delivered && truthy(&of) && !is(&of, &job);
        let mut out = json!({"reply": unlone(reply)?, "job_id": job});
        if changes {
            out["change_of"] = of;
        }
        Ok(out)
    })())
}

/// Port of `study_line` (`src/meshpipeline/application/card_view.py:257`).
pub fn study_line(n: Value) -> Result<Value, String> {
    go((|| {
        let one = equal(&n, &json!(1));
        let (s, them) = if one { ("", "it") } else { ("s", "them") };
        let n = text(&n)?;
        let head = format!("The study has started: {n} build{s} at once. Opus reports on ");
        Ok(json!(
            head + &format!("{them} in the chat when this round is done.")
        ))
    })())
}

/// Port of `family_line` (`src/meshpipeline/application/card_view.py:263`).
pub fn family_line(n: Value, added: Option<Value>) -> Result<Value, String> {
    go((|| {
        if !truthy(&arg(added)?) {
            return Ok(json!(format!(
                "The mesh family has started: {} meshes at once. They are shown side by side when they are done.",
                text(&n)?
            )));
        }
        let more = more_than_one(&n)?;
        let (es, they) = if more {
            ("es", "They are")
        } else {
            ("", "It is")
        };
        let line = format!(
            "Building {} more mesh{es} in the family. {they} ",
            text(&n)?
        );
        Ok(json!(line + "shown with the others when done."))
    })())
}

/// Port of `saved_line` (`src/meshpipeline/application/card_view.py:272`).
pub fn saved_line(v: Value) -> Result<Value, String> {
    go((|| {
        let v = unlone(v)?;
        let (name, number) = (
            text(&subscript(&v, &json!("name"))?)?,
            text(&subscript(&v, &json!("number"))?)?,
        );
        Ok(json!(format!(
            "Saved {name} v{number}. It is in the Versions window."
        )))
    })())
}

/// `a > x` for a float `x`: a number exactly by value (a bool is one), Python's TypeError for anything else.
fn greater(a: &Value, x: f64) -> R<bool> {
    match kind(a) {
        "float" => Ok(number(a)? > x),
        "int" | "bool" if x.is_nan() => Ok(false),
        "int" | "bool" if x.is_infinite() => Ok(x < 0.0),
        // (an int is above a float when it is above the float's floor)
        "int" | "bool" => Ok(py_int(a)? > py_int(&json!(x.floor()))?),
        k => Err(format!(
            "TypeError: '>' not supported between instances of '{k}' and 'float'"
        )),
    }
}

/// `missing_of`: card_press.missing's decision over the facts read so far - `{"say": text}` once decided, `{"read":
/// fact}` for the next fact it needs.
fn missing_on(row: &Value, facts: &Value) -> R<Value> {
    macro_rules! read {
        ($key:literal) => {
            match holds(facts, &json!($key))? {
                true => subscript(facts, &json!($key))?,
                false => return Ok(json!({ "read": $key })),
            }
        };
    }
    let say = |t: &str| Ok(json!({ "say": t }));
    if row.is_null() || is(&get(row, "state")?, APPROVED) {
        return say("");
    }
    if truthy(&get(row, "unread")?) {
        return say(OLDER_PLAN);
    }
    let kind = get(row, "kind")?;
    let opus = read!("opus");
    if truthy(&opus) {
        if truthy(&read!("answering")) {
            return say(OPUS_ANSWERING);
        }
        let missed = read!("missed");
        if greater(&missed, float_or0(&get(row, "at")?)?)? {
            return say(OPUS_MISSED);
        }
    }
    if ["plan", "study", "family"].iter().any(|k| is(&kind, k)) {
        let reading = read!("reading");
        if !reading.is_null() && is(&subscript(&reading, &json!("state"))?, "running") {
            return say(READING_FIRST);
        }
        let lacks = read!("lacks");
        if truthy(&lacks) {
            return Ok(json!({ "say": lacks }));
        }
    }
    if !(is(&kind, "plan") || is(&kind, "change")) {
        return say("");
    }
    if truthy(&read!("run")) {
        return say(RUN_GOING);
    }
    let going = read!("study");
    if truthy(&going) {
        return say(&STUDY_GOING.replace("{name}", &text(&going)?));
    }
    if is(&kind, "plan") && truthy(&read!("unit")) {
        return say(if truthy(&opus) {
            UNIT_TO_OPUS
        } else {
            UNIT_FIRST
        });
    }
    say("")
}

/// Port of `missing_of` (`src/meshpipeline/application/card_view.py:280`).
pub fn missing_of(row: Option<Value>, facts: Value) -> Result<Value, String> {
    go((|| missing_on(&arg(row)?, &unlone(facts)?))())
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn the_card_asks_for_its_facts_in_order() {
        let row = Some(json!({"state": "waiting", "kind": "plan"}));
        assert_eq!(
            missing_of(row.clone(), json!({})),
            Ok(json!({"read": "opus"}))
        );
        let facts =
            json!({"opus": false, "reading": null, "lacks": "", "run": false, "study": "S"});
        let said = missing_of(row, facts).unwrap();
        assert_eq!(said["say"], json!(STUDY_GOING.replace("{name}", "S")));
    }

    #[test]
    fn a_tenth_rounds_as_python_rounds() {
        assert_eq!(round1(0.25), 0.2);
        assert_eq!(round1(41.26), 41.3);
        assert_eq!(
            not_started("x"),
            "It did not start: x. Nothing is running. Press Proceed to try again."
        );
    }
}
