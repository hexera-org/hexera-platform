//! The Rust port of `src/meshpipeline/application/card_form_edit.py`: the card's form derived from Opus's record, a
//! study or a family; a Save's ops checked row by row (`edit_form`, and `edit_result` saying a refusal as data); one
//! edit as record actions. Values arrive as the bindings send Python's (`serde_json::Value` plus `$` markers) and every
//! read keeps Python's errors. The tables other modules own (the engines, the quality limits, the FEA route's constants,
//! the solver files and a study's fact labels) are written here as those modules spell them.

#![forbid(unsafe_code)]

use display_names_rs::port::{lower, py_space};
use ground_plane_rs::port::{digit, iterate, type_name};
use measured_setup_rs::port::{float, float_caught};
use num_bigint::BigInt;
use num_traits::Signed;
use serde_json::{Map, Value, json};
use std::cmp::Ordering;
use turn_rs::port::carry::{call, out_err, point, relone, unlone};
use turn_rs::port::dicts::{dict_value, hashable, items_of, py_dict};
use turn_rs::port::{
    at, at_or, capitalize, commas, either, equal, general, int, items, known_case, number, py_int,
    py_str,
};

type R<T> = Result<T, String>;

const EDIT_ERROR: &str = "meshpipeline.application.card_form_edit.EditError";
const ROW_ERRORS: &str = "meshpipeline.application.card_form_edit.RowErrors";
const MAX_OPS: usize = 40;
const OPS: &str = "set add_limit remove_limit add_local_size remove_local_size tick_output";
/// `SETTINGS`: key|stage|label|the record's op|its field|unit|range (see [`range_of`]).
const SETTINGS: &str = "mesher|Mesher|Mesher||||
volume_mesher|Mesher|Volume mesher|volume_mesher|algorithm||
elements.kind|Elements|Element type|elements|kind||
elements.order|Elements|Order|elements|order||
size.base|Sizes|Base size|size|size_mm|mm|gt0
size.local|Sizes|Local size|size|size_mm|mm|gt0
growth|Sizes|Growth|growth|rate||gt1
refinement|Sizes|Automatic refinement|auto_refinement|on||
refinement.points_per_circle|Sizes|Elements round a circle|auto_refinement|points_per_circle||min1
refinement.through_thickness|Sizes|Elements through thin walls|auto_refinement|elements_through_thickness||min1
layers.count|Layers|Layers|layers|count||min0
layers.first|Layers|First layer|layers|first_mm|mm|gt0
layers.growth|Layers|Layer growth|layers|growth||gt1
layers.total|Layers|Total height|layers|total_mm|mm|gt0
flow.direction|Flow|Direction|flow|direction||
ground|Flow|On the ground|ground|on||
domain.upstream|Far field|Ahead|domain|upstream|mm|gt0
domain.downstream|Far field|Behind|domain|downstream|mm|gt0
domain.sides|Far field|Sides|domain|sides|mm|gt0
domain.top|Far field|Above|domain|top|mm|gt0
domain.bottom|Far field|Below|domain|bottom|mm|gt0";
/// `_FLOWS`: the ways a flow can run.
const FLOWS: [&str; 6] = ["+x", "-x", "+y", "-y", "+z", "-z"];
const PLACED: &str = "size.local refinement refinement.points_per_circle refinement.through_thickness layers.count \
    layers.first layers.growth layers.total";
/// `LIMITS`: metric|label|operator|unit (the ranges are in [`limit_range`]).
const LIMITS: &str = "min_quality|Min element shape|>=|
max_aspect_ratio|Max aspect ratio|<=|
max_growth|Max size ratio|<=|
max_skewness|Max skewness|<=|
max_non_ortho|Max non-orthogonality|<=|°
elements|Elements|~|";
const COUNT: &str = "elements";
const FILE_WORDS: &str =
    "inp|Abaqus / CalculiX .inp\nbdf|Nastran .bdf\ncdb|Ansys .cdb\nmsh|gmsh .msh
unv|I-DEAS universal .unv\nk|LS-DYNA .k\nmed|MED\ncgns|CGNS";
const OP_WORDS: &str = "<=|≤\n>=|≥\n<|<\n>|>\n==|=\n~|about";

// engineer/catalog.ENGINES: name|name_user_reads|purposes
const ENGINES: &str = "gmsh|gmsh|fea\nbodyfit|hex core|cfd\nsnappy|snappyHexMesh|cfd\ncfmesh|cfMesh|cfd\nvmtk|VMTK|cfd
netgen|Netgen|cfd\nshell|the shell mesher|fea";
// engineer/controls
const QUALITY_LIMITS: &str = "max_non_ortho max_skewness max_aspect_ratio min_quality max_growth";
const EXPORT_FORMATS: &str = "unv k med cgns";
const EXPORTS_BUILT: &str = "unv";
const FROM_CARD: &str = "card";
// engineer/routes/gmsh_fea
const MEASURED_LIMITS: &str = "min_quality max_aspect_ratio max_growth";
const DEFAULT_ORDER: i64 = 2;
const ELEMENT_KINDS: &str = "tetrahedra hexahedra hexahedra_by_splitting";
const VOLUME_MESHERS: &str = "delaunay frontal hxt";
const DEFAULT_VOLUME_MESHER: &str = "delaunay";
/// engineer/mesher_speed.json's quality rows as devtools/mesher_speed_bench wrote them: (class, Delaunay's and HXT's
/// [elements, elements outside the FEA limits, 1st-percentile minSICN]). tests/seed.rs holds this table to the file.
pub const SEED_QUALITY: [(&str, [f64; 3], [f64; 3]); 7] = [
    (
        "one_solid",
        [537471.0, 0.0, 0.3649],
        [494472.0, 0.0, 0.4109],
    ),
    (
        "sewn_faces",
        [537552.0, 0.0, 0.3637],
        [492971.0, 0.0, 0.4122],
    ),
    ("assembly", [576017.0, 0.0, 0.3741], [514446.0, 0.0, 0.4112]),
    (
        "one_solid",
        [603583.0, 0.0, 0.3696],
        [561975.0, 0.0, 0.4117],
    ),
    (
        "assembly",
        [1597095.0, 1.0, 0.3726],
        [1523910.0, 0.0, 0.4117],
    ),
    (
        "one_solid",
        [1023464.0, 0.0, 0.3711],
        [928022.0, 0.0, 0.4109],
    ),
    (
        "one_solid",
        [3903440.0, 0.0, 0.3719],
        [3505153.0, 0.0, 0.4117],
    ),
];
const HXT_OFF_LIMITS_PER_MILLION: f64 = 20.0;
const HXT_SICN_P1_DROP: f64 = 0.02;
// engines/bucket_files: DECKS, then FEA_MESH
const DECKS: &str = "mesh.inp mesh.bdf mesh.cdb mesh.unv mesh.msh";
// engines/cfd_exports: the flow engines, and each export's key|label (its words before " - " are shown)
const CFD_ENGINES: &str = "snappy cfmesh netgen vmtk snapgrid snappy_multiregion bodyfit";
const CFD_EXPORTS: &str =
    "export_openfoam_case|OpenFOAM case (.zip)\nexport_fluent|Ansys Fluent mesh (.msh)
export_ensight|EnSight case (.case) - not yet tested in EnSight";
// application/study_lead.LABELS: key|label|unit, and _UNITS
const LEAD_LABELS: &str =
    "cells|Cells|\nnodes|Nodes|\nworst_shape|Worst shape|\nunder_floor|Elements under the floor|
base_size_mm|Base size|mm\ngrowth|Growth|\nlayers|Layers|\nfirst_layer_mm|First layer|mm
size_min_mm|Smallest element|mm\nsize_median_mm|Median element|mm\nsize_max_mm|Largest element|mm
layer_cover_pct|Layer cover|%\ny_plus_est_max|y+ estimate|\ncad_gap_max_mm|Distance to the CAD|mm
cells_across_min|Cells across thin walls|";
const LEAD_UNITS: &str = "_mm|mm\n_pct|%\n_s|s\n_deg|°";

/// A table's rows: one per line, fields split by `|`.
fn rows<const N: usize>(table: &'static str) -> impl Iterator<Item = [&'static str; N]> {
    table.lines().map(|l| {
        let mut fields = l.split('|');
        std::array::from_fn(|_| fields.next().unwrap_or_default())
    })
}

/// The table's row for `key` (its first field).
fn row_for<const N: usize>(table: &'static str, key: &str) -> Option<[&'static str; N]> {
    rows(table).find(|r| r[0] == key)
}

/// `key in WORDS`, for a table of space-separated words.
fn among(words: &str, key: &str) -> bool {
    words.split(' ').any(|w| w == key)
}

/// A setting's range, as `SETTINGS` writes it.
fn range_of(code: &str) -> Option<Value> {
    match code {
        "gt0" => Some(json!({"gt": 0})),
        "gt1" => Some(json!({"gt": 1})),
        "min0" => Some(json!({"min": 0, "whole": true})),
        "min1" => Some(json!({"min": 1, "whole": true})),
        _ => None,
    }
}

fn limit_range(metric: &str) -> Value {
    match metric {
        "min_quality" => json!({"gt": 0, "max": 1}),
        "max_aspect_ratio" => json!({"min": 1}),
        "max_growth" => json!({"gt": 1}),
        "max_non_ortho" => json!({"gt": 0, "lt": 90}),
        COUNT => json!({"min": 1, "whole": true}),
        _ => json!({"gt": 0}),
    }
}

// ------------------------------------------------------------------------------------------------
// Python's values

/// The first surrogate, just past the last character of the Basic Multilingual Plane's first part.
const SURROGATE: u32 = 0xD7FF + 1;

/// Two strs in Python's order (by code point).
fn py_order(a: Option<&str>, b: Option<&str>) -> Ordering {
    let points = |s: Option<&str>| {
        s.unwrap_or_default()
            .chars()
            .map(point)
            .collect::<Vec<u32>>()
    };
    points(a).cmp(&points(b))
}

