//! Port of `src/meshpipeline/application/run_block.py`: the block one delivered run is told to the chat as (`build`
//! through `block_of`: `measured_of`, `asks_of`, `reviewer_of`, `reviewed_by`, `revision_of`, `left_out_of`, kept within
//! `compact`'s budget) and the one-line summary kept of it (`summary_of`). The engine's name is run_facts
//! `of_final_result` (registry-rs `engine_label`); the reviewer's notes and concerns are final-result-rs's; the
//! spreads' counts are render/quality_spread `counts_for_chat`, ported here.

#![forbid(unsafe_code)]

use ground_plane_rs::port::type_name;
use num_bigint::BigInt;
use serde_json::{Map, Value, json};
use turn_rs::port::{at, general, int, py_int, py_str};
use vocabulary_rs::port::truthy;

type R<T> = Result<T, String>;

const LIST_MAX: usize = 8;
const TEXT_MAX: usize = 240;
const DEPTH_MAX: usize = 4;
const WORST_KEYS: [&str; 9] = [
    "label", "unit", "limit", "min", "max", "low", "n_over", "n_faces", "from",
];
const WORST_MAX: usize = 8;
const WORST_FACES: usize = 3;
const CHAT_BARS: usize = 8;
const FROM_MEASURED: &str = "measured on the delivered mesh";
const FROM_ASKS: &str = "what the user asked, and what the run measured for each";
const FROM_REVIEWER: &str = "Opus's own review of this mesh, with the automatic checks' concerns and the measured limits it missed";
const FROM_OLDER_REVIEWER: &str = "the automatic visual reviewer's verdict and notes on this mesh (an older route - \
                                   not Opus's review), with the automatic checks' concerns and the measured limits it \
                                   missed";
const FROM_NOT_REVIEWED: &str = "NOBODY REVIEWED THIS MESH (not_reviewed says why): only the automatic checks' \
                                 concerns and the measured limits it missed - never say it was reviewed";
const FROM_CHECKS: &str = "the automatic checks' concerns and the measured limits this mesh missed - no review of it is on record";
const FROM_REVISION: &str = "measured before and after, at the places the user marked: the median surface edge there, \
                             the same measure as measured_size_mm at a picked place - say ONE before and ONE after for \
                             a place, never a third size beside them (the plan's target, or the same mesh's size again)";
const FROM_TOLD: &str = "what the user was told when the run ended";
const FROM_LOG: &str = "a summary kept from each earlier run in this conversation";
const FROM_LEFT_OUT: &str = "the result record: the part check counted the faces in no solid beside the solids and \
                             their share of the model's surface area; the solid mesh was built from the solids only, so \
                             those faces are not in it - never say they were meshed, refined or kept";

// ------------------------------------------------------------------------------------------------ Python's values

/// `round(x, n)`: the decimal nearest the exact binary value, ties to even (Rust's fixed-point formatting).
fn round_to(x: f64, n: usize) -> f64 {
    if !x.is_finite() {
        return x;
    }
    format!("{x:.n$}").parse().unwrap_or(x)
}

/// `dict(v)`.
fn dict(v: &Value) -> R<Map<String, Value>> {
    reply_did_rs::port::own_dict(v)
}

/// `_map(v)`: `dict(v)` of a mapping, else {}.
fn map(v: &Value) -> Map<String, Value> {
    v.as_object().cloned().unwrap_or_default()
}

fn get<'a>(m: &'a Map<String, Value>, key: &str) -> &'a Value {
    m.get(key).unwrap_or(&Value::Null)
}

/// `_get(v, *path)`.
fn get_path(v: &Value, path: &[&str]) -> Value {
    let mut m = v.clone();
    for p in path {
        let Some(o) = m.as_object() else {
            return Value::Null;
        };
        m = get(o, p).clone();
    }
    m
}

/// `v not in (None, "", [], {})`.
fn held(v: &Value) -> bool {
    !(v.is_null() || v == "" || v == &json!([]) || v == &json!({}))
}

