//! The Rust port of `src/meshpipeline/contracts/repair_redirect.py`: the repair catalogue in words,
//! its names and limits for a consent, the bounded pieces of a redirect's prompt, the interpreter's
//! prompt and its reading of the model's answer.
//!
//! A str holding half of a surrogate pair is carried as turn-rs carries it (`carry::unlone`, a stand-in
//! code point per lone surrogate) and given back as Python's own (`carry::answer`).

#![forbid(unsafe_code)]

use serde_json::{Map, Value, json};
use turn_rs::port::carry;
use turn_rs::port::dicts::{dict_value, items_of, marker, py_type};

type R<T> = Result<T, String>;

const SPLIT_CLOSED: &str = "split_closed_faces";
const FRAGMENT: &str = "fragment_bodies";
const REBUILD: &str = "rebuild_face";
const CLOSE_GAPS: &str = "close_wire_gaps";
const RESOLVE_GAP: &str = "resolve_sub_mesh_gap";
const MEASURE_KEYS_MAX: usize = 12;
const TEXT_MAX: i64 = 300;

const BASE: [&str; 8] = [
    "- fix_small_edges: merge edges too short to keep",
    concat!(
        "- fix_small_faces: sweep away sliver faces too small to keep ",
        "(it reports the removed faces' own area; rebuilding their neighbours can move the surface ",
        "much further, so claim the MEASURED delta)"
    ),
    "- fix_face_boundary: repair a face whose boundary is broken or open",
    "- sew_faces: stitch faces that should share an edge",
    "- fill_planar_hole: cap a flat hole",
    "- fill_nonplanar_hole: cap a small curved hole with a constrained patch",
    "- heal_self_intersections: re-trim only the faces the kernel says cross each other",
    "- fix_shape_global: run the whole-shape healing pass",
];

// ------------------------------------------------------------------------------------------------ Python's values

/// `str.isspace` of one character.
fn space(c: char) -> bool {
    c.is_whitespace() || ('\u{1c}'..='\u{1f}').contains(&c)
}

fn truthy(v: &Value) -> bool {
    vocabulary_rs::port::truthy(v)
}

/// `str(v or "")`.
fn text(v: &Value) -> R<String> {
    turn_rs::port::str_or_empty(v)
}

/// `str(v)`.
fn py_str(v: &Value) -> R<String> {
    turn_rs::port::py_str(v)
}

/// `iter(v)`: a list's or tuple's items, a str's characters, a dict's keys; Python's TypeError otherwise.
fn iterate(v: &Value) -> R<Vec<Value>> {
    turn_rs::port::dicts::iterate(v)
        .filter(|_| {
            matches!(
                py_type(v),
                "str" | "list" | "tuple" | "dict" | "set" | "bytes"
            )
        })
        .ok_or_else(|| format!("TypeError: '{}' object is not iterable", py_type(v)))
}

/// `len(v)`.
fn len(v: &Value) -> R<usize> {
    match py_type(v) {
        "str" | "list" | "tuple" | "dict" | "set" | "bytes" => Ok(iterate(v)?.len()),
        k => Err(format!("TypeError: object of type '{k}' has no len()")),
    }
}

/// Whether a value is a dict as Python holds it.
fn is_dict(v: &Value) -> bool {
    py_type(v) == "dict" && items_of(v).is_some()
}

/// `v.get(key)` of a dict, Python's AttributeError for anything else.
fn get(v: &Value, key: &str) -> R<Value> {
    let items = items_of(v).filter(|_| is_dict(v)).ok_or_else(|| {
        format!(
            "AttributeError: '{}' object has no attribute 'get'",
            py_type(v)
        )
    })?;
    let found = items.into_iter().find(|(k, _)| k.as_str() == Some(key));
    Ok(found.map_or(Value::Null, |(_, x)| x))
}

