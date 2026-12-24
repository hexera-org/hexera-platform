//! The session's face map as a send reads it (`application/face_pick.current`): the stored check
//! (`geometry_check.read_check`: `scout.json`, none before the scout), the kept map it names (face-reads-rs `map_object`:
//! `faces.npz` once the naming kept one, `faces_<digest>.npz` the scout kept first), that map's arrays
//! (rust/face-map-read: `cad/face_map.from_bytes`, in the exact form `to_bytes` writes) and the skin's unit over the
//! map's (face-reads-rs `scale_data`). Reads only.
//!
//! Every read Python would raise on (the store's failure other than a missing object, a check `json.loads` refuses or
//! only Python reads, a check `which_map` or `scale_of` raises on) and every map not in `to_bytes`' exact form is
//! `Python`: the caller hands the request to Python before anything is counted or written.
//!
//! Python keeps up to four maps in its process (`face_pick._cache`, by session and token or early name) and reads a
//! cached one again without the store; the store is read here every time. They differ only when a map's object is
//! deleted or rewritten under the same token or name, which the product does not do (a token is new for each map kept,
//! an early name follows the upload's digest); an erased session's map goes with its session.

use serde_json::{Value, json};

use super::opus_turn::{Stored, stored};
use crate::storage::ReadError;

type R<T> = Result<T, String>;

/// `geometry_check.check_object_key(sid, name)`.
fn check_key(sid: &str, name: &str) -> String {
    format!("sessions/{sid}/geometry_check/{name}")
}

/// The stored check, and the object of the map it names (None: no map named, or `ObjectNotFound`); Err(()) for a read
/// only Python makes.
async fn named(sid: &str) -> R<Result<(Value, Option<Vec<u8>>), ()>> {
    let check = match stored(&check_key(sid, "scout.json")).await {
        Ok(Stored::Missing) => Value::Null,
        Ok(Stored::Got(v)) => v,
        Ok(Stored::Failed) | Err(_) => return Ok(Err(())),
    };
    let Ok(name) = face_reads_rs::port::map_object(check.clone()) else {
        return Ok(Err(()));
    };
    let Some(name) = name else {
        return Ok(Ok((check, None)));
    };
    Ok(
        match crate::storage::read_object(&check_key(sid, &name)).await {
            Ok(bytes) => Ok((check, Some(bytes))),
            Err(ReadError::NotFound) => Ok((check, None)),
            Err(ReadError::Storage) => Err(()),
        },
    )
}

/// `face_pick.current(sid)` with its scale: (the map, the skin's unit over the map's).
async fn read(sid: &str) -> R<Result<Option<(face_map_read::FaceMap, f64)>, ()>> {
    let Ok((check, bytes)) = named(sid).await? else {
        return Ok(Err(()));
    };
    let Some(bytes) = bytes else {
        return Ok(Ok(None));
    };
    let Some(map) = face_map_read::read(&bytes) else {
        return Ok(Err(()));
    };
    Ok(
        match face_reads_rs::port::scale_data(check, map.scale_to_m) {
            Ok(scale) => Ok(Some((map, scale))),
            Err(_) => Err(()),
        },
    )
}

/// What `face_pick.face_at(sid, point, normal)` answers.
pub(in crate::units) enum Hit {
    /// The face under the click (`{"id": null}` off the part).
    Answer(Value),
    /// None: the session kept no face map.
    NoMap,
    /// A read only Python makes, a map rust/face-hits-rs does not take, or an answer holding NaN, an infinity (FastAPI
    /// cannot write it: Python's 500) or -0.
    Python,
}

/// `face_pick.part_names(sid)`: the parts' own names from the stored check read again, {} when they cannot be read.
pub(in crate::units) async fn part_names(sid: &str) -> Value {
    let check = match stored(&check_key(sid, "scout.json")).await {
        Ok(Stored::Got(v)) => Some(v),
        Ok(Stored::Missing) => None,
        Ok(Stored::Failed) | Err(_) => return json!({}),
    };
    let read = || -> R<Value> {
        let seen = part_matches_notes_rs::port::parts_seen(check)?;
        let table = match seen.filter(vocabulary_rs::port::truthy) {
            Some(s) => turn_rs::port::at(&s, "table")?,
            None => Value::Null,
        };
        let mut rows = Vec::new();
        for r in turn_rs::port::items(&table)? {
            if !vocabulary_rs::port::truthy(&turn_rs::port::at(&r, "feature")?) {
                rows.push(r);
            }
        }
        body_names_rs::port::of_rows(Some(Value::Array(rows)))
    };
    read().unwrap_or_else(|_| json!({}))
}

/// Whether an answer holds a number the recording marks: NaN or an infinity (FastAPI refuses to write it), or -0 (left to
/// Python too, which writes it as `-0.0`).
pub(in crate::units) fn unwritable(v: &Value) -> bool {
    match v {
        Value::Object(m) => (m.len() == 1 && m.contains_key("$num")) || m.values().any(unwritable),
        Value::Array(a) => a.iter().any(unwritable),
        _ => false,
    }
}

/// The session's map as `face_pick.current` reads it, checked for rust/face-hits-rs.
pub(in crate::units) enum Kept {
    /// `(None, 1.0)`.
    NoMap,
    /// The map and the scale.
    Map(Box<face_hits_rs::port::Map>, f64),
    /// A read only Python makes, or a map face-hits-rs does not take.
    Python,
}

