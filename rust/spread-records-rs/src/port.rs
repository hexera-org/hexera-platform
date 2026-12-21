//! The Rust port of `src/meshpipeline/render/spread_records.py`: every spread a stored mesh has, as the page draws it.
//! `count` is written here for the measures `spreads_of` counts (lengths, ratios and layers, with no limit); the worker's
//! own counting over whole arrays stays with the worker.

#![forbid(unsafe_code)]

use ground_plane_rs::port::{iterate, type_name};
use measured_setup_rs::port::g;
use num_bigint::BigInt;
use serde_json::{Value, json};
use turn_rs::port::{at, capitalize, int, is_mapping, items, number, py_int, py_str};
use unit_clarification_rs::port::py_dict;
use view_shape_rs::port::mm_per;
use vocabulary_rs::port::{str_or_empty, truthy};
use vtk_export_rs::port::words;

type R<T> = Result<T, String>;

const UNMEASURED: &str = "Its elements were not measured, so there is nothing to plot.";
const MAX_BARS: i64 = 40;
/// Bars per factor of ten, finest first, and the most bars before the next is tried.
const PER_TEN: [i64; 4] = [40, 20, 10, 5];
const MAX_LOG: i64 = 26;

/// `MEASURES`: measure, its words in the picker, the unit shown; in the picker's order.
const MEASURES: [(&str, &str, &str); 26] = [
    ("scaled_jacobian", "Element shape", ""),
    ("solid_scaled_jacobian_tet", "Element shape, tetrahedra", ""),
    ("jacobian", "Element shape", ""),
    ("non_ortho", "Non-orthogonality", "°"),
    ("skewness", "Skewness", ""),
    ("size", "Element size", "mm"),
    ("size_step", "Growth between neighbours", ""),
    ("max_dihedral", "Largest angle", "°"),
    ("max_angle", "Largest angle", "°"),
    (
        "solid_max_angle_quad",
        "Largest angle, four-sided faces",
        "°",
    ),
    (
        "solid_max_angle_tria",
        "Largest angle, three-sided faces",
        "°",
    ),
    ("min_dihedral", "Smallest angle", "°"),
    ("min_angle", "Smallest angle", "°"),
    (
        "solid_min_angle_quad",
        "Smallest angle, four-sided faces",
        "°",
    ),
    (
        "solid_min_angle_tria",
        "Smallest angle, three-sided faces",
        "°",
    ),
    ("aspect_ratio", "Aspect ratio", ""),
    ("solid_aspect", "Edge ratio", ""),
    ("warp", "Warp", "°"),
    ("solid_warp_deg", "Warp", "°"),
    ("skew", "Skew", "°"),
    ("taper", "Taper", ""),
    ("first_layer_mm", "First layer height", "mm"),
    ("layer_stack_mm", "Wall layer thickness", "mm"),
    ("layer_step", "Growth along the wall layers", ""),
    ("layers", "Layers on the wall", ""),
    ("y_plus_est", "y+ estimate", ""),
];
/// The plot a mesh opens on: the first of these it has.
const DEFAULTS: [&str; 8] = [
    "scaled_jacobian",
    "solid_scaled_jacobian_tet",
    "jacobian",
    "non_ortho",
    "min_angle",
    "skewness",
    "aspect_ratio",
    "size",
];
/// Measures read off stored per-face arrays when the spreads were not counted; every one but the size is a wall's.
const FROM_FACES: [&str; 4] = ["size", "first_layer_mm", "layers", "y_plus_est"];

/// A float as the bindings carry it.
fn float(x: f64) -> Value {
    match x {
        _ if x.is_nan() => json!({"$num": "NaN"}),
        _ if x.is_infinite() => json!({"$num": if x > 0.0 { "Infinity" } else { "-Infinity" }}),
        _ if x == 0.0 && x.is_sign_negative() => json!({"$num": "-0"}),
        _ => json!(x),
    }
}

/// `(v or {}).<method>()`, as pairs.
fn pairs(v: &Value, method: &str) -> R<Vec<(Value, Value)>> {
    if truthy(v) && !is_mapping(v) {
        let kind = type_name(v);
        return Err(format!(
            "AttributeError: '{kind}' object has no attribute '{method}'"
        ));
    }
    py_dict(&Some(v.clone()))
}

/// `v if isinstance(v, Mapping) else {}`.
fn mapping(v: Value) -> Value {
    if is_mapping(&v) { v } else { json!({}) }
}

