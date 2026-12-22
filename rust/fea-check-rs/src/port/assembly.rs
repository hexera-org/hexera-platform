//! An assembly as the FEA stage shows it: its parts, where they meet, each pair's joint by rule (cad/fea_pairs) and
//! the words for them.

use num_bigint::BigInt;
use serde_json::{Map, Value, json};
use turn_rs::port::dicts::hashable;
use turn_rs::port::{at, equal, is_mapping, items, number};
use vocabulary_rs::port::truthy;

use super::py::{R, float0, get, list, list_or, max_f, shown};

const TYPES: [(&str, &str, &str); 3] = [
    (
        "bonded",
        "Bonded",
        "welded or glued: tied, or one mesh where they meet",
    ),
    (
        "contact",
        "Contact",
        "a contact pair: they can slide or separate",
    ),
    (
        "off",
        "Off",
        "not joined: the mesh leaves them unconnected there",
    ),
];
const SAME_SIZE: f64 = 1e-3;
const GAP_QUESTION: &str = "Join parts across small gaps (welds and threads the CAD does not draw)";
const OVERLAP_NOTE: &str = "Where parts pass into each other, a bonded mesh makes them one piece of material there, and \
                            the smaller part keeps its full shape (the larger gives way); with contact, the solver \
                            starts with them overlapping.";

/// `{"Bonded"...}[t]`.
fn label_of(t: &str) -> &'static str {
    TYPES.iter().find(|x| x.0 == t).map_or("", |x| x.1)
}

/// fea_pairs.part_no: the number of a "Part_<digits>" id, 0 for any other.
fn part_no(pid: &str) -> R<BigInt> {
    // `re.match(r"^Part_(\d+)$", pid)`: `\d` any script's decimal digit, `$` also before a final newline
    let digits = pid
        .strip_prefix("Part_")
        .map(|d| d.strip_suffix('\n').unwrap_or(d))
        .unwrap_or_default();
    let ascii: Option<String> = digits
        .chars()
        .map(|c| ground_plane_rs::port::digit(c).map(|d| char::from(b'0' + d)))
        .collect();
    let n = ascii.as_ref().map_or(0, String::len);
    if n > 4300 {
        let use_ = "use sys.set_int_max_str_digits() to increase the limit";
        return Err(format!(
            "ValueError: Exceeds the limit (4300 digits) for integer string conversion: value has {n} digits; {use_}"
        ));
    }
    Ok(ascii
        .filter(|d| !d.is_empty())
        .and_then(|d| d.parse().ok())
        .unwrap_or_default())
}

/// `sorted(parts, key=part_no)`.
fn by_number(parts: &[String]) -> R<Vec<String>> {
    let keys = parts.iter().map(|p| part_no(p)).collect::<R<Vec<_>>>()?;
    let mut order: Vec<usize> = (0..parts.len()).collect();
    order.sort_by(|a, b| keys[*a].cmp(&keys[*b]));
    Ok(order.into_iter().map(|k| parts[k].clone()).collect())
}

/// fea_pairs._mm: a gap in plain words.
fn mm(v: &Value) -> R<String> {
    match number(v) {
        Ok(g) => Ok(gap_text(g)),
        Err(e) if e.starts_with("OverflowError") => Err(e),
        Err(_) => Ok("a small gap".into()),
    }
}

/// `f"{g:.2g} mm" if g < 1 else f"{g:.3g} mm"`.
fn gap_text(g: f64) -> String {
    let p = if g < 1.0 { 2 } else { 3 };
    format!("{} mm", measured_setup_rs::port::g(g, p))
}

/// fea_pairs.default_type: (the pair's type by rule, why).
fn default_type(
    kind: &str,
    connection: &str,
    gap_joins: bool,
    gap_mm: &Value,
) -> R<(String, String)> {
    let conn = if connection == "contact" {
        "contact"
    } else {
        "bonded"
    };
    let said = label_of(conn);
    if kind == "gap" {
        let across = mm(gap_mm)?;
        if !gap_joins {
            return Ok((
                "off".into(),
                format!(
                    "they face each other across {across}, and joining across small gaps is switched off"
                ),
            ));
        }
        let why = format!(
            "they face each other across {across}, inside the small-gap limit: {said}, the answer for the whole assembly"
        );
        return Ok((conn.into(), why));
    }
    let how = if kind == "overlap" {
        "they pass into each other"
    } else {
        "they touch"
    };
    Ok((
        conn.into(),
        format!("{how}: {said}, the answer for the whole assembly"),
    ))
}

