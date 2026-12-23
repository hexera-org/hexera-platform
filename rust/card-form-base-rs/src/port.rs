//! The Rust port of `src/meshpipeline/application/card_form_base.py`: what can be set on the card (SETTINGS), a row's
//! id and places, a value in the card's words, the commands that build, and the mesher a form has set with what it
//! carries out (engineer/settable's table, written here as that module spells it). Values arrive as the bindings send
//! Python's (`serde_json::Value` plus `$` markers) and every read keeps Python's errors.

#![forbid(unsafe_code)]

use controls_rs::port::{
    R, bytes_of, latest_of, or_dict, pick, py_order, strip, text, text_or_empty, where_key,
};
use ground_plane_rs::port::type_name;
use measured_setup_rs::port::{float, float_caught};
use num_bigint::BigInt;
use num_traits::Signed;
use serde_json::{Value, json};
use turn_rs::port::carry::{answer, call};
use turn_rs::port::dicts::hashable;
use turn_rs::port::{at_or, commas, dumps_sorted, equal, general, items, py_int};
use user_notes_rs::port::py::{arg, get, is};
use vocabulary_rs::port::truthy;

/// `SETTINGS`: key|stage|label|the record's op|its field|unit|range.
pub const SETTINGS: &str = "part.unit|Part|Unit||||
part.file|Part|File||||
part.flow|Part|Flow||||
part.reference|Part|Reference length|||mm|gt0
part.opening|Openings|Opening||||
mesher|Mesher|Mesher||||
volume_mesher|Mesher|Volume mesher|volume_mesher|algorithm||
elements.kind|Elements|Element type|elements|kind||
elements.order|Elements|Order|elements|order||
size.base|Sizes|Base size|size|size_mm|mm|gt0
size.local|Sizes|Local size|size|size_mm|mm|gt0
growth|Sizes|Growth|growth|rate||gt1
refinement|Sizes|Automatic refinement|auto_refinement|on||
refinement.points_per_circle|Sizes|Elements round a circle|auto_refinement|points_per_circle||min1
refinement.through_thickness|Sizes|Elements through thin walls|auto_refinement|elements_through_thickness||min1
layers.count|Layers|Layers|layers|count||min0
layers.first|Layers|First layer|layers|first_mm|mm|gt0
layers.growth|Layers|Layer growth|layers|growth||gt1
layers.total|Layers|Total height|layers|total_mm|mm|gt0
flow.direction|Flow|Direction|flow|direction||
ground|Flow|On the ground|ground|on||
domain.upstream|Far field|Ahead|domain|upstream|mm|gt0
domain.downstream|Far field|Behind|domain|downstream|mm|gt0
domain.sides|Far field|Sides|domain|sides|mm|gt0
domain.top|Far field|Above and below|domain|top|mm|gt0";
pub const BASE: &str = "size.base";
pub const WHOLE: &str = "Whole part";

/// A table's rows: one per line, fields split by `|`.
pub fn table_rows<const N: usize>(table: &'static str) -> impl Iterator<Item = [&'static str; N]> {
    table.lines().map(|l| {
        let mut fields = l.split('|');
        std::array::from_fn(|_| fields.next().unwrap_or_default())
    })
}

/// The table's row for `key` (its first field).
pub fn row_for<const N: usize>(table: &'static str, key: &str) -> Option<[&'static str; N]> {
    table_rows(table).find(|r| r[0] == key)
}

/// `key in WORDS`, for a table of space-separated words.
pub fn among(words: &str, key: &str) -> bool {
    words.split(' ').any(|w| w == key)
}

// ------------------------------------------------------------------------------------------------
// what each mesher carries out (engineer/settable)

