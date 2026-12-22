//! The Rust port of `src/meshpipeline/application/build_graph.py`: what one build really did, as stages in the order
//! they ran - with tools, times on the one server clock, inputs, checks, outputs, the mesher's own steps, log lines and
//! pictures - the wires between them, and, for a family or a study, every stage's "N of M finished".

#![forbid(unsafe_code)]

use brief_rows_rs::port::loads;
use build_graph_detail_rs::port::{
    CONTROL_META, attach, changed, has, op_stage, views as attach_views,
};
use build_ledger_record_rs::port::STEP_NAMES;
use chrono::{Datelike, Local, NaiveDate, NaiveDateTime, TimeZone, Timelike};
use ground_plane_rs::port::{iterate, type_name};
use serde_json::{Map, Value, json};
use stage_look_nodes_rs::port::attach as attach_looks;
use stage_words_rs::port::stage;
use std::collections::BTreeSet;
use turn_rs::port::dicts::{dict_value, items_of};
use turn_rs::port::{at, equal, int, is_mapping, items, number, py_int, py_str};
use vocabulary_rs::port::truthy;

type R<T> = Result<T, String>;
type Pairs = Vec<(Value, Value)>;

/// `NODE_FIELDS`: every field a node may carry, in order.
const NODE_FIELDS: &str = "id kind label status build tool started_at ended_at seconds skipped inputs checks outputs steps log pictures review decision delivered kept finished detail views";
const DONE: &str = "done";
const RUNNING: &str = "running";
const FAILED: &str = "failed";
const SKIPPED: &str = "skipped";
const WAITING: &str = "waiting";
/// `LABELS`: the stage labels, short and plain.
const LABELS: [(&str, &str); 11] = [
    ("cad", "CAD in"),
    ("check", "Check"),
    ("repair", "Repair"),
    ("surface", "Surface mesh"),
    ("volume", "Volume mesh"),
    ("quality", "Quality"),
    ("review", "Opus review"),
    ("fix", "Fix"),
    ("export", "Export"),
    ("far_field", "Far field"),
    ("layers", "Layers"),
];
/// `SURFACE_KINDS`: a narration kind whose mesher stages belong to the surface node.
const SURFACE_KINDS: [&str; 4] = ["machine", "read", "measure", "refine"];
/// `SURFACE_STEPS`: the ledger's step keys that belong to the surface node.
const SURFACE_STEPS: [&str; 2] = ["ready", "surface"];
const FAR_FIELD_STEPS: [&str; 1] = ["background"];
const LAYER_STEPS: [&str; 1] = ["layers"];
/// `EVENT_TYPES`: the event types the graph reads from a run's log.
const EVENT_TYPES: &str = "meshing meshed mesh_stage narrate repair_progress verdict";

fn label(key: &str) -> &'static str {
    LABELS
        .iter()
        .find(|(k, _)| *k == key)
        .map_or("", |(_, l)| l)
}

// ------------------------------------------------------------------------------------- Python's values
/// `_m`: a mapping, else `{}`.
fn m(v: &Value) -> Value {
    if is_mapping(v) { v.clone() } else { json!({}) }
}

/// `v.get(key)` of a mapping.
fn g(v: &Value, key: &str) -> Value {
    at(v, key).unwrap_or_default()
}

fn pairs(v: &Value) -> Pairs {
    items_of(v).unwrap_or_default()
}

/// `key in v`, of a mapping.
fn holds(v: &Value, key: &str) -> bool {
    pairs(v).iter().any(|(k, _)| k == key)
}

/// `v[key]` of a mapping: Python's KeyError when it is not there.
fn sub(v: &Value, key: &str) -> R<Value> {
    if !is_mapping(v) {
        return Err(match type_name(v) {
            "str" => "TypeError: string indices must be integers, not 'str'".into(),
            k @ ("list" | "tuple") => {
                format!("TypeError: {k} indices must be integers or slices, not str")
            }
            k => format!("TypeError: '{k}' object is not subscriptable"),
        });
    }
    if !holds(v, key) {
        return Err(format!("KeyError: '{key}'"));
    }
    Ok(g(v, key))
}

/// `x or y`.
fn or(x: Value, y: impl FnOnce() -> Value) -> Value {
    if truthy(&x) { x } else { y() }
}

/// `str(v or "")`.
fn text(v: &Value) -> R<String> {
    if truthy(v) {
        py_str(v)
    } else {
        Ok(String::new())
    }
}

/// `_num`: an int or a float, not a bool.
fn num(v: &Value) -> bool {
    matches!(type_name(v), "int" | "float")
}

/// Whether `v` is one of None, "", [] or {}.
fn absent(v: &Value) -> bool {
    match v {
        Value::Null => true,
        Value::String(s) => s.is_empty(),
        Value::Array(a) => a.is_empty(),
        _ => is_mapping(v) && pairs(v).is_empty(),
    }
}

/// `_node`: the fields that are there, in NODE_FIELDS' order.
fn node(fields: Vec<(&str, Value)>) -> Value {
    let mut out = Map::new();
    for key in NODE_FIELDS.split(' ') {
        if let Some((_, v)) = fields.iter().rev().find(|(k, _)| *k == key)
            && !absent(v)
        {
            out.insert(key.into(), v.clone());
        }
    }
    Value::Object(out)
}

/// `[x for x in v or [] if isinstance(x, Mapping)]`.
fn mappings_of(v: &Value) -> R<Vec<Value>> {
    Ok(items(v)?.into_iter().filter(is_mapping).collect())
}

/// `round(x, 1)` for a float.
fn round1(x: f64) -> f64 {
    if !x.is_finite() {
        return x;
    }
    format!("{x:.1}").parse().unwrap_or(x)
}

/// `int(v)` as the JSON the bindings carry back.
fn as_int(v: &Value) -> R<Value> {
    Ok(int(&py_int(v)?))
}

// ------------------------------------------------------------------------------------- the one server clock
/// A moment as `datetime` holds it, on UTC: microseconds since 1970.
type Micros = i64;

/// `datetime.fromtimestamp(t, tz=UTC)`: CPython's split of a float into seconds and microseconds, half to even.
fn from_timestamp(t: f64) -> Option<Micros> {
    if t.is_nan() {
        return None;
    }
    let mut whole = t.trunc();
    let mut frac = (t - whole) * 1e6;
    let rounded = frac.round();
    frac = if (frac - rounded).abs() == 0.5 {
        2.0 * (frac / 2.0).round()
    } else {
        rounded
    };
    if frac >= 1e6 {
        frac -= 1e6;
        whole += 1.0;
    } else if frac < 0.0 {
        frac += 1e6;
        whole -= 1.0;
    }
    if !(-9.223_372_036_854_776e18..9.223_372_036_854_776e18).contains(&whole) {
        return None;
    }
    let micros = (whole as i64)
        .checked_mul(1_000_000)?
        .checked_add(frac as i64)?;
    in_range(micros).then_some(micros)
}

/// Whether a moment's year is 1..9999.
fn in_range(micros: Micros) -> bool {
    (MIN_MICROS..=MAX_MICROS).contains(&micros)
}

/// 0001-01-01T00:00:00 and 9999-12-31T23:59:59.999999, in microseconds since 1970.
const MIN_MICROS: Micros = -62_135_596_800_000_000;
const MAX_MICROS: Micros = 253_402_300_799_999_999;

/// `.isoformat()` of a UTC moment.
fn iso_text(micros: Micros) -> String {
    let secs = micros.div_euclid(1_000_000);
    let us = micros.rem_euclid(1_000_000);
    let days = secs.div_euclid(86_400);
    let day = secs.rem_euclid(86_400);
    let date =
        NaiveDate::from_num_days_from_ce_opt(i32::try_from(days + 719_163).unwrap_or(i32::MAX))
            .unwrap_or_default();
    let frac = if us > 0 {
        format!(".{us:06}")
    } else {
        String::new()
    };
    format!(
        "{:04}-{:02}-{:02}T{:02}:{:02}:{:02}{frac}+00:00",
        date.year(),
        date.month(),
        date.day(),
        day / 3600,
        day % 3600 / 60,
        day % 60
    )
}

fn digits(s: &[char], at: usize, n: usize) -> Option<i64> {
    let part = s.get(at..at + n)?;
    part.iter()
        .all(char::is_ascii_digit)
        .then(|| part.iter().collect::<String>().parse().ok())
        .flatten()
}

/// `_find_isoformat_datetime_separator`.
fn separator(s: &[char]) -> Option<usize> {
    let len = s.len();
    if len == 7 {
        return Some(7);
    }
    let at = |i: usize| s.get(i).copied().unwrap_or('\0');
    if at(4) == '-' {
        if at(5) != 'W' {
            return Some(10);
        }
        if len < 8 {
            return None;
        }
        if len > 8 && at(8) == '-' {
            if len == 9 {
                return None;
            }
            return Some(if len > 10 && at(10).is_ascii_digit() {
                8
            } else {
                10
            });
        }
        return Some(8);
    }
    if at(4) == 'W' {
        let idx = (7..len).find(|i| !at(*i).is_ascii_digit()).unwrap_or(len);
        if idx < 9 {
            return Some(idx);
        }
        return Some(if idx % 2 == 0 { 7 } else { 8 });
    }
    Some(8)
}

