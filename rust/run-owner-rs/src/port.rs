//! Port of `src/meshpipeline/pipeline/run_owner.py`: whose run it is - a recorded mid-run hand-off, else the owner
//! recorded at the run's start, else the run's kind (`cfd_engineer.applies`, `fea_driver.applies` / `mesh_as_of`,
//! the kept kinds, an unknown kind with an upload), and the owner a run starting now records.

#![forbid(unsafe_code)]

use display_names_rs::port::{lower, py_space};
use ground_plane_rs::port::dict;
use intake_formats_rs::port::generic_check;
use serde_json::{Value, json};
use spec_card_rs::port::mesh_as;
use spec_file_rs::port::builds_model;
use turn_rs::port::carry::unlone;
use turn_rs::port::{at, equal, lone, py_str};
use vocabulary_rs::port::truthy;

type R<T> = Result<T, String>;

const RUN_OWNER: &str = "run_owner";
const OWNER_OPUS: &str = "opus";
const OWNER_KEPT: &str = "kept";
const HANDOFF_KEY: &str = "route_handoff";
/// `model_route.TO_SOLID_KEY`.
const TO_SOLID_KEY: &str = "model_to_solid";
const KEPT_PURPOSES: [&str; 1] = ["conjugate_heat_transfer"];
const KEPT_FLOW_KINDS: [&str; 1] = ["multi-region"];

/// `state or {}`.
fn or_empty(state: Option<Value>) -> Value {
    state.filter(truthy).unwrap_or_else(|| json!({}))
}

/// Python's type name, a str holding a lone surrogate included.
fn ty(v: &Value) -> &'static str {
    if lone(v).is_some() {
        "str"
    } else {
        ground_plane_rs::port::type_name(v)
    }
}

/// `s.get(key)`, Python's AttributeError for what is no mapping.
fn get(s: &Value, key: &str) -> R<Value> {
    if lone(s).is_some() {
        return Err("AttributeError: 'str' object has no attribute 'get'".into());
    }
    at(s, key)
}

/// `str(v or "")`.
fn text(v: &Value) -> R<String> {
    if truthy(v) {
        py_str(&unlone(v.clone())?)
    } else {
        Ok(String::new())
    }
}

/// `str(s.get(key) or "").strip()`.
fn stripped(s: &Value, key: &str) -> R<String> {
    Ok(text(&get(s, key)?)?.trim_matches(py_space).to_owned())
}

/// `str(s.get("dimensionality") or "").strip().upper() == "2D"`.
fn two_d(s: &Value) -> R<bool> {
    Ok(stripped(s, "dimensionality")?.to_uppercase() == "2D")
}

/// `cfd_engineer.applies`.
fn cfd_applies(s: &Value) -> R<bool> {
    if two_d(s)? {
        return Ok(false);
    }
    let purpose = stripped(s, "purpose")?;
    let flow = stripped(s, "flow_topology")?;
    Ok(["external_cfd", "internal_cfd"].contains(&purpose.as_str())
        || (["", "cfd"].contains(&purpose.as_str())
            && ["external", "internal"].contains(&flow.as_str())))
}

/// `fea_driver.mesh_as_of`.
fn mesh_as_of(s: &Value) -> R<String> {
    let spec = get(s, "model_spec")?;
    if builds_model(Some(spec.clone()))?
        && mesh_as(Some(spec))? == "shell"
        && !truthy(&get(s, TO_SOLID_KEY)?)
    {
        return Ok("shell".into());
    }
    let got = lower(&stripped(s, "fea_mesh_as")?);
    Ok(if got == "shell" || got == "mixed" {
        got
    } else {
        "solid".into()
    })
}

/// `fea_driver.applies`.
fn fea_applies(s: &Value) -> R<bool> {
    if stripped(s, "purpose")? != "structural" {
        return Ok(false);
    }
    Ok(!(two_d(s)? && mesh_as_of(s)? != "shell"))
}

/// `_kept_kind`.
fn kept_kind(s: &Value) -> R<bool> {
    if two_d(s)? {
        return Ok(true);
    }
    if KEPT_PURPOSES.contains(&stripped(s, "purpose")?.as_str()) {
        return Ok(true);
    }
    if KEPT_FLOW_KINDS.contains(&lower(&stripped(s, "flow_topology")?).as_str()) {
        return Ok(true);
    }
    let meshed = mesh_as_of(s)?;
    Ok(meshed == "shell" || meshed == "mixed")
}

