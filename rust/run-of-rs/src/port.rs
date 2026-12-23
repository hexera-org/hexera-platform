//! The Rust port of `src/meshpipeline/application/card_run.py`: what a press of Proceed gives the run, from one revision
//! of the card - the openings that count, the patches, why the mesher on the card cannot stand the part on a ground -
//! with the time it is confirmed at given. The part's rows and the flow's defaults are card-part-rows-rs's, the shown
//! form card-form-edit-rs's, the openings' names and patches confirmation-openings-rs's.

#![forbid(unsafe_code)]

use card_form_edit_rs::port::{item, put, row_mut, strip};
use card_part_rows_rs::port::{_size, default_rows, flow_direction, up_of};
use confirmation_openings_rs::port::py::{Obj, fv, round_to};
use confirmation_openings_rs::port::{Body, distinct_opening_names_data, patches_from};
use controls_rs::port::text;
use display_names_rs::port::lower;
use num_bigint::BigInt;
use serde_json::{Map, Value, json};
use turn_rs::port::dicts::{dict_value, hashable, items_of, marker, py_dict, py_type};
use turn_rs::port::{at, is_mapping, items, number, py_int, py_str, str_or_empty};
use vocabulary_rs::port::truthy;

type R<T> = Result<T, String>;

/// `plan_record.FEA`, `fea_check.STAGE_FEA`.
const FEA: &str = "fea";
/// `stage_inputs.CLOSED`
const CLOSED: &str = "not_an_opening";
/// `_OPENING_FIELDS`
const OPENING_FIELDS: &str = "centroid_mm normal diameter_mm inner_diameter_mm flow_area_mm2";
/// `engines/ground_plane.GROUND_PATCH`, `GROUND_ROLE`.
const GROUND_PATCH: &str = "ground";
const GROUND_ROLE: &str = "wall";
/// `engines/cfd_engineer.ROUTE_ENGINE`
const ROUTE_ENGINE: &str = "bodyfit";
/// The engines whose `ENGINE_CATALOG` spec has `supports_ground_plane` (engines/bodyfit/spec.py, engines/snappy/spec.py).
const GROUND_PLANE: [&str; 2] = ["bodyfit", "snappy"];
/// `engineer/catalog.ENGINES`: each engine's `name_user_reads`, `engine=said;...`.
const NAME_USER_READS: &str = "gmsh=gmsh;bodyfit=hex core;snappy=snappyHexMesh;cfmesh=cfMesh;vmtk=VMTK;netgen=Netgen;shell=the shell mesher";
/// `finish`'s lists whose items it gives an id: the list, the id's prefix, the field it is made from.
const TAGGED: &str = "limits limit: metric;outputs output: format;variables var: name";
/// The far field's sides and the rows that set them, `side=row;...`.
const SIDES: &str = "upstream=domain.upstream;downstream=domain.downstream;lateral=domain.sides;vertical=domain.top";

/// `plan_record.ANALYSES[analysis][1]` for each analysis in `RUN_PURPOSE`: its flow ("" for FEA).
const FLOWS: &str = "fea=;external_cfd=external;internal_cfd=internal";

/// `stage_inputs._positive`: `float(v)` when finite and above 0; None when `float()` refuses it (its TypeError or
/// ValueError; an int too large for a float is raised).
fn positive(v: &Value) -> R<Option<f64>> {
    match number(v) {
        Ok(x) => Ok((x.is_finite() && x > 0.0).then_some(x)),
        Err(e) if e.starts_with("TypeError") || e.starts_with("ValueError") => Ok(None),
        Err(e) => Err(e),
    }
}

/// A table's `a=b;...` pairs.
fn pairs(table: &'static str) -> impl Iterator<Item = (&'static str, &'static str)> {
    table.split(';').filter_map(|p| p.split_once('='))
}

/// The dict a `json!` object is.
fn obj(v: Value) -> Map<String, Value> {
    if let Value::Object(m) = v {
        m
    } else {
        Map::new()
    }
}

/// `[f(x) for x in items]`.
fn each(items: &[Value], f: impl Fn(&Value) -> R<Value>) -> R<Value> {
    items.iter().map(f).collect::<R<_>>().map(Value::Array)
}

/// `v or None`.
fn or_none(v: Value) -> Value {
    if truthy(&v) { v } else { Value::Null }
}

/// `str(v)[:n]`.
fn cut(text: String, n: usize) -> String {
    text.chars().take(n).collect()
}

