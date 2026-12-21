//! The Rust port of `repair_report_html` from `src/meshpipeline/render/repair_report.py`, with
//! what it calls: the module's `key_rows`. `contracts.repair_plain`'s `leaks`, `type_words` and
//! `STATUS_WORDS` come from its own gated port, `rust/repair-plain-rs`.
//!
//! The section arrives as a Python value in the recording encoding (plain JSON plus the `$num` and
//! `$int` number markers). `str()`, `float()`, the format specs and the `re` guards are kept as
//! CPython 3.12 (Unicode 15) answers them, and every error the original raises keeps its class
//! and message.

#![forbid(unsafe_code)]

use measured_setup_rs::port::g as figures;
use repair_plain_rs::port::{self as plain, STATUS_WORDS};
use serde_json::Value;
use turn_rs::port::{at, capitalize, is_mapping, items, joined, number, py_str, text_at};
use vocabulary_rs::port::truthy;

type R<T> = Result<T, String>;

const STYLE: &str = "body{font:14px/1.5 system-ui,sans-serif;max-width:900px;margin:2em auto;color:#1d2430}\
    h1{font-size:22px}h2{font-size:16px;margin-top:2em}table{border-collapse:collapse;\
    width:100%}td,th{border-bottom:1px solid #e3e6eb;padding:6px 8px;text-align:left;\
    vertical-align:top}th{color:#5b6472;font-weight:600}.fixed{color:#137333}\
    .not_fixed,.left_as_is{color:#a05a00}.muted{color:#5b6472}";

/// `repair_plain.leaks(text)`: whether a customer must never read `text`.
fn leaks(text: &str) -> R<bool> {
    plain::leaks(text.into())
}

/// `format(x, '{sign}.{p}f')`, with Python's `inf` and `nan`.
fn fixed(x: f64, p: usize, sign: &str) -> String {
    let plus = if sign == "+" && !x.is_sign_negative() {
        "+"
    } else {
        ""
    };
    let minus = if x.is_sign_negative() { "-" } else { "" };
    match x {
        _ if x.is_nan() => format!("{}nan", if sign == "+" { "+" } else { "" }),
        _ if x.is_infinite() => format!("{plus}{minus}inf"),
        _ => format!("{plus}{x:.p$}"),
    }
}

/// `html.escape(str(v), quote=True)`.
fn e(s: &str) -> String {
    let s = s
        .replace('&', "&amp;")
        .replace('<', "&lt;")
        .replace('>', "&gt;");
    s.replace('"', "&quot;").replace('\'', "&#x27;")
}

/// `_mm(v)`: millimetres to 3 figures, `not measured` where `float()` refuses the value.
fn mm(v: &Value) -> R<String> {
    match number(v) {
        Ok(x) => Ok(format!("{} mm", figures(x, 3))),
        Err(e) if e.starts_with("OverflowError") => Err(e),
        Err(_) => Ok("not measured".into()),
    }
}

/// `_pct(ratio)`: the change from 1 as a signed percentage.
fn pct(v: &Value) -> R<String> {
    match number(v) {
        Ok(x) => Ok(fixed((x - 1.0) * 100.0, 2, "+") + "%"),
        Err(e) if e.starts_with("OverflowError") => Err(e),
        Err(_) => Ok("not measured".into()),
    }
}

/// `v[key]` of a mapping that has it.
fn held(v: &Value, key: &str) -> Option<Value> {
    let v = v.get("$object").unwrap_or(v);
    v.get(key).cloned()
}