/// `v or <empty>` iterated as Python iterates it.
fn each(v: &Value) -> R<Vec<Value>> {
    if truthy(v) {
        turn_rs::port::dicts::iterate(v)
            .ok_or_else(|| format!("TypeError: '{}' object is not iterable", type_name(v)))
    } else {
        Ok(Vec::new())
    }
}

fn is_number(v: &Value) -> bool {
    matches!(v, Value::Number(_) | Value::Bool(_))
}

fn float(v: &Value) -> f64 {
    match v {
        Value::Bool(b) => f64::from(u8::from(*b)),
        Value::Number(n) => n.as_f64().unwrap_or(f64::NAN),
        _ => f64::NAN,
    }
}

/// `compact(value, depth)`; None is `_CUT`.
fn compact(value: &Value, depth: usize) -> Option<Value> {
    match value {
        Value::Null | Value::Bool(_) => Some(value.clone()),
        Value::Number(n) if n.is_f64() => Some(json!(round_to(float(value), 4))),
        Value::Number(_) => Some(value.clone()),
        Value::String(s) if s.chars().count() <= TEXT_MAX => Some(value.clone()),
        Value::String(s) => Some(json!(format!(
            "{}…",
            s.chars().take(TEXT_MAX - 1).collect::<String>()
        ))),
        _ if depth >= DEPTH_MAX => None,
        Value::Object(m) => {
            let mut out = Map::new();
            for (k, v) in m {
                if let Value::Array(a) = v
                    && a.len() > 64
                    && a.iter().take(64).all(is_number)
                {
                    continue;
                }
                if let Some(got) = compact(v, depth + 1).filter(|g| !empty(g)) {
                    out.insert(k.clone(), got);
                }
            }
            Some(Value::Object(out))
        }
        Value::Array(a) => {
            let mut items: Vec<Value> = a
                .iter()
                .take(LIST_MAX)
                .filter_map(|v| compact(v, depth + 1))
                .filter(|v| !empty(v) && !v.is_null())
                .collect();
            if a.len() > LIST_MAX {
                items.push(json!(format!("(and {} more)", a.len() - LIST_MAX)));
            }
            Some(Value::Array(items))
        }
    }
}

fn empty(v: &Value) -> bool {
    matches!(v, Value::String(s) if s.is_empty())
        || matches!(v, Value::Array(a) if a.is_empty())
        || matches!(v, Value::Object(m) if m.is_empty())
}

fn compacted(v: Value) -> Value {
    compact(&v, 0).unwrap_or(Value::Null)
}

// ------------------------------------------------------------------------------------------------ what was measured