/// What a refused edit is: the card's own refusal (EditError), or any other Python error.
enum Fail {
    Edit(String),
    Py(String),
}

impl From<String> for Fail {
    fn from(e: String) -> Self {
        Self::Py(e)
    }
}

fn refuse<T>(why: impl Into<String>) -> Result<T, Fail> {
    Err(Fail::Edit(why.into()))
}

fn marker_of(v: &Value) -> Option<(&str, &Value)> {
    v.as_object().and_then(vocabulary_rs::port::marker)
}

fn truthy(v: &Value) -> bool {
    vocabulary_rs::port::truthy(v)
}

/// `isinstance(v, dict)`.
fn is_dict(v: &Value) -> bool {
    items_of(v).is_some()
}

/// `repr(v)`.
fn repr(v: &Value) -> R<String> {
    let list = py_str(&json!([v]))?;
    Ok(list[1..list.len() - 1].to_owned())
}

/// `repr(b)` of bytes.
fn bytes_repr(b: &[u8]) -> String {
    let quote = pick(b.contains(&b'\'') && !b.contains(&b'"'), '"', '\'');
    let mut out = format!("b{quote}");
    for &c in b {
        match c {
            b'\\' => out.push_str("\\\\"),
            b'\t' => out.push_str("\\t"),
            b'\n' => out.push_str("\\n"),
            b'\r' => out.push_str("\\r"),
            c if char::from(c) == quote => out.extend(['\\', quote]),
            0x20..=0x7e => out.push(char::from(c)),
            c => out.push_str(&format!("\\x{c:02x}")),
        }
    }
    out.push(quote);
    out
}

fn bytes_of(v: &Value) -> Option<Vec<u8>> {
    match marker_of(v)? {
        ("$bytes", Value::Array(a)) => a.iter().map(|b| u8::try_from(b.as_u64()?).ok()).collect(),
        _ => None,
    }
}

/// `str(v)`.
fn text(v: &Value) -> R<String> {
    if let Some(b) = bytes_of(v) {
        return Ok(bytes_repr(&b));
    }
    match marker_of(v) {
        Some(("$set", Value::Array(a))) if a.is_empty() => Ok("set()".into()),
        Some(("$set", Value::Array(a))) => {
            let all: R<Vec<String>> = a.iter().map(repr).collect();
            Ok(format!("{{{}}}", all?.join(", ")))
        }
        _ => py_str(v),
    }
}

/// `a if yes else b`, for two values already at hand.
fn pick<T>(yes: bool, a: T, b: T) -> T {
    if yes { a } else { b }
}

/// `str(v or "")`.
fn text_or_empty(v: &Value) -> R<String> {
    text_or(v, "")
}

/// `str.strip()`.
fn strip(s: &str) -> String {
    s.trim_matches(py_space).to_owned()
}

/// A float as the bindings carry it.
fn fv(x: f64) -> Value {
    if x.is_nan() {
        json!({"$num": "NaN"})
    } else if x.is_infinite() {
        json!({"$num": if x > 0.0 { "Infinity" } else { "-Infinity" }})
    } else if x == 0.0 && x.is_sign_negative() {
        json!({"$num": "-0"})
    } else {
        json!(x)
    }
}

/// `int(x)` of a finite float.
fn int_of(x: f64) -> R<Value> {
    Ok(int(&py_int(&fv(x))?))
}

/// `round(x, 6)`: the correctly rounded decimal, halves to even.
fn round6(x: f64) -> Value {
    fv(pick(
        x.is_finite(),
        format!("{x:.6}").parse().unwrap_or(x),
        x,
    ))
}

/// `v.get(key)`, Python's AttributeError for what is no dict.
fn get(v: &Value, key: &str) -> R<Value> {
    at(v, key)
}

/// `v[key]` with a str key.
fn item(v: &Value, key: &str) -> R<Value> {
    if let Some(pairs) = items_of(v) {
        return pairs
            .into_iter()
            .find(|(k, _)| k.as_str() == Some(key))
            .map(|(_, x)| x)
            .ok_or_else(|| format!("KeyError: {}", repr(&json!(key)).unwrap_or_default()));
    }
    Err(match type_name(v) {
        kind @ ("list" | "tuple") => {
            format!("TypeError: {kind} indices must be integers or slices, not str")
        }
        "str" => "TypeError: string indices must be integers, not 'str'".into(),
        "bytes" => "TypeError: byte indices must be integers or slices, not str".into(),
        kind => format!("TypeError: '{kind}' object is not subscriptable"),
    })
}

/// `key in v` for a dict, with its value.
fn found(v: &Value, key: &str) -> R<Option<Value>> {
    let pairs = items_of(v).ok_or_else(|| {
        format!(
            "AttributeError: '{}' object has no attribute 'get'",
            type_name(v)
        )
    })?;
    Ok(pairs
        .into_iter()
        .find(|(k, _)| k.as_str() == Some(key))
        .map(|(_, x)| x))
}

/// `v[key] = x` with a str key.
fn put(v: &mut Value, key: &str, x: Value) -> R<()> {
    let kind = type_name(v);
    if let Some(slot) = field_mut(v, key) {
        *slot = x;
        return Ok(());
    }
    let marker = marker_of(v).map(|(k, _)| k.to_owned());
    match (v, marker.as_deref()) {
        (Value::Object(m), Some(k @ ("$dict" | "$object"))) => match m.get_mut(k) {
            Some(Value::Array(p)) => p.push(json!([key, x])),
            Some(Value::Object(o)) => drop(o.insert(key.into(), x)),
            _ => {}
        },
        (Value::Object(m), None) => {
            m.insert(key.into(), x);
        }
        (Value::Array(_), _) => {
            return Err("TypeError: list indices must be integers or slices, not str".into());
        }
        _ => {
            return Err(format!(
                "TypeError: '{kind}' object does not support item assignment"
            ));
        }
    }
    Ok(())
}

/// `v[key]` to change in place (a dict's value).
fn field_mut<'a>(v: &'a mut Value, key: &str) -> Option<&'a mut Value> {
    let Value::Object(m) = v else { return None };
    match vocabulary_rs::port::marker(m).map(|(k, _)| k.to_owned()) {
        None => m.get_mut(key),
        Some(k) if k == "$object" => m.get_mut("$object")?.as_object_mut()?.get_mut(key),
        Some(k) if k == "$dict" => m
            .get_mut("$dict")?
            .as_array_mut()?
            .iter_mut()
            .find(|p| p.get(0).and_then(Value::as_str) == Some(key))?
            .get_mut(1),
        Some(_) => None,
    }
}

/// The `i`th item of `form[key]` (a list or a tuple), to change in place.
fn row_mut<'a>(form: &'a mut Value, key: &str, i: usize) -> R<&'a mut Value> {
    let seq = field_mut(form, key).and_then(|v| match v {
        Value::Array(a) => Some(a),
        Value::Object(m) if m.len() == 1 => match m.get_mut("$tuple") {
            Some(Value::Array(a)) => Some(a),
            _ => None,
        },
        _ => None,
    });
    // INFALLIBLE: the row was read from this very list a moment before
    seq.and_then(|a| a.get_mut(i))
        .ok_or_else(|| format!("SystemError: {key}[{i}] is gone"))
}

/// `form[key].append(x)`.
fn append(form: &mut Value, key: &str, x: Value) -> R<()> {
    let have = item(form, key)?;
    match field_mut(form, key) {
        Some(Value::Array(a)) => {
            a.push(x);
            Ok(())
        }
        _ => Err(format!(
            "AttributeError: '{}' object has no attribute 'append'",
            type_name(&have)
        )),
    }
}

/// `form[key]` without its `i`th item, as a list.
fn without(form: &mut Value, key: &str, i: usize) -> R<()> {
    let mut rest = iterate(&item(form, key)?)?;
    rest.remove(i);
    put(form, key, Value::Array(rest))
}

/// `list(v)`.
fn list_of(v: &Value) -> R<Value> {
    Ok(Value::Array(iterate(v)?))
}

/// `v or {}`.
fn or_dict(v: Option<Value>) -> Value {
    v.filter(truthy).unwrap_or_else(|| json!({}))
}

/// `_num`: a finite float of `v`, None for a bool or what `float()` refuses.
fn num(v: &Value) -> R<Option<f64>> {
    if type_name(v) == "bool" {
        return Ok(None);
    }
    let got = match bytes_of(v) {
        Some(b) => String::from_utf8(b)
            .ok()
            .filter(|t| t.is_ascii())
            .and_then(|t| float(&json!(t))),
        None => float_caught(v)?,
    };
    Ok(got.filter(|x| x.is_finite()))
}

/// `_clean`: a whole float as an int.
fn clean(x: &Value) -> Value {
    if type_name(x) == "float"
        && let Some(f) = float(x).filter(|f| f.fract() == 0.0 && f.abs() < 1e15)
    {
        return json!(f as i64);
    }
    x.clone()
}

/// A float written as Python's `float.__repr__`, for JSON.
fn float_json(v: &Value) -> R<String> {
    Ok(match repr(v)?.as_str() {
        "nan" => "NaN".into(),
        "inf" => "Infinity".into(),
        "-inf" => "-Infinity".into(),
        other => other.to_owned(),
    })
}

/// A str as `json.dumps` writes it (ASCII only).
fn json_str(s: &str) -> String {
    let mut out = String::new();
    for c in serde_json::to_string(s).unwrap_or_default().chars() {
        match point(c) {
            0..=0x7f => out.push(c),
            p @ SURROGATE..=0xDFFF => out.push_str(&format!("\\u{p:04x}")),
            _ => c
                .encode_utf16(&mut [0u16; 2])
                .iter()
                .for_each(|u| out.push_str(&format!("\\u{u:04x}"))),
        }
    }
    out
}

