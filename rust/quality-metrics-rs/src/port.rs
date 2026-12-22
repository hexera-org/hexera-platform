//! The Rust port of `src/meshpipeline/render/quality_metrics.py`, the API's side: which per-element measures a build's
//! stored viewer payload can colour its mesh by (key, label, unit, which way is better, limit, range), one measure's
//! per-face values in the heatmap's own layout, and the payload without the further measures' block.

#![forbid(unsafe_code)]

use ground_plane_rs::port::type_name;
use serde_json::{Map, Value, json};
use spread_records_rs::port::MEASURES;
use turn_rs::port::dicts::{dict_value, items_of, py_dict};
use turn_rs::port::{capitalize, is_mapping, number, py_str};
use vocabulary_rs::port::truthy;

type R<T> = Result<T, String>;
type Pairs = Vec<(Value, Value)>;

/// `MORE`: the block beside `metrics` that holds the measures the viewer's payload does not carry.
const MORE: &str = "more_fields";
/// `_WS`: the size-type measures' metadata.
const WS: &str = "workspace_metrics";
/// `_ENDLESS_FROM`: a figure at or past this is an endless one: worst, but never a range's end.
const ENDLESS_FROM: f64 = 1.0e29;
/// `_SIZE_BETTER`: the direction of a size-type measure that has one.
const SIZE_BETTER: [(&str, &str); 2] = [("layers", "high"), ("cad_gap_mm", "low")];

// ------------------------------------------------------------------------------------- Python's values
fn pairs(v: &Value) -> Pairs {
    items_of(v).unwrap_or_default()
}

/// `_map`: a mapping, else `{}`.
fn map(v: &Value) -> Value {
    if is_mapping(v) { v.clone() } else { json!({}) }
}

/// `m.get(key)` of a mapping.
fn get(m: &Value, key: &str) -> Value {
    pairs(m)
        .into_iter()
        .find(|(k, _)| k == key)
        .map_or(Value::Null, |(_, v)| v)
}

fn holds(m: &Value, key: &Value) -> bool {
    pairs(m).iter().any(|(k, _)| k == key)
}

/// `_num`: a finite int or float as a float, else None.
fn num(v: &Value) -> Option<f64> {
    if !matches!(type_name(v), "int" | "float") {
        return None;
    }
    number(v).ok().filter(|f| f.is_finite())
}

/// `base64.b64decode(s)`: CPython's lenient `a2b_base64` (characters outside the alphabet skipped, a pad sequence
/// ends the data); None where it raises.
fn b64decode(s: &str) -> Option<Vec<u8>> {
    if !s.is_ascii() {
        return None;
    }
    let value = |c: u8| match c {
        b'A'..=b'Z' => Some(c - b'A'),
        b'a'..=b'z' => Some(c - b'a' + 26),
        b'0'..=b'9' => Some(c - b'0' + 52),
        b'+' => Some(62),
        b'/' => Some(63),
        _ => None,
    };
    let (mut out, mut quad, mut left, mut pads) = (Vec::new(), 0, 0u8, 0);
    for c in s.bytes() {
        if c == b'=' {
            if quad >= 2 {
                pads += 1;
                if quad + pads >= 4 {
                    return Some(out);
                }
            }
            continue;
        }
        let Some(v) = value(c) else { continue };
        pads = 0;
        match quad {
            0 => (quad, left) = (1, v),
            1 => {
                out.push((left << 2) | (v >> 4));
                (quad, left) = (2, v & 0x0f);
            }
            2 => {
                out.push((left << 4) | (v >> 2));
                (quad, left) = (3, v & 0x03);
            }
            _ => {
                out.push((left << 6) | v);
                (quad, left) = (0, 0);
            }
        }
    }
    (quad == 0).then_some(out)
}