/// Port of `label_of`.
pub fn label_of(key: String) -> Result<String, String> {
    if let Some((_, words, _)) = MEASURES.iter().find(|(k, ..)| *k == key) {
        return Ok((*words).into());
    }
    let words = key.replace('_', " ");
    let space = |c: char| c.is_whitespace() || ('\u{1c}'..='\u{1f}').contains(&c);
    Ok(capitalize(words.trim_matches(space)))
}

// ------------------------------------------------------------------------------------- the bars
/// `np.percentile(v, 99.9)` of sorted values.
fn high_end(v: &[f64]) -> f64 {
    let last = v.len() - 1;
    let place = last as f64 * (99.9 / 100.0);
    let low = place.floor();
    let (a, b) = (v[low as usize], v[(low as usize + 1).min(last)]);
    let (t, gap) = (place - low, b - a);
    if t >= 0.5 {
        b - gap * (1.0 - t)
    } else {
        a + gap * t
    }
}

/// `_edges` of whole layers, or of a length or a ratio (equal factors): the edges and the scale's name.
fn edges(layers: bool, lo: f64, hi: f64) -> (Vec<f64>, &'static str) {
    if layers {
        // (in whole numbers: a float this side of 1e18 no longer tells one layer from the next)
        let first = lo.floor() as i128;
        let end = (hi.ceil() as i128).min(first + i128::from(MAX_BARS) - 1) + 2;
        let all = (first..end).map(|i| i as f64 - 0.5).collect();
        return (all, "linear");
    }
    let lo = if lo > 0.0 { lo } else { hi * 1e-6 };
    let (mut from, mut to, mut per) = (0, 0, 0);
    for step in PER_TEN {
        per = step;
        from = (lo.log10() * per as f64 + 1e-9).floor() as i64;
        to = (hi.log10() * per as f64 - 1e-9).ceil() as i64;
        if to - from <= MAX_LOG {
            break;
        }
    }
    let to = to.max(from + 1);
    let from = from.max(to - MAX_BARS);
    let edge = |i: i64| 10f64.powf(i as f64 / per as f64);
    ((from..=to).map(edge).collect(), "log")
}

/// `count` of the values stored for the drawn faces: one record, or none when nothing was measured.
fn count(layers: bool, noun: &str, on: &str, mut v: Vec<f64>) -> Option<Value> {
    v.retain(|x| x.is_finite() && (layers || *x >= 0.0));
    v.sort_by(f64::total_cmp);
    let (lo, most) = (*v.first()?, *v.last()?);
    let top = if most > 1e6 { high_end(&v) } else { most };
    let (edges, scale) = edges(layers, lo, top.max(1e-12));
    let bars = edges.len() - 1;
    let mut counts = vec![0i64; bars];
    for x in &v {
        let x = x + x.abs() * 2e-7;
        let at = edges.partition_point(|e| *e <= x);
        counts[at.saturating_sub(1).min(bars - 1)] += 1;
    }
    let first = counts.iter().position(|c| *c > 0)?;
    let last = counts.iter().rposition(|c| *c > 0)?;
    let (counts, edges) = (&counts[first..=last], &edges[first..=last + 1]);
    let sig = |e: &f64| g(*e, 6).parse::<f64>().map_or(Value::Null, float);
    Some(json!({
        "noun": noun, "where": on, "n": v.len(), "past": 0, "limit": null, "scale": scale,
        "edges": edges.iter().map(sig).collect::<Vec<_>>(), "counts": counts, "past_counts": vec![0; counts.len()],
        "held_low": lo < edges[0] * (1.0 - 1e-6) - 1e-12,
        "held_high": most > edges[edges.len() - 1] * (1.0 + 1e-6),
    }))
}

// -------------------------------------------------------------------------------- read for the page
fn floats(v: &Value) -> R<Vec<f64>> {
    items(v)?.iter().map(number).collect()
}

fn ints(v: &Value) -> R<Vec<BigInt>> {
    items(v)?.iter().map(py_int).collect()
}