/// `t[:limit]`, Python's slice of a negative bound included.
fn head(t: &str, limit: i64) -> String {
    let n = i64::try_from(t.chars().count()).unwrap_or(i64::MAX);
    let end = if limit < 0 {
        (n + limit).max(0)
    } else {
        limit.min(n)
    };
    t.chars().take(usize::try_from(end).unwrap_or(0)).collect()
}

/// Whether a value holds a str with half of a surrogate pair (`$utf16`, `$codepoints`).
fn holds_lone(v: &Value) -> bool {
    match (marker(v), v) {
        (Some(("$utf16" | "$codepoints", _)), _) => true,
        // a dict of the document's own that reads like a marker: its values, never the dict itself
        (Some(("$object", Value::Object(inner))), _) => inner.values().any(holds_lone),
        (_, Value::Array(a)) => a.iter().any(holds_lone),
        (_, Value::Object(m)) => m.values().any(holds_lone),
        _ => false,
    }
}

/// A port call over values that may carry lone surrogates: each argument carried in, the answer carried out. A call
/// that carries none reads every character as itself (U+10F800 and above included).
fn carried(args: Vec<Value>, f: impl FnOnce(Vec<Value>) -> R<Value>) -> R<Value> {
    if !args.iter().any(holds_lone) {
        return f(args);
    }
    let _call = carry::call();
    let got = args
        .into_iter()
        .map(carry::unlone)
        .collect::<R<Vec<_>>>()
        .and_then(f);
    carry::answer(got)
}

/// A character's code point as Python holds it: a carried stand-in is its surrogate.
fn point(c: char) -> u32 {
    if carry::carrying() {
        carry::point(c)
    } else {
        u32::from(c)
    }
}

// ------------------------------------------------------------------------------------------------ catalogue

/// Port of `catalogue_lines`.
pub fn catalogue_lines(
    split_closed_faces: bool,
    fragment_bodies: bool,
    rebuild_face: bool,
    close_wire_gaps: bool,
    resolve_sub_mesh_gap: bool,
) -> Result<String, String> {
    let mut lines: Vec<String> = BASE.iter().map(|&l| l.to_owned()).collect();
    let mut optional = |on: bool, name: &str, words: &str| {
        if on {
            lines.push(["- ", name, words].concat());
        }
    };
    optional(
        split_closed_faces,
        SPLIT_CLOSED,
        ": split a closed (periodic) face - a full cylinder, cone, \
         sphere or torus with one seam - in two so the mesher can wrap it; only for a \
         2D-stage periodic-surface failure on a located face",
    );
    optional(
        fragment_bodies,
        FRAGMENT,
        ": make two touching bodies share their contact faces so the \
         volume mesh is conformal there; declined when the bodies overlap; only for a 3D-stage \
         edge-through-face failure on a located face, in a part with more than one \
         solid",
    );
    optional(
        rebuild_face,
        REBUILD,
        ": re-trim one face from its own boundary on the same surface, \
         when the surface mesher reports overlapping facets on it; only for a 2D-stage \
         overlapping-facets failure on a located face",
    );
    optional(
        close_wire_gaps,
        CLOSE_GAPS,
        ": close the gaps in one face's open boundary wire by merging \
         its loose vertices, moving each by at most the run's tolerance; only for a \
         2D-stage open-loop failure or a wire gap on a located face",
    );
    optional(
        resolve_sub_mesh_gap,
        RESOLVE_GAP,
        ": when two faces of one solid do NOT touch but sit closer \
         than the mesh size (a clash whose clash_kind is \"gap\", i.e. measured \
         apart beyond the touching margin; usually a thin wall), split them along \
         their own iso-curves so the default mesh follows the curvature; moves no \
         surface and never closes the gap; for an edge-through-face or \
         overlapping-facets failure on a located face, not for a clash whose faces \
         touch or cross (that is a real intersection)",
    );
    Ok(lines.join("\n"))
}

