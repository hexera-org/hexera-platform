//! The Rust port of `src/meshpipeline/application/confirmation_holds.py`: what holds Proceed on the stage - the quick
//! preview still standing, a flow the user stated in words that the form would replace, and "the fluid flows through
//! it" on a part with no way through or a broken surface.

#![forbid(unsafe_code)]

use confirmation_openings_rs::port::py::{int_text, str_or};
use num_bigint::BigInt;
use num_traits::FromPrimitive;
use serde_json::{Value, json};
use turn_rs::port::carry::{call, out_err, unlone};
use turn_rs::port::dicts::py_type;
use turn_rs::port::{at, is_mapping, items, number, py_int};
use vocabulary_rs::port::truthy;

type R<T> = Result<T, String>;

const PREVIEW_HOLD_S: f64 = 60.0;
const STILL_MEASURING: &str = concat!(
    "Still measuring your part: its openings and the clean check are not in yet. It goes on by itself ",
    "in {s} s at most, with or without them."
);
const STILL_MEASURING_FEA: &str = concat!(
    "Still measuring your part: its walls and the clean check are not in yet. It goes on by itself ",
    "in {s} s at most, with or without them."
);
const SAID_INSIDE_STILL_MEASURING: &str = concat!(
    "You said the fluid flows inside the part, and its open ends are still being found. ",
    "It goes on by itself once they show; the panel beside this chat switches it to flow ",
    "around the part if the flow outside it was meant."
);
const SAID_INSIDE_NO_ENDS: &str = concat!(
    "You said the fluid flows inside the part, but its open ends were not found. Marking where the ",
    "fluid goes in and out on the panel beside this chat lets it go on; the panel also switches it ",
    "to flow around the part, to mesh the flow outside it instead."
);
const CAD_REPAIR_MESSAGE: &str = concat!(
    "This part's surface is not closed in one piece ({what}), so the space the fluid ",
    "fills cannot be found. To go on, upload a version with those gaps closed and the ",
    "pieces joined: it is checked again as soon as it arrives."
);
const NO_INSIDE_QUESTION: &str =
    "This part has no openings or inside for fluid. Did you mean flow around it?";
const ONE_MOUTH_QUESTION: &str = concat!(
    "The space inside this part has only one opening, so the fluid has no way through it. ",
    "Did you mean flow around it?"
);

/// `v if isinstance(v, dict) else {}`.
fn mapping(v: &Value) -> Value {
    if is_mapping(v) { v.clone() } else { json!({}) }
}

/// The stored check and its facts, each `{}` when it is no dict.
fn check_and_facts(stored_check: &Value) -> R<(Value, Value)> {
    let check = mapping(stored_check);
    let facts = mapping(&at(&check, "facts")?);
    Ok((check, facts))
}

/// `math.ceil(x)`, with Python's errors.
fn ceil(x: f64) -> R<BigInt> {
    match BigInt::from_f64(x.ceil()) {
        Some(n) => Ok(n),
        None if x.is_nan() => Err("ValueError: cannot convert float NaN to integer".into()),
        None => Err("OverflowError: cannot convert float infinity to integer".into()),
    }
}

/// Port of `preview_hold`.
fn hold(stored_check: &Value, now: &Value, fea: &Value) -> R<String> {
    let (check, facts) = check_and_facts(stored_check)?;
    if at(&facts, "preview")? != Value::Bool(true) || at(&check, "preview")? == "kept" {
        return Ok(String::new());
    }
    let mut held = at(&check, "preview_at")?;
    if !truthy(&held) {
        held = at(&check, "written_at")?;
    }
    let since = if truthy(&held) {
        match number(&held) {
            Ok(x) => x,
            Err(e) if e.starts_with("TypeError: ") || e.starts_with("ValueError: ") => 0.0,
            Err(e) => return Err(e),
        }
    } else {
        0.0
    };
    let now = match py_type(now) {
        "int" | "float" | "bool" => number(now)?,
        kind => {
            return Err(format!(
                "TypeError: unsupported operand type(s) for -: '{kind}' and 'float'"
            ));
        }
    };
    let left = PREVIEW_HOLD_S - (now - since);
    if since == 0.0 || left <= 0.0 {
        return Ok(String::new());
    }
    let s = ceil(left)?.max(BigInt::from(1));
    let words = if truthy(fea) {
        STILL_MEASURING_FEA
    } else {
        STILL_MEASURING
    };
    Ok(words.replace("{s}", &int_text(&s)?))
}

/// `role(o)`: a dict's `role`, an object's (none through the bindings), as a str.
fn role(o: &Value) -> R<String> {
    if is_mapping(o) {
        str_or(&at(o, "role")?)
    } else {
        Ok(String::new())
    }
}

/// The inlets and outlets among `openings or ()`.
fn ports(openings: &Value) -> R<usize> {
    let mut n = 0;
    for o in items(openings)? {
        n += usize::from(["inlet", "outlet"].contains(&role(&o)?.as_str()));
    }
    Ok(n)
}

/// `_user_words`: what the user said, every message joined.
fn user_words(messages: &Value) -> R<String> {
    let mut out = Vec::new();
    for m in items(messages)? {
        if is_mapping(&m) && at(&m, "role")? == "user" {
            out.push(str_or(&at(&m, "content")?)?);
        }
    }
    Ok(out.join(" "))
}

