//! The Rust port of `src/meshpipeline/application/engineer_ask.py`: what a message to Opus is queued with - every word
//! the user said, whether the plan's approval leaves room for Opus's first plan, the turn's own fields, the line of keys
//! asked lately, whether the words answer the last turn's question, the faces named with a role, an older session's
//! flow through the part, and the talk task's arguments. Chat text may hold a lone surrogate (half an emoji): every
//! value is carried through `turn_rs::port::carry`.

#![forbid(unsafe_code)]

use serde_json::{Map, Value, json};
use turn_rs::port::carry::{answer, call, unlone};
use turn_rs::port::dicts::{dict_value, items_of, py_dict, py_type};
use turn_rs::port::{at, at_or, equal, is_mapping, items, py_str, str_or_empty};
use vocabulary_rs::port::truthy;

type R<T> = Result<T, String>;

/// a talk turn's slot mark: nobody typed its text (a card's press)
pub const NOBODY_TYPED: &str = "nobody_typed";
/// a talk turn's slot field: what the app did for the message
pub const TOLD: &str = "told";
/// how many turns the line remembers
pub const MAX_TURNS: usize = 60;
/// `approval.AWAITING`: a plan waiting for its Proceed
const AWAITING: &str = "awaiting_confirmation";
/// `engineer_state.ENDED`: a turn that has ended
const ENDED: [&str; 3] = ["done", "failed", "stopped"];

/// `s.strip()`: Python's whitespace taken off both ends.
fn strip(s: &str) -> &str {
    s.trim_matches(display_names_rs::port::py_space)
}

/// `str(v or "")`.
fn text_or_empty(v: &Value) -> R<String> {
    if truthy(v) {
        str_or_empty(v)
    } else {
        Ok(String::new())
    }
}

/// `v == text`.
fn is(v: &Value, text: &str) -> bool {
    equal(v, &json!(text))
}

/// `dict(v)`, with Python's errors (a falsy value that cannot be iterated is no mapping either).
fn dict_of(v: &Value) -> R<Value> {
    if !truthy(v) && matches!(py_type(v), "int" | "float" | "bool" | "NoneType") {
        return Err(format!(
            "TypeError: '{}' object is not iterable",
            py_type(v)
        ));
    }
    Ok(dict_value(py_dict(&Some(v.clone()))?))
}

/// A dict of str keys, in order.
fn object(pairs: Vec<(&str, Value)>) -> Value {
    let m: Map<String, Value> = pairs.into_iter().map(|(k, v)| (k.to_owned(), v)).collect();
    Value::Object(m)
}

/// Port of `users_words`: every word the user said so far, verbatim, one message a line.
pub fn users_words(messages: Value) -> Result<Value, String> {
    let _call = call();
    answer((|| {
        let mut said = Vec::new();
        for m in items(&unlone(messages)?)? {
            if is_mapping(&m) && is(&at(&m, "role")?, "user") {
                let content = at(&m, "content")?;
                let text = text_or_empty(&content)?;
                if !strip(&text).is_empty() && !user_notes_rs::port::system_written_plain(content)?
                {
                    said.push(text);
                }
            }
        }
        Ok(json!(said.join("\n")))
    })())
}

/// Port of `plan_waits`: no approval yet, or one still waiting for its Proceed.
pub fn plan_waits(gate: Value) -> Result<bool, String> {
    let _call = call();
    let status = at_or(&at_or(&unlone(gate)?, "approval")?, "status")?;
    Ok(status.is_null() || is(&status, "") || is(&status, AWAITING))
}

/// Port of `turn_mine`: what the slot and the latest pointer both keep of the message.
pub fn turn_mine(
    now: Value,
    ctx: Option<Value>,
    pressed: bool,
    told: Value,
    running: bool,
    job_id: Value,
) -> Result<Value, String> {
    let _call = call();
    answer((|| {
        let (ctx, told, job) = (
            unlone(ctx.unwrap_or_default())?,
            unlone(told)?,
            unlone(job_id)?,
        );
        let told_now = !strip(&text_or_empty(&told)?).is_empty();
        let mine = [
            (true, "since", unlone(now)?),
            (truthy(&ctx), "context", ctx),
            (pressed, NOBODY_TYPED, json!(true)),
            (told_now, TOLD, json!(py_str(&told)?)),
            (running && truthy(&job), "job_id", json!(py_str(&job)?)),
        ];
        Ok(object(
            mine.into_iter()
                .filter(|m| m.0)
                .map(|(_, k, v)| (k, v))
                .collect(),
        ))
    })())
}

