//! The Rust port of `src/meshpipeline/application/card_part_rows.py`: the part's rows on the card and the flow's
//! defaults beside the plan's own, what the card still needs of the part before Proceed, and the part's own size.
//! The far field's ruler and margins are `engines/far_field.py`'s (`chosen_ruler`, `ruler_of`, `margins_from` with
//! nothing stated), the openings still due `stage_inputs.openings_due`'s.

#![forbid(unsafe_code)]

use card_form_edit_rs::port::{SETTINGS, clean, fv, range_of, row_for, strip};
use display_names_rs::port::lower;
use ground_plane_rs::port::{dict, iterate, type_name};
use serde_json::{Map, Value, json};
use turn_rs::port::dicts::{hashable, items_of};
use turn_rs::port::{at, at_or, is_mapping, items, number, py_str, str_or_empty};
use vocabulary_rs::port::truthy;

type R<T> = Result<T, String>;

pub const UNIT: &str = "part.unit";
pub const FILE: &str = "part.file";
pub const FLOW: &str = "part.flow";
pub const REFERENCE: &str = "part.reference";
pub const OPENING: &str = "part.opening";
/// Each row's choices, `value=label;...` (`UNITS`, `FILES`, `FLOWS`, `ROLES`).
const UNITS: &str = "mm=Millimetres;cm=Centimetres;m=Metres;in=Inches";
const FILES: &str = "body-surface=Hollow wall;fluid-domain=Fluid volume;solid-body=Solid body;solid-assembly=Assembly";
const FLOWS: &str = "external=Around the part;internal=Through the part";
const ROLES: &str = "inlet=Inlet;outlet=Outlet;not_an_opening=Not an opening";
const CHOOSE: &str = "Choose";
/// `stage_inputs.CLOSED`
const CLOSED: &str = "not_an_opening";
/// `card_form._FLOWS`
const DIRECTIONS: [&str; 6] = ["+x", "-x", "+y", "-y", "+z", "-z"];
const ABOVE: &str = "Above";
const ABOVE_AND_BELOW: &str = "Above and below";
/// `_MARGINS` with `far_field.DEFAULT_MARGINS` and `FLAT_MARGINS` (a body flat across the flow) beside each.
const MARGINS: [(&str, f64, f64); 4] = [
    ("domain.upstream", 10.0, 5.0),
    ("domain.downstream", 20.0, 10.0),
    ("domain.sides", 10.0, 5.0),
    ("domain.top", 10.0, 5.0),
];
pub const SET_OPENINGS: &str = "Set {due} here or on the part. Proceed opens then.";
/// The far field's ground row (`default_rows`), and what the card says when its mesher cannot lay that ground.
pub const GROUND: &str = "ground";
pub const SET_GROUND: &str = "{why}. Proceed opens then.";
/// `engines/cfd_engineer.ROUTE_ENGINE`
const ROUTE_ENGINE: &str = "bodyfit";
/// The engines whose `ENGINE_CATALOG` spec has `supports_ground_plane` (engines/bodyfit/spec.py, engines/snappy/spec.py).
const GROUND_PLANE: [&str; 2] = ["bodyfit", "snappy"];
/// `engineer/catalog.ENGINES`: each engine's `name_user_reads`, `engine=said;...`.
const NAME_USER_READS: &str = "gmsh=gmsh;bodyfit=hex core;snappy=snappyHexMesh;cfmesh=cfMesh;vmtk=VMTK;netgen=Netgen;shell=the shell mesher";

pub const PLAN_OF_OTHER: &str = "The plan on this card is for {had}, and the part is set for {now}. Ask Opus for the plan in the chat.";
/// `plan_record.WHAT`, by analysis.
fn what(analysis: &str) -> &'static str {
    match analysis {
        "fea" => "an FEA solid (structural)",
        "external_cfd" => "CFD, the flow around the part",
        "internal_cfd" => "CFD, the flow through the part",
        _ => "CFD, through or around not said yet",
    }
}

