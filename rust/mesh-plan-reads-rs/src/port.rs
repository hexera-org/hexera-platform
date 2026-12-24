//! The Rust port of `src/meshpipeline/application/mesh_plan_reads.py`: what the chat is told of the plan's thinnest
//! wall (CHAT-F3) and of a wall the size the user typed holds (PLAN-fea-45, with engines/fea_plan's `held_walls` and its
//! words), that wall while the plan with the notes is worked out (CHAT-N5), one plan zone in the chat's words, and the
//! decisions mesh_lookup's reads make over what they read.

#![forbid(unsafe_code)]

use fea_check_rs::port::py::{float_value, go, list_or, or_empty, subscript};
use num_bigint::BigInt;
use serde_json::{Value, json};
use turn_rs::port::carry::unlone;
use turn_rs::port::dicts::{dict_value, items_of, iterate, marker, py_type};
use turn_rs::port::{at, int, is_mapping, number, py_int, py_str, str_or_empty};
use vocabulary_rs::port::truthy;

type R<T> = Result<T, String>;

const NOTES_CURRENT: &str = "current";
const NOTES_PENDING: &str = "pending";
const NOTES_UNREAD: &str = "unread";
const PLAN_PENDING: &str = "the plan with the user's notes (the sizes they typed) is still being worked out, so no planned size is held for this place yet: say that plainly - it shows on the plan card in a moment, and they can ask again - and never give the part check's earlier sizes (made before their notes) as the plan, nor the size they typed as the size at this place (the plan goes finer where a hole, a curve or a thin wall needs it to build valid, so the size here is not known until it is worked out)";
/// `_WALL_PLAN_KEYS`: the plan's own numbers on the thinnest wall.
const WALL_PLAN_KEYS: &str =
    "planned_size_mm planned_through_wall needed held_by_your_size rules_size_mm warning";
const PLAN_WALL_NOTE: &str = "the thinnest wall the plan holds, from the check's own measure of the part at that spot (rays across the wall there - finer than the part panel's wall rays): its face, its thickness and the planned count through it. Say this place when asked about the thinnest wall, as planned, never as built";
const PLAN_WALL_HELD_NOTE: &str = "the size the user typed holds on this wall too (it is the user's size, not the rules' size): the elements there are that size, so fewer than the rules' 2 go through it. Say it as a warning before the run, with the way to get the finer size there; never say the rules' finer size as what will be built";
/// application/fea_check.PLAN_FULL: the check's full plan among its kept plans.
const PLAN_FULL: &str = "full";
/// engines/fea_plan: elements through a wall, per quarter-turn of a hot spot, and a quarter-turn.
const WALL_ELEMENTS: i64 = 2;
const HOT_SPOT_PER_QUARTER: i64 = 6;
const QUARTER: f64 = std::f64::consts::FRAC_PI_2;
const RULE_HELD_WALLS: &str = "PLAN-fea-45";
const HELD_WALLS_WAY_BACK: &str =
    "a run asking for 2 elements through the thin walls gets the finer size there";

/// `round(x, n)` of a float: the correctly rounded decimal, halves to even, read back.
fn round_to(x: f64, n: usize) -> f64 {
    if x.is_finite() {
        format!("{x:.n$}").parse().unwrap_or(x)
    } else {
        x
    }
}

/// `key in d` for a mapping's str key.
fn has(d: &[(Value, Value)], key: &str) -> bool {
    d.iter().any(|(k, _)| k.as_str() == Some(key))
}

/// `d[key] = v` (a key already there keeps its place).
fn set(d: &mut Vec<(Value, Value)>, key: &str, v: Value) {
    match d.iter_mut().find(|(k, _)| k.as_str() == Some(key)) {
        Some(slot) => slot.1 = v,
        None => d.push((json!(key), v)),
    }
}

fn get(d: &[(Value, Value)], key: &str) -> Value {
    d.iter()
        .find(|(k, _)| k.as_str() == Some(key))
        .map_or(Value::Null, |(_, v)| v.clone())
}

/// `dict(v)` of a mapping.
fn items(v: &Value) -> R<Vec<(Value, Value)>> {
    items_of(v).map_or_else(|| turn_rs::port::dicts::py_dict(&Some(v.clone())), Ok)
}