fn is_leap(y: i64) -> bool {
    y % 4 == 0 && (y % 100 != 0 || y % 400 == 0)
}

/// `parse_isoformat_date` over the first `len` characters: (year, month, day), unchecked but for ISO weeks.
fn parse_date(s: &[char], len: usize) -> Option<(i64, i64, i64)> {
    let year = digits(s, 0, 4)?;
    let mut p = 4;
    let sep = s.get(p) == Some(&'-');
    if sep {
        p += 1;
    }
    if s.get(p) == Some(&'W') {
        p += 1;
        let week = digits(s, p, 2)?;
        p += 2;
        let day = if p < len {
            if sep {
                if s.get(p) != Some(&'-') {
                    return None;
                }
                p += 1;
            }
            digits(s, p, 1)?
        } else {
            1
        };
        if !(1..53).contains(&week) {
            let jan1 = NaiveDate::from_ymd_opt(i32::try_from(year).ok()?, 1, 1)?;
            let first = i64::from(jan1.weekday().num_days_from_monday());
            if !(week == 53 && (first == 3 || (first == 2 && is_leap(year)))) {
                return None;
            }
        }
        if !(1..8).contains(&day) {
            return None;
        }
        let jan4 = NaiveDate::from_ymd_opt(i32::try_from(year).ok()?, 1, 4)?;
        let monday =
            jan4 - chrono::Duration::days(i64::from(jan4.weekday().num_days_from_monday()));
        let date = monday + chrono::Duration::days((week - 1) * 7 + day - 1);
        return Some((
            i64::from(date.year()),
            i64::from(date.month()),
            i64::from(date.day()),
        ));
    }
    let month = digits(s, p, 2)?;
    p += 2;
    if sep {
        if s.get(p) != Some(&'-') {
            return None;
        }
        p += 1;
    }
    let day = digits(s, p, 2)?;
    Some((year, month, day))
}

/// `parse_hh_mm_ss_ff` over `s[from..to]`: (h, m, s, us) and whether text is left after them.
/// (hours, minutes, seconds, microseconds) and whether text is left after them.
type Clock = ((i64, i64, i64, i64), bool);

fn parse_hms(s: &[char], from: usize, to: usize) -> Result<Clock, ()> {
    let at = |i: usize| if i < s.len() { s[i] } else { '\0' };
    let mut vals = [0i64; 3];
    let mut p = from;
    let mut has_sep = true;
    for (i, val) in vals.iter_mut().enumerate() {
        *val = digits(s, p, 2).ok_or(())?;
        p += 2;
        let c = at(p);
        p += 1;
        if i == 0 {
            has_sep = c == ':';
        }
        if p >= to {
            return Ok(((vals[0], vals[1], vals[2], 0), c != '\0'));
        } else if has_sep && c == ':' {
            continue;
        } else if c == '.' || c == ',' {
            break;
        } else if !has_sep {
            p -= 1;
        } else {
            return Err(());
        }
    }
    let remains = to.saturating_sub(p);
    let n = remains.min(6);
    if n == 0 {
        return Err(());
    }
    let mut us = digits(s, p, n).ok_or(())?;
    us *= 10i64.pow(u32::try_from(6 - n).unwrap_or(0));
    p += n;
    while at(p).is_ascii_digit() {
        p += 1;
    }
    Ok(((vals[0], vals[1], vals[2], us), at(p) != '\0'))
}

/// `datetime.fromisoformat(s)`: the local wall time and its offset in microseconds (None when naive).
fn from_iso(text: &str) -> Option<(NaiveDateTime, Option<i64>)> {
    let s: Vec<char> = text.chars().collect();
    if s.len() < 7 {
        return None;
    }
    let len = s.len();
    let sep = separator(&s)?;
    let (y, mo, d) = parse_date(&s, sep)?;
    let (mut h, mut mi, mut se, mut us, mut tz) = (0, 0, 0, 0, None);
    if len > sep {
        let from = sep + 1;
        let tz_at = (from..len)
            .find(|i| matches!(s[*i], 'Z' | '+' | '-'))
            .unwrap_or(len.max(from + 1));
        let ((hh, mm, ss, uu), more) = parse_hms(&s, from, tz_at.min(len.max(from))).ok()?;
        (h, mi, se, us) = (hh, mm, ss, uu);
        if tz_at >= len {
            if more {
                return None;
            }
        } else if s[tz_at] == 'Z' {
            if tz_at + 1 != len {
                return None;
            }
            tz = Some(0);
        } else {
            let sign = if s[tz_at] == '-' { -1 } else { 1 };
            let ((th, tm, ts, tu), more) = parse_hms(&s, tz_at + 1, len).ok()?;
            if more {
                return None;
            }
            tz = Some(sign * ((th * 3600 + tm * 60 + ts) * 1_000_000 + tu));
        }
    }
    if let Some(off) = tz
        && off.abs() >= 86_400_000_000
    {
        return None;
    }
    let date = NaiveDate::from_ymd_opt(
        i32::try_from(y).ok()?,
        u32::try_from(mo).ok()?,
        u32::try_from(d).ok()?,
    )?;
    if !(1..=9999).contains(&y)
        || !(0..24).contains(&h)
        || !(0..60).contains(&mi)
        || !(0..60).contains(&se)
    {
        return None;
    }
    let time = date.and_hms_micro_opt(
        u32::try_from(h).ok()?,
        u32::try_from(mi).ok()?,
        u32::try_from(se).ok()?,
        u32::try_from(us).ok()?,
    )?;
    Some((time, tz))
}

/// Microseconds since 1970 of a wall time read on UTC.
fn wall_micros(t: &NaiveDateTime) -> i64 {
    t.and_utc().timestamp() * 1_000_000 + i64::from(t.and_utc().timestamp_subsec_micros())
}

/// `_iso`: a time on the server's clock as ISO 8601 UTC, None when none.
fn iso(v: &Value) -> R<Option<(Micros, String)>> {
    if v.is_null() || v == "" {
        return Ok(None);
    }
    let micros = if num(v) {
        number(v).ok().and_then(from_timestamp)
    } else {
        let said = py_str(v)?.replace('Z', "+00:00");
        from_iso(&said).and_then(|(wall, tz)| {
            let utc = match tz {
                Some(off) => wall_micros(&wall).checked_sub(off)?,
                None => {
                    let local = Local.from_local_datetime(&wall).earliest()?;
                    local.timestamp() * 1_000_000 + i64::from(local.timestamp_subsec_micros())
                }
            };
            in_range(utc).then_some(utc)
        })
    };
    Ok(micros.map(|m| (m, iso_text(m))))
}

fn iso_value(v: &Value) -> R<Value> {
    Ok(iso(v)?.map_or(Value::Null, |(_, t)| json!(t)))
}

/// `_epoch`: the moment as a float of seconds, correctly rounded.
fn epoch(v: &Value) -> R<Option<f64>> {
    Ok(iso(v)?.map(|(m, _)| {
        let (sign, a) = if m < 0 {
            ("-", m.unsigned_abs())
        } else {
            ("", m.unsigned_abs())
        };
        format!("{sign}{}.{:06}", a / 1_000_000, a % 1_000_000)
            .parse()
            .unwrap_or(0.0)
    }))
}

/// `_span`: started_at, ended_at and seconds, each only when known.
fn span(start: &Value, end: &Value) -> R<Vec<(&'static str, Value)>> {
    let (a, b) = (epoch(start)?, epoch(end)?);
    let mut out = Vec::new();
    if let Some(a) = a {
        out.push(("started_at", iso_value(&json!(a))?));
    }
    if let Some(b) = b {
        out.push(("ended_at", iso_value(&json!(b))?));
    }
    if let (Some(a), Some(b)) = (a, b)
        && b >= a
    {
        out.push(("seconds", json!(round1(b - a))));
    }
    Ok(out)
}

// ------------------------------------------------------------------------------------- the events
/// `bytes.decode(detect_encoding(b))` for UTF-8 text (its BOM dropped); None for any other encoding or bad text.
fn utf8(r: &Value) -> Option<String> {
    let bytes: Vec<u8> = iterate(r)
        .ok()?
        .iter()
        .map(|b| b.as_u64().and_then(|b| u8::try_from(b).ok()))
        .collect::<Option<_>>()?;
    let bytes = bytes.strip_prefix(&[0xEF, 0xBB, 0xBF]).unwrap_or(&bytes);
    if bytes.len() >= 2 && (bytes[0] == 0 || bytes[1] == 0) {
        return None;
    }
    String::from_utf8(bytes.to_vec()).ok()
}

/// Port of `parse_events`: a run's log (JSON strings or dicts) as the events the graph reads, in order.
pub fn parse_events(raw: Value) -> Result<Vec<Value>, String> {
    let mut out = Vec::new();
    for r in items(&raw)? {
        let e = match type_name(&r) {
            "str" => match loads(&py_str(&r)?)? {
                Some(e) => e,
                None => continue,
            },
            "bytes" => match utf8(&r) {
                Some(text) => match loads(&text)? {
                    Some(e) => e,
                    None => continue,
                },
                None => continue,
            },
            _ => r,
        };
        if is_mapping(&e) {
            let kind = g(&e, "type");
            if EVENT_TYPES.split(' ').any(|t| kind == t) && iso(&g(&e, "ts"))?.is_some() {
                out.push(e);
            }
        }
    }
    Ok(out)
}

