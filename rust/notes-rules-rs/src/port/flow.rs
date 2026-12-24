//! `_flow_fields` (NOTE-10): a cell count, the boundary layers, sizes in a named place and the flow's numbers.

use serde_json::{Value, json};

use super::check::{Ctx, int_of, length_mm, line_of, rows_of, seq, sv};
use super::rules::{
    R, by_turn, count_said, count_words, counts, f, g, in_quote, layer_words, local_words, num,
    relative_only, replaced, repr, short,
};
use super::text::{first, words};
use crate::rx;

rx!(no_layers_rx, r"\b(no|without|zero)\b", true);

/// `str(e.get("unit") or "none").strip().lower()`.
fn unit_of(e: &Value) -> R<String> {
    let v = super::rules::get(e, "unit");
    let t = if super::rules::truthy(v) {
        super::rules::py_str(v)?
    } else {
        "none".into()
    };
    Ok(super::text::strip(&t).to_lowercase())
}

/// One count kept: (value, quote, its rank, its note).
type Count = (f64, String, i64, i64);

fn put<T>(all: &mut Vec<(String, T)>, key: &str, v: T) {
    match all.iter_mut().find(|(k, _)| k == key) {
        Some(slot) => slot.1 = v,
        None => all.push((key.to_owned(), v)),
    }
}

fn got<'a, T>(all: &'a [(String, T)], key: &str) -> Option<&'a T> {
    all.iter().find(|(k, _)| k == key).map(|(_, v)| v)
}

fn drop_key<T>(all: &mut Vec<(String, T)>, key: &str) {
    all.retain(|(k, _)| k != key);
}

fn set(cx: &mut Ctx<'_>, part: &str, key: &str, v: Value) {
    if let Some(m) = cx.out.get_mut(part).and_then(Value::as_object_mut) {
        m.insert(key.into(), v);
    }
}

pub fn fields(cx: &mut Ctx<'_>, raw: &Value, cells: bool) -> R<()> {
    counted(cx, raw, cells)?;
    layers(cx, raw)?;
    local(cx, raw, cells)?;
    physics(cx, raw)
}

