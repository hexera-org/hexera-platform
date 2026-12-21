//! The Rust port of `src/meshpipeline/contracts/geometry_fields.py`: the geometry stage's field registry and the
//! external-flow facts read off the measured part (SETUP-tmp8). `external_declaration` stays Python (it reads an
//! object's attributes); `external_declaration_data` is its plain-data port. Python's `sorted`, `min`/`max`,
//! `round`, `float()` and formats are kept as CPython 3.12 applies them.

#![forbid(unsafe_code)]

use ground_plane_rs::port::{dict, type_name};
use measured_setup_rs::port::{float, g, iterate};
use serde_json::{Map, Value, json};
use vocabulary_rs::port::str_or_empty;

const AXES: [&str; 6] = ["+x", "-x", "+y", "-y", "+z", "-z"];
const UP_AXES: [&str; 6] = ["+z", "-z", "+y", "-y", "+x", "-x"];
const DEFAULT_UP: &str = "+z";
/// SETUP-tmp8's switch: on (`LONG_AXIS_ON = [True]`; only tests turn it off).
const LONG_AXIS_ON: bool = true;
const LONG_RATIO: f64 = 2.0;
const FLAT_RATIO: f64 = 0.25;
const FLAT_LONG: f64 = 1.3;
const SAME_LENGTH: f64 = 1e-3;
const LONGEST_SIDE_CONFIDENCE: f64 = 0.3;
const LONG_UP_WHY: &str =
    "the longest side: a long or flat body flows along its length; nothing says which way is up";

/// `FIELDS`: (key, label, kind, applies, options, editable, help).
type Field = (
    &'static str,
    &'static str,
    &'static str,
    &'static str,
    &'static [(&'static str, &'static str)],
    bool,
    &'static str,
);
const FIELDS: [Field; 11] = [
    (
        "part",
        "The part",
        "text",
        "both",
        &[],
        true,
        "what the part is, in a few words",
    ),
    (
        "input_kind",
        "The file is",
        "select",
        "both",
        &[
            (
                "body-surface",
                "the part's wall, hollow inside for the fluid",
            ),
            ("fluid-domain", "the fluid volume itself"),
            ("solid-body", "a solid body the fluid flows around"),
            (
                "solid-assembly",
                "an assembly of solid parts, each its own region",
            ),
        ],
        true,
        "",
    ),
    (
        "flow",
        "The fluid flows",
        "select",
        "both",
        &[
            ("internal", "through the part"),
            ("external", "around the part"),
        ],
        true,
        "",
    ),
    (
        "up_axis",
        "Up",
        "select",
        "both",
        &[
            ("+z", "+Z"),
            ("-z", "-Z"),
            ("+y", "+Y"),
            ("-y", "-Y"),
            ("+x", "+X"),
            ("-x", "-X"),
        ],
        true,
        "the axis of the part that points up in the real world; the 3D views open with it",
    ),
    (
        "openings",
        "Openings",
        "openings",
        "internal",
        &[],
        true,
        "one row per sticker: name and role; size and position are measured",
    ),
    (
        "seed_point_mm",
        "A point inside the flow",
        "point",
        "internal",
        &[],
        false,
        "",
    ),
    (
        "flow_axis",
        "The fluid travels along",
        "select",
        "external",
        &[
            ("+x", "+x"),
            ("-x", "-x"),
            ("+y", "+y"),
            ("-y", "-y"),
            ("+z", "+z"),
            ("-z", "-z"),
            ("unknown", "not sure"),
        ],
        true,
        "the direction the flow moves past the part",
    ),
    (
        "reference_length_mm",
        "Reference length (mm)",
        "number",
        "external",
        &[],
        true,
        "the part's length along the flow, following the flow axis until the user types their own; the margins below are multiples of it",
    ),
    (
        "extents",
        "Far-field margins (body lengths)",
        "extents",
        "external",
        &[],
        true,
        "upstream, downstream, to each side, above",
    ),
    (
        "grounded",
        "The part stands on the ground",
        "bool",
        "external",
        &[],
        true,
        "",
    ),
    ("size_mm", "Overall size", "size", "both", &[], false, ""),
];