/// fea_pairs.default_keep: (the part that keeps the shared piece, why) - the smaller body by volume.
fn default_keep(parts: &[String], volume_of: &[(String, f64)]) -> R<(String, String)> {
    let sorted = by_number(parts)?;
    let (a, b) = (&sorted[0], &sorted[1]);
    let vol = |k: &String| {
        volume_of
            .iter()
            .rev()
            .find(|(p, _)| p == k)
            .map_or(0.0, |(_, v)| *v)
    };
    let (va, vb) = (vol(a), vol(b));
    if (va - vb).abs() <= SAME_SIZE * max_f(&[va, vb, 1e-300]) {
        let why = format!(
            "{a} and {b} are the same size (drawn twice?): the shared piece stays with {a}, the lower-numbered"
        );
        return Ok((a.clone(), why));
    }
    let (small, big) = if va < vb { (a, b) } else { (b, a) };
    let why = format!(
        "{small} is the smaller body: it keeps its full shape and {big} gives way there (SpaceClaim's interference rule)"
    );
    Ok((small.clone(), why))
}

/// fea_pairs.choose with the stage's defaults (bonded, small gaps joined, nothing set for one pair).
fn choose(interfaces: &[Value], volume_of: &[(String, f64)]) -> R<Vec<Value>> {
    let mut out = Vec::new();
    for itf in interfaces {
        let mut parts = Vec::new();
        for p in items(&at(itf, "parts")?)? {
            parts.push(shown(&p)?);
        }
        parts.truncate(2);
        if parts.len() != 2 {
            continue;
        }
        let sorted = by_number(&parts)?;
        let kind = at(itf, "kind")?;
        let kind = if truthy(&kind) {
            shown(&kind)?
        } else {
            "touching".into()
        };
        let (default, why) = default_type(&kind, "bonded", true, &at(itf, "gap_mm")?)?;
        let mut row = json!({ "id": at(itf, "id")?, "key": sorted.join("|"), "parts": sorted, "kind": kind,
                              "type": default, "default": default, "source": "rule", "why": why });
        if kind == "overlap" {
            let (keep, kwhy) = default_keep(&parts, volume_of)?;
            let more = json!({ "keep": keep, "keep_default": keep, "keep_source": "rule", "keep_why": kwhy });
            extend(&mut row, more);
        }
        out.push(row);
    }
    Ok(out)
}

/// `row.update(more)`.
fn extend(row: &mut Value, more: Value) {
    if let (Some(m), Value::Object(add)) = (row.as_object_mut(), more) {
        m.extend(add);
    }
}

/// `_volumes`: each part's volume (else its share) by its id.
fn volumes(rec: &Value) -> R<Vec<(String, f64)>> {
    let mut out = Vec::new();
    for p in items(&at(rec, "parts")?)?.iter().filter(|p| is_mapping(p)) {
        let v = at(p, "volume_mm3")?;
        let id = shown(&at(p, "id")?)?;
        let v = if v.is_null() {
            float0(&at(p, "volume_share")?)?
        } else {
            number(&v)?
        };
        out.push((id, v));
    }
    Ok(out)
}

/// `pair_rows`.
pub fn pair_rows(rec: Option<Value>) -> R<Vec<Value>> {
    let rec = rec.filter(is_mapping).unwrap_or_else(|| json!({}));
    let itfs: Vec<Value> = items(&at(&rec, "interfaces")?)?
        .into_iter()
        .filter(is_mapping)
        .collect();
    let rule = choose(&itfs, &volumes(&rec)?)?;
    let mut out = Vec::new();
    for (i, c) in itfs.iter().zip(&rule) {
        let kind = c["kind"].as_str().unwrap_or_default();
        let (mut defaults, mut whys) = (Map::new(), Map::new());
        for conn in ["bonded", "contact"] {
            for on in [true, false] {
                let (t, why) = default_type(kind, conn, on, &at(i, "gap_mm")?)?;
                let key = format!("{conn}|{}", if on { "on" } else { "off" });
                defaults.insert(key.clone(), json!(t));
                whys.insert(key, json!(why));
            }
        }
        let mut row = json!({ "id": at(i, "id")?, "key": c["key"], "parts": c["parts"], "kind": c["kind"],
            "gap_mm": at(i, "gap_mm")?, "gap_max_mm": at(i, "gap_max_mm")?, "reach_mm": at(i, "reach_mm")?,
            "area_mm2": at(i, "area_mm2")?, "overlap_share": at(i, "overlap_share")?, "depth_mm": at(i, "depth_mm")?,
            "type": c["type"], "defaults": defaults, "why": whys });
        if truthy(&c["keep"]) {
            extend(
                &mut row,
                json!({ "keep": c["keep"], "keep_why": c["keep_why"] }),
            );
        }
        out.push(row);
    }
    Ok(out)
}

