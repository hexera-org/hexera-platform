//! The Rust port of `src/meshpipeline/application/plan_look.py`: one lookup at the plan step (look_up_mesh before a
//! run) - what the plan for the next run puts at the faces picked (`planned_at`) or at a place asked for
//! (`planned_look_at`), its basis, and the one line a face's size is said in (`line`, `why_words`).
//!
//! `_zone_row` / `_zone_size` are `application/mesh_plan_reads.py`'s, ported here as rust/mesh-plan-reads-rs ports them
//! (that crate keeps its own private; it exports neither). Python's values are turn-rs's and fea-check-rs's `py`
//! helpers; `str.lower` is display-names-rs `lower`, `str.casefold` patch-names-rs `casefold`, `:.6g`
//! measured-setup-rs `g`.

#![forbid(unsafe_code)]

use std::cmp::Ordering;

use fea_check_rs::port::py::{float_value, list_or, subscript, text};
use num_bigint::BigInt;
use serde_json::{Map, Value, json};
use turn_rs::port::dicts::{dict_value, items_of, marker, py_dict};
use turn_rs::port::{at, is_mapping, number, py_int, py_str, str_or_empty};
use vocabulary_rs::port::truthy;

type R<T> = Result<T, String>;
type Dict = Map<String, Value>;

/// picks looked up at most per turn, and places listed in an overview
const MAX_PICKS: usize = 12;
const OVERVIEW_N: i64 = 3;
/// engines/fea_plan: WALL_ELEMENTS, HOT_SPOT_PER_QUARTER, QUARTER.
const WALL_ELEMENTS: i64 = 2;
const HOT_SPOT_PER_QUARTER: i64 = 6;
const QUARTER: f64 = std::f64::consts::FRAC_PI_2;

const PLANNED_NOTE: &str = "the run has not made the mesh yet: these are the PLANNED sizes for the picked faces - say them as planned, never as built. planned_size_mm is THE size at that face - say this one size, with its reason in a few words (set_by); other_zones_here only counts the coarser zones that also reach the face and do not set its size - name them only when the user asks what else sizes it; plan_made says whether the plan holds the user's notes; a requirement of theirs on that face (your_requirements_here) is what the run will use there when its status is applied";
const WITH_NOTES: &str = "this plan is the one the run would make with the user's notes as they stand (their sizes applied: every size held to the size they typed for the whole part, a curve or a hole finer only where it must be to build valid)";
const BEFORE_NOTES: &str = "this plan is the check's own sizing, made BEFORE the user's notes were costed: a size they typed for the whole part is not in these numbers yet - the run holds every size to it (a curve or a hole finer only where it must be to build valid); say the planned sizes as the check's, and that their size will hold them";
const NO_NOTES: &str =
    "this plan is the part check's own: the user has typed nothing that changes its sizes";
const PLANNED_LOOK_NOTE: &str = "the run has not made the mesh yet: these are the PLANNED numbers at that place, from the check's plan for the next run - say them as planned, never as built. planned_size_mm: the element size planned there; planned_through_wall: the wall's thickness over that size (the plan's rule asks at least `needed`); planned_per_quarter_turn: a round place's radius over that size, a quarter of the way round";
const NO_PLAN: &str = "no plan is held for this part yet (the part check has not sized it): there are no planned numbers to look up - say so";

// ------------------------------------------------------------------------------------------------ Python's values

/// `round(x, n)` of a float: the correctly rounded decimal, halves to even, read back.
fn round_to(x: f64, n: usize) -> f64 {
    if x.is_finite() {
        format!("{x:.n$}").parse().unwrap_or(x)
    } else {
        x
    }
}

/// `round(x, n)` as the answer carries it.
fn rounded(x: f64, n: usize) -> Value {
    float_value(round_to(x, n))
}

/// What `except (TypeError, ValueError)` catches: None for those, the error for any other.
fn caught<T>(got: R<T>) -> R<Option<T>> {
    match got {
        Err(e) if e.starts_with("TypeError: ") || e.starts_with("ValueError: ") => Ok(None),
        got => got.map(Some),
    }
}

/// A float's truthiness (`if x:`): None and zero are false, NaN is true.
fn some(x: Option<f64>) -> Option<f64> {
    x.filter(|x| *x != 0.0)
}

/// `row.get(key) or 0.0` of a row made here, and whether it is missing (`row.get(key) is None`).
fn key_of(row: &Dict, key: &str) -> (bool, f64) {
    let v = row.get(key).cloned().unwrap_or_default();
    (
        v.is_null(),
        if truthy(&v) {
            number(&v).unwrap_or(0.0)
        } else {
            0.0
        },
    )
}

