//! The Rust port of `src/meshpipeline/application/card_form_edit.py`: the plan's form derived from Opus's record and
//! fitted to what the mesher set carries out (engineer/settable's table), the plan's line against its commands, the rows
//! read live beside it, a study's and a family's form; a Save's ops checked row by row (`edit_form`, and `edit_result`
//! saying a refusal as data), the values no mesh of the part can have refused on their rows; one edit as record actions.
//! Values arrive as the bindings send Python's (`serde_json::Value` plus `$` markers) and every read keeps Python's
//! errors. The tables other modules own (the engines, the meshers' settable rows, the FEA route's constants, the solver
//! files, a study's fact labels, a number's scale words) are written here as those modules spell them.

#![forbid(unsafe_code)]

pub use card_form_base_rs::port::{
    BASE, PLACED, SETTINGS, Table, WHOLE, among, choice_label, clean, mesher, num, place,
    place_words, range_of, row_for, row_id, row_of, said_value, settable, setting_id,
};
use card_form_base_rs::port::{SHORT, meshers, table_rows as rows};
pub use controls_rs::port::{R, strip, where_key};
use controls_rs::port::{
    is_dict, latest_of, marker_of, one_size_of, pick, py_order, repr, starred, text, text_or,
    text_or_empty,
};
use display_names_rs::port::{known_case, lower, py_space};
use ground_plane_rs::port::{digit, iterate, type_name};
use measured_setup_rs::port::float;
use num_bigint::BigInt;
use num_traits::ToPrimitive;
use serde_json::{Map, Value, json};
use std::cmp::Ordering;
use turn_rs::port::carry::{answer, call, out_err, relone, unlone};
use turn_rs::port::dicts::py_dict;
use turn_rs::port::dicts::{dict_value, hashable, items_of};
use turn_rs::port::either;
use turn_rs::port::{
    at, at_or, capitalize, commas, dumps_sorted, equal, general, int, items, number, py_int, py_str,
};
use user_notes_rs::port::py::{get, is};
use vocabulary_rs::port::truthy;

/// `_FLOWS`: the ways a flow can run.
const FLOWS: [&str; 6] = ["+x", "-x", "+y", "-y", "+z", "-z"];
/// `LIMITS`: metric|label|operator|unit (the ranges are in [`own_range`]).
pub const LIMITS: &str = "min_quality|Min element shape|>=|
max_aspect_ratio|Max aspect ratio|<=|
max_growth|Max size ratio|<=|
max_skewness|Max skewness|<=|
max_non_ortho|Max non-orthogonality|<=|°
elements|Elements|~|";
pub const COUNT: &str = "elements";
const KEPT: [&str; 6] = ["other", "places", "order", "earlier", "commands", "about"];
/// What a card from an older version said that nothing takes now (application/card_older).
const NOT_USED_NOW: &str = "Not used any more: {what}.";
/// application/card_older.ROWS_WERE: a row's key once, and the row that says it now.
pub const ROWS_WERE: (&str, &str) = ("domain.bottom", "domain.top");
pub const ABOVE: &str = "Above";
const FILE_WORDS: &str =
    "inp|Abaqus / CalculiX .inp\nbdf|Nastran .bdf\ncdb|Ansys .cdb\nmsh|gmsh .msh
unv|I-DEAS universal .unv\nk|LS-DYNA .k\nmed|MED\ncgns|CGNS";
/// `_set_numbers`' fields by command: those of SETTINGS with a range, every quality limit, the count target. Python
/// takes them from a set, so one command's come in the order CPython 3.12's set holds them under PYTHONHASHSEED=0 (the
/// seed `record` runs with; Python itself orders them by the process's hash seed).
const SET_FIELDS: &str = "count_target|elements
growth|rate
layers|growth count total_mm first_mm
domain|sides downstream top upstream
size|size_mm
auto_refinement|points_per_circle elements_through_thickness
quality_limits|min_quality max_aspect_ratio max_growth max_skewness max_non_ortho elements";

// engineer/catalog.ENGINES: name|name_user_reads|purposes
const ENGINES: &str = "gmsh|gmsh|fea\nbodyfit|hex core|cfd\nsnappy|snappyHexMesh|cfd\ncfmesh|cfMesh|cfd\nvmtk|VMTK|cfd
netgen|Netgen|cfd\nshell|the shell mesher|fea";
// engineer/controls
const EXPORT_FORMATS: &str = "unv k med cgns";
const EXPORTS_BUILT: &str = "unv";
pub const FROM_CARD: &str = "card";
// engineer/routes/gmsh_fea
const DEFAULT_ORDER: i64 = 2;
pub const ELEMENT_KINDS: &str = "tetrahedra hexahedra hexahedra_by_splitting";
const VOLUME_MESHERS: &str = "delaunay frontal hxt";
const DEFAULT_VOLUME_MESHER: &str = "delaunay";
/// engineer/mesher_speed.json's quality rows as devtools/mesher_speed_bench wrote them: the class, then Delaunay's and
/// HXT's elements, elements outside the FEA limits and 1st-percentile minSICN. tests/seed.rs holds this table to the file.
pub const SEED_QUALITY: &str = "one_solid 537471 0 0.3649 494472 0 0.4109
sewn_faces 537552 0 0.3637 492971 0 0.4122
assembly 576017 0 0.3741 514446 0 0.4112
one_solid 603583 0 0.3696 561975 0 0.4117
assembly 1597095 1 0.3726 1523910 0 0.4117
one_solid 1023464 0 0.3711 928022 0 0.4109
one_solid 3903440 0 0.3719 3505153 0 0.4117";

/// [`SEED_QUALITY`]'s rows: (class, Delaunay's, HXT's).
pub fn seed_quality() -> Vec<(&'static str, [f64; 3], [f64; 3])> {
    let row = |l: &'static str| {
        let mut words = l.split(' ');
        let class = words.next().unwrap_or_default();
        let n: Vec<f64> = words.map(|x| x.parse().unwrap_or(f64::NAN)).collect();
        let at = |i: usize| n.get(i).copied().unwrap_or(f64::NAN);
        (class, [at(0), at(1), at(2)], [at(3), at(4), at(5)])
    };
    SEED_QUALITY.lines().map(row).collect()
}
const HXT_OFF_LIMITS_PER_MILLION: f64 = 20.0;
const HXT_SICN_P1_DROP: f64 = 0.02;
// engines/bucket_files: DECKS, then FEA_MESH
const DECKS: &str = "mesh.inp mesh.bdf mesh.cdb mesh.unv mesh.msh";
// engines/cfd_exports: the flow engines, and each export's key|label (its words before " - " are shown)
const CFD_ENGINES: &str = "snappy cfmesh netgen vmtk snapgrid snappy_multiregion bodyfit";
pub const CFD_EXPORTS: &str =
    "export_openfoam_case|OpenFOAM case (.zip)\nexport_fluent|Ansys Fluent mesh (.msh)
export_ensight|EnSight case (.case) - not yet tested in EnSight";

/// A limit's own range (`LIMITS[metric][3]`).
pub fn own_range(metric: &str) -> Value {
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
// what each mesher carries out (engineer/settable)

/// `contracts/mesh_machine.ceiling_cells()`: the most flow cells the largest machine carries - the larger of
/// settings/policy.CELL_HARD_LIMIT (its default, 8,000,000) and USABLE_SHARE 0.9 of m1-ultramem-40's 961 GiB at
/// FLOW_GIB_PER_MCELL 2.5.
pub fn ceiling_cells() -> f64 {
    let usable: f64 = 0.9 * 961.0;
    (usable / 2.5 * 1e6).trunc().max(8_000_000.0)
}

// ------------------------------------------------------------------------------------------------
// Python's values

/// A float as the bindings carry it.
pub fn fv(x: f64) -> Value {
    match x {
        x if x.is_nan() => json!({"$num": "NaN"}),
        x if x.is_infinite() => json!({"$num": if x > 0.0 { "Infinity" } else { "-Infinity" }}),
        x if x == 0.0 && x.is_sign_negative() => json!({"$num": "-0"}),
        x => json!(x),
    }
}

/// `int(x)` of a finite float.
pub fn int_of(x: f64) -> R<Value> {
    Ok(int(&py_int(&fv(x))?))
}

/// `v[key]` with a str key.
pub fn item(v: &Value, key: &str) -> R<Value> {
    user_notes_rs::port::py::subscript(v, &json!(key))
}

/// `key in v` for a dict, with its value.
pub fn found(v: &Value, key: &str) -> R<Option<Value>> {
    get(v, key)?;
    let pairs = items_of(v).unwrap_or_default();
    Ok(pairs.into_iter().find(|(k, _)| is(k, key)).map(|(_, x)| x))
}

/// `"value" in r`: a dict's key, a list's or tuple's item, a str's part.
pub fn holds(r: &Value, key: &str) -> R<bool> {
    if is_dict(r) {
        return Ok(found(r, key)?.is_some());
    }
    match (type_name(r), r) {
        (_, Value::String(s)) => Ok(s.contains(key)),
        ("list" | "tuple" | "set", _) => Ok(iterate(r)?.iter().any(|x| is(x, key))),
        ("bytes", _) => Err("TypeError: a bytes-like object is required, not 'str'".into()),
        (kind, _) => Err(format!(
            "TypeError: argument of type '{kind}' is not iterable"
        )),
    }
}

/// `v.startswith(prefixes)`: a str's, Python's errors for any other value.
pub fn starts(v: &Value, prefixes: &[&str]) -> R<bool> {
    match (v.as_str(), type_name(v)) {
        (Some(s), _) => Ok(prefixes.iter().any(|p| s.starts_with(p))),
        (None, "bytes") if prefixes.len() == 1 => {
            Err("TypeError: startswith first arg must be bytes or a tuple of bytes, not str".into())
        }
        (None, "bytes") => Err("TypeError: a bytes-like object is required, not 'str'".into()),
        (None, kind) => Err(format!(
            "AttributeError: '{kind}' object has no attribute 'startswith'"
        )),
    }
}

/// `v[key] = x` with a str key.
pub fn put(v: &mut Value, key: &str, x: Value) -> R<()> {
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
pub fn field_mut<'a>(v: &'a mut Value, key: &str) -> Option<&'a mut Value> {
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
pub fn row_mut<'a>(form: &'a mut Value, key: &str, i: usize) -> R<&'a mut Value> {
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

/// `list(v)`.
pub fn list_of(v: &Value) -> R<Value> {
    Ok(Value::Array(iterate(v)?))
}

/// `[*(v or [])]`.
pub fn starred_or(v: &Value) -> R<Vec<Value>> {
    if truthy(v) {
        starred(v)
    } else {
        Ok(Vec::new())
    }
}