/// `gap_words` over any values: one small-gap joint in plain words.
pub fn gap_line(a: &Value, b: &Value, gap_mm: &Value, line: bool) -> R<String> {
    let said = mm(gap_mm)?;
    let (a, b) = (shown(a)?, shown(b)?);
    if line {
        let apart = if said == "0 mm" {
            String::new()
        } else {
            format!(", {said} apart")
        };
        return Ok(format!(
            "{a} meets {b} only along a line or an edge{apart} - joined there"
        ));
    }
    Ok(format!("{a} sits {said} from {b} - joined across the gap"))
}

/// `joint_counts`: each interface once - touching, across a small gap (along a line among them), passing into each
/// other.
pub fn counts(interfaces: &Value) -> R<[u64; 4]> {
    let mut out = [0; 4];
    for i in items(interfaces)?.iter().filter(|i| is_mapping(i)) {
        if truthy(&at(i, "line")?) {
            out[1] += 1;
            out[2] += 1;
            continue;
        }
        let kind = at(i, "kind")?;
        let slot = match kind.as_str() {
            Some("touching") => 0,
            Some("gap") => 1,
            Some("overlap") => 3,
            _ => continue,
        };
        out[slot] += 1;
    }
    Ok(out)
}

/// `joint_phrases`: the counts in the stage's words.
pub fn phrases(interfaces: &Value) -> R<Vec<String>> {
    let [touching, gap, line, overlap] = counts(interfaces)?;
    let mut words = Vec::new();
    if touching > 0 {
        let s = if touching == 1 { "" } else { "s" };
        words.push(format!("{touching} place{s} where parts touch"));
    }
    if gap > 0 {
        let along = if line > 0 {
            format!(" ({line} of them only along a line or an edge)")
        } else {
            String::new()
        };
        words.push(format!("{gap} across a small gap{along}"));
    }
    if overlap > 0 {
        words.push(format!("{overlap} where parts pass into each other"));
    }
    Ok(words)
}

/// `dict(o) for o in CONNECTION_OPTIONS`.
fn options() -> Value {
    json!([{ "key": "bonded", "label": "Bonded", "words": "welded or glued: the parts move as one where they touch" },
           { "key": "contact", "label": "Contact", "words": "they can slide or separate where they touch" }])
}

/// `label.get(pid, pid)` over the parts' labels, keyed as a dict keys them.
fn label(labels: &[(Value, Value)], pid: &Value) -> R<Value> {
    hashable(pid)?;
    Ok(labels
        .iter()
        .rev()
        .find(|(k, _)| equal(k, pid))
        .map_or_else(|| pid.clone(), |(_, v)| v.clone()))
}

