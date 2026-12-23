//! The Rust port of `src/meshpipeline/engines/step_times.py`: an FEA run's step log read from its text, what its
//! steps sum to, the report's rows and their durations.
//!
//! Python's `sorted` is CPython's list sort for a short list (a natural run, then binary insertion, comparing with
//! `<` only); past 64 steps CPython merges runs instead, which gives the same order while no step's time is NaN.

#![forbid(unsafe_code)]

use serde_json::{Map, Value, json};
use turn_rs::port::carry;
use turn_rs::port::dicts::{dict_value, hashable, items_of, iterate, py_dict, py_type};
use turn_rs::port::{equal, number, py_int, py_str};

type R<T> = Result<T, String>;

/// `RULE`.
const RULE: &str = "RUN-11";
/// `_PHASES`: steps that hold every step after them, up to the next pass.
const PHASES: [&str; 2] = ["comparison", "refill"];

/// `NAMES.get(key)`: the steps in plain words.
fn named(key: &str) -> Option<&'static str> {
    Some(match key {
        "measuring" => "Measuring the part",
        "planning" => "Planning the element sizes",
        "sizing" => "Setting the element sizes",
        "surface" => "Meshing the surfaces",
        "volume" => "Filling the solid with elements",
        "optimising" => "Improving the elements (smoothing and swapping)",
        "quality_pass" => "Improving the elements (the quality pass)",
        "curving" => "Curving the elements onto the surface",
        "settling" => "Checking the curved elements",
        "writing" => "Measuring the elements and writing the solver files",
        "comparison" => "A second mesh to compare, short edges as drawn",
        "refill" => "Filling the solid again another way",
        "delivering" => "Checking and delivering the mesh",
        _ => return None,
    })
}

/// `FILLS.get(algorithm)`: the fill's algorithm in plain words.
fn fill_words(algorithm: &str) -> Option<&'static str> {
    match algorithm {
        "hxt" => Some("the fast fill, on {threads} threads"),
        "delaunay" => Some("the standard fill, on one thread"),
        _ => None,
    }
}

/// `v.get(key)` of a dict; Python's AttributeError for any other value.
fn get(v: &Value, key: &str) -> R<Value> {
    turn_rs::port::at(v, key)
}

/// `v[key]` with a str key: the item, Python's KeyError, or the TypeError of a value that is no dict.
fn item(v: &Value, key: &str) -> R<Value> {
    let kind = py_type(v);
    let found = items_of(v).ok_or_else(|| match kind {
        "list" | "tuple" => {
            format!("TypeError: {kind} indices must be integers or slices, not str")
        }
        "str" => "TypeError: string indices must be integers, not 'str'".to_owned(),
        "bytes" => "TypeError: byte indices must be integers or slices, not str".to_owned(),
        _ => format!("TypeError: '{kind}' object is not subscriptable"),
    })?;
    let found = found.into_iter().find(|(k, _)| k.as_str() == Some(key));
    found
        .map(|(_, x)| x)
        .ok_or_else(|| format!("KeyError: '{key}'"))
}

fn truthy(v: &Value) -> bool {
    vocabulary_rs::port::truthy(v)
}

/// Whether a value is the str `text` (`v == text`).
fn is(v: &Value, text: &str) -> bool {
    v.as_str() == Some(text)
}

/// A float of no sign as the bindings carry it (an infinity as a marker).
fn float(x: f64) -> Value {
    if x.is_infinite() {
        json!({"$num": "Infinity"})
    } else {
        json!(x)
    }
}

/// `max(0.0, x)`: `x` only when it is greater.
fn at_least_zero(x: f64) -> f64 {
    if x > 0.0 { x } else { 0.0 }
}

/// `round(x, 1)`: the correctly rounded tenth (a tie, as the exact binary value has it, to the even one).
fn round1(x: f64) -> f64 {
    if !x.is_finite() {
        return x;
    }
    format!("{x:.1}").parse().unwrap_or(x)
}

/// `str.splitlines()`: the lines, split at every line boundary Python knows (`\r\n` is one).
fn splitlines(text: &str) -> Vec<&str> {
    let boundary = |c: char| "\n\r\u{b}\u{c}\u{1c}\u{1d}\u{1e}\u{85}\u{2028}\u{2029}".contains(c);
    let (mut out, mut rest) = (Vec::new(), text);
    while let Some((i, c)) = rest.char_indices().find(|(_, c)| boundary(*c)) {
        out.push(&rest[..i]);
        let next = i + c.len_utf8();
        rest = &rest[next + usize::from(c == '\r' && rest[next..].starts_with('\n'))..];
    }
    if !rest.is_empty() {
        out.push(rest);
    }
    out
}

