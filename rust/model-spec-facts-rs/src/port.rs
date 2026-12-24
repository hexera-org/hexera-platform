//! The Rust port of `src/meshpipeline/application/model_spec_facts.py`: the model's facts for the reading when the
//! check has measured the parts - each body's id, CAD name, size, box and thin axis, its hole groups (count, diameter,
//! centres, a bolt circle), which bodies sit side by side, and which way is up. Python's values through turn-rs; the
//! parts model's buffers through b64-buffers-rs; numpy's box, ring and spread through array-stats-rs; CPython's `sum`
//! and `sorted` through py-floats-rs, `math.dist` through float-dist-rs (each gated against CPython 3.12 and numpy 1.26
//! themselves).

#![forbid(unsafe_code)]

use std::collections::HashMap;
use std::sync::LazyLock;

use array_stats_rs::port as stats;
use b64_buffers_rs::port::{float_value as fv, rows};
use num_bigint::BigInt;
use serde_json::{Value, json};
use turn_rs::port::carry::{call, out_err, relone, unlone};
use turn_rs::port::dicts::{dict_value, items_of, marker, py_type};
use turn_rs::port::{at, equal, int, items, number, py_int, py_str, text_at};
use unicode_general_category::{GeneralCategory, get_general_category};
use vocabulary_rs::port::truthy;

type R<T> = Result<T, String>;
type Dict = Vec<(Value, Value)>;
type Corners = [Vec<f64>; 2];
type Boxes = HashMap<String, Corners>;

/// `_DIAM`: `(\d+(?:\.\d+)?)\s*mm across` as Python's str pattern reads it (`\d`: Unicode 15.0's decimal digits;
/// `\s`: U+001C..U+001F too).
static DIAM: LazyLock<regex::Regex> = LazyLock::new(|| {
    let nd: String = (0..=0x10_ffff_u32)
        .filter_map(char::from_u32)
        .filter(|c| get_general_category(*c) == GeneralCategory::DecimalNumber)
        .map(|c| format!("\\x{{{:x}}}", c as u32))
        .collect();
    regex::Regex::new(&format!(r"([{nd}]+(?:\.[{nd}]+)?)[\s\x1c-\x1f]*mm across"))
        .expect("a fixed pattern")
});

/// `v or {}`.
fn or_empty(v: &Value) -> Value {
    if truthy(v) { v.clone() } else { json!({}) }
}

/// `round(x, n)` of a float: the correctly rounded decimal read back.
fn round_to(x: f64, n: usize) -> f64 {
    if x.is_finite() {
        format!("{x:.n$}").parse().unwrap_or(x)
    } else {
        x
    }
}

/// `v[key]` of a mapping.
fn item(v: &Value, key: &str) -> R<Value> {
    let found = items_of(v).and_then(|i| i.into_iter().find(|(k, _)| k.as_str() == Some(key)));
    found
        .map(|(_, x)| x)
        .ok_or_else(|| format!("KeyError: '{key}'"))
}

/// `(v or [None])[-1]`.
fn last_or_none(v: &Value) -> R<Value> {
    if !truthy(v) {
        return Ok(Value::Null);
    }
    if let Some(pairs) = items_of(v) {
        let found = pairs.into_iter().find(|(k, _)| equal(k, &json!(-1)));
        return found
            .map(|(_, x)| x)
            .ok_or_else(|| "KeyError: -1".to_owned());
    }
    match (marker(v), v) {
        (Some(("$tuple" | "$bytes", Value::Array(a))), _) | (None, Value::Array(a)) => {
            Ok(a.last().cloned().unwrap_or_default())
        }
        (None, Value::String(s)) => Ok(json!(
            s.chars().last().map(String::from).unwrap_or_default()
        )),
        _ => Err(format!(
            "TypeError: '{}' object is not subscriptable",
            py_type(v)
        )),
    }
}

