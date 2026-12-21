//! The Rust port of `src/meshpipeline/application/projects.py` (the naming helpers).
//! `group`, `run_item` and the async readers stay in Python; the front door's glue assembles the
//! list from these and the repository's rows.

#![forbid(unsafe_code)]

use serde_json::{Value, json};
use turn_rs::port::capitalize;

const NAME_MAX: usize = 120;

/// Python `str.isspace` (also what `\s` matches in a `str` pattern).
fn py_space(c: char) -> bool {
    c.is_whitespace() || ('\u{1c}'..='\u{1f}').contains(&c)
}

/// `[a-z0-9_]` under `re.IGNORECASE`: ASCII letters both cases, digits, `_`, and the characters
/// Python folds onto ASCII letters (`ı` `İ` onto i, `ſ` onto s, the Kelvin sign onto k).
fn ext_char(c: char) -> bool {
    c.is_ascii_alphanumeric()
        || c == '_'
        || matches!(c, '\u{131}' | '\u{130}' | '\u{17f}' | '\u{212a}')
}

/// `re.sub(r"\.[a-z0-9_]+$", "", s, flags=re.I)`: the leftmost `.` followed only by extension
/// characters up to the end (or a final newline, which `$` also stops before) goes, with them.
fn drop_extension(s: &str) -> String {
    let (body, tail) = s.strip_suffix('\n').map_or((s, ""), |b| (b, "\n"));
    let cut = body.char_indices().find(|&(i, c)| {
        c == '.' && body[i + 1..].chars().next().is_some() && body[i + 1..].chars().all(ext_char)
    });
    match cut {
        Some((i, _)) => format!("{}{tail}", &body[..i]),
        None => s.to_owned(),
    }
}

/// Port of `file_title` (`src/meshpipeline/application/projects.py:24`).
pub fn file_title(file: Option<String>) -> Result<String, String> {
    let file = file.unwrap_or_default();
    let last = file.rsplit(['\\', '/']).next().unwrap_or("");
    let base = drop_extension(last);
    // re.sub(r"[_-]+", " ", base).strip()
    let mut spaced = String::with_capacity(base.len());
    let mut in_run = false;
    for c in base.chars() {
        let joiner = c == '_' || c == '-';
        if !joiner {
            spaced.push(c);
        } else if !in_run {
            spaced.push(' ');
        }
        in_run = joiner;
    }
    let base = spaced.trim_matches(py_space);
    let mut chars = base.chars();
    Ok(match chars.next() {
        Some(first) => first.to_uppercase().chain(chars).collect(),
        None => String::new(),
    })
}

/// Python `repr` of a float: shortest round-trip digits, `1e+16` style outside 1e-4..1e16.
fn repr_float(x: f64) -> String {
    if !x.is_finite() {
        return if x.is_nan() {
            "nan"
        } else if x > 0.0 {
            "inf"
        } else {
            "-inf"
        }
        .into();
    }
    // the shortest digits, a tie between two spellings rounded to even as Python does (Rust rounds it up)
    let shortest = format!("{:e}", x.abs());
    let n = shortest.find('e').map_or(0, |e| e.saturating_sub(2));
    let sci = format!("{x:.n$e}");
    let (mant, exp) = sci.split_once('e').unwrap_or((&sci, "0"));
    let exp: i32 = exp.parse().unwrap_or(0);
    if (-4..16).contains(&exp) {
        let s = format!("{x:.*}", usize::try_from(n as i32 - exp).unwrap_or(0));
        if s.contains('.') { s } else { format!("{s}.0") }
    } else {
        format!("{mant}e{}{:02}", if exp < 0 { '-' } else { '+' }, exp.abs())
    }
}

/// Python `repr` of a `str`.
fn repr_str(s: &str) -> String {
    let q = if s.contains('\'') && !s.contains('"') {
        '"'
    } else {
        '\''
    };
    let mut out = q.to_string();
    for c in s.chars() {
        match c {
            '\\' => out.push_str("\\\\"),
            '\n' => out.push_str("\\n"),
            '\r' => out.push_str("\\r"),
            '\t' => out.push_str("\\t"),
            c if c == q => out.extend(['\\', c]),
            c if c.is_control()
                || matches!(c as u32, 0xa0 | 0xad | 0x2000..=0x200f | 0x2028..=0x202f | 0x205f..=0x2064 | 0x3000 | 0xfeff) =>
            {
                let u = c as u32;
                out.push_str(&if u < 0x100 {
                    format!("\\x{u:02x}")
                } else {
                    format!("\\u{u:04x}")
                });
            }
            c => out.push(c),
        }
    }
    out.push(q);
    out
}

/// Python `repr` of the values a recording carries (`$int` for ints beyond 64 bits).
fn repr(v: &Value) -> String {
    match v {
        Value::Null => "None".into(),
        Value::Bool(b) => if *b { "True" } else { "False" }.into(),
        Value::Number(n) if n.is_f64() => repr_float(n.as_f64().unwrap_or(f64::NAN)),
        Value::Number(n) => n.to_string(),
        Value::String(s) => repr_str(s),
        Value::Array(a) => format!("[{}]", a.iter().map(repr).collect::<Vec<_>>().join(", ")),
        Value::Object(m) => match m.get("$int") {
            Some(Value::String(d)) if m.len() == 1 => d.clone(),
            _ => format!(
                "{{{}}}",
                m.iter()
                    .map(|(k, x)| format!("{}: {}", repr_str(k), repr(x)))
                    .collect::<Vec<_>>()
                    .join(", ")
            ),
        },
    }
}