/// `sorted(xs, key=...)` with float keys, as CPython sorts a short list: the first natural run (a strictly
/// descending one reversed), then binary insertion of the rest, comparing with `<` (a NaN is never less).
fn py_sorted<T>(mut xs: Vec<(f64, T)>) -> Vec<T> {
    let n = xs.len();
    let mut run = n.min(2);
    let down = n > 1 && xs[1].0 < xs[0].0;
    while run < n && (xs[run].0 < xs[run - 1].0) == down {
        run += 1;
    }
    if down {
        xs[..run].reverse();
    }
    for start in run..n {
        let (mut l, mut r) = (0, start);
        while l < r {
            let p = l + (r - l) / 2;
            (l, r) = if xs[start].0 < xs[p].0 {
                (l, p)
            } else {
                (p + 1, r)
            };
        }
        xs[l..=start].rotate_right(1);
    }
    xs.into_iter().map(|(_, x)| x).collect()
}

/// Port of `rows_of` (`src/meshpipeline/engines/step_times.py:36`).
pub fn rows_of(text: String) -> Result<Vec<serde_json::Value>, String> {
    let mut out = Vec::new();
    for ln in splitlines(&text) {
        let row = match brief_rows_rs::port::loads(ln) {
            Ok(Some(row)) => row,
            // `except ValueError: continue` (the JSONDecodeError, and an int past the digits limit)
            Ok(None) => continue,
            Err(e) if e.starts_with("ValueError") => continue,
            Err(e) => return Err(e),
        };
        if items_of(&row).is_some_and(|items| items.iter().any(|(k, _)| is(k, "at"))) {
            out.push(row);
        }
    }
    Ok(out)
}

/// Port of `summary` (`src/meshpipeline/engines/step_times.py:49`).
pub fn summary(rows: serde_json::Value, end_at: f64) -> Result<Option<serde_json::Value>, String> {
    let _call = carry::call();
    let rows = carry::unlone(rows)?;
    match each(&rows).and_then(|rows| summed(&rows, end_at)) {
        Ok(got) => Ok(got.map(carry::relone)),
        Err(e) => Err(carry::out_err(e)),
    }
}

/// `for r in rows`: the items, or Python's TypeError for what cannot be iterated.
fn each(rows: &Value) -> R<Vec<Value>> {
    iterate(rows).ok_or_else(|| format!("TypeError: '{}' object is not iterable", py_type(rows)))
}

/// `for x in v or []`.
fn or_none(v: &Value) -> R<Vec<Value>> {
    if truthy(v) { each(v) } else { Ok(Vec::new()) }
}

/// `summary`'s body, over carried values.
fn summed(rows: &[Value], end_at: f64) -> R<Option<Value>> {
    let mut steps = Vec::new();
    for r in rows {
        if !is(&get(r, "key")?, "detail") {
            steps.push(r);
        }
    }
    if steps.is_empty() {
        return Ok(None);
    }
    let mut keyed = Vec::with_capacity(steps.len());
    for r in steps {
        keyed.push((number(&item(r, "at")?)?, r));
    }
    let steps = py_sorted(keyed);
    let mut secs: Vec<(String, f64)> = Vec::new();
    let mut phase = String::new();
    let mut passes: i64 = 0;
    for (i, r) in steps.iter().enumerate() {
        let key = py_str(&item(r, "key")?)?;
        let nxt = match steps.get(i + 1) {
            Some(next) => number(&item(next, "at")?)?,
            None => end_at,
        };
        if key == "pass" {
            passes += 1;
            phase.clear();
            continue;
        }
        if PHASES.contains(&key.as_str()) {
            phase.clone_from(&key);
        } else if matches!(key.as_str(), "delivering" | "measuring" | "planning") {
            phase.clear();
        }
        let name = if phase.is_empty() { &key } else { &phase }.clone();
        let took = at_least_zero(nxt - number(&item(r, "at")?)?);
        match secs.iter_mut().find(|(k, _)| *k == name) {
            Some(slot) => slot.1 += took,
            None => secs.push((name, 0.0 + took)),
        }
    }
    // a pass's own line takes no time of its own: its time is its steps'
    let total = at_least_zero(end_at - number(&item(steps[0], "at")?)?);
    let stages: Vec<Value> = secs
        .into_iter()
        .map(|(k, s)| {
            let name = named(&k).map_or_else(
                || display_names_rs::port::capitalize(&k.replace('_', " ")),
                str::to_owned,
            );
            json!({"key": k, "name": name, "seconds": float(round1(s))})
        })
        .collect();
    let mut out = Map::new();
    out.insert("rule".into(), json!(RULE));
    out.insert("total_s".into(), float(round1(total)));
    out.insert("passes".into(), json!(passes));
    out.insert("stages".into(), Value::Array(stages));
    let mut details = Vec::new();
    for r in rows {
        if is(&get(r, "key")?, "detail") {
            details.push(r);
        }
    }
    // next((r[key] for r in reversed(details) if <test of r.get(key)>), None)
    let last = |key: &str, test: fn(&Value) -> bool| -> R<Value> {
        for r in details.iter().rev() {
            if test(&get(r, key)?) {
                return item(r, key);
            }
        }
        Ok(Value::Null)
    };
    let fill = last("fill", truthy)?;
    if truthy(&fill) {
        out.insert("fill".into(), dict_value(py_dict(&Some(fill))?));
    }
    let improving = last("improving", |v| !v.is_null())?;
    if truthy(&improving) {
        out.insert("improving".into(), Value::Array(each(&improving)?));
    }
    Ok(Some(Value::Object(out)))
}

