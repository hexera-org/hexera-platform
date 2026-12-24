//! The Rust port of `src/meshpipeline/application/part_matches_faces.py`: the checklist's rows read from words sent
//! with faces picked on the model show those faces as their place (NOTE-17), as the run applies them: the one rule
//! both call is engines/mesh_requirements `picked_for` (picked-faces-rs).

#![forbid(unsafe_code)]

use serde_json::{Value, json};
use turn_rs::port::dicts::{dict_value, items_of};
use turn_rs::port::{at, items, str_or_empty, text_at};
use vocabulary_rs::port::truthy;

type R<T> = Result<T, String>;

/// `{**row, key: x, ...}` of a dict's items.
fn merged(mut m: Vec<(Value, Value)>, more: Vec<(&str, Value)>) -> Value {
    for (k, x) in more {
        match m.iter_mut().find(|(have, _)| have.as_str() == Some(k)) {
            Some(slot) => slot.1 = x,
            None => m.push((json!(k), x)),
        }
    }
    dict_value(m)
}

/// `r.items()`, or Python's AttributeError.
fn items_or_err(r: &Value) -> R<Vec<(Value, Value)>> {
    items_of(r).ok_or_else(|| {
        let kind = ground_plane_rs::port::type_name(r);
        format!("AttributeError: '{kind}' object has no attribute 'items'")
    })
}

/// `face_row`: the row with the faces as its place, tied to no part.
fn face_row(r: &Value, faces: &[Value]) -> R<Value> {
    let row: Vec<(Value, Value)> = items_or_err(r)?
        .into_iter()
        .filter(|(k, _)| !matches!(k.as_str(), Some("lit" | "text" | "picked" | "rest")))
        .collect();
    let place = picked_faces_rs::port::picked_where(json!(faces))?;
    let mut shown = Vec::new();
    for f in faces {
        let id = text_at(f, "id")?;
        let label = turn_rs::port::either(f, "label", "id")?;
        shown.push(json!({"id": id, "label": label}));
    }
    Ok(merged(
        row,
        vec![
            ("parts", json!([])),
            ("picked", json!(true)),
            ("parts_text", json!(place)),
            ("faces", Value::Array(shown)),
        ],
    ))
}

/// Port of `with_faces` (`src/meshpipeline/application/part_matches_faces.py:16`).
pub fn with_faces(got: Option<Value>, user_notes: Value) -> Result<Option<Value>, String> {
    let got = match got {
        Some(g) if truthy(&g) => g,
        other => return Ok(other),
    };
    let mut notes = Vec::new();
    for n in user_notes_rs::port::own_notes(user_notes)? {
        if truthy(&at(&n, "faces")?) {
            notes.push(n);
        }
    }
    if notes.is_empty() {
        return Ok(Some(got));
    }
    let notes = Value::Array(notes);
    let faces_of = |r: &Value| -> R<Option<Vec<Value>>> {
        picked_faces_rs::port::picked_for(json!(str_or_empty(&at(r, "quote")?)?), notes.clone())
    };
    let (mut rows, mut unsure) = (Vec::new(), Vec::new());
    for r in items(&at(&got, "rows")?)? {
        match faces_of(&r)?.filter(|f| !f.is_empty()) {
            Some(f) => rows.push(face_row(&r, &f)?),
            None => rows.push(r),
        }
    }
    for u in items(&at(&got, "unsure")?)? {
        let f = if truthy(&at(&u, "size")?) {
            faces_of(&u)?
        } else {
            None
        };
        match f.filter(|f| !f.is_empty()) {
            Some(f) => rows.push(face_row(&u, &f)?),
            None => unsure.push(u),
        }
    }
    let rows = part_matches_rows_rs::port::whole_or_rest(Value::Array(rows))?;
    Ok(Some(merged(
        items_or_err(&got).map_err(|_| {
            let kind = ground_plane_rs::port::type_name(&got);
            format!("TypeError: '{kind}' object is not a mapping")
        })?,
        vec![("rows", rows), ("unsure", Value::Array(unsure))],
    )))
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn a_face_row_is_tied_to_no_part() {
        let row =
            json!({"size": "2 mm", "quote": "q", "parts": ["Part_1"], "lit": [1], "rest": true});
        let got = face_row(&row, &[json!({"id": "F3"})]).unwrap();
        let want = json!({"size": "2 mm", "quote": "q", "parts": [], "picked": true,
                          "parts_text": "the face you picked", "faces": [{"id": "F3", "label": "F3"}]});
        assert_eq!(got, want);
    }
}