fn counted(cx: &mut Ctx<'_>, raw: &Value, cells: bool) -> R<()> {
    let mut all: Vec<(String, Count)> = Vec::new();
    let mut swapped: Vec<(String, (String, String))> = Vec::new();
    for e in &cx.order(rows_of(raw, "counts")?)? {
        let Some((quote, _)) = cx.quoted(e)? else {
            continue;
        };
        let (what, value, tag) = (
            sv(e, "what")?,
            f(super::rules::get(e, "value"))?,
            format!("\"{}\"", short(&quote)),
        );
        let note = int_of(super::rules::get(e, "_note")).unwrap_or(0);
        let turn = by_turn(value, &quote, &cx.before_of(note)?);
        let known = matches!(what.as_str(), "target" | "ceiling" | "floor");
        if let Some(n) = turn.filter(|_| known) {
            put(&mut all, &what, (n.round_ties_even(), quote, seq(e), note));
            continue;
        }
        if !known {
            cx.dropped.push(format!(
                "{tag}: not a cell count this step reads: not applied"
            ));
            continue;
        }
        let Some(value) = value.filter(|v| in_quote(*v, &counts(&quote))) else {
            cx.dropped.push(format!(
                "{tag}: the count {} is not in those words: not applied",
                repr(super::rules::get(e, "value"))?
            ));
            continue;
        };
        if in_quote(value, &replaced(&quote)) {
            if !swapped.iter().any(|(k, _)| *k == what) {
                swapped.push((what, (count_said(value), quote)));
            }
        } else if !(1_000.0..=1e11).contains(&value) {
            cx.dropped.push(format!(
                "{tag}: {} cells is not a mesh size anyone means: not applied",
                count_said(value)
            ));
        } else {
            put(
                &mut all,
                &what,
                (value.round_ties_even(), quote, seq(e), note),
            );
        }
    }
    let kept: Vec<String> = all.iter().map(|(k, _)| k.clone()).collect();
    for (field, (said, quote)) in &swapped {
        if !kept.contains(field) {
            cx.dropped.push(format!(
                concat!(
                    "\"{}\": {said} is the value your words replace, and nothing else was read ",
                    "from them: not applied"
                ),
                short(quote),
                said = said
            ));
        }
    }
    // of two count fields that disagree, written in different notes, the later; None for one note saying both
    let later_of = |all: &[(String, Count)], a: &str, b: &str| -> Option<String> {
        let (x, y) = (got(all, a)?, got(all, b)?);
        if x.1 == y.1 || x.3 == y.3 {
            return None;
        }
        Some(if x.2 > y.2 { a } else { b }.to_owned())
    };
    let value = |all: &[(String, Count)], k: &str| got(all, k).map(|c| c.0);
    let (mut lo, mut hi, mid) = (
        value(&all, "floor"),
        value(&all, "ceiling"),
        value(&all, "target"),
    );
    if let (Some(l), Some(h)) = (lo, hi)
        && l >= h
    {
        match later_of(&all, "floor", "ceiling") {
            None => {
                cx.dropped.push(format!(
                    "at least {} and at most {} cells cannot both hold: neither is applied",
                    count_said(l),
                    count_said(h)
                ));
                drop_key(&mut all, "floor");
                drop_key(&mut all, "ceiling");
            }
            Some(keep) => {
                let gone = if keep == "floor" { "ceiling" } else { "floor" };
                drop_key(&mut all, gone);
            }
        }
        (lo, hi) = (value(&all, "floor"), value(&all, "ceiling"));
    }
    let off_high = matches!((mid, hi), (Some(m), Some(h)) if m > h);
    let off_low = matches!((mid, lo), (Some(m), Some(l)) if m < l);
    for (bound, off) in [("ceiling", off_high), ("floor", off_low)] {
        if !off || got(&all, "target").is_none() || got(&all, bound).is_none() {
            continue;
        }
        let which = later_of(&all, "target", bound);
        if which.as_deref() == Some(bound) || which.is_none() {
            if which.is_none() {
                cx.dropped.push(format!(
                    concat!(
                        "about {} cells is outside the range the notes give: the ",
                        "range is applied"
                    ),
                    count_said(mid.unwrap_or(0.0))
                ));
            }
            drop_key(&mut all, "target");
        } else {
            drop_key(&mut all, bound);
        }
    }
    for what in ["target", "ceiling", "floor"] {
        if let Some((n, quote, ..)) = got(&all, what).cloned() {
            set(cx, "cells", what, num(n));
            cx.row(
                &format!("cells:{what}"),
                &quote,
                &count_words(what, n, cells),
            );
        }
    }
    Ok(())
}

/// A layer kept: (value, millimetres, unit, quote).
type Layer = (f64, Option<f64>, String, String);