/// Python's `<` order of floats for a sort key: NaN neither below nor above anything.
fn cmp_f(a: f64, b: f64) -> Ordering {
    a.partial_cmp(&b).unwrap_or(Ordering::Equal)
}

/// `for x in v or ()`, with Python's error for what does not iterate.
fn listed(v: Option<Value>) -> R<Vec<Value>> {
    turn_rs::port::items(&v.unwrap_or_default())
}

/// `isinstance(v, (list, tuple))`: its items.
fn sequence(v: &Value) -> Option<Vec<Value>> {
    match (marker(v), v) {
        (Some(("$tuple", Value::Array(a))), _) | (None, Value::Array(a)) => Some(a.clone()),
        _ => None,
    }
}

/// `v[i]` for `_in_typed`'s reads: None where Python raises what it catches (TypeError, KeyError, IndexError).
fn index(v: &Value, i: usize) -> Option<Value> {
    match (sequence(v), v) {
        (Some(items), _) => items.get(i).cloned(),
        (None, Value::String(s)) => s.chars().nth(i).map(|c| json!(c.to_string())),
        _ => None,
    }
}

/// `float(z[key]) * 1e3 if z.get(key) else None`.
fn mm_at(z: &Value, key: &str) -> R<Option<f64>> {
    if truthy(&at(z, key)?) {
        Ok(Some(number(&subscript(z, key)?)? * 1e3))
    } else {
        Ok(None)
    }
}

/// `str(z[key])` when `z.get(key)` (the "why" cut to 200 characters), set on `row`.
fn rule_why(z: &Value, row: &mut Dict) -> R<()> {
    for (key, most) in [("rule", usize::MAX), ("why", 200)] {
        if truthy(&at(z, key)?) {
            let said: String = py_str(&subscript(z, key)?)?.chars().take(most).collect();
            row.insert(key.into(), json!(said));
        }
    }
    Ok(())
}

// ------------------------------------------------------------------------------------------------ one plan zone

/// `_zone_size`: the zone's planned size in mm, None when it has none (or one `float` cannot read).
fn zone_size(z: &Value) -> R<Option<f64>> {
    if !truthy(&at(z, "size_m")?) {
        return Ok(None);
    }
    Ok(caught(subscript(z, "size_m").and_then(|v| number(&v)))?.map(|x| x * 1e3))
}

/// `float(z.get(key) or default)`.
fn number_or(z: &Value, key: &str, default: i64) -> R<Value> {
    let n = at(z, key)?;
    Ok(float_value(if truthy(&n) {
        number(&n)?
    } else {
        default as f64
    }))
}

/// `_zone_row`: one plan zone in the chat's words.
fn zone_row(z: &Value) -> R<Dict> {
    let mut row = Dict::new();
    row.insert("kind".into(), json!(str_or_empty(&at(z, "kind")?)?));
    let faces: Vec<Value> = list_or(&at(z, "faces")?)?
        .iter()
        .map(|f| py_str(f).map(Value::String))
        .collect::<R<_>>()?;
    row.insert(
        "faces".into(),
        Value::Array(faces.into_iter().take(6).collect()),
    );
    let size = some(zone_size(z)?);
    if let Some(s) = size {
        row.insert("planned_size_mm".into(), rounded(s, 4));
    }
    if let Some(t) = mm_at(z, "thickness_m")? {
        row.insert("wall_mm".into(), rounded(t, 4));
        if let Some(s) = size {
            row.insert("planned_through_wall".into(), rounded(t / s, 2));
            row.insert(
                "needed".into(),
                number_or(z, "wall_elements", WALL_ELEMENTS)?,
            );
        }
    }
    if let Some(r) = mm_at(z, "radius_m")? {
        row.insert("radius_mm".into(), rounded(r, 4));
        if let Some(s) = size {
            row.insert(
                "planned_per_quarter_turn".into(),
                rounded(QUARTER * r / s, 2),
            );
            row.insert(
                "needed_per_quarter".into(),
                number_or(z, "per_quarter", HOT_SPOT_PER_QUARTER)?,
            );
        }
    }
    if let Some(a) = sequence(&at(z, "at_m")?).filter(|a| a.len() == 3) {
        let mm = a
            .iter()
            .map(|v| Ok(rounded(number(v)? * 1e3, 2)))
            .collect::<R<Vec<_>>>()?;
        row.insert("at_mm".into(), Value::Array(mm));
    }
    rule_why(z, &mut row)?;
    Ok(row)
}