/// `mesher_runs` over parsed events.
fn runs_of(events: &[Value]) -> R<Vec<Value>> {
    let mut runs: Vec<Value> = Vec::new();
    let mut cur: Option<usize> = None;
    for e in events {
        let t = at(e, "type")?;
        if t == "meshing" {
            runs.push(json!({"start": sub(e, "ts")?, "steps": [], "running": true}));
            cur = Some(runs.len() - 1);
            continue;
        }
        let Some(c) = cur else { continue };
        let steps = runs[c]["steps"].as_array_mut().ok_or("steps")?;
        if t == "mesh_stage" && truthy(&g(e, "key")) {
            let key = sub(e, "key")?;
            if steps.last().is_some_and(|s| equal(&s["key"], &key)) {
                continue;
            }
            if let Some(last) = steps.last_mut() {
                let ts = sub(e, "ts")?;
                last.as_object_mut().map(|o| o.entry("end").or_insert(ts));
            }
            steps.push(json!({"key": py_str(&key)?, "start": sub(e, "ts")?}));
        } else if t == "narrate" && num(&g(e, "n")) && !steps.is_empty() {
            let last = steps.last_mut().ok_or("steps")?;
            let kind = stage(last["key"].as_str().unwrap_or_default()).map_or("", |s| s.0);
            if g(e, "kind") == kind {
                last["n"] = as_int(&sub(e, "n")?)?;
                if truthy(&g(e, "unit")) {
                    last["unit"] = json!(py_str(&g(e, "unit"))?);
                }
            }
        } else if t == "meshed" {
            let ts = sub(e, "ts")?;
            let run = &mut runs[c];
            run["end"] = ts.clone();
            run["running"] = json!(false);
            if num(&g(e, "cells")) {
                run["elements"] = as_int(&sub(e, "cells")?)?;
            }
            if let Some(last) = run["steps"].as_array_mut().and_then(|s| s.last_mut()) {
                last.as_object_mut().map(|o| o.entry("end").or_insert(ts));
            }
            cur = None;
        }
    }
    Ok(runs)
}

/// Port of `mesher_runs`: each mesher run in the log, in order, with its stages and their times.
pub fn mesher_runs(events: Value) -> Result<Vec<Value>, String> {
    runs_of(&iterate(&events)?)
}

/// `_log`: the run box's own lines said between start and end.
fn log(events: &[Value], start: &Value, end: &Value) -> R<Vec<Value>> {
    let (Some(a), b) = (epoch(start)?, epoch(end)?) else {
        return Ok(Vec::new());
    };
    let mut out = Vec::new();
    for e in events {
        if g(e, "type") != "narrate" || !truthy(&g(e, "text")) {
            continue;
        }
        let Some(t) = epoch(&g(e, "ts"))? else {
            continue;
        };
        if t < a || b.is_some_and(|b| t > b) {
            continue;
        }
        out.push(json!({"at": iso_value(&json!(t))?, "text": py_str(&sub(e, "text")?)?}));
    }
    Ok(out)
}

// ------------------------------------------------------------------------------------- the stages
/// `_steps`: mesher steps as the graph says them.
fn steps_of(rows: &Value, running: bool) -> R<Vec<Value>> {
    let mut kept = Vec::new();
    for r in items(rows)? {
        if is_mapping(&r) && truthy(&g(&r, "key")) {
            kept.push(r);
        }
    }
    let mut out = Vec::new();
    for (i, r) in kept.iter().enumerate() {
        let key = py_str(&g(r, "key"))?;
        let last = i + 1 == kept.len();
        let mut s = Map::new();
        s.insert("key".into(), json!(key));
        if let Some((_, words)) = stage(&key) {
            s.insert("label".into(), json!(words));
        }
        for (k, v) in span(&g(r, "start"), &g(r, "end"))? {
            s.insert(k.into(), v);
        }
        let status = if running && last && !truthy(&g(r, "end")) {
            RUNNING
        } else {
            DONE
        };
        s.insert("status".into(), json!(status));
        if num(&g(r, "n")) {
            s.insert("n".into(), as_int(&g(r, "n"))?);
            if truthy(&g(r, "unit")) {
                s.insert("unit".into(), json!(py_str(&g(r, "unit"))?));
            }
        }
        if num(&g(r, "mesher_s")) {
            s.insert("mesher_seconds".into(), json!(number(&g(r, "mesher_s"))?));
        }
        out.push(Value::Object(s));
    }
    Ok(out)
}

/// `_split_steps`: (the surface node's steps, the volume node's).
fn split_steps(steps: &[Value]) -> (Vec<Value>, Vec<Value>) {
    let surf: Vec<Value> = steps
        .iter()
        .filter(|s| {
            stage(s["key"].as_str().unwrap_or_default())
                .is_some_and(|(k, _)| SURFACE_KINDS.contains(&k))
        })
        .cloned()
        .collect();
    let vol = steps
        .iter()
        .filter(|s| !surf.iter().any(|x| equal(x, s)))
        .cloned()
        .collect();
    (surf, vol)
}

/// `_ledger_steps`: the ledger's step rows split as the surface's and the volume's.
fn ledger_steps(build: &Value) -> R<(Vec<Value>, Vec<Value>)> {
    let key_of = |name: &str| STEP_NAMES.iter().find(|(_, n)| *n == name).map(|(k, _)| *k);
    let (mut surf, mut vol) = (Vec::new(), Vec::new());
    for s in items(&at(build, "steps")?)? {
        if !is_mapping(&s) || !truthy(&g(&s, "name")) {
            continue;
        }
        let name = py_str(&g(&s, "name"))?;
        let mut row = Map::new();
        if let Some(key) = key_of(&name).filter(|k| !k.is_empty()) {
            row.insert("key".into(), json!(key));
        }
        row.insert("label".into(), json!(name));
        row.insert("status".into(), json!(DONE));
        if num(&g(&s, "seconds")) {
            row.insert("seconds".into(), json!(round1(number(&g(&s, "seconds"))?)));
        }
        if truthy(&g(&s, "reused")) {
            row.insert("reused".into(), json!(true));
        }
        let into = if key_of(&name).is_some_and(|k| SURFACE_STEPS.contains(&k)) {
            &mut surf
        } else {
            &mut vol
        };
        into.push(Value::Object(row));
    }
    Ok((surf, vol))
}

/// `_inputs`: a build's commands that are inputs of `stage`.
fn inputs(controls: &Value, stage_name: &str) -> R<Vec<Value>> {
    let mut out = Vec::new();
    for c in items(controls)? {
        if !is_mapping(&c) || !truthy(&g(&c, "op")) {
            continue;
        }
        let op = py_str(&g(&c, "op"))?;
        if op_stage(&op) != stage_name {
            continue;
        }
        let value: Pairs = pairs(&c)
            .into_iter()
            .filter(|(k, _)| !CONTROL_META.iter().any(|m| k == m))
            .collect();
        let all = [
            ("key", json!(op)),
            ("id", g(&c, "id")),
            ("value", dict_value(value)),
        ];
        let kept: Map<String, Value> = all
            .into_iter()
            .filter(|(_, v)| truthy(v))
            .map(|(k, v)| (k.into(), v))
            .collect();
        out.push(Value::Object(kept));
    }
    Ok(out)
}

/// `_check`: one check with its pass count.
fn check(name: String, passed: &Value, extra: Vec<(&str, Value)>) -> Value {
    let mut out = Map::new();
    out.insert("name".into(), json!(name));
    for (k, v) in extra {
        if !v.is_null() && v != "" {
            out.insert(k.into(), v);
        }
    }
    match passed.as_bool() {
        Some(p) => {
            out.insert("result".into(), json!(if p { "passed" } else { "failed" }));
            out.insert("passed".into(), json!(u8::from(p)));
            out.insert("of".into(), json!(1));
        }
        None => {
            out.insert("result".into(), json!("not_judged"));
        }
    }
    Value::Object(out)
}

/// `_mesh_checks`: a build's checks from its trace row.
fn mesh_checks(row: &Value) -> R<Vec<Value>> {
    let mut out = Vec::new();
    for c in mappings_of(&g(row, "checklist"))? {
        let name = py_str(&or(g(&c, "says"), || g(&c, "id")))?;
        out.push(check(
            name,
            &g(&c, "passed"),
            vec![
                ("id", g(&c, "id")),
                ("value", g(&c, "measured")),
                ("by", json!("opus")),
            ],
        ));
    }
    for m in items(&g(row, "final_check"))? {
        if is_mapping(&m) && truthy(&g(&m, "what")) {
            let passed = if truthy(&g(&m, "not_judged")) {
                Value::Null
            } else {
                json!(false)
            };
            out.push(check(
                py_str(&g(&m, "what"))?,
                &passed,
                vec![("value", g(&m, "measured")), ("by", json!("product"))],
            ));
        }
    }
    if truthy(&g(row, "ok")) && !truthy(&g(row, "final_check")) && !truthy(&g(row, "ledger_only")) {
        out.push(check(
            "Product check".into(),
            &json!(true),
            vec![("by", json!("product"))],
        ));
    }
    Ok(out)
}

