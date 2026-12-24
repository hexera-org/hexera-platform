//! The Rust port of `src/meshpipeline/application/face_reads.py`: what a message or a send-back reads of the session's
//! face map, as data - which kept face map a stored check names (`which_map`, `early_name`), the skin's unit over the
//! map's (`scale_of`), the picked faces a map does not hold (`verified`'s dropped labels) and the line a send is refused
//! with (`refused`). The map's arrays are read by rust/face-map-read (`cad/face_map.from_bytes`).

#![forbid(unsafe_code)]

use serde_json::{Value, json};
use turn_rs::port::{at, at_or, is_mapping, items, number, py_str, str_or_empty};
use vocabulary_rs::port::truthy;

/// `FACT_KEY`, `OBJECT_NAME`, `MAX_PICKS`.
const FACT_KEY: &str = "face_map";
const OBJECT_NAME: &str = "faces.npz";
const MAX_PICKS: usize = 20;

/// `x or {}`.
fn or_dict(x: Value) -> Value {
    if truthy(&x) { x } else { json!({}) }
}

/// `early_name(sha256)`.
fn early_name(sha256: &Value) -> Result<String, String> {
    let sha = str_or_empty(sha256)?;
    Ok(if sha.chars().count() >= 16 {
        format!("faces_{}.npz", sha.chars().take(16).collect::<String>())
    } else {
        String::new()
    })
}

/// `which_map(stored)`: (the cache token, the object name) of the kept face map, or None.
fn which_map(stored: &Value) -> Result<Option<(String, String)>, String> {
    let facts = or_dict(at(stored, "facts")?);
    let kept = at(&facts, FACT_KEY)?;
    if is_mapping(&kept) && truthy(&at(&kept, "token")?) {
        return Ok(Some((py_str(&at(&kept, "token")?)?, OBJECT_NAME.into())));
    }
    let name = if is_mapping(&at(stored, "source")?) {
        early_name(&json!(str_or_empty(&at_or(
            &at(stored, "source")?,
            "sha256"
        )?)?))?
    } else {
        String::new()
    };
    Ok((!name.is_empty()).then(|| (name.clone(), name)))
}

/// `scale_of(facts, fm)` for a map made in `map_scale`.
fn scale_of(facts: &Value, map_scale: f64) -> Result<f64, String> {
    let said = at(facts, "scale_to_m")?;
    let now = if truthy(&said) {
        number(&said)?
    } else if map_scale != 0.0 {
        map_scale
    } else {
        1.0
    };
    Ok(if map_scale > 0.0 {
        now / map_scale
    } else {
        1.0
    })
}

/// `verified(fm, scale, names, faces)`'s dropped labels (`names`: the map's face names, None for no map).
fn dropped(names: Option<&[String]>, faces: &Value) -> Result<Vec<Value>, String> {
    let mut out = Vec::new();
    let mut seen: Vec<String> = Vec::new();
    for f in items(faces)?.iter().take(MAX_PICKS) {
        // (`getattr(f, "id", "")` of anything but a dict: no value the bindings send has one)
        let (fid, said) = if is_mapping(f) {
            let fid = str_or_empty(&at(f, "id")?)?;
            let label = at(f, "label")?;
            let said = if truthy(&label) {
                str_or_empty(&label)?
            } else {
                fid.clone()
            };
            (fid, said)
        } else {
            (String::new(), String::new())
        };
        if fid.is_empty() || seen.contains(&fid) {
            continue;
        }
        seen.push(fid.clone());
        if !names.is_some_and(|n| n.contains(&fid)) {
            out.push(json!(said));
        }
    }
    Ok(out)
}

/// `refused(dropped)`.
fn refused(dropped: &Value) -> Result<String, String> {
    let mut names = Vec::new();
    for d in ground_plane_iterate(dropped)? {
        let s = py_str(&d)?;
        if !s.is_empty() {
            names.push(s);
        }
    }
    if names.is_empty() {
        names.push("A picked face".to_owned());
    }
    let mut shown = names.iter().take(3).cloned().collect::<Vec<_>>().join(", ");
    if names.len() > 3 {
        shown.push_str(&format!(" and {} more", names.len() - 3));
    }
    Ok(if names.len() == 1 {
        format!("{shown} is not on the model. Click the face on the model again, then send.")
    } else {
        format!("{shown} are not on the model. Click the faces on the model again, then send.")
    })
}

/// `for d in dropped`.
fn ground_plane_iterate(v: &Value) -> Result<Vec<Value>, String> {
    turn_rs::port::dicts::iterate(v).ok_or_else(|| {
        format!(
            "TypeError: '{}' object is not iterable",
            turn_rs::port::dicts::py_type(v)
        )
    })
}

/// Port of `map_object` (`src/meshpipeline/application/face_reads.py:80`).
pub fn map_object(check: serde_json::Value) -> Result<Option<String>, String> {
    Ok(which_map(&or_dict(check))?.map(|(_, name)| name))
}

/// Port of `scale_data` (`src/meshpipeline/application/face_reads.py:87`).
pub fn scale_data(check: serde_json::Value, map_scale: f64) -> Result<f64, String> {
    let facts = or_dict(at(&or_dict(check), "facts")?);
    scale_of(&facts, map_scale)
}

/// Port of `dropped_data` (`src/meshpipeline/application/face_reads.py:97`).
pub fn dropped_data(
    names: Option<Vec<String>>,
    faces: serde_json::Value,
) -> Result<Vec<serde_json::Value>, String> {
    dropped(names.as_deref(), &faces)
}

/// Port of `refused_line` (`src/meshpipeline/application/face_reads.py:117`).
pub fn refused_line(dropped: serde_json::Value) -> Result<String, String> {
    refused(&dropped)
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn the_map_a_check_names() {
        let kept = json!({"facts": {"face_map": {"token": "t"}}});
        assert_eq!(
            map_object(kept).ok().flatten().as_deref(),
            Some("faces.npz")
        );
        let early = json!({"source": {"sha256": "0123456789abcdef9"}});
        assert_eq!(
            map_object(early).ok().flatten().as_deref(),
            Some("faces_0123456789abcdef.npz")
        );
        assert_eq!(map_object(json!({"source": {"sha256": "short"}})), Ok(None));
        assert!(map_object(json!([1])).is_err());
    }

    #[test]
    fn faces_not_on_the_map_are_dropped_once() {
        let names = vec!["Face_1".to_owned()];
        let faces = json!([{"id": "Face_1"}, {"id": "Face_2", "label": "two"}, {"id": "Face_2"}, {"id": "Face_3"}]);
        assert_eq!(
            dropped_data(Some(names), faces),
            Ok(vec![json!("two"), json!("Face_3")])
        );
        assert_eq!(
            scale_data(json!({"facts": {"scale_to_m": 1.0}}), 0.001),
            Ok(1000.0)
        );
        assert_eq!(scale_data(json!(null), -1.0), Ok(1.0));
    }
}
