//! The Rust port of `src/meshpipeline/contracts/intake_formats.py` (the functions over plain data).
//! The `IntakeFormat` / `NativeCadFormat` tables are the same rows, in the same order.

#![forbid(unsafe_code)]

use regex::Regex;
use serde_json::{Map, Value, json};
use std::sync::OnceLock;

const THERMAL_CHECK: &str = "thermal";

/// One row of `INTAKE_FORMATS`.
struct IntakeFormat {
    key: &'static str,
    label: &'static str,
    suffixes: &'static [&'static str],
    media_type: &'static str,
    declares_units: bool,
    staged_as: &'static str,
    cad: bool, // `kind`: GeometryKind.cad, else surface
    /// `fixed_unit`: the unit a converter fixes ("" when it fixes none).
    fixed_unit: &'static str,
    /// `fixed_unit_reason`: why, in plain words ("" when the unit is not fixed).
    fixed_unit_reason: &'static str,
    check_mode: &'static str,
}

const fn f(
    key: &'static str,
    label: &'static str,
    suffixes: &'static [&'static str],
    media_type: &'static str,
    declares_units: bool,
    staged_as: &'static str,
    cad: bool,
) -> IntakeFormat {
    IntakeFormat {
        key,
        label,
        suffixes,
        media_type,
        declares_units,
        staged_as,
        cad,
        fixed_unit: "",
        fixed_unit_reason: "",
        check_mode: "",
    }
}

const INTAKE_FORMATS: &[IntakeFormat] = &[
    f(
        "stl",
        "STL surface mesh",
        &[".stl"],
        "model/stl",
        false,
        "input.stl",
        false,
    ),
    f(
        "step",
        "STEP solid (AP203/AP214)",
        &[".step", ".stp"],
        "model/step",
        true,
        "input.step",
        true,
    ),
    f(
        "iges",
        "IGES surface/solid",
        &[".iges", ".igs"],
        "model/iges",
        true,
        "input.iges",
        true,
    ),
    f(
        "vtp",
        "VTK PolyData surface",
        &[".vtp"],
        "application/vnd.vtk.polydata",
        false,
        "input.vtp",
        false,
    ),
    f(
        "brep",
        "OpenCASCADE BREP solid",
        &[".brep", ".brp"],
        "",
        false,
        "input.brep",
        true,
    ),
    IntakeFormat {
        fixed_unit: "mm",
        fixed_unit_reason: "an ECXML model states every length in metres by definition (JEDEC JEP181A), and it was \
                            converted exactly into millimetres",
        check_mode: THERMAL_CHECK,
        ..f(
            "ecxml",
            "JEDEC JEP181 ECXML thermal model",
            &[".ecxml", ".xml"],
            "application/xml",
            true,
            "input.ecxml",
            true,
        )
    },
    f(
        "dxf",
        "DXF drawing (its mesh entities)",
        &[".dxf"],
        "image/vnd.dxf",
        false,
        "input.dxf",
        false,
    ),
    f(
        "obj",
        "Wavefront OBJ mesh",
        &[".obj"],
        "model/obj",
        false,
        "input.obj",
        false,
    ),
    f("ply", "PLY mesh", &[".ply"], "", false, "input.ply", false),
    f("off", "OFF mesh", &[".off"], "", false, "input.off", false),
    f(
        "3mf",
        "3MF model",
        &[".3mf"],
        "model/3mf",
        true,
        "input.3mf",
        false,
    ),
    f(
        "glb",
        "glTF binary (GLB)",
        &[".glb"],
        "model/gltf-binary",
        false,
        "input.glb",
        false,
    ),
    f(
        "gltf",
        "glTF (single file, embedded data)",
        &[".gltf"],
        "model/gltf+json",
        false,
        "input.gltf",
        false,
    ),
    f(
        "vtk",
        "VTK legacy mesh (surface or volume)",
        &[".vtk"],
        "",
        false,
        "input.vtk",
        false,
    ),
    f(
        "vtu",
        "VTK unstructured grid (surface or volume)",
        &[".vtu"],
        "",
        false,
        "input.vtu",
        false,
    ),
    f(
        "msh",
        "Gmsh or Fluent mesh",
        &[".msh"],
        "",
        false,
        "input.msh",
        false,
    ),
    f(
        "nastran",
        "Nastran bulk data",
        &[".bdf", ".nas"],
        "",
        false,
        "input.bdf",
        false,
    ),
    f(
        "abaqus",
        "Abaqus input",
        &[".inp"],
        "",
        false,
        "input.inp",
        false,
    ),
    f(
        "medit",
        "Medit mesh",
        &[".mesh"],
        "",
        false,
        "input.mesh",
        false,
    ),
    f("su2", "SU2 mesh", &[".su2"], "", false, "input.su2", false),
    f(
        "dae",
        "COLLADA model",
        &[".dae"],
        "model/vnd.collada+xml",
        true,
        "input.dae",
        false,
    ),
    f(
        "3dm",
        "Rhino 3DM model (read as CAD)",
        &[".3dm"],
        "",
        true,
        "input.3dm",
        true,
    ),
];