/// An object of the class `kind` with these fields.
fn object(kind: &'static str, fields: Value) -> Obj {
    let map = obj(fields);
    Obj { kind, map }
}

/// The typed reference length: `_positive(stage.get("reference_length_mm")) if stage.get("reference_length_typed")`.
fn typed_length(stage: &Value) -> R<Option<f64>> {
    match truthy(&at(stage, "reference_length_typed")?) {
        true => positive(&at(stage, "reference_length_mm")?),
        false => Ok(None),
    }
}

// ------------------------------------------------------------------------------------------------ the openings

/// `far_field.flow_axis_of(axis)[0]`: the axis a flow runs along (+x when it says none).
fn axis_index(axis: &str) -> usize {
    let ax = lower(&strip(axis));
    match ax.strip_prefix(['+', '-']).unwrap_or(&ax).chars().next() {
        Some('y') => 1,
        Some('z') => 2,
        _ => 0,
    }
}

/// card_part_rows `_ruler(...)[0]` (`far_field.chosen_ruler` then `ruler_of`): the length one far-field body length
/// is, in mm.
fn ruler(typed: Option<f64>, size: &[f64], axis: &str) -> f64 {
    let i = axis_index(axis);
    let along = size[i];
    let across: Vec<f64> = (0..3).filter(|k| *k != i).map(|k| size[k]).collect();
    let (least, most) = (across[0].min(across[1]), across[0].max(across[1]));
    if let Some(t) = typed {
        return t;
    }
    let flat = least > 0.0 && least >= 3.0 * along.max(0.0);
    let reference = if flat { most } else { along };
    if reference > 0.0 {
        return reference;
    }
    let widest = size.iter().copied().fold(f64::NEG_INFINITY, f64::max);
    if widest == 0.0 { 1.0 } else { widest }
}

/// `openings_of` with each opening as a dict of its fields (`openings_data`).
fn openings(stage: &Value) -> R<Vec<Value>> {
    let mut rows = Vec::new();
    for o in items(&at(stage, "openings")?)? {
        if !is_mapping(&o) || at(&o, "id")?.is_null() {
            continue;
        }
        if !truthy(&at(&o, "set")?) && at(&o, "role")? != CLOSED {
            continue;
        }
        // (a rectangle keeps its sides alone: its equal-area diameter beside them would make a circle of it)
        let sides = at(&o, "shape")? != "circle";
        let id = at(&o, "id")?;
        let named = at(&o, "name")?;
        let name = match truthy(&named) {
            true => py_str(&named)?,
            false => format!("opening_{}", py_str(&id)?),
        };
        let side = |key: &str| -> R<Value> { if sides { at(&o, key) } else { Ok(Value::Null) } };
        let mut row = obj(
            json!({ "id": id, "name": cut(name, 40), "role": at(&o, "role")?,
            "width_mm": side("width_mm")?, "height_mm": side("height_mm")? }),
        );
        for k in OPENING_FIELDS.split(' ') {
            row.insert(k.into(), at(&o, k)?);
        }
        rows.push(Value::Object(row));
    }
    distinct_opening_names_data(Value::Array(rows))
}

/// `patches_of`: the set inlets and outlets of a flow through the part with where each is; [] round a body.
fn patches(stage: &Value) -> R<Vec<Value>> {
    if at(stage, "flow")? != "internal" {
        return Ok(Vec::new());
    }
    let openings = openings(stage)?;
    let objs = openings
        .iter()
        .map(|o| object("_Opening", o.clone()))
        .collect();
    let namespace = json!({ "flow": "internal", "openings": openings });
    patches_from(&Body {
        obj: object("types.SimpleNamespace", namespace),
        openings: objs,
    })
}

// ------------------------------------------------------------------------------------------------ the ground

/// `says`: what the one plan line calls an engine.
fn says(name: &str) -> String {
    let found = pairs(NAME_USER_READS).find(|(n, _)| *n == name);
    found.map_or(name, |(_, said)| said).to_owned()
}