/// Port of `catalogue_names`.
pub fn catalogue_names(
    split_closed_faces: bool,
    fragment_bodies: bool,
    rebuild_face: bool,
    close_wire_gaps: bool,
    resolve_sub_mesh_gap: bool,
) -> Result<serde_json::Value, String> {
    let mut names: Vec<&str> = BASE
        .iter()
        .filter_map(|l| l.strip_prefix("- ")?.split(':').next())
        .collect();
    for (on, name) in [
        (split_closed_faces, SPLIT_CLOSED),
        (fragment_bodies, FRAGMENT),
        (rebuild_face, REBUILD),
        (close_wire_gaps, CLOSE_GAPS),
        (resolve_sub_mesh_gap, RESOLVE_GAP),
    ] {
        if on {
            names.push(name);
        }
    }
    Ok(json!({ "$tuple": names }))
}

/// Port of `limits_words`.
pub fn limits_words(rebuild_face: bool, close_wire_gaps: bool) -> Result<String, String> {
    let mut o = String::from(
        "the repair catalogue can only merge small edges, sweep away a few measured sliver faces, \
         fix a face boundary, sew faces, fill a planar hole, cap a small curved hole with a \
         constrained patch, re-trim only the faces the kernel says cross each other",
    );
    if rebuild_face {
        o.push_str(
            ", re-trim one face from its own boundary on the same surface when the mesher \
             reports overlapping facets on it",
        );
    }
    if close_wire_gaps {
        o.push_str(
            ", close a face's open wire by moving its loose vertices together by at most \
             the run's tolerance",
        );
    }
    o.push_str(", or run a whole-shape fix; ");
    o.push_str(if close_wire_gaps {
        "beyond those slivers and that bounded vertex move it cannot move, redraw or delete \
         geometry, change dimensions, or edit the part by hand"
    } else {
        "beyond those slivers it cannot move, redraw or delete geometry, change dimensions, \
         or edit the part by hand"
    });
    Ok(o)
}

// ------------------------------------------------------------------------------------------------ parsing

/// Port of `parse_object`.
pub fn parse_object(text: String) -> Result<Option<serde_json::Value>, String> {
    let points: Vec<char> = text.chars().collect();
    let (Some(start), Some(end)) = (
        points.iter().position(|&c| c == '{'),
        points.iter().rposition(|&c| c == '}'),
    ) else {
        return Ok(None);
    };
    // json.loads of a str guesses no encoding; a NUL after `{` is a decode error either way
    if end <= start || points.get(start + 1) == Some(&'\0') {
        return Ok(None);
    }
    let slice: String = points[start..=end].iter().collect();
    match held_payload_rs::port::loads(slice.as_bytes()) {
        Ok(v) if is_dict(&v) => Ok(Some(v)),
        Ok(_) => Ok(None),
        // JSONDecodeError and int()'s digit limit are ValueErrors; anything else is raised
        Err(e) if e.starts_with("json.decoder.JSONDecodeError") || e.starts_with("ValueError") => {
            Ok(None)
        }
        Err(e) => Err(e),
    }
}

// ------------------------------------------------------------------------------------------------ clipping

fn clip(value: &Value, limit: i64) -> R<String> {
    let t = turn_rs::port::joined(&text(value)?);
    if i64::try_from(t.chars().count()).unwrap_or(i64::MAX) <= limit {
        return Ok(t);
    }
    Ok(head(&t, limit).trim_end_matches(space).to_owned() + "...")
}

/// Port of `clip_text`.
pub fn clip_text(
    value: serde_json::Value,
    limit: Option<i64>,
) -> Result<serde_json::Value, String> {
    carried(vec![value], |a| {
        Ok(json!(clip(&a[0], limit.unwrap_or(TEXT_MAX))?))
    })
}