// ------------------------------------------------------------------------------------------------
// Python's built-ins over the values

/// `sorted(range(n), key=...)` for a short list as CPython's listsort does it: the leading run found (a strictly
/// descending one reversed), then a binary insertion of the rest; `lt` is the key's `<` (a NaN is never less).
fn py_sorted(n: usize, lt: impl Fn(usize, usize) -> bool) -> Vec<usize> {
    let mut a: Vec<usize> = (0..n).collect();
    if n < 2 {
        return a;
    }
    let mut run = 2;
    if lt(a[1], a[0]) {
        while run < n && lt(a[run], a[run - 1]) {
            run += 1;
        }
        a[..run].reverse();
    } else {
        while run < n && !lt(a[run], a[run - 1]) {
            run += 1;
        }
    }
    for i in run..n {
        let pivot = a[i];
        let (mut l, mut r) = (0, i);
        while l < r {
            let p = l + (r - l) / 2;
            if lt(pivot, a[p]) { r = p } else { l = p + 1 }
        }
        a.copy_within(l..i, l + 1);
        a[l] = pivot;
    }
    a
}

/// `min(xs)` / `max(xs)`: the first, replaced only by a strictly smaller (greater) one, so a NaN never replaces.
fn py_min(xs: &[f64]) -> f64 {
    xs.iter()
        .skip(1)
        .fold(xs[0], |m, x| if *x < m { *x } else { m })
}
fn py_max(xs: &[f64]) -> f64 {
    xs.iter()
        .skip(1)
        .fold(xs[0], |m, x| if *x > m { *x } else { m })
}

/// `round(x, 2)`: the correctly rounded two-decimal value (ties to even, as the exact binary value has them).
fn round2(x: f64) -> f64 {
    format!("{x:.2}").parse().unwrap_or(x)
}

/// A float as the bindings carry it (NaN and the infinities as markers).
fn num(x: f64) -> Value {
    match x {
        x if x.is_nan() => json!({ "$num": "NaN" }),
        x if x.is_infinite() => json!({ "$num": if x > 0.0 { "Infinity" } else { "-Infinity" } }),
        x if x == 0.0 && x.is_sign_negative() => json!({ "$num": "-0" }),
        x => json!(x),
    }
}

/// `repr(value)`: the bracket-less `str()` of a one-item list.
fn repr(v: &Value) -> Result<String, String> {
    let list = str_or_empty(&json!([v]))?;
    Ok(list[1..list.len() - 1].to_owned())
}

/// `float(x)`, raising as Python raises (a str it cannot read: ValueError; anything else: TypeError).
fn float_of(x: &Value) -> Result<f64, String> {
    if let Some(f) = float(x) {
        return Ok(f);
    }
    Err(match x {
        Value::String(_) => format!(
            "ValueError: could not convert string to float: {}",
            repr(x)?
        ),
        other => format!(
            "TypeError: float() argument must be a string or a real number, not '{}'",
            type_name(other)
        ),
    })
}

fn truthy(v: Option<&Value>) -> Result<bool, String> {
    Ok(!str_or_empty(v.unwrap_or(&Value::Null))?.is_empty())
}

/// `seq[i]` of a value, raising as Python raises.
fn index(seq: &Value, i: usize) -> Result<Value, String> {
    let kind = type_name(seq);
    let out_of_range = || {
        format!(
            "IndexError: {} index out of range",
            if kind == "str" { "string" } else { kind }
        )
    };
    match seq {
        Value::Array(_) | Value::Object(_) if kind != "dict" => {
            iterate(seq)?.get(i).cloned().ok_or_else(out_of_range)
        }
        Value::String(s) => s
            .chars()
            .nth(i)
            .map(|c| json!(c.to_string()))
            .ok_or_else(out_of_range),
        Value::Object(_) => Err(format!("KeyError: {i}")),
        _ => Err(format!("TypeError: '{kind}' object is not subscriptable")),
    }
}

fn get<'a>(m: &'a Map<String, Value>, k: &str) -> &'a Value {
    m.get(k).unwrap_or(&Value::Null)
}