/// `stage_inputs._positive`: `float(v)` when finite and above 0; None when `float()` refuses it (its TypeError or
/// ValueError; an int too large for a float is raised).
fn positive(v: &Value) -> R<Option<f64>> {
    match number(v) {
        Ok(x) => Ok((x.is_finite() && x > 0.0).then_some(x)),
        Err(e) if e.starts_with("TypeError") || e.starts_with("ValueError") => Ok(None),
        Err(e) => Err(e),
    }
}

fn is(v: &Value, text: &str) -> bool {
    v.as_str() == Some(text)
}

/// `float(f"{x:.{p}g}")`.
fn rounded(x: f64, p: usize) -> f64 {
    measured_setup_rs::port::g(x, p).parse().unwrap_or(x)
}

/// `key in d` of a mapping.
fn has(v: &Value, key: &str) -> bool {
    items_of(v).is_some_and(|items| items.iter().any(|(k, _)| is(k, key)))
}

/// `card_form._setting`.
fn setting(
    key: &str,
    value: &Value,
    editable: bool,
    allowed: Option<Value>,
    wh: Option<Value>,
    unit: Option<Value>,
) -> R<Value> {
    let [_, stage, label, _, _, own_unit, rng] =
        row_for::<7>(SETTINGS, key).ok_or_else(|| format!("KeyError: '{key}'"))?;
    let mut row = Map::new();
    row.insert("stage".into(), json!(stage));
    row.insert("key".into(), json!(key));
    row.insert("label".into(), json!(label));
    row.insert("value".into(), clean(value));
    row.insert("unit".into(), unit.unwrap_or_else(|| json!(own_unit)));
    row.insert("editable".into(), json!(editable));
    match (allowed, range_of(rng)) {
        (Some(allowed), _) => {
            row.insert("allowed".into(), allowed);
        }
        (None, Some(rng)) => {
            row.insert("range".into(), rng);
        }
        (None, None) => {}
    }
    if let Some(wh) = wh {
        row.insert("where".into(), wh);
        row.insert("place".into(), json!(""));
    }
    Ok(Value::Object(row))
}

/// `_choices` then `_setting`: a value not known yet is said as a choice still to make.
fn choice(key: &str, value: &Value, options: &str, can: bool, wh: Option<Value>) -> R<Value> {
    let options = options.split(';').filter_map(|o| o.split_once('='));
    let mut allowed: Vec<Value> = options
        .clone()
        .map(|(v, label)| json!({"value": v, "label": label}))
        .collect();
    let value = if options.clone().any(|(v, _)| is(value, v)) {
        value.clone()
    } else {
        allowed.insert(0, json!({"value": "", "label": CHOOSE}));
        json!("")
    };
    setting(key, &value, can, Some(Value::Array(allowed)), wh, None)
}