/// `np.frombuffer(base64.b64decode(s), dtype="<f4")`, widened as `np.asarray(a, dtype=np.float64)` reads it.
fn unb64(s: &str) -> Option<Vec<f64>> {
    let bytes = b64decode(s)?;
    if bytes.len() % 4 != 0 {
        return None;
    }
    Some(
        bytes
            .chunks(4)
            .map(|c| f64::from(f32::from_le_bytes([c[0], c[1], c[2], c[3]])))
            .collect(),
    )
}

// ------------------------------------------------------------------------------------- the payload whole
/// Port of `strip_more`: `quality_fields` without the MORE block.
pub fn strip_more(quality_fields: Option<Value>) -> Result<Value, String> {
    let qf = quality_fields.unwrap_or_default();
    if !is_mapping(&qf) || !holds(&qf, &json!(MORE)) {
        return Ok(qf);
    }
    Ok(dict_value(
        pairs(&qf).into_iter().filter(|(k, _)| k != MORE).collect(),
    ))
}

/// Port of `surface_without_more`: a surface payload as the browser loads it whole.
pub fn surface_without_more(surface: Value) -> Result<Value, String> {
    let mut out = if truthy(&surface) {
        py_dict(&Some(surface))?
    } else {
        Vec::new()
    };
    let key = json!("quality_fields");
    if let Some(slot) = out.iter_mut().find(|(k, _)| *k == key)
        && is_mapping(&slot.1)
    {
        slot.1 = strip_more(Some(slot.1.clone()))?;
    }
    Ok(dict_value(out))
}

// ------------------------------------------------------------------------------------- in the API
/// One measure's record and the patches its arrays are in.
struct Source {
    key: String,
    md: Value,
    rows: Value,
}

/// `_sources`: (key, record, the patches its arrays are in), in the order the list reads; a key once.
fn sources(qf: &Value) -> R<Vec<Source>> {
    let patches = map(&get(qf, "patches"));
    let more = map(&get(qf, MORE));
    let mut out = Vec::new();
    let mut seen: Vec<Value> = Vec::new();
    for (metrics, rows) in [
        (get(qf, "metrics"), &patches),
        (get(qf, WS), &patches),
        (get(&more, "metrics"), &map(&get(&more, "patches"))),
    ] {
        if !is_mapping(&metrics) {
            continue;
        }
        for (key, md) in pairs(&metrics) {
            if seen.contains(&key) || !is_mapping(&md) {
                continue;
            }
            seen.push(key.clone());
            out.push(Source {
                key: py_str(&key)?,
                md,
                rows: rows.clone(),
            });
        }
    }
    Ok(out)
}

/// `_arrays`: {patch: its per-face values} for `key`, only rows whose array length is the row's count.
fn arrays(rows: &Value, key: &str) -> R<Vec<(String, Vec<f64>)>> {
    let mut got: Vec<(String, Vec<f64>)> = Vec::new();
    let field = format!("{key}_b64");
    for (name, row) in pairs(rows) {
        if !is_mapping(&row) {
            continue;
        }
        let Some(b) = get(&row, &field)
            .as_str()
            .filter(|b| !b.is_empty())
            .map(str::to_owned)
        else {
            continue;
        };
        let Some(a) = unb64(&b) else { continue };
        let n = get(&row, "count");
        if type_name(&n) == "int" && number(&n).ok() != Some(a.len() as f64) {
            continue;
        }
        let name = py_str(&name)?;
        match got.iter_mut().find(|(k, _)| *k == name) {
            Some(slot) => slot.1 = a,
            None => got.push((name, a)),
        }
    }
    Ok(got)
}

/// `_better`.
fn better(key: &str, md: &Value) -> Value {
    if get(md, "low") == json!(true) {
        return json!("high");
    }
    if num(&get(md, "limit")).is_some() {
        return json!("low");
    }
    let sized = SIZE_BETTER.iter().find(|(k, _)| *k == key).map(|(_, b)| *b);
    if get(md, "family") == "size" || sized.is_some() {
        return sized.map_or(Value::Null, |b| json!(b));
    }
    Value::Null
}