fn layers(cx: &mut Ctx<'_>, raw: &Value) -> R<()> {
    let mut lay: Vec<(String, Layer)> = Vec::new();
    let mut swapped: Vec<(String, (String, String))> = Vec::new();
    for e in &cx.order(rows_of(raw, "layers")?)? {
        let Some((quote, nums)) = cx.quoted(e)? else {
            continue;
        };
        let (what, value, tag) = (
            sv(e, "what")?,
            f(super::rules::get(e, "value"))?,
            format!("\"{}\"", short(&quote)),
        );
        let mut unit = unit_of(e)?;
        if !matches!(
            what.as_str(),
            "count" | "first_height" | "total_thickness" | "growth" | "y_plus"
        ) {
            cx.dropped.push(format!(
                "{tag}: not a boundary-layer setting this step reads: not applied"
            ));
            continue;
        }
        let (value, as_pct) = if what == "growth" {
            super::check::percent_growth(value, &quote, &nums)
        } else {
            (value, false)
        };
        let fine = |v: f64| {
            v >= 0.0
                && (as_pct
                    || in_quote(v, &nums)
                    || (what == "count" && v == 0.0 && no_layers_rx().found(&quote)))
        };
        let Some(value) = value.filter(|v| fine(*v)) else {
            cx.dropped.push(format!(
                "{tag}: the number {} is not in those words: not applied",
                repr(super::rules::get(e, "value"))?
            ));
            continue;
        };
        if value != 0.0 && in_quote(value, &replaced(&quote)) {
            if !swapped.iter().any(|(k, _)| *k == what) {
                swapped.push((what, (g(value), quote)));
            }
            continue;
        }
        let mut mm = None;
        if what == "count" {
            if value != value.trunc() || value > 60.0 {
                cx.dropped.push(format!(
                    "{tag}: {} is not a layer count anyone means: not applied",
                    g(value)
                ));
                continue;
            }
        } else if what == "first_height" || what == "total_thickness" {
            let (m, u) = length_mm(value, &unit, &quote, &cx.stated);
            (mm, unit) = (Some(m), u);
            if !(1e-4..=1e5).contains(&m) || value <= 0.0 {
                cx.dropped.push(format!(
                    "{tag}: {} mm is not a layer thickness anyone means: not applied",
                    g(m)
                ));
                continue;
            }
        } else if what == "growth" {
            if !(1.0 < value && value <= 3.0) {
                cx.dropped.push(format!(
                    "{tag}: a layer growth of {} is not between {} and {}: not applied",
                    g(value),
                    g(1.0),
                    g(3.0)
                ));
                continue;
            }
        } else if !(0.01..=1000.0).contains(&value) {
            cx.dropped.push(format!(
                "{tag}: a y+ target of {} is not one anyone aims at: not applied",
                g(value)
            ));
            continue;
        }
        put(&mut lay, &what, (value, mm, unit, quote));
    }
    let kept: Vec<String> = lay.iter().map(|(k, _)| k.clone()).collect();
    for (field, (said, quote)) in &swapped {
        if !kept.contains(field) {
            cx.dropped.push(format!(
                concat!(
                    "\"{}\": {said} is the value your words replace, and nothing else was read ",
                    "from them: not applied"
                ),
                short(quote),
                said = said
            ));
        }
    }
    if got(&lay, "count").is_some_and(|c| c.0.trunc() == 0.0) && lay.len() > 1 {
        cx.dropped.push(
            "the notes ask for no boundary layers and also set them: no layers is kept, the rest is not applied".into(),
        );
        lay.retain(|(k, _)| k == "count");
    }
    let first_mm = got(&lay, "first_height").and_then(|l| l.1);
    let total_mm = got(&lay, "total_thickness").and_then(|l| l.1);
    if let (Some(a), Some(b)) = (first_mm, total_mm)
        && a >= b
    {
        cx.dropped.push(format!(
            concat!(
                "the first layer ({} mm) is not thinner than the whole stack ({} mm): ",
                "the stack's thickness is not applied"
            ),
            g(a),
            g(b)
        ));
        drop_key(&mut lay, "total_thickness");
    }
    for (what, key) in [
        ("count", "count"),
        ("first_height", "first_mm"),
        ("total_thickness", "total_mm"),
        ("growth", "growth"),
        ("y_plus", "y_plus"),
    ] {
        let Some((value, mm, unit, quote)) = got(&lay, what).cloned() else {
            continue;
        };
        let v = if what == "count" {
            json!(value.trunc() as i64)
        } else {
            num(mm.unwrap_or(value))
        };
        set(cx, "layers", key, v);
        let mut said = layer_words(what, value, mm, &unit);
        if (what == "first_height" || what == "total_thickness") && unit == "none" {
            said += " (no unit was written: read as millimetres)";
        }
        cx.row(&format!("layers:{what}"), &quote, &said);
    }
    Ok(())
}