fn tuple(items: Vec<Value>) -> Value {
    json!({ "$tuple": items })
}

// ------------------------------------------------------------------------------------------------

/// Port of `form_spec`: the registry as the console reads it, one entry per field in display order.
pub fn form_spec() -> Result<Vec<Value>, String> {
    Ok(FIELDS
        .iter()
        .map(|(key, label, kind, applies, options, editable, help)| {
            let opts: Vec<Value> = options.iter().map(|(v, l)| json!([v, l])).collect();
            json!({ "key": key, "label": label, "kind": kind, "applies": applies, "options": opts,
                    "editable": editable, "help": help })
        })
        .collect())
}

fn up_of(up_axis: &str) -> &str {
    if UP_AXES.contains(&up_axis) {
        up_axis
    } else {
        DEFAULT_UP
    }
}

/// Port of `up_or_default`: the up axis when it is one of the six, else +z.
pub fn up_or_default(up_axis: Option<String>) -> Result<String, String> {
    Ok(up_of(up_axis.as_deref().unwrap_or("")).to_owned())
}

/// `long_axis` of any value: (the length's axis letter, "slender" or "flat"), or None.
fn long_of(size_mm: &Value) -> Option<(char, &'static str)> {
    let sz: Vec<f64> = iterate(size_mm)
        .ok()?
        .iter()
        .map(float)
        .collect::<Option<_>>()?;
    if sz.len() != 3 || py_min(&sz) < 0.0 || py_max(&sz) <= 0.0 {
        return None;
    }
    let order = py_sorted(3, |a, b| -sz[a] < -sz[b]);
    let (l, m, s) = (sz[order[0]], sz[order[1]], sz[order[2]]);
    let letter = ['x', 'y', 'z'][order[0]];
    if m > 0.0 && l >= LONG_RATIO * m {
        return Some((letter, "slender"));
    }
    (m > 0.0 && s <= FLAT_RATIO * m && l >= FLAT_LONG * m).then_some((letter, "flat"))
}

/// Port of `long_axis`.
pub fn long_axis(size_mm: Vec<f64>) -> Result<Option<Value>, String> {
    Ok(
        long_of(&json!(size_mm.iter().copied().map(num).collect::<Vec<_>>()))
            .map(|(a, k)| tuple(vec![json!(a.to_string()), json!(k)])),
    )
}

fn long_up(size_mm: &Value, up_axis: &str, up_settled: bool) -> Option<char> {
    if !LONG_AXIS_ON || up_settled {
        return None;
    }
    let up = up_of(up_axis).chars().nth(1)?;
    long_of(size_mm).filter(|(a, _)| *a == up).map(|_| up)
}

fn sized(size_mm: &[f64]) -> Value {
    json!(size_mm.iter().copied().map(num).collect::<Vec<_>>())
}

/// Port of `long_up_axis`.
pub fn long_up_axis(
    size_mm: Vec<f64>,
    up_axis: Option<String>,
    up_settled: bool,
) -> Result<Option<String>, String> {
    Ok(long_up(
        &sized(&size_mm),
        up_axis.as_deref().unwrap_or(DEFAULT_UP),
        up_settled,
    )
    .map(|c| c.to_string()))
}

/// Port of `up_settled_of`: whether something settled which way is up for this proposal.
pub fn up_settled_of(p: Option<Value>) -> Result<bool, String> {
    let empty = Map::new();
    let p = p
        .as_ref()
        .and_then(|v| v.as_object().filter(|_| type_name(v) == "dict"))
        .unwrap_or(&empty);
    if truthy(p.get("grounded"))? || !p.contains_key("up_axis_confidence") {
        return Ok(true);
    }
    if up_of(get(p, "up_axis").as_str().unwrap_or("")) != DEFAULT_UP {
        return Ok(true);
    }
    let conf = get(p, "up_axis_confidence");
    let value = if truthy(Some(conf))? {
        conf.clone()
    } else {
        json!(0.0)
    };
    Ok(float(&value).is_none_or(|c| c > 0.0))
}