/// `_mesh_outputs`.
fn mesh_outputs(row: &Value, surface: bool) -> R<Vec<Value>> {
    let numbers = m(&g(row, "numbers"));
    let mut out = Vec::new();
    if surface {
        let surf = g(row, "surface");
        if truthy(&surf) {
            if !is_mapping(&surf) {
                return Err(format!(
                    "AttributeError: '{}' object has no attribute 'items'",
                    type_name(&surf)
                ));
            }
            for (k, v) in pairs(&surf) {
                if num(&v) {
                    out.push(json!({"key": format!("surface_{}", py_str(&k)?), "value": v}));
                }
            }
        }
        return Ok(out);
    }
    if num(&g(row, "elements")) {
        out.push(json!({"key": "elements", "value": as_int(&g(row, "elements"))?}));
    }
    for k in ["nodes", "order"] {
        if num(&g(&numbers, k)) {
            out.push(json!({"key": k, "value": g(&numbers, k)}));
        }
    }
    if is_mapping(&g(&numbers, "kinds")) {
        out.push(json!({"key": "kinds", "value": g(&numbers, "kinds")}));
    }
    let size = g(&numbers, "size_mm");
    if is_mapping(&size) && truthy(&size) {
        out.push(json!({"key": "size_mm", "value": size}));
    }
    Ok(out)
}

/// `_quality_outputs`.
fn quality_outputs(row: &Value) -> R<Vec<Value>> {
    let numbers = m(&g(row, "numbers"));
    let mut out = Vec::new();
    for k in ["quality", "growth", "gap_to_cad"] {
        let v = g(&numbers, k);
        if is_mapping(&v) && truthy(&v) {
            out.push(json!({"key": k, "value": v}));
        }
    }
    for k in ["under_floor", "floor"] {
        if num(&g(&numbers, k)) {
            out.push(json!({"key": k, "value": g(&numbers, k)}));
        }
    }
    let spots = mappings_of(&g(&numbers, "worst_elements"))?;
    if !spots.is_empty() {
        out.push(json!({"key": "worst_elements", "value": spots}));
    }
    Ok(out)
}

/// `_steps_status`.
fn steps_status(steps: &[Value], status: &Value, running: bool) -> Value {
    if !running {
        return status.clone();
    }
    if steps.is_empty() {
        return json!(WAITING);
    }
    json!(if steps.iter().any(|s| g(s, "status") == RUNNING) {
        RUNNING
    } else {
        DONE
    })
}

/// `_status_of`.
fn status_of(row: &Value, running: bool) -> Value {
    if running {
        return json!(RUNNING);
    }
    if holds(row, "ok") && g(row, "ok").is_null() {
        return Value::Null;
    }
    let ok = if holds(row, "ok") {
        truthy(&g(row, "ok"))
    } else {
        true
    };
    json!(if ok { DONE } else { FAILED })
}

// ------------------------------------------------------------------------------------- the nodes
fn cad_node(trace: &Value, check_rec: &Value) -> R<Option<Value>> {
    let cad = m(&at(trace, "cad")?);
    let facts = m(&at(check_rec, "facts")?);
    if !truthy(&cad) && !truthy(&facts) {
        return Ok(None);
    }
    let mut ins = Vec::new();
    let name = or(g(&facts, "upload_name"), || g(&facts, "file_name"));
    if truthy(&name) {
        ins.push(json!({"key": "file", "value": py_str(&name)?}));
    }
    let keys = [
        "bodies",
        "faces",
        "edges",
        "box_mm",
        "diag_mm",
        "unit_to_mm",
        "bonded",
        "surface",
        "triangles",
        "faces_from",
    ];
    let mut outs: Vec<Value> = keys
        .iter()
        .filter(|k| holds(&cad, k))
        .map(|k| json!({"key": k, "value": g(&cad, k)}))
        .collect();
    if num(&g(&facts, "scale_to_m")) {
        outs.push(json!({"key": "scale_to_m", "value": number(&g(&facts, "scale_to_m"))?}));
    }
    if g(&facts, "unit_assumed").is_boolean() {
        outs.push(json!({"key": "unit_assumed", "value": g(&facts, "unit_assumed")}));
    }
    let reader = g(&cad, "reader");
    Ok(Some(node(vec![
        ("id", json!("cad")),
        ("kind", json!("cad")),
        ("label", json!(label("cad"))),
        ("status", json!(DONE)),
        (
            "tool",
            if is_mapping(&reader) {
                reader
            } else {
                Value::Null
            },
        ),
        ("inputs", json!(ins)),
        ("outputs", json!(outs)),
    ])))
}

fn check_node(check_rec: &Value) -> R<Option<Value>> {
    let facts = m(&at(check_rec, "facts")?);
    let v = m(&g(&facts, "validity"));
    if !truthy(&v) {
        return Ok(None);
    }
    let mut checks = Vec::new();
    for (sev, word) in [
        ("reasons", "error"),
        ("warnings", "warning"),
        ("notes", "info"),
    ] {
        for f in items(&g(&v, sev))? {
            if !is_mapping(&f) || !truthy(&g(&f, "code")) {
                continue;
            }
            let mut c = Map::new();
            c.insert(
                "name".into(),
                json!(py_str(&or(g(&f, "message"), || g(&f, "code")))?),
            );
            c.insert("code".into(), json!(py_str(&g(&f, "code"))?));
            c.insert("severity".into(), json!(word));
            if num(&g(&f, "count")) {
                c.insert("count".into(), as_int(&g(&f, "count"))?);
            }
            if truthy(&g(&f, "places")) {
                c.insert("places".into(), json!(iterate(&g(&f, "places"))?));
            }
            checks.push(Value::Object(c));
        }
    }
    let mut outs = Vec::new();
    for k in ["clean", "complete"] {
        if g(&v, k).is_boolean() {
            outs.push(json!({"key": k, "value": g(&v, k)}));
        }
    }
    let measured = g(&v, "measured");
    if is_mapping(&measured) && truthy(&measured) {
        outs.push(json!({"key": "measured", "value": measured}));
    }
    let log_lines = if truthy(&g(&v, "summary")) {
        vec![json!({"text": py_str(&g(&v, "summary"))?})]
    } else {
        vec![]
    };
    let mut tool = json!({"name": "clean check"});
    if truthy(&g(&v, "version")) {
        tool["version"] = json!(py_str(&g(&v, "version"))?);
    }
    let seconds = if num(&g(&v, "seconds")) {
        json!(round1(number(&g(&v, "seconds"))?))
    } else {
        Value::Null
    };
    let status = if g(&v, "kind") == "check_failed" {
        FAILED
    } else {
        DONE
    };
    Ok(Some(node(vec![
        ("id", json!("check")),
        ("kind", json!("check")),
        ("label", json!(label("check"))),
        ("status", json!(status)),
        ("tool", tool),
        ("seconds", seconds),
        ("checks", json!(checks)),
        ("outputs", json!(outs)),
        ("log", json!(log_lines)),
    ])))
}

/// `dict(v or {})`.
fn dict_of(v: &Value) -> R<Value> {
    if !truthy(v) {
        return Ok(json!({}));
    }
    Ok(dict_value(turn_rs::port::dicts::py_dict(&Some(v.clone()))?))
}