/// render/quality_spread `counts_for_chat(fields)`.
fn counts_for_chat(fields: &Map<String, Value>) -> R<Value> {
    let mut out = Map::new();
    let ms = get(fields, "metrics");
    let ms = if truthy(ms) { ms.clone() } else { json!({}) };
    let Some(ms) = ms.as_object() else {
        return Err(format!(
            "AttributeError: '{}' object has no attribute 'items'",
            type_name(&ms)
        ));
    };
    for (key, m) in ms {
        let Some(s) = m.get("spread").and_then(Value::as_object) else {
            continue;
        };
        let noun = text_or(get(s, "noun"), "element")?;
        let (e, c) = (each(get(s, "edges"))?, each(get(s, "counts"))?);
        let step = 1.max(c.len().div_ceil(CHAT_BARS));
        let mut bars = Vec::new();
        for i in (0..c.len()).step_by(step) {
            let edge = |k: usize| {
                e.get(k)
                    .ok_or_else(|| "IndexError: list index out of range".to_owned())
            };
            let last = (i + step).min(e.len().wrapping_sub(1));
            let hi = if e.is_empty() {
                Err("IndexError: list index out of range".to_owned())
            } else {
                edge(last)
            };
            let lo = general(edge(i)?)?;
            let hi = general(hi?)?;
            bars.push(format!(
                "{lo} to {hi}: {}",
                sum(&c[i..(i + step).min(c.len())])?
            ));
        }
        let mut row = Map::new();
        row.insert("past_the_limit".into(), get(s, "past").clone());
        row.insert(
            "within_the_limit".into(),
            int(&(int_or_zero(get(s, "n"))? - int_or_zero(get(s, "past"))?)),
        );
        row.insert("of".into(), get(s, "n").clone());
        row.insert("counted".into(), json!(format!("{noun}s")));
        row.insert("limit".into(), m.get("limit").cloned().unwrap_or_default());
        if truthy(get(s, "measured_on")) {
            row.insert("measured_on".into(), get(s, "measured_on").clone());
        }
        row.insert("bars_best_to_worst".into(), json!(bars));
        out.insert(
            text_or(m.get("label").unwrap_or(&Value::Null), key)?,
            Value::Object(row),
        );
    }
    let asks = get(fields, "asks");
    let asks = if truthy(asks) {
        asks.clone()
    } else {
        json!({})
    };
    let Some(asks) = asks.as_object() else {
        return Err(format!(
            "AttributeError: '{}' object has no attribute 'values'",
            type_name(&asks)
        ));
    };
    for a in asks.values() {
        let Some(s) = a.get("spread").and_then(Value::as_object) else {
            continue;
        };
        let noun = text_or(get(s, "noun"), "element")?;
        let said = a
            .get("said")
            .filter(|v| truthy(v))
            .or_else(|| a.get("measure"))
            .unwrap_or(&Value::Null);
        let within = int_or_zero(get(s, "n"))? - int_or_zero(get(s, "past"))?;
        out.insert(
            format!("your limit: {}", py_str(said)?),
            json!({"past_your_limit": get(s, "past"), "within_your_limit": int(&within), "of": get(s, "n"),
                   "counted": format!("{noun}s"), "limit": a.get("limit")}),
        );
    }
    Ok(Value::Object(out))
}

/// `str(v or default)`.
fn text_or(v: &Value, default: &str) -> R<String> {
    if truthy(v) {
        py_str(v)
    } else {
        Ok(default.to_owned())
    }
}

/// `int(v or 0)`.
fn int_or_zero(v: &Value) -> R<BigInt> {
    if truthy(v) {
        py_int(v)
    } else {
        Ok(BigInt::from(0))
    }
}

/// `str(sum(items))`: CPython 3.12's sum, ints exactly, then floats with Neumaier's compensation.
fn sum(items: &[Value]) -> R<String> {
    let kind = |v: &Value| match v {
        Value::Number(n) if n.is_f64() => "float",
        _ => type_name(v),
    };
    let (mut whole, mut f, mut c, mut floats) = (BigInt::from(0), 0.0f64, 0.0f64, false);
    for v in items {
        let x = match (kind(v), floats) {
            ("int" | "bool", false) => {
                whole += py_int(v)?;
                continue;
            }
            ("int" | "bool", true) => float(v),
            ("float", _) => float(v),
            (other, _) => {
                let have = if floats { "float" } else { "int" };
                return Err(format!(
                    "TypeError: unsupported operand type(s) for +: '{have}' and '{other}'"
                ));
            }
        };
        if !floats {
            floats = true;
            f = turn_rs::port::as_float(&whole)?;
        }
        let t = f + x;
        c += if f.abs() >= x.abs() {
            (f - t) + x
        } else {
            (x - t) + f
        };
        f = t;
    }
    Ok(if floats {
        registry_rs::port::repr_float(if c != 0.0 && c.is_finite() { f + c } else { f })
    } else {
        whole.to_string()
    })
}