// ------------------------------------------------------------------------------------------------ the picks

/// Port of `pick_ids`: the ids of the picks a message carries, in order, once each (at most MAX_PICKS).
pub fn pick_ids(picks: Option<Value>) -> Result<Vec<String>, String> {
    let mut out: Vec<String> = Vec::new();
    for p in listed(picks)? {
        let pid = str_or_empty(&if is_mapping(&p) { at(&p, "id")? } else { p })?;
        if !pid.is_empty() && !out.contains(&pid) {
            out.push(pid);
        }
    }
    out.truncate(MAX_PICKS);
    Ok(out)
}

/// `_label(picks)`: each pick's label by its id (a later pick of the same id takes the place's label).
fn labels_of(picks: &[Value]) -> R<Vec<(String, String)>> {
    let mut out: Vec<(String, String)> = Vec::new();
    for p in picks {
        if !is_mapping(p) || !truthy(&at(p, "id")?) || !truthy(&at(p, "label")?) {
            continue;
        }
        let (id, label) = (py_str(&at(p, "id")?)?, str_or_empty(&at(p, "label")?)?);
        match out.iter_mut().find(|(k, _)| *k == id) {
            Some(slot) => slot.1 = label,
            None => out.push((id, label)),
        }
    }
    Ok(out)
}

fn label<'a>(labels: &'a [(String, String)], pid: &str) -> Option<&'a str> {
    labels
        .iter()
        .find(|(k, _)| k == pid)
        .map(|(_, v)| v.as_str())
}

/// Port of `picked_named`: the picks as [{"face", "label"?}].
pub fn picked_named(picks: Option<Value>) -> Result<Vec<Value>, String> {
    let all = listed(picks)?;
    let labels = labels_of(&all)?;
    let mut out = Vec::new();
    for pid in pick_ids(Some(Value::Array(all)))? {
        let mut row = Dict::new();
        row.insert("face".into(), json!(pid));
        if let Some(l) = label(&labels, &pid).filter(|l| !l.is_empty()) {
            row.insert("label".into(), json!(l));
        }
        out.push(Value::Object(row));
    }
    Ok(out)
}

/// `_plan_basis(plan)`: with the notes (and their whole-part size), or before them.
fn plan_basis(plan: &Value, out: &mut Dict) -> R<()> {
    if truthy(&at(plan, "no_notes")?) {
        out.insert("plan_made".into(), json!(NO_NOTES));
    } else if truthy(&at(plan, "with_your_notes")?) {
        let whole = at(plan, "whole_mm")?;
        out.insert("plan_made".into(), json!(WITH_NOTES));
        if sequence(&whole).is_some() && truthy(&whole) {
            out.insert("your_whole_part_size_mm".into(), whole);
        }
    } else {
        out.insert("plan_made".into(), json!(BEFORE_NOTES));
    }
    Ok(())
}

/// The zones of a plan (`[z for z in plan.get("zones") or () if isinstance(z, Mapping)]`).
fn zones_of(plan: &Value) -> R<Vec<Value>> {
    Ok(list_or(&at(plan, "zones")?)?
        .into_iter()
        .filter(is_mapping)
        .collect())
}

/// Whether one of the zone's faces is one of `ids` or a face under one (`Part_1` reaches `Part_1_Face_3`).
fn reaches(z: &Value, ids: &[String]) -> R<bool> {
    for f in list_or(&at(z, "faces")?)? {
        let f = py_str(&f)?;
        if ids.contains(&f) || ids.iter().any(|i| f.starts_with(&format!("{i}_"))) {
            return Ok(true);
        }
    }
    Ok(false)
}

/// The zones reaching the face `pid`, finest first (`planned_at`'s `here`): `pid` among its faces, or a face under it.
fn here_of(zones: &[Value], pid: &str) -> R<Vec<Value>> {
    let mut keyed = Vec::new();
    for z in zones {
        let faces = list_or(&at(z, "faces")?)?
            .iter()
            .map(py_str)
            .collect::<R<Vec<_>>>()?;
        if faces.iter().any(|f| f == pid) || faces.iter().any(|f| f.starts_with(&format!("{pid}_")))
        {
            keyed.push((some(zone_size(z)?).unwrap_or(f64::INFINITY), z.clone()));
        }
    }
    keyed.sort_by(|a, b| cmp_f(a.0, b.0));
    Ok(keyed.into_iter().map(|(_, z)| z).collect())
}

