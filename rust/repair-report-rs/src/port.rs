//! The Rust port of `repair_report_html` from `src/meshpipeline/render/repair_report.py`, with
//! what it calls: the module's `key_rows`. `contracts.repair_plain`'s `leaks`, `type_words` and
//! `STATUS_WORDS` come from its own gated port, `rust/repair-plain-rs`.
//!
//! The section arrives as a Python value in the recording encoding (plain JSON plus the `$num` and
//! `$int` number markers). `str()`, `float()`, the format specs and the `re` guards are kept as
//! CPython 3.12 (Unicode 15) answers them, and every error the original raises keeps its class
//! and message.

#![forbid(unsafe_code)]

use repair_plain_rs::port::{self as plain, STATUS_WORDS};
use serde_json::{Map, Value};
use unicode_general_category::{GeneralCategory as G, get_general_category};

type R<T> = Result<T, String>;

static NULL: Value = Value::Null;

const STYLE: &str = "body{font:14px/1.5 system-ui,sans-serif;max-width:900px;margin:2em auto;color:#1d2430}\
    h1{font-size:22px}h2{font-size:16px;margin-top:2em}table{border-collapse:collapse;\
    width:100%}td,th{border-bottom:1px solid #e3e6eb;padding:6px 8px;text-align:left;\
    vertical-align:top}th{color:#5b6472;font-weight:600}.fixed{color:#137333}\
    .not_fixed,.left_as_is{color:#a05a00}.muted{color:#5b6472}";

/// `repair_plain.leaks(text)`: whether a customer must never read `text`.
fn leaks(text: &str) -> R<bool> {
    plain::leaks(text.into())
}

/// A number the recording writes as a one-key marker: `$num` (NaN, ±Infinity, -0) or `$int`.
fn marker(v: &Value) -> Option<(&str, &str)> {
    let (k, x) = v.as_object().filter(|o| o.len() == 1)?.iter().next()?;
    matches!(k.as_str(), "$num" | "$int").then_some((k.as_str(), x.as_str()?))
}

/// The dict a value is, if it is one (`$object` holds a dict that reads like a marker).
fn dict(v: &Value) -> Option<&Map<String, Value>> {
    let o = v.as_object().filter(|_| marker(v).is_none())?;
    match o.get("$object") {
        Some(Value::Object(inner)) if o.len() == 1 => Some(inner),
        _ => Some(o),
    }
}

/// `d.get(k)` (`None` when `d` is not a dict).
fn g<'a>(d: &'a Value, k: &str) -> &'a Value {
    dict(d).and_then(|o| o.get(k)).unwrap_or(&NULL)
}

/// `float(v)` for an int or a float (`OverflowError` past the float range); `None` for others.
fn number(v: &Value) -> Option<R<f64>> {
    let digits = match (v, marker(v)) {
        (Value::Number(n), _) if n.is_f64() => return n.as_f64().map(Ok),
        (Value::Number(n), _) => n.to_string(),
        (_, Some(("$num", x))) => return x.replace("Infinity", "inf").parse().ok().map(Ok),
        (_, Some((_, x))) => x.to_string(),
        _ => return None,
    };
    let x: f64 = digits.parse().unwrap_or(f64::INFINITY);
    Some(if x.is_finite() {
        Ok(x)
    } else {
        Err("OverflowError: int too large to convert to float".into())
    })
}

fn is_int(v: &Value) -> bool {
    matches!(marker(v), Some(("$int", _))) || v.as_number().is_some_and(|n| !n.is_f64())
}

/// `type(v).__name__`.
fn type_name(v: &Value) -> &'static str {
    match v {
        _ if is_int(v) => "int",
        _ if number(v).is_some() => "float",
        Value::Null => "NoneType",
        Value::Bool(_) => "bool",
        Value::String(_) => "str",
        Value::Array(_) => "list",
        _ => "dict",
    }
}

/// `bool(v)`.
fn truthy(v: &Value) -> bool {
    match v {
        Value::Null => false,
        Value::Bool(b) => *b,
        Value::String(s) => !s.is_empty(),
        Value::Array(a) => !a.is_empty(),
        _ if is_int(v) => true,
        _ => dict(v).map_or_else(
            || number(v).is_some_and(|x| x != Ok(0.0)),
            |o| !o.is_empty(),
        ),
    }
}