/// `_zone_size`: the zone's planned size in mm, None when it has none (or one `float` cannot read).
fn zone_size(z: &Value) -> R<Option<f64>> {
    if !truthy(&at(z, "size_m")?) {
        return Ok(None);
    }
    Ok(caught(subscript(z, "size_m").and_then(|v| number(&v)))?.map(|x| x * 1e3))
}

/// What `except (TypeError, ValueError)` catches: None for those, the error for any other.
fn caught<T>(got: R<T>) -> R<Option<T>> {
    match got {
        Err(e) if e.starts_with("TypeError: ") || e.starts_with("ValueError: ") => Ok(None),
        got => got.map(Some),
    }
}

/// `float(z.get(key) or default)`.
fn number_or(z: &Value, key: &str, default: i64) -> R<f64> {
    let n = at(z, key)?;
    if truthy(&n) {
        number(&n)
    } else {
        Ok(default as f64)
    }
}

/// `[str(f) for f in z.get("faces") or ()][:n]`.
fn faces_of(z: &Value, n: usize) -> R<Value> {
    let mut faces = Vec::new();
    for f in list_or(&at(z, "faces")?)? {
        faces.push(json!(py_str(&f)?));
    }
    faces.truncate(n);
    Ok(Value::Array(faces))
}

/// `_zone_row`: one plan zone in the chat's words.
fn zone_row(z: &Value) -> R<Vec<(Value, Value)>> {
    let kind = str_or_empty(&at(z, "kind")?)?;
    let mut row = vec![
        (json!("kind"), json!(kind)),
        (json!("faces"), faces_of(z, 6)?),
    ];
    // `if size:` - a float is truthy unless zero
    let size = zone_size(z)?.filter(|x| *x != 0.0);
    if let Some(s) = size {
        set(&mut row, "planned_size_mm", float_value(round_to(s, 4)));
    }
    if truthy(&at(z, "thickness_m")?) {
        let t = number(&subscript(z, "thickness_m")?)? * 1e3;
        set(&mut row, "wall_mm", float_value(round_to(t, 4)));
        if let Some(s) = size {
            set(
                &mut row,
                "planned_through_wall",
                float_value(round_to(t / s, 2)),
            );
            let n = number_or(z, "wall_elements", WALL_ELEMENTS)?;
            set(&mut row, "needed", float_value(n));
        }
    }
    if truthy(&at(z, "radius_m")?) {
        let r = number(&subscript(z, "radius_m")?)? * 1e3;
        set(&mut row, "radius_mm", float_value(round_to(r, 4)));
        if let Some(s) = size {
            set(
                &mut row,
                "planned_per_quarter_turn",
                float_value(round_to(QUARTER * r / s, 2)),
            );
            let n = number_or(z, "per_quarter", HOT_SPOT_PER_QUARTER)?;
            set(&mut row, "needed_per_quarter", float_value(n));
        }
    }
    let at_m = at(z, "at_m")?;
    let listed = match (marker(&at_m), &at_m) {
        (Some(("$tuple", Value::Array(a))), _) | (None, Value::Array(a)) => Some(a.clone()),
        _ => None,
    };
    if let Some(a) = listed.filter(|a| a.len() == 3) {
        let mut mm = Vec::new();
        for v in &a {
            mm.push(float_value(round_to(number(v)? * 1e3, 2)));
        }
        set(&mut row, "at_mm", Value::Array(mm));
    }
    if truthy(&at(z, "rule")?) {
        set(&mut row, "rule", json!(py_str(&subscript(z, "rule")?)?));
    }
    if truthy(&at(z, "why")?) {
        let why: String = py_str(&subscript(z, "why")?)?.chars().take(200).collect();
        set(&mut row, "why", json!(why));
    }
    Ok(row)
}

/// fea_plan `_f`: a finite positive float, else None (an int past a float's range raises).
fn pos(v: &Value) -> R<Option<f64>> {
    Ok(caught(number(v))?.filter(|x| x.is_finite() && *x > 0.0))
}