/// `v or {}`.
pub fn or_dict(v: Option<Value>) -> Value {
    v.filter(truthy).unwrap_or_else(|| json!({}))
}

/// `str.upper()` of a first letter.
fn upper_first(name: &str) -> String {
    let mut cs = name.chars();
    cs.next().map_or_else(String::new, |c| {
        known_case(c, c.to_uppercase().collect()) + cs.as_str()
    })
}

/// `", ".join(dict.fromkeys(words))`.
fn joined_once(words: &[String]) -> String {
    let mut seen: Vec<&str> = Vec::new();
    words
        .iter()
        .for_each(|w| seen.extend((!seen.contains(&w.as_str())).then_some(w.as_str())));
    seen.join(", ")
}

// ------------------------------------------------------------------------------------------------
// the numbers a text says (engineer/numbers.values of a str)

/// `numbers.values(text)` of a str: every number `numbers_in` reads in it, its scale applied.
pub fn said_numbers(text: &str) -> R<Vec<f64>> {
    let said = numbers_rs::port::scan(text)?;
    Ok(said.into_iter().map(|one| one.1).collect())
}

/// `math.isclose(a, b, rel_tol=1e-6)`.
fn close(a: f64, b: f64) -> bool {
    let (diff, tol) = ((b - a).abs(), (1e-6 * b).abs().max((1e-6 * a).abs()));
    a == b || (a.is_finite() && b.is_finite() && diff <= tol)
}

/// A dict of float values as its items, in order.
pub type Numbers = Vec<(Value, f64)>;

/// `d[key] = x`.
pub fn set_number(d: &mut Numbers, key: Value, x: f64) -> R<()> {
    hashable(&key)?;
    match d.iter_mut().find(|(k, _)| equal(k, &key)) {
        Some(slot) => slot.1 = x,
        None => d.push((key, x)),
    }
    Ok(())
}

/// `_set_numbers`: every number the commands set that has a row or a limit on the card.
fn set_numbers(controls: &Value) -> R<Numbers> {
    let mut out = Vec::new();
    for c in latest_of(controls)? {
        for [op, fields] in rows::<2>(SET_FIELDS) {
            for field in fields.split(' ') {
                if is(&get(&c, "op")?, op)
                    && let Some(n) = num(&get(&c, field)?)?
                {
                    let key = where_key(&json!([op, get(&c, "where")?, field]))?;
                    set_number(&mut out, json!(key), n)?;
                }
            }
        }
    }
    Ok(out)
}

/// `_gone`: the numbers the text says that were set then and are set nowhere now.
pub fn gone(text: &str, was: &Numbers, now: &Numbers) -> R<Vec<f64>> {
    let said = said_numbers(text)?;
    let mut left: Vec<f64> = Vec::new();
    for (k, v) in was {
        let there = now.iter().find(|(l, _)| equal(l, k)).map(|(_, x)| *x);
        if there != Some(*v) && !now.iter().any(|(_, x)| x == v) && !left.contains(v) {
            left.push(*v);
        }
    }
    Ok(left
        .into_iter()
        .filter(|v| said.iter().any(|x| close(*v, *x)))
        .collect())
}

/// `plan_line_off`: what the plan's line says that the commands do not, in words.
fn line_off(line: &Value, controls: &Value, was: &Value, since: &Value) -> R<String> {
    if strip(&text_or_empty(line)?).is_empty() {
        return Ok(String::new());
    }
    let mut said = Vec::new();
    if !was.is_null() {
        for v in gone(&text(line)?, &set_numbers(was)?, &set_numbers(controls)?)? {
            said.push(format!("{} is not set any more", text(&clean(&fv(v)))?));
        }
    }
    for w in items(since)? {
        said.push(format!("changed on the card: {}", text(&w)?));
    }
    Ok(said.join("; "))
}

/// `plan_line`: Opus's words, or "" when its commands say otherwise.
fn line_of(s: &Value) -> R<String> {
    let words = strip(&text_or_empty(&get(s, "card_plan")?)?);
    let off = line_off(
        &json!(words),
        &get(s, "controls")?,
        &get(s, "card_plan_controls")?,
        &get(s, "card_plan_since")?,
    )?;
    Ok(pick(off.is_empty(), words, String::new()))
}

// ------------------------------------------------------------------------------------------------
// the rows

/// `_last`.
pub fn last(controls: &[Value], op: &str, wh: &Value, any_where: bool) -> R<Option<Value>> {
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
            for p in starred(&these)? {
                places.push(text(&p)?);
            }
        }
        places.sort_by(|a, b| py_order(a, b));
        names.insert(where_key(&json!(places))?, json!(text(&item(&c, "name")?)?));
    }
    Ok(Value::Object(names))
}

fn choice(value: Value, label: &str) -> Value {
    json!({"value": value, "label": label})
}