/// `for x in v or ()`: list items, a string's characters, a dict's keys.
fn iterate(v: &Value) -> R<Vec<Value>> {
    Ok(match v {
        _ if !truthy(v) => vec![],
        Value::Array(a) => a.clone(),
        Value::String(s) => s.chars().map(|c| Value::String(c.into())).collect(),
        _ => match dict(v) {
            Some(o) => o.keys().map(|k| Value::String(k.clone())).collect(),
            None => {
                return Err(format!(
                    "TypeError: '{}' object is not iterable",
                    type_name(v)
                ));
            }
        },
    })
}

/// Rust's `1.5e-7` written as Python writes it: `1.5e-07`.
fn exp_form(s: &str) -> String {
    let (m, e) = s.split_once('e').unwrap_or((s, "0"));
    let e: i32 = e.parse().unwrap_or(0);
    format!("{m}e{}{:02}", if e < 0 { '-' } else { '+' }, e.abs())
}

/// `repr(x)` for a float.
fn repr_float(x: f64) -> String {
    match x {
        _ if x.is_nan() => "nan".into(),
        _ if x.is_infinite() => fixed(x, 0, ""),
        _ if x == 0.0 || (1e-4..1e16).contains(&x.abs()) => {
            // a tie between two shortest spellings rounds to even, as Python's does
            let d = format!("{x}").split_once('.').map_or(0, |(_, t)| t.len());
            let s = format!("{x:.d$}");
            if s.contains('.') { s } else { s + ".0" }
        }
        _ => exp_form(&format!("{x:e}")),
    }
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

/// `format(x, '.3g')`.
fn g3(x: f64) -> String {
    let trim = |s: &str| {
        if s.contains('.') {
            s.trim_end_matches('0').trim_end_matches('.').into()
        } else {
            s.to_string()
        }
    };
    let sci = format!("{x:.2e}");
    let (mant, e) = sci.split_once('e').unwrap_or((&sci, "0"));
    let exp: i32 = e.parse().unwrap_or(0);
    match x {
        _ if !x.is_finite() => fixed(x, 0, ""),
        _ if (-4..3).contains(&exp) => trim(&format!("{x:.*}", (2 - exp) as usize)),
        _ => exp_form(&format!("{}e{exp}", trim(mant))),
    }
}

/// `repr(s)` for a `str`.
fn repr_str(s: &str) -> String {
    let q = ['\'', '"'][usize::from(s.contains('\'') && !s.contains('"'))];
    let mut o = String::from(q);
    for c in s.chars() {
        let n = c as u32;
        let hidden = matches!(
            get_general_category(c),
            G::Control | G::Format | G::Surrogate | G::PrivateUse
        ) || matches!(
            get_general_category(c),
            G::Unassigned | G::LineSeparator | G::ParagraphSeparator
        ) || get_general_category(c) == G::SpaceSeparator && c != ' ';
        match c {
            '\\' | '\'' | '"' if c == q || c == '\\' => o.extend(['\\', c]),
            '\n' => o.push_str("\\n"),
            '\r' => o.push_str("\\r"),
            '\t' => o.push_str("\\t"),
            _ if !hidden => o.push(c),
            _ if n < 0x100 => o.push_str(&format!("\\x{n:02x}")),
            _ if n < 0x10000 => o.push_str(&format!("\\u{n:04x}")),
            _ => o.push_str(&format!("\\U{n:08x}")),
        }
    }
    o.push(q);
    o
}

/// `str(v)`.
fn to_str(v: &Value) -> String {
    let join = |items: Vec<String>| items.join(", ");
    match (v, marker(v)) {
        (Value::String(s), _) => s.clone(),
        (_, Some(("$int", d))) => d.into(),
        (Value::Number(n), _) if is_int(v) => n.to_string(),
        (Value::Number(_), _) | (_, Some(_)) => {
            repr_float(number(v).and_then(Result::ok).unwrap_or(-0.0))
        }
        (Value::Null, _) => "None".into(),
        (Value::Bool(b), _) => (if *b { "True" } else { "False" }).into(),
        (Value::Array(a), _) => format!("[{}]", join(a.iter().map(repr).collect())),
        _ => {
            let kv = |(k, v): (&String, &Value)| format!("{}: {}", repr_str(k), repr(v));
            format!(
                "{{{}}}",
                join(dict(v).into_iter().flatten().map(kv).collect())
            )
        }
    }
}

/// `repr(v)`.
fn repr(v: &Value) -> String {
    v.as_str().map_or_else(|| to_str(v), repr_str)
}

/// `html.escape(str(v), quote=True)`.
fn e(s: &str) -> String {
    let s = s
        .replace('&', "&amp;")
        .replace('<', "&lt;")
        .replace('>', "&gt;");
    s.replace('"', "&quot;").replace('\'', "&#x27;")
}

/// `float(v)`: a string as Python reads one (Unicode digits and spaces, `_` between digits).
fn float(v: &Value) -> R<f64> {
    if let Some(x) = number(v) {
        return x;
    }
    let s = match v {
        Value::Bool(b) => return Ok(f64::from(u8::from(*b))),
        Value::String(s) => s,
        _ => {
            let name = type_name(v);
            return Err(format!(
                "TypeError: float() argument must be a string or a real number, not '{name}'"
            ));
        }
    };
    let digit = |c: char| {
        let nd = |c: char| get_general_category(c) == G::DecimalNumber;
        let mut zero = c as u32;
        while char::from_u32(zero - 1).is_some_and(nd) {
            zero -= 1;
        }
        char::from_digit((c as u32 - zero) % 10, 10).unwrap_or(c)
    };
    let t: String = s
        .chars()
        .map(|c| match c {
            _ if c.is_ascii() => c,
            _ if c.is_whitespace() => ' ',
            _ if get_general_category(c) == G::DecimalNumber => digit(c),
            _ => c,
        })
        .collect();
    let t = t.trim_matches([' ', '\t', '\n', '\x0b', '\x0c', '\r']);
    let b = t.as_bytes();
    let between = |i: usize| {
        i > 0 && i + 1 < b.len() && b[i - 1].is_ascii_digit() && b[i + 1].is_ascii_digit()
    };
    let word = t.trim_start_matches(['+', '-']).to_ascii_lowercase();
    let named = matches!(word.as_str(), "inf" | "infinity" | "nan");
    let plain = !word.is_empty() && word.bytes().all(|c| b"0123456789.e+-_".contains(&c));
    let ok = (0..b.len()).all(|i| b[i] != b'_' || between(i)) && (named || plain);
    let parsed = if ok {
        t.replace('_', "").parse().ok()
    } else {
        None
    };
    parsed.ok_or_else(|| {
        format!(
            "ValueError: could not convert string to float: {}",
            repr_str(s)
        )
    })
}

/// `_mm(v)`: millimetres to 3 figures, `not measured` where `float()` refuses the value.
fn mm(v: &Value) -> R<String> {
    match float(v) {
        Ok(x) => Ok(format!("{} mm", g3(x))),
        Err(e) if e.starts_with("OverflowError") => Err(e),
        Err(_) => Ok("not measured".into()),
    }
}

/// `_pct(ratio)`: the change from 1 as a signed percentage.
fn pct(v: &Value) -> R<String> {
    match float(v) {
        Ok(x) => Ok(fixed((x - 1.0) * 100.0, 2, "+") + "%"),
        Err(e) if e.starts_with("OverflowError") => Err(e),
        Err(_) => Ok("not measured".into()),
    }
}

/// The module's `key_rows(section)`.
fn key_rows(s: &Value) -> R<Vec<(&'static str, String)>> {
    let counts = g(s, "counts");
    let counts = if dict(counts).is_some() {
        counts
    } else {
        &NULL
    };
    let get = |k: &str| match dict(s) {
        Some(o) => Ok(o.get(k).unwrap_or(&NULL)),
        None => Err(format!(
            "AttributeError: '{}' object has no attribute 'get'",
            type_name(s)
        )),
    };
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
    let choice = word(get("choice")?, &choices, "Repair + mesh");
    let outcomes = [
        ("repaired", "Repaired"),
        ("partly_repaired", "Partly repaired"),
        ("unchanged", "Unchanged"),
        ("unrepairable", "Could not be repaired"),
    ];
    let outcome = word(get("outcome")?, &outcomes, "Finished");
    let mut rows = vec![
        ("What you asked for", choice.to_string()),
        ("Result", outcome.to_string()),
    ];
    if truthy(counts) {
        let count = |k: &str| {
            dict(counts)
                .and_then(|o| o.get(k))
                .map_or("0".into(), to_str)
        };
        rows.extend([
            ("Problems found", count("found")),
            ("Problems fixed", count("fixed")),
        ]);
    }
    let set = |k: &str| get(k).map(|v| !v.is_null());
    if set("meshes_with_hexera")? {
        rows.push((
            "Meshes with Hexera",
            (if truthy(get("meshes_with_hexera")?) {
                "Yes"
            } else {
                "Not yet"
            })
            .into(),
        ));
    }
    if set("max_change_mm")? {
        let (most, allowed) = (mm(get("max_change_mm")?)?, mm(get("allowed_change_mm")?)?);
        rows.push(("Largest change", format!("{most} (allowed {allowed})")));
    }
    for (k, label) in [
        ("volume_ratio", "Volume change"),
        ("size_ratio", "Size change"),
    ] {
        if set(k)? {
            rows.push((label, pct(get(k)?)?));
        }
    }
    if set("seconds")? {
        rows.push(("Time", fixed(float(get("seconds")?)?, 0, "") + " s"));
    }
    let on = |k: &str| get(k).map(truthy);
    let applied = dict(s).and_then(|o| o.get("applied")).is_none_or(truthy);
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

/// `repair_plain.type_words(value).capitalize()`.
fn type_words(v: &Value) -> R<String> {
    let words = plain::type_words(v.clone())?;
    let mut chars = words.chars();
    let first = chars.next().into_iter().flat_map(char::to_uppercase);
    Ok(first.chain(chars.flat_map(char::to_lowercase)).collect())
}

/// Strings of `v or ()` that are not blank (when `blank_out`) and pass the guard.
fn plain_strings(v: &Value, blank_out: bool) -> R<Vec<String>> {
    let mut kept = vec![];
    for s in iterate(v)?.iter().filter_map(Value::as_str) {
        if !(blank_out && s.trim_matches(py_space).is_empty()) && !leaks(s)? {
            kept.push(s.to_string());
        }
    }
    Ok(kept)
}

/// `str.isspace` for one character.
fn py_space(c: char) -> bool {
    c.is_whitespace() || ('\x1c'..='\x1f').contains(&c)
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
    for p in iterate(g(s, "problems"))?
        .iter()
        .filter(|p| dict(p).is_some())
    {
        let status = g(p, "status");
        let status = if truthy(status) {
            to_str(status)
        } else {
            "not_fixed".into()
        };
        let reason = g(p, "reason_text");
        let said = if truthy(reason) {
            to_str(reason)
        } else {
            String::new()
        };
        let said = if !said.is_empty() && !leaks(&said)? {
            said
        } else {
            status_words(&status).into()
        };
        let change = g(p, "change_mm");
        let change = if change.is_null() {
            String::new()
        } else {
            mm(change)?
        };
        trace += &format!(
            "<tr><td>{}</td><td>{}</td><td class=\"{}\">{}</td><td>{}</td></tr>",
            e(&type_words(g(p, "type"))?),
            e(&said),
            e(&status),
            e(status_words(&status)),
            e(&change)
        );
    }
    let flags = plain_strings(g(s, "flags"), false)?;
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
    let text = |k: &str| -> R<Option<&str>> {
        Ok(match g(s, k).as_str() {
            Some(t) if !t.trim_matches(py_space).is_empty() && !leaks(t)? => Some(t),
            _ => None,
        })
    };
    if let Some(summary) = text("summary")? {
        let words: Vec<&str> = summary.split(py_space).filter(|w| !w.is_empty()).collect();
        out += &format!("<h2>What changed</h2><p>{}</p>", e(&words.join(" ")));
    }
    let changes = plain_strings(g(s, "changes"), true)?;
    if !changes.is_empty() {
        out += &format!(
            "<h2>Changes made to your part</h2><ul>{}</ul>",
            li(&changes)
        );
    }
    if let Some(check) = text("check")? {
        let reasons = plain_strings(g(s, "check_reasons"), true)?;
        let reasons = if reasons.is_empty() {
            String::new()
        } else {
            format!("<ul>{}</ul>", li(&reasons))
        };
        out += &format!("<h2>Final check</h2><p>{}</p>{reasons}", e(check));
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
            (g3(1234.5), fixed(0.255, 2, "+")),
            ("1.23e+03".into(), "+0.26".into())
        );
        assert_eq!(
            (float(&json!(" 1_000.5 ")), type_words(&json!(" THIN_GAP"))),
            (Ok(1000.5), Ok("Thin gap".into()))
        );
        assert_eq!((status_words("fixed"), status_words("x")), ("Fixed", ""));
    }
}