/// `min(xs, key=...)` as Python takes it: the first, then each later one whose key compares less.
fn min_by_key(xs: &[Value], key: impl Fn(&Value) -> R<f64>) -> R<Value> {
    let mut best = xs[0].clone();
    let mut low = key(&best)?;
    for x in &xs[1..] {
        let k = key(x)?;
        if k < low {
            (best, low) = (x.clone(), k);
        }
    }
    Ok(best)
}

/// fea_plan `held_walls`: the walls a size the user typed holds coarser than the rule's count through them.
fn held_walls(zones: &[Value]) -> R<Option<Vec<(Value, Value)>>> {
    let mut walls = Vec::new();
    for z in zones {
        if !is_mapping(z) || at(z, "crossed")? != "PLAN-fea-3" {
            continue;
        }
        let kind = at(z, "kind")?;
        if !(kind == "wall" || kind == "wall_spot" || kind == "taper") || !truthy(&at(z, "user")?) {
            continue;
        }
        if truthy(&at(z, "count_wins")?) || pos(&at(z, "thickness_m")?)?.is_none() {
            continue;
        }
        if pos(&at(z, "size_m")?)?.is_some() {
            walls.push(z.clone());
        }
    }
    if walls.is_empty() {
        return Ok(None);
    }
    let w = min_by_key(&walls, |z| {
        Ok(number(&subscript(z, "thickness_m")?)? / number(&subscript(z, "size_m")?)?)
    })?;
    let (t, h) = (
        number(&subscript(&w, "thickness_m")?)?,
        number(&subscript(&w, "size_m")?)?,
    );
    let rule = pos(&at(&w, "rule_size_m")?)?;
    let mut out = vec![
        (json!("walls"), json!(walls.len())),
        (json!("thickness_mm"), float_value(round_to(t * 1e3, 4))),
        (json!("size_mm"), float_value(round_to(h * 1e3, 4))),
    ];
    if let Some(r) = rule {
        out.push((json!("rules_size_mm"), float_value(round_to(r * 1e3, 4))));
    }
    out.push((json!("through"), float_value(round_to(t / h, 2))));
    out.push((json!("faces"), faces_of(&w, 4)?));
    out.push((json!("rule"), json!(RULE_HELD_WALLS)));
    Ok(Some(out))
}

/// `v[0]` of a held wall's faces.
fn first(v: &Value) -> R<Value> {
    if let Some(items) = items_of(v) {
        let found = items
            .into_iter()
            .find(|(k, _)| turn_rs::port::equal(k, &json!(0)));
        return found
            .map(|(_, x)| x)
            .ok_or_else(|| "KeyError: 0".to_owned());
    }
    match iterate(v) {
        Some(a) if py_type(v) != "set" => a
            .into_iter()
            .next()
            .ok_or_else(|| format!("IndexError: {} index out of range", py_type(v))),
        _ => Err(format!(
            "TypeError: '{}' object is not subscriptable",
            py_type(v)
        )),
    }
}

/// fea_plan `held_walls_words`: the held walls in one plain sentence.
fn held_walls_words(h: &Value) -> R<String> {
    if !truthy(h) {
        return Ok(String::new());
    }
    let place = if truthy(&at(h, "faces")?) {
        format!(" at {}", py_str(&first(&subscript(h, "faces")?)?)?)
    } else {
        String::new()
    };
    let walls = at(h, "walls")?;
    let n = if truthy(&walls) {
        py_int(&walls)?
    } else {
        BigInt::from(1)
    };
    let more = if n > BigInt::from(1) {
        format!(" ({n} walls get fewer than {WALL_ELEMENTS})")
    } else {
        String::new()
    };
    let g = measured_setup_rs::port::g;
    Ok(format!(
        "{} mm held on the thin walls as you asked: about {} elements through the {} mm wall{place}{more}, so \
         bending stress there is less accurate; {HELD_WALLS_WAY_BACK}.",
        g(number(&subscript(h, "size_mm")?)?, 3),
        g(number(&subscript(h, "through")?)?, 2),
        g(number(&subscript(h, "thickness_mm")?)?, 3),
    ))
}