/// `part_rows`.
pub fn part_rows(
    stage: Value,
    unit: String,
    editable: bool,
    axis: String,
) -> Result<Vec<Value>, String> {
    let mut rows = vec![choice(UNIT, &json!(unit), UNITS, editable, None)?];
    if !truthy(&stage) {
        return Ok(rows);
    }
    if is(&at(&stage, "flow")?, "external") {
        rows.push(choice(FLOW, &json!("external"), FLOWS, true, None)?);
        let mut reference = typed(&stage)?;
        let size = _size(stage.clone())?;
        if let (None, Some(size)) = (reference, &size) {
            let axis = if axis.is_empty() {
                flow_direction(stage.clone())?
            } else {
                axis
            };
            reference = Some(ruler(&stage, size, &axis)?.0);
        }
        if let Some(x) = reference.filter(|x| *x != 0.0) {
            rows.push(setting(
                REFERENCE,
                &fv(rounded(x, 6)),
                true,
                None,
                None,
                None,
            )?);
        }
        return Ok(rows);
    }
    rows.push(choice(FILE, &at(&stage, "input_kind")?, FILES, true, None)?);
    rows.push(choice(FLOW, &at(&stage, "flow")?, FLOWS, true, None)?);
    let mut openings = Vec::new();
    for o in items(&at(&stage, "openings")?)? {
        if is_mapping(&o) && !at(&o, "id")?.is_null() {
            openings.push(o);
        }
    }
    let mut open = 0;
    for o in &openings {
        open += usize::from(!is(&at(o, "role")?, CLOSED));
    }
    let short = open < 2;
    for o in &openings {
        let (role, set) = (at(o, "role")?, truthy(&at(o, "set")?));
        if is(&role, CLOSED) && (truthy(&at(o, "moved")?) || !set && !short) {
            continue;
        }
        let id = py_str(&at(o, "id")?)?;
        let shown = if set { role } else { Value::Null };
        let mut row = choice(OPENING, &shown, ROLES, true, Some(json!([id])))?;
        let mut label = str_or_empty(&at(o, "name")?)?;
        if label.is_empty() {
            label = format!("Opening {id}");
        }
        row["label"] = json!(label);
        rows.push(row);
    }
    Ok(rows)
}

/// The reference length typed on the stage (mm), when it was typed and is a length.
fn typed(stage: &Value) -> R<Option<f64>> {
    if truthy(&at(stage, "reference_length_typed")?) {
        positive(&at(stage, "reference_length_mm")?)
    } else {
        Ok(None)
    }
}

/// `_size`: the part's three sides in mm, None unless all three are lengths.
pub fn _size(stage: Value) -> Result<Option<Vec<f64>>, String> {
    let Value::Array(size) = at(&stage, "size_mm")? else {
        return Ok(None);
    };
    if size.len() != 3 {
        return Ok(None);
    }
    let got = size.iter().map(positive).collect::<R<Vec<_>>>()?;
    Ok(got
        .iter()
        .all(Option::is_some)
        .then(|| got.into_iter().flatten().collect()))
}

/// `far_field.flow_axis_of(axis)[0]`: the axis a flow runs along (+x when it says none).
fn axis_index(axis: &str) -> usize {
    let ax = lower(&strip(axis));
    let ax = if ax.is_empty() { "+x".to_owned() } else { ax };
    let mut chars = ax.chars();
    let first = chars.next();
    let letter = if matches!(first, Some('+' | '-')) {
        chars.next()
    } else {
        first
    };
    match letter {
        Some('y') => 1,
        Some('z') => 2,
        _ => 0,
    }
}

/// `_ruler` (`far_field.chosen_ruler` then `ruler_of`): the length one far-field body length is, and whether the
/// body is flat across the flow.
fn ruler(stage: &Value, size: &[f64], axis: &str) -> R<(f64, bool)> {
    let typed = typed(stage)?;
    let i = axis_index(axis);
    let along = size[i];
    let across: Vec<f64> = (0..3).filter(|k| *k != i).map(|k| size[k]).collect();
    let (least, most) = (across[0].min(across[1]), across[0].max(across[1]));
    if let Some(t) = typed {
        return Ok((t, false));
    }
    let flat = least > 0.0 && least >= 3.0 * along.max(0.0);
    let reference = if flat { most } else { along };
    if reference > 0.0 {
        return Ok((reference, flat));
    }
    let widest = size.iter().copied().fold(f64::NEG_INFINITY, f64::max);
    Ok((if widest == 0.0 { 1.0 } else { widest }, flat))
}