/// Port of `planned_at`: per picked face, what the plan for the next run puts there - ONE size and what sets it, the
/// other zones only with `all_zones`, and the card's rows naming that face. {} with no pick.
pub fn planned_at(
    plan: Option<Value>,
    picks: Option<Value>,
    rows: Option<Value>,
    all_zones: bool,
) -> Result<Value, String> {
    let picks = listed(picks)?;
    let ids = pick_ids(Some(Value::Array(picks.clone())))?;
    if ids.is_empty() {
        return Ok(json!({}));
    }
    let labels = labels_of(&picks)?;
    let plan = plan.filter(is_mapping).unwrap_or_else(|| json!({}));
    let base = mm_at(&plan, "base_size_m")?;
    let zones = zones_of(&plan)?;
    let req: Vec<Value> = listed(rows)?.into_iter().filter(is_mapping).collect();
    let mut out: Vec<(Value, Value)> = Vec::new();
    for pid in &ids {
        let here = here_of(&zones, pid)?;
        let sized = here.iter().map(zone_size).collect::<R<Vec<_>>>()?;
        let sized: Vec<f64> = sized.into_iter().filter_map(some).collect();
        let mut row = Dict::new();
        let labelled = label(&labels, pid);
        if let Some(l) = labelled {
            row.insert("label".into(), json!(l));
        }
        if let Some(first) = here.first() {
            let first = zone_row(first)?;
            let keys = [
                "kind",
                "rule",
                "why",
                "wall_mm",
                "planned_through_wall",
                "radius_mm",
                "planned_per_quarter_turn",
            ];
            let set_by: Dict = keys
                .iter()
                .filter_map(|k| Some((k.to_string(), first.get(*k)?.clone())))
                .collect();
            row.insert("set_by".into(), Value::Object(set_by));
            if all_zones {
                let mut zs = Vec::new();
                for z in here.iter().take(6) {
                    let mut one = Dict::new();
                    one.insert("kind".into(), json!(str_or_empty(&at(z, "kind")?)?));
                    if let Some(s) = some(zone_size(z)?) {
                        one.insert("size_mm".into(), rounded(s, 4));
                    }
                    rule_why(z, &mut one)?;
                    zs.push(Value::Object(one));
                }
                row.insert("plan_zones".into(), Value::Array(zs));
            } else if here.len() > 1 {
                row.insert("other_zones_here".into(), json!(here.len() - 1));
            }
        }
        if let Some(&first) = sized.first() {
            // `min(sized)`: the first that nothing later is below
            let least = sized.iter().fold(first, |m, &s| if s < m { s } else { m });
            row.insert("planned_size_mm".into(), rounded(least, 4));
            let kind = py_str(&at(&here[0], "kind")?)?;
            let is = format!(
                "the size at this face: the finest zone reaching it ({kind}) - the mesher holds the finest size over a face; the coarser zones listed do not apply on it"
            );
            row.insert("planned_size_is".into(), json!(is));
        } else if let Some(b) = some(base) {
            row.insert("planned_size_mm".into(), rounded(b, 4));
            row.insert(
                "planned_from".into(),
                json!("the plan's overall size (no zone of the plan is on this face)"),
            );
        }
        let size = row.get("planned_size_mm").cloned().unwrap_or_default();
        if truthy(&size) {
            let zone = if sized.is_empty() {
                None
            } else {
                Some(here[0].clone())
            };
            row.insert(
                "size_and_why".into(),
                json!(line(number(&size)?, zone, plan.clone(), false)?),
            );
        }
        let mut mine = Vec::new();
        for r in &req {
            let target = at(r, "target")?;
            let target = if truthy(&target) { target } else { json!({}) };
            let there = list_or(&at(&target, "ids")?)?
                .iter()
                .map(py_str)
                .collect::<R<Vec<_>>>()?;
            if there.contains(pid) {
                mine.push(r);
            }
        }
        if !mine.is_empty() {
            let mut said = Vec::new();
            for r in mine.into_iter().take(4) {
                let mut one = Dict::new();
                for k in ["what", "status", "why"] {
                    if truthy(&at(r, k)?) {
                        one.insert(k.into(), subscript(r, k)?);
                    }
                }
                said.push(Value::Object(one));
            }
            row.insert("your_requirements_here".into(), Value::Array(said));
        }
        if row.len() > usize::from(labelled.is_some()) {
            out.push((json!(pid), Value::Object(row)));
        }
    }
    if out.is_empty() {
        return Ok(json!({}));
    }
    let mut got = Dict::new();
    got.insert("what_this_is".into(), json!(PLANNED_NOTE));
    got.insert("faces".into(), dict_value(out));
    plan_basis(&plan, &mut got)?;
    Ok(Value::Object(got))
}