/// The body of `planned_thinnest_wall`'s `try`.
fn thinnest(plan: &Value, held: &Value) -> R<Value> {
    let plan = or_empty(plan);
    let mut zones = Vec::new();
    for z in list_or(&at(&plan, "zones")?)? {
        if is_mapping(&z) {
            let kind = str_or_empty(&at(&z, "kind")?)?;
            if matches!(kind.as_str(), "wall" | "wall_spot" | "taper")
                && truthy(&at(&z, "thickness_m")?)
            {
                zones.push(z);
            }
        }
    }
    if zones.is_empty() {
        return Ok(json!({}));
    }
    let z = min_by_key(&zones, |q| number(&subscript(q, "thickness_m")?))?;
    let row = zone_row(&z)?;
    let faces = get(&row, "faces");
    let faces: Vec<String> = faces
        .as_array()
        .map(|a| {
            a.iter()
                .filter_map(|f| f.as_str().map(str::to_owned))
                .collect()
        })
        .unwrap_or_default();
    let what = match py_str(&at(&z, "kind")?)?.as_str() {
        "wall_spot" => "a thin spot on ",
        "taper" => "a band of ",
        _ => "the wall under ",
    };
    let joined = faces
        .iter()
        .take(2)
        .cloned()
        .collect::<Vec<_>>()
        .join(" and ");
    let mut out = vec![
        (json!("mm"), get(&row, "wall_mm")),
        (
            json!("where"),
            json!(format!(
                "{what}{}",
                if joined.is_empty() {
                    "the part"
                } else {
                    &joined
                }
            )),
        ),
    ];
    if let Some(f) = faces.first() {
        out.push((json!("face"), json!(f)));
    }
    for k in ["at_mm", "planned_size_mm", "planned_through_wall", "needed"] {
        if has(&row, k) {
            out.push((json!(k), get(&row, k)));
        }
    }
    out.push((json!("what_this_is"), json!(PLAN_WALL_NOTE)));
    let mut mine = held_walls(std::slice::from_ref(&z))?;
    if let Some(m) = mine.as_mut() {
        let all = held_walls(&zones)?;
        let walls = get(all.as_ref().unwrap_or(m), "walls");
        set(m, "walls", int(&py_int(&walls)?));
    }
    if mine.is_none()
        && is_mapping(held)
        && truthy(&at(held, "size_mm")?)
        && !truthy(&at(&plan, "with_your_notes")?)
    {
        let size = number(&subscript(held, "size_mm")?)?;
        let planned = get(&row, "planned_size_mm");
        if truthy(&planned)
            && number(&planned)? < size * (1.0 - 1e-6)
            && truthy(&get(&row, "wall_mm"))
        {
            let t = number(&get(&row, "wall_mm"))?;
            if size == 0.0 {
                return Err("ZeroDivisionError: float division by zero".into());
            }
            let mut m = items(held)?;
            set(&mut m, "thickness_mm", float_value(t));
            set(&mut m, "size_mm", float_value(size));
            set(&mut m, "through", float_value(round_to(t / size, 2)));
            set(&mut m, "rules_size_mm", planned);
            if !faces.is_empty() {
                set(
                    &mut m,
                    "faces",
                    json!(faces.iter().take(4).collect::<Vec<_>>()),
                );
            }
            mine = Some(m);
        }
    }
    if let Some(m) = mine.filter(|m| !m.is_empty()) {
        let mv = dict_value(m.clone());
        set(
            &mut out,
            "planned_size_mm",
            float_value(round_to(number(&subscript(&mv, "size_mm")?)?, 4)),
        );
        set(
            &mut out,
            "planned_through_wall",
            float_value(round_to(number(&subscript(&mv, "through")?)?, 2)),
        );
        set(&mut out, "held_by_your_size", json!(true));
        set(&mut out, "needed", float_value(WALL_ELEMENTS as f64));
        if truthy(&at(&mv, "rules_size_mm")?) {
            set(
                &mut out,
                "rules_size_mm",
                float_value(round_to(number(&subscript(&mv, "rules_size_mm")?)?, 4)),
            );
        }
        set(&mut out, "warning", json!(held_walls_words(&mv)?));
        set(
            &mut out,
            "what_this_is",
            json!(format!("{PLAN_WALL_NOTE}. {PLAN_WALL_HELD_NOTE}")),
        );
    }
    Ok(dict_value(out))
}

