//! The Rust port of `src/meshpipeline/agents/intake/spec_fills.py`: the model's reading of a spec filled and held to what
//! can be meshed - the asks among the user's words, a body's treatment or a whole-model setting the words state that the
//! model left out, and a whole-mesh size no machine can mesh said as its one not-possible row.

#![forbid(unsafe_code)]

use display_names_rs::port::lower;
use ground_plane_rs::port::{iterate, type_name};
use measured_setup_rs::port::g;
use said_kind_rs::port::{asks, clause_kind};
use serde_json::{Value, json};
use spec_edits_rs::port::fold;
use spec_fields_rs::port::{brief_rows, read_options};
use spec_file_rs::port::treatments;
use spec_rules_rs::port::{asks_of, rules_read};
use turn_rs::port::dicts::{dict_value, hashable, items_of, py_dict};
use turn_rs::port::{at, equal, is_mapping, items, number, py_str, text_at};
use vocabulary_rs::port::truthy;

type R<T> = Result<T, String>;
type Pairs = Vec<(Value, Value)>;

/// The types `dict()` iterates.
const ITERABLE: [&str; 6] = ["dict", "list", "tuple", "str", "set", "bytes"];
/// Where `not_meshable` fails, its `except` says "": what failed is not told.
const UNJUDGED: &str = "not judged";

const MISSED_POINT_SEP: &str = ": ";
const BEYOND: f64 = 100.0;
const TETS_PER_CUBE: f64 = 8.5;
/// `contracts/spec_fields.MAX_TEXT`: the longest quote a row keeps.
const MAX_TEXT: usize = 400;
/// `contracts/spec_edits.FOLDED`: what folding the brief sets of a spec.
const FOLDED: [&str; 8] = [
    "analysis",
    "bodies",
    "faces",
    "shell_elements",
    "connections",
    "constraints",
    "loads",
    "options",
];
/// `contracts/spec_card.TREATMENT_WORDS`: a treatment as the panel says it.
const TREATMENT_WORDS: [(&str, &str); 4] = [
    ("shell", "Shell"),
    ("solid", "Solid"),
    ("solid_hex", "Solid (hex)"),
    ("leave_out", "Left out"),
];
/// `engines/fea_driver.element_limit({})`: what the largest machine allowed holds - `contracts/mesh_machine`'s ceiling
/// (m1-ultramem-40, 961 GiB, of which USABLE_SHARE 0.9 is the run's) through `memory_elements`'s measured model
/// (MEMORY_BASE_MB 450, BYTES_PER_ELEMENT 5100, MEMORY_MARGIN 1.25).
fn largest_limit() -> i64 {
    let gib: f64 = 0.9 * 961.0;
    let room_mb = gib * 1024.0 / 1.25 - 450.0;
    (room_mb * 1024.0 * 1024.0 / 5100.0).trunc().max(0.0) as i64
}

// ------------------------------------------------------------------------------------- Python's values
/// `_norm`: lower case, every run of other characters one space.
fn norm(text: &str) -> String {
    let mut out = String::new();
    for c in lower(text).chars() {
        if c.is_ascii_lowercase() || c.is_ascii_digit() {
            out.push(c);
        } else if !out.ends_with(' ') {
            out.push(' ');
        }
    }
    out.trim_matches(' ').to_owned()
}

/// `dict(v)`.
fn dict(v: &Value) -> R<Pairs> {
    let kind = type_name(v);
    if !truthy(v) && !ITERABLE.contains(&kind) {
        return Err(format!("TypeError: '{kind}' object is not iterable"));
    }
    py_dict(&Some(v.clone()))
}

fn get(d: &Pairs, key: &str) -> Value {
    d.iter()
        .find(|(k, _)| k == key)
        .map_or(Value::Null, |(_, v)| v.clone())
}

fn put(d: &mut Pairs, key: &str, v: Value) {
    match d.iter_mut().find(|(k, _)| k == key) {
        Some(slot) => slot.1 = v,
        None => d.push((json!(key), v)),
    }
}