/// engineer/settable's table: engine|flow|its rows (`R`: the refinement pair, `L`: the four layer rows, `B`: the flow
/// and the far field box)|where a size goes|the commands made on the whole wall|the limits it keeps (`H`: the hex
/// core's; `<n`: kept at most n)|of a first layer and a total height set together, the one built (blank: the first
/// layer)|what else of a plan it carries out (the card's closed lines)|the rows and lines that stay on the card though it
/// cannot make them (Proceed refuses them)
const MESHERS: &str = "gmsh||volume_mesher elements.kind elements.order size.local growth R \
refinement.through_thickness auto_refinement@faces|wall faces region||min_quality max_aspect_ratio max_growth||graded_size \
expression_size small_features structured group joints mesh_faces_as_one optimise
bodyfit|external|size.local growth R L layers@faces B ground|wall faces region|auto_refinement|H||graded_size \
expression_size mesh_faces_as_one layers.builder auto_refinement.what ground.up domain.far_cell_mm domain.split_box
bodyfit|internal|elements.kind size.local growth R L|wall faces region|auto_refinement|H||graded_size layers.builder \
auto_refinement.what
snappy|external|L B ground|wall|layers|max_skewness<4||ground.up
snappy|internal|size.local L|wall region||max_skewness<4||
cfmesh|external|size.local L B|wall region|layers|max_non_ortho|||ground ground.up
cfmesh|internal|size.local L|wall region||max_non_ortho||
netgen|internal|L|wall|layers|||
vmtk|internal|layers.count layers.first layers.total|wall|layers||layers.total|";
pub const SHORT: &str = "R|refinement refinement.points_per_circle
L|layers.count layers.first layers.growth layers.total
B|flow.direction domain.upstream domain.downstream domain.sides domain.top
H|max_growth max_non_ortho max_skewness max_aspect_ratio";

/// `settable.Settable`: one mesher's part of the card.
pub struct Table {
    pub rows: Vec<&'static str>,
    pub sizes: &'static str,
    pub whole: &'static str,
    pub limits: Vec<(&'static str, Value)>,
    pub details: Vec<&'static str>,
    pub stays: Vec<&'static str>,
    pub count: bool,
    pub stack: &'static str,
}

impl Table {
    /// `takes_place`: whether a command of kind `op` on this kind of place is carried out.
    pub fn takes_place(&self, op: &str, kind: &str) -> bool {
        kind == "wall"
            || among(self.whole, op)
            || (op == "size" && among(self.sizes, kind))
            || (kind == "faces" && self.rows.contains(&format!("{op}@faces").as_str()))
    }

    /// `key in table.rows` (a frozenset: the key must hash).
    pub fn has(&self, key: &Value) -> R<bool> {
        hashable(key)?;
        Ok(key.as_str().is_some_and(|k| self.rows.contains(&k)))
    }

