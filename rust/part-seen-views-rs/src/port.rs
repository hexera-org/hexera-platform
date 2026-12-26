//! The Rust port of `src/meshpipeline/application/part_seen_views.py`: the part's views and the look's words
//! (CHAT-llm9) - which of the scout's pictures are looked at, the scout's measured facts said for the vision call, and
//! the model's answer kept in the stored shape.

#![forbid(unsafe_code)]

use serde_json::{Map, Value, json};
use turn_rs::port::carry::{call, out_err, relone, unlone};
use turn_rs::port::dicts::marker;
use turn_rs::port::{at, is_mapping, items, number, py_str};
use vocabulary_rs::port::truthy;

type R<T> = Result<T, String>;

/// VIEWS, MAX_VIEWS.
const VIEWS: [&str; 5] = ["iso", "front", "side", "top", "overview"];
const MAX_VIEWS: i64 = 4;

/// An export's answer: its arguments' lone surrogates carried, its value and error handed back as Python's.
fn go<T>(f: impl FnOnce() -> R<T>, back: impl FnOnce(T) -> T) -> R<T> {
    let _call = call();
    f().map(back).map_err(out_err)
}

/// Whether a Python error is one of `classes` (an `except (...)` that catches it).
fn caught(e: &str, classes: &[&str]) -> bool {
    classes
        .iter()
        .any(|c| e.split_once(':').map_or(e, |(k, _)| k) == *c)
}

/// `xs[:limit]`.
fn head<T>(mut xs: Vec<T>, limit: i64) -> Vec<T> {
    let n = xs.len() as i64;
    let end = if limit < 0 {
        (n + limit).max(0)
    } else {
        limit.min(n)
    };
    xs.truncate(end as usize);
    xs
}

/// Port of `pick_views`: the views looked at - iso, then front / side / top, then the overview - at most `limit`.
pub fn pick_views(snapshots: Option<Value>, limit: Option<i64>) -> Result<Vec<Value>, String> {
    go(
        || {
            let snapshots = unlone(snapshots.unwrap_or_default())?;
            let mut by_name: Vec<(String, Value)> = Vec::new();
            for s in items(&snapshots)? {
                if !is_mapping(&s) || !truthy(&at(&s, "object_key")?) {
                    continue;
                }
                let name = py_str(&at(&s, "name")?)?;
                match by_name.iter_mut().find(|(k, _)| *k == name) {
                    Some(slot) => slot.1 = s,
                    None => by_name.push((name, s)),
                }
            }
            let got = VIEWS
                .iter()
                .filter_map(|n| by_name.iter().find(|(k, _)| k == n).map(|(_, s)| s.clone()))
                .collect();
            Ok(head(got, limit.unwrap_or(MAX_VIEWS)))
        },
        |v: Vec<Value>| v.into_iter().map(relone).collect(),
    )
}

/// `f"{float(v):{spec}g}"`.
fn g(v: &Value, p: usize) -> R<String> {
    Ok(measured_setup_rs::port::g(number(v)?, p))
}

/// `" x ".join(f"{float(v):.4g}" for v in xs)`.
fn sizes(xs: &Value) -> R<String> {
    Ok(items(xs)?
        .iter()
        .map(|v| g(v, 4))
        .collect::<R<Vec<_>>>()?
        .join(" x "))
}

/// `str(v or default)`.
fn str_or(v: &Value, default: &str) -> R<String> {
    if truthy(v) {
        py_str(v)
    } else {
        Ok(default.to_owned())
    }
}

/// A list or a tuple's items (`isinstance(v, (list, tuple))`), None for anything else.
fn sequence(v: &Value) -> Option<Vec<Value>> {
    match (marker(v), v) {
        (None, Value::Array(a)) | (Some(("$tuple", Value::Array(a))), _) => Some(a.clone()),
        _ => None,
    }
}

/// One body's line (`bits`): its name, then its size and holes until one raises a TypeError or ValueError.
fn body_bits(b: &Value) -> R<Vec<String>> {
    let mut bits = vec![str_or(&at(b, "name")?, "a body")?];
    let tried: R<()> = (|| {
        if truthy(&at(b, "size_mm")?) {
            bits.push(format!("size {} mm", sizes(&at(b, "size_mm")?)?));
        }
        for h in items(&at(b, "holes")?)?.into_iter().take(4) {
            if is_mapping(&h) && truthy(&at(&h, "diameter_mm")?) {
                let count = str_or(&at(&h, "count")?, "1")?;
                bits.push(format!(
                    "{count} hole(s) of {} mm",
                    g(&at(&h, "diameter_mm")?, 3)?
                ));
            }
        }
        Ok(())
    })();
    match tried {
        Err(e) if !caught(&e, &["TypeError", "ValueError"]) => Err(e),
        _ => Ok(bits),
    }
}

