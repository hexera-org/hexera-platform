//! The Rust port of `src/meshpipeline/engines/notes_said.py`: what a reading of the notes says before meshing, one
//! plain line each (`words`), and why a row of the reading can never be applied on a route or a kind of mesh
//! (`not_on_route`), with what a solid or a shell never takes (engines/fea_requirements and shell_requirements
//! `never_here`) and what every lane of a route does with a control (contracts/mesh_controls) as data here.

#![forbid(unsafe_code)]

use notes_rules_rs::port::rules::measure;
use serde_json::{Value, json};
use turn_rs::port::{at, at_or, equal, items, py_str, text_at};
use vocabulary_rs::port::truthy;

type R<T> = Result<T, String>;

/// `NOT_PLACED` and `NOT_PLACED_WHY` (NOTE-34).
const NOT_PLACED: &str = "not_placed:";
const NOT_PLACED_WHY: &str = concat!(
    "this mesh cannot set that on some faces only, so it was not applied - and not applied to the whole ",
    "mesh either; a value asked for the whole mesh applies everywhere"
);
/// `HERE_KEY`: the kind of FEA mesh the run builds, kept on the reading.
const HERE_KEY: &str = "mesh_as";
const NO_LAYERS_HERE: &str =
    "a solid or shell mesh has no boundary layers or wall cells; they are a CFD setting";
/// engines/notes_rules `NOT_HERE_LEAD`, `UNREAD_WORDS`; contracts/run_outcome `DEFAULT_LEAD`.
const NOT_HERE_LEAD: &str = "Not for this mesh";
const DEFAULT_LEAD: &str = "Default";
const UNREAD_WORDS: &str = concat!(
    "If your notes asked for element sizes or quality limits for the whole mesh, they were not applied ",
    "this run: the step that reads them gave no answer. This mesh is built to the rules' own sizes."
);

/// contracts/mesh_controls: each control a lane of a route may hold, with why every lane of the route has no lever
/// for it (`NotHere`), by route - the first lane's why, as `not_on_route` says it; None where a lane applies it.
const CONTROLS: [(&str, Option<&str>, Option<&str>); 6] = [
    ("growth", None, None),
    (
        "wall_elements",
        None,
        Some("a flow mesh has cells, not elements through a wall"),
    ),
    ("file_units", Some(FILES_IN_M), Some(FILES_IN_M)),
    ("cells_across", Some("a solid has no flow passage"), None),
    (
        "surface_level",
        Some("a solid mesh has no refinement levels"),
        None,
    ),
    ("place_size", None, None),
];
const FILES_IN_M: &str =
    "every file is written in metres and says so; files in millimetres are not offered yet";

/// engines/fea_requirements `_NEVER_HERE`: the asks a solid mesh never takes.
fn solid_never(field: &str) -> &'static str {
    match field {
        "thickness" => "a solid keeps the thickness of your CAD",
        "free_mesh" | "no_washers" | "structured" => {
            "washers and mapped quads are a shell mesh's; a solid is meshed with tetrahedra"
        }
        "quads_only" | "triangles_only" | "max_triangle_percent" => {
            "a solid is meshed with tetrahedra"
        }
        _ => "",
    }
}

/// engines/shell_requirements `_NEVER_HERE`.
fn shell_never(field: &str) -> &'static str {
    match field {
        "thickness" => "each wall's thickness is measured from your CAD",
        _ => "",
    }
}

/// `v[key]`: Python's KeyError for a key that is not there.
fn item(v: &Value, key: &str) -> R<Value> {
    let got = at(v, key)?;
    if got.is_null() && !has(v, key) {
        return Err(format!("KeyError: '{key}'"));
    }
    Ok(got)
}

/// `key in v` of a mapping.
fn has(v: &Value, key: &str) -> bool {
    turn_rs::port::dicts::items_of(v)
        .is_some_and(|m| m.iter().any(|(k, _)| k.as_str() == Some(key)))
}

/// engines/fea_requirements `_limit_not_here`.
fn limit_not_here(lim: &Value) -> R<String> {
    let m = py_str(&item(lim, "measure")?)?;
    let name = measure(&m)
        .map(|x| x.3)
        .ok_or_else(|| format!("KeyError: '{m}'"))?;
    let op = py_str(&item(lim, "op")?)?;
    let figured = matches!(
        (m.as_str(), op.as_str()),
        ("aspect_ratio", "<=") | ("jacobian", ">=") | ("min_angle", ">=") | ("max_angle", "<=")
    );
    let shape = text_at(lim, "shape")?;
    let shape = if shape.is_empty() { "any" } else { &shape };
    if !figured || !matches!(shape, "tet" | "any") {
        return Ok(format!(
            "{name} of this kind is not a measure of tetrahedra"
        ));
    }
    Ok(String::new())
}

/// engines/fea_requirements `never_here`: why a solid never takes this row.
fn solid_never_here(row: &Value, req: &Value) -> R<String> {
    let field = text_at(row, "field")?;
    if field.starts_with("limit:") {
        let id = at(row, "id")?;
        let mut lim = None;
        for x in items(&at_or(req, "limits")?)? {
            if equal(&at(&x, "id")?, &id) {
                lim = Some(x);
                break;
            }
        }
        return match lim {
            Some(lim) if truthy(&lim) && measure(&py_str(&at(&lim, "measure")?)?).is_some() => {
                limit_not_here(&lim)
            }
            _ => Ok(String::new()),
        };
    }
    Ok(solid_never(&field).to_owned())
}