/// `_no_ground`: why the mesher on the card cannot stand the part on a ground, with the way on; "" when it can.
fn no_ground(form: &Value) -> R<String> {
    let mut row = json!({});
    for r in items(&at(form, "settings")?)? {
        if at(&r, "key")? == "mesher" && !truthy(&at(&r, "where")?) {
            row = r;
            break;
        }
    }
    let value = at(&row, "value")?;
    let name = match truthy(&value) {
        true => py_str(&value)?,
        false => ROUTE_ENGINE.to_owned(),
    };
    let lays: Vec<&str> = card_form_base_rs::port::meshers()
        .filter(|(m, flow)| *flow == "external" && GROUND_PLANE.contains(m))
        .map(|(m, _)| m)
        .collect();
    // (every engine of ENGINE_CATALOG is implemented, so its keys are engine_names())
    if lays.contains(&name.as_str()) || !registry_rs::port::engine_names()?.contains(&name) {
        return Ok(String::new());
    }
    let ways: Vec<String> = lays.iter().map(|m| says(m)).collect();
    Ok(format!(
        "{} cannot stand the part on a ground. Set On the ground to No, or choose {} as the mesher",
        says(&name),
        ways.join(" or ")
    ))
}

// ------------------------------------------------------------------------------------------------ the run

/// `_scale_numbers` (confirm_scale): a number re-read by `k`, rounded to 6 places; lists alike.
fn scale_numbers(v: &Value, k: f64) -> R<Value> {
    if matches!(py_type(v), "int" | "float") {
        return Ok(fv(round_to(number(v)? * k, 6)));
    }
    if let Value::Array(items) = v {
        return each(items, |x| scale_numbers(x, k));
    }
    Ok(v.clone())
}

/// `geometry_check.rescaled_lengths` (confirm_scale): every length in a facts dict re-read by factor `k`.
fn rescaled(value: &Value, k: f64) -> R<Value> {
    if let Some(pairs) = items_of(value) {
        let mut out = Vec::new();
        for (key, v) in pairs {
            let Some(name) = key.as_str() else {
                let kind = py_type(&key);
                return Err(format!(
                    "AttributeError: '{kind}' object has no attribute 'endswith'"
                ));
            };
            let got = if name.ends_with("_mm2") || name.ends_with("_m2") {
                scale_numbers(&v, k * k)?
            } else if name.ends_with("_mm") || name.ends_with("_m") {
                // (`key in ("bbox_min_m", "bbox_max_m")` ends with "_m" too)
                scale_numbers(&v, k)?
            } else {
                rescaled(&v, k)?
            };
            out.push((key, got));
        }
        return Ok(dict_value(out));
    }
    if marker(value).is_none()
        && let Value::Array(items) = value
    {
        return each(items, |x| rescaled(x, k));
    }
    Ok(value.clone())
}

/// `{r.get("key"): r for r in settings or [] if not r.get("where")}`, read by str key: the last row of each.
fn rows_by_key(shown: &Value) -> R<Map<String, Value>> {
    let mut out = Map::new();
    for r in items(&at(shown, "settings")?)? {
        if truthy(&at(&r, "where")?) {
            continue;
        }
        let key = at(&r, "key")?;
        hashable(&key)?;
        if let Value::String(k) = key {
            out.insert(k, r);
        }
    }
    Ok(out)
}

/// `(rows.get(key) or {}).get(field)`.
fn row_field(rows: &Map<String, Value>, key: &str, field: &str) -> R<Value> {
    match rows.get(key) {
        Some(r) if truthy(r) => at(r, field),
        _ => Ok(Value::Null),
    }
}

/// What `card_form_edit.with_live` leaves on the form it was given: `finish` sets each limit's, output's and
/// variable's id on the dict `{**form, "settings": ...}` shares with it, so the card's own form carries them after the
/// call. When with_live raised (`failed`), only as far as that loop came, if the error was raised there.
fn ids_given(form: &mut Value, failed: Option<&String>) -> R<()> {
    let mut held = form.clone();
    let tagged: R<()> = (|| {
        for tag in TAGGED.split(';') {
            let [list, prefix, field]: [&str; 3] =
                std::array::from_fn(|i| tag.split(' ').nth(i).unwrap_or(""));
            for (i, x) in items(&at(&held, list)?)?.iter().enumerate() {
                let id = json!(format!("{prefix}{}", text(&item(x, field)?)?));
                put(row_mut(&mut held, list, i)?, "id", id)?;
            }
        }
        Ok(())
    })();
    match (failed, tagged) {
        (None, Ok(())) => *form = held,
        (None, Err(e)) => return Err(e),
        (Some(e), Err(here)) if *e == here => *form = held,
        (Some(_), _) => {}
    }
    Ok(())
}