fn longest_side(size_mm: &Value, up_axis: &str, up_settled: bool) -> Result<String, String> {
    if let Some(along) = long_up(size_mm, up_axis, up_settled) {
        return Ok(format!("+{along}"));
    }
    let up = "xyz"
        .find(up_of(up_axis).chars().nth(1).unwrap_or('z'))
        .unwrap_or(2);
    let mut best: Option<(usize, f64)> = None;
    for i in (0..3).filter(|i| *i != up) {
        let v = float_of(&index(size_mm, i)?)?;
        if best.is_none_or(|(_, b)| v > b) {
            best = Some((i, v));
        }
    }
    Ok(format!("+{}", ['x', 'y', 'z'][best.map_or(0, |(i, _)| i)]))
}

/// Port of `axis_of_longest_side`: along the longest horizontal side, positive sign.
pub fn axis_of_longest_side(
    size_mm: Vec<f64>,
    up_axis: Option<String>,
    up_settled: bool,
) -> Result<String, String> {
    longest_side(
        &sized(&size_mm),
        up_axis.as_deref().unwrap_or(DEFAULT_UP),
        up_settled,
    )
}

fn along(size_mm: &Value, axis: &str) -> Result<f64, String> {
    let idx = match axis.chars().last() {
        Some('y') => 1,
        Some('z') => 2,
        _ => 0,
    };
    float_of(&index(size_mm, idx)?)
}

/// Port of `length_along`.
pub fn length_along(size_mm: Vec<f64>, axis: String) -> Result<f64, String> {
    along(&sized(&size_mm), &axis)
}

fn same(a: f64, b: f64) -> bool {
    (a - b).abs() <= SAME_LENGTH * py_max(&[a.abs(), b.abs()])
}

/// Port of `same_length`: whether two lengths are the same number, to the rounding a length goes through.
pub fn same_length(a: f64, b: f64) -> Result<bool, String> {
    Ok(same(a, b))
}

/// Port of `length_of_another_axis`: (the extent along the flow, the axis letter) when the reference length is the
/// part's extent along another axis.
pub fn length_of_another_axis(
    reference_length_mm: Option<f64>,
    flow_axis: Option<String>,
    size_mm: Option<Vec<f64>>,
) -> Result<Option<Value>, String> {
    let (Some(r), Some(sizes)) = (reference_length_mm, size_mm) else {
        return Ok(None);
    };
    let k = flow_axis
        .as_deref()
        .filter(|a| AXES.contains(a))
        .and_then(|a| "xyz".find(a.chars().last()?));
    let Some(k) = k.filter(|k| sizes.len() == 3 && r > 0.0 && sizes[*k] > 0.0) else {
        return Ok(None);
    };
    if same(r, sizes[k]) {
        return Ok(None);
    }
    let other = (0..3).find(|i| *i != k && same(r, sizes[*i]));
    Ok(other.map(|o| tuple(vec![num(sizes[k]), json!(["x", "y", "z"][o])])))
}

fn reading_axis(readings: &Value, up_axis: &str) -> Result<(Option<String>, Value), String> {
    let list = if dict(readings).is_some() {
        vec![readings.clone()]
    } else if str_or_empty(readings)?.is_empty() {
        Vec::new()
    } else {
        iterate(readings)?
    };
    let up = up_of(up_axis).chars().nth(1).unwrap_or('z');
    for reading in &list {
        let Some(r) = dict(reading) else { continue };
        let axes_v = get(r, "axes");
        let axes: Vec<char> = if str_or_empty(axes_v)?.is_empty() {
            Vec::new()
        } else {
            iterate(axes_v)?
        }
        .iter()
        .filter_map(|a| {
            a.as_str().and_then(|s| {
                ["x", "y", "z"]
                    .contains(&s)
                    .then(|| s.chars().next())
                    .flatten()
            })
        })
        .collect();
        if r.get("rule") == Some(&json!("along")) && axes.len() == 1 {
            let sign = if r.get("sign") == Some(&json!("-")) {
                '-'
            } else {
                '+'
            };
            return Ok((Some(format!("{sign}{}", axes[0])), reading.clone()));
        }
        if r.get("rule") == Some(&json!("across")) && !axes.is_empty() {
            let left: Vec<char> = "xyz"
                .chars()
                .filter(|a| *a != up && !axes.contains(a))
                .collect();
            if left.len() == 1 {
                return Ok((Some(format!("+{}", left[0])), reading.clone()));
            }
        }
    }
    Ok((None, json!({})))
}

