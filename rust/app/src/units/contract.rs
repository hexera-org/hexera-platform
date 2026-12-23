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
    /// `list[Shape] | None`
    OptList(Shape),
    /// `int | float | str | bool` (a card form's value) in smart mode
    Scalar,
    /// `Scalar | None`
    OptScalar,
    /// `int | str | None` (a live card's `ref`)
    OptIntOrStr,
    /// `list[str | dict] | None` (a setting's `where`)
    OptWhere,
    /// `list[str | dict]` (a detail item's `where`)
    Where,
    /// `dict[str, Scalar | list[Scalar | None] | None]` (a form's `saved`)
    Saved,
    /// `Literal[1]`
    One,
    /// `list[list[str]]` (a card's rows)
    ListListStr,
    /// `dict[Literal["x", "y", "z"], int | float] | None` (a far-field row's lengths)
    OptLengths,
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

/// An int past 64 bits, or a NaN or an infinity, as it crosses from a port or the store (`{"$int": ..}`,
/// `{"$num": ..}`): the int, or the float, pydantic keeps.
fn marked_number(v: &Value) -> bool {
    matches!(
        crate::stored_json::marked(v),
        Some(crate::stored_json::Marked::Int(_) | crate::stored_json::Marked::NonFinite(_))
    )
}