/// `a < b` for two dict keys.
fn less(a: &Value, b: &Value) -> R<bool> {
    let (ta, tb) = (type_name(a), type_name(b));
    let numeric = |t: &str| matches!(t, "int" | "float" | "bool");
    if numeric(ta) && numeric(tb) {
        if ta != "float" && tb != "float" {
            return Ok(py_int(a)? < py_int(b)?);
        }
        return Ok(number(a)? < number(b)?);
    }
    match (ta, tb) {
        ("str", "str") => Ok(py_order(a.as_str(), b.as_str()).is_lt()),
        ("bytes", "bytes") => Ok(bytes_of(a) < bytes_of(b)),
        ("tuple", "tuple") => {
            let (x, y) = (iterate(a)?, iterate(b)?);
            match x.iter().zip(&y).position(|(p, q)| !equal(p, q)) {
                Some(i) => less(&x[i], &y[i]),
                None => Ok(x.len() < y.len()),
            }
        }
        _ => Err(format!(
            "TypeError: '<' not supported between instances of '{ta}' and '{tb}'"
        )),
    }
}

/// `sorted(items)` of a dict's items, as CPython's list sort takes a short list (a run, then binary insertion).
fn sort_items(xs: &mut Vec<(Value, Value)>) -> R<()> {
    let n = xs.len();
    if n < 2 {
        return Ok(());
    }
    let mut run = 2;
    if less(&xs[1].0, &xs[0].0)? {
        while run < n && less(&xs[run].0, &xs[run - 1].0)? {
            run += 1;
        }
        xs[..run].reverse();
    } else {
        while run < n && !less(&xs[run].0, &xs[run - 1].0)? {
            run += 1;
        }
    }
    for start in run..n {
        let (mut lo, mut hi) = (0, start);
        while lo < hi {
            let mid = lo + (hi - lo) / 2;
            if less(&xs[start].0, &xs[mid].0)? {
                hi = mid;
            } else {
                lo = mid + 1;
            }
        }
        let x = xs.remove(start);
        xs.insert(lo, x);
    }
    Ok(())
}

/// `json.dumps(v, sort_keys=True)`, with `default=str` when `lenient`.
fn dumps(v: &Value, lenient: bool) -> R<String> {
    let seq = |a: &[Value]| -> R<String> {
        let all: R<Vec<String>> = a.iter().map(|x| dumps(x, lenient)).collect();
        Ok(format!("[{}]", all?.join(", ")))
    };
    match (marker_of(v), v) {
        (None, Value::Null) => Ok("null".into()),
        (None, Value::Bool(b)) => Ok(b.to_string()),
        (None, Value::String(s)) => Ok(json_str(s)),
        (None, Value::Array(a)) | (Some(("$tuple", Value::Array(a))), _) => seq(a),
        _ if type_name(v) == "float" => float_json(v),
        _ if type_name(v) == "int" => repr(v),
        _ => match items_of(v) {
            Some(mut pairs) => {
                if pairs.is_empty() {
                    return Ok("{}".into());
                }
                sort_items(&mut pairs)?;
                let mut out = Vec::new();
                for (k, x) in pairs {
                    let key = match type_name(&k) {
                        "str" => k.as_str().unwrap_or_default().to_owned(),
                        "float" => float_json(&k)?,
                        "bool" | "NoneType" => dumps(&k, false)?,
                        "int" => repr(&k)?,
                        kind => {
                            return Err(format!(
                                "TypeError: keys must be str, int, float, bool or None, not {kind}"
                            ));
                        }
                    };
                    out.push(format!("{}: {}", json_str(&key), dumps(&x, lenient)?));
                }
                Ok(format!("{{{}}}", out.join(", ")))
            }
            None if lenient => Ok(json_str(&text(v)?)),
            None => Err(format!(
                "TypeError: Object of type {} is not JSON serializable",
                type_name(v)
            )),
        },
    }
}

/// `_where_key`.
fn where_key(wh: &Value) -> R<String> {
    dumps(wh, true)
}

/// `a == b` with a str.
fn is(v: &Value, s: &str) -> bool {
    v.as_str() == Some(s)
}

// ------------------------------------------------------------------------------------------------
// the rows

/// Port of `effective`: the commands that build, each kind on the same places only once, in the order last set.
fn commands(controls: &Value) -> R<Vec<Value>> {
    let mut seen: Vec<(String, Value)> = Vec::new();
    for c in items(controls)? {
        if !is_dict(&c) || !truthy(&get(&c, "op")?) {
            continue;
        }
        let key = dumps(&json!([get(&c, "op")?, get(&c, "where")?]), true)?;
        seen.retain(|(k, _)| *k != key);
        seen.push((key, c));
    }
    Ok(seen.into_iter().map(|(_, c)| c).collect())
}

/// `_last`.
fn last(controls: &[Value], op: &str, wh: &Value, any_where: bool) -> R<Option<Value>> {
    for c in controls.iter().rev() {
        if is(&get(c, "op")?, op) && (any_where || where_key(&get(c, "where")?)? == where_key(wh)?)
        {
            return Ok(Some(c.clone()));
        }
    }
    Ok(None)
}

/// `_group_names`: the places' key -> the group's name, as a dict.
fn group_names(controls: &Value) -> R<Value> {
    let mut names = Map::new();
    for c in items(controls)? {
        if !(is_dict(&c) && is(&get(&c, "op")?, "group") && truthy(&get(&c, "name")?)) {
            continue;
        }
        let mut places: Vec<String> = Vec::new();
        for field in ["faces", "parts"] {
            let these = get(&c, field)?;
            if !truthy(&these) {
                continue;
            }
            let unpacked = iterate(&these).map_err(|_| {
                format!(
                    "TypeError: Value after * must be an iterable, not {}",
                    type_name(&these)
                )
            })?;
            for p in unpacked {
                places.push(text(&p)?);
            }
        }
        places.sort_by(|a, b| py_order(Some(a), Some(b)));
        names.insert(where_key(&json!(places))?, json!(text(&item(&c, "name")?)?));
    }
    Ok(Value::Object(names))
}

/// Port of `place_words`.
fn place(wh: &Value, names: &Value) -> R<Value> {
    let all: Vec<Value> = match wh {
        Value::Array(a) => a.clone(),
        _ if truthy(wh) => vec![wh.clone()],
        _ => Vec::new(),
    };
    if all.len() == 1 && is(&all[0], "all") {
        return Ok(json!("Whole part"));
    }
    if let Some(strs) = all.iter().map(Value::as_str).collect::<Option<Vec<&str>>>() {
        let mut sorted = strs.clone();
        sorted.sort_by(|a, b| py_order(Some(a), Some(b)));
        let named = at_or(names, &where_key(&json!(sorted))?)?;
        if truthy(&named) {
            return Ok(named);
        }
        return Ok(json!(strs.join(", ")));
    }
    Ok(json!(pick(
        all.len() == 1,
        "A region".to_owned(),
        format!("{} regions", all.len())
    )))
}

fn place_text(wh: &Value, names: &Value) -> R<String> {
    text(&place(wh, names)?)
}

fn choice(value: Value, label: &str) -> Value {
    json!({"value": value, "label": label})
}

/// `_setting`'s row with neither choices nor places: its range, if the setting has one.
fn setting(key: &str, value: &Value, editable: bool) -> R<Value> {
    let [_, stage, label, _, _, unit, rng] = row_for(SETTINGS, key)
        .ok_or_else(|| format!("KeyError: {}", repr(&json!(key)).unwrap_or_default()))?;
    let row = json!({"stage": stage, "key": key, "label": label, "value": clean(value), "unit": unit,
                     "editable": editable});
    Ok(match (row, range_of(rng)) {
        (Value::Object(mut m), Some(r)) => {
            m.insert("range".into(), r);
            Value::Object(m)
        }
        (row, _) => row,
    })
}

/// The row with its `allowed` choices (and so no range).
fn chosen(mut row: Value, allowed: Vec<Value>) -> Value {
    if let Value::Object(m) = &mut row {
        m.shift_remove("range");
        m.insert("allowed".into(), Value::Array(allowed));
    }
    row
}

/// The row with the places it is set on (none when `wh` is None).
fn placed(mut row: Value, wh: &Value, at: &str, removable: bool) -> R<Value> {
    if !wh.is_null() {
        row["where"] = list_of(wh)?;
        row["place"] = json!(at);
    }
    if removable {
        row["removable"] = json!(true);
    }
    Ok(row)
}

/// `_limit`.
fn limit(metric: &str, value: &Value, removable: bool, label: &str, op: &str, unit: &str) -> Value {
    let spec = row_for::<4>(LIMITS, metric);
    let label = pick(label.is_empty(), spec.map_or(metric, |s| s[1]), label);
    let op = pick(op.is_empty(), spec.map_or("<=", |s| s[2]), op);
    let unit = match spec {
        Some(s) if unit.is_empty() => s[3],
        _ => unit,
    };
    json!({"metric": metric, "label": label, "op": op, "value": clean(value), "unit": unit, "removable": removable})
}

/// `_limit_choice`.
fn limit_choice(metric: &str) -> Value {
    let [_, label, op, unit] = row_for(LIMITS, metric).unwrap_or([metric; 4]);
    json!({"metric": metric, "label": label, "op": op, "unit": unit, "range": limit_range(metric)})
}

/// `_outputs`: the files the build writes.
fn outputs(engine: &str, controls: &[Value]) -> R<Vec<Value>> {
    let words =
        |f: &str| row_for::<2>(FILE_WORDS, f).map_or_else(|| format!(".{f}"), |w| w[1].to_owned());
    let file = |f: &str, ticked: bool, editable: bool| json!({"format": f, "label": words(f), "ticked": ticked, "editable": editable});
    if engine == "gmsh" {
        let mut fixed: Vec<&str> = Vec::new();
        for f in DECKS.split(' ') {
            let suffix = f.rsplit_once('.').map_or("", |(_, s)| s);
            if !fixed.contains(&suffix) && !among(EXPORT_FORMATS, suffix) {
                fixed.push(suffix);
            }
        }
        let ex = or_dict(last(controls, "exports", &Value::Null, true)?);
        let mut ticked = Vec::new();
        for f in items(&get(&ex, "formats")?)? {
            ticked.push(lower(&text(&f)?));
        }
        let mut out: Vec<Value> = fixed.iter().map(|f| file(f, true, false)).collect();
        out.extend(
            EXPORTS_BUILT
                .split(' ')
                .map(|f| file(f, ticked.iter().any(|t| t == f), true)),
        );
        return Ok(out);
    }
    if !among(CFD_ENGINES, engine) {
        return Ok(Vec::new());
    }
    let left = leave_out(&or_dict(last(controls, "exports", &Value::Null, true)?))?;
    let shown = |label: &'static str| label.split(" - ").next().unwrap_or_default();
    Ok(rows::<2>(CFD_EXPORTS)
        .map(|[key, label]| json!({"format": key, "label": shown(label), "ticked": !left.iter().any(|v| is(v, key)), "editable": true}))
        .collect())
}