fn repair_node(repair: &Value, events: &[Value], check: Option<&Value>) -> R<Option<Value>> {
    let mut prog = Vec::new();
    for e in events {
        if g(e, "type") == "repair_progress" && is_mapping(&g(e, "progress")) {
            prog.push(e.clone());
        }
    }
    if !truthy(repair) && prog.is_empty() {
        return Ok(None);
    }
    let r = dict_of(repair)?;
    let mut found = num_bigint::BigInt::from(0);
    for c in items(&g(&check.cloned().unwrap_or_else(|| json!({})), "checks"))? {
        if at(&c, "severity")? == "error" {
            found += py_int(&or(at(&c, "count")?, || json!(1)))?;
        }
    }
    if truthy(&g(&r, "skipped_by_request")) || g(&r, "choice") == "off" {
        let why = if truthy(&g(&r, "summary")) {
            py_str(&g(&r, "summary"))?
        } else {
            "repair off".into()
        };
        let mut skipped = json!({"why": why, "by": "request"});
        if check.is_some() {
            skipped["check_errors"] = int(&found);
        }
        return Ok(Some(node(vec![
            ("id", json!("repair")),
            ("kind", json!("repair")),
            ("label", json!(label("repair"))),
            ("status", json!(SKIPPED)),
            ("skipped", skipped),
        ])));
    }
    let mut steps: Vec<Value> = Vec::new();
    for e in &prog {
        let stage_name = text(&at(&g(e, "progress"), "stage")?)?;
        if stage_name.is_empty()
            || steps
                .last()
                .is_some_and(|l| l["key"] == stage_name.as_str())
        {
            continue;
        }
        let ts = sub(e, "ts")?;
        if let Some(last) = steps.last_mut() {
            last["end"] = ts.clone();
        }
        steps.push(json!({"key": stage_name, "start": ts}));
    }
    let done = truthy(&g(&r, "ran")) || steps.last().is_some_and(|l| l["key"] == "done");
    if done && let Some(last) = steps.last_mut() {
        let start = last["start"].clone();
        last.as_object_mut()
            .map(|o| o.entry("end").or_insert(start));
    }
    let status = if truthy(&g(&r, "waiting_for_review")) {
        WAITING
    } else if done {
        DONE
    } else {
        RUNNING
    };
    let mut outs = Vec::new();
    for k in [
        "outcome",
        "counts",
        "max_change_mm",
        "allowed_change_mm",
        "volume_ratio",
        "size_ratio",
        "applied",
        "meshes_with_hexera",
        "changes",
    ] {
        if !absent(&g(&r, k)) {
            outs.push(json!({"key": k, "value": g(&r, k)}));
        }
    }
    let mut checks = Vec::new();
    for p in items(&g(&r, "problems"))? {
        if is_mapping(&p) {
            let name = or(or(g(&p, "type_text"), || g(&p, "type")), || {
                json!("problem")
            });
            let mut c = json!({"name": py_str(&name)?});
            if truthy(&g(&p, "status")) {
                c["result"] = json!(py_str(&g(&p, "status"))?);
            }
            checks.push(c);
        }
    }
    if truthy(&g(&r, "check")) {
        checks.push(json!({"name": py_str(&g(&r, "check"))?}));
    }
    let tool = if truthy(&g(&r, "engine")) {
        json!({"name": "CAD repair", "version": py_str(&g(&r, "engine"))?})
    } else {
        Value::Null
    };
    let seconds = if num(&g(&r, "seconds")) {
        Some(round1(number(&g(&r, "seconds"))?))
    } else {
        None
    };
    let mut log_lines = Vec::new();
    for e in &prog {
        let p = g(e, "progress");
        if truthy(&at(&p, "text")?) {
            log_lines.push(
                json!({"at": iso_value(&sub(e, "ts")?)?, "text": py_str(&sub(&p, "text")?)?}),
            );
        }
    }
    if truthy(&g(&r, "summary")) {
        log_lines.push(json!({"text": py_str(&g(&r, "summary"))?}));
    }
    let mut fields = vec![
        ("id", json!("repair")),
        ("kind", json!("repair")),
        ("label", json!(label("repair"))),
        ("status", json!(status)),
        ("tool", tool),
    ];
    if let Some(s) = seconds {
        fields.push(("seconds", json!(s)));
    }
    if let (Some(first), Some(last)) = (steps.first(), steps.last()) {
        fields.extend(span(&first["start"], &g(last, "end"))?);
    }
    fields.push(("steps", json!(steps_of(&json!(steps), !done)?)));
    fields.push(("outputs", json!(outs)));
    fields.push(("checks", json!(checks)));
    fields.push(("log", json!(log_lines)));
    Ok(Some(node(fields)))
}

/// One build of the run: its trace row, its mesher run, and whether it runs now.
struct Build {
    row: Value,
    run: Option<Value>,
    running: bool,
}

/// `_build_rows`.
fn build_rows(trace: &Value, runs: &[Value], live: bool) -> R<Vec<Build>> {
    let rows = mappings_of(&at(trace, "builds")?)?;
    let n = if truthy(&at(trace, "done")?) {
        rows.len()
    } else {
        rows.len().max(runs.len())
    };
    let mut out = Vec::new();
    for i in 0..n {
        let mut row = rows.get(i).cloned().unwrap_or_else(|| json!({}));
        let run = runs.get(i).cloned();
        let running = live
            && g(&row, "ok").is_null()
            && run.as_ref().is_some_and(|r| truthy(&g(r, "running")));
        if !truthy(&row)
            && !running
            && let Some(r) = &run
        {
            row = json!({"ok": if truthy(&g(r, "running")) { Value::Null } else { json!(num(&g(r, "elements"))) }});
        }
        out.push(Build { row, run, running });
    }
    Ok(out)
}

/// `(run or {}).get(key)`.
fn run_get(run: &Option<Value>, key: &str) -> Value {
    run.as_ref().map_or(Value::Null, |r| g(r, key))
}

/// `_review`.
fn review_of(review: &Value, row: &Value) -> R<Value> {
    if !truthy(review) && !truthy(&g(row, "checklist")) {
        return Ok(Value::Null);
    }
    let mut lines = Vec::new();
    for c in items(&g(row, "checklist"))? {
        if at(&c, "passed")?.is_boolean() {
            lines.push(c);
        }
    }
    let mut out = Map::new();
    for k in ["summary", "broken", "notes", "by"] {
        if truthy(review) && truthy(&at(review, k)?) {
            out.insert(k.into(), sub(review, k)?);
        }
    }
    if !lines.is_empty() {
        out.insert(
            "passed".into(),
            json!(lines.iter().filter(|c| truthy(&g(c, "passed"))).count()),
        );
        out.insert("of".into(), json!(lines.len()));
    }
    if truthy(review) && truthy(&at(review, "at")?) {
        out.insert("at".into(), iso_value(&sub(review, "at")?)?);
    }
    Ok(if out.is_empty() {
        Value::Null
    } else {
        Value::Object(out)
    })
}

/// `_decision`.
fn decision_of(d: &Value) -> R<Value> {
    if !truthy(d) {
        return Ok(Value::Null);
    }
    let mut out = Map::new();
    for k in ["action", "why", "build", "status"] {
        if truthy(&at(d, k)?) {
            out.insert(k.into(), sub(d, k)?);
        }
    }
    if truthy(&at(d, "at")?) {
        out.insert("at".into(), iso_value(&sub(d, "at")?)?);
    }
    Ok(if out.is_empty() {
        Value::Null
    } else {
        Value::Object(out)
    })
}

/// `_ledger_checks`: the part's own limits on this build.
fn ledger_checks(build: &Value) -> R<Vec<Value>> {
    let mut out = Vec::new();
    for c in items(&at(build, "checks")?)? {
        if !is_mapping(&c) || !truthy(&g(&c, "name")) {
            continue;
        }
        let res = g(&c, "result");
        let passed = if res == "passed" {
            json!(true)
        } else if res == "failed" {
            json!(false)
        } else {
            Value::Null
        };
        let extra = vec![
            ("field", g(&c, "field")),
            ("op", g(&c, "op")),
            ("limit", g(&c, "limit")),
            ("value", g(&c, "value")),
            ("by", json!("limits")),
        ];
        out.push(check(py_str(&g(&c, "name"))?, &passed, extra));
    }
    Ok(out)
}

/// `_pictures`.
fn pictures(build: &Value) -> R<Vec<Value>> {
    let mut out = Vec::new();
    for p in items(&at(build, "pictures")?)? {
        if is_mapping(&p) && truthy(&g(&p, "url")) {
            let mut kept = Map::new();
            for k in ["url", "caption"] {
                if truthy(&g(&p, k)) {
                    kept.insert(k.into(), g(&p, k));
                }
            }
            out.push(Value::Object(kept));
        }
    }
    Ok(out)
}

/// `[x for x in steps if x["key"] <in/not in> keys]`, with Python's KeyError for a step that has no key.
fn steps_with(steps: &[Value], keys: &[&str], inside: bool) -> R<Vec<Value>> {
    let mut out = Vec::new();
    for s in steps {
        let k = sub(s, "key")?;
        if keys.iter().any(|x| k == *x) == inside {
            out.push(s.clone());
        }
    }
    Ok(out)
}

/// `s.get(key)` of the first or last step.
fn step_at(steps: &[Value], first: bool, key: &str) -> Value {
    let s = if first { steps.first() } else { steps.last() };
    s.map_or(Value::Null, |s| g(s, key))
}