/// `str(x or "")`.
fn str_or_empty(v: &Value) -> String {
    match v {
        Value::Null | Value::Bool(false) => String::new(),
        Value::Number(n) if n.as_f64() == Some(0.0) => String::new(),
        Value::String(s) => s.clone(),
        Value::Array(a) if a.is_empty() => String::new(),
        Value::Object(m) if m.is_empty() => String::new(),
        other => repr(other),
    }
}

/// Port of `clean_name` (`src/meshpipeline/application/projects.py:32`).
pub fn clean_name(raw: serde_json::Value) -> Result<Option<String>, String> {
    let raw = str_or_empty(&raw);
    let words: Vec<&str> = raw.split(py_space).filter(|w| !w.is_empty()).collect();
    // re.sub(r"\s+", " ", text).strip() is the words joined by one space
    let text: String = words.join(" ").chars().take(NAME_MAX).collect();
    let text = text.trim_end_matches(py_space);
    Ok((!text.is_empty()).then(|| text.to_owned()))
}

/// Port of `project_title` (`src/meshpipeline/application/projects.py:39`).
pub fn project_title(
    name: Option<String>,
    file: Option<String>,
    label: Option<String>,
) -> Result<String, String> {
    let name = name.unwrap_or_default();
    let label = label.unwrap_or_default();
    for candidate in [
        name.trim_matches(py_space).to_owned(),
        file_title(file)?,
        label.trim_matches(py_space).to_owned(),
    ] {
        if !candidate.is_empty() {
            return Ok(candidate);
        }
    }
    Ok("Untitled project".into())
}

/// `mark`'s status words.
fn status_words(status: &str) -> String {
    match status {
        "succeeded" => "Ready".to_owned(),
        "failed" => "Failed".to_owned(),
        "running" => "Running".to_owned(),
        "pending" | "queued" => "Queued".to_owned(),
        "pending_review" => "Needs your review".to_owned(),
        "cancelled" => "Cancelled".to_owned(),
        other => capitalize(&other.replace('_', " ")),
    }
}

/// Port of `mark`: how a run is marked - the mark's tone, the status word and what the mark means in words.
pub fn mark(status: Option<String>, outcome: Option<String>) -> Result<Value, String> {
    let status = status.unwrap_or_default();
    let words = status_words(&status);
    let (tone, verdict) = if status == "succeeded" {
        // no outcome on a succeeded run: nobody's review is on record
        let said = outcome.filter(|o| !o.is_empty());
        match said.as_deref().unwrap_or("delivered_not_reviewed") {
            "passed_with_notes" => ("warn", "Passed, with notes"),
            "delivered_with_concerns" => ("warn", "Delivered with concerns"),
            "asks_not_met" => (
                "warn",
                "Delivered, but not everything you asked for was met",
            ),
            "review_inconclusive" => ("warn", "Delivered, review not finished"),
            "delivered_not_reviewed" => ("warn", "Delivered, not reviewed"),
            _ => ("ok", "Passed"),
        }
    } else if status == "failed" && outcome.as_deref() == Some("wrong_problem") {
        ("bad", "Failed: the mesh did not fit the request")
    } else {
        let live = matches!(
            status.as_str(),
            "running" | "pending" | "queued" | "pending_review"
        );
        (
            if status == "failed" {
                "bad"
            } else if live {
                "live"
            } else {
                ""
            },
            words.as_str(),
        )
    };
    Ok(json!({ "tone": tone, "status_words": words, "verdict": verdict }))
}

#[cfg(test)]
mod tests {
    use super::*;
    use serde_json::json;

    #[test]
    fn file_titles_match_python() {
        let cases = [
            ("front_arm_v3.step", "Front arm v3"),
            ("a/b\\c--d__e.STP", "C d e"),
            ("a.b.c", "A.b"),
            ("x.tar.gz\n", "X.tar"),
            ("x.\u{17f}tl", "X"),
            ("x.çx", "X.çx"),
            ("_.step", ""),
            (".bashrc", ""),
            ("x.st-l", "X.st l"),
            ("a _b-_-c.obj", "A  b c"),
        ];
        for (file, want) in cases {
            assert_eq!(file_title(Some(file.into())).unwrap(), want, "{file:?}");
        }
        assert_eq!(file_title(None).unwrap(), "");
    }

    #[test]
    fn names_and_titles_match_python() {
        assert_eq!(
            clean_name(json!("  a \t b ")).unwrap().as_deref(),
            Some("a b")
        );
        assert_eq!(clean_name(json!(0)).unwrap(), None);
        assert_eq!(
            clean_name(json!([1, "a"])).unwrap().as_deref(),
            Some("[1, 'a']")
        );
        assert_eq!(
            clean_name(json!({"k": 1.5})).unwrap().as_deref(),
            Some("{'k': 1.5}")
        );
        assert_eq!(
            clean_name(json!(format!("{} y", "x".repeat(130))))
                .unwrap()
                .unwrap()
                .len(),
            120
        );
        assert_eq!(
            project_title(Some(" ".into()), Some("w.step".into()), Some("L".into())).unwrap(),
            "W"
        );
        assert_eq!(
            project_title(None, None, Some(" ".into())).unwrap(),
            "Untitled project"
        );
    }
}