fn local(cx: &mut Ctx<'_>, raw: &Value, cells: bool) -> R<()> {
    for e in &rows_of(raw, "local")? {
        let Some((quote, nums)) = cx.quoted(e)? else {
            continue;
        };
        let place = first(&words(&sv(e, "where")?).join(" "), 120).to_owned();
        let (mut what, value, tag) = (
            sv(e, "what")?,
            f(super::rules::get(e, "value"))?,
            format!("\"{}\"", short(&quote)),
        );
        let mut unit = unit_of(e)?;
        if place.is_empty() || !matches!(what.as_str(), "size" | "finer" | "coarser") {
            cx.dropped
                .push(format!("{tag}: no place named for it: not applied"));
            continue;
        }
        let mut mm = None;
        if let Some(v) = value.filter(|v| what == "size" && relative_only(*v, &quote)) {
            what = if v < 1.0 { "finer" } else { "coarser" }.into();
        }
        if what == "size" {
            let Some(v) = value.filter(|v| *v > 0.0 && in_quote(*v, &nums)) else {
                cx.dropped.push(format!(
                    "{tag}: the number {} is not in those words: not applied",
                    repr(super::rules::get(e, "value"))?
                ));
                continue;
            };
            let (m, u) = length_mm(v, &unit, &quote, &cx.stated);
            (mm, unit) = (Some(m), u);
            if !(1e-4..=1e5).contains(&m) {
                cx.dropped.push(format!(
                    "{tag}: {} mm is not a cell size anyone means: not applied",
                    g(m)
                ));
                continue;
            }
        }
        let mut said = local_words(&place, &what, mm, &unit, value.unwrap_or(0.0), cells);
        if what == "size" && unit == "none" {
            said += " (no unit was written: read as millimetres)";
        }
        let rid = cx.row("local", &quote, &said);
        let entry = json!({"id": rid, "where": place, "what": what, "mm": mm.map_or(Value::Null, num), "quote": quote});
        if let Some(l) = cx.out.get_mut("local").and_then(Value::as_array_mut) {
            l.push(entry);
        }
    }
    Ok(())
}

fn physics(cx: &mut Ctx<'_>, raw: &Value) -> R<()> {
    let speed = |u: &str| -> Option<f64> {
        Some(match u {
            "m/s" => 1.0,
            "km/h" => 1.0 / 3.6,
            "mph" => 0.44704,
            "kn" => 0.514444,
            "ft/s" => 0.3048,
            _ => return None,
        })
    };
    for e in &rows_of(raw, "physics")? {
        let quote = line_of(e, "quote", 400)?;
        let (what, value) = (sv(e, "what")?, f(super::rules::get(e, "value"))?);
        let unit = unit_of(e)?;
        if quote.is_empty() {
            continue;
        }
        let Some((q, nums)) = cx.quoted(e)? else {
            continue;
        };
        let ph = |cx: &Ctx<'_>, k: &str| super::rules::get(&cx.out["physics"], k).clone();
        if what == "air" || what == "water" {
            if !super::rules::truthy(&ph(cx, "fluid")) {
                set(cx, "physics", "fluid", json!(what));
            }
            continue;
        }
        let mut seen = nums.clone();
        if what == "reynolds" {
            seen.extend(counts(&q));
        }
        let Some(value) = value.filter(|v| *v > 0.0 && in_quote(*v, &seen)) else {
            continue;
        };
        if what == "velocity" && speed(&unit).is_some() && ph(cx, "velocity_ms").is_null() {
            set(
                cx,
                "physics",
                "velocity_ms",
                num(value * speed(&unit).unwrap_or(1.0)),
            );
        } else if what == "length" && ph(cx, "length_m").is_null() {
            let m = length_mm(value, &unit, &q, &cx.stated).0 / 1000.0;
            set(cx, "physics", "length_m", num(m));
        } else if what == "kinematic_viscosity"
            && (unit == "m2/s" || unit == "none")
            && 1e-8 < value
            && value < 1e-2
            && ph(cx, "nu_m2s").is_null()
        {
            set(cx, "physics", "nu_m2s", num(value));
        } else if what == "reynolds" && ph(cx, "reynolds").is_null() && value >= 1.0 {
            set(cx, "physics", "reynolds", num(value));
        }
    }
    Ok(())
}