/// `v or {}`.
fn or_empty(v: Value) -> Value {
    if truthy(&v) { v } else { json!({}) }
}

/// The first `n` characters.
fn head(s: &str, n: usize) -> String {
    s.chars().take(n).collect()
}

/// `x in container`, for the containers a spec's options may be.
fn contains(container: &Value, x: &str) -> R<bool> {
    match type_name(container) {
        "dict" => Ok(items_of(container)
            .unwrap_or_default()
            .iter()
            .any(|(k, _)| k == x)),
        "str" => Ok(container.as_str().is_some_and(|s| s.contains(x))),
        "list" | "tuple" | "set" => Ok(iterate(container)?.iter().any(|v| v == x)),
        kind => Err(format!(
            "TypeError: argument of type '{kind}' is not iterable"
        )),
    }
}

// ------------------------------------------------------------------------------------- NOTE-53: the asks
fn is_document(w: &Value) -> R<bool> {
    Ok(text_at(w, "source")?.starts_with("document"))
}

/// Port of `asks_only`: the words the readers may set anything from.
pub fn asks_only(words: Value) -> Result<Vec<Value>, String> {
    let mut out = Vec::new();
    for w in iterate(&words)? {
        if !asks(w.clone())? {
            continue;
        }
        let text = text_at(&w, "text")?;
        let parts = asks_of(text)?;
        let mut keep = Vec::new();
        for p in &parts {
            if clause_kind(json!(p))? == "ask" {
                keep.push(p.clone());
            }
        }
        let mut d = dict(&w)?;
        if parts.len() > 1 && !keep.is_empty() && keep.len() < parts.len() && !is_document(&w)? {
            put(&mut d, "text", json!(keep.join(" ")));
        }
        out.push(dict_value(d));
    }
    Ok(out)
}

// ------------------------------------------------------------------------------------- NOTE-49: meshable sizes
/// A value Python's arithmetic takes: an int exactly, else a float.
enum Num {
    Int(i128),
    Float(f64),
}

fn num(v: &Value) -> R<Num> {
    match (type_name(v), v.as_i64()) {
        ("bool", _) => Ok(Num::Int(i128::from(v.as_bool().unwrap_or(false)))),
        ("int", Some(i)) => Ok(Num::Int(i128::from(i))),
        ("int" | "float", _) => Ok(Num::Float(number(v)?)),
        _ => Err(UNJUDGED.into()),
    }
}

/// `seq[i]` of a box corner.
fn nth(v: &Value, i: usize) -> R<Value> {
    let row = matches!(type_name(v), "list" | "tuple")
        .then(|| iterate(v))
        .transpose()?;
    row.and_then(|r| r.get(i).cloned())
        .ok_or_else(|| UNJUDGED.into())
}

/// `(hi[0] - lo[0]) * (hi[1] - lo[1]) * (hi[2] - lo[2])`, as a float added to one.
fn box_volume(lo: &Value, hi: &Value) -> R<f64> {
    let mut ints = Some(1i128);
    let mut floats = 1.0;
    for i in 0..3 {
        let d = match (num(&nth(hi, i)?)?, num(&nth(lo, i)?)?) {
            (Num::Int(a), Num::Int(b)) => Num::Int(a - b),
            (a, b) => {
                let f = |n: Num| match n {
                    Num::Int(x) => x as f64,
                    Num::Float(x) => x,
                };
                Num::Float(f(a) - f(b))
            }
        };
        match d {
            Num::Int(x) => {
                ints = ints.and_then(|p| p.checked_mul(x));
                floats *= x as f64;
            }
            Num::Float(x) => {
                ints = None;
                floats *= x;
            }
        }
    }
    Ok(ints.map_or(floats, |p| p as f64))
}