/// `_mesh_nodes`: surface, volume and quality of the first build, Opus's review, each later build as a fix round, and
/// the export of the delivered one.
fn mesh_nodes(trace: &Value, events: &[Value], build: &Value, outputs: &Value) -> R<Vec<Value>> {
    let runs = runs_of(events)?;
    let live = text(&at(build, "status")?)? == "building";
    let mut builds = build_rows(trace, &runs, live)?;
    if builds.is_empty() && truthy(&at(build, "steps")?) {
        let status = at(build, "status")?;
        let delivered = ["passed", "notes", "concerns", "not_reviewed"]
            .iter()
            .any(|s| status == *s);
        let ok = if delivered { json!(true) } else { Value::Null };
        builds = vec![Build {
            row: json!({"ok": ok, "ledger_only": true}),
            run: None,
            running: false,
        }];
    }
    let delivered = at(trace, "delivered")?;
    let decisions = mappings_of(&at(trace, "decisions")?)?;
    let mut nodes: Vec<Value> = Vec::new();
    let mut prev_controls = json!([]);
    for (i, b) in builds.iter().enumerate() {
        let (row, run, running) = (&b.row, &b.run, b.running);
        let bid = g(row, "id");
        let start = or(g(row, "started_at"), || run_get(run, "start"));
        let end = or(g(row, "ended_at"), || run_get(run, "end"));
        let raw = or(or(g(row, "steps"), || run_get(run, "steps")), || json!([]));
        let steps = steps_of(&raw, running)?;
        let status = status_of(row, running);
        let tool = if is_mapping(&g(row, "tool")) {
            g(row, "tool")
        } else {
            Value::Null
        };
        let decision = decisions
            .iter()
            .find(|d| equal(&g(d, "after"), &bid))
            .cloned();
        let review = if is_mapping(&g(row, "review")) {
            g(row, "review")
        } else {
            Value::Null
        };
        let mut checks = mesh_checks(row)?;
        let is_delivered = truthy(&bid) && equal(&bid, &delivered);
        if is_delivered {
            let ledger = ledger_checks(build)?;
            let names: Vec<Value> = ledger.iter().map(|x| x["name"].clone()).collect();
            checks = ledger
                .into_iter()
                .chain(checks.into_iter().filter(|c| !names.contains(&c["name"])))
                .collect();
        }
        let elements = or(g(row, "elements"), || run_get(run, "elements"));
        let kept = if truthy(&g(row, "not_kept")) {
            json!(false)
        } else {
            Value::Null
        };
        let own_log = log(events, &start, &end)?;
        let nxt = builds.get(i + 1);
        let nxt_start = nxt.map_or(Value::Null, |n| {
            or(g(&n.row, "started_at"), || run_get(&n.run, "start"))
        });
        let decided = decision.clone().unwrap_or_else(|| json!({}));
        let stop = or(nxt_start, || g(&decided, "at"));
        let after = if truthy(&end) && truthy(&stop) && !running {
            log(events, &end, &stop)?
        } else {
            Vec::new()
        };
        let pics = || -> R<Value> {
            Ok(if is_delivered {
                json!(pictures(build)?)
            } else {
                json!([])
            })
        };
        let delivered_flag = if is_delivered {
            json!(true)
        } else {
            Value::Null
        };
        let controls = or(g(row, "controls"), || json!([]));
        if i == 0 {
            let (surf, vol) = if steps.is_empty() && builds.len() == 1 {
                ledger_steps(build)?
            } else {
                split_steps(&steps)
            };
            let s_end = step_at(&surf, false, "ended_at");
            let mut v_start = step_at(&vol, true, "started_at");
            let s_stop = or(s_end, || {
                if vol.is_empty() {
                    end.clone()
                } else {
                    v_start.clone()
                }
            });
            let mut fields = vec![
                ("id", json!("surface")),
                ("kind", json!("surface")),
                ("label", json!(label("surface"))),
                ("build", bid.clone()),
                (
                    "status",
                    if vol.is_empty() || !running {
                        status.clone()
                    } else {
                        json!(DONE)
                    },
                ),
                ("tool", tool.clone()),
            ];
            fields.extend(span(&start, &s_stop)?);
            fields.extend([
                ("inputs", json!(inputs(&controls, "surface")?)),
                ("steps", json!(surf)),
                ("outputs", json!(mesh_outputs(row, true)?)),
                ("log", json!(log(events, &start, &s_stop)?)),
            ]);
            nodes.push(node(fields));
            let mut vol_outputs = mesh_outputs(row, false)?;
            if vol_outputs.is_empty() && num(&elements) {
                vol_outputs = vec![json!({"key": "elements", "value": as_int(&elements)?})];
            }
            let far = steps_with(&vol, &FAR_FIELD_STEPS, true)?;
            let lay = steps_with(&vol, &LAYER_STEPS, true)?;
            let vol = steps_with(&vol, &[FAR_FIELD_STEPS[0], LAYER_STEPS[0]], false)?;
            let far_in = inputs(&controls, "far_field")?;
            if !far.is_empty() || !far_in.is_empty() {
                let mut fields = vec![
                    ("id", json!("far_field")),
                    ("kind", json!("far_field")),
                    ("label", json!(label("far_field"))),
                    ("build", bid.clone()),
                    ("status", steps_status(&far, &status, running)),
                    ("tool", tool.clone()),
                ];
                if !far.is_empty() {
                    fields.extend(span(
                        &step_at(&far, true, "started_at"),
                        &step_at(&far, false, "ended_at"),
                    )?);
                }
                fields.extend([("inputs", json!(far_in)), ("steps", json!(far))]);
                if !far.is_empty() && !vol.is_empty() {
                    v_start = step_at(&vol, true, "started_at");
                }
                nodes.push(node(fields));
            }
            if !vol.is_empty() || !running {
                let lay_waits = steps_status(&lay, &status, running) == WAITING;
                let v_status = if running && !lay.is_empty() && !lay_waits {
                    json!(DONE)
                } else {
                    status.clone()
                };
                let mut fields = vec![
                    ("id", json!("volume")),
                    ("kind", json!("volume")),
                    ("label", json!(label("volume"))),
                    ("build", bid.clone()),
                    ("status", v_status),
                    ("tool", tool.clone()),
                ];
                fields.extend(span(&v_start, &end)?);
                fields.extend([
                    ("inputs", json!(inputs(&controls, "volume")?)),
                    ("steps", json!(vol)),
                    ("outputs", json!(vol_outputs)),
                    (
                        "log",
                        json!(log(events, &or(v_start.clone(), || s_stop.clone()), &end)?),
                    ),
                ]);
                nodes.push(node(fields));
            }
            let lay_in = inputs(&controls, "layers")?;
            if !lay.is_empty() || !lay_in.is_empty() {
                let numbers = or(g(row, "numbers"), || json!({}));
                let groups = at(&numbers, "layer_groups")?;
                let mut fields = vec![
                    ("id", json!("layers")),
                    ("kind", json!("layers")),
                    ("label", json!(label("layers"))),
                    ("build", bid.clone()),
                    ("status", steps_status(&lay, &status, running)),
                    ("tool", tool.clone()),
                ];
                if !lay.is_empty() {
                    fields.extend(span(
                        &step_at(&lay, true, "started_at"),
                        &step_at(&lay, false, "ended_at"),
                    )?);
                }
                let outs = if truthy(&groups) && !running {
                    json!([{"key": "layer_groups", "value": groups}])
                } else {
                    json!([])
                };
                fields.extend([
                    ("inputs", json!(lay_in)),
                    ("steps", json!(lay)),
                    ("outputs", outs),
                ]);
                nodes.push(node(fields));
            }
            if !running && (!checks.is_empty() || !quality_outputs(row)?.is_empty()) {
                nodes.push(node(vec![
                    ("id", json!("quality")),
                    ("kind", json!("quality")),
                    ("label", json!(label("quality"))),
                    ("build", bid.clone()),
                    (
                        "status",
                        json!(if status == FAILED { FAILED } else { DONE }),
                    ),
                    ("checks", json!(checks)),
                    ("outputs", json!(quality_outputs(row)?)),
                    ("pictures", pics()?),
                    ("delivered", delivered_flag.clone()),
                ]));
            }
            if truthy(&review) || decision.is_some() {
                let reviewed = or(
                    if truthy(&review) {
                        g(&review, "at")
                    } else {
                        Value::Null
                    },
                    || g(&decided, "at"),
                );
                nodes.push(node(vec![
                    ("id", json!("review")),
                    ("kind", json!("review")),
                    ("label", json!(label("review"))),
                    ("build", bid.clone()),
                    ("status", json!(DONE)),
                    ("tool", json!({"name": "Opus"})),
                    ("review", review_of(&review, row)?),
                    (
                        "decision",
                        decision_of(&decision.clone().unwrap_or_default())?,
                    ),
                    ("log", json!(after)),
                    ("ended_at", iso_value(&reviewed)?),
                ]));
            }
        } else {
            let mut fix_out = mesh_outputs(row, false)?;
            if fix_out.is_empty() && num(&elements) {
                fix_out = vec![json!({"key": "elements", "value": as_int(&elements)?})];
            }
            if !running {
                fix_out.extend(quality_outputs(row)?);
            }
            let id = if truthy(&bid) {
                py_str(&bid)?
            } else {
                (i + 1).to_string()
            };
            let mut fields = vec![
                ("id", json!(format!("fix:{id}"))),
                ("kind", json!("fix")),
                ("label", json!(format!("{} {i}", label("fix")))),
                ("build", bid.clone()),
                ("status", status.clone()),
                ("tool", tool.clone()),
            ];
            fields.extend(span(&start, &end)?);
            fields.extend([
                ("inputs", json!(changed(&prev_controls, &controls)?)),
                ("steps", json!(steps)),
                ("checks", if running { json!([]) } else { json!(checks) }),
                ("outputs", json!(fix_out)),
                ("review", review_of(&review, row)?),
                (
                    "decision",
                    decision_of(&decision.clone().unwrap_or_default())?,
                ),
                ("log", json!([own_log, after].concat())),
                ("pictures", pics()?),
                ("delivered", delivered_flag.clone()),
                ("kept", kept),
            ]);
            nodes.push(node(fields));
        }
        prev_controls = json!(iterate(&controls)?);
        if truthy(&g(row, "error")) && status == FAILED {
            let error = py_str(&g(row, "error"))?;
            let mesher = nodes.iter_mut().rev().find(|n| {
                let id = n["id"].as_str().unwrap_or_default();
                id == "surface" || id == "volume" || id.starts_with("fix:")
            });
            let mesher = mesher.ok_or("StopIteration")?;
            let o = mesher.as_object_mut().ok_or("node")?;
            if let Some(l) = o.entry("log").or_insert_with(|| json!([])).as_array_mut() {
                l.push(json!({"text": error}));
            }
        }
    }
    if truthy(outputs) {
        let mut rows = Vec::new();
        for o in items(outputs)? {
            let mut r = Map::new();
            r.insert("key".into(), json!(text(&at(&o, "kind")?)?));
            r.insert("label".into(), json!(text(&at(&o, "label")?)?));
            if num(&g(&o, "bytes")) {
                r.insert("bytes".into(), as_int(&g(&o, "bytes"))?);
            }
            if truthy(&g(&o, "url")) {
                r.insert("url".into(), json!(py_str(&g(&o, "url"))?));
            }
            rows.push(Value::Object(r));
        }
        let mut controls = Value::Null;
        for b in &builds {
            if equal(&g(&b.row, "id"), &delivered) {
                controls = g(&b.row, "controls");
                break;
            }
        }
        nodes.push(node(vec![
            ("id", json!("export")),
            ("kind", json!("export")),
            ("label", json!(label("export"))),
            ("status", json!(DONE)),
            ("build", delivered.clone()),
            (
                "inputs",
                json!(inputs(&or(controls, || json!([])), "export")?),
            ),
            ("outputs", json!(rows)),
        ]));
    }
    Ok(nodes)
}