/// Port of `ended` (`src/meshpipeline/engines/step_times.py:87`).
pub fn ended(rows: serde_json::Value) -> Result<Option<serde_json::Value>, String> {
    let _call = carry::call();
    let rows = carry::unlone(rows)?;
    if !truthy(&rows) {
        return Ok(None);
    }
    let got = each(&rows).and_then(|rows| {
        // max([float(r.get("at") or 0) for r in rows] or [0]): the first, then each one greater than it
        let mut end: Option<f64> = None;
        for r in &rows {
            let at = get(r, "at")?;
            let at = if truthy(&at) { number(&at)? } else { 0.0 };
            end = Some(match end {
                Some(top) if at > top => at,
                Some(top) => top,
                None => at,
            });
        }
        summed(&rows, end.unwrap_or(0.0))
    });
    match got {
        Ok(got) => Ok(got.map(carry::relone)),
        Err(e) => Err(carry::out_err(e)),
    }
}

/// Port of `table_rows` (`src/meshpipeline/engines/step_times.py:93`).
pub fn table_rows(s: Option<serde_json::Value>) -> Result<Vec<Vec<String>>, String> {
    let _call = carry::call();
    let rows = rows_from(&carry::unlone(s.unwrap_or(Value::Null))?).map_err(carry::out_err)?;
    // (each text back as Python's own: a carried lone surrogate cannot cross as a Rust String)
    let back = |t: String| carry::relone(json!(t)).as_str().map(str::to_owned);
    let rows = rows
        .into_iter()
        .map(|row| row.into_iter().map(back).collect::<Option<Vec<_>>>());
    let refused =
        "ValueError: a text holding half of a surrogate pair is not returned by this port";
    rows.collect::<Option<_>>()
        .ok_or_else(|| refused.to_owned())
}

/// `table_rows`' body, over a carried value.
fn rows_from(s: &Value) -> R<Vec<Vec<String>>> {
    if !truthy(s) {
        return Ok(Vec::new());
    }
    let mut rows = Vec::new();
    let fill = get(s, "fill")?;
    let fill = if truthy(&fill) { fill } else { json!({}) };
    for r in &or_none(&get(s, "stages")?)? {
        let mut name = py_str(&item(r, "name")?)?;
        if is(&item(r, "key")?, "volume") {
            let algorithm = get(&fill, "algorithm")?;
            hashable(&algorithm)?;
            if let Some(words) = algorithm.as_str().and_then(fill_words) {
                let threads = get(&fill, "threads")?;
                let threads = if truthy(&threads) {
                    py_int(&threads)?
                } else {
                    1.into()
                };
                name += &format!(" ({})", words.replace("{threads}", &threads.to_string()));
            }
        }
        let mut said = Vec::new();
        for p in &or_none(&get(s, "improving")?)? {
            if equal(&get(p, "stage")?, &item(r, "key")?) {
                let changed = get(p, "changed")?;
                said.push(if truthy(&changed) {
                    py_str(&changed)?
                } else {
                    String::new()
                });
            }
        }
        if let Some(first) = said.first().filter(|t| !t.is_empty()) {
            name += &format!(": {first}");
        }
        rows.push(vec![name, duration(number(&item(r, "seconds")?)?)?]);
    }
    let total = get(s, "total_s")?;
    let total = if truthy(&total) { number(&total)? } else { 0.0 };
    rows.push(vec!["The whole run".to_owned(), duration(total)?]);
    Ok(rows)
}

/// `_duration`'s body: `x // 60` and `x % 60` as Python's `float_divmod` gives them for a time past a minute (an
/// infinity's quotient is NaN).
fn duration(seconds: f64) -> R<String> {
    if seconds < 60.0 {
        return Ok(format!("{seconds:.0} s"));
    }
    if !seconds.is_finite() {
        return Err("ValueError: cannot convert float NaN to integer".into());
    }
    let rest = seconds % 60.0;
    let div = (seconds - rest) / 60.0;
    let minutes = div.floor() + f64::from(u8::from(div - div.floor() > 0.5));
    // `int(round(x))`: the nearest whole number, a tie to the even one
    Ok(format!(
        "{minutes:.0} min {:0>2.0} s",
        rest.round_ties_even()
    ))
}

/// Port of `_duration` (`src/meshpipeline/engines/step_times.py:111`).
pub fn _duration(seconds: f64) -> Result<String, String> {
    duration(seconds)
}
