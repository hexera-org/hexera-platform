//! The Rust port of `src/meshpipeline/contracts/spec_file.py`: what of a model spec the delivered solver file really
//! carries - the deck pieces a setting asks for, whether the file has each, and the plain reason when it does not.

#![forbid(unsafe_code)]

use ground_plane_rs::port::type_name;
use serde_json::{Map, Value, json};
use spec_fields_rs::port::{TREATMENTS, steps};
use turn_rs::port::dicts::{dict_value, py_dict};
use turn_rs::port::{at, is_mapping, py_str};
use vocabulary_rs::port::truthy;

type R<T> = Result<T, String>;
/// A Python dict's items, in order.
pub type Pairs = Vec<(Value, Value)>;

/// `DECK_WRITTEN`: the pieces the deck writer writes into the delivered file.
pub const DECK_WRITTEN: [&str; 5] = ["bolts", "supports", "gravity", "analysis", "materials"];

pub const NOT_BUILT_WHY: &str = "not in the solver file: the analysis model is written when your model has bolts, supports or a \
    load - the file holds the mesh only";

const NOT_JOINED: &str =
    "not in the solver file yet - it holds the mesh only, so these parts are not joined in it";

const NOT_LOADED: &str =
    "not in the solver file yet - it holds the mesh only; add the load before you solve";

/// `NOT_IN_FILE`: why a piece is not in the file yet.
pub const NOT_IN_FILE: [(&str, &str); 8] = [
    ("bolts", NOT_JOINED),
    ("contact", NOT_JOINED),
    (
        "supports",
        "not in the solver file yet - it holds the mesh only; add the supports before you solve",
    ),
    ("gravity", NOT_LOADED),
    ("forces", NOT_LOADED),
    ("loads", NOT_LOADED),
    (
        "analysis",
        "not in the solver file yet - it holds the mesh only; add the solution cards before you solve",
    ),
    (
        "materials",
        "not in the solver file yet - each part names a material number for you to fill in",
    ),
];

/// Python's error for a key that is not there, or that no dict could hold.
pub fn no_key(key: &Value) -> R<String> {
    if let kind @ ("list" | "dict" | "set") = type_name(key) {
        return Ok(format!("TypeError: unhashable type: '{kind}'"));
    }
    let said = py_str(&json!([key]))?;
    Ok(format!("KeyError: {}", &said[1..said.len() - 1]))
}

pub fn dict(v: &Value) -> R<Pairs> {
    py_dict(&Some(v.clone()))
}

/// `(v or {}).<method>()`, as pairs.
pub fn pairs(v: &Value, method: &str) -> R<Pairs> {
    if truthy(v) && !is_mapping(v) {
        let kind = type_name(v);
        return Err(format!(
            "AttributeError: '{kind}' object has no attribute '{method}'"
        ));
    }
    dict(v)
}

/// `v or {}`.
pub fn or_empty(v: Value) -> Value {
    if truthy(&v) { v } else { json!({}) }
}

/// Whether a value was said: `v not in (None, "")`.
pub fn given(v: &Value) -> bool {
    !v.is_null() && v != ""
}

/// The words a table has for a key, else the key's own.
pub fn words<'a>(table: &[(&str, &'a str)], key: &str) -> Option<&'a str> {
    table.iter().find(|(k, _)| *k == key).map(|(_, w)| *w)
}

/// Port of `builds_model`: whether the run builds the analysis model.
pub fn builds_model(spec: Option<Value>) -> Result<bool, String> {
    let Some(spec) = spec.filter(is_mapping) else {
        return Ok(false);
    };
    for key in ["connections", "constraints", "loads"] {
        if truthy(&at(&spec, key)?) {
            return Ok(true);
        }
    }
    Ok(treated(&spec)?.iter().any(|(_, t)| t == "solid_hex"))
}

/// Port of `in_file`: whether the delivered solver file carries this piece.
pub fn in_file(piece: Option<String>, spec: Option<Value>) -> Result<bool, String> {
    let Some(piece) = piece else {
        return Ok(true);
    };
    let written = DECK_WRITTEN.contains(&piece.as_str());
    Ok(written && (spec.is_none() || builds_model(spec)?))
}