// ------------------------------------------------------------------------------------- the wires
/// `edges_of` over the nodes.
fn edges(nodes: &[Value]) -> R<Vec<Value>> {
    let mut ids: Vec<String> = Vec::new();
    for n in nodes {
        ids.push(py_str(&sub(n, "id")?)?);
    }
    let by = |id: &str| ids.iter().rposition(|i| i == id).map(|i| &nodes[i]);
    let mut out = Vec::new();
    let mut wire = |a: &str, out_key: &str, b: &str, in_key: &str, kind: &str| {
        if by(a).is_some() && by(b).is_some() {
            let mut w = json!({"from": a, "out": out_key, "to": b, "in": in_key});
            if !kind.is_empty() {
                w["kind"] = json!(kind);
            }
            out.push(w);
        }
    };
    let mut part_from = "cad";
    wire("cad", "part", "check", "part", "");
    if let Some(repair) = by("repair") {
        wire("check", "findings", "repair", "findings", "");
        if g(repair, "status") != SKIPPED {
            wire("cad", "part", "repair", "part", "");
            part_from = "repair";
        }
    }
    wire(part_from, "part", "surface", "part", "");
    wire("surface", "surface", "volume", "surface", "");
    wire("far_field", "domain", "volume", "domain", "");
    if by("layers").is_some() {
        wire("volume", "mesh", "layers", "mesh", "");
        wire("layers", "mesh", "quality", "mesh", "");
    } else {
        wire("volume", "mesh", "quality", "mesh", "");
    }
    wire("quality", "checks", "review", "checks", "");
    let fixes: Vec<String> = ids
        .iter()
        .filter(|i| *i == "fix" || i.starts_with("fix:"))
        .cloned()
        .collect();
    let mut prev = if by("review").is_some() {
        "review".to_owned()
    } else {
        "volume".to_owned()
    };
    for f in fixes {
        let out_key = if prev == "review" { "decision" } else { "mesh" };
        wire(&prev, out_key, &f, "commands", "loop");
        prev = f;
    }
    if by("export").is_some() {
        let mut src: Option<Value> = None;
        for n in nodes {
            if truthy(&g(n, "delivered")) && py_str(&sub(n, "id")?)?.starts_with("fix:") {
                src = Some(sub(n, "id")?);
                break;
            }
        }
        let fallback = if by("fix").is_some() { "fix" } else { "volume" };
        match src.filter(truthy) {
            Some(Value::String(s)) => wire(&s, "mesh", "export", "mesh", ""),
            Some(_) => {}
            None => wire(fallback, "mesh", "export", "mesh", ""),
        }
    }
    Ok(out)
}

/// Port of `edges_of`: which node's output feeds which node's input.
pub fn edges_of(nodes: Value) -> Result<Vec<Value>, String> {
    edges(&iterate(&nodes)?)
}

// ------------------------------------------------------------------------------------- the graph
/// The build at work has no row in the trace yet, so no id: its steps take the one the stored views name and no row
/// does.
fn claim(nodes: &mut [Value], trace: &Value, views: &Value) -> R<()> {
    let mut rows = BTreeSet::new();
    for r in items(&at(trace, "builds")?)?
        .iter()
        .filter(|r| is_mapping(r))
    {
        rows.insert(py_str(&at(r, "id")?)?);
    }
    let mut named = BTreeSet::new();
    for k in items(views)? {
        if has(&k, "@")? {
            let Some((_, id)) = k.as_str().and_then(|k| k.split_once('@')) else {
                let kind = type_name(&k);
                return Err(format!(
                    "AttributeError: '{kind}' object has no attribute 'split'"
                ));
            };
            named.insert(id.to_owned());
        }
    }
    let new: Vec<&String> = named.difference(&rows).collect();
    for n in nodes.iter_mut() {
        let steps = ["surface", "far_field", "volume", "layers", "fix"];
        if let ([id], Some(o)) = (&new[..], n.as_object_mut())
            && steps.iter().any(|s| o.get("kind") == Some(&json!(s)))
            && !o.get("build").is_some_and(truthy)
        {
            o.insert("build".into(), json!(id));
        }
    }
    Ok(())
}

/// Port of `graph_of`: the graph of one build from its records.
#[expect(
    clippy::too_many_arguments,
    reason = "the original's keyword arguments, one each"
)]
pub fn graph_of(
    build: Value,
    trace: Option<Value>,
    events: Option<Value>,
    check: Option<Value>,
    repair: Option<Value>,
    outputs: Option<Value>,
    now: Option<Value>,
    views: Option<Value>,
    looks: Option<Value>,
) -> Result<Value, String> {
    let trace = dict_of(&trace.unwrap_or_default())?;
    let ev = parse_events(events.unwrap_or_else(|| json!([])))?;
    let check_rec = dict_of(&check.unwrap_or_default())?;
    let (repair, outputs) = (repair.unwrap_or_default(), outputs.unwrap_or_default());
    let mut nodes = Vec::new();
    if let Some(cad) = cad_node(&trace, &check_rec)?.filter(truthy) {
        nodes.push(cad);
    }
    let chk = check_node(&check_rec)?.filter(truthy);
    if let Some(c) = &chk {
        nodes.push(c.clone());
    }
    if let Some(rep) = repair_node(&repair, &ev, chk.as_ref())?.filter(truthy) {
        nodes.push(rep);
    }
    nodes.extend(mesh_nodes(&trace, &ev, &build, &outputs)?);
    let live = text(&at(&build, "status")?)? == "building";
    let views = views.unwrap_or_default();
    if live {
        claim(&mut nodes, &trace, &views)?;
    }
    let mut nodes = Value::Array(nodes);
    attach(&mut nodes, &trace, &check_rec, &repair, &outputs)?;
    attach_views(&mut nodes, &views, live, &at(&trace, "delivered")?)?;
    attach_looks(&mut nodes, &looks.unwrap_or_default())?;
    let all = nodes.as_array().cloned().unwrap_or_default();
    let mut out = Map::new();
    out.insert("build".into(), at(&build, "number")?);
    out.insert("status".into(), at(&build, "status")?);
    out.insert("live".into(), json!(live));
    for (k, v) in span(&at(&build, "started_at")?, &at(&build, "ended_at")?)? {
        out.insert(k.into(), v);
    }
    out.insert("nodes".into(), nodes);
    out.insert("edges".into(), json!(edges(&all)?));
    if live && let Some(now) = now.filter(|n| !n.is_null()) {
        out.insert("now".into(), iso_value(&now)?);
    }
    out.retain(|_, v| !v.is_null());
    Ok(Value::Object(out))
}

// ------------------------------------------------------------------------------------- family / study
/// `a < b` as Python orders the values a sort key holds.
fn py_lt(a: &Value, b: &Value) -> R<bool> {
    let (ka, kb) = (type_name(a), type_name(b));
    match (a, b) {
        (Value::String(x), Value::String(y)) => Ok(x < y),
        _ if num(a) || ka == "bool" => {
            if num(b) || kb == "bool" {
                Ok(number(a)? < number(b)?)
            } else {
                Err(format!(
                    "TypeError: '<' not supported between instances of '{ka}' and '{kb}'"
                ))
            }
        }
        _ if ka == kb && matches!(ka, "list" | "tuple") => {
            let (x, y) = (iterate(a)?, iterate(b)?);
            for (p, q) in x.iter().zip(&y) {
                if !equal(p, q) {
                    return py_lt(p, q);
                }
            }
            Ok(x.len() < y.len())
        }
        _ => Err(format!(
            "TypeError: '<' not supported between instances of '{ka}' and '{kb}'"
        )),
    }
}

/// `sorted(xs, key=...)` for a short list as CPython runs it: the first natural run, then binary insertion.
fn py_sorted<T: Clone>(mut xs: Vec<(Value, T)>) -> R<Vec<T>> {
    let n = xs.len();
    if n >= 2 {
        let mut run = 2;
        if py_lt(&xs[1].0, &xs[0].0)? {
            while run < n && py_lt(&xs[run].0, &xs[run - 1].0)? {
                run += 1;
            }
            xs[..run].reverse();
        } else {
            while run < n && !py_lt(&xs[run].0, &xs[run - 1].0)? {
                run += 1;
            }
        }
        for i in run..n {
            let (mut lo, mut hi) = (0, i);
            while lo < hi {
                let mid = (lo + hi) / 2;
                if py_lt(&xs[i].0, &xs[mid].0)? {
                    hi = mid;
                } else {
                    lo = mid + 1;
                }
            }
            let item = xs.remove(i);
            xs.insert(lo, item);
        }
    }
    Ok(xs.into_iter().map(|(_, t)| t).collect())
}

