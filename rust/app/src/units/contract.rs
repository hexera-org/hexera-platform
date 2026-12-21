//! The workspace contract's shapes as pydantic validates and dumps them
//! (`contracts/workspace.py`, `model_validate(...).model_dump(mode="json", by_alias=True)`): every
//! field in its order, defaults filled, extras refused, values coerced the way lax mode does.
//! A value the model refuses is a validation error, which the routes answer as a 500.

use serde_json::{Map, Value, json};

/// How one field is validated and dumped.
#[derive(Clone, Copy)]
pub enum Ty {
    Str,
    OptStr,
    Int,
    OptInt,
    Number,
    OptNumber,
    Bool,
    Lit(&'static [&'static str]),
    OptLit(&'static [&'static str]),
    /// `dict[str, int | float | str]` (a build's facts)
    Facts,
    /// `list[str]`
    ListStr,
    Obj(Shape),
    OptObj(Shape),
    List(Shape),
}

/// A shape's fields: (dumped name, type, default when absent; `None` = required). A field named
/// `from` also takes `from_` (its Python name; the models populate by name).
pub type Shape = &'static [(&'static str, Ty, Option<fn() -> Value>)];

pub fn invalid(what: &str) -> String {
    format!("1 validation error: {what}")
}

fn mapping(v: &Value) -> Option<&Map<String, Value>> {
    match v {
        Value::Object(m) => Some(m),
        _ => None,
    }
}

/// `int | float` in smart mode: an int stays an int, a float a float, a bool or numeric string is
/// coerced; anything else is refused.
pub fn number(v: &Value) -> Option<Value> {
    match v {
        Value::Number(_) => Some(v.clone()),
        Value::Bool(b) => Some(json!(i64::from(*b))),
        Value::String(s) => {
            let t = s.trim();
            t.parse::<i64>().map(|i| json!(i)).ok().or_else(|| {
                t.parse::<f64>()
                    .ok()
                    .and_then(|f| serde_json::Number::from_f64(f).map(Value::Number))
            })
        }
        _ => None,
    }
}

/// `int` in lax mode: an int, a bool, an integral float, a string of an int.
fn integer(v: &Value) -> Option<Value> {
    match v {
        Value::Number(n) if n.is_i64() || n.is_u64() => Some(v.clone()),
        Value::Number(n) => n
            .as_f64()
            .filter(|f| f.fract() == 0.0 && f.is_finite())
            .and_then(|f| {
                #[expect(
                    clippy::cast_possible_truncation,
                    reason = "an integral float within i64, checked below"
                )]
                let i = f as i64;
                (i as f64 == f).then(|| json!(i))
            }),
        Value::Bool(b) => Some(json!(i64::from(*b))),
        Value::String(s) => s.trim().parse::<i64>().ok().map(|i| json!(i)),
        _ => None,
    }
}

fn boolean(v: &Value) -> Option<Value> {
    match v {
        Value::Bool(_) => Some(v.clone()),
        Value::Number(n) => match n.as_f64() {
            Some(0.0) => Some(json!(false)),
            Some(1.0) => Some(json!(true)),
            _ => None,
        },
        Value::String(s) => match s.to_lowercase().as_str() {
            "0" | "off" | "f" | "false" | "n" | "no" => Some(json!(false)),
            "1" | "on" | "t" | "true" | "y" | "yes" => Some(json!(true)),
            _ => None,
        },
        _ => None,
    }
}

/// One value of a field of type `ty`, validated and dumped.
pub fn valid(ty: Ty, v: &Value, field: &str) -> Result<Value, String> {
    let bad = || invalid(field);
    let lit = |set: &[&str]| {
        v.as_str()
            .filter(|s| set.contains(s))
            .map(|s| json!(s))
            .ok_or_else(bad)
    };
    match (ty, v) {
        (Ty::OptStr | Ty::OptInt | Ty::OptNumber | Ty::OptLit(_) | Ty::OptObj(_), Value::Null) => {
            Ok(Value::Null)
        }
        (Ty::Str | Ty::OptStr, Value::String(_)) => Ok(v.clone()),
        (Ty::Int | Ty::OptInt, _) => integer(v).ok_or_else(bad),
        (Ty::Number | Ty::OptNumber, _) => number(v).ok_or_else(bad),
        (Ty::Bool, _) => boolean(v).ok_or_else(bad),
        (Ty::Lit(set) | Ty::OptLit(set), _) => lit(set),
        (Ty::Facts, Value::Object(m)) => {
            let mut out = Map::new();
            for (k, x) in m {
                let x = match x {
                    Value::Number(_) | Value::String(_) => x.clone(),
                    Value::Bool(_) => number(x).ok_or_else(|| invalid(&format!("{field}.{k}")))?,
                    _ => return Err(invalid(&format!("{field}.{k}"))),
                };
                out.insert(k.clone(), x);
            }
            Ok(Value::Object(out))
        }
        (Ty::ListStr, Value::Array(items)) => {
            if items.iter().all(Value::is_string) {
                Ok(v.clone())
            } else {
                Err(bad())
            }
        }
        (Ty::Obj(shape) | Ty::OptObj(shape), _) => shaped(v, shape, field),
        (Ty::List(shape), Value::Array(items)) => Ok(Value::Array(
            items
                .iter()
                .map(|i| shaped(i, shape, field))
                .collect::<Result<Vec<_>, _>>()?,
        )),
        _ => Err(bad()),
    }
}