// ------------------------------------------------------------------------------------------------ the size's line

/// Port of `length`: a length as the stage's token ("{mm:4.5}").
pub fn length(v_mm: f64) -> Result<String, String> {
    let ok = v_mm.is_finite() && v_mm > 0.0;
    Ok(format!(
        "{{mm:{}}}",
        if ok {
            measured_setup_rs::port::g(v_mm, 6)
        } else {
            "0".to_owned()
        }
    ))
}

/// `_typed(plan)`: the size the user typed for the whole part, held by the plan with their notes, or "".
fn typed(plan: &Value) -> R<String> {
    let whole = if truthy(&at(plan, "with_your_notes")?) {
        at(plan, "whole_mm")?
    } else {
        Value::Null
    };
    let Some(pair) = sequence(&whole).filter(|w| w.len() == 2) else {
        return Ok(String::new());
    };
    let (Some(lo), Some(hi)) = (caught(number(&pair[0]))?, caught(number(&pair[1]))?) else {
        return Ok(String::new());
    };
    // `max(hi, 1.0)`: hi itself when it is NaN
    let most = if hi.is_nan() { hi } else { hi.max(1.0) };
    Ok(if (hi - lo).abs() <= 1e-9 * most {
        length(lo)?
    } else {
        format!("{} to {}", length(lo)?, length(hi)?)
    })
}

/// `_mm(v)`: three significant figures, no trailing zeros.
fn mm(v: f64) -> String {
    if v <= 0.0 || !v.is_finite() {
        return "0".into();
    }
    let digits = (2 - v.log10().floor() as i64).max(0) as usize;
    let shown = format!("{:.*}", digits, round_to(v, digits));
    shown.trim_end_matches('0').trim_end_matches('.').to_owned()
}

/// Port of `plain_lengths`: the words with their length tokens said in mm (`\{mm:([-+0-9.eE]+)\}`).
pub fn plain_lengths(text: String) -> Result<String, String> {
    let chars: Vec<char> = text.chars().collect();
    let token = |c: char| c.is_ascii_digit() || matches!(c, '-' | '+' | '.' | 'e' | 'E');
    let (mut out, mut i) = (String::new(), 0);
    while i < chars.len() {
        if chars[i..].starts_with(&['{', 'm', 'm', ':']) {
            let j = (i + 4..chars.len())
                .find(|&j| !token(chars[j]))
                .unwrap_or(chars.len());
            if j > i + 4 && chars.get(j) == Some(&'}') {
                let digits: String = chars[i + 4..j].iter().collect();
                out.push_str(&format!("{} mm", mm(number(&json!(digits))?)));
                i = j + 1;
                continue;
            }
        }
        out.push(chars[i]);
        i += 1;
    }
    Ok(out)
}

/// `_moved_by_the_user(zone)`: a zone a size of the user's changed.
fn moved_by_the_user(zone: &Value) -> R<bool> {
    let read = |key: &str| -> R<Option<f64>> {
        let v = at(zone, key)?;
        if truthy(&v) {
            caught(number(&v))
        } else {
            Ok(Some(0.0))
        }
    };
    let (Some(size), Some(rule)) = (read("size_m")?, read("rule_size_m")?) else {
        return Ok(false);
    };
    let most = if size.is_nan() { size } else { size.max(rule) };
    Ok(truthy(&at(zone, "user")?) && rule > 0.0 && (rule - size).abs() > 1e-9 * most)
}

/// `_in_typed(zone, plan)`: the zone's size within the size typed for the whole part (the chain read left to right).
fn in_typed(zone: &Value, plan: &Value) -> R<bool> {
    let whole = at(plan, "whole_mm")?;
    let read = |v: Option<Value>| -> R<Option<f64>> { v.map_or(Ok(None), |v| caught(number(&v))) };
    let Some(lo) = read(index(&whole, 0))? else {
        return Ok(false);
    };
    let size = items_of(zone).and_then(|items| {
        items
            .into_iter()
            .find(|(k, _)| k.as_str() == Some("size_m"))
    });
    let Some(size) = read(size.map(|(_, v)| v))? else {
        return Ok(false);
    };
    let size = size * 1e3;
    if matches!(
        (lo - 1e-6).partial_cmp(&size),
        Some(Ordering::Greater) | None
    ) {
        return Ok(false);
    }
    Ok(read(index(&whole, 1))?.is_some_and(|hi| size <= hi + 1e-6))
}