/// `flow_direction`: the stage's, else along the length of a long or flat body, else +x.
pub fn flow_direction(stage: Value) -> Result<String, String> {
    let axis = lower(&str_or_empty(&at(&stage, "flow_axis")?)?);
    if DIRECTIONS.contains(&axis.as_str()) {
        return Ok(axis);
    }
    let size = _size(stage.clone())?.unwrap_or_default();
    let along = geometry_fields_rs::port::long_axis(size)?;
    let letter = along
        .as_ref()
        .and_then(|t| t.get("$tuple"))
        .and_then(|t| t.get(0))
        .and_then(Value::as_str)
        .map(str::to_owned);
    if let Some(letter) = letter {
        let up = if truthy(&at(&stage, "grounded")?) {
            let up = at(&stage, "up_axis")?;
            let up = if truthy(&up) {
                py_str(&up)?
            } else {
                "+z".into()
            };
            up.chars().last().map(String::from)
        } else {
            None
        };
        if up.as_deref() != Some(letter.as_str()) {
            return Ok(format!("+{letter}"));
        }
    }
    Ok("+x".into())
}

/// The plan's settings by key (`{r.get("key"): r for r in form.get("settings") or []}`).
struct Have(Vec<(Value, Value)>);

impl Have {
    fn of(form: &Value) -> R<Self> {
        let mut out: Vec<(Value, Value)> = Vec::new();
        for r in items(&at(form, "settings")?)? {
            let key = at(&r, "key")?;
            if is_mapping(&key) {
                return Err("TypeError: unhashable type: 'dict'".into());
            }
            hashable(&key)?;
            match out.iter_mut().find(|(k, _)| k.is_string() && *k == key) {
                Some(slot) => slot.1 = r,
                None => out.push((key, r)),
            }
        }
        Ok(Self(out))
    }

    fn get(&self, key: &str) -> Option<&Value> {
        self.0.iter().find(|(k, _)| is(k, key)).map(|(_, r)| r)
    }
}

/// `default_rows`: the direction and the far field a flow around the part is built with when nothing set them.
pub fn default_rows(form: Value, stage: Value) -> Result<Vec<Value>, String> {
    let have = Have::of(&form)?;
    let mesher = match have.get("mesher") {
        Some(r) => at(r, "value")?,
        None => Value::Null,
    };
    if !is(&at(&stage, "flow")?, "external") || is(&mesher, "shell") {
        return Ok(Vec::new());
    }
    let mut rows = Vec::new();
    let set = match have.get("flow.direction").filter(|r| truthy(r)) {
        Some(r) => at(r, "value")?,
        None => Value::Null,
    };
    let axis = if truthy(&set) {
        py_str(&set)?
    } else {
        flow_direction(stage.clone())?
    };
    if have.get("flow.direction").is_none() {
        let allowed: Vec<Value> = DIRECTIONS
            .iter()
            .map(|d| json!({"value": d, "label": d.replace('-', "\u{2212}")}))
            .collect();
        rows.push(setting(
            "flow.direction",
            &json!(axis),
            true,
            Some(json!(allowed)),
            None,
            None,
        )?);
    }
    let grounded = at(&stage, "grounded")?;
    if have.get("ground").is_none() {
        let allowed = json!([{"value": true, "label": "Yes"}, {"value": false, "label": "No"}]);
        rows.push(setting(
            "ground",
            &json!(truthy(&grounded)),
            true,
            Some(allowed),
            None,
            None,
        )?);
    }
    let Some(size) = _size(stage.clone())? else {
        return Ok(rows);
    };
    let (ruler_mm, flat) = ruler(&stage, &size, &axis)?;
    let mut in_mm = false;
    for (key, _, _) in MARGINS {
        if let Some(r) = have.get(key)
            && is(&at(r, "unit")?, "mm")
        {
            in_mm = true;
            break;
        }
    }
    let ground = match have.get("ground").filter(|r| truthy(r)) {
        Some(r) if has(r, "value") => at(r, "value")?,
        _ => grounded,
    };
    let mut lengths = Map::new();
    for a in ["x", "y", "z"] {
        let along = ruler(&stage, &size, &format!("+{a}"))?.0;
        lengths.insert(a.into(), fv(rounded(along, 6)));
    }
    for (key, plain, across) in MARGINS {
        let unit = match have.get(key) {
            Some(r) => at(r, "unit")?,
            None if in_mm => json!("mm"),
            None => json!("body lengths"),
        };
        let mut beside = Map::new();
        if !is(&unit, "mm") {
            beside.insert("lengths_mm".into(), Value::Object(lengths.clone()));
        }
        if key == "domain.top" {
            let label = if truthy(&ground) {
                ABOVE
            } else {
                ABOVE_AND_BELOW
            };
            beside.insert("label".into(), json!(label));
        }
        if have.get(key).is_some() {
            let mut row = Map::new();
            row.insert("key".into(), json!(key));
            row.extend(beside);
            rows.push(Value::Object(row));
            continue;
        }
        let margin = if flat { across } else { plain };
        let value = if in_mm {
            fv(rounded(margin * ruler_mm, 4))
        } else {
            fv(margin)
        };
        let mut row = setting(key, &value, true, None, None, Some(unit))?;
        if let Value::Object(m) = &mut row {
            m.extend(beside);
        }
        rows.push(row);
    }
    Ok(rows)
}