fn measurements(m: &Value) -> R<Value> {
    let m = if truthy(m) { m.clone() } else { json!({}) };
    let items = items_of(&m).filter(|_| is_dict(&m)).ok_or_else(|| {
        format!(
            "AttributeError: '{}' object has no attribute 'items'",
            py_type(&m)
        )
    })?;
    let mut out: Vec<(Value, Value)> = Vec::new();
    for (key, value) in items.into_iter().take(MEASURE_KEYS_MAX) {
        // the value is evaluated before the key it is stored under
        let x = match py_type(&value) {
            "int" | "float" | "bool" => value,
            _ => json!(clip(&value, 80)?),
        };
        let k = json!(head(&py_str(&key)?, 60));
        match out.iter_mut().find(|(have, _)| *have == k) {
            Some(slot) => slot.1 = x,
            None => out.push((k, x)),
        }
    }
    Ok(dict_value(out))
}

/// Port of `clip_measurements`.
pub fn clip_measurements(
    measurements: Option<serde_json::Value>,
) -> Result<serde_json::Value, String> {
    carried(vec![measurements.unwrap_or(Value::Null)], |a| {
        self::measurements(&a[0])
    })
}

fn tried(members: &Value) -> R<Value> {
    let mut seen: Vec<String> = Vec::new();
    for m in &iterate(members)? {
        let measured = get(m, "measurements")?;
        let measured = if truthy(&measured) {
            measured
        } else {
            json!({})
        };
        let t = get(&measured, "tried")?;
        for x in iterate(&if truthy(&t) { t } else { json!([]) })? {
            let s = py_str(&x)?;
            if !seen.contains(&s) {
                seen.push(s);
            }
        }
    }
    // by code point as Python holds it (a carried surrogate sorts where Python's does)
    seen.sort_by_key(|s| s.chars().map(point).collect::<Vec<_>>());
    seen.truncate(10);
    Ok(json!(seen))
}

/// Port of `tried_of`.
pub fn tried_of(members: serde_json::Value) -> Result<serde_json::Value, String> {
    carried(vec![members], |a| tried(&a[0]))
}

fn story(items: &Value, stopped_because: &Value) -> R<Value> {
    let mut counts: Vec<(String, i64)> = Vec::new();
    for item in &iterate(items)? {
        let code = get(item, "defect_code")?;
        if truthy(&code) {
            let k = py_str(&code)?;
            match counts.iter_mut().find(|(have, _)| *have == k) {
                Some(c) => c.1 += 1,
                None => counts.push((k, 1)),
            }
        }
    }
    counts.sort_by_key(|(_, n)| -n);
    counts.truncate(10);
    let by_code = dict_value(
        counts
            .into_iter()
            .map(|(k, n)| (json!(k), json!(n)))
            .collect(),
    );
    let mut story = Map::new();
    story.insert("defects_by_code".into(), by_code);
    if truthy(stopped_because) {
        story.insert(
            "run_stopped_because".into(),
            json!(clip(stopped_because, 60)?),
        );
    }
    Ok(Value::Object(story))
}

/// Port of `story_of`.
pub fn story_of(
    items: serde_json::Value,
    stopped_because: Option<serde_json::Value>,
) -> Result<serde_json::Value, String> {
    let stopped = stopped_because.unwrap_or_else(|| json!(""));
    carried(vec![items, stopped], |a| story(&a[0], &a[1]))
}

// ------------------------------------------------------------------------------------------------ the interpreter

/// Port of `interpreter_system`.
pub fn interpreter_system(catalogue_text: String) -> Result<String, String> {
    let mut o = String::from(
        "you translate an engineer's note about how to repair one defect in a CAD part into a \
         repair directive. the only operations that exist are:\n",
    );
    o.push_str(&catalogue_text);
    o.push_str(
        "\nreply with one JSON object and nothing else. if the note maps onto one operation: \
         {\"kind\": \"directive\", \"op\": \"<catalogue name>\", \"scope\": \"item\" or \"group\", \
         \"playback\": \"<one lowercase sentence restating what you will try>\"}. use scope \"group\" \
         only if the engineer says all of them or every one. if the note asks for anything else, \
         such as moving, redrawing or deleting geometry, or changing dimensions: {\"kind\": \
         \"refusal\", \"reason\": \"<lowercase sentence naming what cannot be done>\"}.",
    );
    Ok(o)
}