/// `NATIVE_CAD_FORMATS`: (tool, suffixes, export).
const NATIVE_CAD_FORMATS: &[(&str, &[&str], &str)] = &[
    (
        "SolidWorks",
        &[".sldprt", ".sldasm"],
        "In SolidWorks, use File > Save As > STEP AP214 (*.step)",
    ),
    (
        "Creo or NX",
        &[".prt"],
        concat!(
            "Export a STEP from Creo or NX (Creo: File > Save As > Save a Copy, type ",
            "STEP; NX: File > Export > STEP)"
        ),
    ),
    (
        "Creo or Solid Edge",
        &[".asm"],
        concat!(
            "Export a STEP from Creo or Solid Edge (Creo: File > Save As > Save a Copy, ",
            "type STEP; Solid Edge: File > Save As, type STEP)"
        ),
    ),
    (
        "CATIA",
        &[".catpart", ".catproduct"],
        "In CATIA, use File > Save As, type stp",
    ),
    (
        "Inventor",
        &[".ipt", ".iam"],
        "In Inventor, use File > Export > CAD Format, type STEP (*.stp)",
    ),
    (
        "Parasolid",
        &[".x_t", ".x_b"],
        concat!(
            "Open it in a CAD tool that reads Parasolid (SolidWorks, NX, Solid Edge or ",
            "Onshape) and export a STEP"
        ),
    ),
    (
        "Fusion 360",
        &[".f3d"],
        "In Fusion 360, use File > Export, type STEP (*.stp)",
    ),
    (
        "Solid Edge",
        &[".par", ".psm"],
        "In Solid Edge, use File > Save As, type STEP (*.stp)",
    ),
    (
        "JT",
        &[".jt"],
        "Export a STEP from the CAD tool the JT came from",
    ),
    (
        "ACIS",
        &[".sat", ".sab"],
        concat!(
            "Open it in a CAD tool that reads ACIS (SpaceClaim, Inventor, Fusion 360 or ",
            "Onshape) and export a STEP"
        ),
    ),
    (
        "FreeCAD",
        &[".fcstd"],
        concat!(
            "In FreeCAD, select the body and use File > Export, type STEP with colors ",
            "(*.step *.stp)"
        ),
    ),
    (
        "SpaceClaim",
        &[".scdoc"],
        "In SpaceClaim, use File > Save As, type STEP (*.stp)",
    ),
];

const WHY_STEP: &str =
    "it keeps the exact surfaces and the units (STL also works, but loses the units)";

/// `sorted(ACCEPTED_SUFFIXES)`.
fn accepted_suffixes() -> Vec<&'static str> {
    let mut s: Vec<&str> = INTAKE_FORMATS
        .iter()
        .flat_map(|f| f.suffixes.iter().copied())
        .collect();
    s.sort_unstable();
    s.dedup();
    s
}

/// `suffix in ACCEPTED_SUFFIXES`: the exact suffix, neither stripped nor lowered (`is_cad` and `is_surface` do both).
pub fn accepts(suffix: &str) -> bool {
    accepted_suffixes().contains(&suffix)
}

/// `sorted(NATIVE_CAD_SUFFIXES)`.
fn native_suffixes() -> Vec<&'static str> {
    let mut s: Vec<&str> = NATIVE_CAD_FORMATS
        .iter()
        .flat_map(|n| n.1.iter().copied())
        .collect();
    s.sort_unstable();
    s.dedup();
    s
}