/// `set(ex.get("leave_out") or [])`: the flow downloads an `exports` command leaves out.
fn leave_out(ex: &Value) -> R<Vec<Value>> {
    let v = get(ex, "leave_out")?;
    let all = if truthy(&v) { iterate(&v)? } else { Vec::new() };
    all.iter().try_for_each(hashable)?;
    Ok(all)
}

/// `str(v or default)`.
fn text_or(v: &Value, default: &str) -> R<String> {
    if truthy(v) {
        text(v)
    } else {
        Ok(default.into())
    }
}

/// `int(n or 0)` of a float.
fn int_or0(n: f64) -> R<Value> {
    if n == 0.0 { Ok(json!(0)) } else { int_of(n) }
}

/// `default_mesher(facts)` of engineer/routes/gmsh_fea: HXT where the seed measured it keeping Delaunay's quality on
/// this kind of part, else DEFAULT_VOLUME_MESHER (also when anything fails: it never raises).
fn default_mesher(facts: &Value) -> &'static str {
    let facts = if is_dict(facts) {
        facts.clone()
    } else {
        json!({})
    };
    match part_class(&facts) {
        Ok(cls) if hxt_keeps_quality(cls) => "hxt",
        _ => DEFAULT_VOLUME_MESHER,
    }
}

/// `part_class` of engineer/mesher_speed: sewn from loose faces, an assembly of two or more bodies, or one solid.
fn part_class(f: &Value) -> R<&'static str> {
    let got = get(f, "loaded")?;
    let loaded = if is_dict(&got) { got } else { json!({}) };
    if truthy(&get(&loaded, "solid_from_faces")?) {
        return Ok("sewn_faces");
    }
    let vols = get(&loaded, "volumes")?;
    if type_name(&vols) == "int" && py_int(&vols)? >= BigInt::from(2) {
        return Ok("assembly");
    }
    let parts = get(f, "parts")?;
    let many = truthy(&parts) && iterate(&parts)?.len() >= 2;
    Ok(if many { "assembly" } else { "one_solid" })
}

/// `hxt_keeps_quality(seed(), cls)[0]` of engineer/mesher_speed: on every benchmarked part of this class (of every
/// part when it has none of it), HXT made at most HXT_OFF_LIMITS_PER_MILLION more elements outside the limits per
/// million and its 1st-percentile minSICN is at most HXT_SICN_P1_DROP lower. No row at all: not offered.
fn hxt_keeps_quality(cls: &str) -> bool {
    let mine: Vec<_> = SEED_QUALITY.iter().filter(|r| r.0 == cls).collect();
    let mine = if mine.is_empty() {
        SEED_QUALITY.iter().collect()
    } else {
        mine
    };
    let per_m = |q: &[f64; 3]| 1e6 * q[1] / q[0];
    let keeps = |d: &[f64; 3], h: &[f64; 3]| {
        let p1 = d[2].is_finite() && d[2] > 0.0;
        d[0] == 0.0
            || h[0] != 0.0
                && per_m(h) - per_m(d) <= HXT_OFF_LIMITS_PER_MILLION
                && !(p1 && h[2] < d[2] - HXT_SICN_P1_DROP)
    };
    !mine.is_empty() && mine.iter().all(|(_, d, h)| keeps(d, h))
}

/// The form's rows from Opus's record.
fn plan(s: &Value, purpose: &str, facts: &Value) -> R<Value> {
    let purpose = pick(purpose.starts_with("cfd"), "cfd", "fea");
    let engine = text_or_empty(&get(s, "engine")?)?;
    let ctl = commands(&get(s, "controls")?)?;
    let names = group_names(&get(s, "controls")?)?;
    let engines = rows::<3>(ENGINES).filter(|e| e[2] == purpose);
    let engines =
        engines.map(|[n, shown, _]| choice(json!(n), if shown.is_empty() { n } else { shown }));
    let mut settings = vec![chosen(
        setting("mesher", &json!(engine), true)?,
        engines.collect(),
    )];
    let text_goal = strip(&text_or_empty(&get(s, "card_plan")?)?);
    let mut form = json!({"version": 1, "goal": {"analysis": purpose, "text": text_goal}, "settings": [],
                          "limits": [], "limit_choices": [], "add_local_size": false, "variables": [], "outputs": []});
    if engine == "shell" {
        form["settings"] = Value::Array(settings);
        return Ok(form);
    }
    let el = or_dict(last(&ctl, "elements", &Value::Null, true)?);
    if engine == "gmsh" {
        let vm = or_dict(last(&ctl, "volume_mesher", &Value::Null, true)?);
        let algorithm = get(&vm, "algorithm")?;
        let algorithm = json!(if truthy(&algorithm) {
            text(&algorithm)?
        } else {
            default_mesher(facts).into()
        });
        let shown = |k: &str| pick(k == "hxt", "HXT".into(), capitalize(k));
        let meshers = VOLUME_MESHERS
            .split(' ')
            .map(|k| choice(json!(k), &shown(k)))
            .collect();
        settings.push(chosen(setting("volume_mesher", &algorithm, true)?, meshers));
        let first = ELEMENT_KINDS.split(' ').next().unwrap_or_default();
        let kind = json!(text_or(&get(&el, "kind")?, first)?);
        let kinds = ELEMENT_KINDS
            .split(' ')
            .map(|k| choice(json!(k), &capitalize(&k.replace('_', " "))));
        settings.push(chosen(
            setting("elements.kind", &kind, true)?,
            kinds.collect(),
        ));
        let order = match num(&get(&el, "order")?)? {
            Some(n) if n != 0.0 => int_of(n)?,
            _ => json!(DEFAULT_ORDER),
        };
        let orders = vec![choice(json!(1), "Linear"), choice(json!(2), "Quadratic")];
        settings.push(chosen(setting("elements.order", &order, true)?, orders));
    } else if truthy(&get(&el, "kind")?) {
        let kind = json!(text(&item(&el, "kind")?)?);
        settings.push(setting("elements.kind", &kind, false)?);
    }
    for c in &ctl {
        let (op, wh) = (get(c, "op")?, get(c, "where")?);
        if is(&op, "size")
            && let Some(n) = num(&get(c, "size_mm")?)?
        {
            if wh
                .as_array()
                .is_some_and(|a| a.len() == 1 && is(&a[0], "all"))
            {
                settings.push(setting("size.base", &fv(n), true)?);
            } else {
                let at = place_text(&wh, &names)?;
                settings.push(placed(
                    setting("size.local", &fv(n), true)?,
                    &wh,
                    &at,
                    true,
                )?);
            }
        } else if is(&op, "growth")
            && let Some(n) = num(&get(c, "rate")?)?
        {
            settings.push(setting("growth", &fv(n), true)?);
        } else if is(&op, "auto_refinement") && type_name(&get(c, "on")?) == "bool" {
            let w = pick(truthy(&wh), wh.clone(), json!(["all"]));
            let at = place_text(&w, &names)?;
            let on_off = vec![choice(json!(true), "On"), choice(json!(false), "Off")];
            let on = chosen(setting("refinement", &item(c, "on")?, true)?, on_off);
            settings.push(placed(on, &w, &at, false)?);
            for (key, field) in [
                ("refinement.points_per_circle", "points_per_circle"),
                ("refinement.through_thickness", "elements_through_thickness"),
            ] {
                if let Some(n) = num(&get(c, field)?)? {
                    let at = place_text(&w, &names)?;
                    settings.push(placed(setting(key, &int_or0(n)?, true)?, &w, &at, false)?);
                }
            }
        } else if is(&op, "layers") && num(&get(c, "count")?)?.is_some() {
            for key in [
                "layers.count",
                "layers.first",
                "layers.growth",
                "layers.total",
            ] {
                let field = row_for::<7>(SETTINGS, key).map_or("", |s| s[4]);
                if let Some(v) = num(&get(c, field)?)? {
                    let at = place_text(&wh, &names)?;
                    let v = pick(key == "layers.count", int_of(v)?, fv(v));
                    settings.push(placed(setting(key, &v, true)?, &wh, &at, false)?);
                }
            }
        } else if is(&op, "flow")
            && let Some(d) = get(c, "direction")?.as_str().filter(|d| FLOWS.contains(d))
        {
            let ways = FLOWS.map(|w| choice(json!(w), &w.replace('-', "−")));
            settings.push(chosen(
                setting("flow.direction", &json!(d), true)?,
                ways.into(),
            ));
        } else if is(&op, "ground") && truthy(&get(c, "up")?) {
            let on = found(c, "on")?.is_none_or(|v| truthy(&v));
            let yes_no = vec![choice(json!(true), "Yes"), choice(json!(false), "No")];
            settings.push(chosen(setting("ground", &json!(on), true)?, yes_no));
        } else if is(&op, "domain") {
            let unit = pick(is(&get(c, "unit")?, "lengths"), "body lengths", "mm");
            for [key, _, _, _, field, _, _] in
                rows::<7>(SETTINGS).filter(|r| r[0].starts_with("domain."))
            {
                if let Some(n) = num(&get(c, field)?)? {
                    let mut row = setting(key, &fv(n), true)?;
                    row["unit"] = json!(unit);
                    settings.push(row);
                }
            }
        }
    }
    let quality = pick(engine == "gmsh", MEASURED_LIMITS, QUALITY_LIMITS);
    let mut metrics: Vec<&str> = quality
        .split(' ')
        .filter(|k| row_for::<4>(LIMITS, k).is_some())
        .collect();
    metrics.push(COUNT);
    let ql = or_dict(last(&ctl, "quality_limits", &Value::Null, true)?);
    let mut limits = Vec::new();
    for [k, ..] in rows::<4>(LIMITS) {
        if k != COUNT
            && let Some(n) = num(&get(&ql, k)?)?
        {
            limits.push(limit(k, &fv(n), true, "", "", ""));
        }
    }
    let ct = or_dict(last(&ctl, "count_target", &Value::Null, true)?);
    if let Some(n) = num(&get(&ct, "elements")?)? {
        limits.push(limit(COUNT, &int_or0(n)?, true, "", "", ""));
    }
    let offered = metrics
        .iter()
        .filter(|m| !limits.iter().any(|l| is(&l["metric"], m)));
    form["limit_choices"] = Value::Array(offered.map(|m| limit_choice(m)).collect());
    form["settings"] = Value::Array(settings);
    form["limits"] = Value::Array(limits);
    form["add_local_size"] = json!(true);
    form["outputs"] = Value::Array(outputs(&engine, &ctl)?);
    finish_in(&mut form)?;
    Ok(form)
}

