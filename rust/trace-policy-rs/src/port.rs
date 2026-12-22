//! The Rust port of `src/meshpipeline/trace/policy.py`: what a trace event (reasoning, a tool call, its result, an
//! inspection picture) may show on the public page under a trace mode, with `labels.public_label` (the safe label of a
//! tool). The mode is given (`project_in`); `project` and `current_mode`, which read it from settings, stay in Python.
//! Strings are scrubbed by sanitizer-rs; a lone surrogate (a text cut mid-emoji) is carried as turn-rs carries it.

#![forbid(unsafe_code)]

use num_bigint::Sign;
use sanitizer_rs::port::clean::{dict_items, payload, scrub, text_of};
use serde_json::{Value, json};
use turn_rs::port::carry::{answer, call, unlone};
use turn_rs::port::dicts::{dict_value, hashable, py_type};
use turn_rs::port::{int, py_int};
use vocabulary_rs::port::truthy;

type R<T> = Result<T, String>;
type Pairs = Vec<(Value, Value)>;

const RAW: &str = "raw";
const MAX_REASONING: i64 = 20_000;
const MAX_IMAGE_BYTES: usize = 4_000_000;
const TRACE_TYPES: [&str; 4] = ["reasoning", "tool_call", "tool_result", "screenshot"];

/// `labels.GENERIC`, and `labels.SAFE_LABELS`: an internal tool name and its approved public label.
const GENERIC: &str = "Performed application action";
const SAFE_LABELS: [(&str, &str); 25] = [
    ("submit_requirements", "Submitted requirements"),
    ("propose_engine_selection", "Proposed a meshing approach"),
    (
        "recommend_compatible_engines",
        "Checked compatible approaches",
    ),
    ("preview_selected_admission", "Validated configuration"),
    ("geometry_report", "Inspected the geometry"),
    ("measure_scales", "Measured the geometry"),
    ("configure_mesh", "Set the meshing strategy"),
    ("write_file", "Generated file"),
    ("read_file", "Read a configuration file"),
    ("list_directory", "Checked the workspace"),
    ("run_python", "Computed mesh sizing"),
    ("run_mesh", "Started mesh generation"),
    ("submit_mesh", "Submitted the mesh"),
    ("set_camera_preset", "Adjusted inspection view"),
    ("move_camera", "Adjusted inspection view"),
    ("rotate_camera", "Adjusted inspection view"),
    ("zoom", "Adjusted inspection view"),
    ("zoom_to_region", "Adjusted inspection view"),
    ("go_to_coordinates", "Adjusted inspection view"),
    ("set_navigation_defaults", "Adjusted inspection view"),
    ("reset_view", "Adjusted inspection view"),
    ("inspect_region", "Inspected mesh region"),
    ("toggle_patch", "Inspected mesh region"),
    ("submit_findings", "Finalized review findings"),
    ("web_search", "Checked reference material"),
];

/// `str.isspace()` of one character.
fn python_space(c: char) -> bool {
    c.is_whitespace() || ('\u{1c}'..='\u{1f}').contains(&c)
}

/// `not s.strip()`.
fn blank(s: &str) -> bool {
    s.chars().all(python_space)
}

/// `labels.public_label(tool_name)` (its warning for an unknown tool is a log line, not an answer).
fn public_label(tool_name: &str) -> String {
    let name = tool_name.trim_matches(python_space);
    let hit = SAFE_LABELS.iter().find(|(k, _)| *k == name);
    hit.map_or(GENERIC, |(_, label)| label).to_owned()
}

/// `data.get(key)`, or Python's AttributeError when `data` is no dict.
fn get(data: &Value, key: &str) -> R<Value> {
    let items = dict_items(data).ok_or_else(|| {
        format!(
            "AttributeError: '{}' object has no attribute 'get'",
            py_type(data)
        )
    })?;
    let hit = items.into_iter().find(|(k, _)| k.as_str() == Some(key));
    Ok(hit.map_or(Value::Null, |(_, v)| v))
}

/// `str(data.get(key) or default)`.
fn text_or(data: &Value, key: &str, default: &str) -> R<String> {
    let v = get(data, key)?;
    if truthy(&v) {
        text_of(&v)
    } else {
        Ok(default.to_owned())
    }
}

/// `scrub_text(str(data.get(key) or ""), limit=limit)`.
fn scrubbed(data: &Value, key: &str, limit: i64) -> R<Value> {
    Ok(json!(scrub(&text_or(data, key, "")?, limit)))
}