/// `stage_inputs.openings_due` of a flow through the part: an inlet, an outlet, or openings with no role yet.
fn openings_due(p: &Value) -> R<String> {
    let mut rows = Vec::new();
    for o in items(&at(p, "openings")?)? {
        if is_mapping(&o) {
            rows.push(o);
        }
    }
    let mut roles = Vec::new();
    for o in &rows {
        if truthy(&at(o, "set")?) {
            roles.push(py_str(&at(o, "role")?)?);
        }
    }
    let lacks: Vec<&str> = [("inlet", "an inlet"), ("outlet", "an outlet")]
        .into_iter()
        .filter(|(r, _)| !roles.iter().any(|x| x == r))
        .map(|(_, w)| w)
        .collect();
    let mut left = 0;
    for o in &rows {
        left += usize::from(!truthy(&at(o, "set")?) && !is(&at(o, "role")?, CLOSED));
    }
    if !lacks.is_empty() {
        return Ok(lacks.join(" and "));
    }
    Ok(match left {
        0 => String::new(),
        1 => "a role for 1 opening".into(),
        n => format!("a role for {n} openings"),
    })
}

fn pair(a: &str, b: &str) -> Value {
    json!({"$tuple": [a, b]})
}

// ------------------------------------------------------------------------------------------------ the ground

/// `says`: what the one plan line calls an engine.
fn says(name: &str) -> String {
    let found = NAME_USER_READS
        .split(';')
        .filter_map(|p| p.split_once('='))
        .find(|(n, _)| *n == name);
    found.map_or(name, |(_, said)| said).to_owned()
}