/// `worst_places(spots, units)`.
fn worst_places(spots: &Value, units: &Value) -> R<Vec<Value>> {
    let Value::Array(spots) = spots else {
        return Ok(Vec::new());
    };
    let to_mm = |u: &str| match u {
        "m" => Some(1000.0),
        "mm" => Some(1.0),
        "cm" => Some(10.0),
        "in" => Some(25.4),
        _ => None,
    };
    let k = if truthy(units) {
        to_mm(&display_names_rs::port::lower(&py_str(units)?))
    } else {
        None
    };
    let mut out = Vec::new();
    for h in spots {
        let Some(h) = h.as_object().filter(|h| !get(h, "metric").is_null()) else {
            continue;
        };
        let mut row = Map::new();
        row.insert("measure".into(), json!(py_str(get(h, "metric"))?));
        row.insert("value".into(), get(h, "value").clone());
        let nums: Vec<f64> = ["x", "y", "z"]
            .iter()
            .map(|c| get(h, c))
            .filter(|v| is_number(v))
            .map(float)
            .collect();
        if nums.len() == 3 {
            let at_ = nums
                .iter()
                .map(|c| json!(round_to(c * k.unwrap_or(1.0), 2)))
                .collect::<Vec<_>>();
            row.insert(if k.is_some() { "at_mm" } else { "at" }.into(), json!(at_));
        }
        if truthy(get(h, "patch")) {
            row.insert("on".into(), json!(py_str(get(h, "patch"))?));
        }
        out.push(Value::Object(row));
        if out.len() >= WORST_MAX {
            break;
        }
    }
    Ok(out)
}

/// `binascii.a2b_base64(text)` (not strict): characters outside the alphabet skipped, a pad sequence ends the data;
/// None where it raises (`binascii.Error`).
fn a2b(text: &str) -> Option<Vec<u8>> {
    let sextet = |b: u8| match b {
        b'A'..=b'Z' => Some(u32::from(b - b'A')),
        b'a'..=b'z' => Some(u32::from(b - b'a') + 26),
        b'0'..=b'9' => Some(u32::from(b - b'0') + 52),
        b'+' => Some(62),
        b'/' => Some(63),
        _ => None,
    };
    let (mut out, mut quad, mut left, mut pads) = (Vec::new(), 0, 0u32, 0);
    for b in text.bytes() {
        if b == b'=' {
            if quad >= 2 {
                pads += 1;
                if quad + pads >= 4 {
                    return Some(out);
                }
            }
            continue;
        }
        let Some(v) = sextet(b) else { continue };
        pads = 0;
        let (next, byte, keep) = match quad {
            0 => (1, None, v),
            1 => (2, Some((left << 2) | (v >> 4)), v & 0xf),
            2 => (3, Some((left << 4) | (v >> 2)), v & 0x3),
            _ => (0, Some((left << 6) | v), 0),
        };
        out.extend(byte.map(|x| (x & 0xff) as u8));
        (quad, left) = (next, keep);
    }
    (quad == 0).then_some(out)
}

/// `_values(b64)`: the finite float32s of `base64.b64decode(str(b64))`, [] on any failure.
fn values(b64: &Value) -> Vec<f64> {
    let Some(bytes) = py_str(b64)
        .ok()
        .filter(|t| t.is_ascii())
        .and_then(|t| a2b(&t))
    else {
        return Vec::new();
    };
    if bytes.len() % 4 != 0 {
        return Vec::new();
    }
    bytes
        .as_chunks::<4>()
        .0
        .iter()
        .map(|b| f64::from(f32::from_le_bytes(*b)))
        .filter(|v| v.is_finite())
        .collect()
}