    pub fn limit(&self, metric: &str) -> Option<&Value> {
        self.limits
            .iter()
            .find(|(m, _)| *m == metric)
            .map(|(_, r)| r)
    }
}

/// `settable.MESHERS`: every (engine, flow) the table has.
pub fn meshers() -> impl Iterator<Item = (&'static str, &'static str)> {
    table_rows::<2>(MESHERS).map(|[e, f]| (e, f))
}

/// `settable.of(engine, flow)`: the mesher's row of the table, a flow it has no row for read by the one it has (round
/// the body first); None for one the card sets nothing on.
pub fn settable(engine: &str, flow: &str) -> Option<Table> {
    let row = [flow, "external", "", "internal"]
        .iter()
        .find_map(|f| table_rows::<9>(MESHERS).find(|r| r[0] == engine && r[1] == *f))?;
    let [_, _, own, sizes, whole, limits, stack, details, stays] = row;
    let long =
        |w: &'static str| row_for::<2>(SHORT, w).map_or(vec![w], |r| r[1].split(' ').collect());
    let mut limited = Vec::new();
    for l in limits.split(' ').filter(|l| !l.is_empty()).flat_map(long) {
        let (m, most) = l
            .split_once('<')
            .map_or((l, None), |(m, n)| (m, n.parse::<i64>().ok()));
        limited.push((m, most.map_or_else(|| json!({}), |n| json!({"max": n}))));
    }
    Some(Table {
        rows: [
            vec!["mesher", BASE],
            own.split(' ').flat_map(long).collect(),
        ]
        .concat(),
        sizes,
        whole,
        limits: limited,
        details: details.split(' ').filter(|d| !d.is_empty()).collect(),
        stays: stays.split(' ').filter(|d| !d.is_empty()).collect(),
        count: true,
        stack: pick(stack.is_empty(), "layers.first", stack),
    })
}

/// `_clean`: a whole float as an int.
pub fn clean(x: &Value) -> Value {
    if type_name(x) == "float"
        && let Some(f) = float(x).filter(|f| f.fract() == 0.0 && f.abs() < 1e15)
    {
        return json!(f as i64);
    }
    x.clone()
}

/// Port of `place_words`: the whole part, a group's name, or the places' ids.
pub fn place(wh: &Value, names: &Value) -> R<Value> {
    let all: Vec<Value> = match wh {
        Value::Array(a) => a.clone(),
        _ if truthy(wh) => vec![wh.clone()],
        _ => Vec::new(),
    };
    if all.len() == 1 && is(&all[0], "all") {
        return Ok(json!(WHOLE));
    }
    if let Some(strs) = all.iter().map(Value::as_str).collect::<Option<Vec<&str>>>() {
        let mut sorted = strs.clone();
        sorted.sort_by(|a, b| py_order(a, b));
        let named = at_or(names, &where_key(&json!(sorted))?)?;
        if truthy(&named) {
            return Ok(named);
        }
        return Ok(json!(strs.join(", ")));
    }
    Ok(json!(pick(
        all.len() == 1,
        "A region".to_owned(),
        format!("{} regions", all.len())
    )))
}

/// `_said_value`: a value as the card says it.
pub fn said_value(v: &Value, unit: &str) -> R<String> {
    let txt = match type_name(v) {
        "bool" => return Ok((if truthy(v) { "on" } else { "off" }).into()),
        "int" => {
            let n = py_int(v)?;
            if n.abs() >= BigInt::from(10000) {
                commas(&n)
            } else {
                general(v)?
            }
        }
        "float" => general(v)?,
        _ => text(v)?,
    };
    Ok(strip(&format!("{txt} {unit}")))
}

/// `_PLACED`: the per-place keys (a setting of a command that names its places).
pub const PLACED: &str = "part.opening size.local refinement refinement.points_per_circle \
    refinement.through_thickness layers.count layers.first layers.growth layers.total";

/// A setting's range, as `SETTINGS` writes it.
pub fn range_of(code: &str) -> Option<Value> {
    match code {
        "gt0" => Some(json!({"gt": 0})),
        "gt1" => Some(json!({"gt": 1})),
        "min0" => Some(json!({"min": 0, "whole": true})),
        "min1" => Some(json!({"min": 1, "whole": true})),
        _ => None,
    }
}

/// `_num`: a finite float of `v`, None for a bool or what `float()` refuses.
pub fn num(v: &Value) -> R<Option<f64>> {
    if type_name(v) == "bool" {
        return Ok(None);
    }
    let got = match bytes_of(v) {
        Some(b) => String::from_utf8(b)
            .ok()
            .filter(|t| t.is_ascii())
            .and_then(|t| float(&json!(t))),
        None => float_caught(v)?,
    };
    Ok(got.filter(|x| x.is_finite()))
}

/// `_choice_label`.
pub fn choice_label(row: &Value, v: &Value) -> R<String> {
    for c in items(&get(row, "allowed")?)? {
        let cv = get(&c, "value")?;
        if equal(&cv, v) && type_name(&get(&c, "value")?) == type_name(v) {
            return text(&get(&c, "label")?);
        }
    }
    said_value(v, &text_or_empty(&get(row, "unit")?)?)
}

/// `_row_of`: the settings row (and its place in the list).
pub fn row_of(form: &Value, key: &str, wh: &Value) -> R<Option<(usize, Value)>> {
    for (i, r) in items(&get(form, "settings")?)?.into_iter().enumerate() {
        if is(&get(&r, "key")?, key)
            && (!among(PLACED, key) || where_key(&get(&r, "where")?)? == where_key(wh)?)
        {
            return Ok(Some((i, r)));
        }
    }
    Ok(None)
}

/// `_mesher`: (the mesher set, its name as the user reads it, what it carries out).
pub fn mesher(form: &Value) -> R<(String, String, Option<Table>)> {
    let row = or_dict(row_of(form, "mesher", &Value::Null)?.map_or(Value::Null, |(_, r)| r));
    let engine = text_or_empty(&get(&row, "value")?)?;
    let name = choice_label(&row, &json!(engine))?;
    let flow = text_or_empty(&get(&or_dict(get(form, "goal")?), "flow")?)?;
    let table = settable(&engine, &flow);
    Ok((engine, name, table))
}

/// A settings row's id (`setting_id`): the key itself when it is not a placed one or names no places.
pub fn row_id(key: &Value, wh: &Value) -> R<Value> {
    let Some(k) = key.as_str().filter(|k| among(PLACED, k)) else {
        return Ok(key.clone());
    };
    if wh.is_null() {
        return Ok(key.clone());
    }
    let all = match wh {
        Value::Array(a) => a.clone(),
        _ => vec![wh.clone()],
    };
    let mut parts = Vec::new();
    for w in &all {
        parts.push(match w.as_str() {
            Some(s) => s.to_owned(),
            None => dumps_sorted(w, false)?,
        });
    }
    Ok(json!(format!("{k}@{}", parts.join(","))))
}

// ------------------------------------------------------------------------------------------------
// the exports

/// An export's body, with Python's lone surrogates carried in and out.
fn go(f: impl FnOnce() -> R<Value>) -> R<Value> {
    let _call = call();
    answer(f())
}

/// Port of `_num` (`src/meshpipeline/application/card_form_base.py:59`).
pub fn _num(v: Value) -> Result<Option<f64>, String> {
    let got = go(|| Ok(num(&arg(Some(v))?)?.map_or(Value::Null, |x| json!(x))))?;
    Ok(got.as_f64())
}

/// Port of `_clean` (`src/meshpipeline/application/card_form_base.py:69`).
pub fn _clean(x: Value) -> Result<Value, String> {
    go(|| Ok(clean(&arg(Some(x))?)))
}

/// Port of `_where_key` (`src/meshpipeline/application/card_form_base.py:76`).
pub fn _where_key(r#where: Value) -> Result<String, String> {
    let got = go(|| Ok(json!(where_key(&arg(Some(r#where))?)?)))?;
    Ok(got.as_str().unwrap_or_default().to_owned())
}

/// Port of `effective` (`src/meshpipeline/application/card_form_base.py:80`).
pub fn effective(controls: Value) -> Result<Vec<Value>, String> {
    let got = go(|| Ok(Value::Array(latest_of(&arg(Some(controls))?)?)))?;
    Ok(got.as_array().cloned().unwrap_or_default())
}

/// Port of `place_words` (`src/meshpipeline/application/card_form_base.py:87`).
pub fn place_words(r#where: Value, names: Option<Value>) -> Result<Value, String> {
    go(|| place(&arg(Some(r#where))?, &arg(names)?))
}

/// Port of `setting_id` (`src/meshpipeline/application/card_form_base.py:108`).
pub fn setting_id(key: String, r#where: Option<Value>) -> Result<Value, String> {
    go(|| row_id(&json!(key), &arg(r#where)?))
}

/// Port of `_said_value` (`src/meshpipeline/application/card_form_base.py:116`).
pub fn _said_value(v: Value, unit: String) -> Result<Value, String> {
    go(|| Ok(json!(said_value(&arg(Some(v))?, &unit)?)))
}

/// Port of `_choice_label` (`src/meshpipeline/application/card_form_base.py:125`).
pub fn _choice_label(row: Value, v: Value) -> Result<Value, String> {
    go(|| Ok(json!(choice_label(&arg(Some(row))?, &arg(Some(v))?)?)))
}

/// Port of `_row_of` (`src/meshpipeline/application/card_form_base.py:132`).
pub fn _row_of(form: Value, key: String, r#where: Value) -> Result<Option<Value>, String> {
    let got = go(|| {
        Ok(row_of(&arg(Some(form))?, &key, &arg(Some(r#where))?)?.map_or(Value::Null, |(_, r)| r))
    })?;
    Ok(pick(got.is_null(), None, Some(got)))
}

/// Port of `_mesher_data` (`src/meshpipeline/application/card_form_base.py:140`).
pub fn _mesher_data(form: Value) -> Result<Value, String> {
    go(|| {
        let (engine, name, table) = mesher(&arg(Some(form))?)?;
        let sorted = |mut v: Vec<&str>| {
            v.retain(|w| !w.is_empty());
            v.sort_by(|a, b| py_order(a, b));
            v.dedup();
            json!(v)
        };
        let data = table.map_or(Value::Null, |t| {
            let limits: serde_json::Map<String, Value> = t
                .limits
                .iter()
                .map(|(m, r)| ((*m).to_owned(), r.clone()))
                .collect();
            json!({"rows": sorted(t.rows.clone()), "sizes": sorted(t.sizes.split(' ').collect()),
                   "whole": sorted(t.whole.split(' ').collect()), "limits": limits,
                   "details": sorted(t.details.clone()), "count": t.count, "stack": t.stack})
        });
        Ok(json!({"$tuple": [engine, name, data]}))
    })
}