/// `json.loads(json.dumps(v, sort_keys=True))`: keys sorted, tuples as lists.
fn canonical(v: &Value) -> Value {
    match v {
        Value::Array(a) => Value::Array(a.iter().map(canonical).collect()),
        Value::Object(o) => match o.get("$tuple") {
            Some(Value::Array(a)) if o.len() == 1 => {
                Value::Array(a.iter().map(canonical).collect())
            }
            _ => {
                let mut keys: Vec<&String> = o.keys().collect();
                keys.sort();
                Value::Object(
                    keys.into_iter()
                        .map(|k| (k.clone(), canonical(&o[k])))
                        .collect(),
                )
            }
        },
        other => other.clone(),
    }
}

/// `int(v or 0)`.
fn int_or0(v: &Value) -> R<num_bigint::BigInt> {
    if truthy(v) { py_int(v) } else { Ok(0.into()) }
}

/// Port of `family_of`: one canvas for a family or a study.
pub fn family_of(study: Value, members: Value) -> Result<Value, String> {
    let mut newest: Vec<(Value, Value, Value)> = Vec::new();
    for member in iterate(&members)? {
        let pair = iterate(&member).map_err(|_| {
            format!(
                "TypeError: cannot unpack non-iterable {} object",
                type_name(&member)
            )
        })?;
        let [row, graph] = <[Value; 2]>::try_from(pair).map_err(|p| {
            if p.len() > 2 {
                "ValueError: too many values to unpack (expected 2)".to_owned()
            } else {
                format!(
                    "ValueError: not enough values to unpack (expected 2, got {})",
                    p.len()
                )
            }
        })?;
        let slot = at(&row, "slot")?;
        let slot = if slot.is_null() {
            json!(format!("#{}", py_str(&at(&row, "number")?)?))
        } else {
            slot
        };
        if let k @ ("list" | "dict" | "set") = type_name(&slot) {
            return Err(format!("TypeError: unhashable type: '{k}'"));
        }
        match newest.iter_mut().find(|(s, _, _)| equal(s, &slot)) {
            None => newest.push((slot, row, graph)),
            Some(held) => {
                if int_or0(&at(&row, "number")?)? > int_or0(&at(&held.1, "number")?)? {
                    held.1 = row;
                    held.2 = graph;
                }
            }
        }
    }
    let mut keyed = Vec::new();
    for (_, row, graph) in newest {
        let slot = g(&row, "slot");
        let first = if slot.is_null() { json!(1e9) } else { slot };
        let key = json!({"$tuple": [first, int(&int_or0(&g(&row, "number"))?)]});
        keyed.push((key, (row, graph)));
    }
    let meshes = py_sorted(keyed)?;
    let budget = at(&study, "budget")?;
    let budget = if is_mapping(&budget) {
        g(&budget, "builds")
    } else {
        Value::Null
    };
    let of = if num(&budget) && truthy(&budget) {
        int(&py_int(&budget)?)
    } else {
        json!(meshes.len())
    };
    let mut order: Vec<String> = Vec::new();
    let mut seen: Vec<(String, Vec<Value>)> = Vec::new();
    for (_, graph) in &meshes {
        for n in items(&at(graph, "nodes")?)? {
            let id = at(&n, "id")?;
            let given = if holds(&n, "id") {
                id.clone()
            } else {
                json!("")
            };
            let nid = if py_str(&given)?.starts_with("fix:") {
                "fix".to_owned()
            } else {
                py_str(&id)?
            };
            match seen.iter_mut().find(|(k, _)| *k == nid) {
                Some((_, ns)) => ns.push(n),
                None => {
                    order.push(nid.clone());
                    seen.push((nid, vec![n]));
                }
            }
        }
    }
    let mut nodes = Vec::new();
    for nid in &order {
        let ns = &seen.iter().find(|(k, _)| k == nid).ok_or("seen")?.1;
        let finished = ns
            .iter()
            .filter(|n| {
                let s = g(n, "status");
                s == DONE || s == SKIPPED
            })
            .count();
        let mut node = Map::new();
        node.insert("id".into(), json!(nid));
        node.insert("kind".into(), at(&ns[0], "kind")?);
        let name = LABELS
            .iter()
            .find(|(k, _)| k == nid)
            .map_or_else(|| at(&ns[0], "label"), |(_, l)| Ok(json!(l)))?;
        node.insert("label".into(), name);
        node.insert("finished".into(), json!({"n": finished, "of": of}));
        for st in [RUNNING, FAILED] {
            let k = ns.iter().filter(|n| g(n, "status") == st).count();
            if k > 0 {
                node.insert(st.into(), json!(k));
            }
        }
        let mut tools: Vec<String> = Vec::new();
        for n in ns {
            let t = at(n, "tool")?;
            if truthy(&t) {
                let said = canonical(&t).to_string();
                if !tools.contains(&said) {
                    tools.push(said);
                }
            }
        }
        if let [one] = tools.as_slice() {
            node.insert("tool".into(), serde_json::from_str(one).unwrap_or_default());
        }
        let mut checks: Vec<((Value, Value), Map<String, Value>)> = Vec::new();
        for n in ns {
            for c in items(&at(n, "checks")?)? {
                if !holds(&c, "passed") {
                    continue;
                }
                let k = (sub(&c, "name")?, at(&c, "by")?);
                let slot = match checks
                    .iter()
                    .position(|(x, _)| equal(&x.0, &k.0) && equal(&x.1, &k.1))
                {
                    Some(i) => i,
                    None => {
                        let mut agg = Map::new();
                        agg.insert("name".into(), k.0.clone());
                        agg.insert("passed".into(), json!(0));
                        agg.insert("of".into(), json!(0));
                        if truthy(&k.1) {
                            agg.insert("by".into(), sub(&c, "by")?);
                        }
                        checks.push((k, agg));
                        checks.len() - 1
                    }
                };
                let passed = py_int(&sub(&c, "passed")?)?;
                let of_n = int_or0(&or(at(&c, "of")?, || json!(1)))?;
                let agg = &mut checks[slot].1;
                let sum =
                    |v: &Value, d: &num_bigint::BigInt| -> R<Value> { Ok(int(&(py_int(v)? + d))) };
                agg["passed"] = sum(&agg["passed"], &passed)?;
                agg["of"] = sum(&agg["of"], &of_n)?;
            }
        }
        if !checks.is_empty() {
            node.insert(
                "checks".into(),
                json!(
                    checks
                        .into_iter()
                        .map(|(_, a)| Value::Object(a))
                        .collect::<Vec<_>>()
                ),
            );
        }
        nodes.push(Value::Object(node));
    }
    let mut runs = Vec::new();
    for (row, graph) in &meshes {
        let mut r = Map::new();
        for k in ["number", "status", "slot", "slot_name", "try"] {
            let v = at(row, k)?;
            if !v.is_null() {
                r.insert(k.into(), v);
            }
        }
        for n in items(&at(graph, "nodes")?)? {
            if at(&n, "status")? == RUNNING {
                let cur = sub(&n, "id")?;
                if truthy(&cur) {
                    r.insert("at".into(), cur);
                }
                break;
            }
        }
        runs.push(Value::Object(r));
    }
    let wires: Vec<Value> = nodes
        .iter()
        .map(|n| json!({"id": n["id"], "status": g(n, "status")}))
        .collect();
    let mut out = Map::new();
    out.insert("study".into(), at(&study, "id")?);
    out.insert("kind".into(), at(&study, "kind")?);
    out.insert("of".into(), of);
    out.insert("nodes".into(), json!(nodes));
    out.insert("runs".into(), json!(runs));
    out.insert("edges".into(), json!(edges(&wires)?));
    out.retain(|_, v| !v.is_null());
    Ok(Value::Object(out))
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn times_read_as_python_reads_them() {
        assert_eq!(
            iso_value(&json!(1.5)).unwrap(),
            "1970-01-01T00:00:01.500000+00:00"
        );
        assert_eq!(
            iso_value(&json!("2024-W01-3T00:00+00:00")).unwrap(),
            "2024-01-03T00:00:00+00:00"
        );
        assert_eq!(
            iso_value(&json!("2024-01-01T12:00+05:30:15.5")).unwrap(),
            "2024-01-01T06:29:44.500000+00:00"
        );
        assert_eq!(iso_value(&json!("2024-01-01T24:00")).unwrap(), Value::Null);
        assert_eq!(
            iso_value(&json!("2024-01-01T12:00:00.")).unwrap(),
            Value::Null
        );
        assert_eq!(iso_value(&json!(253_402_300_800_i64)).unwrap(), Value::Null);
        assert_eq!(epoch(&json!("1970-01-01T00:00:01.5Z")).unwrap(), Some(1.5));
    }
}