/// Port of `planned_thinnest_wall`: the plan's thinnest wall; {} when the plan holds none (or where the Python's
/// `except Exception` answers {}).
pub fn planned_thinnest_wall(plan: Option<Value>, held: Option<Value>) -> Result<Value, String> {
    go(|| {
        let got = (|| {
            thinnest(
                &unlone(plan.unwrap_or_default())?,
                &unlone(held.unwrap_or_default())?,
            )
        })();
        Ok(got.unwrap_or_else(|_| json!({})))
    })
}

/// Port of `wall_while_pending`: the thinnest wall while the plan with the notes is worked out.
pub fn wall_while_pending(wall: Option<Value>) -> Result<Value, String> {
    go(|| {
        let wall = unlone(wall.unwrap_or_default())?;
        let Some(pairs) = items_of(&wall) else {
            return Ok(json!({}));
        };
        if !WALL_PLAN_KEYS.split(' ').any(|k| has(&pairs, k)) {
            return Ok(dict_value(pairs));
        }
        let mut out: Vec<(Value, Value)> = pairs
            .into_iter()
            .filter(|(k, _)| {
                !k.as_str().is_some_and(|k| {
                    WALL_PLAN_KEYS.split(' ').any(|w| w == k) || k == "what_this_is"
                })
            })
            .collect();
        set(&mut out, "planned", json!(PLAN_PENDING));
        Ok(dict_value(out))
    })
}

/// Port of `notes_plan_of`: the plan kept with the notes, marked, when it is kept for the latest costed reading.
pub fn notes_plan_of(got: Value, reading: Value) -> Result<Value, String> {
    go(|| {
        let (got, reading) = (unlone(got)?, unlone(reading)?);
        let none = || Ok(json!({}));
        let Some(pairs) = items_of(&got).filter(|_| py_type(&got) == "dict") else {
            return none();
        };
        if !truthy(&at(&got, "zones")?)
            || at(&reading, "status")? != "done"
            || !truthy(&at(&reading, "cost")?)
        {
            return none();
        }
        let when = |v: &Value| -> R<f64> {
            let x = at(v, "at")?;
            if truthy(&x) { number(&x) } else { Ok(0.0) }
        };
        if when(&got)? < when(&reading)? {
            return none();
        }
        let mut out = pairs;
        set(&mut out, "with_your_notes", json!(true));
        Ok(dict_value(out))
    })
}

/// Port of `full_plan_of`: the check's full plan among its kept plans; {} when none is kept.
pub fn full_plan_of(got: Option<Value>) -> Result<Value, String> {
    go(|| {
        let got = unlone(got.unwrap_or_default())?;
        if !truthy(&got) {
            return Ok(json!({}));
        }
        let plan = or_empty(&at(&got, PLAN_FULL)?);
        Ok(items_of(&plan).map_or_else(|| json!({}), dict_value))
    })
}

/// Port of `reading_state`: where the latest reading of the notes stands; "" for one done with no cost pending.
pub fn reading_state(stored: Value) -> Result<Value, String> {
    go(|| {
        let stored = unlone(stored)?;
        let status = str_or_empty(&at(&stored, "status")?)?;
        Ok(json!(if status == "reading" {
            NOTES_PENDING
        } else if status != "done" {
            NOTES_UNREAD
        } else if truthy(&at(&stored, "cost")?) {
            NOTES_CURRENT
        } else if truthy(&at(&stored, "cost_pending")?) {
            NOTES_PENDING
        } else {
            ""
        }))
    })
}

/// Port of `held_of`: the walls the latest costed reading's plan holds under 2 through; None with none.
pub fn held_of(reading: Value) -> Result<Value, String> {
    go(|| {
        let reading = unlone(reading)?;
        let cost = or_empty(&at(&reading, "cost")?);
        let after = or_empty(&at(&cost, "after")?);
        let plan = or_empty(&at(&after, "plan")?);
        let got = at(&plan, "thin_walls_held")?;
        Ok(match items_of(&got) {
            Some(pairs) if truthy(&at(&got, "size_mm")?) => dict_value(pairs),
            _ => Value::Null,
        })
    })
}