/// Port of `why_words`: why a face has its size, in plain words.
pub fn why_words(zone: Option<Value>, plan: Value) -> Result<String, String> {
    let typed = typed(&plan)?;
    let whole = if typed.is_empty() {
        "the part's overall size"
    } else {
        "the size you typed for the whole part"
    };
    let Some(zone) = zone.filter(|z| !z.is_null()) else {
        return Ok(whole.into());
    };
    let kind = str_or_empty(&at(&zone, "kind")?)?;
    match kind.as_str() {
        "part" => return Ok(whole.into()),
        "area" | "mark_spot" => return Ok("the size you asked for here".into()),
        _ => {}
    }
    if !truthy(&at(&zone, "valid_held")?) && moved_by_the_user(&zone)? {
        let theirs = !typed.is_empty() && in_typed(&zone, &plan)?;
        return Ok(if theirs {
            "the size you typed for the whole part"
        } else {
            "the size you asked for here"
        }
        .into());
    }
    let r = some(mm_at(&zone, "radius_m")?);
    let t = some(mm_at(&zone, "thickness_m")?);
    // (kind, the length said, the words before and after it, the words with none)
    let sized = [
        ("hole", r.map(|r| 2.0 * r), "the ", " hole", "a hole"),
        ("fillet", r, "the ", " fillet", "a fillet"),
        ("round", r, "the ", " round", "a round"),
        ("relief", r, "the ", " relief", "a relief"),
        ("wall", t, "the ", " wall", "a thin wall"),
        ("wall_spot", t, "a ", " thin spot", "a thin spot"),
        ("taper", t, "a wall tapering to ", "", "a tapering wall"),
    ];
    let fixed = [
        ("notch", "a notch"),
        ("corner", "a sharp corner"),
        ("edge", "a sharp edge"),
        ("junction", "where parts meet"),
        ("section", "a thin section"),
    ];
    let place = match sized.iter().find(|s| s.0 == kind) {
        Some((_, Some(v), before, after, _)) => format!("{before}{}{after}", length(*v)?),
        Some((_, None, _, _, none)) => (*none).to_owned(),
        None => fixed
            .iter()
            .find(|f| f.0 == kind)
            .map_or(String::new(), |f| f.1.to_owned()),
    };
    if truthy(&at(&zone, "valid_held")?) {
        let needs = if place.is_empty() {
            "needed here to mesh validly".into()
        } else {
            format!("{place} needs it to mesh validly")
        };
        return Ok(if typed.is_empty() {
            needs
        } else {
            format!("finer than your {typed}: {needs}")
        });
    }
    Ok(if place.is_empty() {
        "a finer zone here".into()
    } else {
        format!("set by {place}")
    })
}

/// Port of `line`: a face's size and why ("1.18 mm - set by the 4.5 mm hole"); with `tokens` the lengths stay tokens.
pub fn line(
    size_mm: f64,
    zone: Option<Value>,
    plan: Value,
    tokens: bool,
) -> Result<String, String> {
    let said = format!("{} - {}", length(size_mm)?, why_words(zone, plan)?);
    if tokens {
        Ok(said)
    } else {
        plain_lengths(said)
    }
}

// ------------------------------------------------------------------------------------------------ one lookup

/// `dict(where or {})`.
fn where_of(w: Option<Value>) -> R<Value> {
    Ok(dict_value(py_dict(&w)?))
}

/// `[float(v) for v in list(w["point_mm"])[:3]]`.
fn point_of(point: &Value) -> R<Vec<f64>> {
    ground_plane_rs::port::iterate(point)?
        .iter()
        .take(3)
        .map(number)
        .collect()
}