/// `_of_spread`: a stored spread as a record, its bars low to high.
fn of_spread(measure: &Value) -> R<Option<Value>> {
    let sp = at(measure, "spread")?;
    if !is_mapping(&sp) {
        return Ok(None);
    }
    let get = |k: &str| at(&sp, k);
    let (mut e, mut c) = (floats(&get("edges")?)?, ints(&get("counts")?)?);
    let given = get("past_counts")?;
    let mut p = if truthy(&given) {
        ints(&given)?
    } else {
        vec![BigInt::from(0); c.len()]
    };
    if e.len() != c.len() + 1 || p.len() != c.len() || c.is_empty() {
        return Ok(None);
    }
    let back = e[0] > e[e.len() - 1];
    if back {
        e.reverse();
        c.reverse();
        p.reverse();
    }
    let held = truthy(&get("open_top")?);
    let limit = at(measure, "limit")?;
    let noun = Some(str_or_empty(&get("noun")?)?).filter(|n| !n.is_empty());
    let on = if truthy(&get("measured_on")?) {
        "surface"
    } else {
        "whole"
    };
    let whole = |v: Value, other: BigInt| if truthy(&v) { py_int(&v) } else { Ok(other) };
    let n = whole(get("n")?, c.iter().sum())?;
    let past = whole(get("past")?, BigInt::from(0))?;
    let limit = match type_name(&limit) {
        "int" | "float" => float(number(&limit)?),
        _ => Value::Null,
    };
    let all = |v: &[BigInt]| v.iter().map(int).collect::<Vec<_>>();
    Ok(Some(json!({
        "noun": noun.unwrap_or_else(|| "element".into()), "where": on, "n": int(&n), "past": int(&past),
        "limit": limit, "scale": "linear", "edges": e.into_iter().map(float).collect::<Vec<_>>(),
        "counts": all(&c), "past_counts": all(&p), "held_low": held && back, "held_high": held && !back,
    })))
}

/// `r[key]`.
fn need(r: &Value, key: &str) -> R<Value> {
    if !iterate(r)?.contains(&json!(key)) {
        return Err(format!("KeyError: '{key}'"));
    }
    at(r, key)
}

/// `v[i]`, of a record's list (or of whatever is stored in its place).
fn nth(v: &Value, i: usize) -> R<Value> {
    let kind = type_name(v);
    match kind {
        "dict" => return Err(format!("KeyError: {i}")),
        "list" | "tuple" | "str" => {}
        _ => return Err(format!("TypeError: '{kind}' object is not subscriptable")),
    }
    let kind = kind.replace("str", "string");
    let found = iterate(v)?.into_iter().nth(i);
    found.ok_or_else(|| format!("IndexError: {kind} index out of range"))
}

/// `_bars`: a record's bars, each with its edges and counts.
fn bars(r: &Value) -> R<Vec<Value>> {
    let (e, c) = (need(r, "edges")?, need(r, "counts")?);
    let (p, on) = (need(r, "past_counts")?, at(r, "seen_counts")?);
    let count = |v: &Value, i| Ok::<_, String>(int(&py_int(&nth(v, i)?)?));
    let mut out = Vec::new();
    for i in 0..iterate(&c)?.len() {
        let (from, to) = (number(&nth(&e, i)?)?, number(&nth(&e, i + 1)?)?);
        let (all, past) = (count(&c, i)?, count(&p, i)?);
        let band = if truthy(&nth(&p, i)?) { "past" } else { "ok" };
        let mut bar =
            json!({"from": float(from), "to": float(to), "count": all, "past": past, "band": band});
        if truthy(&on) {
            bar["seen"] = count(&on, i)?;
        }
        out.push(bar);
    }
    Ok(out)
}

/// `_measure`: one record as the page draws it.
fn measure(key: &Value, r: &Value, drawn: bool, flow: bool) -> R<Value> {
    let name = py_str(key)?;
    let row = MEASURES.iter().find(|(k, ..)| *key == *k);
    let label = match name.as_str() {
        "size" if flow => "Cell size".into(),
        _ => label_of(name)?,
    };
    let (noun, on) = (py_str(&need(r, "noun")?)?, py_str(&need(r, "where")?)?);
    let (limit, n) = (need(r, "limit")?, py_int(&need(r, "n")?)?);
    let (past, scale) = (py_int(&need(r, "past")?)?, py_str(&need(r, "scale")?)?);
    let held = (need(r, "held_low")?, need(r, "held_high")?);
    Ok(json!({
        "measure": key, "label": label, "unit": row.map_or("", |(.., unit)| *unit), "noun": noun, "where": on,
        "limit": limit, "n": int(&n), "past": int(&past), "scale": scale, "held_low": truthy(&held.0),
        "held_high": truthy(&held.1), "drawn": drawn, "bins": bars(r)?,
    }))
}

/// `_faces`: a measure's stored values over every drawn patch.
fn faces(patches: &[(Value, Value)], key: &str) -> R<Option<Vec<f64>>> {
    let mut got: Option<Vec<f64>> = None;
    for (_, row) in patches.iter().filter(|(_, row)| is_mapping(row)) {
        let stored = at(row, &format!("{key}_b64"))?;
        if truthy(&stored) {
            let values = words(&stored)?;
            let values = values.into_iter().map(|w| f64::from(f32::from_le_bytes(w)));
            got.get_or_insert_default().extend(values);
        }
    }
    Ok(got)
}