/// `_count_words`.
fn count_words(n: f64) -> String {
    let grouped = |x: f64| {
        let digits: Vec<char> = format!("{x:.0}").chars().collect();
        let groups: Vec<String> = digits
            .rchunks(3)
            .rev()
            .map(|c| c.iter().collect())
            .collect();
        if x.is_nan() {
            "nan".to_owned()
        } else {
            groups.join(",")
        }
    };
    if n >= 1e12 {
        if n.is_infinite() {
            return "inf".to_owned();
        }
        let e = format!("{n:.1e}");
        let (m, exp) = e.split_once('e').unwrap_or((&e, "0"));
        return format!("{m} x 10^{exp:0>2}");
    }
    if n >= 1e9 {
        return format!("{} billion", grouped(n / 1e9));
    }
    format!("{} million", grouped(n / 1e6))
}

/// `not_meshable`'s body: an error is where the original's `except` says "".
fn reason(size: R<f64>, facts: &Value, limit: Option<i64>) -> R<String> {
    let mut vol = 0.0;
    for b in items(&at(facts, "bodies")?)? {
        let corners = Some(at(&b, "box_mm")?)
            .filter(truthy)
            .unwrap_or_else(|| json!([null, null]));
        let lo = nth(&corners, 0)?;
        let hi = nth(&corners, 1)?;
        if truthy(&lo) && truthy(&hi) {
            let v = box_volume(&lo, &hi)?;
            vol += if v > 0.0 { v } else { 0.0 };
        }
    }
    let h = size?;
    if vol <= 0.0 || h <= 0.0 {
        return Ok(String::new());
    }
    let limit = limit.unwrap_or_else(largest_limit);
    let cube = h.powf(3.0);
    if (cube.is_infinite() && h.is_finite()) || cube == 0.0 {
        return Err(UNJUDGED.into());
    }
    let n = TETS_PER_CUBE * vol / cube;
    if n <= BEYOND * limit as f64 {
        return Ok(String::new());
    }
    if limit <= 0 {
        return Err(UNJUDGED.into());
    }
    let finest = (TETS_PER_CUBE * vol / limit as f64).powf(1.0 / 3.0);
    let finest: f64 = g(finest * 1.05, 2).parse().map_err(|_| UNJUDGED)?;
    Ok(format!(
        "not possible: about {} elements; the finest this part allows is {} mm",
        count_words(n),
        g(finest, 6)
    ))
}

/// Port of `not_meshable`: "" when a whole-mesh size can be meshed somewhere, else the one plain reason.
pub fn not_meshable(size_mm: f64, facts: Value, limit: Option<i64>) -> Result<String, String> {
    Ok(reason(Ok(size_mm), &facts, limit).unwrap_or_default())
}

/// `_num_eq`.
fn num_eq(a: &Value, b: &Value) -> bool {
    match (number(a), number(b)) {
        (Ok(x), Ok(y)) => (x - y).abs() <= 1e-9 * 1f64.max(y.abs()),
        _ => false,
    }
}

/// `[str(b.get("id")) for b in facts.get("bodies") or [] if b.get("id")] or None`.
fn body_ids(facts: &Value) -> R<Option<Vec<String>>> {
    let mut ids = Vec::new();
    for b in items(&at(facts, "bodies")?)? {
        let id = at(&b, "id")?;
        if truthy(&id) {
            ids.push(py_str(&id)?);
        }
    }
    Ok(Some(ids).filter(|i| !i.is_empty()))
}