/// Port of `asked_line`: the keys asked lately, in order, with this message's last.
pub fn asked_line(before: Value, key: Value) -> Result<Value, String> {
    let _call = call();
    answer((|| {
        let (before, key) = (unlone(before)?, unlone(key)?);
        let asked = items(&at(&before, "asked")?)?.into_iter().filter(truthy);
        let mut line = asked
            .map(|k| py_str(&k).map(Value::String))
            .collect::<R<Vec<_>>>()?;
        let mut kept = line.split_off(line.len().saturating_sub(MAX_TURNS - 1));
        kept.push(key);
        Ok(Value::Array(kept))
    })())
}

/// Port of `answers_question`: the last turn has ended and these words were typed.
pub fn answers_question(before: Value, pressed: bool) -> Result<bool, String> {
    let _call = call();
    let before = unlone(before)?;
    if !truthy(&at(&before, "key")?) {
        return Ok(false);
    }
    let status = at(&before, "status")?;
    Ok(ENDED.iter().any(|e| is(&status, e)) && !pressed)
}

/// Port of `talk_kwargs`: the talk task's arguments, in the order the task is sent them.
#[expect(
    clippy::too_many_arguments,
    reason = "the original's own twelve parameters"
)]
pub fn talk_kwargs(
    session_id: Value,
    owner_id: Value,
    key: Value,
    text: Value,
    faces: Value,
    source: Option<Value>,
    purpose: Value,
    named: Value,
    flow: Value,
    images: Value,
    running: bool,
    job_id: Value,
) -> Result<Value, String> {
    let _call = call();
    answer((|| {
        let owner_id = json!(py_str(&unlone(owner_id)?)?);
        let text = json!(text_or_empty(&unlone(text)?)?);
        let picked = items(&unlone(faces)?)?
            .iter()
            .map(dict_of)
            .collect::<R<Vec<_>>>()?;
        let (purpose, named, flow) = (unlone(purpose)?, unlone(named)?, unlone(flow)?);
        let job = json!(text_or_empty(&unlone(job_id)?)?);
        let all = [
            (true, "session_id", unlone(session_id)?),
            (true, "owner_id", owner_id),
            (true, "key", unlone(key)?),
            (true, "text", text),
            (true, "faces", Value::Array(picked)),
            (true, "source", unlone(source.unwrap_or_default())?),
            (!is(&purpose, "fea"), "purpose", purpose),
            (truthy(&named), "named", named),
            (truthy(&flow), "flow", flow),
            (true, "images", unlone(images)?),
            (running, "running", json!(true)),
            (running, "job_id", job),
        ];
        Ok(object(
            all.into_iter()
                .filter(|a| a.0)
                .map(|(_, k, v)| (k, v))
                .collect(),
        ))
    })())
}

/// Port of `named_of_data`: the faces named with a role on an FEA session (`fea_engineer.named_roles`), [] on any other.
pub fn named_of_data(
    purpose: Value,
    on_record: bool,
    intake_patches: Value,
) -> Result<Value, String> {
    let _call = call();
    answer((|| {
        let (purpose, patches) = (unlone(purpose)?, unlone(intake_patches)?);
        if is(&purpose, "cfd") || on_record {
            return Ok(json!([]));
        }
        let (mut out, mut seen) = (Vec::new(), Vec::<String>::new());
        for p in items(&patches)?.into_iter().filter(is_mapping) {
            let name = strip(&text_or_empty(&at(&p, "name")?)?).to_owned();
            if name.is_empty() || seen.contains(&name) {
                continue;
            }
            seen.push(name.clone());
            let kind = at(&p, "type")?;
            let role = if truthy(&kind) { kind } else { at(&p, "role")? };
            let role = strip(&text_or_empty(&role)?).to_owned();
            out.push(object(vec![("name", json!(name)), ("role", json!(role))]));
        }
        Ok(Value::Array(out))
    })())
}

/// Port of `older_flow`: a flow through the part, with the openings its last plan named.
pub fn older_flow(intake_patches: Value) -> Result<Value, String> {
    let _call = call();
    answer((|| {
        let patches = items(&unlone(intake_patches)?)?;
        let kept = Value::Array(
            patches
                .iter()
                .filter_map(items_of)
                .map(dict_value)
                .collect(),
        );
        Ok(object(vec![
            ("flow_topology", json!("internal")),
            ("intake_patches", kept),
        ]))
    })())
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn the_users_words_and_the_line() {
        let said = json!([{"role": "user", "content": "2 mm"}, {"role": "user", "content": " "}, {"role": "user", "content": 5}]);
        assert_eq!(users_words(said), Ok(json!("2 mm\n5")));
        assert_eq!(
            asked_line(json!({"asked": [0, "", 3]}), json!(1)),
            Ok(json!(["3", 1]))
        );
        assert!(plan_waits(json!([1])).is_err());
    }
}