/// The line that says what an older mesh was finished without.
fn note(flow: bool, has: impl Fn(&str) -> bool) -> String {
    let mut gone = vec!["growth between neighbours"];
    if flow && has("layers") {
        gone.extend(["wall layer thickness", "growth along the wall layers"]);
    } else if !flow && !has("max_angle") && !has("solid_aspect") {
        gone.insert(0, "largest angle");
    }
    let (names, was, it) = match gone.split_last() {
        Some((last, rest)) if !rest.is_empty() => {
            (format!("{} and {last}", rest.join(", ")), "were", "them")
        }
        _ => (gone.concat(), "was", "it"),
    };
    format!("Made before {names} {was} counted: mesh again to see {it}.")
}

/// Port of `spreads_of`: every spread a stored mesh has, in the picker's order, counts only.
pub fn spreads_of(surface: Option<Value>) -> Result<Value, String> {
    let surface = surface.filter(truthy).unwrap_or_else(|| json!({}));
    let fields = at(&surface, "quality_fields")?;
    if !is_mapping(&fields) {
        return Ok(json!({"default": null, "measures": [], "note": UNMEASURED}));
    }
    let kept = pairs(&mapping(at(&fields, "spreads")?), "items")?;
    let metrics = pairs(&mapping(at(&fields, "metrics")?), "items")?;
    let old = kept.is_empty();
    let mut records: Vec<(Value, Value)> = Vec::new();
    for (k, r) in kept {
        if is_mapping(&r) && truthy(&at(&r, "counts")?) {
            records.push((k, r));
        }
    }
    for (k, m) in metrics.iter().filter(|(_, m)| is_mapping(m)) {
        if !records.iter().any(|(have, _)| have == k) {
            records.extend(of_spread(m)?.map(|r| (k.clone(), r)));
        }
    }
    let flow = metrics.iter().any(|(k, _)| k == "non_ortho");
    let patches = at(&fields, "patches")?;
    if old && !truthy(&at(&fields, "thinned")?) {
        for k in FROM_FACES {
            if records.iter().any(|(have, _)| have == k) {
                continue;
            }
            let Some(mut v) = faces(&pairs(&patches, "values")?, k)? else {
                continue;
            };
            let (noun, on) = match k {
                "size" => ("surface face", "surface"),
                _ => ("wall face", "wall"),
            };
            if k == "size" {
                let scale = mm_per(Some(str_or_empty(&at(&surface, "mesh_units")?)?))?;
                v.iter_mut().for_each(|x| *x *= scale);
            }
            records.extend(count(k == "layers", noun, on, v).map(|r| (json!(k), r)));
        }
    }
    let patches = pairs(&patches, "values")?;
    let place = |k: &Value| MEASURES.iter().position(|(m, ..)| *k == *m);
    records.sort_by_key(|(k, _)| place(k).unwrap_or(MEASURES.len()));
    let mut measures = Vec::new();
    for (k, r) in &records {
        let stored = format!("{}_b64", py_str(k)?);
        let mut drawn = false;
        for (_, p) in patches.iter().filter(|(_, p)| is_mapping(p)) {
            drawn = drawn || truthy(&at(p, &stored)?);
        }
        measures.push(measure(k, r, drawn, flow)?);
    }
    let has = |k: &str| records.iter().any(|(have, _)| have == k);
    let first = DEFAULTS.iter().find(|k| has(k)).map(|k| json!(k));
    let note = match () {
        () if measures.is_empty() => UNMEASURED.into(),
        () if old => note(flow, has),
        () => String::new(),
    };
    let first = first.or_else(|| records.first().map(|(k, _)| k.clone()));
    Ok(json!({"default": first, "measures": measures, "note": note}))
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn a_length_is_counted_in_equal_factors() {
        let r =
            count(false, "face", "wall", vec![1.0, 2.0, 2.0, f64::NAN, -1.0]).expect("a record");
        let counted: i64 = r["counts"]
            .as_array()
            .expect("bars")
            .iter()
            .filter_map(Value::as_i64)
            .sum();
        assert_eq!(
            (r["n"].as_i64(), counted, r["scale"].as_str()),
            (Some(3), 3, Some("log"))
        );
        assert!(count(false, "face", "wall", vec![f64::NAN]).is_none());
    }

    #[test]
    fn a_mesh_never_measured_says_so() {
        let got = spreads_of(Some(json!({"patches": []}))).expect("an answer");
        assert_eq!(got["note"], UNMEASURED);
    }
}