/// Port of `with_meshable_sizes`: a whole-mesh size no machine can mesh turned into its one not-possible row.
pub fn with_meshable_sizes(spec: Value, facts: Value, limit: Option<i64>) -> Result<Value, String> {
    let options = or_empty(at(&spec, "options")?);
    let size = at(&options, "global_size_mm")?;
    let why = if size.is_null() {
        String::new()
    } else {
        reason(number(&size), &facts, limit).unwrap_or_default()
    };
    if why.is_empty() {
        return Ok(spec);
    }
    let mut out = dict(&spec)?;
    let mut rows = Vec::new();
    for r in items(&at(&spec, "brief")?)? {
        if is_mapping(&r) {
            rows.push(dict(&r)?);
        }
    }
    let mut gone = Vec::new();
    for r in &mut rows {
        let mut hit = false;
        for s in items(&get(r, "set"))? {
            if at(&s, "path")? == "options.global_size_mm" && num_eq(&at(&s, "value")?, &size) {
                hit = true;
                break;
            }
        }
        if hit {
            put(r, "status", json!("not_possible"));
            put(r, "why", json!(why));
            put(r, "set", json!([]));
            gone.push(norm(&vocabulary_rs::port::str_or_empty(&get(r, "quote"))?));
        }
    }
    let mut opts: Pairs = dict(&options)?
        .into_iter()
        .filter(|(k, _)| k != "global_size_mm")
        .collect();
    if !rows.is_empty() {
        let brief = json!(rows.iter().cloned().map(dict_value).collect::<Vec<_>>());
        let kept = or_empty(at(
            &fold(json!(brief_rows(brief.clone())?), body_ids(&facts)?)?,
            "options",
        )?);
        let whole = at(&kept, "global_size_mm")?;
        if !whole.is_null() {
            put(&mut opts, "global_size_mm", whole);
        }
        put(&mut out, "brief", json!(brief_rows(brief)?));
    }
    put(&mut out, "options", dict_value(opts));
    let words = format!("elements about {} mm", g(number(&size)?, 6));
    let mut said = Vec::new();
    for s in items(&at(&spec, "said")?)? {
        let mut s = dict(&s)?;
        let text = norm(&vocabulary_rs::port::str_or_empty(&get(&s, "text"))?);
        let applied = vocabulary_rs::port::str_or_empty(&get(&s, "applied_as"))?;
        if gone.contains(&text) || (rows.is_empty() && applied.contains(&words)) {
            put(&mut s, "status", json!("not_possible"));
            put(&mut s, "why", json!(why));
            put(&mut s, "applied_as", json!(""));
        }
        said.push(dict_value(s));
    }
    put(&mut out, "said", json!(said));
    Ok(dict_value(out))
}

// ------------------------------------------------------------------------------------- NOTE-spec15 / NOTE-46
/// `_same_quote`.
fn same_quote(a: &Value, b: &str) -> R<bool> {
    let (x, y) = (norm(&vocabulary_rs::port::str_or_empty(a)?), norm(b));
    Ok(!x.is_empty() && !y.is_empty() && (y.contains(&x) || x.contains(&y)))
}

fn upper_first(told: &str) -> String {
    let mut chars = told.chars();
    chars
        .next()
        .map_or_else(String::new, |c| c.to_uppercase().chain(chars).collect())
}

/// `(r.get("about") or {}).get(key)`.
fn about(r: &Pairs, key: &str) -> R<Value> {
    at(&or_empty(get(r, "about")), key)
}

/// Port of `with_missed_treatments`: the model's reading with every body treatment and whole-model setting the fixed
/// rules read from the user's own words, and the model left unset, added as a row of its own. Never raises.
pub fn with_missed_treatments(spec: Value, words: Value, facts: Value) -> Result<Value, String> {
    Ok(missed(&spec, words, &facts).unwrap_or(spec))
}