/// The module's `key_rows(section)`.
fn key_rows(s: &Value) -> R<Vec<(&'static str, String)>> {
    let get = |k: &str| at(s, k);
    let counts = get("counts").unwrap_or_default();
    let word = |v: &Value, table: &[(&str, &'static str)], or: &'static str| {
        table
            .iter()
            .find(|(k, _)| v.as_str() == Some(k))
            .map_or(or, |(_, w)| *w)
    };
    let choices = [
        ("meshing", "Repair + mesh"),
        ("standalone", "Repair CAD only"),
        ("off", "Mesh my file as uploaded (skip CAD repair)"),
    ];
    let choice = word(&get("choice")?, &choices, "Repair + mesh");
    let outcomes = [
        ("repaired", "Repaired"),
        ("partly_repaired", "Partly repaired"),
        ("unchanged", "Unchanged"),
        ("unrepairable", "Could not be repaired"),
    ];
    let outcome = word(&get("outcome")?, &outcomes, "Finished");
    let mut rows = vec![
        ("What you asked for", choice.to_string()),
        ("Result", outcome.to_string()),
    ];
    if is_mapping(&counts) && truthy(&counts) {
        for (k, label) in [("found", "Problems found"), ("fixed", "Problems fixed")] {
            rows.push((
                label,
                held(&counts, k).map_or(Ok("0".into()), |n| py_str(&n))?,
            ));
        }
    }
    let set = |k: &str| get(k).map(|v| !v.is_null());
    if set("meshes_with_hexera")? {
        rows.push((
            "Meshes with Hexera",
            (if truthy(&get("meshes_with_hexera")?) {
                "Yes"
            } else {
                "Not yet"
            })
            .into(),
        ));
    }
    if set("max_change_mm")? {
        let (most, allowed) = (mm(&get("max_change_mm")?)?, mm(&get("allowed_change_mm")?)?);
        rows.push(("Largest change", format!("{most} (allowed {allowed})")));
    }
    for (k, label) in [
        ("volume_ratio", "Volume change"),
        ("size_ratio", "Size change"),
    ] {
        if set(k)? {
            rows.push((label, pct(&get(k)?)?));
        }
    }
    if set("seconds")? {
        rows.push(("Time", fixed(number(&get("seconds")?)?, 0, "") + " s"));
    }
    let on = |k: &str| get(k).map(|v| truthy(&v));
    let applied = held(s, "applied").is_none_or(|v| truthy(&v));
    let review = if on("waiting_for_review")? {
        "Waiting for your approval"
    } else if on("auto_accepted")? {
        "Accepted automatically (review skipped for this run)"
    } else if on("applied_without_review")? {
        "Applied without review (review isn't available here): check the changes below"
    } else if on("accepted_by_person")? {
        "Approved by you"
    } else if on("needs_review")? && !applied {
        "Not applied: it needed your approval, and review isn't available here"
    } else {
        return Ok(rows);
    };
    rows.push(("Review", review.into()));
    Ok(rows)
}

/// `repair_plain.STATUS_WORDS.get(status, "")`.
fn status_words(status: &str) -> &'static str {
    STATUS_WORDS
        .iter()
        .find(|(k, _)| *k == status)
        .map_or("", |(_, w)| w)
}

/// Strings of `v or ()` that are not blank (when `blank_out`) and pass the guard.
fn plain_strings(v: &Value, blank_out: bool) -> R<Vec<String>> {
    let mut kept = vec![];
    for s in items(v)?.iter().filter_map(Value::as_str) {
        if !(blank_out && joined(s).is_empty()) && !leaks(s)? {
            kept.push(s.to_string());
        }
    }
    Ok(kept)
}

/// Port of `repair_report_html` (`src/meshpipeline/render/repair_report.py:84`).
///
/// `job_id` defaults to `""` in the source.
pub fn repair_report_html(section: serde_json::Value, job_id: String) -> Result<String, String> {
    let s = &section;
    let rows: String = key_rows(s)?
        .iter()
        .map(|(k, v)| format!("<tr><th>{}</th><td>{}</td></tr>", e(k), e(v)))
        .collect();
    let mut trace = String::new();
    for p in items(&at(s, "problems")?)?.iter().filter(|p| is_mapping(p)) {
        let status = at(p, "status")?;
        let status = if truthy(&status) {
            py_str(&status)?
        } else {
            "not_fixed".into()
        };
        let said = text_at(p, "reason_text")?;
        let said = if !said.is_empty() && !leaks(&said)? {
            said
        } else {
            status_words(&status).into()
        };
        let change = at(p, "change_mm")?;
        let change = if change.is_null() {
            String::new()
        } else {
            mm(&change)?
        };
        trace += &format!(
            "<tr><td>{}</td><td>{}</td><td class=\"{}\">{}</td><td>{}</td></tr>",
            e(&capitalize(&plain::type_words(at(p, "type")?)?)),
            e(&said),
            e(&status),
            e(status_words(&status)),
            e(&change)
        );
    }
    let flags = plain_strings(&at(s, "flags")?, false)?;
    let mut out = format!(
        "<!doctype html><html><head><meta charset=\"utf-8\"><title>Repair report</title>\
         <style>{STYLE}</style></head><body><h1>Repair report</h1>"
    );
    if !job_id.is_empty() {
        out += &format!("<p class=\"muted\">Job {}</p>", e(&job_id));
    }
    out += &format!("<h2>Key numbers</h2><table>{rows}</table>");
    let li = |items: &[String]| {
        items
            .iter()
            .map(|c| format!("<li>{}</li>", e(c)))
            .collect::<String>()
    };
    let text = |k: &str| -> R<Option<String>> {
        Ok(match at(s, k)?.as_str() {
            Some(t) if !joined(t).is_empty() && !leaks(t)? => Some(t.to_owned()),
            _ => None,
        })
    };
    if let Some(summary) = text("summary")? {
        out += &format!("<h2>What changed</h2><p>{}</p>", e(&joined(&summary)));
    }
    let changes = plain_strings(&at(s, "changes")?, true)?;
    if !changes.is_empty() {
        out += &format!(
            "<h2>Changes made to your part</h2><ul>{}</ul>",
            li(&changes)
        );
    }
    if let Some(check) = text("check")? {
        let reasons = plain_strings(&at(s, "check_reasons")?, true)?;
        let reasons = if reasons.is_empty() {
            String::new()
        } else {
            format!("<ul>{}</ul>", li(&reasons))
        };
        out += &format!("<h2>Final check</h2><p>{}</p>{reasons}", e(&check));
    }
    if !trace.is_empty() {
        out += "<h2>What we found and what we did</h2><table><tr><th>Problem</th>\
                <th>What we did</th><th>Result</th><th>Change</th></tr>";
        out += &(trace + "</table>");
    }
    if !flags.is_empty() {
        out += &format!("<h2>Notes</h2><ul>{}</ul>", li(&flags));
    }
    Ok(out + "</body></html>")
}

#[cfg(test)]
mod tests {
    use super::*;
    use serde_json::json;

    #[test]
    fn guards_words_and_formats_like_python() {
        let leak = |t: &str| leaks(t) == Ok(true);
        assert!(leak("a snake_case key") && leak("ValueError raised") && leak("the İnp.JSON file"));
        assert!(!leak("We closed a thin gap between two faces."));
        assert_eq!(
            (figures(1234.5, 3), fixed(0.255, 2, "+")),
            ("1.23e+03".into(), "+0.26".into())
        );
        assert_eq!(
            (
                number(&json!(" 1_000.5 ")),
                plain::type_words(json!(" THIN_GAP")).map(|w| capitalize(&w))
            ),
            (Ok(1000.5), Ok("Thin gap".into()))
        );
        assert_eq!((status_words("fixed"), status_words("x")), ("Fixed", ""));
    }
}