fn format_for_suffix(suffix: &str) -> Option<&'static IntakeFormat> {
    let s = suffix.to_lowercase();
    INTAKE_FORMATS
        .iter()
        .find(|f| f.suffixes.contains(&s.as_str()))
}

/// Python `str.isspace` for one character.
fn py_space(c: char) -> bool {
    c.is_whitespace() || ('\u{1c}'..='\u{1f}').contains(&c)
}

/// `PurePosixPath(text).suffix` (Python 3.12): the last component's final `.xxx`, "" when the name
/// starts with its only dot or ends in a dot.
fn posix_suffix(text: &str) -> &str {
    let name = text
        .split('/')
        .rfind(|c| !c.is_empty() && *c != ".")
        .unwrap_or("");
    match name.rfind('.') {
        Some(i) if i > 0 && i < name.len() - 1 => &name[i..],
        _ => "",
    }
}

/// `_suffix_of` for a `str`.
fn suffix_of(text: &str) -> String {
    let text = text.trim_matches(py_space);
    if !text.is_empty()
        && !text.contains(['/', '\\'])
        && text.matches('.').count() <= 1
        && (text.starts_with('.') || !text.contains('.'))
    {
        return format!(".{}", text.trim_start_matches('.').to_lowercase());
    }
    posix_suffix(&text.replace('\\', "/")).to_lowercase()
}

/// `geometry_kind(x)`, as `Some(is_cad)`. `str(x)` of any value but a `str` or a `PosixPath` (a
/// number, bool, list, dict, ...) has no form `_suffix_of` turns into an accepted suffix (each
/// is a dot plus letters/digits), so those answer `None` here exactly as in Python.
fn kind_of(value: &Value) -> Option<bool> {
    let text = match value {
        Value::String(s) => s.as_str(),
        Value::Object(m) if m.len() == 1 => m.get("$path")?.as_str()?,
        _ => return None,
    };
    format_for_suffix(&suffix_of(text)).map(|f| f.cad)
}

/// Port of `staged_name_for` (`src/meshpipeline/contracts/intake_formats.py:181`).
pub fn staged_name_for(suffix: String) -> Result<String, String> {
    Ok(format_for_suffix(&suffix)
        .map_or("input.step", |f| f.staged_as)
        .to_owned())
}

/// Port of `declares_units` (`src/meshpipeline/contracts/intake_formats.py:186`).
pub fn declares_units(suffix: String) -> Result<bool, String> {
    Ok(format_for_suffix(&suffix).is_some_and(|f| f.declares_units))
}

/// Port of `check_mode_of` (`src/meshpipeline/contracts/intake_formats.py:198`).
pub fn check_mode_of(key: String) -> Result<String, String> {
    Ok(INTAKE_FORMATS
        .iter()
        .find(|f| f.key == key)
        .map_or("", |f| f.check_mode)
        .to_owned())
}

/// `PurePath(filename).suffix`.
fn suffix_of_name(filename: &str) -> &str {
    let name = filename
        .split('/')
        .rfind(|part| !part.is_empty() && *part != ".")
        .unwrap_or_default();
    match name.rfind('.') {
        Some(at) if at > 0 && at + 1 < name.len() => &name[at..],
        _ => "",
    }
}

/// Port of `generic_check`: an upload read by the generic part check, not a whole thermal model or a drawing.
pub fn generic_check(suffix: String, filename: String) -> Result<bool, String> {
    let suffix = if suffix.is_empty() {
        suffix_of_name(&filename)
    } else {
        &suffix
    }
    .to_lowercase();
    let format = INTAKE_FORMATS
        .iter()
        .find(|f| f.suffixes.contains(&suffix.as_str()));
    Ok(format.is_none_or(|f| f.check_mode.is_empty()))
}

/// Port of `unit_fixing_data`: `unit_fixing_format(suffix)` as (fixed unit, reason), None when the converter fixes
/// no unit.
pub fn unit_fixing_data(suffix: String) -> Result<Option<Value>, String> {
    Ok(format_for_suffix(&suffix_of(&suffix))
        .filter(|f| !f.fixed_unit.is_empty())
        .map(|f| json!({ "$tuple": [f.fixed_unit, f.fixed_unit_reason] })))
}

/// Port of `is_cad` (`src/meshpipeline/contracts/intake_formats.py:224`).
pub fn is_cad(path_or_suffix: serde_json::Value) -> Result<bool, String> {
    Ok(kind_of(&path_or_suffix) == Some(true))
}