/// Port of `said_flow_held`.
fn said_held(flow: &Value, openings: &Value, stored_check: &Value, messages: &Value) -> R<String> {
    let said = flow_kind_rs::port::words_reading_data(user_words(messages)?)?;
    if at(&said, "tier")? != "said" || at(&said, "kind")? != "internal" {
        return Ok(String::new());
    }
    let (check, facts) = check_and_facts(stored_check)?;
    let measuring = at(&facts, "preview")? == Value::Bool(true) && at(&check, "preview")? != "kept";
    if *flow == "external" {
        return Ok(if measuring {
            SAID_INSIDE_STILL_MEASURING.into()
        } else {
            String::new()
        });
    }
    if *flow == "internal" && !measuring {
        let n = ports(openings)?;
        let inside = mapping(&at(&facts, "inside")?);
        if n < 2 && truthy(&at(&inside, "has_inside")?) {
            return Ok(SAID_INSIDE_NO_ENDS.into());
        }
    }
    Ok(String::new())
}

/// `int(v or default)`.
fn int_or(v: &Value, default: i64) -> R<BigInt> {
    if truthy(v) {
        py_int(v)
    } else {
        Ok(BigInt::from(default))
    }
}

/// Port of `needs_cad_repair`.
fn cad_repair(surface: &Value) -> R<String> {
    if !is_mapping(surface) {
        return Ok(String::new());
    }
    let stray = int_or(&at(surface, "open_edges_not_openings")?, 0)?;
    let pieces = int_or(&at(surface, "pieces")?, 1)?;
    let mut what = Vec::new();
    if stray != BigInt::from(0) {
        let s = if stray == BigInt::from(1) { "" } else { "s" };
        what.push(format!(
            "{} open edge{s} that edge no opening",
            int_text(&stray)?
        ));
    }
    if pieces > BigInt::from(1) {
        what.push(format!("{} loose pieces", int_text(&pieces)?));
    }
    Ok(if what.is_empty() {
        String::new()
    } else {
        CAD_REPAIR_MESSAGE.replace("{what}", &what.join(" and "))
    })
}

/// Port of `flow_question`.
fn question(inside: &Value, openings: &Value, surface: &Value) -> R<String> {
    if ports(openings)? >= 2 || !is_mapping(inside) || at(inside, "mapped")? == Value::Bool(false) {
        return Ok(String::new());
    }
    if truthy(&at(inside, "has_inside")?) {
        return Ok(String::new());
    }
    let broken = cad_repair(surface)?;
    if !broken.is_empty() {
        return Ok(broken);
    }
    let mut mouths: Option<BigInt> = None;
    for n in items(&at(inside, "mouths_per_passage")?)? {
        let n = py_int(&n)?;
        if mouths.as_ref().is_none_or(|m| n > *m) {
            mouths = Some(n);
        }
    }
    Ok(if mouths == Some(BigInt::from(1)) {
        ONE_MOUTH_QUESTION.into()
    } else {
        NO_INSIDE_QUESTION.into()
    })
}

fn opt(v: Option<Value>) -> R<Value> {
    unlone(v.unwrap_or(Value::Null))
}

/// Port of `preview_hold` (`src/meshpipeline/application/confirmation_holds.py:47`).
pub fn preview_hold(
    stored_check: Option<serde_json::Value>,
    now: serde_json::Value,
    fea: Option<serde_json::Value>,
) -> Result<String, String> {
    let _call = call();
    let got = (|| hold(&opt(stored_check)?, &unlone(now)?, &opt(fea)?))();
    got.map_err(out_err)
}

/// Port of `said_flow_held` (`src/meshpipeline/application/confirmation_holds.py:80`).
pub fn said_flow_held(
    flow: Option<serde_json::Value>,
    openings: serde_json::Value,
    stored_check: Option<serde_json::Value>,
    messages: serde_json::Value,
) -> Result<String, String> {
    let _call = call();
    let got = (|| {
        let (f, o) = (opt(flow)?, unlone(openings)?);
        said_held(&f, &o, &opt(stored_check)?, &unlone(messages)?)
    })();
    got.map_err(out_err)
}

/// Port of `needs_cad_repair` (`src/meshpipeline/application/confirmation_holds.py:113`).
pub fn needs_cad_repair(surface: Option<serde_json::Value>) -> Result<String, String> {
    opt(surface).and_then(|s| cad_repair(&s)).map_err(out_err)
}

/// Port of `flow_question` (`src/meshpipeline/application/confirmation_holds.py:126`).
pub fn flow_question(
    inside: Option<serde_json::Value>,
    openings: serde_json::Value,
    surface: Option<serde_json::Value>,
) -> Result<String, String> {
    let _call = call();
    let got = (|| question(&opt(inside)?, &unlone(openings)?, &opt(surface)?))();
    got.map_err(out_err)
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn a_hold_counts_the_seconds_left_up() {
        let check = json!({"facts": {"preview": true}, "preview_at": 100.0});
        let (no, yes) = (json!(false), json!(true));
        let early = hold(&check, &json!(100.5), &no).ok();
        assert_eq!(early, Some(STILL_MEASURING.replace("{s}", "60")));
        assert_eq!(hold(&check, &json!(161.0), &yes).ok(), Some(String::new()));
    }

    #[test]
    fn nothing_carried_outlives_the_call() {
        let said = json!([{"role": "system", "content": {"$utf16": [104, 105, 0xD83D]}}]);
        assert_eq!(
            said_flow_held(None, json!([]), None, said),
            Ok(String::new())
        );
        assert!(!turn_rs::port::carry::carrying());
    }
}