/// `_setting`'s row with neither choices nor places: its range, if the setting has one.
pub fn setting(key: &str, value: &Value, editable: bool) -> R<Value> {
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
pub fn placed(mut row: Value, wh: &Value, at: &Value, removable: bool) -> R<Value> {
    if !wh.is_null() {
        row["where"] = list_of(wh)?;
        row["place"] = at.clone();
    }
    if removable {
        row["removable"] = json!(true);
    }
    Ok(row)
}

/// `_limit`.
pub fn limit(
    metric: &str,
    value: &Value,
    removable: bool,
    label: &str,
    op: &str,
    unit: &str,
) -> Value {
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
    json!({"metric": metric, "label": label, "op": op, "unit": unit, "range": own_range(metric)})
}

/// `_outputs`: the files the build writes.
pub fn outputs(engine: &str, controls: &[Value]) -> R<Vec<Value>> {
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
pub fn leave_out(ex: &Value) -> R<Vec<Value>> {
    let v = get(ex, "leave_out")?;
    let all = if truthy(&v) { iterate(&v)? } else { Vec::new() };
    all.iter().try_for_each(hashable)?;
    Ok(all)
}

/// `int(n or 0)` of a float.
fn int_or0(n: f64) -> R<Value> {
    if n == 0.0 { Ok(json!(0)) } else { int_of(n) }
}

/// `default_mesher(facts)` of engineer/routes/gmsh_fea: HXT where the seed measured it keeping Delaunay's quality on
/// this kind of part, else DEFAULT_VOLUME_MESHER (also when anything fails: it never raises).
fn default_mesher(facts: &Value) -> &'static str {
    let facts = pick(is_dict(facts), facts.clone(), json!({}));
    match part_class(&facts) {
        Ok(cls) if hxt_keeps_quality(cls) => "hxt",
        _ => DEFAULT_VOLUME_MESHER,
    }
}

/// `part_class` of engineer/mesher_speed: sewn from loose faces, an assembly of two or more bodies, or one solid.
fn part_class(f: &Value) -> R<&'static str> {
    let got = get(f, "loaded")?;
    let loaded = pick(is_dict(&got), got, json!({}));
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
    let seed = seed_quality();
    let mine: Vec<_> = seed.iter().filter(|r| r.0 == cls).collect();
    let mine = if mine.is_empty() {
        seed.iter().collect()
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

/// `options`: what a setting with a choice may be ([] for one that takes a number).
pub fn options_of(key: &str, purpose: &str, flow: &str) -> Vec<Value> {
    let shown = |k: &str| pick(k == "hxt", "HXT".into(), capitalize(k));
    let words = |all: &str, say: &dyn Fn(&str) -> String| {
        all.split(' ').map(|k| choice(json!(k), &say(k))).collect()
    };
    match key {
        "mesher" => rows::<3>(ENGINES)
            .filter(|[n, _, p]| {
                *p == purpose
                    && (purpose != "cfd" || flow.is_empty() || meshers().any(|m| m == (*n, flow)))
            })
            .map(|[n, shown, _]| choice(json!(n), if shown.is_empty() { n } else { shown }))
            .collect(),
        "volume_mesher" => words(VOLUME_MESHERS, &shown),
        "elements.kind" => words(ELEMENT_KINDS, &|k| capitalize(&k.replace('_', " "))),
        "elements.order" => vec![choice(json!(1), "Linear"), choice(json!(2), "Quadratic")],
        "refinement" => vec![choice(json!(true), "On"), choice(json!(false), "Off")],
        "flow.direction" => FLOWS
            .map(|w| choice(json!(w), &w.replace('-', "\u{2212}")))
            .into(),
        "ground" => vec![choice(json!(true), "Yes"), choice(json!(false), "No")],
        _ => Vec::new(),
    }
}

/// `_gmsh_rows`: the FEA solid route's volume mesher, element type and order, as set or the route's own answers.
fn gmsh_rows(ctl: &[Value], facts: &Value) -> R<Vec<Value>> {
    let vm = or_dict(last(ctl, "volume_mesher", &Value::Null, true)?);
    let el = or_dict(last(ctl, "elements", &Value::Null, true)?);
    let algorithm = get(&vm, "algorithm")?;
    let algorithm = json!(if truthy(&algorithm) {
        text(&algorithm)?
    } else {
        default_mesher(facts).into()
    });
    let first = ELEMENT_KINDS.split(' ').next().unwrap_or_default();
    let kind = json!(text_or(&get(&el, "kind")?, first)?);
    let order = match num(&get(&el, "order")?)? {
        Some(n) if n != 0.0 => int_of(n)?,
        _ => json!(DEFAULT_ORDER),
    };
    let row = |key: &str, v: &Value| -> R<Value> {
        Ok(chosen(setting(key, v, true)?, options_of(key, "fea", "")))
    };
    Ok(vec![
        row("volume_mesher", &algorithm)?,
        row("elements.kind", &kind)?,
        row("elements.order", &order)?,
    ])
}

/// The form's rows from Opus's record (`plan_form`).
fn plan(s: &Value, purpose: &str, facts: &Value, flow: &str) -> R<Value> {
    let purpose = pick(purpose.starts_with("cfd"), "cfd", "fea");
    let engine = text_or_empty(&get(s, "engine")?)?;
    let raw = get(s, "controls")?;
    let all = items(&raw)?;
    let ctl = latest_of(&one_size_of(&Value::Array(all))?.0)?;
    let names = group_names(&raw)?;
    let given = if is_dict(facts) {
        get(facts, "parts")?
    } else {
        Value::Null
    };
    let mut parts: Vec<String> = Vec::new();
    for p in items(&given)? {
        if is_dict(&p) {
            parts.push(text(&get(&p, "id")?)?);
        }
    }
    let place_of = |wh: &Value| -> R<Value> {
        let named: Vec<&str> = wh
            .as_array()
            .map_or(Vec::new(), |a| a.iter().filter_map(Value::as_str).collect());
        let whole =
            !parts.is_empty() && wh.is_array() && parts.iter().all(|p| named.contains(&p.as_str()));
        if whole {
            Ok(json!(WHOLE))
        } else {
            place(wh, &names)
        }
    };
    let mut settings = vec![chosen(
        setting("mesher", &json!(engine), true)?,
        options_of("mesher", purpose, flow),
    )];
    let mut goal = json!({"analysis": purpose, "text": line_of(s)?});
    if purpose == "cfd" && !flow.is_empty() {
        goal["flow"] = json!(flow);
    }
    let mut form = json!({"version": 1, "goal": goal, "settings": [], "limits": [], "limit_choices": [],
                          "add_local_size": false, "variables": [], "outputs": []});
    let el = or_dict(last(&ctl, "elements", &Value::Null, true)?);
    if purpose == "fea" {
        settings.extend(gmsh_rows(&ctl, facts)?);
    } else if truthy(&get(&el, "kind")?) {
        let kind = json!(text(&item(&el, "kind")?)?);
        settings.push(setting("elements.kind", &kind, false)?);
    }
    if purpose != "fea" {
        // (set all the same: named as not used, `_fit`. Flow cells are linear)
        let vm = or_dict(last(&ctl, "volume_mesher", &Value::Null, true)?);
        let order = match num(&get(&el, "order")?)? {
            Some(n) if n != 0.0 => int_of(n)?,
            _ => json!(1),
        };
        for (key, v) in [
            ("volume_mesher", get(&vm, "algorithm")?),
            ("elements.order", order),
        ] {
            if truthy(&v) && !equal(&v, &json!(1)) {
                settings.push(chosen(setting(key, &v, true)?, options_of(key, "fea", "")));
            }
        }
    }
    for c in &ctl {
        let (op, wh) = (get(c, "op")?, get(c, "where")?);
        if is(&op, "size")
            && let Some(n) = num(&get(c, "size_mm")?)?
        {
            if equal(&wh, &json!(["all"])) && wh.is_array() {
                settings.push(setting(BASE, &fv(n), true)?);
            } else {
                let at = place_of(&wh)?;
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
            let at = place_of(&w)?;
            let on = chosen(
                setting("refinement", &item(c, "on")?, true)?,
                options_of("refinement", purpose, ""),
            );
            settings.push(placed(on, &w, &at, false)?);
            for (key, field) in [
                ("refinement.points_per_circle", "points_per_circle"),
                ("refinement.through_thickness", "elements_through_thickness"),
            ] {
                if let Some(n) = num(&get(c, field)?)? {
                    let at = place_of(&w)?;
                    settings.push(placed(setting(key, &int_or0(n)?, true)?, &w, &at, false)?);
                }
            }
        } else if is(&op, "layers") && num(&get(c, "count")?)?.is_some() {
            for key in row_for::<2>(SHORT, "L").map_or("", |r| r[1]).split(' ') {
                let field = row_for::<7>(SETTINGS, key).map_or("", |s| s[4]);
                if let Some(v) = num(&get(c, field)?)? {
                    let at = place_of(&wh)?;
                    let v = pick(key == "layers.count", int_of(v)?, fv(v));
                    settings.push(placed(setting(key, &v, true)?, &wh, &at, false)?);
                }
            }
        } else if is(&op, "flow")
            && let Some(d) = get(c, "direction")?.as_str().filter(|d| FLOWS.contains(d))
        {
            let ways = options_of("flow.direction", purpose, "");
            settings.push(chosen(setting("flow.direction", &json!(d), true)?, ways));
        } else if is(&op, "ground") && truthy(&get(c, "up")?) {
            let on = found(c, "on")?.is_none_or(|v| truthy(&v));
            settings.push(chosen(
                setting("ground", &json!(on), true)?,
                options_of("ground", purpose, ""),
            ));
        } else if is(&op, "domain") {
            // (every box here reaches the same distance above and below, `top` before `bottom`: one row)
            let top = get(c, "top")?;
            let above = pick(num(&top)?.is_some(), top, get(c, "bottom")?);
            let unit = pick(is(&get(c, "unit")?, "lengths"), "body lengths", "mm");
            for [key, _, _, _, field, _, _] in
                rows::<7>(SETTINGS).filter(|r| r[0].starts_with("domain."))
            {
                let v = pick(key == "domain.top", above.clone(), get(c, field)?);
                if let Some(n) = num(&v)? {
                    let mut row = setting(key, &fv(n), true)?;
                    row["unit"] = json!(unit);
                    settings.push(row);
                }
            }
        }
    }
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
    form["outputs"] = Value::Array(outputs(&engine, &ctl)?);
    let mut places = Vec::new();
    for r in &settings {
        if truthy(&get(r, "where")?) {
            set_pair(
                &mut places,
                &json!(where_key(&r["where"])?),
                r["place"].clone(),
            )?;
        }
    }
    form["settings"] = Value::Array(settings);
    form["limits"] = Value::Array(limits);
    form["places"] = dict_value(places);
    with_commands_of(&form, s, facts)
}

/// `with_commands`: the form with everything else the plan's record holds (application/card_details).
fn with_commands_of(form: &Value, s: &Value, facts: &Value) -> R<Value> {
    let ctl = latest_of(&get(s, "controls")?)?;
    user_notes_rs::port::py::spread(form)?;
    let mut shown = Vec::new();
    for c in ctl {
        if card_details_rs::port::is_shown(&c)? {
            shown.push(c);
        }
    }
    let about = card_details_rs::port::about_of(facts, &group_names(&get(s, "controls")?)?)?;
    let mut form = merged(form, &json!({"commands": shown, "about": about}))?;
    fit(&mut form)?;
    Ok(form)
}

/// What `with_commands` leaves of the caller's own form: `{**form}` shares its rows, limits, files and variables, so
/// the ones the form kept come back with their ids (and a row with its place and label) as the result has them.
fn shared(was: &mut Value, new: &Value) {
    let bare = |v: &Value, drop: &[&str]| {
        let mut v = v.clone();
        if let Value::Object(m) = &mut v {
            m.retain(|k, _| !drop.contains(&k.as_str()));
        }
        v
    };
    for list in ["settings", "limits"] {
        let drop: &[&str] = pick(list == "settings", &["id", "place", "label"], &["id"]);
        let all = new[list].as_array().cloned().unwrap_or_default();
        let mut used = vec![false; all.len()];
        let mut own = was
            .get_mut(list)
            .and_then(Value::as_array_mut)
            .map(std::mem::take)
            .unwrap_or_default();
        let other = was
            .get_mut("other")
            .and_then(|o| o.get_mut(list))
            .and_then(Value::as_array_mut);
        for r in own
            .iter_mut()
            .chain(other.into_iter().flatten())
            .filter(|r| r.is_object())
        {
            if let Some(i) =
                (0..all.len()).find(|&i| !used[i] && bare(&all[i], drop) == bare(r, drop))
            {
                used[i] = true;
                *r = all[i].clone();
            }
        }
        if let Some(slot) = was.get_mut(list).filter(|v| v.is_array()) {
            *slot = Value::Array(own);
        }
    }
    for list in ["outputs", "variables"] {
        let fresh = new[list]
            .as_array()
            .is_some_and(|n| n.len() == was[list].as_array().map_or(0, Vec::len));
        if truthy(&was[list])
            && fresh
            && let Some(slot) = was.get_mut(list)
        {
            *slot = new[list].clone();
        }
    }
}

/// `d[key] = x` in a dict held as its items.
pub fn set_pair(d: &mut Vec<(Value, Value)>, key: &Value, x: Value) -> R<()> {
    hashable(key)?;
    match d.iter_mut().find(|(k, _)| equal(k, key)) {
        Some(slot) => slot.1 = x,
        None => d.push((key.clone(), x)),
    }
    Ok(())
}

// ------------------------------------------------------------------------------------------------
// the form fitted to the mesher

/// `_kind_of`: the kind of place a row is set on.
fn kind_of(row: &Value, places: &Value) -> R<&'static str> {
    let wh = get(row, "where")?;
    if wh.is_null()
        || (wh.is_array() && equal(&wh, &json!(["all"])))
        || is(&get(places, &where_key(&wh)?)?, WHOLE)
    {
        return Ok("wall");
    }
    Ok(pick(iterate(&wh)?.iter().any(is_dict), "region", "faces"))
}

/// `_limit_range`: what a limit may be on the mesher set.
pub fn range_on(table: Option<&Table>, metric: &str) -> R<Value> {
    let mut rng = items_of(&own_range(metric)).unwrap_or_default();
    if let Some(more) = table.and_then(|t| t.limit(metric)) {
        for (k, x) in items_of(more).unwrap_or_default() {
            set_pair(&mut rng, &k, x)?;
        }
    }
    Ok(dict_value(rng))
}

/// The settings row's op (`SETTINGS[key][2]`).
fn op_of(key: &Value) -> R<&'static str> {
    let row = key.as_str().and_then(|k| row_for::<7>(SETTINGS, k));
    row.map(|r| r[3])
        .ok_or_else(|| format!("KeyError: {}", repr(key).unwrap_or_default()))
}

/// `_not_used`: whether the mesher does nothing with this row, set beside `rows`.
fn not_used(row: &Value, rows: &[Value], table: &Table, places: &Value) -> R<bool> {
    let key = item(row, "key")?;
    if !table.has(&key)? {
        // (a row the mesher cannot make that stays on the card: Proceed refuses it, card_part.run_of)
        return Ok(!key.as_str().is_some_and(|k| table.stays.contains(&k)));
    }
    let op = op_of(&key)?;
    let k = key.as_str().unwrap_or_default();
    if !among(PLACED, k) {
        return Ok(false);
    }
    if !table.takes_place(op, kind_of(row, places)?) {
        return Ok(true);
    }
    let wh = get(row, "where")?;
    if ["layers.first", "layers.total"].contains(&k) && k != table.stack {
        for r in rows {
            if is(&item(r, "key")?, table.stack) && equal(&get(r, "where")?, &wh) {
                return Ok(true);
            }
        }
    }
    if !among(table.whole, op) {
        return Ok(false);
    }
    let mut last_set = Value::Null;
    for r in rows {
        if op_of(&item(r, "key")?)? == op {
            last_set = r.clone();
        }
    }
    Ok(!equal(&get(&last_set, "where")?, &wh))
}

/// `_fit`: the form with the rows the mesher set on it carries out, and no other; the rest kept aside.
pub fn fit(form: &mut Value) -> R<()> {
    let (engine, name, table) = mesher(form)?;
    let held = or_dict(Some(get(form, "other")?));
    let places = or_dict(Some(get(form, "places")?));
    let settings = iterate(&item(form, "settings")?)?;
    let mut mine = Vec::new();
    for r in &settings {
        let key = item(r, "key")?;
        mine.push(is(&key, "mesher") || starts(&key, &["part."])?);
    }
    let (own, rest): (Vec<_>, Vec<_>) = settings.into_iter().zip(mine).partition(|(_, m)| *m);
    let mine_rows: Vec<Value> = own.into_iter().map(|(r, _)| r).collect();
    let rest = rest.into_iter().map(|(r, _)| r);
    let mut rows: Vec<Value> = rest
        .filter(|r| !mine_rows.iter().any(|x| equal(x, r)))
        .collect();
    let other = get(&held, "settings")?;
    rows.extend(starred_or(&other)?);
    let mut limits = starred(&item(form, "limits")?)?;
    let other = get(&held, "limits")?;
    limits.extend(starred_or(&other)?);
    let gmsh = table
        .as_ref()
        .is_some_and(|t| t.rows.contains(&"volume_mesher"));
    if gmsh && !any_key(&rows, "volume_mesher")? {
        rows.extend(gmsh_rows(&[], &Value::Null)?);
    }
    // (the order the commands were set in, kept beside the rows)
    let was = get(form, "order")?;
    let mut order = starred_or(&was)?;
    for r in &rows {
        order.push(row_id(&item(r, "key")?, &get(r, "where")?)?);
    }
    let mut at: Vec<Value> = Vec::new();
    for x in order {
        hashable(&x)?;
        if !at.iter().any(|y| equal(y, &x)) {
            at.push(x);
        }
    }
    put(form, "order", Value::Array(at.clone()))?;
    let mut ranked = Vec::new();
    for r in rows {
        let key = item(&r, "key")?;
        let first = rank(&pick(
            starts(&key, &["layers."])?,
            json!("layers.count"),
            key.clone(),
        ));
        let id = row_id(&key, &get(&r, "where")?)?;
        ranked.push((
            (
                first,
                at.iter().position(|x| equal(x, &id)).unwrap_or_default(),
            ),
            r,
        ));
    }
    ranked.sort_by_key(|(k, _)| *k);
    let rows: Vec<Value> = ranked.into_iter().map(|(_, r)| r).collect();
    let mut out = Vec::new();
    let mut kept = Vec::new();
    for r in &rows {
        let unused = match &table {
            None => true,
            Some(t) => not_used(r, &rows, t, &places)?,
        };
        pick(unused, &mut out, &mut kept).push(r.clone());
    }
    for i in 0..kept.len() {
        let r = &kept[i];
        if let Some(t) = &table
            && !get(r, "where")?.is_null()
        {
            let spot = if among(t.whole, op_of(&item(r, "key")?)?) {
                json!(WHOLE)
            } else {
                let named = get(&places, &where_key(&item(r, "where")?)?)?;
                let own = get(r, "place")?;
                pick(truthy(&named), named, pick(truthy(&own), own, json!("")))
            };
            put(&mut kept[i], "place", spot)?;
        }
        if is(&item(&kept[i], "key")?, "domain.top") {
            let mut ground = json!(false);
            for g in &kept {
                if is(&item(g, "key")?, "ground") {
                    ground = item(g, "value")?;
                    break;
                }
            }
            let label = if truthy(&ground) {
                json!(ABOVE)
            } else {
                let own = item(&kept[i], "label")?;
                pick(is(&own, ABOVE), own, json!("Above and below"))
            };
            put(&mut kept[i], "label", label)?;
        }
    }
    let keeps = |lim: &Value| -> R<bool> {
        let Some(t) = &table else { return Ok(false) };
        let metric = item(lim, "metric")?;
        if !is(&metric, COUNT) {
            hashable(&metric)?;
            if metric.as_str().and_then(|m| t.limit(m)).is_none() {
                return Ok(false);
            }
        }
        let m = metric.as_str().unwrap_or_default();
        let most = get(&range_on(Some(t), m)?, "max")?;
        if m == COUNT {
            return Ok(t.count);
        }
        Ok(most.is_null() || number(&item(lim, "value")?)? <= number(&most)?)
    };
    let (mut taken, mut dropped) = (Vec::new(), Vec::new());
    for lim in limits {
        pick(keeps(&lim)?, &mut taken, &mut dropped).push(lim);
    }
    put(form, "settings", Value::Array([mine_rows, kept].concat()))?;
    put(form, "limits", Value::Array(taken))?;
    put(form, "other", json!({"settings": out, "limits": dropped}))?;
    let commands = items(&get(form, "commands")?)?;
    let about = get(form, "about")?;
    let (details, unused) = card_details_rs::port::lines_in(&commands, &about, table.as_ref())?;
    put(form, "details", Value::Array(details))?;
    let mut said = vec![left_out(
        &name,
        table.as_ref(),
        &out,
        &dropped,
        &places,
        &unused,
    )?];
    if truthy(&get(form, "earlier")?) {
        let earlier = controls_rs::port::join(", ", &iterate(&item(form, "earlier")?)?)?;
        said.push(NOT_USED_NOW.replace("{what}", &earlier));
    }
    let said: Vec<String> = said.into_iter().filter(|x| !x.is_empty()).collect();
    put(form, "left_out", json!(said.join(" ")))?;
    let faces = table
        .as_ref()
        .is_some_and(|t| t.rows.contains(&"size.local") && among(t.sizes, "faces"));
    put(form, "add_local_size", json!(faces))?;
    let offered = choices(form, table.as_ref())?;
    put(form, "limit_choices", Value::Array(offered))?;
    let offered = match table {
        Some(_) => outputs(&engine, &[])?,
        None => Vec::new(),
    };
    if !truthy(&item(form, "outputs")?) || offered.is_empty() {
        put(form, "outputs", Value::Array(offered))?;
    }
    finish_in(form)
}

/// `any(r["key"] == key for r in rows)`.
fn any_key(rows: &[Value], key: &str) -> R<bool> {
    for r in rows {
        if is(&item(r, "key")?, key) {
            return Ok(true);
        }
    }
    Ok(false)
}

/// `_left_out`: what was set that this mesher does nothing with, in one line; "" with nothing.
fn left_out(
    name: &str,
    table: Option<&Table>,
    rows: &[Value],
    limits: &[Value],
    places: &Value,
    unused: &[String],
) -> R<String> {
    let name = upper_first(name);
    if table.is_none() {
        let any = !rows.is_empty() || !limits.is_empty() || !unused.is_empty();
        return Ok(pick(
            any,
            format!("{name} takes your words from the chat, not settings."),
            String::new(),
        ));
    }
    let mut said = Vec::new();
    for r in rows {
        if !truthy(&get(r, "editable")?) {
            continue;
        }
        let wh = get(r, "where")?;
        let spot = if truthy(&wh) {
            get(places, &where_key(&wh)?)?
        } else {
            json!("")
        };
        let on = pick(
            truthy(&spot) && !is(&spot, WHOLE),
            format!(" on {}", text(&spot)?),
            String::new(),
        );
        said.push(concat(&item(r, "label")?, &on)?);
    }
    said.extend(unused.iter().cloned());
    for lim in limits {
        let label = text(&item(lim, "label")?)?;
        said.push(format!(
            "{label} {}",
            said_value(&item(lim, "value")?, &text_or_empty(&get(lim, "unit")?)?)?
        ));
    }
    Ok(pick(
        said.is_empty(),
        String::new(),
        format!("{name} does not use: {}.", joined_once(&said)),
    ))
}

/// `_choices`: what + Add limit offers.
fn choices(form: &Value, table: Option<&Table>) -> R<Vec<Value>> {
    let Some(t) = table else {
        return Ok(Vec::new());
    };
    let have = iterate(&item(form, "limits")?)?
        .iter()
        .map(|lim| item(lim, "metric"))
        .collect::<R<Vec<Value>>>()?;
    let mut out = Vec::new();
    for [m, ..] in rows::<4>(LIMITS) {
        if (t.limit(m).is_some() || (m == COUNT && t.count)) && !have.iter().any(|h| is(h, m)) {
            let mut offer = limit_choice(m);
            offer["range"] = range_on(table, m)?;
            out.push(offer);
        }
    }
    if row_of(form, BASE, &Value::Null)?.is_none() {
        let [_, _, label, _, _, unit, rng] = row_for(SETTINGS, BASE).unwrap_or([""; 7]);
        let rng = range_of(rng).unwrap_or_else(|| json!({}));
        out.push(json!({"metric": BASE, "label": label, "op": "==", "unit": unit, "range": rng}));
    }
    Ok(out)
}

/// `str + str`, Python's TypeError when the left is no str.
pub fn concat(left: &Value, right: &str) -> R<String> {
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

// ------------------------------------------------------------------------------------------------
// the rows read live, and the ids

/// `{**r, **more}` of two dicts.
fn merged(r: &Value, more: &Value) -> R<Value> {
    let mut all = user_notes_rs::port::py::spread(r)?;
    for (k, x) in user_notes_rs::port::py::spread(more)? {
        set_pair(&mut all, &k, x)?;
    }
    Ok(dict_value(all))
}

/// `_nth`: where a row stands on the card, in SETTINGS' order; one it does not have last.
fn rank(key: &Value) -> usize {
    let at = key
        .as_str()
        .and_then(|k| rows::<7>(SETTINGS).position(|r| r[0] == k));
    at.unwrap_or_else(|| rows::<7>(SETTINGS).count())
}

/// `with_live`: the form with the rows read as the card is drawn.
pub fn live(form: &Value, rows: &Value) -> R<Value> {
    if !truthy(rows) {
        return Ok(form.clone());
    }
    let (mut beside, mut valued) = (Vec::new(), Vec::new());
    for r in iterate(rows)? {
        match holds(&r, "value")? {
            true => valued.push(r),
            false => set_pair(&mut beside, &item(&r, "key")?, r)?,
        }
    }
    let mut mine = Vec::new();
    for r in items(&get(form, "settings")?)? {
        merged(&r, &json!({}))?;
        let key = item(&r, "key")?;
        hashable(&key)?;
        let more = beside
            .iter()
            .find(|(k, _)| equal(k, &key))
            .map_or(json!({}), |(_, x)| x.clone());
        mine.push(merged(&r, &more)?);
    }
    // (the part's rows first, then the plan's, the flow's and the far field's last in SETTINGS' order)
    let mut settings = Vec::new();
    for r in valued {
        pick(
            starts(&item(&r, "key")?, &["part."])?,
            &mut settings,
            &mut mine,
        )
        .push(r);
    }
    let mut last = Vec::new();
    for r in mine {
        pick(
            starts(&item(&r, "key")?, &["flow.", "ground", "domain."])?,
            &mut last,
            &mut settings,
        )
        .push(r);
    }
    let mut ranked = Vec::new();
    for r in last {
        ranked.push((rank(&item(&r, "key")?), r));
    }
    ranked.sort_by_key(|(k, _)| *k);
    settings.extend(ranked.into_iter().map(|(_, r)| r));
    let mut new = merged(form, &json!({"settings": settings}))?;
    finish_in(&mut new)?;
    Ok(new)
}

/// `_without_live`: the form as kept on the card - the rows read live go, but a default the user changed is the plan's.
pub fn without_live(form: &Value, rows: &Value) -> R<Value> {
    let mut read: Vec<(Value, Value)> = Vec::new();
    for r in &iterate(rows)? {
        if holds(r, "value")? {
            let id = row_id(&item(r, "key")?, &get(r, "where")?)?;
            let value = item(r, "value")?;
            set_pair(&mut read, &id, value)?;
        }
    }
    let mut kept = Vec::new();
    for r in iterate(&item(form, "settings")?)? {
        if starts(&item(&r, "key")?, &["part."])? {
            continue;
        }
        let id = item(&r, "id")?;
        hashable(&id)?;
        let same = read
            .iter()
            .find(|(k, _)| equal(k, &id))
            .is_some_and(|(_, v)| equal(v, &get(&r, "value").unwrap_or_default()));
        if !same {
            kept.push(r);
        }
    }
    let mut new = merged(form, &json!({"settings": kept}))?;
    finish_in(&mut new)?;
    Ok(new)
}

/// Port of `finish`: every row's id and the saved values, in place.
pub fn finish_in(form: &mut Value) -> R<()> {
    let mut saved: Vec<(Value, Value)> = Vec::new();
    for (i, r) in items(&get(form, "settings")?)?.iter().enumerate() {
        let id = row_id(&item(r, "key")?, &get(r, "where")?)?;
        put(row_mut(form, "settings", i)?, "id", id.clone())?;
        set_pair(&mut saved, &id, get(r, "value")?)?;
    }
    for d in items(&get(form, "details")?)? {
        for i in iterate(&item(&d, "items")?)? {
            set_pair(&mut saved, &item(&i, "id")?, json!(true))?;
        }
    }
    for r in card_details_rs::port::rows_in(form)? {
        set_pair(&mut saved, &item(&r, "id")?, get(&r, "value")?)?;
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
            set_pair(&mut saved, &id, value)?;
        }
    }
    put(form, "saved", dict_value(saved))
}

// ------------------------------------------------------------------------------------------------
// the exports

/// Port of `plan_line_off` (`src/meshpipeline/application/card_form_edit.py:217`).
pub fn plan_line_off(
    text: Value,
    controls: Value,
    was: Value,
    since: Option<Value>,
) -> Result<Value, String> {
    let _call = call();
    answer((|| {
        let since = unlone(since.unwrap_or_else(|| json!({"$tuple": []})))?;
        Ok(json!(line_off(
            &unlone(text)?,
            &unlone(controls)?,
            &unlone(was)?,
            &since
        )?))
    })())
}

/// Port of `plan_line` (`src/meshpipeline/application/card_form_edit.py:225`).
pub fn plan_line(s: Value) -> Result<Value, String> {
    let _call = call();
    answer(unlone(s).and_then(|s| Ok(json!(line_of(&s)?))))
}

/// Port of `plan_form` (`src/meshpipeline/application/card_form_edit.py:275`).
pub fn plan_form(
    s: Value,
    purpose: String,
    facts: Option<Value>,
    flow: Option<Value>,
) -> Result<Value, String> {
    let _call = call();
    let flow = unlone(flow.unwrap_or_else(|| json!("")));
    answer((|| {
        plan(
            &unlone(s)?,
            &purpose,
            &unlone(facts.unwrap_or_default())?,
            &text(&flow?)?,
        )
    })())
}

/// Port of `options` (`src/meshpipeline/application/card_form_edit.py:269`).
pub fn options(key: String, purpose: String, flow: String) -> Result<Vec<Value>, String> {
    Ok(options_of(&key, &purpose, &flow))
}

/// Port of `with_commands` (`src/meshpipeline/application/card_form_edit.py:375`).
pub fn with_commands(form: &mut Value, s: Value, facts: Value) -> Result<Value, String> {
    let _call = call();
    let mut held = unlone(form.clone()).map_err(out_err)?;
    let got = (|| with_commands_of(&held, &unlone(s)?, &unlone(facts)?))();
    if let Ok(new) = &got {
        shared(&mut held, new);
        *form = relone(held);
    }
    answer(got)
}

/// Port of `page_form` (`src/meshpipeline/application/card_form_edit.py:358`).
pub fn page_form(form: Value) -> Result<Value, String> {
    let _call = call();
    answer(unlone(form).and_then(|f| page(&f)))
}

/// `page_form`: the form as the page is sent it.
pub fn page(form: &Value) -> R<Value> {
    let all = items_of(form).ok_or_else(|| {
        let kind = type_name(form);
        format!("AttributeError: '{kind}' object has no attribute 'items'")
    })?;
    let kept = all
        .into_iter()
        .filter(|(k, _)| !KEPT.iter().any(|x| is(k, x)));
    Ok(dict_value(kept.collect()))
}

/// Port of `with_live` (`src/meshpipeline/application/card_form_edit.py:482`).
pub fn with_live(form: Value, rows: Value) -> Result<Value, String> {
    let _call = call();
    answer((|| live(&unlone(form)?, &unlone(rows)?))())
}

/// Port of `finish` (`src/meshpipeline/application/card_form_edit.py:514`).
pub fn finish(form: &mut Value) -> Result<Value, String> {
    let _call = call();
    let mut held = unlone(form.clone()).map_err(out_err)?;
    let done = finish_in(&mut held);
    *form = relone(held);
    done.map(|()| form.clone()).map_err(out_err)
}

// ================================================================================================
// the edits

const EDIT_ERROR: &str = "meshpipeline.application.card_form_edit.EditError";
const ROW_ERRORS: &str = "meshpipeline.application.card_form_edit.RowErrors";
const MAX_OPS: usize = 40;
const OPS: &str = "set add_limit remove_limit add_local_size remove_local_size set_detail remove_detail tick_output";
const OP_WORDS: &str = "<=|≤\n>=|≥\n<|<\n>|>\n==|=\n~|about";
/// A Save that sets both.
const ONE_SIZE: &str = "Set the base size or the element count, not both: they set the same thing.";
// engineer/controls
const QUALITY_LIMITS: &str = "max_non_ortho max_skewness max_aspect_ratio min_quality max_growth";
// application/study_lead.LABELS: key|label|unit, and _UNITS
const LEAD_LABELS: &str =
    "cells|Cells|\nnodes|Nodes|\nworst_shape|Worst shape|\nunder_floor|Elements under the floor|
base_size_mm|Base size|mm\ngrowth|Growth|\nlayers|Layers|\nfirst_layer_mm|First layer|mm
size_min_mm|Smallest element|mm\nsize_median_mm|Median element|mm\nsize_max_mm|Largest element|mm
layer_cover_pct|Layer cover|%\ny_plus_est_max|y+ estimate|\ncad_gap_max_mm|Distance to the CAD|mm
cells_across_min|Cells across thin walls|";
const LEAD_UNITS: &str = "_mm|mm\n_pct|%\n_s|s\n_deg|°";

// ------------------------------------------------------------------------------------------------
// Python's values

/// What a refused edit or Save is: the card's own refusal (EditError), the rows that can't work (RowErrors), or any
/// other Python error.
pub enum Fail {
    Edit(String),
    Rows(Vec<Value>),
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

/// `round(x, 6)`: the correctly rounded decimal, halves to even.
fn round6(x: f64) -> Value {
    fv(pick(
        x.is_finite(),
        format!("{x:.6}").parse().unwrap_or(x),
        x,
    ))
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

/// `[x for x in form[key] if x[field] != what]`, and the ones that are.
fn split_off(form: &mut Value, key: &str, field: &str, what: &str) -> R<Vec<Value>> {
    let (mut held, mut kept) = (Vec::new(), Vec::new());
    for x in iterate(&item(form, key)?)? {
        pick(is(&item(&x, field)?, what), &mut held, &mut kept).push(x);
    }
    put(form, key, Value::Array(kept))?;
    Ok(held)
}

// ------------------------------------------------------------------------------------------------
// a study's and a family's

/// `study_lead.label`: (label, unit) of a fact key.
pub fn lead_label(field: &str) -> (String, String) {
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

/// Port of `finish` on a form built here.
fn finished(mut form: Value) -> R<Value> {
    finish_in(&mut form)?;
    Ok(form)
}

/// A dict of str keys, in order.
fn pairs_dict(pairs: Vec<(&str, Value)>) -> Value {
    dict_value(pairs.into_iter().map(|(k, v)| (json!(k), v)).collect())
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
    finished(
        json!({"version": 1, "goal": pairs_dict(goal), "settings": [], "limits": limits,
                    "limit_choices": [], "add_local_size": false, "variables": variables, "outputs": []}),
    )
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
        let size = if get(&pay, "base_build")?.is_null() {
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
    finished(
        json!({"version": 1, "goal": goal, "settings": [], "limits": [], "limit_choices": [],
                    "add_local_size": false, "variables": variables, "outputs": []}),
    )
}

// ------------------------------------------------------------------------------------------------
// the edit ops

/// A range's bound: its key, whether a value fails it, and the words when it does.
type Check = (&'static str, fn(f64, f64) -> bool, &'static str);

/// `_in_range`.
pub fn in_range(rng: &Value, v: &Value, what: &str) -> Result<Value, Fail> {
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
pub fn places(wh: &Value) -> Result<Vec<Value>, Fail> {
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
        Some("set_detail" | "remove_detail") => json!(text_or_empty(&get(op, "id")?)?),
        _ => json!(""),
    };
    text(&id)
}

/// `_set`.
fn set_op(form: &mut Value, op: &mut Value) -> Result<String, Fail> {
    let key = text_or_empty(&get(op, "key")?)?;
    let wh = get(op, "where")?;
    let Some(spec) = row_for::<7>(SETTINGS, &key) else {
        return refuse("That setting is not on the card.");
    };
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
    let on = if truthy(&at) && !is(&at, WHOLE) {
        format!(" on {}", text(&item(&row, "place")?)?)
    } else {
        String::new()
    };
    let what = concat(&label, &on)?;
    let v = value_for(&row, &get(op, "value")?, &what)?;
    put(op, "value", v.clone())?;
    if key.starts_with("domain.") {
        put(op, "unit", get(&row, "unit")?)?;
    }
    if among(PLACED, &key) {
        let wh = list_of(&or_dict(Some(get(&row, "where")?)))?;
        put(op, "where", wh.clone())?;
        // (its command is the last one set of its kind now)
        let mut mine = Vec::new();
        for [k, _, _, cop, ..] in rows::<7>(SETTINGS) {
            if !cop.is_empty() && cop == spec[3] {
                mine.push(row_id(&json!(k), &wh)?);
            }
        }
        let at = items(&get(form, "order")?)?;
        let ours = |i: &Value| mine.iter().any(|m| equal(m, i));
        let (theirs, own): (Vec<Value>, Vec<Value>) = at.into_iter().partition(|i| !ours(i));
        put(form, "order", Value::Array([theirs, own].concat()))?;
    }
    let was = get(&row, "value")?;
    put(row_mut(form, "settings", i)?, "value", v.clone())?;
    Ok(format!(
        "{what}: {} → {}",
        choice_label(&row, &was)?,
        choice_label(&row, &v)?
    ))
}

/// Where `target` found its line, item and row on the form: (the line's place, "items" or "others" and the item's place
/// there, the row's place in the item), so an edit changes them in place.
type Spot = (usize, &'static str, usize, Option<usize>);

/// `card_details.target` on the form being edited, with where it found them.
fn spot_of(form: &Value, id: &str) -> R<Option<(Value, Value, Value, Spot)>> {
    let Some((d, i, r)) = card_details_rs::port::target_in(form, id)? else {
        return Ok(None);
    };
    let details = items(&get(form, "details")?)?;
    let di = details.iter().position(|x| *x == d).unwrap_or_default();
    let own = iterate(&d["items"]).unwrap_or_default();
    let at = [own.clone(), iterate(&d["others"]).unwrap_or_default()]
        .concat()
        .iter()
        .position(|x| *x == i);
    let at = at.unwrap_or_default();
    let (list, ii) = pick(
        at < own.len(),
        ("items", at),
        ("others", at.saturating_sub(own.len())),
    );
    let ri = iterate(&i["rows"])
        .unwrap_or_default()
        .iter()
        .position(|x| !r.is_null() && *x == r);
    Ok(Some((d, i, r, (di, list, ii, ri))))
}

/// The item (`row` None) or its row at `spot`, to change in place.
fn spot_mut(form: &mut Value, spot: Spot, row: bool) -> R<&mut Value> {
    let item = form["details"][spot.0][spot.1].get_mut(spot.2);
    let got = match (row, spot.3) {
        (true, Some(ri)) => item.and_then(|i| i["rows"].get_mut(ri)),
        _ => item,
    };
    // INFALLIBLE: target found it on this very form a moment before
    got.ok_or_else(|| "SystemError: the card's line is gone".into())
}

/// `' on ' + item['place'] if item['place'] else ''`.
fn on_place(it: &Value) -> R<String> {
    let place = item(it, "place")?;
    if !truthy(&place) {
        return Ok(String::new());
    }
    match place.as_str() {
        Some(p) => Ok(format!(" on {p}")),
        None => Err(format!(
            "TypeError: can only concatenate str (not \"{}\") to str",
            type_name(&place)
        )),
    }
}

/// `_set_detail`: a row inside one of the card's closed lines; "" is the mesher's own answer.
fn set_detail(form: &mut Value, op: &mut Value) -> Result<String, Fail> {
    let found = spot_of(form, &text_or_empty(&get(op, "id")?)?)?;
    let Some((line, it, row, spot)) = found.filter(|f| !f.2.is_null()) else {
        return refuse("That setting is not on the card.");
    };
    let label = item(&row, "label")?;
    if !truthy(&get(&row, "editable")?) {
        return refuse(format!("{} can't be changed on the card.", text(&label)?));
    }
    let key = text(&item(&row, "key")?)?;
    let (kind, field) = key.split_once('.').ok_or_else(|| {
        Fail::Py("ValueError: not enough values to unpack (expected 2, got 1)".into())
    })?;
    let what = format!(
        "{}{}, {}",
        text(&item(&line, "label")?)?,
        on_place(&it)?,
        lower(&text(&label)?)
    );
    let (v, was) = (get(op, "value")?, get(&row, "value")?);
    let open = get(&row, "allowed")?.is_null();
    let v = if open && strip(&pick(v.is_null(), Ok(String::new()), text(&v))?).is_empty() {
        if card_details_rs::port::required_of(kind)
            .iter()
            .any(|f| f == field)
        {
            let what = pick(truthy(&get(&row, "range")?), "number", "value");
            return refuse(format!("{} needs a {what}.", text(&label)?));
        }
        json!("")
    } else if open && get(&row, "range")?.is_null() {
        json!(strip(&text(&v)?))
    } else {
        value_for(&row, &v, &text(&label)?)?
    };
    let of = card_details_rs::port::named_in(form, &it, kind)?;
    let member = if card_details_rs::port::is_member(&row)? {
        text(&item(&row, "id")?)?
            .rsplit('.')
            .next()
            .unwrap_or_default()
            .to_owned()
    } else {
        String::new()
    };
    if !member.is_empty() && !truthy(&v) {
        let mut other = false;
        for (k, r) in iterate(&item(&it, "rows")?)?.iter().enumerate() {
            if equal(&item(r, "key")?, &item(&row, "key")?)
                && Some(k) != spot.3
                && truthy(&item(r, "value")?)
            {
                other = true;
                break;
            }
        }
        if !other {
            return refuse("Keep at least one of these.");
        }
    }
    *op = json!({"op": "set_detail", "of": of, "field": field, "value": v});
    if !member.is_empty() {
        op["member"] = json!(member);
    }
    changed(form, op, spot)?;
    put(spot_mut(form, spot, true)?, "value", v.clone())?;
    let mut row = row;
    put(&mut row, "value", v.clone())?;
    let said = |x: &Value| {
        pick(
            x.is_null() || is(x, ""),
            Ok("automatic".to_owned()),
            choice_label(&row, x),
        )
    };
    Ok(format!(
        "{what}: {} → {}",
        said(&was)?,
        pick(
            is(&v, ""),
            Ok("automatic".to_owned()),
            choice_label(&row, &v)
        )?
    ))
}

/// `_remove_detail`: a line's item off the card.
fn remove_detail(form: &mut Value, op: &mut Value) -> Result<String, Fail> {
    let found = spot_of(form, &text_or_empty(&get(op, "id")?)?)?;
    let Some((line, it, _, spot)) = found else {
        return refuse("That is not on the card.");
    };
    if !truthy(&get(&it, "removable")?) {
        return refuse("That is not on the card.");
    }
    let of = card_details_rs::port::named_in(form, &it, &text(&item(&line, "id")?)?)?;
    *op = json!({"op": "remove_detail", "of": of});
    changed(form, op, spot)?;
    Ok(format!(
        "Removed {}{}",
        lower(&text(&item(&line, "label")?)?),
        on_place(&it)?
    ))
}

/// `_changed`: the edit on the form's own commands, as a run makes it on the record's (card_details.change).
fn changed(form: &mut Value, op: &Value, spot: Spot) -> R<()> {
    let commands = get(form, "commands")?;
    let commands = pick(truthy(&commands), commands, json!([]));
    let (gone, come) = card_details_rs::port::change_in(&commands, op, &json!({}))?;
    let mut kept = items(&commands)?;
    for g in &gone {
        if let Some(at) = kept.iter().position(|c| c == g) {
            kept.remove(at);
        }
    }
    kept.extend(come.iter().cloned());
    put(form, "commands", Value::Array(kept))?;
    let kind = text(&get(&item(op, "of")?, "op")?)?;
    card_details_rs::port::moved_in(spot_mut(form, spot, false)?, &kind, &Value::Array(come))
}

/// `_limit_spec`.
fn limit_spec(form: &Value, metric: &str) -> R<Option<Value>> {
    match first_with(form, "limits", "metric", metric)? {
        None => Ok(first_with(form, "limit_choices", "metric", metric)?.map(|(_, x)| x)),
        held => Ok(held.map(|(_, x)| x)),
    }
}

/// `next((x for x in form.get(list) or [] if x.get(field) == value), None)`, with its place.
fn first_with(form: &Value, list: &str, field: &str, value: &str) -> R<Option<(usize, Value)>> {
    for (i, x) in items(&get(form, list)?)?.into_iter().enumerate() {
        if is(&get(&x, field)?, value) {
            return Ok(Some((i, x)));
        }
    }
    Ok(None)
}

/// `_add_limit`.
fn add_limit(form: &mut Value, op: &mut Value) -> Result<String, Fail> {
    let metric = text_or_empty(&get(op, "metric")?)?;
    if metric == BASE {
        return add_base(form, op);
    }
    let Some(spec) = limit_spec(form, &metric)? else {
        return refuse("That limit is not one this card offers.");
    };
    let rng = if row_for::<4>(LIMITS, &metric).is_some() {
        range_on(mesher(form)?.2.as_ref(), &metric)?
    } else {
        or_dict(Some(get(&spec, "range")?))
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
    Ok(format!("Added limit: {words}"))
}

/// `_add_base`: a base size where there was none; the op is the row's own from here on.
fn add_base(form: &mut Value, op: &mut Value) -> Result<String, Fail> {
    if first_with(form, "limit_choices", "metric", BASE)?.is_none() {
        return refuse("That limit is not one this card offers.");
    }
    let [_, _, label, _, _, unit, rng] = row_for::<7>(SETTINGS, BASE).unwrap_or([""; 7]);
    let v = in_range(&or_dict(range_of(rng)), &get(op, "value")?, label)?;
    *op = json!({"op": "set", "key": BASE, "value": v});
    let row = setting(BASE, &v, true)?;
    append(form, "settings", row)?;
    Ok(format!("Added {}: {}", lower(label), said_value(&v, unit)?))
}

/// `_remove_limit`.
fn remove_limit(form: &mut Value, op: &mut Value) -> Result<String, Fail> {
    let metric = text_or_empty(&get(op, "metric")?)?;
    let Some((i, lim)) = first_with(form, "limits", "metric", &metric)? else {
        return refuse("That limit is not on the card.");
    };
    if !truthy(&found(&lim, "removable")?.unwrap_or(Value::Bool(true))) {
        return refuse(format!(
            "{} can't be taken off the card.",
            text(&item(&lim, "label")?)?
        ));
    }
    without(form, "limits", i)?;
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
    let at = place(&wh, &Value::Null)?;
    // (`form.setdefault("places", {})[where_key] = place`)
    if found(form, "places")?.is_none() {
        put(form, "places", json!({}))?;
    }
    let mut named = item(form, "places")?;
    put(&mut named, &where_key(&wh)?, at.clone())?;
    put(form, "places", named)?;
    item(form, "settings")?;
    let row = placed(setting("size.local", &v, true)?, &wh, &at, true)?;
    append(form, "settings", row)?;
    Ok(format!(
        "Added local size: {} {}",
        text(&at)?,
        said_value(&v, "mm")?
    ))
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
    put(op, "where", list_of(&or_dict(Some(get(&row, "where")?)))?)?;
    Ok(format!(
        "Removed local size on {}",
        text(&item(&row, "place")?)?
    ))
}

/// `_tick`.
fn tick(form: &mut Value, op: &mut Value) -> Result<String, Fail> {
    let fmt = text_or_empty(&get(op, "format")?)?;
    let hit = first_with(form, "outputs", "format", &fmt)?;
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

/// `_take_off`: the base size or the count off the form, in words; "" when it was not on it.
fn take_off(form: &mut Value, what: &str) -> R<String> {
    let mut held = split_off(form, "settings", "key", what)?;
    held.extend(split_off(form, "limits", "metric", what)?);
    let mut said = Vec::new();
    for r in held {
        let label = item(&r, "label")?;
        let label = label.as_str().map(lower).ok_or_else(|| {
            format!(
                "AttributeError: '{}' object has no attribute 'lower'",
                type_name(&label)
            )
        })?;
        let unit = text_or_empty(&get(&r, "unit")?)?;
        said.push(format!(
            "{label} of {}",
            said_value(&item(&r, "value")?, &unit)?
        ));
    }
    Ok(said.join(" "))
}

/// `_length`: `f"{_clean(float(f'{v:.4g}')):,} mm"`.
pub fn length(v: f64) -> R<String> {
    let x: f64 = measured_setup_rs::port::g(v, 4).parse().unwrap_or(v);
    let shown = clean(&fv(x));
    if type_name(&shown) == "int" {
        return Ok(format!("{} mm", commas(&py_int(&shown)?)));
    }
    let digits = py_str(&shown)?;
    let (sign, body) = digits
        .strip_prefix('-')
        .map_or(("", digits.as_str()), |b| ("-", b));
    let whole = body.split('.').next().unwrap_or_default();
    if body.contains('e') || !whole.chars().all(|c| c.is_ascii_digit()) {
        return Ok(format!("{digits} mm"));
    }
    let grouped = commas(&whole.parse::<BigInt>().unwrap_or_default());
    Ok(format!("{sign}{grouped}{} mm", &body[whole.len()..]))
}

/// `_stack_height`: the layers' height together; inf where Python's float raises OverflowError.
fn stack_height(first: f64, n: &BigInt, growth: f64) -> R<f64> {
    let Some(many) = n.to_f64().filter(|m| m.is_finite()) else {
        return Ok(f64::INFINITY);
    };
    if (growth - 1.0).abs() < 1e-9 {
        return Ok(first * many);
    }
    if growth == 0.0 && many < 0.0 {
        return Err("ZeroDivisionError: 0.0 cannot be raised to a negative power".into());
    }
    // (C's `pow`, as CPython's float `**`: the exponent hidden so it is never rewritten as a product)
    let power = growth.powf(std::hint::black_box(many));
    if growth.is_finite() && power.is_infinite() {
        return Ok(f64::INFINITY);
    }
    Ok(first * (power - 1.0) / (growth - 1.0))
}

/// A row found that is truthy (`if row`).
fn set_row(r: &Option<Value>) -> Option<&Value> {
    r.as_ref().filter(|r| truthy(r))
}

/// `a / b` of floats, Python's ZeroDivisionError.
fn divide(a: f64, b: f64) -> R<f64> {
    if b == 0.0 {
        return Err("ZeroDivisionError: float division by zero".into());
    }
    Ok(a / b)
}

/// A row's `float(r["value"])`.
fn value_of(r: &Value) -> R<f64> {
    number(&item(r, "value")?)
}

/// `_impossible`: the values no mesh of this part can have, each said on a row this Save set.
fn impossible(
    form: &Value,
    set_now: &[(Value, Value)],
    ids: &[String],
    part: &Value,
) -> R<Vec<Value>> {
    let mut out: Vec<Value> = Vec::new();
    let mut long: Option<f64> = None;
    for v in items(&get(part, "size_mm")?)? {
        let x = number(&v)?;
        long = Some(long.map_or(x, |m| pick(x > m, x, m)));
    }
    let long = long.unwrap_or(0.0);
    let flow = is(&get(&or_dict(Some(get(form, "goal")?)), "analysis")?, "cfd");
    let at = |key: &Value| {
        set_now
            .iter()
            .find(|(k, _)| equal(k, key))
            .and_then(|(_, i)| i.as_u64())
    };
    let say = |out: &mut Vec<Value>, rows: &[Option<&Value>], why: String| -> R<()> {
        for r in rows.iter().flatten() {
            let id = row_id(&item(r, "key")?, &get(r, "where")?)?;
            hashable(&id)?;
            if let Some(i) = at(&id) {
                if !out.iter().any(|b| b["op"] == i) {
                    out.push(json!({"op": i, "id": ids[i as usize], "why": why}));
                }
                return Ok(());
            }
        }
        Ok(())
    };
    let base = row_of(form, BASE, &Value::Null)?.map(|(_, r)| r);
    for r in iterate(&item(form, "settings")?)? {
        let key = item(&r, "key")?;
        let why =
            if (is(&key, BASE) || is(&key, "size.local")) && long != 0.0 && value_of(&r)? >= long {
                "The part is {} long. The size must be smaller than that."
            } else if is(&key, BASE)
                && long != 0.0
                && flow
                && divide(long, value_of(&r)?)? > ceiling_cells()
            {
                "That is more cells than the biggest machine holds on a part {} long."
            } else {
                continue;
            };
        say(&mut out, &[Some(&r)], why.replace("{}", &length(long)?))?;
    }
    let mut count = None;
    for lim in iterate(&item(form, "limits")?)? {
        if is(&item(&lim, "metric")?, COUNT) {
            count = Some(lim);
            break;
        }
    }
    if let Some(c) = count
        && flow
        && value_of(&c)? > ceiling_cells()
        && let Some(i) = at(&json!(format!("limit:{COUNT}")))
    {
        // (`round(ceiling_cells(), -6)`: halves to even)
        let held = commas(&BigInt::from(
            ((ceiling_cells() / 1e6).round_ties_even() * 1e6) as i64,
        ));
        out.push(json!({"op": i, "id": ids[i as usize], "why": format!("The biggest machine holds about {held} cells.")}));
    }
    let mut wheres: Vec<(String, Value)> = Vec::new();
    for r in iterate(&item(form, "settings")?)? {
        if is(&item(&r, "key")?, "layers.count") {
            let (k, w) = (where_key(&get(&r, "where")?)?, get(&r, "where")?);
            match wheres.iter_mut().find(|(x, _)| *x == k) {
                Some(slot) => slot.1 = w,
                None => wheres.push((k, w)),
            }
        }
    }
    for (_, wh) in wheres {
        let row = |k: &str| -> R<Option<Value>> {
            Ok(row_of(form, &format!("layers.{k}"), &wh)?.map(|(_, r)| r))
        };
        let (n, first, growth, total) =
            (row("count")?, row("first")?, row("growth")?, row("total")?);
        let many = match set_row(&n) {
            Some(r) => py_int(&item(r, "value")?)?,
            None => BigInt::from(0),
        };
        if many == BigInt::from(0) || (first.is_none() && total.is_none()) {
            continue;
        }
        let g = set_row(&growth).map_or(Ok(1.0), value_of)?;
        let one = match set_row(&first) {
            Some(r) => value_of(r)?,
            None => divide(
                value_of(total.as_ref().unwrap_or(&Value::Null))?,
                stack_height(1.0, &many, g)?,
            )?,
        };
        let high = stack_height(one, &many, g)?;
        let cell = row_of(form, "size.local", &wh)?
            .map(|(_, r)| r)
            .filter(truthy)
            .or(base.clone());
        let stack = set_row(&first).or(total.as_ref());
        if let Some(cell) = &cell
            && one > value_of(cell)?
        {
            let (one, size) = (length(one)?, length(value_of(cell)?)?);
            let why = format!(
                "The first layer would be {one} high on cells of {size}. Make it thinner than the cells."
            );
            say(
                &mut out,
                &[stack, Some(cell), n.as_ref(), growth.as_ref()],
                why,
            )?;
            continue;
        }
        let opening = get(part, "opening_mm")?;
        let room = pick(truthy(&opening), number(&opening), Ok(0.0))? / 2.0;
        let mine = [stack, n.as_ref(), growth.as_ref()];
        if room != 0.0 && high >= room {
            let (tall, wide) = (length(high)?, length(2.0 * room)?);
            let why = format!(
                "The layers would be {tall} high together, and the narrowest opening is {wide} wide."
            );
            say(&mut out, &mine, why + " They must fit in half of it.")?;
        } else if long != 0.0 && high >= long {
            let tall = pick(high.is_finite(), length(high)?, "far too".into());
            let why = format!(
                "The layers would be {tall} high together, on a part {} long.",
                length(long)?
            );
            say(&mut out, &mine, why)?;
        }
    }
    Ok(out)
}

/// Every number the rows and limits of a form hold, by their ids (edit_form's `was` and `now`).
fn numbers_of(f: &Value) -> R<Numbers> {
    let mut out = Vec::new();
    let all = [
        starred_or(&get(f, "settings")?)?,
        starred_or(&get(f, "limits")?)?,
        card_details_rs::port::rows_in(f)?,
    ]
    .concat();
    for r in all {
        if truthy(&get(&r, "id")?)
            && type_name(&get(&r, "value")?) != "bool"
            && let Some(n) = num(&get(&r, "value")?)?
        {
            set_number(&mut out, item(&r, "id")?, n)?;
        }
    }
    Ok(out)
}

/// `edit_form`: (the form with the Save, what changed in plain words, the ops as checked).
fn edit(
    form: &Value,
    ops: &Value,
    kind: &str,
    part: &Value,
) -> Result<(Value, Vec<String>, Vec<Value>), Fail> {
    if !is_dict(form) || !truthy(form) {
        return refuse("This card has nothing to change on it.");
    }
    if kind != "plan" {
        return refuse("This card is changed through Opus: say in the chat what to change.");
    }
    let Some(ops) = ops.as_array().filter(|a| !a.is_empty()) else {
        return refuse("Nothing was changed.");
    };
    if ops.len() > MAX_OPS {
        return refuse(format!("Change at most {MAX_OPS} things at once."));
    }
    let mut new = form.clone();
    let ids = ops.iter().map(op_row_id).collect::<R<Vec<_>>>()?;
    // (the mesher last: a value is checked against the rows the user saw)
    let mut order = Vec::new();
    for (i, raw) in ops.iter().enumerate() {
        order.push((is_dict(raw) && is(&get(raw, "key")?, "mesher"), i));
    }
    order.sort_by_key(|(last, _)| *last);
    let (mut done, mut bad): (Vec<(usize, String, Value)>, Vec<Value>) = (Vec::new(), Vec::new());
    for (_, i) in order {
        let raw = &ops[i];
        let got = check_op(raw).and_then(|name| {
            let mut op = raw.clone();
            let words = match name.as_str() {
                "set" => set_op(&mut new, &mut op),
                "add_limit" => add_limit(&mut new, &mut op),
                "remove_limit" => remove_limit(&mut new, &mut op),
                "add_local_size" => add_local(&mut new, &mut op),
                "remove_local_size" => remove_local(&mut new, &mut op),
                "set_detail" => set_detail(&mut new, &mut op),
                "remove_detail" => remove_detail(&mut new, &mut op),
                _ => tick(&mut new, &mut op),
            }?;
            Ok((words, op))
        });
        match got {
            Ok((words, op)) => done.push((i, words, op)),
            Err(Fail::Edit(why)) => bad.push(json!({"op": i, "id": ids[i], "why": why})),
            Err(e) => return Err(e),
        }
    }
    let sets_of = |k: &str| -> R<Vec<usize>> {
        let mut out = Vec::new();
        for (i, _, op) in &done {
            let name = item(op, "op")?;
            if (is(&name, "set") || is(&name, "add_limit"))
                && (is(&get(op, "key")?, k) || is(&get(op, "metric")?, k))
            {
                out.push(*i);
            }
        }
        Ok(out)
    };
    let (base, count) = (sets_of(BASE)?, sets_of(COUNT)?);
    if let (Some(&b), Some(&c)) = (base.last(), count.last()) {
        bad.extend([b, c].map(|i| json!({"op": i, "id": ids[i], "why": ONE_SIZE})));
    }
    // (a count or a base size: the one just set is in force, and the other goes)
    for (other, mine) in [(COUNT, &base), (BASE, &count)] {
        if let Some(&i) = mine.last() {
            let gone = take_off(&mut new, other)?;
            if let Some(d) = done.iter_mut().find(|d| d.0 == i)
                && !gone.is_empty()
            {
                d.1 = format!("{} (instead of the {gone})", d.1);
            }
        }
    }
    let mut set_now = Vec::new();
    for (i, _, op) in &done {
        let key = if is(&item(op, "op")?, "set") {
            row_id(&json!(text(&get(op, "key")?)?), &get(op, "where")?)?
        } else {
            json!(ids[*i])
        };
        set_pair(&mut set_now, &key, json!(i))?;
    }
    bad.extend(impossible(
        &new,
        &set_now,
        &ids,
        &or_dict(Some(part.clone())),
    )?);
    if !bad.is_empty() {
        bad.sort_by_key(|r| r["op"].as_u64());
        return Err(Fail::Rows(bad));
    }
    fit(&mut new)?;
    for d in &mut done {
        if is(&get(&d.2, "key")?, "mesher") {
            let left = item(&new, "left_out")?;
            if truthy(&left) {
                d.1 = format!("{}. {}", d.1, text(&left)?);
            }
        }
    }
    done.sort_by_key(|d| d.0);
    let goal = or_dict(Some(get(&new, "goal")?));
    let (was, now) = (numbers_of(form)?, numbers_of(&new)?);
    let said = get(&goal, "text")?;
    let mut in_words = false;
    for op in &done {
        in_words = in_words || card_details_rs::port::said_in_words(&op.2)?;
    }
    if truthy(&said) && (!gone(&text(&said)?, &was, &now)?.is_empty() || in_words) {
        // (it says a value the user just changed: the rows say the plan)
        let mut goal = item(&new, "goal")?;
        put(&mut goal, "text", json!(""))?;
        put(&mut new, "goal", goal)?;
    }
    let (said, norm) = done.into_iter().map(|(_, w, op)| (w, op)).unzip();
    Ok((new, said, norm))
}

// ------------------------------------------------------------------------------------------------
// taken into the record

/// `c[key] = x` in a dict held as its items.
fn set_in(c: &mut Vec<(Value, Value)>, key: &str, x: Value) {
    let _ = set_pair(c, &json!(key), x);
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
    set_in(&mut c, "op", json!(op));
    let sources = py_dict(&pair(&c, "sources"))?;
    set_in(&mut c, "sources", dict_value(sources));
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
    let mut key = text(&get(op, "key")?)?;
    if key == "mesher" {
        return Ok(vec![
            json!({"$tuple": ["engine", text(&get(op, "value")?)?]}),
        ]);
    }
    if key == ROWS_WERE.0 {
        // (saved on an older card: its row is another one's now)
        let [_, _, _, cop, field, ..] = row_for::<7>(SETTINGS, ROWS_WERE.1).unwrap_or_default();
        key = ROWS_WERE.1.to_owned();
        if !get(&or_dict(last(ctl, cop, &Value::Null, true)?), field)?.is_null() {
            return Ok(Vec::new());
        }
    }
    let Some([_, _, _, cop, field, _, rng]) =
        row_for(SETTINGS, &key).filter(|_| !key.starts_with("part."))
    else {
        return Ok(Vec::new());
    };
    let wh = match key.as_str() {
        BASE => json!(["all"]),
        k if among(PLACED, k) => get(op, "where")?,
        _ => Value::Null,
    };
    let mut c = base(ctl, cop, &wh, wh.is_null())?;
    if !wh.is_null() {
        set_in(&mut c, "where", wh);
    }
    let unit = get(op, "unit")?;
    if cop == "domain" && truthy(&unit) {
        set_in(
            &mut c,
            "unit",
            json!(pick(is(&unit, "mm"), "mm", "lengths")),
        );
    }
    if cop == "ground" && !pair(&c, "up").is_some_and(|u| truthy(&u)) {
        let up = get(op, "up")?;
        set_in(
            &mut c,
            "up",
            json!(pick(truthy(&up), text(&up)?, "+z".into())),
        );
        sources_of(&mut c, |d| put(d, "up", src.clone()))?;
    }
    if key == "domain.top" {
        c.retain(|(k, _)| !is(k, "bottom"));
        sources_of(&mut c, |d| pop(d, "bottom"))?;
    }
    if cop == "elements" && !pair(&c, "kind").is_some_and(|k| truthy(&k)) {
        set_in(&mut c, "kind", json!(ELEMENT_KINDS.split(' ').next()));
    }
    let v = get(op, "value")?;
    let v = match num(&v)? {
        Some(n) if rng.starts_with("min") => int_of(n)?,
        _ => v,
    };
    set_in(&mut c, field, v);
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
    if row_for::<4>(LIMITS, &metric).is_none() {
        return Ok(Vec::new());
    }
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
        set_in(&mut c, &metric, item(op, "value")?);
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
    let ctl = latest_of(&get(s, "controls")?)?;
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
        Some("set_detail" | "remove_detail") => {
            let controls = get(s, "controls")?;
            let controls = pick(truthy(&controls), controls, json!([]));
            let (gone, come) = card_details_rs::port::change_in(&controls, op, &src)?;
            Ok(vec![
                json!({"$tuple": ["change", {"$tuple": [gone, come]}]}),
            ])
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

/// Port of `study_form` (`src/meshpipeline/application/card_form_edit.py:535`).
pub fn study_form(study: Value, points: Option<Value>) -> Result<Value, String> {
    let _call = call();
    let points = unlone(points.unwrap_or_default());
    answer(unlone(study).and_then(|s| study_of(&s, &points?)))
}

/// Port of `family_form` (`src/meshpipeline/application/card_form_edit.py:563`).
pub fn family_form(pay: Value) -> Result<Value, String> {
    let _call = call();
    answer(unlone(pay).and_then(family_of))
}

/// Port of `edit_form` (`src/meshpipeline/application/card_form_edit.py:668`).
pub fn edit_form(
    form: Value,
    ops: Value,
    kind: String,
    part: Option<Value>,
) -> Result<Value, String> {
    let _call = call();
    let read = (|| {
        Ok((
            unlone(form)?,
            unlone(ops)?,
            unlone(part.unwrap_or_default())?,
        ))
    })();
    let (form, ops, part) = read.map_err(out_err)?;
    match edit(&form, &ops, &kind, &part) {
        Ok((new, said, norm)) => answer(Ok(json!({"$tuple": [new, said, norm]}))),
        Err(Fail::Edit(why)) => Err(out_err(format!("{EDIT_ERROR}: {why}"))),
        Err(Fail::Rows(rows)) => Err(out_err(row_errors(&rows)?)),
        Err(Fail::Py(e)) => Err(out_err(e)),
    }
}

/// Port of `actions` (`src/meshpipeline/application/card_form_edit.py:927`).
pub fn actions(s: Value, op: Value, change_id: String) -> Result<Vec<Value>, String> {
    let _call = call();
    let got = unlone(s).and_then(|s| record_actions(&s, &unlone(op)?, &change_id));
    Ok(got.map_err(out_err)?.into_iter().map(relone).collect())
}

/// `edit_result` on values already read: {"form", "said", "ops"}, or {"refused": rows or words}.
pub fn result_of(form: &Value, ops: &Value, kind: &str, part: &Value) -> R<Value> {
    match edit(form, ops, kind, part) {
        Ok((new, said, norm)) => Ok(json!({"form": new, "said": said, "ops": norm})),
        Err(Fail::Edit(why)) => Ok(json!({"refused": why})),
        Err(Fail::Rows(rows)) => Ok(json!({"refused": rows})),
        Err(Fail::Py(e)) => Err(e),
    }
}

/// Port of `edit_result` (`src/meshpipeline/application/card_form_edit.py:1000`).
pub fn edit_result(
    form: Value,
    ops: Value,
    kind: String,
    part: Option<Value>,
) -> Result<Value, String> {
    let _call = call();
    let read = (|| {
        Ok((
            unlone(form)?,
            unlone(ops)?,
            unlone(part.unwrap_or_default())?,
        ))
    })();
    answer(read.and_then(|(f, o, p)| result_of(&f, &o, &kind, &p)))
}