/// `int | float` in smart mode: an int stays an int (of any size), a float a float (NaN and the infinities
/// too), a bool or numeric string is coerced; anything else is refused.
pub fn number(v: &Value) -> Option<Value> {
    match v {
        Value::Number(_) => Some(v.clone()),
        Value::Object(_) if marked_number(v) => Some(v.clone()),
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
        Value::Object(_)
            if matches!(
                crate::stored_json::marked(v),
                Some(crate::stored_json::Marked::Int(_))
            ) =>
        {
            Some(v.clone())
        }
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

/// `int | float | str | bool` in smart mode: a value of exactly one member's type is kept as it is (a JSON value always
/// is one); a list, a dict or null is refused.
fn scalar(v: &Value) -> Option<Value> {
    (matches!(v, Value::Number(_) | Value::String(_) | Value::Bool(_)) || marked_number(v))
        .then(|| v.clone())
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
        (
            Ty::OptStr
            | Ty::OptInt
            | Ty::OptNumber
            | Ty::OptLit(_)
            | Ty::OptObj(_)
            | Ty::OptList(_)
            | Ty::OptScalar
            | Ty::OptIntOrStr
            | Ty::OptWhere
            | Ty::OptLengths,
            Value::Null,
        ) => Ok(Value::Null),
        (Ty::Scalar | Ty::OptScalar, _) => scalar(v).ok_or_else(bad),
        // an int stays an int and a str a str (exact first); then lax int (a bool, an integral float)
        (Ty::OptIntOrStr, Value::String(_)) => Ok(v.clone()),
        (Ty::OptIntOrStr, _) => integer(v).ok_or_else(bad),
        (Ty::OptWhere | Ty::Where, Value::Array(items)) => {
            if items.iter().all(|i| i.is_string() || i.is_object()) {
                Ok(v.clone())
            } else {
                Err(bad())
            }
        }
        (Ty::Saved, Value::Object(m)) => {
            let mut out = Map::new();
            for (k, x) in m {
                let x = match x {
                    Value::Null => Value::Null,
                    Value::Array(items)
                        if items.iter().all(|i| i.is_null() || scalar(i).is_some()) =>
                    {
                        x.clone()
                    }
                    _ => scalar(x).ok_or_else(|| invalid(&format!("{field}.{k}")))?,
                };
                out.insert(k.clone(), x);
            }
            Ok(Value::Object(out))
        }
        (Ty::ListListStr, Value::Array(rows)) => {
            let ok = |r: &Value| {
                r.as_array()
                    .is_some_and(|cells| cells.iter().all(Value::is_string))
            };
            if rows.iter().all(ok) {
                Ok(v.clone())
            } else {
                Err(bad())
            }
        }
        (Ty::One, _) => integer(v).filter(|i| *i == json!(1)).ok_or_else(bad),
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
                    Value::Object(_) if marked_number(x) => x.clone(),
                    Value::Bool(_) => number(x).ok_or_else(|| invalid(&format!("{field}.{k}")))?,
                    _ => return Err(invalid(&format!("{field}.{k}"))),
                };
                out.insert(k.clone(), x);
            }
            Ok(Value::Object(out))
        }
        (Ty::OptLengths, Value::Object(m)) => {
            let mut out = Map::new();
            for (k, x) in m {
                let at = format!("{field}.{k}");
                if !matches!(k.as_str(), "x" | "y" | "z") {
                    return Err(invalid(&at));
                }
                out.insert(k.clone(), number(x).ok_or_else(|| invalid(&at))?);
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
        (Ty::List(shape) | Ty::OptList(shape), Value::Array(items)) => Ok(Value::Array(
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

// ------------------------------------------------------------------------------------------------- the live card
const CARD_STARTED: Shape = &[
    ("job_id", Ty::OptStr, Some(null)),
    ("study_id", Ty::OptStr, Some(null)),
];
fn direct() -> Value {
    json!("direct")
}
fn fals() -> Value {
    json!(false)
}
fn tru() -> Value {
    json!(true)
}
fn proceed() -> Value {
    json!("Proceed")
}
fn one() -> Value {
    json!(1)
}
fn card_repair() -> Value {
    json!({ "choice": "direct", "suggested": false, "why": "", "locked": false })
}
const CARD_REPAIR: Shape = &[
    ("choice", Ty::Lit(&["direct", "repair"]), Some(direct)),
    ("suggested", Ty::Bool, Some(fals)),
    ("why", Ty::Str, Some(empty_str)),
    ("locked", Ty::Bool, Some(fals)),
];
const FORM_OPS: &[&str] = &["<=", ">=", "<", ">", "==", "~"];
const FORM_RANGE: Shape = &[
    ("gt", Ty::OptNumber, Some(null)),
    ("min", Ty::OptNumber, Some(null)),
    ("lt", Ty::OptNumber, Some(null)),
    ("max", Ty::OptNumber, Some(null)),
    ("whole", Ty::Bool, Some(fals)),
];
const FORM_CHOICE: Shape = &[("value", Ty::Scalar, None), ("label", Ty::Str, None)];
const FORM_GOAL: Shape = &[
    ("analysis", Ty::OptLit(&["fea", "cfd"]), Some(null)),
    ("text", Ty::Str, Some(empty_str)),
    ("aim", Ty::OptObj(AIM), Some(null)),
    ("flow", Ty::OptLit(&["external", "internal"]), Some(null)),
];
const FORM_SETTING: Shape = &[
    ("id", Ty::Str, None),
    ("stage", Ty::Str, None),
    ("key", Ty::Str, None),
    ("label", Ty::Str, None),
    ("value", Ty::OptScalar, None),
    ("unit", Ty::Str, Some(empty_str)),
    ("editable", Ty::Bool, Some(fals)),
    ("allowed", Ty::OptList(FORM_CHOICE), Some(null)),
    ("range", Ty::OptObj(FORM_RANGE), Some(null)),
    ("where", Ty::OptWhere, Some(null)),
    ("place", Ty::Str, Some(empty_str)),
    ("removable", Ty::Bool, Some(fals)),
    ("lengths_mm", Ty::OptLengths, Some(null)),
];
const FORM_LIMIT: Shape = &[
    ("id", Ty::Str, None),
    ("metric", Ty::Str, None),
    ("label", Ty::Str, None),
    ("op", Ty::Lit(FORM_OPS), None),
    ("value", Ty::Number, None),
    ("unit", Ty::Str, Some(empty_str)),
    ("removable", Ty::Bool, Some(tru)),
];
const FORM_LIMIT_CHOICE: Shape = &[
    ("metric", Ty::Str, None),
    ("label", Ty::Str, None),
    ("op", Ty::Lit(FORM_OPS), None),
    ("unit", Ty::Str, Some(empty_str)),
    ("range", Ty::OptObj(FORM_RANGE), Some(null)),
];
const FORM_VARIABLE: Shape = &[
    ("id", Ty::Str, None),
    ("name", Ty::Str, None),
    ("label", Ty::Str, None),
    ("from", Ty::Number, None),
    ("to", Ty::Number, None),
    ("count", Ty::OptInt, Some(null)),
    ("unit", Ty::Str, Some(empty_str)),
    ("editable", Ty::Bool, Some(fals)),
];
const FORM_OUTPUT: Shape = &[
    ("id", Ty::Str, None),
    ("format", Ty::Str, None),
    ("label", Ty::Str, None),
    ("ticked", Ty::Bool, None),
    ("editable", Ty::Bool, Some(fals)),
];
/// `contracts/workspace.FormDetailItem`.
const FORM_DETAIL_ITEM: Shape = &[
    ("id", Ty::Str, None),
    ("place", Ty::Str, Some(empty_str)),
    ("where", Ty::Where, Some(empty_list)),
    ("rows", Ty::List(FORM_SETTING), Some(empty_list)),
    ("removable", Ty::Bool, Some(fals)),
];
/// `contracts/workspace.FormDetails`.
const FORM_DETAILS: Shape = &[
    ("id", Ty::Str, None),
    ("label", Ty::Str, None),
    ("says", Ty::Str, Some(empty_str)),
    ("items", Ty::List(FORM_DETAIL_ITEM), None),
    ("others", Ty::List(FORM_DETAIL_ITEM), Some(empty_list)),
    ("add", Ty::Str, Some(empty_str)),
];
const CARD_FORM: Shape = &[
    ("version", Ty::One, Some(one)),
    ("revision", Ty::OptInt, Some(null)),
    ("goal", Ty::OptObj(FORM_GOAL), Some(null)),
    ("settings", Ty::List(FORM_SETTING), Some(empty_list)),
    ("details", Ty::List(FORM_DETAILS), Some(empty_list)),
    ("limits", Ty::List(FORM_LIMIT), Some(empty_list)),
    (
        "limit_choices",
        Ty::List(FORM_LIMIT_CHOICE),
        Some(empty_list),
    ),
    ("left_out", Ty::Str, Some(empty_str)),
    ("add_local_size", Ty::Bool, Some(fals)),
    ("variables", Ty::List(FORM_VARIABLE), Some(empty_list)),
    ("outputs", Ty::List(FORM_OUTPUT), Some(empty_list)),
    ("saved", Ty::Saved, Some(empty_map)),
];
/// `contracts/workspace.LiveCard`.
pub const LIVE_CARD: Shape = &[
    ("id", Ty::Str, None),
    ("revision", Ty::Int, None),
    (
        "kind",
        Ty::Lit(&["plan", "family", "study", "version", "change"]),
        None,
    ),
    ("ref", Ty::OptIntOrStr, Some(null)),
    ("title", Ty::Str, None),
    ("rows", Ty::ListListStr, Some(empty_list)),
    ("state", Ty::Lit(&["waiting", "approved"]), None),
    ("can_approve", Ty::Bool, None),
    ("missing", Ty::Str, Some(empty_str)),
    ("missing_row", Ty::Str, Some(empty_str)),
    ("note", Ty::Str, Some(empty_str)),
    ("can_change", Ty::Bool, Some(fals)),
    ("button", Ty::Str, Some(proceed)),
    ("started", Ty::OptObj(CARD_STARTED), Some(null)),
    ("repair", Ty::Obj(CARD_REPAIR), Some(card_repair)),
    ("form", Ty::OptObj(CARD_FORM), Some(null)),
];
/// `api/v1/chat_card.PartReading`.
pub const PART_READING: Shape = &[
    ("state", Ty::Lit(&["running", "done", "failed"]), None),
    ("why", Ty::Str, Some(empty_str)),
    ("seconds", Ty::OptNumber, Some(null)),
    ("reply_key", Ty::OptStr, Some(null)),
];