/// A settings row's id (`setting_id`): the key itself when it is not a placed one or names no places.
fn row_id(key: &Value, wh: &Value) -> R<Value> {
    let Some(k) = key.as_str().filter(|k| among(PLACED, k)) else {
        return Ok(key.clone());
    };
    if wh.is_null() {
        return Ok(key.clone());
    }
    let all = match wh {
        Value::Array(a) => a.clone(),
        _ => vec![wh.clone()],
    };
    let mut parts = Vec::new();
    for w in &all {
        parts.push(match w.as_str() {
            Some(s) => s.to_owned(),
            None => dumps(w, false)?,
        });
    }
    Ok(json!(format!("{k}@{}", parts.join(","))))
}

/// `saved[key] = x`.
fn save_as(saved: &mut Vec<(Value, Value)>, key: Value, x: Value) -> R<()> {
    hashable(&key)?;
    match saved.iter_mut().find(|(k, _)| equal(k, &key)) {
        Some(slot) => slot.1 = x,
        None => saved.push((key, x)),
    }
    Ok(())
}

/// Port of `finish`: every row's id and the saved values, in place.
fn finish_in(form: &mut Value) -> R<()> {
    let mut saved: Vec<(Value, Value)> = Vec::new();
    for (i, r) in items(&get(form, "settings")?)?.iter().enumerate() {
        let id = row_id(&item(r, "key")?, &get(r, "where")?)?;
        put(row_mut(form, "settings", i)?, "id", id.clone())?;
        save_as(&mut saved, id, get(r, "value")?)?;
    }
    let tagged: [(&str, &str, &str); 3] = [
        ("limits", "limit:", "metric"),
        ("outputs", "output:", "format"),
        ("variables", "var:", "name"),
    ];
    for (list, prefix, field) in tagged {
        for (i, x) in items(&get(form, list)?)?.iter().enumerate() {
            let id = json!(format!("{prefix}{}", text(&item(x, field)?)?));
            put(row_mut(form, list, i)?, "id", id.clone())?;
            let value = match list {
                "limits" => get(x, "value")?,
                "outputs" => json!(truthy(&get(x, "ticked")?)),
                _ => json!([get(x, "from")?, get(x, "to")?, get(x, "count")?]),
            };
            save_as(&mut saved, id, value)?;
        }
    }
    put(form, "saved", dict_value(saved))
}

/// `study_lead.label`: (label, unit) of a fact key.
fn lead_label(field: &str) -> (String, String) {
    if let Some([_, label, unit]) = row_for(LEAD_LABELS, field) {
        return (label.into(), unit.into());
    }
    let (mut unit, mut name) = ("", field);
    for [suffix, u] in rows(LEAD_UNITS) {
        if let Some(stem) = name.strip_suffix(suffix) {
            (unit, name) = (u, stem);
            break;
        }
    }
    let words = strip(&name.replace('_', " "));
    let mut chars = words.chars();
    let Some(first) = chars.next() else {
        return (field.into(), unit.into());
    };
    let upper = known_case(first, first.to_uppercase().collect());
    (format!("{upper}{}", chars.as_str()), unit.into())
}

// ------------------------------------------------------------------------------------------------
// the edit ops

/// A range's bound: its key, whether a value fails it, and the words when it does.
type Check = (&'static str, fn(f64, f64) -> bool, &'static str);

/// `_in_range`.
fn in_range(rng: &Value, v: &Value, what: &str) -> Result<Value, Fail> {
    let Some(n) = num(v)? else {
        return refuse(format!("{what} needs a number."));
    };
    if truthy(&get(rng, "whole")?) && n.fract() != 0.0 {
        return refuse(format!("{what} is a whole number."));
    }
    let checks: [Check; 4] = [
        (
            "gt",
            |n, b| n.partial_cmp(&b) != Some(Ordering::Greater),
            "must be above",
        ),
        ("min", |n, b| n < b, "must be at least"),
        (
            "lt",
            |n, b| n.partial_cmp(&b) != Some(Ordering::Less),
            "must be below",
        ),
        ("max", |n, b| n > b, "must be at most"),
    ];
    for (key, fails, words) in checks {
        if get(rng, key)?.is_null() {
            continue;
        }
        let bound = number(&item(rng, key)?)?;
        if fails(n, bound) {
            return refuse(format!("{what} {words} {}.", text(&clean(&fv(bound)))?));
        }
    }
    Ok(pick(truthy(&get(rng, "whole")?), int_of(n)?, clean(&fv(n))))
}

/// `_value`: `v` as the row takes it.
fn value_for(row: &Value, v: &Value, what: &str) -> Result<Value, Fail> {
    let allowed = get(row, "allowed")?;
    if allowed.is_null() {
        let rng = get(row, "range")?;
        return in_range(&or_dict(Some(rng)), v, what);
    }
    let kind = type_name(v);
    for c in iterate(&allowed)? {
        let cv = get(&c, "value")?;
        let cv_kind = type_name(&cv);
        if cv_kind == "bool" || kind == "bool" {
            if cv_kind == "bool" && kind == "bool" && cv == *v {
                return Ok(cv);
            }
        } else if matches!(cv_kind, "int" | "float")
            && let Some(n) = num(v)?
            && number(&cv)? == n
        {
            return Ok(cv);
        } else if equal(&cv, v) {
            return Ok(cv);
        }
    }
    let mut labels = Vec::new();
    for c in iterate(&allowed)? {
        labels.push(text(&get(&c, "label")?)?);
    }
    refuse(format!("{what} is one of: {}.", labels.join(", ")))
}

/// `_places`: the faces, parts or edges a size goes on, each once.
fn places(wh: &Value) -> Result<Vec<Value>, Fail> {
    let place_like = |s: &str| {
        let body = s.strip_suffix('\n').unwrap_or(s);
        let mut cs = body.chars();
        matches!(cs.next(), Some('F' | 'P' | 'E'))
            && !cs.as_str().is_empty()
            && cs.all(|c| digit(c).is_some())
    };
    let ok = match wh {
        Value::Array(a) => {
            !a.is_empty() && a.len() <= 200 && a.iter().all(|w| w.as_str().is_some_and(place_like))
        }
        _ => false,
    };
    let Some(a) = wh.as_array().filter(|_| ok) else {
        return refuse("Pick the faces, parts or edges the size goes on.");
    };
    let mut out: Vec<Value> = Vec::new();
    for w in a {
        if !out.contains(w) {
            out.push(w.clone());
        }
    }
    Ok(out)
}

/// `_said_value`.
fn said_value(v: &Value, unit: &str) -> R<String> {
    let txt = match type_name(v) {
        "bool" => return Ok((if truthy(v) { "on" } else { "off" }).into()),
        "int" => {
            let n = py_int(v)?;
            pick(n.abs() >= BigInt::from(10000), commas(&n), general(v)?)
        }
        "float" => general(v)?,
        _ => text(v)?,
    };
    Ok(strip(&format!("{txt} {unit}")))
}

/// `_choice_label`.
fn choice_label(row: &Value, v: &Value) -> R<String> {
    for c in items(&get(row, "allowed")?)? {
        let cv = get(&c, "value")?;
        if equal(&cv, v) && type_name(&get(&c, "value")?) == type_name(v) {
            return text(&get(&c, "label")?);
        }
    }
    said_value(v, &text_or_empty(&get(row, "unit")?)?)
}

/// `_row_of`: the settings row's place in the list.
fn row_of(form: &Value, key: &str, wh: &Value) -> R<Option<(usize, Value)>> {
    for (i, r) in items(&get(form, "settings")?)?.into_iter().enumerate() {
        if is(&get(&r, "key")?, key)
            && (!among(PLACED, key) || where_key(&get(&r, "where")?)? == where_key(wh)?)
        {
            return Ok(Some((i, r)));
        }
    }
    Ok(None)
}

/// `_check_op`.
fn check_op(op: &Value) -> Result<String, Fail> {
    let name = if is_dict(op) {
        get(op, "op")?
    } else {
        Value::Null
    };
    match name.as_str().filter(|n| among(OPS, n)) {
        Some(n) if is_dict(op) => Ok(n.to_owned()),
        _ => refuse("That change is not one the card takes."),
    }
}

/// `_op_row_id`.
fn op_row_id(op: &Value) -> R<String> {
    if !is_dict(op) {
        return Ok(String::new());
    }
    let name = get(op, "op")?;
    let id = match name.as_str() {
        Some("set") => row_id(&json!(text_or_empty(&get(op, "key")?)?), &get(op, "where")?)?,
        Some("add_local_size" | "remove_local_size") => {
            row_id(&json!("size.local"), &get(op, "where")?)?
        }
        Some("add_limit" | "remove_limit") => {
            json!(format!("limit:{}", text(&get(op, "metric")?)?))
        }
        Some("tick_output") => json!(format!("output:{}", text(&get(op, "format")?)?)),
        _ => json!(""),
    };
    text(&id)
}