/// `run_of_at`: what Proceed gives the run, from one revision of the card.
fn run_of(form: &mut Option<Value>, part: &Value, confirmed_at: f64) -> R<Value> {
    let to = str_or_empty(&at(part, "analysis")?)?;
    let Some((_, flow)) = pairs(FLOWS).find(|(a, _)| *a == to) else {
        return Err("ValueError: the card does not say what the part is meshed for".into());
    };
    if to == FEA {
        let record = json!({ "check_mode": FEA });
        let out =
            json!({ "analysis": to, "input_kind": "solid-body", "patches": [], "record": record });
        return Ok(out);
    }
    let mut stage = dict_value(py_dict(&Some(at(part, "stage")?))?);
    let now = positive(&at(part, "scale_to_m")?)?;
    let was = positive(&at(&stage, "scale_to_m")?)?;
    if let (Some(now), Some(was)) = (now, was)
        && (now / was - 1.0).abs() > 1e-9
    {
        let mut kept = items_of(&stage).unwrap_or_default();
        kept.retain(|(k, _)| k != "scale_to_m");
        let mut pairs = items_of(&rescaled(&dict_value(kept), now / was)?).unwrap_or_default();
        pairs.push((json!("scale_to_m"), fv(now)));
        stage = dict_value(pairs);
    }
    // (a flow around the part is meshed from its outside, whatever the file is)
    let kind = match flow {
        "external" => "body-surface".to_owned(),
        _ => str_or_empty(&at(&stage, "input_kind")?)?,
    };
    if kind.is_empty() {
        return Err("ValueError: the card does not say what the file is".into());
    }
    let named = cut(str_or_empty(&at(&stage, "part")?)?, 80);
    let mut record = obj(json!({ "flow": flow, "input_kind": kind, "part": named,
        "size_mm": at(&stage, "size_mm")?, "seed_point_mm": null, "openings": [], "scale_to_m": now.or(was).map_or(Value::Null, fv),
        "unit": or_none(at(part, "unit")?), "up_axis": or_none(at(&stage, "up_axis")?), "check_mode": "" }));
    let mut patched = patches(&stage)?;
    let out = json!({ "analysis": to, "input_kind": kind, "patches": null, "record": null });
    let mut out = obj(out);
    if flow == "internal" {
        let leaks = at(&stage, "leaks")?;
        record.insert("openings".into(), Value::Array(openings(&stage)?));
        record.insert("seed_point_mm".into(), at(&stage, "seed_point_mm")?);
        if is_mapping(&leaks) && truthy(&at(&leaks, "found")?) {
            let close = match truthy(&at(&leaks, "off")?) {
                true => json!(0),
                false => positive(&at(&leaks, "close_up_to_mm")?)?.map_or(json!(0), fv),
            };
            record.insert("close_leaks_mm".into(), close);
        }
    } else {
        let given = form.clone().filter(truthy);
        let first = given.clone().unwrap_or_else(|| json!({ "settings": [] }));
        let defaults = default_rows(given.clone().unwrap_or_else(|| json!({})), stage.clone())?;
        // (with_live gives the card's own form its ids when it has rows to add: see `ids_given`)
        let touched = given.is_some() && !defaults.is_empty();
        let shown = card_form_edit_rs::port::with_live(first, Value::Array(defaults));
        if let (true, Some(form)) = (touched, form.as_mut()) {
            ids_given(form, shown.as_ref().err())?;
        }
        let shown = shown?;
        let rows = rows_by_key(&shown)?;
        let said = row_field(&rows, "flow.direction", "value")?;
        let axis = match truthy(&said) {
            true => py_str(&said)?,
            false => flow_direction(stage.clone())?,
        };
        out.insert("flow_axis".into(), json!(axis));
        let grounded = truthy(&row_field(&rows, "ground", "value")?);
        record.insert("up_axis".into(), up_of(form.clone(), stage.clone())?);
        if grounded {
            let why = no_ground(&shown)?;
            if !why.is_empty() {
                return Err(format!("ValueError: {why}"));
            }
            // (the ground's name beside the others: the part's wall and the far field are the mesher's own,
            // engines/declared_boundary.boundary_of)
            patched.push(json!({ "name": GROUND_PATCH, "type": GROUND_ROLE }));
        }
        let reference = typed_length(&stage)?;
        if let Some(r) = reference {
            out.insert("reference_length_m".into(), fv(r / 1000.0));
        }
        let ruler = match _size(stage.clone())? {
            // (card_part_rows._ruler reads the typed length again: the same value)
            Some(size) if !size.is_empty() => {
                Some(ruler(reference, &size, &axis)).filter(|r| *r != 0.0)
            }
            _ => None,
        };
        let mut ext = Map::new();
        for (name, key) in pairs(SIDES) {
            let Some(value) = positive(&row_field(&rows, key, "value")?)? else {
                continue;
            };
            let in_mm = row_field(&rows, key, "unit")? == "mm";
            if !in_mm || ruler.is_some() {
                let x = ruler.filter(|_| in_mm).map_or(value, |r| value / r);
                let shown = measured_setup_rs::port::g(x, 6);
                ext.insert(name.into(), fv(shown.parse().unwrap_or(x)));
            }
        }
        if !ext.is_empty() {
            out.insert("requested_extents".into(), Value::Object(ext));
        }
        let air = at(&stage, "air_region")?;
        let answer = |air: &Value| -> R<bool> {
            let answer = at(air, "answer")?;
            Ok(!truthy(&answer) || py_int(&answer)? == BigInt::from(0))
        };
        let air = if is_mapping(&air) {
            json!(answer(&air)?)
        } else {
            Value::Null
        };
        let (typed, reference) = (reference.is_some(), reference.map_or(Value::Null, fv));
        let fields = json!({ "flow_axis": axis, "grounded": grounded, "reference_length_mm": reference,
            "reference_length_typed": typed, "air_region": air });
        record.extend(obj(fields));
    }
    record.insert("patches".into(), Value::Array(patched.clone()));
    record.insert("confirmed_at".into(), fv(confirmed_at));
    out.insert("patches".into(), Value::Array(patched));
    out.insert("record".into(), Value::Object(record));
    Ok(Value::Object(out))
}

