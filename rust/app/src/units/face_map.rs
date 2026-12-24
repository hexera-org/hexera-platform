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

use serde_json::Value;

use super::opus_turn::{Stored, stored};
use crate::storage::ReadError;

type R<T> = Result<T, String>;

/// `geometry_check.check_object_key(sid, name)`.
fn check_key(sid: &str, name: &str) -> String {
    format!("sessions/{sid}/geometry_check/{name}")
}

/// What `face_pick.current(sid)` finds.
pub(in crate::units) enum Current {
    /// `(None, 1.0)`: no map named, or its object is not in the store.
    NoMap,
    /// The map (its scale, the skin's unit over the map's, is read for what `scale_of` raises; no answer here uses it).
    Kept(Box<face_map_read::FaceMap>),
    /// A read only Python makes (or raises on).
    Python,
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

/// `face_pick.current(sid)`.
pub(in crate::units) async fn current(sid: &str) -> R<Current> {
    let Ok((check, bytes)) = named(sid).await? else {
        return Ok(Current::Python);
    };
    let Some(bytes) = bytes else {
        return Ok(Current::NoMap);
    };
    let Some(map) = face_map_read::read(&bytes) else {
        return Ok(Current::Python);
    };
    Ok(
        match face_reads_rs::port::scale_data(check, map.scale_to_m) {
            Ok(_) => Current::Kept(Box::new(map)),
            Err(_) => Current::Python,
        },
    )
}

/// Whether the session's face map is gone for `_tied_marks` (`fm is None`: no map named, or its object is not in the
/// store): Some(true) when gone, Some(false) when a map is kept (its marks are tied by Python), None for a read only
/// Python makes.
pub(in crate::units) async fn gone(sid: &str) -> R<Option<bool>> {
    Ok(match named(sid).await? {
        Ok((_, None)) => Some(true),
        Ok((_, Some(_))) => Some(false),
        Err(()) => None,
    })
}