fn missed(spec: &Value, words: Value, facts: &Value) -> R<Value> {
    let have = treatments(Some(spec.clone()))?;
    let have: Vec<Value> = items_of(&have)
        .unwrap_or_default()
        .into_iter()
        .map(|(k, _)| k)
        .collect();
    let mut rows = Vec::new();
    for r in items(&at(spec, "brief")?)? {
        if is_mapping(&r) {
            rows.push(dict(&r)?);
        }
    }
    let words = iterate(&words)?;
    let mut asked = Vec::new();
    for w in &words {
        if !text_at(w, "source")?.starts_with("document") {
            asked.push(w.clone());
        }
    }
    let texts = asks_only(json!(if asked.is_empty() { words } else { asked }))?;
    let (mut added, mut upgraded): (Vec<Value>, Vec<Value>) = (Vec::new(), Vec::new());
    for w in &texts {
        let text = text_at(w, "text")?;
        for ask in asks_of(text.clone())? {
            let faces = Some(at(w, "faces")?)
                .filter(truthy)
                .unwrap_or_else(|| json!([]));
            let one = rules_read(json!([{"text": ask, "faces": faces}]), facts.clone())?;
            let quote = head(if text.contains(&ask) { &ask } else { &text }, MAX_TEXT);
            for (pid, t) in items_of(&treatments(Some(one.clone()))?).unwrap_or_default() {
                let taken = added.iter().any(|r| {
                    r["about"]["ids"]
                        .as_array()
                        .is_some_and(|ids| ids.contains(&pid))
                });
                if have.contains(&pid) || taken {
                    continue;
                }
                let pid = py_str(&pid)?;
                let t = py_str(&t)?;
                let named = one["bodies"]
                    .get(&pid)
                    .and_then(|b| b.get("name"))
                    .cloned()
                    .unwrap_or_default();
                let name = if truthy(&named) {
                    py_str(&named)?
                } else {
                    pid.clone()
                };
                let what = TREATMENT_WORDS
                    .iter()
                    .find(|(k, _)| *k == t)
                    .map_or(t.as_str(), |(_, w)| w);
                added.push(json!({
                    "id": format!("B{}", rows.len() + added.len() + 1),
                    "about": {"kind": "part", "ids": [pid], "name": name},
                    "point": format!("{name}{MISSED_POINT_SEP}{what}"), "weight": "stated", "quote": quote, "source": "",
                    "status": "applied", "why": "", "set": [{"path": format!("bodies.{pid}.treatment"), "value": t}],
                }));
            }
            let opts = or_empty(at(spec, "options")?);
            for told in read_options(ask.clone())? {
                let [key, value, told] = <[Value; 3]>::try_from(iterate(&told)?)
                    .map_err(|_| "ValueError: not enough values to unpack".to_owned())?;
                let (key, told) = (py_str(&key)?, py_str(&told)?);
                let path = format!("options.{key}");
                let set_here = added.iter().any(|r| {
                    r["set"]
                        .as_array()
                        .into_iter()
                        .flatten()
                        .any(|s| s["path"] == *path)
                });
                if contains(&opts, &key)? || set_here {
                    continue;
                }
                let mut placed = false;
                for r in &rows {
                    if truthy(&about(r, "ids")?) && same_quote(&get(r, "quote"), &ask)? {
                        placed = true;
                        break;
                    }
                }
                if placed {
                    continue;
                }
                let mut told_row = None;
                for (i, r) in rows.iter().enumerate() {
                    if same_quote(&get(r, "quote"), &ask)?
                        && !truthy(&get(r, "set"))
                        && matches!(about(r, "kind")?.as_str(), Some("model" | "general"))
                    {
                        told_row = Some(i);
                        break;
                    }
                }
                if let Some(i) = told_row {
                    let r = &mut rows[i];
                    put(r, "status", json!("applied"));
                    put(r, "why", json!(""));
                    put(r, "set", json!([{"path": path, "value": value}]));
                    if !r.iter().any(|(k, _)| k == "id") {
                        return Err("KeyError: 'id'".into());
                    }
                    upgraded.push(get(r, "id"));
                    continue;
                }
                added.push(json!({
                    "id": format!("B{}", rows.len() + added.len() + 1),
                    "about": {"kind": "model", "ids": [], "name": ""},
                    "point": upper_first(&told), "weight": "stated", "quote": quote, "source": text_at(w, "source")?,
                    "status": "applied", "why": "", "set": [{"path": path, "value": value}],
                }));
            }
        }
    }
    if added.is_empty() && upgraded.is_empty() {
        return Ok(spec.clone());
    }
    let all: Vec<Value> = rows
        .into_iter()
        .map(dict_value)
        .chain(added.iter().cloned())
        .collect();
    let rows = brief_rows(json!(all))?;
    let mut out = dict(spec)?;
    for (k, v) in items_of(&fold(json!(rows), body_ids(facts)?)?).unwrap_or_default() {
        if let Some(k) = k.as_str().filter(|k| FOLDED.contains(k)) {
            put(&mut out, k, v);
        }
    }
    let spec_bodies = or_empty(at(spec, "bodies")?);
    let folded = get(&out, "bodies");
    for held in [&spec_bodies, &folded] {
        if !is_mapping(held) {
            return Err(format!(
                "AttributeError: '{}' object has no attribute 'items'",
                type_name(held)
            ));
        }
    }
    let mut bodies = Vec::new();
    for (k, v) in dict(&spec_bodies)? {
        bodies.push((k, dict_value(dict(&v)?)));
    }
    for (k, v) in dict(&folded)? {
        let base = items_of(&spec_bodies)
            .unwrap_or_default()
            .into_iter()
            .find(|(x, _)| equal(x, &k));
        let mut merged = match base {
            Some((_, b)) if !is_mapping(&b) => {
                return Err(format!(
                    "TypeError: '{}' object is not a mapping",
                    type_name(&b)
                ));
            }
            Some((_, b)) => dict(&b)?,
            None => Vec::new(),
        };
        if !is_mapping(&v) {
            return Err(format!(
                "TypeError: '{}' object is not a mapping",
                type_name(&v)
            ));
        }
        for (x, y) in dict(&v)? {
            match merged.iter_mut().find(|(m, _)| equal(m, &x)) {
                Some(slot) => slot.1 = y,
                None => merged.push((x, y)),
            }
        }
        match bodies.iter_mut().find(|(m, _)| equal(m, &k)) {
            Some(slot) => slot.1 = dict_value(merged),
            None => bodies.push((k, dict_value(merged))),
        }
    }
    put(&mut out, "bodies", dict_value(bodies));
    put(&mut out, "brief", json!(rows));
    for u in &upgraded {
        hashable(u)?;
    }
    let mut now: Vec<Value> = added.iter().map(|a| a["id"].clone()).collect();
    now.extend(upgraded.iter().cloned());
    let mut quotes = Vec::new();
    for r in &rows {
        if upgraded.iter().any(|u| equal(u, &r["id"])) {
            quotes.push(norm(&py_str(&r["quote"])?));
        }
    }
    let mut said = Vec::new();
    for s in items(&at(spec, "said")?)? {
        if !quotes.contains(&norm(&text_at(&s, "text")?)) {
            said.push(s);
        }
    }
    for r in &rows {
        if now.iter().any(|n| equal(n, &r["id"])) {
            said.push(json!({"text": r["quote"], "applied_as": r["point"], "status": "applied", "why": ""}));
        }
    }
    put(&mut out, "said", json!(said));
    Ok(dict_value(out))
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn a_size_past_the_largest_machine_is_one_plain_row() {
        let facts = json!({"bodies": [{"id": "Part_1", "box_mm": [[0, 0, 0], [100, 100, 100]]}]});
        assert_eq!(not_meshable(5.0, facts.clone(), None), Ok(String::new()));
        let said = not_meshable(0.001, facts.clone(), Some(1_000_000)).unwrap();
        assert!(
            said.starts_with("not possible: about 8.5 x 10^15 elements"),
            "{said}"
        );
        assert_eq!(not_meshable(0.0, facts, None), Ok(String::new()));
        assert_eq!(count_words(2.5e9), "2 billion");
        assert_eq!(count_words(1_234_567_890_123.0), "1.2 x 10^12");
        assert_eq!(norm(" Shell, the  BASE plate! "), "shell the base plate");
    }
}