/// `worst_faces(fields)`.
fn worst_faces(fields: &Map<String, Value>) -> R<Vec<Value>> {
    let (metrics, patches) = (map(get(fields, "metrics")), map(get(fields, "patches")));
    let mut out = Vec::new();
    for (key, m) in &metrics {
        let Some(m) = m.as_object() else { continue };
        let low = truthy(get(m, "low"));
        let mut per_face: Vec<(f64, String)> = Vec::new();
        for (face, arrays) in &patches {
            let vals = values(get(&map(arrays), &format!("{key}_b64")));
            let worst = vals
                .iter()
                .skip(1)
                .fold(vals.first().copied(), |w, v| match w {
                    Some(w) if (low && *v < w) || (!low && *v > w) => Some(*v),
                    w => w,
                });
            if let Some(w) = worst {
                per_face.push((w, face.clone()));
            }
        }
        if per_face.is_empty() {
            continue;
        }
        per_face.sort_by(|a, b| {
            let o = a.0.partial_cmp(&b.0).unwrap_or(std::cmp::Ordering::Equal);
            if low { o } else { o.reverse() }
        });
        let top = &per_face[..per_face.len().min(WORST_FACES)];
        let faces = top
            .iter()
            .map(|(v, f)| {
                Ok(format!(
                    "{}: {}",
                    f.replace('_', " "),
                    general(&json!(round_to(*v, 4)))?
                ))
            })
            .collect::<R<Vec<_>>>()?;
        out.push(json!({"measure": text_or(get(m, "label"), key)?, "worst": round_to(top[0].0, 4),
                        "limit": get(m, "limit"), "past_the_limit": get(m, "n_over"), "worst_on_faces": faces}));
    }
    Ok(out)
}

/// `measured_of(viewer)`.
fn measured_of(viewer: &Value) -> R<Value> {
    let v = if truthy(viewer) {
        dict(viewer)?
    } else {
        Map::new()
    };
    let mut out = Map::new();
    let q = map(get(&v, "quality"));
    if truthy(get(&q, "cell_count")) {
        out.insert("elements_or_cells".into(), get(&q, "cell_count").clone());
    }
    if get(&q, "criteria").is_array() || get(&q, "rows").is_array() {
        let c = get(&q, "criteria");
        out.insert(
            "quality_checks".into(),
            if truthy(c) {
                c.clone()
            } else {
                get(&q, "rows").clone()
            },
        );
    }
    let surface = map(get(&v, "surface"));
    if get(&surface, "quality").is_object() {
        out.insert("element_types".into(), get(&surface, "quality").clone());
    }
    let fea = map(get(&surface, "fea"));
    for (src, dst) in [
        ("check", "checks"),
        ("through_wall", "through_the_wall"),
        ("hot_spots", "hot_spots"),
        ("target", "sizes_aimed_at"),
        ("part_sizes", "sizes_by_part"),
        ("merged_faces", "merged_faces"),
        ("skins_left_out", "skins_left_out"),
    ] {
        if held(get(&fea, src)) {
            out.insert(dst.into(), get(&fea, src).clone());
        }
    }
    if let Some(Value::Object(checks)) = out.get("checks").cloned()
        && let Some(Value::Array(rows)) = checks.get("rows")
    {
        let rows: Vec<Value> = rows
            .iter()
            .map(|r| match r {
                Value::Object(r) => Value::Object(
                    r.iter()
                        .filter(|(k, _)| *k != "places")
                        .map(|(k, x)| (k.clone(), x.clone()))
                        .collect(),
                ),
                r => r.clone(),
            })
            .collect();
        let mut checks = checks.clone();
        checks.insert("rows".into(), Value::Array(rows));
        out.insert("checks".into(), Value::Object(checks));
    }
    let fields = map(get(&surface, "quality_fields"));
    let mut metrics = Map::new();
    for (k, m) in map(get(&fields, "metrics")) {
        if let Value::Object(m) = m {
            let kept: Map<String, Value> = m
                .into_iter()
                .filter(|(kk, _)| WORST_KEYS.contains(&kk.as_str()))
                .collect();
            metrics.insert(k, Value::Object(kept));
        }
    }
    if metrics.values().any(truthy) {
        out.insert(
            "worst_by_measure".into(),
            Value::Object(metrics.into_iter().filter(|(_, m)| truthy(m)).collect()),
        );
    }
    let spread = counts_for_chat(&fields)?;
    if truthy(&spread) {
        out.insert("spread_by_measure".into(), spread);
    }
    let units = get(&map(get(&v, "quality")), "mesh_units").clone();
    let units = if truthy(&units) {
        units
    } else {
        get(&surface, "mesh_units").clone()
    };
    let worst = worst_places(get(&fields, "hotspots"), &units)?;
    if !worst.is_empty() {
        out.insert("worst_elements".into(), json!(worst));
    }
    let faces = worst_faces(&fields)?;
    if !faces.is_empty() {
        out.insert("worst_by_face".into(), json!(faces));
    }
    let lay = map(get(&fields, "layers"));
    let f = map(get(&lay, "faces"));
    if !f.is_empty() {
        let mut walls = BigInt::from(0);
        for k in ["none", "fewer", "all"] {
            walls += int_or_zero(get(&f, k))?;
        }
        let row = json!({"said": get(&lay, "coverage_words"), "asked": get(&lay, "asked"), "wall_faces": int(&walls),
                         "with_none": int(&int_or_zero(get(&f, "none"))?), "with_fewer": int(&int_or_zero(get(&f, "fewer"))?)});
        out.insert("wall_layers".into(), compacted(row));
    }
    for key in ["layers", "layer_coverage_pct", "per_patch_layers", "wrap"] {
        if held(get(&v, key)) {
            out.insert(key.into(), get(&v, key).clone());
        }
    }
    Ok(compacted(Value::Object(out)))
}