/// `_past`: which side of the limit an element fails on.
fn past(better: &Value, limit: Option<f64>) -> Value {
    if limit.is_none() || better.is_null() {
        return Value::Null;
    }
    json!(if *better == "high" { "below" } else { "above" })
}

/// `_range`: the measure's least and greatest finite values, as numpy's minimum and maximum keep them.
fn range(md: &Value, arrays: &[(String, Vec<f64>)]) -> Value {
    let (mut lo, mut hi) = (f64::INFINITY, f64::NEG_INFINITY);
    for (_, a) in arrays {
        let v: Vec<f64> = a
            .iter()
            .copied()
            .filter(|x| x.is_finite() && x.abs() < ENDLESS_FROM)
            .collect();
        if let Some(first) = v.first() {
            let (mut mn, mut mx) = (*first, *first);
            for x in &v[1..] {
                mn = if mn < *x { mn } else { *x };
                mx = if mx > *x { mx } else { *x };
            }
            lo = if mn < lo { mn } else { lo };
            hi = if mx > hi { mx } else { hi };
        }
    }
    for k in ["min", "max"] {
        if let Some(x) = num(&get(md, k)).filter(|x| x.abs() < ENDLESS_FROM) {
            lo = if x < lo { x } else { lo };
            hi = if x > hi { x } else { hi };
        }
    }
    if !(lo.is_finite() && hi.is_finite()) {
        return Value::Null;
    }
    json!({"min": lo, "max": hi})
}

/// `str.strip()`.
fn strip(s: &str) -> &str {
    s.trim_matches(|c: char| c.is_whitespace() || ('\u{1C}'..='\u{1F}').contains(&c))
}

/// `_label`: the measure's words.
fn label(key: &str, md: &Value, noun: &str) -> R<String> {
    let words = |k: &str| {
        MEASURES
            .iter()
            .find(|(m, ..)| *m == k)
            .map(|(_, w, _)| (*w).to_owned())
    };
    if key == "scaled_jacobian" && noun == "element" {
        return Ok(words("scaled_jacobian").unwrap_or_default());
    }
    let raw_v = get(md, "label");
    let raw = if truthy(&raw_v) {
        py_str(&raw_v)?
    } else {
        String::new()
    };
    let raw = strip(&raw);
    if let Some(first) = raw.chars().next() {
        return Ok(first.to_uppercase().chain(raw.chars().skip(1)).collect());
    }
    Ok(words(key).unwrap_or_else(|| capitalize(&key.replace('_', " "))))
}

/// `_entry`: one measure's list entry.
fn entry(
    key: &str,
    md: &Value,
    arrays: &[(String, Vec<f64>)],
    qf: &Value,
) -> R<Map<String, Value>> {
    let noun_v = get(qf, "noun");
    let noun = if truthy(&noun_v) {
        py_str(&noun_v)?
    } else {
        "face".into()
    };
    let limit = num(&get(md, "limit"));
    let n_over = get(md, "n_over");
    let family = Some(get(md, "family")).filter(truthy).unwrap_or_else(|| {
        json!(if holds(&map(&get(qf, WS)), &json!(key)) {
            "size"
        } else {
            "shape"
        })
    });
    let counts = get(&map(&get(qf, "spreads")), key);
    let mut with_family = pairs(md);
    match with_family.iter_mut().find(|(k, _)| k == "family") {
        Some(slot) => slot.1 = family.clone(),
        None => with_family.push((json!("family"), family.clone())),
    }
    let better = better(key, &dict_value(with_family));
    let unit_v = get(md, "unit");
    let from = get(md, "from");
    let mut out = Map::new();
    out.insert("key".into(), json!(key));
    out.insert("label".into(), json!(label(key, md, &noun)?));
    out.insert(
        "unit".into(),
        json!(if truthy(&unit_v) {
            py_str(&unit_v)?
        } else {
            String::new()
        }),
    );
    out.insert("better".into(), better.clone());
    out.insert("limit".into(), limit.map_or(Value::Null, |l| json!(l)));
    out.insert("past".into(), past(&better, limit));
    for k in ["best", "floor", "boundary_limit"] {
        out.insert(k.into(), num(&get(md, k)).map_or(Value::Null, |x| json!(x)));
    }
    out.insert("range".into(), range(md, arrays));
    out.insert("family".into(), family);
    out.insert("noun".into(), json!(noun));
    out.insert(
        "n_over".into(),
        if type_name(&n_over) == "int" {
            n_over
        } else {
            Value::Null
        },
    );
    out.insert(
        "from".into(),
        if from.is_string() { from } else { Value::Null },
    );
    let histogram =
        is_mapping(&get(md, "spread")) || is_mapping(&counts) || is_mapping(&get(md, "counts"));
    out.insert("histogram".into(), json!(histogram));
    Ok(out)
}