/// `_int_or_none(v)`: a count of zero or more, else None; int()'s other errors (an infinity) propagate.
fn int_or_none(v: &Value) -> R<Value> {
    if matches!(v, Value::Null | Value::Bool(_)) {
        return Ok(Value::Null);
    }
    match py_int(v) {
        Ok(i) if i.sign() != Sign::Minus => Ok(int(&i)),
        Ok(_) => Ok(Value::Null),
        Err(e) if e.starts_with("TypeError:") || e.starts_with("ValueError:") => Ok(Value::Null),
        Err(e) => Err(e),
    }
}

/// The raw mode's real tool name: `scrub_text(name, limit=120) or None`.
fn raw_name(name: &str) -> Value {
    let s = scrub(name, 120);
    if s.is_empty() { Value::Null } else { json!(s) }
}

fn reasoning(data: &Value, mode: &str) -> R<Pairs> {
    let mut out: Pairs = vec![
        (json!("id"), scrubbed(data, "id", 128)?),
        (json!("agent"), scrubbed(data, "agent", 64)?),
        (json!("phase"), json!(text_or(data, "phase", "started")?)),
        (json!("status"), json!(text_or(data, "status", "active")?)),
        (
            json!("duration_ms"),
            int_or_none(&get(data, "duration_ms")?)?,
        ),
        (
            json!("token_count"),
            int_or_none(&get(data, "token_count")?)?,
        ),
        (json!("content"), Value::Null),
    ];
    if mode == RAW
        && let Value::String(content) = get(data, "content")?
        && !blank(&content)
    {
        out[6].1 = json!(scrub(&content, MAX_REASONING));
    }
    Ok(out)
}

fn tool_call(data: &Value, mode: &str) -> R<Pairs> {
    let name = text_or(data, "tool_name", "")?;
    let mut out: Pairs = vec![
        (json!("id"), scrubbed(data, "id", 128)?),
        (json!("agent"), scrubbed(data, "agent", 64)?),
        (json!("public_label"), json!(public_label(&name))),
        (json!("status"), json!(text_or(data, "status", "started")?)),
        (json!("tool_name"), Value::Null),
        (json!("arguments"), Value::Null),
    ];
    if mode == RAW {
        out[4].1 = raw_name(&name);
        out[5].1 = payload(&get(data, "arguments")?);
    }
    Ok(out)
}

fn tool_result(data: &Value, mode: &str) -> R<Pairs> {
    let name = text_or(data, "tool_name", "")?;
    let mut out: Pairs = vec![
        (json!("id"), scrubbed(data, "id", 128)?),
        (json!("tool_call_id"), scrubbed(data, "tool_call_id", 128)?),
        (json!("agent"), scrubbed(data, "agent", 64)?),
        (json!("public_label"), json!(public_label(&name))),
        (json!("status"), json!(text_or(data, "status", "success")?)),
        (
            json!("duration_ms"),
            int_or_none(&get(data, "duration_ms")?)?,
        ),
        (json!("tool_name"), Value::Null),
        (json!("result"), Value::Null),
    ];
    if mode == RAW {
        out[6].1 = raw_name(&name);
        out[7].1 = payload(&get(data, "result")?);
    }
    Ok(out)
}

fn screenshot(data: &Value, mode: &str) -> R<Option<Pairs>> {
    if mode != RAW {
        return Ok(None);
    }
    let Value::String(img) = get(data, "image")? else {
        return Ok(None);
    };
    if blank(&img) || img.chars().count() > MAX_IMAGE_BYTES {
        return Ok(None);
    }
    let mut out: Pairs = vec![(json!("image"), json!(img))];
    let meta = get(data, "meta")?;
    if dict_items(&meta).is_some() {
        let safe_meta = payload(&meta);
        if truthy(&safe_meta) {
            out.push((json!("meta"), safe_meta));
        }
    }
    Ok(Some(out))
}