/// `_decode(v, dtype, width)`: `b64decode(v or "")` read as numpy's buffer.
fn decode<T: Clone>(v: Value, size: usize, width: i64, read: fn(&[u8]) -> T) -> R<Vec<Vec<T>>> {
    rows(&if truthy(&v) { v } else { json!("") }, size, width, read)
}

/// `_boxes`: each part's box (its triangles' points, numpy's minimum and maximum), and each area's spots by part.
fn boxes_of(model: &Value) -> R<(Boxes, HashMap<String, Vec<Value>>)> {
    let order = items(&at(model, "order")?)?;
    let pts = decode(at(model, "points_b64")?, 4, 3, |b| {
        f64::from(f32::from_le_bytes([b[0], b[1], b[2], b[3]]))
    })?;
    let tris = decode(at(model, "tris_b64")?, 4, 3, |b| {
        u32::from_le_bytes([b[0], b[1], b[2], b[3]])
    })?;
    let part: Vec<u16> = decode(at(model, "part_b64")?, 2, 1, |b| {
        u16::from_le_bytes([b[0], b[1]])
    })?
    .concat();
    let mut boxes = Boxes::new();
    if !tris.is_empty() && part.len() == tris.len() {
        for (k, pid) in order.iter().enumerate() {
            let chosen = tris
                .iter()
                .zip(&part)
                .filter(|(_, p)| usize::from(**p) == k + 1);
            let mut idx: Vec<u32> = chosen.flat_map(|(t, _)| t.iter().copied()).collect();
            if idx.is_empty() {
                continue;
            }
            idx.sort_unstable();
            idx.dedup();
            let mut picked = Vec::new();
            for i in idx {
                let size = pts.len();
                let row = pts.get(i as usize);
                picked.push(row.cloned().ok_or_else(|| {
                    format!("IndexError: index {i} is out of bounds for axis 0 with size {size}")
                })?);
            }
            boxes.insert(py_str(pid)?, stats::corners(&picked)?);
        }
    }
    let mut spots: HashMap<String, Vec<Value>> = HashMap::new();
    for s in items(&at(model, "spots")?)? {
        spots.entry(py_str(&at(&s, "part")?)?).or_default().push(s);
    }
    Ok((boxes, spots))
}

/// `_ring`: the diameter of the circle the centres stand on, or None (fewer than 3, or not spread round one).
fn ring(centres: &[Vec<f64>]) -> R<Option<f64>> {
    if centres.len() < 3 {
        return Ok(None);
    }
    stats::shape(centres)?;
    let mid = stats::column_means(centres);
    let off: Vec<Vec<f64>> = centres
        .iter()
        .map(|c| c.iter().zip(&mid).map(|(x, m)| x - m).collect())
        .collect();
    let r = stats::norms(&off);
    let mean = stats::flat_mean(&r);
    if mean <= 1e-9 || stats::flat_std(&r) > 0.03 * mean {
        return Ok(None);
    }
    Ok(Some(2.0 * mean))
}

/// `float(m.group(1))`: the digits (any script's) and the point read as Python reads them.
fn diameter(text: &str) -> f64 {
    let ascii: String = text
        .chars()
        .map(|c| ground_plane_rs::port::digit(c).map_or(c, |d| char::from(b'0' + d)))
        .collect();
    ascii.parse().unwrap_or(f64::NAN)
}

/// `max(xs)` (`greater`) or `min(xs)` of floats as Python takes them: the first, then each later one strictly past.
fn py_pick(xs: impl IntoIterator<Item = f64>, greater: bool) -> f64 {
    let mut it = xs.into_iter();
    let first = it.next().unwrap_or(f64::NAN);
    it.fold(first, |best, x| {
        if (greater && x > best) || (!greater && x < best) {
            x
        } else {
            best
        }
    })
}