/// Port of `words` (`src/meshpipeline/engines/notes_said.py:30`).
pub fn words(sec: Option<Value>) -> Result<Vec<String>, String> {
    let sec = sec.unwrap_or_default();
    if !truthy(&sec) || at(&sec, "status")? == "none" {
        return Ok(Vec::new());
    }
    if let Value::Array(lines) = at(&sec, "lines")? {
        return lines.iter().map(py_str).collect();
    }
    let mut acted = Vec::new();
    for e in items(&at(&sec, "acted")?)? {
        if turn_rs::port::is_mapping(&e) && truthy(&at(&e, "line")?) {
            acted.push(py_str(&item(&e, "line")?)?);
        }
    }
    if at(&sec, "status")? != "used" {
        let note = at(&sec, "note")?;
        let note = if truthy(&note) {
            py_str(&note)?
        } else {
            UNREAD_WORDS.to_owned()
        };
        return Ok([vec![note], acted].concat());
    }
    let req = at(&sec, "requirements")?;
    let req = if truthy(&req) { req } else { json!({}) };
    let here = text_at(&sec, HERE_KEY)?;
    let mut out = Vec::new();
    for r in items(&at(&req, "rows")?)? {
        let why = if here.is_empty() {
            String::new()
        } else {
            let field = text_at(&r, "field")?;
            not_on_route(
                field,
                "fea".into(),
                Some(here.clone()),
                Some(r.clone()),
                Some(req.clone()),
            )?
        };
        if !why.is_empty() {
            out.push(format!(
                "{NOT_HERE_LEAD}: {} - {why}.",
                py_str(&item(&r, "asked")?)?
            ));
        } else if at(&r, "proposed")? == json!(true) {
            out.push(format!("{DEFAULT_LEAD}: {}.", py_str(&item(&r, "asked")?)?));
        } else {
            out.push(format!(
                "From your notes: {}.",
                py_str(&item(&r, "asked")?)?
            ));
        }
    }
    out.extend(strings(notes_rules_rs::port::strictness_words(Some(at(
        &sec,
        "requirements",
    )?))?)?);
    if at(&sec, "source")? == "saved" && truthy(&at(&sec, "note")?) {
        out.push(py_str(&item(&sec, "note")?)?);
    }
    out.extend(acted);
    for d in items(&at(&sec, "dropped")?)? {
        out.push(format!("Not applied: {}.", py_str(&d)?));
    }
    for q in items(&at(&sec, "not_applied")?)? {
        out.extend(strings(json!([notes_rules_rs::port::not_applied_line(
            q
        )?]))?);
    }
    let not_mesh = at_or(&at(&sec, "requirements")?, "not_mesh")?;
    out.extend(strings(notes_rules_rs::port::not_mesh_words(not_mesh)?)?);
    Ok(out)
}

/// A list of str as a port answers it.
fn strings(v: Value) -> R<Vec<String>> {
    items(&v)?.iter().map(py_str).collect()
}

/// Port of `not_on_route` (`src/meshpipeline/engines/notes_said.py:69`).
///
/// `here` defaults to `""` in the source.
///
/// `row` defaults to `None` in the source.
///
/// `req` defaults to `None` in the source.
pub fn not_on_route(
    field: String,
    route: String,
    here: Option<String>,
    row: Option<Value>,
    req: Option<Value>,
) -> Result<String, String> {
    // (`here` left out, or None: neither is a kind of mesh)
    let here = here.unwrap_or_default();
    let f = field;
    if f.starts_with(NOT_PLACED) {
        return Ok(NOT_PLACED_WHY.into());
    }
    if route == "fea" && (f == "near_wall" || f.starts_with("layers:")) {
        return Ok(NO_LAYERS_HERE.into());
    }
    if let Some(row) = row.filter(|_| route == "fea" && matches!(here.as_str(), "solid" | "shell"))
    {
        let req = req.unwrap_or_default();
        let why = if here == "solid" {
            solid_never_here(&row, &req)?
        } else {
            shell_never(&text_at(&row, "field")?).to_owned()
        };
        if !why.is_empty() {
            return Ok(why);
        }
    }
    if let Some(key) = f.strip_prefix("control:")
        && matches!(route.as_str(), "fea" | "flow")
    {
        let found = CONTROLS.iter().find(|(k, _, _)| *k == key);
        let why = found.and_then(|(_, fea, flow)| if route == "fea" { *fea } else { *flow });
        return Ok(why.unwrap_or_default().to_owned());
    }
    Ok(String::new())
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn a_control_no_lane_of_the_route_takes() {
        let why = |f: &str, r: &str| not_on_route(f.into(), r.into(), None, None, None);
        assert_eq!(why("control:file_units", "flow").unwrap(), FILES_IN_M);
        assert_eq!(why("control:cells_across", "flow").unwrap(), "");
        assert_eq!(why("control:nope", "fea").unwrap(), "");
        assert_eq!(why("layers:count", "fea").unwrap(), NO_LAYERS_HERE);
        assert_eq!(why("layers:count", "flow").unwrap(), "");
    }

    #[test]
    fn a_limit_a_solid_never_measures() {
        let row = json!({"field": "limit:l1", "id": "l1"});
        let req = json!({"limits": [{"id": "l1", "measure": "skew", "op": "<="}]});
        let got = not_on_route(
            "limit:l1".into(),
            "fea".into(),
            Some("solid".into()),
            Some(row),
            Some(req),
        );
        assert_eq!(
            got.unwrap(),
            "skew of this kind is not a measure of tetrahedra"
        );
    }

    #[test]
    fn nothing_said_without_a_section() {
        assert!(words(None).unwrap().is_empty());
        assert!(words(Some(json!({"status": "none"}))).unwrap().is_empty());
    }
}