/// `_no_ground`: why the mesher on the card cannot stand the part on a ground, with the way on; "" when it can.
///
/// (card_run.py's, kept here so `_ground_lacks` reads it without a crate cycle; run-of-rs's `_no_ground` is this one.)
pub fn no_ground(form: &Value) -> R<String> {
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

/// `_ground_lacks`: why the ground on the card and its mesher cannot go together, read as run_of reads them
/// (`_no_ground` over `card_form.with_live(form, default_rows(form, stage))`); "" when they can or the card has no plan
/// form. Never raises past its first test: anything else is the logged fallback, "" (the press refuses on its own).
fn ground_lacks(form: &Value, stage: &Value) -> R<String> {
    if !truthy(form) || !truthy(&at(form, "settings")?) {
        return Ok(String::new());
    }
    let read = || -> R<String> {
        let rows = Value::Array(default_rows(form.clone(), stage.clone())?);
        let shown = card_form_edit_rs::port::with_live(form.clone(), rows)?;
        let settings = at(&shown, "settings")?;
        let mut row = json!({});
        if truthy(&settings) {
            for r in iterate(&settings)? {
                if is(&at(&r, "key")?, GROUND) && !truthy(&at(&r, "where")?) {
                    row = r;
                    break;
                }
            }
        }
        if truthy(&at(&row, "value")?) {
            no_ground(&shown)
        } else {
            Ok(String::new())
        }
    };
    // (logged in the original: the press reads it again and refuses with the same words)
    Ok(read().unwrap_or_default())
}

/// `lacks`: what the card still needs of the part before Proceed, and the row it is set on.
pub fn lacks(form: Option<Value>, part: Option<Value>) -> Result<Value, String> {
    let (form, part) = (form.unwrap_or_default(), part.unwrap_or_default());
    let to = str_or_empty(&at_or(&part, "analysis")?)?;
    let goal = at_or(&form, "goal")?;
    let goal = if truthy(&goal) { goal } else { json!({}) };
    if matches!(to.as_str(), "fea" | "external_cfd" | "internal_cfd")
        && truthy(&at(&goal, "analysis")?)
    {
        let had = if is(&at(&goal, "analysis")?, "cfd") {
            match str_or_empty(&at(&goal, "flow")?)?.as_str() {
                "external" => "external_cfd",
                "internal" => "internal_cfd",
                _ => "cfd",
            }
        } else {
            "fea"
        };
        if had != to && !(had == "cfd" && to != "fea") {
            let said = PLAN_OF_OTHER
                .replace("{had}", what(had))
                .replace("{now}", what(&to));
            return Ok(pair(&said, ""));
        }
    }
    let stage = at_or(&part, "stage")?;
    let stage = if truthy(&stage) { stage } else { json!({}) };
    if to == "external_cfd" {
        let why = ground_lacks(&form, &stage)?;
        return Ok(if why.is_empty() {
            pair("", "")
        } else {
            pair(&SET_GROUND.replace("{why}", &why), GROUND)
        });
    }
    if to != "internal_cfd" {
        return Ok(pair("", ""));
    }
    let mut p = items_of(&stage)
        .ok_or_else(|| format!("TypeError: '{}' object is not a mapping", type_name(&stage)))?;
    match p.iter_mut().find(|(k, _)| is(k, "flow")) {
        Some(slot) => slot.1 = json!("internal"),
        None => p.push((json!("flow"), json!("internal"))),
    }
    let due = openings_due(&turn_rs::port::dicts::dict_value(p))?;
    if due.is_empty() {
        return Ok(pair("", ""));
    }
    let row = if truthy(&at(&stage, "openings")?) {
        OPENING
    } else {
        ""
    };
    Ok(pair(&SET_OPENINGS.replace("{due}", &due), row))
}

/// `is_part`: an op on one of the part's own rows.
pub fn is_part(op: Value) -> Result<bool, String> {
    Ok(is_mapping(&op) && str_or_empty(&at(&op, "key")?)?.starts_with("part."))
}

/// `part_size_of`: the part's own size and the narrowest inlet or outlet of a flow through it; what is not known (or
/// cannot be read) is left out.
pub fn part_size_of(stage: Value, check: Value) -> Result<Value, String> {
    let mut out = Map::new();
    let mut read = || -> R<()> {
        let size = match _size(stage.clone())? {
            Some(size) => Some(size),
            None => {
                let facts = at_or(&check, "facts")?;
                _size(if truthy(&facts) { facts } else { json!({}) })?
            }
        };
        if let Some(size) = size {
            out.insert("size_mm".into(), json!(size));
        }
        if is(&at(&stage, "flow")?, "internal") {
            let mut wide = Vec::new();
            for o in items(&at(&stage, "openings")?)? {
                let role = if truthy(&at(&o, "set")?) {
                    at(&o, "role")?
                } else {
                    continue;
                };
                if !(is(&role, "inlet") || is(&role, "outlet")) {
                    continue;
                }
                let mut least: Option<f64> = None;
                for k in ["diameter_mm", "width_mm", "height_mm"] {
                    if let Some(v) = positive(&at(&o, k)?)? {
                        least = Some(least.map_or(v, |m| if v < m { v } else { m }));
                    }
                }
                wide.push(least.unwrap_or(0.0));
            }
            if !wide.is_empty() && wide.iter().all(|w| *w != 0.0) {
                let least = wide
                    .iter()
                    .copied()
                    .fold(wide[0], |m, v| if v < m { v } else { m });
                out.insert("opening_mm".into(), json!(least));
            }
        }
        Ok(())
    };
    // (logged in the original; what is not known is not checked)
    let _ = read();
    Ok(Value::Object(out))
}

/// `live_rows_of` (`live_rows` of a session whose run is `job_id`): every row the card shows beside the plan's own.
pub fn live_rows_of(
    job_id: Value,
    form: Option<Value>,
    part: Option<Value>,
) -> Result<Vec<Value>, String> {
    let (form, part) = (form.unwrap_or_default(), part.unwrap_or_default());
    if !truthy(&form) || !truthy(&at(&form, "settings")?) || !truthy(&part) {
        return Ok(Vec::new());
    }
    let rows = || -> R<Vec<Value>> {
        let stage = at(&part, "stage")?;
        let stage = if truthy(&stage) { stage } else { json!({}) };
        let mut axis = String::new();
        for r in iterate(&at(&form, "settings")?)? {
            if is(&at(&r, "key")?, "flow.direction") {
                axis = py_str(&at(&r, "value")?)?;
                break;
            }
        }
        let unit = str_or_empty(&at(&part, "unit")?)?;
        let mut rows = part_rows(stage.clone(), unit, job_id.is_null(), axis)?;
        rows.extend(default_rows(form.clone(), stage)?);
        Ok(rows)
    };
    // (logged in the original: the plan's own rows stand)
    Ok(rows().unwrap_or_else(|_| Vec::new()))
}

/// `up_of`: which way is up in the file, as the ground on the card was set with (the last ground command that says
/// it, as `str`), else the part check's `up_axis` as it stands; None when neither says.
pub fn up_of(form: Option<Value>, stage: Value) -> Result<Value, String> {
    let mut said = None;
    for c in items(&at_or(&form.unwrap_or_default(), "commands")?)? {
        if is(&at(&c, "op")?, "ground") {
            let up = at(&c, "up")?;
            if truthy(&up) {
                said = Some(up);
            }
        }
    }
    if let Some(up) = said {
        return Ok(json!(py_str(&up)?));
    }
    let up = at(&stage, "up_axis")?;
    Ok(if truthy(&up) { up } else { Value::Null })
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn a_flat_disc_is_measured_across_the_flow() {
        let stage = json!({"flow": "external", "size_mm": [1400.0, 1400.0, 113.0]});
        assert_eq!(
            ruler(&stage, &[1400.0, 1400.0, 113.0], "+z").unwrap(),
            (1400.0, true)
        );
        assert_eq!(
            ruler(&stage, &[1400.0, 1400.0, 113.0], "+x").unwrap(),
            (1400.0, false)
        );
    }

    #[test]
    fn a_flow_through_with_one_inlet_lacks_an_outlet() {
        let part = json!({"analysis": "internal_cfd", "stage": {"openings": [{"id": 1, "role": "inlet", "set": true}]}});
        let got = lacks(None, Some(part)).unwrap();
        assert_eq!(
            got["$tuple"][0],
            json!("Set an outlet here or on the part. Proceed opens then.")
        );
        assert_eq!(got["$tuple"][1], json!(OPENING));
    }

    #[test]
    fn a_size_needs_three_lengths() {
        assert_eq!(
            _size(json!({"size_mm": [1, 2, 3]})).unwrap(),
            Some(vec![1.0, 2.0, 3.0])
        );
        assert_eq!(_size(json!({"size_mm": [1, 0, 3]})).unwrap(), None);
        assert!(_size(json!([1])).is_err());
    }
}