/// Port of `axis_from_reading`: the flow axis the shape's own reading gives, and the reading that gave it.
pub fn axis_from_reading(readings: Value, up_axis: Option<String>) -> Result<Value, String> {
    let (axis, reading) = reading_axis(&readings, up_axis.as_deref().unwrap_or(DEFAULT_UP))?;
    Ok(tuple(vec![
        axis.map_or(Value::Null, Value::String),
        reading,
    ]))
}

/// Port of `external_defaults`: the external-flow facts a proposal carries.
pub fn external_defaults(
    facts: Value,
    flow_axis: Option<String>,
    up_axis: Option<String>,
    up_settled: bool,
) -> Result<Value, String> {
    let f = dict(&facts).ok_or_else(|| {
        format!(
            "AttributeError: '{}' object has no attribute 'get'",
            type_name(&facts)
        )
    })?;
    let up_axis = up_axis.as_deref().unwrap_or(DEFAULT_UP);
    let size = if truthy(f.get("size_mm"))? {
        get(f, "size_mm").clone()
    } else {
        json!([0.0, 0.0, 0.0])
    };
    let upright = up_of(up_axis) == DEFAULT_UP;
    let along_up = long_up(&size, up_axis, up_settled);
    let (shaped, reading) = if along_up.is_some() {
        (None, json!({}))
    } else {
        reading_axis(get(f, "flow_axis_reading"), up_axis)?
    };
    // `shaped or (facts.get("flow_axis_guess") if upright and not along_up else None) or axis_of_longest_side(...)`
    let guess_v = get(f, "flow_axis_guess");
    let guess: Value = match &shaped {
        Some(s) => json!(s),
        None if upright && along_up.is_none() && truthy(Some(guess_v))? => guess_v.clone(),
        None => json!(longest_side(&size, up_axis, up_settled)?),
    };
    let chosen = flow_axis.as_deref().filter(|a| AXES.contains(a));
    let axis = chosen.map_or(guess, |a| json!(a));
    let (sure, why) = if chosen.is_some() {
        (1.0, "chosen".to_owned())
    } else if along_up.is_some() {
        (LONGEST_SIDE_CONFIDENCE, LONG_UP_WHY.to_owned())
    } else if shaped.is_some() {
        let r = dict(&reading).cloned().unwrap_or_default();
        let conf = get(&r, "confidence");
        let sure = if truthy(Some(conf))? {
            float_of(conf)?
        } else {
            0.0
        };
        (sure, str_or_empty(get(&r, "reason"))?)
    } else {
        (
            LONGEST_SIDE_CONFIDENCE,
            "the longest side across the up axis; nothing in the shape says more".to_owned(),
        )
    };
    let axis_text = axis
        .as_str()
        .ok_or_else(|| format!("TypeError: an axis the port does not read: {axis}"))?;
    let length = round2(along(&size, axis_text)?);
    Ok(json!({
        "flow_axis": axis,
        "flow_axis_guessed": chosen.is_none(),
        "flow_axis_confidence": num(round2(sure)),
        "flow_axis_from": why,
        "reference_length_mm": num(length),
        "extents": { "upstream": 5.0, "downstream": 10.0, "lateral": 5.0, "vertical": 5.0 },
        "grounded": truthy(f.get("grounded"))? && upright,
    }))
}

/// `len(x)`, raising as Python raises.
fn py_len(x: &Value) -> Result<usize, String> {
    match x {
        Value::String(s) => Ok(s.chars().count()),
        Value::Array(_) | Value::Object(_) => Ok(iterate(x)?.len()),
        other => Err(format!(
            "TypeError: object of type '{}' has no len()",
            type_name(other)
        )),
    }
}