/// `assembly_view`.
pub fn assembly_view(facts: Option<Value>, opus: bool) -> R<Option<Value>> {
    let facts = facts.unwrap_or_default();
    let n = super::bodies(&super::py::or_empty(&facts))?;
    let measured = get(&facts, super::surface::MEASURE)?;
    let rec = if is_mapping(&measured) {
        at(&measured, "assembly")?
    } else {
        Value::Null
    };
    let many = n.as_ref().is_some_and(|n| *n > BigInt::from(1));
    if !is_mapping(&rec) && !many {
        return Ok(None);
    }
    let rec = if is_mapping(&rec) { rec } else { json!({}) };
    let mut parts = Vec::new();
    for p in items(&at(&rec, "parts")?)? {
        let name = at(&p, "name")?;
        parts.push(json!({ "id": at(&p, "id")?, "name": if truthy(&name) { name } else { json!("") },
            "faces": at(&p, "faces")?, "centroid_mm": at(&p, "centroid_mm")?, "box_mm": at(&p, "box_mm")? }));
    }
    let sources = items(&at(&rec, "interfaces")?)?;
    let mut interfaces = Vec::new();
    for i in &sources {
        let faces = at(i, "faces")?;
        interfaces.push(json!({ "id": at(i, "id")?, "kind": at(i, "kind")?, "parts": list_or(&at(i, "parts")?)?,
            "at_mm": at(i, "at_mm")?, "area_mm2": at(i, "area_mm2")?, "overlap_share": at(i, "overlap_share")?,
            "faces": if truthy(&faces) { faces } else { json!({}) } }));
    }
    for (i, src) in interfaces.iter_mut().zip(&sources) {
        let line = at(src, "line")?;
        if at(src, "kind")? == "gap" || truthy(&line) {
            let more = json!({ "gap_mm": at(src, "gap_mm")?, "gap_max_mm": at(src, "gap_max_mm")?,
                               "gap_limit_mm": at(src, "gap_limit_mm")?, "line": truthy(&line) });
            extend(i, more);
        }
    }
    let over = interfaces.iter().filter(|i| i["kind"] == "overlap").count();
    let gaps: Vec<usize> = (0..interfaces.len())
        .filter(|&k| {
            interfaces[k]["kind"] == "gap"
                || truthy(interfaces[k].get("line").unwrap_or(&Value::Null))
        })
        .collect();
    let how_many = if parts.is_empty() {
        shown(&n.map_or(Value::Null, |n| turn_rs::port::int(&n)))?
    } else {
        parts.len().to_string()
    };
    let mut words = vec![format!("{how_many} parts")];
    words.extend(phrases(&json!(interfaces))?);
    if opus {
        let free = list_or(&at(&rec, "free_parts")?)?;
        return Ok(Some(
            json!({ "parts": parts, "interfaces": interfaces, "free_parts": free,
            "notes": list_or(&at(&rec, "notes")?)?, "summary": words.join(", "), "measured": truthy(&rec) }),
        ));
    }
    let mut labels = Vec::new();
    for p in &parts {
        hashable(&p["id"])?;
        let name = &p["name"];
        labels.push((
            p["id"].clone(),
            if truthy(name) {
                name.clone()
            } else {
                p["id"].clone()
            },
        ));
    }
    let raw_joins = at(&rec, "joins")?;
    let joins = if is_mapping(&raw_joins) {
        raw_joins
    } else {
        json!({})
    };
    for (i, src) in interfaces.iter_mut().zip(&sources) {
        let kind = at(src, "kind")?;
        if kind == "gap" && !at(src, "reach_mm")?.is_null() {
            extend(i, json!({ "reach_mm": at(src, "reach_mm")? }));
        }
        if kind == "overlap" && !at(src, "depth_mm")?.is_null() {
            extend(i, json!({ "depth_mm": at(src, "depth_mm")? }));
        }
    }
    let free = list_or(&at(&rec, "free_parts")?)?;
    let pairs = pair_rows(Some(rec.clone()))?;
    let pair_types: Vec<Value> = TYPES
        .iter()
        .map(|t| json!({ "key": t.0, "label": t.1, "words": t.2 }))
        .collect();
    let notes = list_or(&at(&rec, "notes")?)?;
    let mut gap_joins = Vec::new();
    for &k in &gaps {
        let i = &interfaces[k];
        let ends = list(&i["parts"])?;
        let end = |n: usize| {
            ends.get(n)
                .cloned()
                .ok_or_else(|| "IndexError: list index out of range".to_owned())
        };
        let a = label(&labels, &end(0)?)?;
        let b = label(&labels, &end(1)?)?;
        let gap = i.get("gap_mm").cloned().unwrap_or_default();
        let line = truthy(i.get("line").unwrap_or(&Value::Null));
        let words = gap_line(&a, &b, &gap, line)?;
        gap_joins
            .push(json!({ "id": i["id"], "parts": i["parts"], "gap_mm": gap, "words": words }));
    }
    let question = if gaps.is_empty() { "" } else { GAP_QUESTION };
    Ok(Some(
        json!({ "parts": parts, "interfaces": interfaces, "free_parts": free, "pairs": pairs,
        "pair_types": pair_types, "notes": notes, "summary": words.join(", "), "measured": truthy(&rec),
        "gap_joins": gap_joins, "gap_question": question, "gap_default": true,
        "join_notes": list_or(&get(&joins, "notes")?)?, "options": options(), "default": "bonded",
        "overlap_note": if over > 0 { OVERLAP_NOTE } else { "" } }),
    ))
}