/// `json.dumps(t)` of a str: ASCII, each carried surrogate as Python's own escape.
fn quoted(t: &str, o: &mut String) {
    o.push('"');
    for c in t.chars() {
        match c {
            '"' | '\\' => o.extend(['\\', c]),
            '\n' => o.push_str("\\n"),
            '\r' => o.push_str("\\r"),
            '\t' => o.push_str("\\t"),
            '\u{8}' => o.push_str("\\b"),
            '\u{c}' => o.push_str("\\f"),
            ' '..='~' => o.push(c),
            _ if point(c) != u32::from(c) => o.push_str(&format!("\\u{:04x}", point(c))),
            _ => c
                .encode_utf16(&mut [0; 2])
                .iter()
                .for_each(|u| o.push_str(&format!("\\u{u:04x}"))),
        }
    }
    o.push('"');
}

/// `json.dumps(v, default=str)`: ASCII escapes, Python's separators and number text, keys in order.
fn dumps(v: &Value, o: &mut String) -> R<()> {
    match (marker(v), v) {
        (_, Value::String(s)) => quoted(s, o),
        (_, Value::Null) => o.push_str("null"),
        (_, Value::Bool(b)) => o.push_str(if *b { "true" } else { "false" }),
        (Some(("$num", Value::String(n))), _) if n == "-0" => o.push_str("-0.0"),
        (Some(("$num" | "$int", Value::String(n))), _) => o.push_str(n),
        (_, Value::Number(_)) => o.push_str(&py_str(v)?),
        (Some(("$tuple", Value::Array(a))), _) | (None, Value::Array(a)) => {
            o.push('[');
            for (k, x) in a.iter().enumerate() {
                o.push_str(if k > 0 { ", " } else { "" });
                dumps(x, o)?;
            }
            o.push(']');
        }
        _ if is_dict(v) => {
            o.push('{');
            for (k, (key, x)) in items_of(v).unwrap_or_default().iter().enumerate() {
                o.push_str(if k > 0 { ", " } else { "" });
                match py_type(key) {
                    "str" => dumps(key, o)?,
                    "NoneType" | "bool" | "int" | "float" => {
                        let mut inner = String::new();
                        dumps(key, &mut inner)?;
                        quoted(&inner, o);
                    }
                    t => {
                        return Err(format!(
                            "TypeError: keys must be str, int, float, bool or None, not {t}"
                        ));
                    }
                }
                o.push_str(": ");
                dumps(x, o)?;
            }
            o.push('}');
        }
        _ => quoted(&py_str(v)?, o),
    }
    Ok(())
}

fn user(text: &Value, item: &Value, group: &Value, stopped_because: &Value) -> R<Value> {
    let note = clip(text, 600)?;
    let defect_code = get(item, "defect_code")?;
    let entity = py_str(&get(item, "entity_type")?)? + "#" + &py_str(&get(item, "entity_index")?)?;
    let user = json!({
        "note": note,
        "defect_code": if truthy(&defect_code) { defect_code } else { json!("") },
        "entity": entity,
        "measurements": measurements(&get(item, "measurements")?)?,
        "tried": tried(&json!([item]))?,
        "message": clip(&get(item, "message")?, TEXT_MAX)?,
        "current_proposal": get(item, "proposal")?,
        "group_size": len(group)?,
        "story": story(&if truthy(group) { group.clone() } else { json!([item]) }, stopped_because)?,
    });
    let mut o = String::new();
    dumps(&user, &mut o)?;
    Ok(json!(o))
}