/// `str + str`, Python's TypeError when the left is no str.
fn concat(left: &Value, right: &str) -> R<String> {
    match (left.as_str(), type_name(left)) {
        (Some(s), _) => Ok(format!("{s}{right}")),
        (None, kind @ ("list" | "tuple")) => Err(format!(
            "TypeError: can only concatenate {kind} (not \"str\") to {kind}"
        )),
        (None, "bytes") => Err("TypeError: can't concat str to bytes".into()),
        (None, kind) => Err(format!(
            "TypeError: unsupported operand type(s) for +: '{kind}' and 'str'"
        )),
    }
}

/// `_set`.
fn set_op(form: &mut Value, op: &mut Value) -> Result<String, Fail> {
    let key = text_or_empty(&get(op, "key")?)?;
    let wh = get(op, "where")?;
    if row_for::<7>(SETTINGS, &key).is_none() {
        return refuse("That setting is not on the card.");
    }
    let Some((i, row)) = row_of(form, &key, &wh)? else {
        return refuse("That setting is not on the card.");
    };
    if !truthy(&get(&row, "editable")?) {
        return refuse(format!(
            "{} can't be changed on the card.",
            text(&item(&row, "label")?)?
        ));
    }
    let label = item(&row, "label")?;
    let at = get(&row, "place")?;
    let on = if truthy(&at) && !is(&at, "Whole part") {
        format!(" on {}", text(&item(&row, "place")?)?)
    } else {
        String::new()
    };
    let what = concat(&label, &on)?;
    let v = value_for(&row, &get(op, "value")?, &what)?;
    put(op, "value", v.clone())?;
    if among(PLACED, &key) {
        put(
            op,
            "where",
            list_of(&or_dict(Some(get(&row, "where")?)).clone())?,
        )?;
    }
    let was = get(&row, "value")?;
    put(row_mut(form, "settings", i)?, "value", v.clone())?;
    Ok(format!(
        "{what}: {} → {}",
        choice_label(&row, &was)?,
        choice_label(&row, &v)?
    ))
}

/// `_limit_spec`.
fn limit_spec(form: &Value, metric: &str) -> R<Option<Value>> {
    for list in ["limits", "limit_choices"] {
        for x in items(&get(form, list)?)? {
            if is(&get(&x, "metric")?, metric) {
                return Ok(Some(x));
            }
        }
    }
    Ok(None)
}

/// `_add_limit`.
fn add_limit(form: &mut Value, op: &mut Value) -> Result<String, Fail> {
    let metric = text_or_empty(&get(op, "metric")?)?;
    let Some(spec) = limit_spec(form, &metric)? else {
        return refuse("That limit is not one this card offers.");
    };
    let rng = get(&spec, "range")?;
    let rng = match row_for::<4>(LIMITS, &metric) {
        _ if truthy(&rng) => rng,
        Some(_) => limit_range(&metric),
        None => json!({}),
    };
    let value = get(op, "value")?;
    let label = item(&spec, "label")?;
    let v = in_range(&rng, &value, &text(&label)?)?;
    put(op, "value", v.clone())?;
    let sign = item(&spec, "op")?;
    hashable(&sign)?;
    let shown = match rows::<2>(OP_WORDS).find(|w| is(&sign, w[0])) {
        Some(w) => w[1].to_owned(),
        None => text(&sign)?,
    };
    let unit = get(&spec, "unit")?;
    let unit_text = text_or_empty(&unit)?;
    let words = format!("{} {shown} {}", text(&label)?, said_value(&v, &unit_text)?);
    for (i, lim) in iterate(&item(form, "limits")?)?.iter().enumerate() {
        if is(&get(lim, "metric")?, &metric) {
            let was = item(lim, "value")?;
            put(row_mut(form, "limits", i)?, "value", v.clone())?;
            return Ok(format!(
                "Limit {}: {} → {}",
                text(&label)?,
                said_value(&was, &unit_text)?,
                said_value(&v, &unit_text)?
            ));
        }
    }
    let unit = if truthy(&unit) { unit } else { json!("") };
    let row = json!({"metric": metric, "label": label, "op": sign, "value": v, "unit": unit, "removable": true});
    append(form, "limits", row)?;
    let mut kept = Vec::new();
    for c in items(&get(form, "limit_choices")?)? {
        if !is(&get(&c, "metric")?, &metric) {
            kept.push(c);
        }
    }
    put(form, "limit_choices", Value::Array(kept))?;
    Ok(format!("Added limit: {words}"))
}

/// `_remove_limit`.
fn remove_limit(form: &mut Value, op: &mut Value) -> Result<String, Fail> {
    let metric = text_or_empty(&get(op, "metric")?)?;
    let mut hit = None;
    for (i, x) in items(&get(form, "limits")?)?.into_iter().enumerate() {
        if is(&get(&x, "metric")?, &metric) {
            hit = Some((i, x));
            break;
        }
    }
    let Some((i, lim)) = hit else {
        return refuse("That limit is not on the card.");
    };
    if !truthy(&found(&lim, "removable")?.unwrap_or(Value::Bool(true))) {
        return refuse(format!(
            "{} can't be taken off the card.",
            text(&item(&lim, "label")?)?
        ));
    }
    without(form, "limits", i)?;
    if row_for::<4>(LIMITS, &metric).is_some() {
        if found(form, "limit_choices")?.is_none() {
            put(form, "limit_choices", json!([]))?;
        }
        append(form, "limit_choices", limit_choice(&metric))?;
    }
    Ok(format!("Removed limit: {}", text(&item(&lim, "label")?)?))
}

/// `_add_local`.
fn add_local(form: &mut Value, op: &mut Value) -> Result<String, Fail> {
    if !truthy(&get(form, "add_local_size")?) {
        return refuse("Local sizes can't be added on this card.");
    }
    let wh = Value::Array(places(&get(op, "where")?)?);
    let rng = range_of("gt0").unwrap_or_default();
    let v = in_range(&rng, &get(op, "value")?, "The size")?;
    put(op, "where", wh.clone())?;
    put(op, "value", v.clone())?;
    if let Some((i, row)) = row_of(form, "size.local", &wh)? {
        let was = item(&row, "value")?;
        put(row_mut(form, "settings", i)?, "value", v.clone())?;
        return Ok(format!(
            "Local size on {}: {} → {}",
            text(&item(&row, "place")?)?,
            said_value(&was, "mm")?,
            said_value(&v, "mm")?
        ));
    }
    let at = place_text(&wh, &Value::Null)?;
    item(form, "settings")?;
    let row = placed(setting("size.local", &v, true)?, &wh, &at, true)?;
    append(form, "settings", row)?;
    Ok(format!("Added local size: {at} {}", said_value(&v, "mm")?))
}

/// `_remove_local`.
fn remove_local(form: &mut Value, op: &mut Value) -> Result<String, Fail> {
    let Some((i, row)) = row_of(form, "size.local", &get(op, "where")?)? else {
        return refuse("That local size is not on the card.");
    };
    if !truthy(&get(&row, "removable")?) {
        return refuse("That local size is not on the card.");
    }
    without(form, "settings", i)?;
    put(
        op,
        "where",
        list_of(&or_dict(Some(get(&row, "where")?)).clone())?,
    )?;
    Ok(format!(
        "Removed local size on {}",
        text(&item(&row, "place")?)?
    ))
}

/// `_tick`.
fn tick(form: &mut Value, op: &mut Value) -> Result<String, Fail> {
    let fmt = text_or_empty(&get(op, "format")?)?;
    let mut hit = None;
    for (i, o) in items(&get(form, "outputs")?)?.into_iter().enumerate() {
        if is(&get(&o, "format")?, &fmt) {
            hit = Some((i, o));
            break;
        }
    }
    let Some((i, out)) = hit.filter(|(_, o)| get(o, "editable").is_ok_and(|e| truthy(&e))) else {
        return refuse("That file can't be changed on the card.");
    };
    let ticked = get(op, "ticked")?;
    if type_name(&ticked) != "bool" {
        return refuse("Tick the file or untick it.");
    }
    put(row_mut(form, "outputs", i)?, "ticked", ticked.clone())?;
    let said = pick(truthy(&ticked), "written", "not written");
    Ok(format!("{}: {said}", text(&item(&out, "label")?)?))
}

/// Why `edit_form` takes no Save: its own words, the rows that can't work, or any other Python error.
enum Refusal {
    Edit(String),
    Rows(Vec<Value>),
    Py(String),
}

impl From<String> for Refusal {
    fn from(e: String) -> Self {
        Self::Py(e)
    }
}

/// `edit_form`: (the form with the Save, what changed in plain words, the ops as checked).
fn edit(
    form: &Value,
    ops: &Value,
    kind: &str,
) -> Result<(Value, Vec<String>, Vec<Value>), Refusal> {
    if !is_dict(form) || !truthy(form) {
        return Err(Refusal::Edit(
            "This card has nothing to change on it.".into(),
        ));
    }
    if kind != "plan" {
        return Err(Refusal::Edit(
            "This card is changed through Opus: say in the chat what to change.".into(),
        ));
    }
    let Some(ops) = ops.as_array().filter(|a| !a.is_empty()) else {
        return Err(Refusal::Edit("Nothing was changed.".into()));
    };
    if ops.len() > MAX_OPS {
        return Err(Refusal::Edit(format!(
            "Change at most {MAX_OPS} things at once."
        )));
    }
    let mut new = form.clone();
    let (mut said, mut norm, mut bad) = (Vec::new(), Vec::new(), Vec::new());
    for (i, raw) in ops.iter().enumerate() {
        let done = check_op(raw).and_then(|name| {
            let mut op = raw.clone();
            let words = match name.as_str() {
                "set" => set_op(&mut new, &mut op),
                "add_limit" => add_limit(&mut new, &mut op),
                "remove_limit" => remove_limit(&mut new, &mut op),
                "add_local_size" => add_local(&mut new, &mut op),
                "remove_local_size" => remove_local(&mut new, &mut op),
                _ => tick(&mut new, &mut op),
            }?;
            Ok((words, op))
        });
        match done {
            Ok((words, op)) => {
                said.push(words);
                norm.push(op);
            }
            Err(Fail::Edit(why)) => {
                bad.push(json!({"op": i, "id": op_row_id(raw)?, "why": why}));
            }
            Err(Fail::Py(e)) => return Err(Refusal::Py(e)),
        }
    }
    if !bad.is_empty() {
        return Err(Refusal::Rows(bad));
    }
    finish_in(&mut new)?;
    Ok((new, said, norm))
}