/// Port of `look_point`: the point `planned_look` places by the part's face map, or None.
pub fn look_point(r#where: Option<Value>) -> Result<Option<Vec<f64>>, String> {
    let read = || -> R<Option<Vec<f64>>> {
        let point = at(&where_of(r#where)?, "point_mm")?;
        if truthy(&point) {
            point_of(&point).map(Some)
        } else {
            Ok(None)
        }
    };
    Ok(read().unwrap_or(None))
}

/// `_kind_word(kind)`: the plan's own word for a kind of place.
fn kind_word(kind: &str) -> R<String> {
    let k = display_names_rs::port::lower(&text(&json!(kind))?).replace(' ', "_");
    let k = k.trim_end_matches('s');
    let named = [
        ("thin_wall", "wall"),
        ("thin_spot", "wall_spot"),
        ("spot", "wall_spot"),
        ("band", "taper"),
        ("hole_wall", "hole"),
        ("flange", "part"),
        ("thinnest_wall", "wall"),
    ];
    Ok(named
        .iter()
        .find(|n| n.0 == k)
        .map_or(k, |n| n.1)
        .to_owned())
}

/// `max(1, min(int(v or OVERVIEW_N), 12))`.
fn how_many(v: &Value) -> R<usize> {
    let n = if truthy(v) {
        py_int(v)?
    } else {
        BigInt::from(OVERVIEW_N)
    };
    Ok(usize::try_from(n.clamp(BigInt::from(1), BigInt::from(12))).unwrap_or(1))
}

/// The zone rows of `zones` that `keep` takes, in order.
fn rows_where(zones: &[Value], keep: impl Fn(&Value) -> R<bool>) -> R<Vec<Dict>> {
    let mut out = Vec::new();
    for z in zones {
        if keep(z)? {
            out.push(zone_row(z)?);
        }
    }
    Ok(out)
}

/// The first `n` rows, as the answer carries them.
fn first(rows: Vec<Dict>, n: usize) -> Value {
    Value::Array(rows.into_iter().take(n).map(Value::Object).collect())
}

/// The face names a lookup asks for: its faces, and its body by id or by the name the user sees.
fn asked_ids(w: &Value, names: &Value) -> R<Vec<String>> {
    let mut ids = Vec::new();
    for f in list_or(&at(w, "faces")?)? {
        let t = text(&json!(py_str(&f)?))?;
        if !t.is_empty() {
            ids.push(t.replace(' ', "_"));
        }
    }
    let body = text(&at(w, "body")?)?;
    if body.is_empty() {
        return Ok(ids);
    }
    let names = if truthy(names) {
        names.clone()
    } else {
        json!({})
    };
    let kind = ground_plane_rs::port::type_name(&names);
    let pairs = items_of(&names)
        .ok_or_else(|| format!("AttributeError: '{kind}' object has no attribute 'items'"))?;
    // `{str(v).casefold(): k for k, v in names.items()}`: a later name folding the same takes the key
    let mut by_name: Vec<(String, Value)> = Vec::new();
    for (k, v) in pairs {
        let key = patch_names_rs::port::casefold(&py_str(&v)?);
        match by_name.iter_mut().find(|(n, _)| *n == key) {
            Some(slot) => slot.1 = k,
            None => by_name.push((key, k)),
        }
    }
    let folded = patch_names_rs::port::casefold(&body);
    ids.push(match by_name.into_iter().find(|(n, _)| *n == folded) {
        Some((_, k)) => py_str(&k)?,
        None => body.replace(' ', "_"),
    });
    Ok(ids)
}

/// `planned_look` past its `try`.
fn look(plan: &Value, w: &Value, rows: &Value, names: &Value, hit: Option<String>) -> R<Value> {
    if !is_mapping(plan) || !truthy(plan) {
        return Ok(json!({ "not_held": NO_PLAN }));
    }
    let n = how_many(&at(w, "n")?)?;
    let zones = zones_of(plan)?;
    let base = mm_at(plan, "base_size_m")?;
    let mut out = Dict::new();
    out.insert("what_this_is".into(), json!(PLANNED_LOOK_NOTE));
    plan_basis(plan, &mut out)?;
    if let Some(b) = some(base) {
        out.insert("planned_base_size_mm".into(), rounded(b, 4));
    }
    let mut ids = asked_ids(w, names)?;
    let point = at(w, "point_mm")?;
    if truthy(&point) {
        point_of(&point)?;
        let place = match hit.filter(|h| !h.is_empty()) {
            Some(h) => {
                ids.push(h.clone());
                json!({ "face": h })
            }
            None => json!({"not_held": "no face of the part is at that point"}),
        };
        out.insert("at_point".into(), place);
    }
    let all_zones = truthy(&at(w, "all_zones")?);
    if !ids.is_empty() {
        let picks: Vec<Value> = ids.iter().map(|i| json!({ "id": i })).collect();
        let got = planned_at(
            Some(plan.clone()),
            Some(Value::Array(picks)),
            Some(rows.clone()),
            all_zones,
        )?;
        let shown: Vec<&str> = ids.iter().take(6).map(String::as_str).collect();
        let none = json!({"not_held": format!("the plan names none of these faces or bodies: {}", shown.join(", "))});
        out.insert(
            "at_faces".into(),
            if truthy(&got) {
                at(&got, "faces")?
            } else {
                none
            },
        );
        let mut mine = Vec::new();
        for z in &zones {
            if reaches(z, &ids)? {
                mine.push(z.clone());
            }
        }
        let counted = rows_where(&mine, |z| {
            Ok((truthy(&at(z, "thickness_m")?) || truthy(&at(z, "radius_m")?)) && all_zones)
        })?;
        if !counted.is_empty() {
            out.insert("counts_there".into(), first(counted, n));
        }
    }
    let asked = at(w, "kind")?;
    if truthy(&asked) {
        let asked = py_str(&subscript(w, "kind")?)?;
        let kind = kind_word(&asked)?;
        let mut mine = rows_where(&zones, |z| Ok(str_or_empty(&at(z, "kind")?)? == kind))?;
        if kind == "wall" {
            mine.extend(rows_where(&zones, |z| {
                Ok(matches!(
                    str_or_empty(&at(z, "kind")?)?.as_str(),
                    "wall_spot" | "taper"
                ))
            })?);
        }
        let by = if matches!(kind.as_str(), "wall" | "wall_spot" | "taper") {
            ["wall_mm", "planned_through_wall"]
        } else {
            ["planned_per_quarter_turn", "planned_size_mm"]
        };
        mine.sort_by(|a, b| {
            let ((an, a1), (bn, b1)) = (key_of(a, by[0]), key_of(b, by[0]));
            an.cmp(&bn)
                .then(cmp_f(a1, b1))
                .then(cmp_f(key_of(a, by[1]).1, key_of(b, by[1]).1))
        });
        let said = if mine.is_empty() {
            json!({"not_held": format!("the plan made no {asked} of place on this part")})
        } else {
            let how_many = mine.len();
            json!({"kind": kind, "places": first(mine, n), "how_many": how_many})
        };
        out.insert("by_kind".into(), said);
    }
    if ids.is_empty() && !truthy(&at(w, "kind")?) && !truthy(&point) {
        let mut walls = rows_where(&zones, |z| Ok(truthy(&at(z, "thickness_m")?)))?;
        walls.sort_by(|a, b| {
            cmp_f(key_of(a, "wall_mm").1, key_of(b, "wall_mm").1).then(cmp_f(
                key_of(a, "planned_through_wall").1,
                key_of(b, "planned_through_wall").1,
            ))
        });
        let mut rounds = rows_where(&zones, |z| Ok(truthy(&at(z, "radius_m")?)))?;
        rounds.sort_by(|a, b| {
            cmp_f(
                key_of(a, "planned_per_quarter_turn").1,
                key_of(b, "planned_per_quarter_turn").1,
            )
        });
        let mut sizes = zones.iter().map(zone_size).collect::<R<Vec<_>>>()?;
        sizes.retain(|s| some(*s).is_some());
        let mut sizes: Vec<f64> = sizes.into_iter().flatten().collect();
        sizes.sort_by(|a, b| cmp_f(*a, *b));
        let mut overview = Dict::new();
        if !walls.is_empty() {
            overview.insert("thinnest_walls".into(), first(walls, n));
        }
        if !rounds.is_empty() {
            overview.insert("tightest_round_places".into(), first(rounds, n));
        }
        if let Some(s) = sizes.first() {
            overview.insert("finest_planned_size_mm".into(), rounded(*s, 4));
        }
        out.insert("overview".into(), Value::Object(overview));
    }
    Ok(Value::Object(out))
}

/// Port of `planned_look_at`: `planned_look` with the face at its point already read (`hit`); a lookup that fails is
/// said, never a guess.
pub fn planned_look_at(
    plan: Option<Value>,
    r#where: Option<Value>,
    rows: Option<Value>,
    names: Option<Value>,
    hit: Option<String>,
) -> Result<Value, String> {
    let got = where_of(r#where).and_then(|w| {
        look(
            &plan.unwrap_or_default(),
            &w,
            &rows.unwrap_or_default(),
            &names.unwrap_or_default(),
            hit,
        )
    });
    Ok(got.unwrap_or_else(|e| {
        let class = e.split_once(": ").map_or(e.as_str(), |(c, _)| c);
        json!({ "not_held": format!("the lookup failed ({class})") })
    }))
}