/// `Shape.model_validate(item).model_dump(by_alias=True)`.
pub fn shaped(item: &Value, shape: Shape, what: &str) -> Result<Value, String> {
    let m = mapping(item).ok_or_else(|| invalid(what))?;
    let known = |k: &str| {
        shape
            .iter()
            .any(|(n, _, _)| *n == k || (*n == "from" && k == "from_"))
    };
    if let Some(extra) = m.keys().find(|k| !known(k)) {
        return Err(invalid(&format!(
            "{what}.{extra}: extra inputs are not permitted"
        )));
    }
    let mut out = Map::new();
    for (name, ty, default) in shape {
        let given = m.get(*name).or_else(|| {
            if *name == "from" {
                m.get("from_")
            } else {
                None
            }
        });
        let v = match (given, default) {
            (Some(v), _) => valid(*ty, v, &format!("{what}.{name}"))?,
            (None, Some(d)) => d(),
            (None, None) => return Err(invalid(&format!("{what}.{name}: field required"))),
        };
        out.insert((*name).into(), v);
    }
    Ok(Value::Object(out))
}

pub const OPS: &[&str] = &["<=", ">=", "<", ">", "=="];
pub const BUILD_STATUS: &[&str] = &[
    "building",
    "passed",
    "notes",
    "concerns",
    "not_reviewed",
    "not_delivered",
    "stopped",
];
pub const WORKER_MODES: &[&str] = &["as_set", "fix", "free"];

fn null() -> Value {
    Value::Null
}
fn empty_str() -> Value {
    json!("")
}
fn empty_list() -> Value {
    json!([])
}
fn empty_map() -> Value {
    json!({})
}
fn zero() -> Value {
    json!(0)
}
fn no() -> Value {
    json!(false)
}

pub const CHECK: Shape = &[
    ("name", Ty::Str, None),
    ("field", Ty::Str, None),
    ("op", Ty::Lit(OPS), None),
    ("limit", Ty::Number, None),
    ("value", Ty::OptNumber, None),
    (
        "result",
        Ty::Lit(&["passed", "failed", "not_measured"]),
        None,
    ),
    ("measure", Ty::OptStr, Some(null)),
];
pub const STEP: Shape = &[
    ("name", Ty::Str, None),
    ("seconds", Ty::OptNumber, None),
    ("reused", Ty::Bool, Some(no)),
];
pub const TRY: Shape = &[
    ("id", Ty::Str, None),
    ("kept", Ty::Bool, None),
    ("why", Ty::Str, Some(empty_str)),
];
pub const PICTURE: Shape = &[
    ("url", Ty::Str, None),
    ("caption", Ty::Str, Some(empty_str)),
];

const AIM: Shape = &[
    ("field", Ty::Str, None),
    ("better", Ty::Lit(&["high", "low"]), None),
    ("tolerance", Ty::OptNumber, Some(null)),
];
const LIMIT: Shape = &[
    ("field", Ty::Str, None),
    ("op", Ty::Lit(OPS), None),
    ("value", Ty::Number, None),
];
const VARY: Shape = &[
    ("field", Ty::Str, None),
    ("from", Ty::Number, None),
    ("to", Ty::Number, None),
];
const BUDGET: Shape = &[("builds", Ty::Int, None), ("used", Ty::Int, Some(zero))];
const ESTIMATE: Shape = &[("seconds", Ty::Number, None), ("at_once", Ty::Int, None)];
const BEST: Shape = &[
    ("build", Ty::Int, None),
    ("value", Ty::OptNumber, None),
    ("why", Ty::Str, Some(empty_str)),
];
const WORKER: Shape = &[
    ("build", Ty::OptInt, None),
    (
        "state",
        Ty::Lit(&["waiting", "working", "done", "failed"]),
        None,
    ),
    ("doing", Ty::Str, Some(empty_str)),
    ("step", Ty::OptInt, Some(null)),
    ("of", Ty::OptInt, Some(null)),
    ("status", Ty::OptLit(BUILD_STATUS), Some(null)),
    ("numbers", Ty::Facts, Some(empty_map)),
    ("since", Ty::OptStr, Some(null)),
];
const ROUND: Shape = &[
    ("n", Ty::Int, None),
    ("why", Ty::Str, Some(empty_str)),
    ("workers", Ty::List(WORKER), Some(empty_list)),
];

/// `contracts/workspace.Study`.
pub const STUDY: Shape = &[
    ("id", Ty::Str, None),
    ("kind", Ty::Lit(&["study", "family", "region_swarm"]), None),
    ("name", Ty::Str, None),
    (
        "status",
        Ty::Lit(&["waiting_proceed", "running", "ended", "stopped"]),
        None,
    ),
    ("aim", Ty::OptObj(AIM), None),
    ("limits", Ty::List(LIMIT), Some(empty_list)),
    ("vary", Ty::List(VARY), Some(empty_list)),
    ("worker_mode", Ty::Lit(WORKER_MODES), None),
    ("plan", Ty::Str, Some(empty_str)),
    ("budget", Ty::Obj(BUDGET), None),
    ("estimate", Ty::OptObj(ESTIMATE), Some(null)),
    ("card_numbers", Ty::ListStr, Some(empty_list)),
    ("best", Ty::OptObj(BEST), Some(null)),
    ("rounds", Ty::List(ROUND), Some(empty_list)),
    ("started_at", Ty::OptStr, Some(null)),
    ("ended_at", Ty::OptStr, Some(null)),
];