/// Port of `facts_text`: the scout's measured facts, said for the vision call.
pub fn facts_text(facts: Value, bodies: Option<Value>) -> Result<Value, String> {
    go(
        || {
            let facts = unlone(facts)?;
            let bodies = unlone(bodies.unwrap_or_else(|| json!({"$tuple": []})))?;
            let mut lines: Vec<String> = Vec::new();
            let size = at(&facts, "size_mm")?;
            if sequence(&size).is_some_and(|s| s.len() == 3) {
                match sizes(&size) {
                    Ok(s) => lines.push(format!(
                        "Overall size: {s} mm (in the unit the file declares; sometimes that unit is wrong)."
                    )),
                    Err(e) if !caught(&e, &["TypeError", "ValueError"]) => return Err(e),
                    Err(_) => {}
                }
            }
            if turn_rs::port::equal(&at(&facts, "read_as")?, &json!("mesh")) {
                lines.push(
                    "The file is a triangle mesh, so the measurements are close, not exact.".into(),
                );
            }
            let rows: Vec<Value> = items(&bodies)?.into_iter().filter(is_mapping).collect();
            if !rows.is_empty() {
                lines.push(format!("Bodies: {}.", rows.len()));
                for b in rows.iter().take(6) {
                    lines.push(format!("  - {}", body_bits(b)?.join(", ")));
                }
            }
            let openings = items(&at(&facts, "openings")?)?
                .into_iter()
                .filter(is_mapping)
                .count();
            if openings > 0 {
                lines.push(format!(
                    "The measuring step found {openings} opening(s) (numbered stickers in the pictures)."
                ));
            }
            let name = at(&facts, "part_name")?;
            if truthy(&name) {
                let name: String = py_str(&name)?.chars().take(80).collect();
                lines.push(format!("The file names the part: {name}."));
            }
            lines.push("Axis marker in every picture: red +X, green +Y, blue +Z.".into());
            Ok(json!(lines.join("\n")))
        },
        relone,
    )
}

/// `str(x).strip()`.
fn stripped(x: &Value) -> R<String> {
    Ok(bearer_rs::port::py_strip(&py_str(x)?).to_owned())
}

/// `_list(v, n)`: the texts of a list or tuple, stripped, cut at 160, the blank ones left out; at most `n`.
fn texts(v: &Value, n: usize) -> R<Vec<Value>> {
    let mut out = Vec::new();
    for x in sequence(v).unwrap_or_default() {
        let s = stripped(&x)?;
        if !s.is_empty() {
            out.push(json!(s.chars().take(160).collect::<String>()));
        }
    }
    out.truncate(n);
    Ok(out)
}

/// `round(x, 2)` (the correctly rounded decimal, halves to even).
fn round2(x: f64) -> f64 {
    format!("{x:.2}").parse().unwrap_or(x)
}

/// Port of `sanitized`: the model's answer, kept only in the stored shape; None when it holds no summary.
pub fn sanitized(answer: Value) -> Result<Option<Value>, String> {
    go(
        || {
            let answer = unlone(answer)?;
            if !is_mapping(&answer) {
                return Ok(None);
            }
            let summary =
                bearer_rs::port::py_strip(&str_or(&at(&answer, "summary")?, "")?).to_owned();
            if summary.is_empty() {
                return Ok(None);
            }
            let conf = at(&answer, "confidence")?;
            let conf = match if truthy(&conf) {
                number(&conf)
            } else {
                Ok(0.0)
            } {
                Ok(x) => {
                    let low = if x > 0.0 { x } else { 0.0 };
                    if 1.0 > low { low } else { 1.0 }
                }
                Err(e) if caught(&e, &["TypeError", "ValueError"]) => 0.0,
                Err(e) => return Err(e),
            };
            let mut out = Map::new();
            out.insert(
                "summary".into(),
                json!(summary.chars().take(300).collect::<String>()),
            );
            out.insert(
                "features".into(),
                json!(texts(&at(&answer, "features")?, 12)?),
            );
            out.insert(
                "likely_use".into(),
                json!(texts(&at(&answer, "likely_use")?, 6)?),
            );
            out.insert("confidence".into(), json!(round2(conf)));
            Ok(Some(Value::Object(out)))
        },
        |v: Option<Value>| v.map(relone),
    )
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn slices_and_rounds_as_python() {
        assert_eq!(head(vec![1, 2, 3], -1), vec![1, 2]);
        assert_eq!(head(vec![1, 2, 3], -9), Vec::<i32>::new());
        assert_eq!((round2(0.675), round2(0.125)), (0.68, 0.12));
    }
}