/// Port of `patches_of` (`src/meshpipeline/application/card_run.py:47`).
pub fn patches_of(stage: serde_json::Value) -> Result<Vec<serde_json::Value>, String> {
    patches(&stage)
}

/// Port of `_no_ground` (`src/meshpipeline/application/card_run.py:58`).
pub fn _no_ground(form: serde_json::Value) -> Result<String, String> {
    no_ground(&form)
}

/// Port of `run_of_at` (`src/meshpipeline/application/card_run.py:77`).
pub fn run_of_at(
    form: &mut Option<serde_json::Value>,
    part: serde_json::Value,
    confirmed_at: f64,
) -> Result<serde_json::Value, String> {
    run_of(form, &part, confirmed_at)
}

/// Port of `openings_data` (`src/meshpipeline/application/card_run.py:146`).
pub fn openings_data(stage: serde_json::Value) -> Result<Vec<serde_json::Value>, String> {
    openings(&stage)
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn fea_gives_a_solid_and_an_unknown_analysis_is_refused() {
        let got = run_of_at(&mut None, json!({ "analysis": "fea" }), 1.5).unwrap();
        assert_eq!(got["record"], json!({ "check_mode": "fea" }));
        let err = run_of_at(&mut None, json!({ "analysis": "cfd" }), 1.5).unwrap_err();
        assert!(err.starts_with("ValueError: the card does not say what the part is meshed for"));
    }

    #[test]
    fn a_flow_around_the_part_reads_the_card_and_the_ground_needs_a_mesher_that_lays_one() {
        let run = |mesher: &str, ground: bool| {
            let mut form = Some(json!({ "settings": [{ "key": "mesher", "value": mesher },
                { "key": "ground", "value": ground }, { "key": "domain.upstream", "value": 2100.0, "unit": "mm" }],
                "limits": [{ "metric": "elements" }] }));
            let part = json!({ "analysis": "external_cfd", "scale_to_m": 0.001, "stage": { "flow": "external",
                "size_mm": [4200.0, 1800.0, 1450.0], "flow_axis": "+x", "air_region": { "answer": 0 } } });
            (run_of_at(&mut form, part, 7.25), form.unwrap_or_default())
        };
        let (got, form) = run("bodyfit", false);
        let got = got.unwrap();
        assert_eq!(got["requested_extents"]["upstream"], json!(0.5));
        assert_eq!(
            (&got["record"]["confirmed_at"], &got["record"]["air_region"]),
            (&json!(7.25), &json!(true))
        );
        assert_eq!(form["limits"][0]["id"], "limit:elements");
        let err = run("cfmesh", true).0.unwrap_err();
        assert!(err.ends_with("cfMesh cannot stand the part on a ground. Set On the ground to No, or choose hex core or snappyHexMesh as the mesher"));
        assert_eq!(
            run("snappy", true).0.unwrap()["patches"],
            json!([{ "name": "ground", "type": "wall" }])
        );
    }
}