/// `asks_of(viewer)`.
fn asks_of(viewer: &Value) -> R<Value> {
    let rows = get_path(viewer, &["asked", "rows"]);
    let rows = if truthy(&rows) {
        rows
    } else {
        get_path(viewer, &["surface", "fea", "check", "rows"])
    };
    let keep = [
        "asked",
        "delivered",
        "met",
        "applied",
        "from",
        "flexible",
        "measured",
        "target_mm",
        "label",
        "words",
        "where",
        "limit",
        "ok",
    ];
    let kept: Vec<Value> = each(&rows)?
        .into_iter()
        .filter_map(|r| r.as_object().cloned())
        .map(|r| {
            Value::Object(
                keep.iter()
                    .filter_map(|k| r.get(*k).map(|v| ((*k).to_owned(), v.clone())))
                    .collect(),
            )
        })
        .collect();
    Ok(compacted(Value::Array(kept)))
}

/// `reviewer_of(viewer, final_result)`.
fn reviewer_of(viewer: &Value, fr: &Value) -> Value {
    let mut out = Map::new();
    if let Value::Object(review) = get_path(viewer, &["review"]) {
        for k in ["verdict", "reasoning", "patch_checks", "axis_findings"] {
            if held(get(&review, k)) {
                out.insert(k.into(), get(&review, k).clone());
            }
        }
    }
    let said: R<()> = (|| {
        let fr = Value::Object(fr_dict(fr)?);
        let notes = final_result_rs::port::review_notes_of(Some(fr.clone()))?;
        if !notes.is_empty() {
            out.insert("notes".into(), json!(notes));
        }
        let concerns = final_result_rs::port::review_concerns_of(Some(fr))?;
        if !concerns.is_empty() {
            out.insert("concerns".into(), json!(concerns));
        }
        Ok(())
    })();
    let _ = said;
    compacted(Value::Object(out))
}

/// `dict(fr or {})`.
fn fr_dict(fr: &Value) -> R<Map<String, Value>> {
    if truthy(fr) { dict(fr) } else { Ok(Map::new()) }
}

/// `reviewed_by(viewer, final_result)`.
fn reviewed_by(viewer: &Value, fr: &Value) -> &'static str {
    let by: R<Option<&'static str>> = (|| {
        let fr = fr_dict(fr)?;
        let mut measured = Value::Null;
        for c in each(get(&fr, "requirement_caveats"))? {
            if c.as_object()
                .is_some_and(|c| get(c, "kind") == "measured_verdict")
            {
                measured = c;
                break;
            }
        }
        // (`or` stops at a measured verdict nobody reviewed: the outcome is read only past it)
        if truthy(&get_path(&measured, &["not_reviewed"]))
            || run_outcome_rs::port::review_outcome_of(Some(Value::Object(fr.clone())))?.as_deref()
                == Some("delivered_not_reviewed")
        {
            return Ok(Some("nobody"));
        }
        Ok((get(&fr, "lead_by") == "mesh_engineer").then_some("opus"))
    })();
    match by {
        Err(_) => "",
        Ok(Some(by)) => by,
        Ok(None) => match get_path(viewer, &["review"]) {
            Value::Object(r) if truthy(get(&r, "verdict")) => "reviewer",
            _ => "",
        },
    }
}