/// `(surface or {}).get("quality_fields")` when it is a mapping.
fn fields_of(surface: &Value) -> Option<Value> {
    if !is_mapping(surface) {
        return None;
    }
    Some(get(surface, "quality_fields")).filter(is_mapping)
}

/// Port of `available`: every measure the build's stored payload can colour its mesh by.
pub fn available(surface: Option<Value>) -> Result<Vec<Value>, String> {
    let Some(qf) = fields_of(&surface.unwrap_or_default()) else {
        return Ok(Vec::new());
    };
    let mut out = Vec::new();
    for s in sources(&qf)? {
        let got = arrays(&s.rows, &s.key)?;
        if !got.is_empty() {
            out.push(Value::Object(entry(&s.key, &s.md, &got, &qf)?));
        }
    }
    Ok(out)
}

/// Port of `field`: one measure for the heatmap, with its patches, hot spots, spread and counts.
pub fn field(surface: Option<Value>, key: String) -> Result<Option<Value>, String> {
    let Some(qf) = fields_of(&surface.unwrap_or_default()) else {
        return Ok(None);
    };
    for s in sources(&qf)? {
        if s.key != key {
            continue;
        }
        let got = arrays(&s.rows, &key)?;
        if got.is_empty() {
            return Ok(None);
        }
        let spreads = map(&get(&qf, "spreads"));
        let counts = if is_mapping(&get(&spreads, &key)) {
            get(&spreads, &key)
        } else {
            get(&s.md, "counts")
        };
        let mut out = entry(&key, &s.md, &got, &qf)?;
        let field_key = format!("{key}_b64");
        let mut patches = Map::new();
        for (name, a) in &got {
            let row = get(&s.rows, name);
            if !holds(&s.rows, &json!(name)) {
                return Err(format!("KeyError: '{name}'"));
            }
            patches.insert(
                name.clone(),
                json!({field_key.clone(): get(&row, &field_key), "count": a.len()}),
            );
        }
        out.insert("patches".into(), Value::Object(patches));
        let mut hot = Vec::new();
        for h in turn_rs::port::items(&get(&qf, "hotspots"))? {
            if is_mapping(&h) && get(&h, "metric") == key.as_str() {
                hot.push(h);
            }
        }
        out.insert("hotspots".into(), json!(hot));
        let spread = get(&s.md, "spread");
        out.insert(
            "spread".into(),
            if is_mapping(&spread) {
                spread
            } else {
                Value::Null
            },
        );
        out.insert(
            "counts".into(),
            if is_mapping(&counts) {
                counts
            } else {
                Value::Null
            },
        );
        return Ok(Some(Value::Object(out)));
    }
    Ok(None)
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn base64_reads_as_cpython_reads_it() {
        assert_eq!(b64decode("AACAPw=="), Some(vec![0, 0, 128, 63]));
        assert_eq!(b64decode("AA CA\nPw=="), Some(vec![0, 0, 128, 63]));
        assert_eq!(b64decode("AACAP"), None);
        assert_eq!(b64decode("AA=x"), None);
        assert_eq!(unb64("AACAPw=="), Some(vec![1.0]));
        assert_eq!(unb64("AAA="), None);
    }
}
