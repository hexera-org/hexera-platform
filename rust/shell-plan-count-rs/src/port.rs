//! The Rust port of `src/meshpipeline/application/shell_plan_count.py`: the shell plan's own count over the inputs the
//! part check kept (`shell_count`: `engines/gmsh/shell_adapter.planned_elements` and `_plan_sizes` with no requirement
//! and no count typed - the rules' sizes summed as CPython 3.12's `sum` adds floats). It never raises in Python: what
//! raises inside it is None here too. Values arrive as the bindings carry them (turn-rs). Refused (the caller hands the
//! request to Python): a count with a requirement or a count typed (the app never asks one), ints past 2**53 in its
//! arithmetic.

#![forbid(unsafe_code)]

use num_bigint::BigInt;
use num_traits::{FromPrimitive, Signed};
use serde_json::{Value, json};
use turn_rs::port::dicts::{hashable, py_dict, py_type};
use turn_rs::port::{at, equal, int, is_mapping, items, number, py_int};
use vocabulary_rs::port::truthy;

type R<T> = Result<T, String>;

/// What a refusal says (the caller's `port` reads it as Python's).
const REFUSED: &str = "is not read by this port";
/// What raises inside `shell_count`, whose own `except` answers None (no words needed).
const RAISED: &str = "raised";
/// 2**53: past it an int is not a float exactly.
const EXACT: f64 = 9_007_199_254_740_992.0;

fn refuse<T>(what: &str) -> R<T> {
    Err(format!("{what} {REFUSED}"))
}

/// A number field as `(value, is an int)` (a bool is an int); anything else raises.
fn num(v: &Value) -> R<(f64, bool)> {
    match py_type(v) {
        "bool" | "int" => {
            let x: f64 = py_int(v)?.to_string().parse().map_err(|_| RAISED)?;
            if x.abs() > EXACT {
                return refuse("an int past 2**53");
            }
            Ok((x, true))
        }
        "float" => Ok((number(v)?, false)),
        _ => Err(RAISED.into()),
    }
}

/// `d[key]` of a dict's items.
fn field(d: &[(Value, Value)], key: &str) -> R<Value> {
    let found = d.iter().find(|(k, _)| equal(k, &json!(key)));
    Ok(found.ok_or(RAISED)?.1.clone())
}

/// `top / size ** 2`: an int squared exactly (refused past 2**53), a float through C's `pow` (raising when a finite one
/// leaves the range); a division by zero raises.
fn per_size(top: f64, (size, int): (f64, bool)) -> R<f64> {
    let sq = if int {
        if size * size > EXACT {
            return refuse("an int squared past 2**53");
        }
        size * size
    } else {
        size.powf(std::hint::black_box(2.0))
    };
    if (size.is_finite() && sq.is_infinite()) || sq == 0.0 {
        return Err(RAISED.into());
    }
    Ok(top / sq)
}

/// `sum(...)` of floats as CPython 3.12 adds them, then `int(round(...))`: the int 0 for no item, Neumaier's
/// compensated sum after it.
fn rounded_sum(xs: &[f64]) -> R<BigInt> {
    // (no item: the int 0, which rounds to itself as 0.0 does)
    let (first, rest) = xs.split_first().unwrap_or((&0.0, &[]));
    let (mut f, mut c) = (0.0 + first, 0.0);
    for &x in rest {
        let t = f + x;
        let (big, small) = [(f, x), (x, f)][usize::from(f.abs() < x.abs())];
        c += (big - t) + small;
        f = t;
    }
    let f = if c != 0.0 && c.is_finite() { f + c } else { f };
    BigInt::from_f64(f.round_ties_even()).ok_or_else(|| RAISED.into())
}

/// `shell_adapter.planned_elements(inputs, ...)` with nothing typed, then `shell_planned`'s own test: the count, or None.
fn count(inputs: &Value, requirements: Option<Value>, target: Option<Value>) -> R<Option<Value>> {
    // (`dict(requirements) if requirements else None`, and the target's: made before the count is asked)
    let typed = |v: Option<Value>, but: &str| -> R<bool> {
        let keys = py_dict(&v.filter(truthy))?;
        Ok(keys.iter().any(|(k, _)| !equal(k, &json!(but))))
    };
    let typed = typed(requirements, "places")? | typed(target, "")?;
    if !is_mapping(inputs) || !equal(&at(inputs, "version")?, &json!(1)) {
        return Ok(None);
    }
    if typed {
        return refuse("a shell count with a requirement or a count typed");
    }
    // (a key missing raises as a value that is not iterable does: either way the count is None)
    let iterate = |v: &Value| turn_rs::port::dicts::iterate(v).ok_or(RAISED);
    let rows = iterate(&at(inputs, "rows")?)?;
    let mut facts = Vec::new();
    for f in iterate(&at(inputs, "faces")?)? {
        facts.push(py_dict(&Some(f))?);
    }
    // (`set(inputs.get("interior") or ())`, and `list(inputs.get("owners") or [])` handed to `_plan_sizes`)
    items(&at(inputs, "interior")?)?
        .iter()
        .try_for_each(hashable)?;
    items(&at(inputs, "owners")?)?;
    if rows.len() != facts.len() {
        return Err(RAISED.into()); // (zip(strict=True))
    }
    let mm = match at(inputs, "mm")? {
        v if truthy(&v) => number(&v)?,
        _ => 1.0,
    };
    // `f["area"] / r["size_mm"] ** 2` (the rules' own) and `f["area"] * mm * mm / r["size_mm"] ** 2` (the plan's)
    let (mut rules, mut planned) = (Vec::new(), Vec::new());
    for (f, r) in facts.iter().zip(&rows) {
        let (area, _) = num(&field(f, "area")?)?;
        let size = num(&at(r, "size_mm")?)?;
        rules.push(per_size(area, size)?);
        planned.push(per_size(area * mm * mm, size)?);
    }
    // `size_plan(rows, None, areas, curved=...)`'s arguments: each face's bend and widths (`min` compares two numbers)
    for f in &facts {
        field(f, "bend")?;
        let (box_width, _) = num(&field(f, "box_width")?)?;
        let width = field(f, "width")?;
        if box_width > 0.0 {
            num(&width)?;
        }
    }
    let (elements, rules) = (rounded_sum(&planned)?, rounded_sum(&rules)?);
    if !elements.is_positive() {
        return Ok(None);
    }
    let (elements, rules) = (int(&elements), int(&rules));
    Ok(Some(
        json!({"elements": elements, "rules_elements": rules, "size_mm": null, "user_size": false}),
    ))
}

/// Port of `shell_count` (`src/meshpipeline/application/shell_plan_count.py`).
pub fn shell_count(
    session_id: String,
    inputs: Value,
    requirements: Option<Value>,
    target: Option<Value>,
) -> Result<Option<Value>, String> {
    let _ = session_id; // (named in the log line only)
    if !truthy(&inputs) {
        return Ok(None);
    }
    match count(&inputs, requirements, target) {
        Err(e) if !e.contains(REFUSED) => Ok(None),
        got => got,
    }
}