/// `not_reviewed_of(final_result)`.
fn not_reviewed_of(fr: &Value) -> String {
    let said: R<String> = (|| {
        for c in each(get(&fr_dict(fr)?, "requirement_caveats"))? {
            if let Value::Object(c) = c
                && get(&c, "kind") == "measured_verdict"
                && truthy(get(&c, "not_reviewed"))
            {
                return py_str(get(&c, "not_reviewed"));
            }
        }
        Ok(String::new())
    })();
    said.unwrap_or_default()
}

/// `left_out_of(final_result)`.
fn left_out_of(fr: &Value) -> R<Value> {
    let fr = if truthy(fr) { fr.clone() } else { json!({}) };
    for c in each(&at(&fr, "requirement_caveats")?)? {
        let Value::Object(c) = c else { continue };
        if get(&c, "rule") != "LOOSE-1" {
            continue;
        }
        let share = get(&c, "area_share");
        let share = is_number(share).then(|| format!("{:.1}%", 100.0 * float(share)));
        return Ok(
            json!({"faces_in_no_solid": get(&c, "loose_faces"), "solids_meshed": get(&c, "solids"),
                         "share_of_surface_area_left_out": share, "passed": get(&c, "kind") != "gate_concern",
                         "said_on_the_result": get(&c, "words")}),
        );
    }
    Ok(json!({}))
}

/// run_facts `of_final_result(fr)["engine"]`.
fn engine_of(fr: &Value) -> R<String> {
    let fr = fr_dict(fr)?;
    let ladder = map(get(&fr, "engine_ladder"));
    let by = get(&ladder, "delivered_by");
    let engine = text_or(if truthy(by) { by } else { get(&fr, "engine") }, "")?;
    let _ = text_or(get(&fr, "purpose"), "")?;
    if engine.is_empty() {
        Ok(engine)
    } else {
        registry_rs::port::engine_label(engine, false, String::new())
    }
}

/// Port of `block_of`: `build(...)` of the run as read.
pub fn block_of(status: String, final_result: Value, viewer: Value) -> Result<Value, String> {
    let fr = if truthy(&final_result) {
        final_result
    } else {
        json!({})
    };
    let engine = engine_of(&fr)?;
    let mut out = Map::new();
    out.insert("status".into(), json!(status));
    out.insert("engine".into(), json!(engine));
    let measured = measured_of(&viewer)?;
    if truthy(&measured) {
        out.insert("measured".into(), measured);
    }
    let asks = asks_of(&viewer)?;
    if truthy(&asks) {
        out.insert("asks".into(), asks);
    }
    let mut reviewer = reviewer_of(&viewer, &fr);
    let by = reviewed_by(&viewer, &fr);
    if by == "nobody" {
        let mut kept = map(&reviewer);
        kept.retain(|k, _| k != "verdict" && k != "reasoning");
        let said = not_reviewed_of(&fr);
        let said = if said.is_empty() {
            "This mesh was not reviewed.".to_owned()
        } else {
            said
        };
        kept.insert("not_reviewed".into(), compacted(json!(said)));
        reviewer = Value::Object(kept);
    }
    if truthy(&reviewer) {
        out.insert("reviewer".into(), reviewer);
    }
    let marked: Vec<Value> = each(get(&fr_dict(&fr)?, "mark_results"))?
        .into_iter()
        .filter(Value::is_object)
        .collect();
    let revision = compacted(Value::Array(marked));
    if truthy(&revision) {
        out.insert("revision_before_after".into(), revision);
    }
    let left = left_out_of(&fr)?;
    if truthy(&left) {
        out.insert("left_out_of_the_mesh".into(), left);
    }
    let label = match by {
        "opus" => FROM_REVIEWER,
        "reviewer" => FROM_OLDER_REVIEWER,
        "nobody" => FROM_NOT_REVIEWED,
        _ => FROM_CHECKS,
    };
    let mut from = Map::new();
    for (k, v) in [
        ("measured", FROM_MEASURED),
        ("asks", FROM_ASKS),
        ("reviewer", label),
        ("revision_before_after", FROM_REVISION),
        ("told_when_it_ended", FROM_TOLD),
        ("left_out_of_the_mesh", FROM_LEFT_OUT),
        ("earlier_runs", FROM_LOG),
    ] {
        if out.contains_key(k) || k == "earlier_runs" {
            from.insert(k.into(), json!(v));
        }
    }
    out.insert("where_each_part_came_from".into(), Value::Object(from));
    Ok(Value::Object(out))
}