/// `project_in(wire, mode)` of a wire already carried; `None` keeps the wire as it came.
fn project(wire: &Value, mode: &str) -> R<Option<Option<Value>>> {
    let Some(items) = dict_items(wire) else {
        return Ok(Some(None));
    };
    let kind = get(wire, "type")?;
    hashable(&kind)?;
    let Some(kind) = kind.as_str().filter(|k| TRACE_TYPES.contains(k)) else {
        return Ok(None);
    };
    let keep = |names: &[&str], wanted: bool| -> Pairs {
        let named = |k: &Value| k.as_str().is_some_and(|k| names.contains(&k));
        items
            .iter()
            .filter(|(k, _)| named(k) == wanted)
            .cloned()
            .collect()
    };
    if kind == "screenshot" {
        let Some(shot) = screenshot(wire, mode)? else {
            return Ok(Some(None));
        };
        let mut out = keep(&["image", "meta"], false);
        out.extend(shot);
        return Ok(Some(Some(dict_value(out))));
    }
    let mut out = keep(
        &["type", "stage", "ts", "sequence", "seq", "event_id"],
        true,
    );
    out.extend(match kind {
        "reasoning" => reasoning(wire, mode)?,
        "tool_call" => tool_call(wire, mode)?,
        _ => tool_result(wire, mode)?,
    });
    Ok(Some(Some(dict_value(out))))
}

/// An export over carried values: lone surrogates in, and back out as Python's own.
fn carried(data: serde_json::Value, f: impl FnOnce(&Value) -> R<Pairs>) -> R<Value> {
    answer(unlone(data).and_then(|d| f(&d)).map(dict_value))
}

/// Port of `project_reasoning` (`src/meshpipeline/trace/policy.py:56`).
pub fn project_reasoning(
    data: serde_json::Value,
    mode: String,
) -> Result<serde_json::Value, String> {
    let _call = call();
    carried(data, |d| reasoning(d, &mode))
}

/// Port of `project_tool_call` (`src/meshpipeline/trace/policy.py:81`).
pub fn project_tool_call(
    data: serde_json::Value,
    mode: String,
) -> Result<serde_json::Value, String> {
    let _call = call();
    carried(data, |d| tool_call(d, &mode))
}

/// Port of `project_tool_result` (`src/meshpipeline/trace/policy.py:97`).
pub fn project_tool_result(
    data: serde_json::Value,
    mode: String,
) -> Result<serde_json::Value, String> {
    let _call = call();
    carried(data, |d| tool_result(d, &mode))
}

/// Port of `project_screenshot` (`src/meshpipeline/trace/policy.py:118`).
pub fn project_screenshot(
    data: serde_json::Value,
    mode: String,
) -> Result<Option<serde_json::Value>, String> {
    let got = unlone(data).and_then(|d| screenshot(&d, &mode));
    match got {
        Ok(None) => Ok(None),
        other => answer(other.map(|s| dict_value(s.unwrap_or_default()))).map(Some),
    }
}

/// Port of `project_in` (`src/meshpipeline/trace/policy.py:147`).
pub fn project_in(
    wire: serde_json::Value,
    mode: String,
) -> Result<Option<serde_json::Value>, String> {
    let got = unlone(wire.clone()).and_then(|w| project(&w, &mode));
    match got {
        Ok(None) => Ok(Some(wire)),
        Ok(Some(None)) => Ok(None),
        Ok(Some(Some(v))) => answer(Ok(v)).map(Some),
        Err(e) => answer(Err(e)).map(Some),
    }
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn safe_mode_shows_activity_only() {
        let wire = json!({"type": "reasoning", "stage": "builder", "seq": 3, "content": "thinking", "x": 1});
        let out = project_in(wire, "safe".into()).ok().flatten();
        let content = out.as_ref().and_then(|o| o.get("content"));
        assert_eq!(content, Some(&Value::Null));
        assert!(
            out.as_ref()
                .is_some_and(|o| o.get("x").is_none() && o.get("seq").is_some())
        );
    }

    #[test]
    fn an_unknown_tool_gets_the_generic_label() {
        assert_eq!(public_label("  run_mesh "), "Started mesh generation");
        assert_eq!(public_label("secret_tool"), GENERIC);
    }

    #[test]
    fn a_picture_is_dropped_in_safe_mode() {
        let wire = json!({"type": "screenshot", "image": "aGk="});
        assert_eq!(project_in(wire, "safe".into()), Ok(None));
    }

    #[test]
    fn nothing_carried_outlives_the_call() {
        let data = json!({"id": "r1", "content": {"$utf16": [104, 105, 0xD83D]}});
        let out = project_reasoning(data, RAW.into()).unwrap();
        assert_eq!(out["content"], json!({"$codepoints": [104, 105, 0xD83D]}));
        assert!(!turn_rs::port::carry::carrying());
    }
}