/// A dict of str keys, in order.
fn pairs_dict(pairs: Vec<(&str, Value)>) -> Value {
    dict_value(pairs.into_iter().map(|(k, v)| (json!(k), v)).collect())
}

/// `c[key] = x` in a dict held as its items.
fn set_pair(c: &mut Vec<(Value, Value)>, key: &str, x: Value) {
    match c.iter_mut().find(|(k, _)| is(k, key)) {
        Some(slot) => slot.1 = x,
        None => c.push((json!(key), x)),
    }
}

fn pair(c: &[(Value, Value)], key: &str) -> Option<Value> {
    c.iter().find(|(k, _)| is(k, key)).map(|(_, x)| x.clone())
}

/// `_base`: the command an edit replaces, its own fields kept (sources as a dict).
fn base(controls: &[Value], op: &str, wh: &Value, any_where: bool) -> R<Vec<(Value, Value)>> {
    let got = last(controls, op, wh, any_where)?;
    let mut c: Vec<(Value, Value)> = got
        .and_then(|g| items_of(&g))
        .unwrap_or_default()
        .into_iter()
        .filter(|(k, _)| !["id", "warnings", "note"].iter().any(|x| is(k, x)))
        .collect();
    set_pair(&mut c, "op", json!(op));
    let sources = py_dict(&pair(&c, "sources"))?;
    set_pair(&mut c, "sources", dict_value(sources));
    Ok(c)
}

/// `c["sources"]` changed by `change`, Python's errors for what is no dict.
fn sources_of(c: &mut [(Value, Value)], change: impl FnOnce(&mut Value) -> R<()>) -> R<()> {
    let slot = c
        .iter_mut()
        .find(|(k, _)| is(k, "sources"))
        .ok_or_else(|| "KeyError: 'sources'".to_owned())?;
    change(&mut slot.1)
}

/// `d.pop(key, None)`.
fn pop(d: &mut Value, key: &str) -> R<()> {
    if !is_dict(d) {
        return Err(format!(
            "AttributeError: '{}' object has no attribute 'pop'",
            type_name(d)
        ));
    }
    let kept: Vec<(Value, Value)> = items_of(d)
        .unwrap_or_default()
        .into_iter()
        .filter(|(k, _)| !is(k, key))
        .collect();
    *d = dict_value(kept);
    Ok(())
}

/// One record action: `[("add", command)]`.
fn add(c: Value) -> R<Vec<Value>> {
    Ok(vec![json!({"$tuple": ["add", c]})])
}

/// `[("remove", (op, where))]`.
fn remove(op: &str, wh: Value) -> R<Vec<Value>> {
    Ok(vec![json!({"$tuple": ["remove", {"$tuple": [op, wh]}]})])
}

/// `actions` for a setting.
fn set_action(ctl: &[Value], op: &Value, src: &Value) -> R<Vec<Value>> {
    let key = text(&get(op, "key")?)?;
    if key == "mesher" {
        return Ok(vec![
            json!({"$tuple": ["engine", text(&get(op, "value")?)?]}),
        ]);
    }
    let no_key = || format!("KeyError: {}", repr(&json!(key)).unwrap_or_default());
    let [_, _, _, cop, field, _, rng] = row_for(SETTINGS, &key).ok_or_else(no_key)?;
    let wh = match key.as_str() {
        "size.base" => json!(["all"]),
        k if among(PLACED, k) => get(op, "where")?,
        _ => Value::Null,
    };
    let mut c = base(ctl, cop, &wh, wh.is_null())?;
    if !wh.is_null() {
        set_pair(&mut c, "where", wh);
    }
    if cop == "elements" && !pair(&c, "kind").is_some_and(|k| truthy(&k)) {
        set_pair(&mut c, "kind", json!(ELEMENT_KINDS.split(' ').next()));
    }
    let v = get(op, "value")?;
    let v = match num(&v)? {
        Some(n) if rng.starts_with("min") => int_of(n)?,
        _ => v,
    };
    set_pair(&mut c, field, v);
    if range_of(rng).is_some() || key == "flow.direction" {
        sources_of(&mut c, |d| put(d, field, src.clone()))?;
    }
    if !pair(&c, "sources").is_some_and(|x| truthy(&x)) {
        c.retain(|(k, _)| !is(k, "sources"));
    }
    add(dict_value(c))
}

/// `actions` for a limit added or taken off.
fn limit_action(ctl: &[Value], op: &Value, src: Value, adds: bool) -> R<Vec<Value>> {
    let metric = text(&get(op, "metric")?)?;
    if metric == COUNT {
        if !adds {
            return remove("count_target", Value::Null);
        }
        let n = int(&py_int(&item(op, "value")?)?);
        let sources = pairs_dict(vec![("elements", src)]);
        return add(pairs_dict(vec![
            ("op", json!("count_target")),
            ("elements", n),
            ("sources", sources),
        ]));
    }
    let mut c = base(ctl, "quality_limits", &Value::Null, true)?;
    if adds {
        set_pair(&mut c, &metric, item(op, "value")?);
        sources_of(&mut c, |d| put(d, &metric, src))?;
    } else {
        c.retain(|(k, _)| !is(k, &metric));
        sources_of(&mut c, |d| pop(d, &metric))?;
        if !QUALITY_LIMITS
            .split(' ')
            .any(|k| pair(&c, k).is_some_and(|x| !x.is_null()))
        {
            return remove("quality_limits", Value::Null);
        }
    }
    add(dict_value(c))
}

fn record_actions(s: &Value, op: &Value, change_id: &str) -> R<Vec<Value>> {
    let ctl = commands(&get(s, "controls")?)?;
    let src = json!({"from": FROM_CARD, "change": change_id});
    match get(op, "op")?.as_str() {
        Some("set") => set_action(&ctl, op, &src),
        Some("add_local_size") => {
            let (wh, size) = (list_of(&item(op, "where")?)?, item(op, "value")?);
            let sources = pairs_dict(vec![("size_mm", src)]);
            add(pairs_dict(vec![
                ("op", json!("size")),
                ("where", wh),
                ("size_mm", size),
                ("sources", sources),
            ]))
        }
        Some("remove_local_size") => remove("size", list_of(&item(op, "where")?)?),
        Some(which @ ("add_limit" | "remove_limit")) => {
            limit_action(&ctl, op, src, which == "add_limit")
        }
        Some("tick_output") => {
            let ex = or_dict(last(&ctl, "exports", &Value::Null, true)?);
            let mut formats = Vec::new();
            for f in items(&get(&ex, "formats")?)? {
                formats.push(lower(&text(&f)?));
            }
            let fmt = text(&get(op, "format")?)?;
            let flow: Vec<&str> = rows::<2>(CFD_EXPORTS).map(|[k, _]| k).collect();
            if flow.contains(&fmt.as_str()) {
                // (a flow mesh's downloads are all made unless left out)
                let left = leave_out(&ex)?;
                let drop = !truthy(&get(op, "ticked")?);
                if !drop && left.iter().all(|v| is(v, &fmt)) {
                    return remove("exports", Value::Null);
                }
                let out = flow
                    .into_iter()
                    .filter(|k| pick(*k == fmt, drop, left.iter().any(|v| is(v, k))));
                return add(json!({"op": "exports", "leave_out": out.collect::<Vec<_>>()}));
            }
            formats.retain(|f| *f != fmt);
            if truthy(&get(op, "ticked")?) {
                formats.push(fmt);
            }
            if formats.is_empty() {
                return remove("exports", Value::Null);
            }
            add(json!({"op": "exports", "formats": formats}))
        }
        _ => Ok(Vec::new()),
    }
}

fn row_errors(rows: &[Value]) -> R<String> {
    let mut why = Vec::new();
    for r in rows {
        why.push(text(&get(r, "why")?)?);
    }
    Ok(format!("{ROW_ERRORS}: {}", why.join("; ")))
}

// ------------------------------------------------------------------------------------------------
// the exports

/// Port of `effective` (`src/meshpipeline/application/card_form_edit.py:97`).
pub fn effective(controls: serde_json::Value) -> Result<Vec<serde_json::Value>, String> {
    let _call = call();
    let got = unlone(controls).and_then(|c| commands(&c));
    Ok(got.map_err(out_err)?.into_iter().map(relone).collect())
}