/// `face_pick.current(sid)`, the map checked for rust/face-hits-rs.
pub(in crate::units) async fn kept(sid: &str) -> R<Kept> {
    let (map, scale) = match read(sid).await? {
        Ok(Some(got)) => got,
        Ok(None) => return Ok(Kept::NoMap),
        Err(()) => return Ok(Kept::Python),
    };
    let widen = |v: Vec<i32>| v.into_iter().map(i64::from).collect::<Vec<_>>();
    let arrays = face_hits_rs::port::Arrays {
        xyz: map.xyz,
        tris: map.tris.iter().map(|t| t.map(i64::from)).collect(),
        label: widen(map.label),
        names: map.names,
        kind: map.kind,
        radius: map.radius_mm,
        area: map.area_m2,
        centroid: map.centroid_m,
        normal: map.normal,
        extent: map.extent_mm,
        flat: map.flat,
    };
    Ok(match face_hits_rs::port::map_from(arrays) {
        Some(m) => Kept::Map(Box::new(m), scale),
        None => Kept::Python,
    })
}

/// `face_pick.face_at(sid, point_m, normal)`, the click's point and normal as the routes read them (three finite floats):
/// the face under it, on the session's map read as `current` reads it (rust/face-hits-rs, OpenBLAS's Haswell order).
pub(in crate::units) async fn face_at(
    sid: &str,
    point: [f64; 3],
    normal: Option<[f64; 3]>,
) -> R<Hit> {
    let (m, scale) = match kept(sid).await? {
        Kept::Map(m, scale) => (m, scale),
        Kept::NoMap => return Ok(Hit::NoMap),
        Kept::Python => return Ok(Hit::Python),
    };
    // the parts' names are read (from the store) only when the face is a part's, as `part_names` is called
    let mut asked = false;
    let mut got = face_hits_rs::port::face_at_on(&m, scale, point, normal, || {
        asked = true;
        json!({})
    })?;
    if asked {
        let names = part_names(sid).await;
        got = face_hits_rs::port::face_at_on(&m, scale, point, normal, || names)?;
    }
    Ok(if unwritable(&got) {
        Hit::Python
    } else {
        Hit::Answer(got)
    })
}

/// The largest click body read here; a longer one streams on to Python whole, as the proxy sends it (Python reads any
/// size).
const BODY_READ_MAX: usize = 1024 * 1024;

/// A click's body when it is at most `BODY_READ_MAX` bytes; else the body as it came (what was read put back in front).
pub(in crate::units) async fn read_body(
    body: axum::body::Body,
) -> Result<axum::body::Bytes, axum::body::Body> {
    use futures_util::StreamExt;
    let mut stream = body.into_data_stream();
    let mut read: Vec<axum::body::Bytes> = Vec::new();
    let mut size = 0usize;
    while let Some(chunk) = stream.next().await {
        let failed = match chunk {
            Ok(chunk) => {
                size += chunk.len();
                read.push(chunk);
                if size <= BODY_READ_MAX {
                    continue;
                }
                None
            }
            Err(e) => Some(e),
        };
        let head = futures_util::stream::iter(read.into_iter().map(Ok::<_, axum::Error>));
        return Err(match failed {
            None => axum::body::Body::from_stream(head.chain(stream)),
            Some(e) => {
                axum::body::Body::from_stream(head.chain(futures_util::stream::iter([Err(e)])))
            }
        });
    }
    Ok(read.concat().into())
}

/// The marks of a send-back as `_tied_marks` ties them: `faces_of(marks)` (what goes with Opus's turn), each mark's
/// faces, the marks on no face of the part, and whether the face list is gone (`fm is None`).
pub(in crate::units) struct Tied {
    pub(in crate::units) faces: Value,
    pub(in crate::units) per_mark: Vec<Value>,
    pub(in crate::units) untied: Vec<Value>,
    pub(in crate::units) lost: bool,
}

/// `api/v1/simulation._tied_marks(sid, flags)` (face-reads-rs `tied_on`: `change_request.resolve_marks` with face-hits-rs's
/// `face_at`, OpenBLAS's Haswell order), `flags` as `model_dump(exclude_none=True)` gives them (none: nothing read).
/// None when only Python ties them: a read only Python makes, a map face-hits-rs does not take, a signature JSON cannot
/// hold, `VIEWER_FLAG_SPAN_FACTOR` unreadable.
pub(in crate::units) async fn tie(sid: &str, flags: &[Value]) -> R<Option<Tied>> {
    let Ok(span_factor) = crate::python_api::float_env("VIEWER_FLAG_SPAN_FACTOR", "2.5") else {
        return Ok(None);
    };
    let (got, lost) = match kept(sid).await? {
        Kept::NoMap => (
            face_reads_rs::port::tied_on(None, flags, 1.0, span_factor),
            true,
        ),
        Kept::Map(m, scale) => (
            face_reads_rs::port::tied_on(Some(&m), flags, scale, span_factor),
            false,
        ),
        Kept::Python => return Ok(None),
    };
    let Ok(got) = got else {
        return Ok(None);
    };
    // (radius_m is no part of what is said or sent: a mark's NaN radius is never written)
    let marks = got["marks"].as_array().cloned().unwrap_or_default();
    let per_mark: Vec<Value> = marks.iter().map(|m| m["faces"].clone()).collect();
    if unwritable(&got["faces"]) || per_mark.iter().any(unwritable) {
        return Ok(None);
    }
    let untied = marks
        .iter()
        .filter(|m| m["tied"] != json!(true))
        .map(|m| m["ordinal"].clone())
        .collect();
    Ok(Some(Tied {
        faces: got["faces"].clone(),
        per_mark,
        untied,
        lost,
    }))
}