/// `neighbours`: bodies whose boxes touch or stand within 3 mm or 1% of the model's size, whichever is more.
fn neighbours(boxed: &[(String, Corners)]) -> R<Value> {
    if boxed.len() < 2 {
        return Ok(json!([]));
    }
    let lo: Vec<f64> = (0..3)
        .map(|i| py_pick(boxed.iter().map(|b| b.1[0][i]), false))
        .collect();
    let hi: Vec<f64> = (0..3)
        .map(|i| py_pick(boxed.iter().map(|b| b.1[1][i]), true))
        .collect();
    let tol = py_pick([3.0, 0.01 * float_dist_rs::port::dist(lo, hi)?], true);
    let mut out = Vec::new();
    for (i, (a, ab)) in boxed.iter().enumerate() {
        for (b, bb) in &boxed[i + 1..] {
            let gaps =
                (0..3).map(|k| py_pick([0.0, ab[0][k] - bb[1][k], bb[0][k] - ab[1][k]], true));
            if py_pick(gaps, true) <= tol {
                out.push(json!([a, b]));
            }
        }
    }
    Ok(Value::Array(out))
}

/// `d.setdefault(key, []).append(v)` on a dict this port built.
fn append(d: &mut Dict, key: &str, v: Value) {
    if !d.iter().any(|(k, _)| k == key) {
        d.push((json!(key), json!([])));
    }
    if let Some((_, Value::Array(a))) = d.iter_mut().find(|(k, _)| k == key) {
        a.push(v);
    }
}

/// A hole group's row: its count, diameter, centres and bolt circle.
fn hole(r: &Value, spots: &HashMap<String, Vec<Value>>) -> R<Value> {
    let (hid, name, count) = (
        py_str(&item(r, "id")?)?,
        text_at(r, "name")?,
        at(r, "count")?,
    );
    let count = if truthy(&count) {
        py_int(&count)?
    } else {
        BigInt::from(1)
    };
    let mut h = vec![
        (json!("id"), json!(hid)),
        (json!("name"), json!(name)),
        (json!("count"), int(&count)),
    ];
    if truthy(&at(r, "bolt")?) {
        h.push((json!("bolt"), json!(true)));
    }
    if let Some(m) = DIAM.captures(&name) {
        h.push((json!("diameter_mm"), fv(diameter(&m[1]))));
    }
    let mut cs: Vec<Vec<f64>> = Vec::new();
    for s in spots.get(&hid).map(Vec::as_slice).unwrap_or_default() {
        if truthy(&at(s, "c")?) {
            cs.push(
                items(&at(s, "c")?)?
                    .iter()
                    .map(|v| Ok(round_to(number(v)?, 3)))
                    .collect::<R<_>>()?,
            );
        }
    }
    if !cs.is_empty() {
        let shown = |c: &Vec<f64>| Value::Array(c.iter().map(|x| fv(*x)).collect());
        h.push((
            json!("centres_mm"),
            Value::Array(cs.iter().take(200).map(shown).collect()),
        ));
        if let Some(d) = ring(&cs)? {
            let mut centre = Vec::new();
            for i in 0..3 {
                let column = cs.iter().map(|c| {
                    c.get(i)
                        .copied()
                        .ok_or("IndexError: list index out of range")
                });
                let total = py_floats_rs::port::py_sum(column.collect::<Result<Vec<f64>, _>>()?);
                centre.push(fv(round_to(total / cs.len() as f64, 3)));
            }
            h.push((json!("ring"), json!(true)));
            h.push((json!("ring_diameter_mm"), fv(round_to(d, 2))));
            h.push((json!("centre_mm"), Value::Array(centre)));
        }
    }
    Ok(dict_value(h))
}