/// Port of `is_surface` (`src/meshpipeline/contracts/intake_formats.py:228`).
pub fn is_surface(path_or_suffix: serde_json::Value) -> Result<bool, String> {
    Ok(kind_of(&path_or_suffix) == Some(false))
}

/// Port of `refusal_suffix` (`src/meshpipeline/contracts/intake_formats.py:304`).
pub fn refusal_suffix(filename: String) -> Result<String, String> {
    static CREO: OnceLock<Option<Regex>> = OnceLock::new();
    // `_CREO_SAVE_NUMBER`; Python's `$` also matches before a final newline.
    let creo = CREO.get_or_init(|| Regex::new(r"(\.(?:prt|asm))\.\d+\n?\z").ok());
    let creo = creo
        .as_ref()
        .ok_or_else(|| "re.error: _CREO_SAVE_NUMBER".to_owned())?;
    let name = filename.to_lowercase();
    if let Some(m) = creo.captures(&name).and_then(|c| c.get(1)) {
        return Ok(m.as_str().to_owned());
    }
    Ok(posix_suffix(&name).to_owned())
}

/// Port of `unsupported_message` (`src/meshpipeline/contracts/intake_formats.py:311`).
pub fn unsupported_message(suffix: String) -> Result<String, String> {
    let s = suffix.to_lowercase();
    if let Some((tool, _, export)) = NATIVE_CAD_FORMATS
        .iter()
        .find(|n| n.1.contains(&s.as_str()))
    {
        let head = format!("Hexera can't open {tool} files ({s}). {export}, then upload the ");
        return Ok(head + &format!("STEP file: {WHY_STEP}."));
    }
    let names = accepted_suffixes().join(", ");
    let what = if s.is_empty() {
        "a file without an extension".to_owned()
    } else {
        format!("'{s}' files")
    };
    let head =
        format!("Hexera can't open {what}. Accepted geometry formats: {names}. From a CAD tool, ");
    Ok(head + &format!("export a STEP file and upload that: {WHY_STEP}."))
}

/// Port of `capability_payload` (`src/meshpipeline/contracts/intake_formats.py:324`).
pub fn capability_payload() -> Result<serde_json::Value, String> {
    let formats: Vec<Value> = INTAKE_FORMATS
        .iter()
        .map(|f| {
            json!({"key": f.key, "label": f.label, "suffixes": f.suffixes, "media_type": f.media_type,
                   "declares_units": f.declares_units, "kind": if f.cad { "cad" } else { "surface" }})
        })
        .collect();
    let mut picker: Vec<&str> = accepted_suffixes()
        .into_iter()
        .chain(native_suffixes())
        .collect();
    picker.sort_unstable();
    picker.dedup();
    let mut native = Map::new();
    for s in native_suffixes() {
        native.insert(
            s.to_owned(),
            Value::String(unsupported_message(s.to_owned())?),
        );
    }
    Ok(json!({
        "formats": formats,
        "accept": accepted_suffixes().join(","),
        "picker_accept": picker.join(","),
        "native_cad": native,
    }))
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn suffixes_and_kinds() {
        assert_eq!(staged_name_for(".STP".into()).unwrap(), "input.step");
        assert_eq!(staged_name_for(".zip".into()).unwrap(), "input.step");
        assert!(is_cad(json!("part.STEP")).unwrap());
        assert!(is_surface(json!("stl")).unwrap());
        assert!(is_cad(json!({"$path": "a/b.igs"})).unwrap());
        assert!(!is_cad(json!(5)).unwrap());
        assert_eq!(check_mode_of("ecxml".into()).unwrap(), "thermal");
    }

    #[test]
    fn refusals() {
        assert_eq!(refusal_suffix("Bracket.PRT.12".into()).unwrap(), ".prt");
        assert_eq!(refusal_suffix("a/b.tar.gz".into()).unwrap(), ".gz");
        assert_eq!(refusal_suffix(".bashrc".into()).unwrap(), "");
        assert!(
            unsupported_message(".sldprt".into())
                .unwrap()
                .starts_with("Hexera can't open SolidWorks files (.sldprt). In SolidWorks")
        );
        assert!(
            unsupported_message(String::new())
                .unwrap()
                .starts_with("Hexera can't open a file without an extension.")
        );
    }
}