/// Port of `place_words` (`src/meshpipeline/application/card_form_edit.py:127`).
pub fn place_words(
    r#where: serde_json::Value,
    names: Option<serde_json::Value>,
) -> Result<serde_json::Value, String> {
    let _call = call();
    let names = unlone(names.unwrap_or(Value::Null));
    let got = unlone(r#where).and_then(|w| place(&w, &names?));
    got.map(relone).map_err(out_err)
}

/// Port of `plan_form` (`src/meshpipeline/application/card_form_edit.py:212`).
pub fn plan_form(
    s: serde_json::Value,
    purpose: String,
    facts: Option<serde_json::Value>,
) -> Result<serde_json::Value, String> {
    let _call = call();
    let facts = unlone(facts.unwrap_or(Value::Null));
    unlone(s)
        .and_then(|s| plan(&s, &purpose, &facts?))
        .map(relone)
        .map_err(out_err)
}

/// Port of `setting_id` (`src/meshpipeline/application/card_form_edit.py:289`).
pub fn setting_id(
    key: String,
    r#where: Option<serde_json::Value>,
) -> Result<serde_json::Value, String> {
    let _call = call();
    let got = unlone(r#where.unwrap_or(Value::Null)).and_then(|w| row_id(&json!(key), &w));
    got.map(relone).map_err(out_err)
}

/// Port of `finish` (`src/meshpipeline/application/card_form_edit.py:297`).
pub fn finish(form: &mut serde_json::Value) -> Result<serde_json::Value, String> {
    let _call = call();
    let mut held = unlone(form.clone()).map_err(out_err)?;
    let done = finish_in(&mut held);
    *form = relone(held);
    done.map(|()| form.clone()).map_err(out_err)
}

/// Port of `study_form` (`src/meshpipeline/application/card_form_edit.py:318`).
pub fn study_form(
    study: serde_json::Value,
    points: Option<serde_json::Value>,
) -> Result<serde_json::Value, String> {
    let _call = call();
    let points = unlone(points.unwrap_or(Value::Null));
    let got = unlone(study).and_then(|s| study_of(&s, &points?));
    got.map(relone).map_err(out_err)
}

/// `study_form`.
fn study_of(study: &Value, points: &Value) -> R<Value> {
    let aim = get(study, "aim")?;
    let mut goal = vec![("text", json!(text_or_empty(&get(study, "name")?)?))];
    if is_dict(&aim) && truthy(&aim) && truthy(&get(&aim, "field")?) {
        let field = text(&item(&aim, "field")?)?;
        let better = json!(pick(text(&get(&aim, "better")?)? == "low", "low", "high"));
        let mut said = vec![("field", json!(field)), ("better", better)];
        if num(&get(&aim, "tolerance")?)?.is_some() {
            said.push(("tolerance", item(&aim, "tolerance")?));
        }
        goal.push(("aim", pairs_dict(said)));
    }
    let mut limits = Vec::new();
    for lim in items(&get(study, "limits")?)? {
        if !is_dict(&lim) || !truthy(&get(&lim, "field")?) {
            continue;
        }
        let Some(n) = num(&get(&lim, "value")?)? else {
            continue;
        };
        let sign = get(&lim, "op")?;
        if !["<=", ">=", "<", ">", "=="].iter().any(|o| is(&sign, o)) {
            continue;
        }
        let field = text(&item(&lim, "field")?)?;
        let (label, unit) = lead_label(&field);
        let op = text(&item(&lim, "op")?)?;
        limits.push(limit(&field, &fv(n), false, &label, &op, &unit));
    }
    let mut variables = Vec::new();
    for v in items(&get(study, "vary")?)? {
        let (lo, hi) = (num(&at_or(&v, "from")?)?, num(&at_or(&v, "to")?)?);
        if !is_dict(&v) || !truthy(&get(&v, "field")?) {
            continue;
        }
        let (Some(lo), Some(hi)) = (lo, hi) else {
            continue;
        };
        let field = text(&item(&v, "field")?)?;
        let (label, unit) = lead_label(&field);
        let count = json!(if truthy(points) {
            int(&py_int(points)?)
        } else {
            Value::Null
        });
        let row = json!({"name": field, "label": label, "from": clean(&fv(lo)), "to": clean(&fv(hi)),
                         "count": count, "unit": unit, "editable": false});
        variables.push(row);
    }
    let mut form = json!({"version": 1, "goal": pairs_dict(goal), "settings": [], "limits": limits,
                          "limit_choices": [], "add_local_size": false, "variables": variables, "outputs": []});
    finish_in(&mut form)?;
    Ok(form)
}

/// Port of `family_form` (`src/meshpipeline/application/card_form_edit.py:346`).
pub fn family_form(pay: serde_json::Value) -> Result<serde_json::Value, String> {
    let _call = call();
    unlone(pay).and_then(family_of).map(relone).map_err(out_err)
}

/// `family_form`.
fn family_of(pay: Value) -> R<Value> {
    let mut plan = Vec::new();
    for m in items(&get(&pay, "plan")?)? {
        if is_dict(&m)
            && let Some(scale) = num(&get(&m, "scale")?)?
        {
            plan.push(scale);
        }
    }
    let mut variables = Vec::new();
    if let (Some(&lo), Some(&hi)) = (plan.first(), plan.last()) {
        let size = json!(get(&pay, "base_build")?.is_null());
        let size = if truthy(&size) {
            num(&get(&pay, "size_mm")?)?
        } else {
            None
        };
        variables.push(match size.filter(|x| *x != 0.0) {
            Some(size) => json!({"name": "size_mm", "label": "Size", "from": round6(size * lo),
                                 "to": round6(size * hi), "count": plan.len(), "unit": "mm", "editable": false}),
            None => json!({"name": "scale", "label": "Every size ×", "from": round6(lo), "to": round6(hi),
                           "count": plan.len(), "unit": "", "editable": false}),
        });
    }
    let goal = json!({"text": either(&pay, "set", "name")?});
    let mut form = json!({"version": 1, "goal": goal, "settings": [], "limits": [], "limit_choices": [],
                          "add_local_size": false, "variables": variables, "outputs": []});
    finish_in(&mut form)?;
    Ok(form)
}

/// Port of `edit_form` (`src/meshpipeline/application/card_form_edit.py:451`).
pub fn edit_form(
    form: serde_json::Value,
    ops: serde_json::Value,
    kind: String,
) -> Result<serde_json::Value, String> {
    let (form, ops) = (
        unlone(form).map_err(out_err)?,
        unlone(ops).map_err(out_err)?,
    );
    match edit(&form, &ops, &kind) {
        Ok((new, said, norm)) => Ok(relone(json!({"$tuple": [new, said, norm]}))),
        Err(Refusal::Edit(why)) => Err(out_err(format!("{EDIT_ERROR}: {why}"))),
        Err(Refusal::Rows(rows)) => Err(out_err(row_errors(&rows)?)),
        Err(Refusal::Py(e)) => Err(out_err(e)),
    }
}

/// Port of `actions` (`src/meshpipeline/application/card_form_edit.py:596`).
pub fn actions(
    s: serde_json::Value,
    op: serde_json::Value,
    change_id: String,
) -> Result<Vec<serde_json::Value>, String> {
    let _call = call();
    let got = unlone(s).and_then(|s| record_actions(&s, &unlone(op)?, &change_id));
    Ok(got.map_err(out_err)?.into_iter().map(relone).collect())
}

/// Port of `edit_result` (`src/meshpipeline/application/card_form_edit.py:654`).
pub fn edit_result(
    form: serde_json::Value,
    ops: serde_json::Value,
    kind: String,
) -> Result<serde_json::Value, String> {
    let (form, ops) = (
        unlone(form).map_err(out_err)?,
        unlone(ops).map_err(out_err)?,
    );
    match edit(&form, &ops, &kind) {
        Ok((new, said, norm)) => Ok(relone(json!({"form": new, "said": said, "ops": norm}))),
        Err(Refusal::Edit(why)) => Ok(relone(json!({"refused": why}))),
        Err(Refusal::Rows(rows)) => Ok(relone(json!({"refused": rows}))),
        Err(Refusal::Py(e)) => Err(out_err(e)),
    }
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn where_keys_are_json_dumps_sorted() {
        let d = |v: Value, lenient| dumps(&v, lenient);
        let want = r#"{"a": [1.5, true, null], "b": 1}"#;
        assert_eq!(
            d(json!({"b": 1, "a": [1.5, true, null]}), true).unwrap(),
            want
        );
        assert_eq!(d(json!("é"), false).unwrap(), "\"\\u00e9\"");
        assert!(
            d(json!({"$set": [1]}), false)
                .unwrap_err()
                .contains("not JSON serializable")
        );
        assert_eq!(d(json!({"$set": [1, 2]}), true).unwrap(), "\"{1, 2}\"");
    }

    #[test]
    fn a_row_id_names_its_places() {
        let id = |w: Value| setting_id("size.local".into(), Some(w)).unwrap();
        assert_eq!(id(json!(["F1", 2])), json!("size.local@F1,2"));
        let points: Vec<u32> = "size.local@"
            .chars()
            .map(u32::from)
            .chain([55296])
            .collect();
        assert_eq!(
            id(json!([{"$utf16": [55296]}])),
            json!({"$codepoints": points})
        );
        let lone = unlone(json!({"$utf16": [55296]})).unwrap();
        assert_eq!(dumps(&lone, false).unwrap(), "\"\\ud800\"");
    }

    #[test]
    fn a_value_out_of_range_is_said() {
        let said = |rng: Value, v: Value| match in_range(&rng, &v, "The size") {
            Err(Fail::Edit(why)) => why,
            _ => String::new(),
        };
        assert_eq!(
            said(json!({"gt": 0}), json!(-1)),
            "The size must be above 0."
        );
        let whole = in_range(&json!({"min": 1, "whole": true}), &json!("3"), "x");
        assert!(matches!(whole, Ok(v) if v == json!(3)));
    }

    #[test]
    fn places_take_a_trailing_newline_as_python_does() {
        assert!(places(&json!(["F1\n", "P22"])).is_ok());
        assert!(places(&json!(["F1\n\n"])).is_err());
        assert!(places(&json!(["X1"])).is_err());
        // a carried lone surrogate is given back, and nothing carried outlives the call
        let words = place_words(json!([{"$utf16": [0xD800]}, "F1"]), None);
        assert!(words.is_ok() && !turn_rs::port::carry::carrying());
    }

    #[test]
    fn said_values_read_as_the_card_says_them() {
        assert_eq!(said_value(&json!(25000), "").unwrap(), "25,000");
        assert_eq!(said_value(&json!(0.5), "mm").unwrap(), "0.5 mm");
        assert_eq!(said_value(&json!(true), "mm").unwrap(), "on");
        assert_eq!(lead_label("wall_s"), ("Wall".into(), "s".into()));
    }
}