fn facts(seen: &Value, check: &Value, model: &Value) -> R<Value> {
    let table = items(&at(seen, "table")?)?;
    let (boxes, spots) = boxes_of(&or_empty(model))?;
    let (mut bodies, mut boxed): (Vec<Dict>, Vec<(String, Corners)>) = (Vec::new(), Vec::new());
    let mut by_id: HashMap<String, usize> = HashMap::new();
    for r in &table {
        if truthy(&at(r, "feature")?) {
            continue;
        }
        let id = py_str(&item(r, "id")?)?;
        let (name, size, typical) = (
            text_at(r, "name")?,
            at(r, "size_mm")?,
            at(r, "typical_wall_mm")?,
        );
        let thickness = if truthy(&typical) {
            typical
        } else {
            last_or_none(&size)?
        };
        let mut b = vec![(json!("id"), json!(id)), (json!("name"), json!(name))];
        b.extend([(json!("size_mm"), size), (json!("thickness_mm"), thickness)]);
        if let Some([lo, hi]) = boxes.get(&id) {
            let ext: Vec<f64> = (0..3).map(|i| hi[i] - lo[i]).collect();
            let rounded: Corners = [lo, hi].map(|p| p.iter().map(|v| round_to(*v, 3)).collect());
            let shown = |p: &Vec<f64>| Value::Array(p.iter().map(|v| fv(*v)).collect());
            b.push((
                json!("box_mm"),
                json!([shown(&rounded[0]), shown(&rounded[1])]),
            ));
            boxed.push((id.clone(), rounded));
            let k = (1..3).fold(0, |k, i| if ext[i] < ext[k] { i } else { k });
            let rest = py_floats_rs::port::sorted_short(ext.clone())[1];
            if rest > 0.0 && ext[k] < 0.25 * rest {
                b.push((json!("thin_axis"), json!(["x", "y", "z"][k])));
            }
        }
        if truthy(&at(r, "bore_diameters_mm")?) {
            b.push((json!("bore_diameters_mm"), item(r, "bore_diameters_mm")?));
        }
        b.push((json!("holes"), json!([])));
        by_id.insert(id, bodies.len());
        bodies.push(b);
    }
    for r in &table {
        let owner = by_id.get(&text_at(r, "in_part")?).copied();
        let feature = truthy(&at(r, "feature")?);
        let kind = if feature {
            text_at(r, "kind")?
        } else {
            String::new()
        };
        if let Some(o) = owner.filter(|_| kind == "flange") {
            let mut flange = vec![
                (json!("id"), json!(py_str(&item(r, "id")?)?)),
                (json!("name"), json!(text_at(r, "name")?)),
            ];
            if truthy(&at(r, "thickness_mm")?) {
                flange.push((json!("thickness_mm"), item(r, "thickness_mm")?));
            }
            append(&mut bodies[o], "flanges", dict_value(flange));
        }
        if let Some(o) = owner.filter(|_| matches!(kind.as_str(), "hole" | "hole group" | "bore")) {
            let h = hole(r, &spots)?;
            append(&mut bodies[o], "holes", h);
        }
    }
    let proposal = at(&or_empty(check), "proposal")?;
    let up = at(&or_empty(&proposal), "up_axis")?;
    let up = display_names_rs::port::lower(&if truthy(&up) {
        py_str(&up)?
    } else {
        "z".to_owned()
    });
    let up = up
        .chars()
        .last()
        .filter(|c| "xyz".contains(*c))
        .unwrap_or('z');
    let near = neighbours(&boxed)?;
    let bodies: Vec<Value> = bodies.into_iter().map(dict_value).collect();
    Ok(json!({"bodies": bodies, "neighbours": near, "up": up.to_string()}))
}

/// Port of `facts_seen`: the model's facts for a check whose parts are measured.
pub fn facts_seen(
    seen: Value,
    check: Option<Value>,
    model: Option<Value>,
) -> Result<Value, String> {
    let _call = call();
    let got = (|| {
        facts(
            &unlone(seen)?,
            &unlone(check.unwrap_or_default())?,
            &unlone(model.unwrap_or_default())?,
        )
    })();
    got.map(relone).map_err(out_err)
}