/// Port of `external_declaration_data`: the sentences the intake reads for a body in a flow.
pub fn external_declaration_data(body: Value) -> Result<Vec<String>, String> {
    let b = dict(&body).ok_or_else(|| {
        format!(
            "TypeError: types.SimpleNamespace() argument after ** must be a mapping, not {}",
            type_name(&body)
        )
    })?;
    let axis_v = get(b, "flow_axis");
    let axis = if truthy(Some(axis_v))? {
        axis_v.as_str().unwrap_or("")
    } else {
        ""
    };
    if !AXES.contains(&axis) {
        return Ok(vec![
            "The flow direction was not settled on the picture; ask for it.".into(),
        ]);
    }
    let mut lines = vec![format!("The fluid travels along {axis}.")];
    let r = get(b, "reference_length_mm");
    let ext_v = get(b, "extents");
    if truthy(Some(r))? {
        let rf = float_of(r)?;
        let shown = if rf.is_nan() {
            "nan".to_owned()
        } else {
            format!("{rf:.0}")
        };
        lines.push(format!("Reference length: {shown} mm along the flow."));
        let size = get(b, "size_mm");
        if truthy(b.get("reference_length_typed"))? {
            lines.push("The user typed that reference length.".into());
        } else if truthy(Some(size))?
            && py_len(size)? == 3
            && same(float_of(r)?, along(size, axis)?)
        {
            lines.push("That is the part's length along the flow: our default, not a length the user gave.".into());
        }
    }
    if truthy(Some(ext_v))? {
        let ext = dict(ext_v).ok_or_else(|| {
            format!(
                "AttributeError: '{}' object has no attribute 'get'",
                type_name(ext_v)
            )
        })?;
        let at = |k: &str| -> Result<String, String> {
            Ok(g(float_of(ext.get(k).unwrap_or(&json!(0)))?, 6))
        };
        lines.push(format!(
            "Far-field margins in reference lengths: {} upstream, {} downstream, {} to each side, {} above.",
            at("upstream")?, at("downstream")?, at("lateral")?, at("vertical")?
        ));
    }
    let up = up_of(get(b, "up_axis").as_str().unwrap_or(""));
    if !truthy(b.get("grounded"))? {
        lines.push("The part is free in the flow; every far-field face is open.".into());
    } else {
        lines.push(format!(
            "The part stands on the ground. Up in this file is {up}: the floor of the far-field box, under the part's lowest \
             point along {up}, is a wall patch named ground, which the domain builds - it is not a region of the geometry. \
             The flow runs along the ground, so never along the {} axis.",
            &up[1..]
        ));
    }
    let said_v = get(b, "setup_said");
    let said_s = str_or_empty(said_v)?;
    let said =
        said_s.trim_matches(|c: char| c.is_whitespace() || ('\u{1C}'..='\u{1F}').contains(&c));
    if !said.is_empty() {
        lines.push(said.to_owned());
    }
    Ok(lines)
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn the_long_axis_and_python_sorting() {
        assert_eq!(
            long_axis(vec![10.0, 2.0, 1.0]).unwrap(),
            Some(json!({ "$tuple": ["x", "slender"] }))
        );
        assert_eq!(long_axis(vec![5.0, 5.0, 1.0]).unwrap(), None);
        assert_eq!(
            py_sorted(3, |a, b| [2.0, 1.0, 3.0][a] < [2.0, 1.0, 3.0][b]),
            vec![1, 0, 2]
        );
        assert_eq!(
            axis_of_longest_side(vec![1.0, 9.0, 5.0], None, true).unwrap(),
            "+y"
        );
        assert_eq!(round2(0.125), 0.12);
        let lines = external_declaration_data(json!({ "flow_axis": "+x", "reference_length_mm": 4500.0,
            "size_mm": [4500.0, 1800.0, 1400.0], "extents": { "upstream": 5, "downstream": 10.0 }, "grounded": true })).unwrap();
        assert_eq!(lines[1], "Reference length: 4500 mm along the flow.");
        assert!(lines[3].starts_with(
            "Far-field margins in reference lengths: 5 upstream, 10 downstream, 0 to each side"
        ));
    }
}