/// Port of `pieces_of`: the deck pieces one setting asks for.
pub fn pieces_of(path: String, value: Option<Value>) -> Result<Vec<String>, String> {
    let value = value.unwrap_or_default();
    let rows = match &value {
        Value::Array(rows) => rows.clone(),
        one if is_mapping(one) => vec![one.clone()],
        _ => Vec::new(),
    };
    let mut kinds = Vec::new();
    for r in rows.iter().filter(|r| is_mapping(r)) {
        kinds.push(py_str(&at(r, "kind")?)?);
    }
    let some = |here: bool, piece: &str| if here { vec![piece.to_owned()] } else { vec![] };
    Ok(match steps(&path)[..] {
        ["connections"] => {
            let has = |kind: &str| kinds.iter().any(|k| k == kind);
            [some(has("bolt"), "bolts"), some(has("contact"), "contact")].concat()
        }
        ["connections", ..] => some(true, "bolts"),
        ["constraints", ref rest @ ..] => some(!rows.is_empty() || !rest.is_empty(), "supports"),
        ["loads", ref rest @ ..] => {
            let has = |f: &dyn Fn(&str) -> bool| kinds.iter().any(|k| f(k));
            let named = [
                some(has(&|k| k == "force"), "forces"),
                some(has(&|k| k == "grav"), "gravity"),
                some(has(&|k| k != "grav" && k != "force"), "loads"),
            ]
            .concat();
            if named.is_empty() {
                some(!rest.is_empty(), "loads")
            } else {
                named
            }
        }
        ["analysis", ..] => some(truthy(&value), "analysis"),
        ["options", "modes" | "freq_max_hz"] => some(true, "analysis"),
        ["bodies", _, "material"] => some(given(&value), "materials"),
        _ => Vec::new(),
    })
}

/// Port of `asked_of_file`: `pieces_of`, where naming the analysis alone asks nothing of the file.
pub fn asked_of_file(
    path: String,
    value: Value,
    spec: Option<Value>,
) -> Result<Vec<String>, String> {
    if steps(&path) == ["analysis"] && !builds_model(spec)? {
        return Ok(Vec::new());
    }
    pieces_of(path, Some(value))
}

/// Port of `not_in_file`: the plain reason a row is not in the file yet.
pub fn not_in_file(pieces: Vec<String>, spec: Option<Value>) -> Result<String, String> {
    for piece in pieces {
        if !in_file(Some(piece.clone()), spec.clone())? {
            if DECK_WRITTEN.contains(&piece.as_str()) {
                return Ok(NOT_BUILT_WHY.into());
            }
            let why = words(&NOT_IN_FILE, &piece);
            return why.map_or_else(|| Err(no_key(&json!(piece))?), |why| Ok(why.into()));
        }
    }
    Ok(String::new())
}

/// `((spec or {}).get(key) or {}).items()`, those that are mappings, with their ids as words.
pub fn rows_of(spec: &Value, key: &str) -> R<Vec<(String, Value)>> {
    let rows = at(&or_empty(spec.clone()), key)?;
    let rows = pairs(&rows, "items")?;
    let rows = rows.into_iter().filter(|(_, v)| is_mapping(v));
    rows.map(|(k, v)| Ok((py_str(&k)?, v))).collect()
}

pub fn as_dict<T: Into<Value>>(rows: Vec<(String, T)>) -> Value {
    let mut out = Map::new();
    for (k, v) in rows {
        out.insert(k, v.into());
    }
    dict_value(out.into_iter().map(|(k, v)| (json!(k), v)).collect())
}

/// `treatments(spec).items()`.
pub fn treated(spec: &Value) -> R<Vec<(String, String)>> {
    let mut out = Vec::new();
    for (id, b) in rows_of(spec, "bodies")? {
        let t = at(&b, "treatment")?;
        if let Some(t) = TREATMENTS.iter().find(|known| t == **known) {
            out.push((id, (*t).to_owned()));
        }
    }
    Ok(out)
}

/// Port of `treatments`: body id -> the treatment said for it.
pub fn treatments(spec: Option<Value>) -> Result<Value, String> {
    Ok(as_dict(treated(&spec.unwrap_or_default())?))
}