/// Port of `interpreter_user`.
pub fn interpreter_user(
    text: String,
    item: serde_json::Value,
    group: serde_json::Value,
    stopped_because: Option<serde_json::Value>,
) -> Result<String, String> {
    let stopped = stopped_because.unwrap_or_else(|| json!(""));
    let got = carried(vec![json!(text), item, group, stopped], |a| {
        user(&a[0], &a[1], &a[2], &a[3])
    })?;
    Ok(got.as_str().unwrap_or_default().to_owned())
}

/// Port of `refusal`.
pub fn refusal(reason: String) -> Result<serde_json::Value, String> {
    Ok(json!({ "kind": "refusal", "reason": reason, "playback": reason }))
}

fn honest_text(reason: &Value, limits: &str) -> R<String> {
    let mut t = turn_rs::port::joined(&text(reason)?);
    if t.is_empty() {
        t = "i could not turn that into a repair".to_owned();
    }
    Ok(t + "; " + limits)
}

/// Port of `honest`.
pub fn honest(reason: serde_json::Value, limits: String) -> Result<serde_json::Value, String> {
    carried(vec![reason], |a| Ok(json!(honest_text(&a[0], &limits)?)))
}

/// `x in catalogue` for a str `x`.
fn listed(x: &str, catalogue: &Value) -> R<bool> {
    match (marker(catalogue), catalogue) {
        (_, Value::String(t)) => Ok(t.contains(x)),
        (Some(("$tuple", Value::Array(a))), _) | (None, Value::Array(a)) => {
            Ok(a.iter().any(|i| i.as_str() == Some(x)))
        }
        _ => Err(format!(
            "TypeError: argument of type '{}' is not iterable",
            py_type(catalogue)
        )),
    }
}

fn judge(reply: &Value, item: &Value, group: &Value, catalogue: &Value, limits: &str) -> R<Value> {
    let honest = |reason: &Value| {
        honest_text(reason, limits)
            .map(|t| json!({ "kind": "refusal", "reason": t, "playback": t }))
    };
    if reply.is_null() {
        return honest(&json!("i could not read a clear answer from the model"));
    }
    if get(reply, "kind")? != "directive" {
        return honest(&get(reply, "reason")?);
    }
    let op = text(&get(reply, "op")?)?;
    if !listed(&op, catalogue)? {
        let said = if op.is_empty() { "that" } else { &op };
        return honest(&json!([said, " is not a repair operation i have"].concat()));
    }
    let group_scope = get(reply, "scope")? == "group";
    let members = if group_scope {
        iterate(group)?
    } else {
        vec![item.clone()]
    };
    let mut targets = Vec::new();
    for m in &members {
        if truthy(&get(m, "fingerprint")?) {
            targets.push(get(m, "fingerprint")?);
        }
    }
    if targets.is_empty() {
        return honest(&json!("that defect has no identity i can target"));
    }
    let mut playback = turn_rs::port::joined(&text(&get(reply, "playback")?)?);
    if playback.is_empty() {
        let on = if group_scope {
            " on every defect in this group"
        } else {
            " on this defect"
        };
        playback = ["i will try ", &op, on].concat();
    }
    let id = get(item, "id")?;
    let id = if truthy(&id) {
        id
    } else {
        get(item, "item_id")?
    };
    Ok(json!({
        "kind": "directive", "playback": playback, "op": op,
        "scope": if group_scope { "group" } else { "item" }, "targets": targets,
        "defect_code": text(&get(item, "defect_code")?)?,
        "defect_fingerprint": text(&get(item, "fingerprint")?)?,
        "item_id": text(&id)?,
    }))
}

/// Port of `judged`.
pub fn judged(
    reply: Option<serde_json::Value>,
    item: serde_json::Value,
    group: serde_json::Value,
    catalogue: serde_json::Value,
    limits: String,
) -> Result<serde_json::Value, String> {
    let args = vec![reply.unwrap_or(Value::Null), item, group, catalogue];
    carried(args, |a| judge(&a[0], &a[1], &a[2], &a[3], &limits))
}
