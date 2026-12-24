//! The Rust port of `src/meshpipeline/application/face_reads.py`: what a message or a send-back reads of the session's
//! face map, as data - which kept face map a stored check names (`which_map`, `early_name`), the skin's unit over the
//! map's (`scale_of`), the picked faces a map does not hold (`verified`'s dropped labels) and the line a send is refused
//! with (`refused`). The map's arrays are read by rust/face-map-read (`cad/face_map.from_bytes`).

#![forbid(unsafe_code)]

use serde_json::{Value, json};
use turn_rs::port::{at, at_or, is_mapping, items, number, py_str, str_or_empty};
use vocabulary_rs::port::truthy;

type R<T> = Result<T, String>;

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

/// `INVALID`.
const INVALID: &str = "invalid";

/// A float as the bindings carry it (NaN, the infinities and -0 as markers).
fn pf(x: f64) -> Value {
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

/// `type(v) is float`: its value.
fn float_of(v: &Value) -> Option<f64> {
    match (turn_rs::port::dicts::marker(v), v) {
        (Some(("$num", Value::String(s))), _) => Some(match s.as_str() {
            "NaN" => f64::NAN,
            "Infinity" => f64::INFINITY,
            "-Infinity" => f64::NEG_INFINITY,
            _ => -0.0,
        }),
        (None, Value::Number(n)) if n.is_f64() => n.as_f64(),
        _ => None,
    }
}

/// `_texts(v)`: a dict of texts.
fn texts(v: &Value) -> bool {
    turn_rs::port::dicts::items_of(v)
        .is_some_and(|items| items.iter().all(|(k, x)| k.is_string() && x.is_string()))
}

/// `_picked(v)`: faces as a message or a mark carries them.
fn picked_ok(v: &Value) -> bool {
    v.as_array().is_some_and(|faces| {
        faces.iter().all(|f| {
            let items = turn_rs::port::dicts::items_of(f);
            texts(f)
                && items.is_some_and(|i| {
                    i.len() == 2
                        && i.iter().any(|(k, _)| k == "id")
                        && i.iter().any(|(k, _)| k == "label")
                })
        })
    })
}

/// `_flag(f)`: a mark as DisputeFlag dumps it.
fn flag_ok(f: &Value) -> bool {
    let Some(items) = turn_rs::port::dicts::items_of(f) else {
        return false;
    };
    let has = |k: &str| items.iter().any(|(key, _)| key == k);
    if !(has("x") && has("y") && has("z")) {
        return false;
    }
    items.iter().all(|(k, v)| match k.as_str() {
        Some("x" | "y" | "z" | "span" | "size_mm") => float_of(v).is_some(),
        Some("patch" | "note" | "ask") => v.is_string(),
        Some("normal") => v
            .as_array()
            .is_some_and(|a| a.len() == 3 && a.iter().all(|x| float_of(x).is_some())),
        Some("faces") => picked_ok(v),
        _ => false,
    })
}

/// `verified(fm, scale, names, faces)` on a checked map, the faces as a message carries them (`_picked`): (kept, dropped).
pub fn kept_on(
    m: &face_hits_rs::port::Map,
    scale: f64,
    names: &Value,
    faces: &[Value],
) -> R<(Vec<Value>, Vec<Value>)> {
    let mut kept = Vec::new();
    let mut dropped = Vec::new();
    let mut seen: Vec<String> = Vec::new();
    for f in faces.iter().take(MAX_PICKS) {
        let fid = str_or_empty(&at(f, "id")?)?;
        let label = at(f, "label")?;
        let said = if truthy(&label) {
            str_or_empty(&label)?
        } else {
            fid.clone()
        };
        if fid.is_empty() || seen.contains(&fid) {
            continue;
        }
        seen.push(fid.clone());
        match face_hits_rs::port::names(m).iter().position(|n| *n == fid) {
            None => dropped.push(json!(said)),
            Some(k) => kept.push(json!({
                "id": fid,
                "label": face_hits_rs::port::label_on(m, k, Some(names))?,
                "sig": face_hits_rs::port::signature_on(m, k, scale),
            })),
        }
    }
    Ok((kept, dropped))
}

/// A face as `resolve_marks` ties it: `{"id", "label", "sig"}` (the label with no part names).
fn tie(m: &face_hits_rs::port::Map, k: usize, s: f64) -> R<Value> {
    Ok(json!({
        "id": face_hits_rs::port::names(m)[k],
        "label": face_hits_rs::port::label_on(m, k, None)?,
        "sig": face_hits_rs::port::signature_on(m, k, s),
    }))
}

/// `change_request.resolve_marks(fm, flags, scale=scale, span_factor=span_factor)` then `faces_of`, on marks `_flag`
/// takes: {"marks": [{ordinal, faces, radius_m, tied}], "faces": [...]}.
pub fn tied_on(
    m: Option<&face_hits_rs::port::Map>,
    flags: &[Value],
    scale: f64,
    span_factor: f64,
) -> R<Value> {
    let s = if scale != 0.0 && scale.is_finite() && scale > 0.0 {
        scale
    } else {
        1.0
    };
    let mut marks = Vec::new();
    let mut all_faces: Vec<Value> = Vec::new();
    for (i, flag) in flags.iter().enumerate() {
        let xyz = ["x", "y", "z"].map(|k| {
            at(flag, k)
                .ok()
                .as_ref()
                .and_then(float_of)
                .unwrap_or(f64::NAN)
        });
        let p = xyz.iter().all(|v| v.is_finite()).then_some(xyz);
        // `radius_of`: `float(flag.get("span") or 0.0)`
        let span = float_of(&at(flag, "span")?)
            .filter(|v| *v != 0.0)
            .unwrap_or(0.0);
        let r_m = if !span.is_finite() || span <= 0.0 || span_factor <= 0.0 {
            0.0
        } else {
            span / span_factor
        };
        // `picked_faces(fm, flag, scale=s)`
        let mut picked = Vec::new();
        if let (Some(m), Value::Array(raw)) = (m, at(flag, "faces")?) {
            let mut seen: Vec<String> = Vec::new();
            for f in raw.iter().take(MAX_PICKS) {
                let fid = ground_strip(&str_or_empty(&at(f, "id")?)?);
                if fid.is_empty() || seen.contains(&fid) {
                    continue;
                }
                let Some(k) = face_hits_rs::port::names(m).iter().position(|n| *n == fid) else {
                    continue;
                };
                seen.push(fid);
                picked.push(tie(m, k, s)?);
            }
        }
        let faces = if !picked.is_empty() {
            picked
        } else if let (Some(p), Some(m)) = (p, m) {
            let q = p.map(|v| v / s);
            let r_map = r_m / s;
            let normal = match at(flag, "normal")? {
                Value::Array(n) => Some([0, 1, 2].map(|k| float_of(&n[k]).unwrap_or(f64::NAN))),
                _ => None,
            };
            let mut under = face_hits_rs::port::face_at_k(m, p, normal, s);
            let mut near = face_hits_rs::port::near_faces(m, q, r_map);
            if under.is_none() && !near.is_empty() {
                // `min(near, key=near.get)`: the first least
                let mut best = near[0];
                for x in &near[1..] {
                    if x.1 < best.1 {
                        best = *x;
                    }
                }
                under = Some(best.0);
            }
            match under {
                None => Vec::new(),
                Some(under) => {
                    let mut chosen = vec![under];
                    let r_mm = r_map * 1000.0;
                    near.sort_by(|a, b| a.1.partial_cmp(&b.1).unwrap_or(std::cmp::Ordering::Equal));
                    for (k, _) in near {
                        if k != under && face_hits_rs::port::extent_max(m, k) <= 4.0 * 2.0 * r_mm {
                            chosen.push(k);
                        }
                    }
                    chosen
                        .into_iter()
                        .map(|k| tie(m, k, s))
                        .collect::<R<Vec<_>>>()?
                }
            }
        } else {
            Vec::new()
        };
        // `faces_of`: each face once, in mark order, at most MAX_FACES
        for f in &faces {
            if !all_faces.iter().any(|g| g["id"] == f["id"]) && all_faces.len() < MAX_PICKS {
                all_faces.push(f.clone());
            }
        }
        let tied = !faces.is_empty();
        marks.push(json!({"ordinal": i + 1, "faces": faces, "radius_m": pf(r_m), "tied": tied}));
    }
    Ok(json!({"marks": marks, "faces": all_faces}))
}

/// `str.strip()`.
fn ground_strip(s: &str) -> String {
    s.trim_matches(|c: char| c.is_whitespace() || ('\u{1c}'..='\u{1f}').contains(&c))
        .to_owned()
}

/// Port of `kept_data` (`src/meshpipeline/application/face_reads.py`).
pub fn kept_data(face_map: Value, scale: f64, names: Value, faces: Value) -> Result<Value, String> {
    let Some(m) = face_hits_rs::port::map_value(&face_map) else {
        return Ok(json!(INVALID));
    };
    if !texts(&names) || !picked_ok(&faces) {
        return Ok(json!(INVALID));
    }
    let (kept, dropped) = kept_on(
        &m,
        scale,
        &names,
        faces.as_array().map_or(&[][..], Vec::as_slice),
    )?;
    Ok(json!([kept, dropped]))
}

/// Port of `tied_data` (`src/meshpipeline/application/face_reads.py`).
pub fn tied_data(
    face_map: Value,
    flags: Value,
    scale: f64,
    span_factor: f64,
) -> Result<Value, String> {
    let m = match &face_map {
        Value::Null => None,
        v => match face_hits_rs::port::map_value(v) {
            Some(m) => Some(m),
            None => return Ok(json!(INVALID)),
        },
    };
    let Some(flags) = flags.as_array().filter(|f| f.iter().all(flag_ok)) else {
        return Ok(json!(INVALID));
    };
    tied_on(m.as_ref(), flags, scale, span_factor)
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