/// `_unknown_owner` up to its `except`: Err where the original raises (it then answers True).
fn unknown_owner_or_raise(s: &Value) -> R<bool> {
    let geo = get(s, "geometry")?;
    if dict(&geo).is_none() || !truthy(&geo) {
        return Ok(false);
    }
    let held = at(&geo, "ref")?;
    let reference = if dict(&held).is_some() {
        held
    } else {
        json!({})
    };
    let mut said = at(&reference, "suffix_hint")?;
    if !truthy(&said) {
        said = at(&reference, "original_filename")?;
    }
    if !truthy(&said) {
        said = at(&geo, "local_path")?;
    }
    let name = text(&said)?.trim_matches(py_space).to_owned();
    if !(truthy(&reference) || !name.is_empty()) {
        return Ok(false);
    }
    // `format_for_suffix((name if name.startswith(".") else PurePath(name).suffix).lower())`, None for no suffix:
    // `generic_check` reads the same table, and takes the file name's suffix when it is given no suffix
    if name.starts_with('.') {
        generic_check(lower(&name), String::new())
    } else {
        generic_check(String::new(), name)
    }
}

/// `_unknown_owner`: never raises.
fn unknown_owner(s: &Value) -> bool {
    unknown_owner_or_raise(s).unwrap_or(true)
}

fn kind_owns_of(s: &Value) -> R<bool> {
    if cfd_applies(s)? {
        return Ok(true);
    }
    if fea_applies(s)? {
        return Ok(mesh_as_of(s)? == "solid");
    }
    if kept_kind(s)? {
        return Ok(false);
    }
    Ok(unknown_owner(s))
}

/// Port of `kind_owns`.
pub fn kind_owns(state: Option<Value>) -> Result<bool, String> {
    kind_owns_of(&or_empty(state))
}

fn owns_of(s: &Value) -> R<bool> {
    let handed = get(s, HANDOFF_KEY)?;
    if dict(&handed).is_some() {
        let mesh = at(&handed, "mesh_as")?;
        if equal(&mesh, &json!("solid")) || equal(&mesh, &json!("shell")) {
            return Ok(equal(&mesh, &json!("solid")));
        }
    }
    let recorded = text(&get(s, RUN_OWNER)?)?;
    if recorded == OWNER_OPUS || recorded == OWNER_KEPT {
        return Ok(recorded == OWNER_OPUS);
    }
    Ok(kind_owns_of(s).unwrap_or_else(|_| unknown_owner(s)))
}

/// Port of `owns`.
pub fn owns(state: Option<Value>) -> Result<bool, String> {
    owns_of(&or_empty(state))
}

/// Port of `owner_of`.
pub fn owner_of(state: Option<Value>) -> Result<String, String> {
    let s = or_empty(state);
    let Some(m) = dict(&s).filter(|_| lone(&s).is_none()) else {
        return Err(format!(
            "AttributeError: '{}' object has no attribute 'items'",
            ty(&s)
        ));
    };
    let mut rest = m.clone();
    rest.shift_remove(RUN_OWNER);
    let mine = owns_of(&Value::Object(rest))?;
    Ok(if mine { OWNER_OPUS } else { OWNER_KEPT }.to_owned())
}

#[cfg(test)]
mod tests {
    use super::{kind_owns, owner_of, owns};
    use serde_json::json;

    #[test]
    fn a_recorded_hand_off_or_owner_decides_first() {
        let shell = json!({"route_handoff": {"mesh_as": "shell"}, "run_owner": "opus", "purpose": "external_cfd"});
        assert!(!owns(Some(shell)).unwrap());
        assert!(owns(Some(json!({"run_owner": "opus", "dimensionality": "2D"}))).unwrap());
        assert!(
            !owns(Some(
                json!({"run_owner": "kept", "purpose": "internal_cfd"})
            ))
            .unwrap()
        );
    }

    #[test]
    fn the_kind_decides_otherwise() {
        assert!(kind_owns(Some(json!({"purpose": "cfd", "flow_topology": "external"}))).unwrap());
        assert!(
            !kind_owns(Some(
                json!({"purpose": "structural", "fea_mesh_as": "Shell "})
            ))
            .unwrap()
        );
        assert!(!kind_owns(Some(json!({"purpose": "conjugate_heat_transfer"}))).unwrap());
        assert!(!kind_owns(None).unwrap());
        let upload = json!({"geometry": {"ref": {"original_filename": "Bracket.step"}}});
        assert!(kind_owns(Some(upload)).unwrap());
        let thermal = json!({"geometry": {"ref": {"original_filename": "board.ecxml"}}});
        assert!(!kind_owns(Some(thermal)).unwrap());
    }

    #[test]
    fn what_is_no_mapping_raises_as_python_does() {
        assert_eq!(
            owns(Some(json!([1]))).unwrap_err(),
            "AttributeError: 'list' object has no attribute 'get'"
        );
        assert_eq!(
            owner_of(Some(json!("run"))).unwrap_err(),
            "AttributeError: 'str' object has no attribute 'items'"
        );
        assert_eq!(
            owner_of(Some(
                json!({"run_owner": "kept", "purpose": "external_cfd"})
            ))
            .unwrap(),
            "opus"
        );
    }
}