/// Port of `summary_of`.
pub fn summary_of(block: Value) -> Result<Value, String> {
    let m = at(&block, "measured")?;
    let m = if truthy(&m) { m } else { json!({}) };
    let asks = at(&block, "asks")?;
    let asks = each(&asks)?;
    let met = asks
        .iter()
        .filter(|a| a.get("met") == Some(&Value::Bool(true)))
        .count();
    let shown = asks.iter().filter(|a| a.is_object()).count();
    let status = at(&block, "status")?;
    let engine = at(&block, "engine")?;
    let cells = at(&m, "elements_or_cells")?;
    let aimed = at(&m, "sizes_aimed_at")?;
    let hot = at(&m, "hot_spots")?;
    let hot = match &hot {
        _ if !truthy(&hot) => 0,
        Value::String(s) => s.chars().count(),
        Value::Array(a) => a.len(),
        Value::Object(o) => o.len(),
        other => {
            return Err(format!(
                "TypeError: object of type '{}' has no len()",
                type_name(other)
            ));
        }
    };
    let out = [
        ("status", status),
        ("engine", engine),
        ("elements_or_cells", cells),
        ("sizes_aimed_at", aimed),
        (
            "asks_met",
            if asks.is_empty() {
                Value::Null
            } else {
                json!(format!("{met} of {shown}"))
            },
        ),
        ("hot_spots", if hot == 0 { Value::Null } else { json!(hot) }),
        ("ended_at", at(&block, "ended_at")?),
    ];
    Ok(Value::Object(
        out.into_iter()
            .filter(|(_, v)| held(v))
            .map(|(k, v)| (k.to_owned(), v))
            .collect(),
    ))
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn rounding_and_budget() {
        assert_eq!(round_to(0.125, 2), 0.12);
        assert_eq!(round_to(0.375, 2), 0.38);
        assert_eq!(round_to(1.23456789, 4), 1.2346);
        assert_eq!(
            compact(&json!("x".repeat(300)), 0),
            Some(json!(format!("{}…", "x".repeat(239))))
        );
        assert_eq!(
            compact(&json!({"a": {"b": {"c": {"d": {"e": 1}}}}}), 0),
            Some(json!({}))
        );
        assert_eq!(
            compact(&json!({"a": {"b": {"c": [1]}}}), 0),
            Some(json!({"a": {"b": {"c": [1]}}}))
        );
    }

    #[test]
    fn lenient_base64_and_sums() {
        assert_eq!(values(&json!("AAAAPw==")), vec![0.5]);
        assert_eq!(values(&json!(" AAA*APw==\n")), vec![0.5]);
        assert!(values(&json!("A")).is_empty());
        assert!(values(&Value::Null).is_empty());
        assert_eq!(sum(&[json!(1), json!(2)]), Ok("3".into()));
        assert_eq!(sum(&[json!(1.5), json!(5)]), Ok("6.5".into()));
        assert!(sum(&[json!(1), json!("a")]).is_err());
    }
}
