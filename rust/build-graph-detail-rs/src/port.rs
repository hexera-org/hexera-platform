//! The Rust port of `src/meshpipeline/application/build_graph_detail.py`: each build-graph node's own panel payload
//! (`detail`) from the records the graph already reads, and the stored views that picture it (`views`).

#![forbid(unsafe_code)]

use display_names_rs::port::lower;
use ground_plane_rs::port::{iterate, type_name};
use serde_json::{Map, Value, json};
use turn_rs::port::dicts::{dict_value, items_of};
use turn_rs::port::{at, equal, is_mapping, items, py_int, py_str};
use vocabulary_rs::port::truthy;

type R<T> = Result<T, String>;
type Pairs = Vec<(Value, Value)>;

/// `ROUND_NUMBERS`: the measured numbers a review round compares, before and after.
const ROUND_NUMBERS: [&str; 7] = [
    "elements",
    "nodes",
    "quality",
    "under_floor",
    "size_mm",
    "growth",
    "gap_to_cad",
];
/// `CHOOSE_OPS`: the mesher commands that choose the volume mesher.
const CHOOSE_OPS: [&str; 4] = ["volume_mesher", "engine", "elements", "structured"];
/// `VIEW_KINDS`: what each view kind shows and the nodes it belongs to.
const VIEW_KINDS: [(&str, &[&str]); 7] = [
    ("cad_skin", &["cad"]),
    ("cad_pictures", &["cad"]),
    ("findings", &["check"]),
    ("repair_surfaces", &["repair"]),
    ("surface_mesh", &["surface", "fix"]),
    ("section", &["volume", "fix"]),
    ("quality_colours", &["quality", "fix"]),
];
/// `MESH_VIEWS`: never served while the build runs.
const MESH_VIEWS: [&str; 3] = ["surface_mesh", "section", "quality_colours"];
/// `LIGHT_KINDS`: kind -> the nodes it pictures, in the order a node prefers them.
const LIGHT_KINDS: [(&str, &[&str]); 5] = [
    ("round_quality", &["quality", "review", "fix"]),
    ("volume_cut", &["volume", "fix"]),
    ("layer_cover", &["layers"]),
    ("far_field_box", &["far_field"]),
    ("round_surface", &["surface", "fix"]),
];
/// `OP_STAGE`: which node a mesher command is an input of; an op not named is the volume node's.
pub const OP_STAGE: [(&str, &str); 15] = [
    ("size", "surface"),
    ("graded_size", "surface"),
    ("expression_size", "surface"),
    ("auto_refinement", "surface"),
    ("small_features", "surface"),
    ("mesh_faces_as_one", "surface"),
    ("count_target", "surface"),
    ("growth", "surface"),
    ("exports", "export"),
    ("group", "export"),
    ("domain", "far_field"),
    ("flow", "far_field"),
    ("ground", "far_field"),
    ("layers", "layers"),
    ("", ""),
];
/// `_CONTROL_META`: a control's fields that are bookkeeping, not a value.
pub const CONTROL_META: [&str; 6] = ["id", "op", "sources", "note", "warnings", "code"];

/// `OP_STAGE.get(op, "volume")`.
pub fn op_stage(op: &str) -> &'static str {
    OP_STAGE
        .iter()
        .find(|(k, _)| !k.is_empty() && *k == op)
        .map_or("volume", |(_, s)| s)
}

// ------------------------------------------------------------------------------------- Python's values
/// `_m`: a mapping, else `{}`.
fn m(v: &Value) -> Value {
    if is_mapping(v) { v.clone() } else { json!({}) }
}

/// `v.get(key)` of a mapping.
fn g(v: &Value, key: &str) -> Value {
    at(v, key).unwrap_or_default()
}

fn pairs(v: &Value) -> Pairs {
    items_of(v).unwrap_or_default()
}

/// Whether `v` is one of None, "", [] or {}.
fn absent(v: &Value) -> bool {
    match v {
        Value::Null => true,
        Value::String(s) => s.is_empty(),
        Value::Array(a) => a.is_empty(),
        _ => is_mapping(v) && pairs(v).is_empty(),
    }
}

/// `_present`: the pairs whose value is there, as a dict.
fn present(all: Pairs) -> Value {
    let mut out: Pairs = Vec::new();
    for (k, v) in all {
        if absent(&v) {
            continue;
        }
        match out.iter_mut().find(|(x, _)| *x == k) {
            Some(slot) => slot.1 = v,
            None => out.push((k, v)),
        }
    }
    dict_value(out)
}

fn kv(k: &str, v: Value) -> (Value, Value) {
    (json!(k), v)
}

/// The values of `keys` in `v`, as pairs.
fn picked(v: &Value, keys: &[&str]) -> Pairs {
    keys.iter().map(|k| kv(k, g(v, k))).collect()
}

/// `[x for x in v or [] if isinstance(x, Mapping)]`.
fn mappings_of(v: &Value) -> R<Vec<Value>> {
    Ok(items(v)?.into_iter().filter(is_mapping).collect())
}

/// `str(v or "")`.
fn text(v: &Value) -> R<String> {
    if truthy(v) {
        py_str(v)
    } else {
        Ok(String::new())
    }
}

/// `v if isinstance(v, bool) else None`.
fn bool_or_none(v: Value) -> Value {
    if v.is_boolean() { v } else { Value::Null }
}

// ------------------------------------------------------------------------------------- commands
/// `_value`: a command's own fields (its own list of bookkeeping fields, not `_CONTROL_META`).
fn value_of(c: &Value) -> Pairs {
    without(c, &["id", "op", "sources", "note", "warnings"])
}

/// `{k: v for k, v in c.items() if k not in keys}`.
fn without(c: &Value, keys: &[&str]) -> Pairs {
    pairs(c)
        .into_iter()
        .filter(|(k, _)| !keys.iter().any(|m| k == m))
        .collect()
}

/// `_why`: Opus's note on a command and the sources it quoted.
fn why(c: &Value) -> R<Pairs> {
    let mut out = Vec::new();
    if truthy(&g(c, "note")) {
        out.push(kv("note", json!(py_str(&g(c, "note"))?)));
    }
    let mut quoted = Vec::new();
    for (k, v) in pairs(&m(&g(c, "sources"))) {
        if is_mapping(&v) {
            let v = m(&v);
            quoted.push(present(vec![
                kv("field", k),
                kv("from", g(&v, "from")),
                kv("quote", g(&v, "quote")),
            ]));
        }
    }
    if !quoted.is_empty() {
        out.push(kv("sources", json!(quoted)));
    }
    Ok(out)
}

/// `_asked`: the commands of these ops, or of this stage, each with why it is set.
fn asked(controls: &[Value], ops: Option<&[&str]>, stage: Option<&str>) -> R<Vec<Value>> {
    let mut out = Vec::new();
    for c in controls {
        let op = text(&g(c, "op"))?;
        if op.is_empty() || ops.is_some_and(|o| !o.contains(&op.as_str())) {
            continue;
        }
        if stage.is_some_and(|s| !s.is_empty() && op_stage(&op) != s) {
            continue;
        }
        let mut all = vec![kv("op", json!(op)), kv("id", g(c, "id"))];
        all.extend(value_of(c));
        all.extend(why(c)?);
        out.push(present(all));
    }
    Ok(out)
}

/// `json.dumps(v, sort_keys=True)` as far as telling two values apart goes: ints from floats, bools from ints,
/// a tuple as a list, NaN equal to NaN.
fn canonical(v: &Value) -> Value {
    match v {
        Value::Array(a) => Value::Array(a.iter().map(canonical).collect()),
        Value::Object(o) => match o.get("$tuple") {
            Some(Value::Array(a)) if o.len() == 1 => {
                Value::Array(a.iter().map(canonical).collect())
            }
            _ => {
                let mut keys: Vec<&String> = o.keys().collect();
                keys.sort();
                Value::Object(
                    keys.into_iter()
                        .map(|k| (k.clone(), canonical(&o[k])))
                        .collect(),
                )
            }
        },
        other => other.clone(),
    }
}

/// `_changed`: the commands of a fix round that the build before it did not have, as inputs.
pub fn changed(prev: &Value, now: &Value) -> R<Vec<Value>> {
    let sig = |c: &Value| {
        let kept: Pairs = pairs(c)
            .into_iter()
            .filter(|(k, _)| !["id", "sources", "note", "warnings"].iter().any(|x| k == x))
            .collect();
        canonical(&dict_value(kept)).to_string()
    };
    let before: Vec<String> = mappings_of(prev)?.iter().map(sig).collect();
    let mut out = Vec::new();
    for c in items(now)? {
        if is_mapping(&c) && truthy(&g(&c, "op")) && !before.contains(&sig(&c)) {
            let all = [
                kv("key", json!(py_str(&g(&c, "op"))?)),
                kv("id", g(&c, "id")),
                kv("value", dict_value(without(&c, &CONTROL_META))),
            ];
            out.push(dict_value(
                all.into_iter().filter(|(_, v)| truthy(v)).collect(),
            ));
        }
    }
    Ok(out)
}

// ------------------------------------------------------------------------------------- per kind
/// `geometry_check.checked_size_bytes`: how big the checked upload is, as its record says.
fn checked_size_bytes(check: &Value) -> R<Value> {
    let mut size = g(check, "size_bytes");
    if !truthy(&size) {
        let source = g(check, "source");
        size = if truthy(&source) {
            at(&source, "size_bytes")?
        } else {
            Value::Null
        };
    }
    if size.is_null() {
        return Ok(Value::Null);
    }
    match py_int(&size) {
        Ok(n) => Ok(turn_rs::port::int(&n)),
        Err(e) if e.starts_with("TypeError") || e.starts_with("ValueError") => Ok(Value::Null),
        Err(e) => Err(e),
    }
}

fn cad_detail(trace: &Value, check: &Value) -> R<Value> {
    let (cad, facts) = (m(&g(trace, "cad")), m(&g(check, "facts")));
    let name = text(&g(&facts, "upload_name"))?;
    let format = name
        .rsplit_once('.')
        .map_or(Value::Null, |(_, ext)| json!(lower(ext)));
    let units = present(vec![
        kv("unit_to_mm", g(&cad, "unit_to_mm")),
        kv("scale_to_m", g(&facts, "scale_to_m")),
        kv("assumed", bool_or_none(g(&facts, "unit_assumed"))),
    ]);
    let file = Some(g(&facts, "upload_name"))
        .filter(truthy)
        .unwrap_or_else(|| g(&facts, "file_name"));
    let shape = [
        "bonded",
        "surface",
        "closed",
        "triangles",
        "faces_from",
        "solid_from_faces",
    ];
    let reader = g(&cad, "reader");
    Ok(present(vec![
        kv("file", file),
        kv("format", format),
        kv("schema", g(&facts, "file_schema")),
        kv("bytes", checked_size_bytes(check)?),
        kv("units", units),
        kv(
            "counts",
            present(picked(&cad, &["bodies", "faces", "edges"])),
        ),
        kv("box_mm", g(&cad, "box_mm")),
        kv("diag_mm", g(&cad, "diag_mm")),
        kv("shape", present(picked(&cad, &shape))),
        kv(
            "reader",
            if is_mapping(&reader) {
                reader
            } else {
                Value::Null
            },
        ),
    ]))
}

fn check_detail(check: &Value) -> R<Value> {
    let v = m(&g(&m(&g(check, "facts")), "validity"));
    let mut findings = Vec::new();
    for (sev, word) in [
        ("reasons", "error"),
        ("warnings", "warning"),
        ("notes", "info"),
    ] {
        for f in items(&g(&v, sev))? {
            if !is_mapping(&f) || !truthy(&g(&f, "code")) {
                continue;
            }
            let places = mappings_of(&g(&f, "places"))?;
            findings.push(present(vec![
                kv("code", json!(py_str(&g(&f, "code"))?)),
                kv("severity", json!(word)),
                kv("message", g(&f, "message")),
                kv("count", g(&f, "count")),
                kv("places", json!(places)),
            ]));
        }
    }
    let has_units = pairs(&v).iter().any(|(k, _)| k == "units");
    Ok(present(vec![
        kv("findings", json!(findings)),
        kv(
            "units",
            if has_units {
                g(&v, "units")
            } else {
                Value::Null
            },
        ),
        kv("clean", bool_or_none(g(&v, "clean"))),
        kv("complete", bool_or_none(g(&v, "complete"))),
        kv("measured", g(&v, "measured")),
        kv("version", g(&v, "version")),
        kv("seconds", g(&v, "seconds")),
    ]))
}

fn repair_detail(repair: &Value, node: &Value) -> R<Value> {
    let r = m(repair);
    if pairs(&r).is_empty() || truthy(&g(node, "skipped")) {
        return Ok(json!({}));
    }
    let mut problems = Vec::new();
    for p in mappings_of(&g(&r, "problems"))? {
        let place = m(&g(&p, "location"));
        let mut loc = Vec::new();
        for k in ["faces", "bodies", "points"] {
            let v = g(&place, k);
            loc.push(kv(
                k,
                json!(if truthy(&v) { iterate(&v)? } else { Vec::new() }),
            ));
        }
        let over = Some(g(&p, "over_allowed"))
            .filter(truthy)
            .unwrap_or_default();
        problems.push(present(vec![
            kv("id", g(&p, "id")),
            kv("type", g(&p, "type")),
            kv("says", g(&p, "type_text")),
            kv("status", g(&p, "status")),
            kv("why", g(&p, "reason_text")),
            kv("change_mm", g(&p, "change_mm")),
            kv("over_allowed", over),
            kv("location", present(loc)),
        ]));
    }
    let has_ran = pairs(&r).iter().any(|(k, _)| k == "ran");
    let mut all = vec![
        kv(
            "ran",
            if has_ran {
                json!(truthy(&g(&r, "ran")))
            } else {
                Value::Null
            },
        ),
        kv("problems", json!(problems)),
    ];
    let keys = [
        "engine",
        "outcome",
        "changes",
        "counts",
        "max_change_mm",
        "allowed_change_mm",
        "volume_ratio",
        "size_ratio",
        "meshes_with_hexera",
        "summary",
        "check",
        "seconds",
    ];
    all.extend(picked(&r, &keys));
    Ok(present(all))
}

fn controls_of(row: &Value) -> R<Vec<Value>> {
    mappings_of(&g(row, "controls"))
}

fn surface_detail(row: &Value, node: &Value) -> R<Value> {
    let numbers = m(&g(row, "numbers"));
    let surf = m(&g(row, "surface"));
    let mut merged: Pairs = Vec::new();
    for (k, v) in pairs(&m(&g(&numbers, "parts"))) {
        if is_mapping(&v) {
            let (k, v) = (json!(py_str(&k)?), present(pairs(&v)));
            match merged.iter_mut().find(|(x, _)| *x == k) {
                Some(slot) => slot.1 = v,
                None => merged.push((k, v)),
            }
        }
    }
    merged.retain(|(_, v)| !pairs(v).is_empty());
    Ok(present(vec![
        kv(
            "asked",
            json!(asked(&controls_of(row)?, None, Some("surface"))?),
        ),
        kv("measured", g(&numbers, "size_mm")),
        kv("measured_by_part", dict_value(merged)),
        kv("triangles", g(&surf, "triangles")),
        kv("quads", g(&surf, "quads")),
        kv("steps", g(node, "steps")),
    ]))
}

/// `_mesher`: the build's mesher, as its row records it.
fn mesher(row: &Value) -> Value {
    let tool = m(&g(row, "tool"));
    if pairs(&tool).is_empty() {
        Value::Null
    } else {
        tool
    }
}

fn volume_detail(row: &Value, node: &Value) -> R<Value> {
    let numbers = m(&g(row, "numbers"));
    let chosen = asked(&controls_of(row)?, Some(&CHOOSE_OPS), None)?;
    let mut applied = Vec::new();
    for a in items(&g(row, "applied"))? {
        if is_mapping(&a)
            && truthy(&g(&a, "note"))
            && CHOOSE_OPS.contains(&text(&g(&a, "op"))?.as_str())
        {
            applied.push(json!(py_str(&g(&a, "note"))?));
        }
    }
    let speed = m(&g(row, "speed"));
    let choice = present(vec![
        kv("engine", g(row, "engine")),
        kv("commands", json!(chosen)),
        kv("applied", json!(applied)),
        kv("build_note", g(row, "note")),
        kv("speed_mesher", g(&speed, "mesher")),
    ]);
    let elements = Some(g(&numbers, "elements"))
        .filter(truthy)
        .unwrap_or_else(|| g(row, "elements"));
    let mut all = vec![
        kv("mesher", mesher(row)),
        kv("chosen", choice),
        kv("threads", g(&speed, "threads")),
        kv("mesh_seconds", g(&speed, "mesh_seconds")),
        kv("elements", elements),
    ];
    all.extend(picked(&numbers, &["nodes", "kinds", "order"]));
    all.push(kv("steps", g(node, "steps")));
    Ok(present(all))
}

fn quality_detail(row: &Value, node: &Value) -> R<Value> {
    let numbers = m(&g(row, "numbers"));
    let mut all = picked(
        &numbers,
        &["quality", "growth", "gap_to_cad", "under_floor", "floor"],
    );
    all.push(kv(
        "worst_elements",
        json!(mappings_of(&g(&numbers, "worst_elements"))?),
    ));
    all.push(kv("checks", g(node, "checks")));
    Ok(present(all))
}

/// `_numbers`: the measured numbers of a round.
fn numbers(row: &Value) -> Value {
    present(picked(&m(&g(row, "numbers")), &ROUND_NUMBERS))
}

/// `_round`: one review round.
fn round_detail(
    row: &Value,
    nxt: Option<&Value>,
    decision: Option<&Value>,
    changed: Vec<Value>,
) -> R<Value> {
    let review = m(&g(row, "review"));
    let mut lines = Vec::new();
    for c in mappings_of(&g(row, "checklist"))? {
        lines.push(present(picked(&c, &["id", "says", "measured", "passed"])));
    }
    let mut product = Vec::new();
    for c in mappings_of(&g(row, "final_check"))? {
        product.push(present(picked(&c, &["what", "measured", "not_judged"])));
    }
    let saw = present(vec![
        kv("summary", g(&review, "summary")),
        kv("notes", g(&review, "notes")),
        kv("broken", bool_or_none(g(&review, "broken"))),
        kv("lines", json!(lines)),
        kv("product_check", json!(product)),
    ]);
    let decided = present(picked(
        &m(&decision.cloned().unwrap_or_default()),
        &["action", "why"],
    ));
    let out = present(vec![
        kv("build", g(row, "id")),
        kv("saw", saw),
        kv("decided", decided),
        kv("changed", json!(changed)),
        kv("before", numbers(row)),
    ]);
    let mut out = pairs(&out);
    if let Some(nxt) = nxt {
        let after = numbers(nxt);
        if !pairs(&after).is_empty() {
            out.retain(|(k, _)| k != "after" && k != "after_build");
            out.push(kv("after", after));
            out.push(kv("after_build", g(nxt, "id")));
        }
    }
    Ok(dict_value(out))
}

/// `_was`: the same command in the build before, its value.
fn was(before: &Value, cmd: &Value) -> R<Value> {
    if !truthy(cmd) {
        return Ok(Value::Null);
    }
    for c in items(before)? {
        if is_mapping(&c)
            && equal(&g(&c, "op"), &g(cmd, "op"))
            && equal(&g(&c, "where"), &g(cmd, "where"))
            && !equal(&dict_value(value_of(&c)), &dict_value(value_of(cmd)))
        {
            let kept: Pairs = value_of(&c)
                .into_iter()
                .filter(|(k, _)| k != "where")
                .collect();
            return Ok(if kept.is_empty() {
                Value::Null
            } else {
                dict_value(kept)
            });
        }
    }
    Ok(Value::Null)
}

fn export_detail(outputs: &Value, controls: &[Value]) -> R<Value> {
    let mut files = Vec::new();
    for o in mappings_of(outputs)? {
        files.push(present(picked(
            &o,
            &["kind", "label", "name", "bytes", "url"],
        )));
    }
    let mut formats = Vec::new();
    for c in controls {
        if g(c, "op") == "exports" {
            formats.extend(items(&g(c, "formats"))?);
        }
    }
    Ok(present(vec![
        kv("files", json!(files)),
        kv("formats", json!(formats)),
    ]))
}

// ------------------------------------------------------------------------------------- the attach
/// A trace's build rows, by id and in order.
struct Rows {
    rows: Vec<Value>,
    by_id: Vec<(String, Value)>,
    decisions: Vec<Value>,
}

impl Rows {
    fn new(trace: &Value) -> R<Self> {
        let rows = mappings_of(&at(trace, "builds")?)?;
        let mut by_id: Vec<(String, Value)> = Vec::new();
        for r in &rows {
            if truthy(&g(r, "id")) {
                let id = py_str(&g(r, "id"))?;
                match by_id.iter_mut().find(|(k, _)| *k == id) {
                    Some(slot) => slot.1 = r.clone(),
                    None => by_id.push((id, r.clone())),
                }
            }
        }
        let decisions = mappings_of(&at(trace, "decisions")?)?;
        Ok(Self {
            rows,
            by_id,
            decisions,
        })
    }

    fn by(&self, id: &str) -> Option<&Value> {
        self.by_id.iter().find(|(k, _)| k == id).map(|(_, r)| r)
    }

    fn decision_after(&self, bid: &Value) -> Option<&Value> {
        self.decisions.iter().find(|d| equal(&g(d, "after"), bid))
    }

    fn round_of(&self, i: usize) -> R<Value> {
        let row = &self.rows[i];
        let nxt = self.rows.get(i + 1);
        let mut out = Vec::new();
        if let Some(nxt) = nxt {
            let mut now: Vec<(String, Value)> = Vec::new();
            for c in controls_of(nxt)? {
                let id = py_str(&g(&c, "id"))?;
                match now.iter_mut().find(|(k, _)| *k == id) {
                    Some(slot) => slot.1 = c,
                    None => now.push((id, c)),
                }
            }
            for c in changed(&g(row, "controls"), &g(nxt, "controls"))? {
                let id = py_str(&g(&c, "id"))?;
                let cmd = m(&now
                    .iter()
                    .find(|(k, _)| *k == id)
                    .map(|(_, v)| v.clone())
                    .unwrap_or_default());
                let before = was(&g(row, "controls"), &cmd)?;
                let faces = g(&m(&g(&cmd, "where")), "faces");
                let mut all = pairs(&c);
                if truthy(&before) {
                    all.push(kv("was", before));
                }
                if let Value::Array(f) = &faces
                    && !f.is_empty()
                {
                    all.push(kv("faces", json!(f.len())));
                }
                all.extend(why(&cmd)?);
                let mut merged: Pairs = Vec::new();
                for (k, v) in all {
                    match merged.iter_mut().find(|(x, _)| *x == k) {
                        Some(slot) => slot.1 = v,
                        None => merged.push((k, v)),
                    }
                }
                out.push(dict_value(merged));
            }
        }
        round_detail(row, nxt, self.decision_after(&g(row, "id")), out)
    }
}

/// Each node's `detail` from the records (in place).
pub fn attach(
    nodes: &mut Value,
    trace: &Value,
    check: &Value,
    repair: &Value,
    outputs: &Value,
) -> R<()> {
    let rows = Rows::new(trace)?;
    each(nodes, |n| {
        let kind = at(n, "kind")?;
        let build = at(n, "build")?;
        let row = if build.is_null() {
            None
        } else {
            rows.by(&py_str(&build)?).cloned()
        };
        let cfd = |row: &Value| m(&g(row, "cfd"));
        let detail = match (kind.as_str(), &row) {
            (Some("cad"), _) => cad_detail(trace, check)?,
            (Some("check"), _) => check_detail(check)?,
            (Some("repair"), _) => repair_detail(repair, n)?,
            (Some("export"), _) => {
                let own = m(&rows.by(&py_str(&build)?).cloned().unwrap_or_default());
                export_detail(outputs, &controls_of(&own)?)?
            }
            (_, None) => json!({}),
            (Some("surface"), Some(row)) => surface_detail(row, n)?,
            (Some("far_field"), Some(row)) => {
                let mut all = vec![kv(
                    "asked",
                    json!(asked(&controls_of(row)?, None, Some("far_field"))?),
                )];
                all.extend(picked(
                    &cfd(row),
                    &["box_mm", "patches", "flow", "openings", "fluid"],
                ));
                all.push(kv("steps", g(n, "steps")));
                present(all)
            }
            (Some("volume"), Some(row)) => volume_detail(row, n)?,
            (Some("layers"), Some(row)) => present(vec![
                kv(
                    "asked",
                    json!(asked(&controls_of(row)?, None, Some("layers"))?),
                ),
                kv("found", g(&m(&g(row, "numbers")), "layer_groups")),
                kv("cover_pct", g(&cfd(row), "layer_coverage_pct")),
                kv("built", g(row, "layers_built")),
                kv("top_jump", g(&cfd(row), "layer_top_jump")),
                kv("steps", g(n, "steps")),
            ]),
            (Some("quality"), Some(row)) => quality_detail(row, n)?,
            (Some("review"), Some(_)) => {
                let mut rounds = Vec::new();
                for (i, r) in rows.rows.iter().enumerate() {
                    let id = g(r, "id");
                    if truthy(&g(r, "review"))
                        || truthy(&g(r, "checklist"))
                        || rows.decision_after(&id).is_some_and(truthy)
                    {
                        rounds.push(rows.round_of(i)?);
                    }
                }
                present(vec![kv("rounds", json!(rounds))])
            }
            (Some("fix"), Some(row)) => {
                let i = rows
                    .rows
                    .iter()
                    .position(|r| equal(r, row))
                    .ok_or("ValueError: dict is not in list")?;
                let round = if i > 0 {
                    rows.round_of(i - 1)?
                } else {
                    Value::Null
                };
                present(vec![
                    kv("round", round),
                    kv("mesher", mesher(row)),
                    kv("steps", g(n, "steps")),
                ])
            }
            _ => json!({}),
        };
        if truthy(&detail) {
            set(n, "detail", detail)?;
        }
        Ok(())
    })
}

/// `n[key] = v` on a node.
pub fn set(n: &mut Value, key: &str, v: Value) -> R<()> {
    let kind = type_name(n);
    match n.as_object_mut() {
        Some(o) if kind == "dict" => {
            o.insert(key.into(), v);
            Ok(())
        }
        _ => Err(format!(
            "TypeError: '{kind}' object does not support item assignment"
        )),
    }
}

/// `f"{v}"`.
fn formatted(v: &Value) -> R<String> {
    py_str(v)
}

/// `key in refs`, for the refs a caller passes.
pub fn has(refs: &Value, key: &str) -> R<bool> {
    match type_name(refs) {
        _ if is_mapping(refs) => Ok(pairs(refs).iter().any(|(k, _)| k == key)),
        "str" => Ok(refs.as_str().is_some_and(|s| s.contains(key))),
        "list" | "tuple" | "set" => Ok(iterate(refs)?.iter().any(|v| v == key)),
        kind => Err(format!(
            "TypeError: argument of type '{kind}' is not iterable"
        )),
    }
}

/// `refs[key]`, once `key in refs`.
fn index(refs: &Value, key: &str) -> R<Value> {
    if is_mapping(refs) {
        return Ok(pairs(refs)
            .into_iter()
            .find(|(k, _)| k == key)
            .map(|(_, v)| v)
            .unwrap_or_default());
    }
    Err(match type_name(refs) {
        "str" => "TypeError: string indices must be integers, not 'str'".into(),
        "set" => "TypeError: 'set' object is not subscriptable".into(),
        kind => format!("TypeError: {kind} indices must be integers or slices, not str"),
    })
}

/// Each node's `views` (in place).
pub fn views(nodes: &mut Value, refs: &Value, live: bool, delivered: &Value) -> R<()> {
    if !truthy(refs) {
        return Ok(());
    }
    each(nodes, |n| {
        let is_kind = |n: &Value, owners: &[&str]| -> R<bool> {
            let kind = at(n, "kind")?;
            Ok(owners.iter().any(|o| kind == *o))
        };
        let mut got = Vec::new();
        for (view, owners) in VIEW_KINDS {
            if !has(refs, view)? || !is_kind(n, owners)? {
                continue;
            }
            if MESH_VIEWS.contains(&view)
                && (live || at(n, "status")? != "done" || !equal(&at(n, "build")?, delivered))
            {
                continue;
            }
            got.push(json!({"kind": view, "url": index(refs, view)?}));
        }
        if at(n, "status")? == "done" && truthy(&at(n, "build")?) {
            for (light, owners) in LIGHT_KINDS {
                if !is_mapping(refs) {
                    return Err(format!(
                        "AttributeError: '{}' object has no attribute 'get'",
                        type_name(refs)
                    ));
                }
                let key = format!("{light}@{}", formatted(&at(n, "build")?)?);
                let url = pairs(refs)
                    .into_iter()
                    .find(|(k, _)| *k == key)
                    .map(|(_, v)| v)
                    .unwrap_or_default();
                if truthy(&url) && is_kind(n, owners)? {
                    got.push(json!({"kind": light, "url": url}));
                }
            }
        }
        if !got.is_empty() {
            set(n, "views", json!(got))?;
        }
        Ok(())
    })
}

/// `for n in nodes`, each node given to `f`: a list's or tuple's own, any other iterable's items (copies: Python
/// cannot fill them either, and says so when it tries).
pub fn each(nodes: &mut Value, mut f: impl FnMut(&mut Value) -> R<()>) -> R<()> {
    let kind = type_name(nodes);
    let own = match nodes {
        Value::Array(a) if kind == "list" => Some(a),
        Value::Object(o) if kind == "tuple" => o.get_mut("$tuple").and_then(Value::as_array_mut),
        _ => None,
    };
    match own {
        Some(all) => all.iter_mut().try_for_each(f),
        None => {
            let all = iterate(nodes)
                .map_err(|_| format!("TypeError: '{kind}' object is not iterable"))?;
            all.into_iter().try_for_each(|mut n| f(&mut n))
        }
    }
}

/// Port of `attach_data`: `attach`, with the nodes it filled returned.
pub fn attach_data(
    nodes: &mut Value,
    trace: Value,
    check: Value,
    repair: Option<Value>,
    outputs: Option<Value>,
) -> Result<Value, String> {
    attach(
        nodes,
        &trace,
        &check,
        &repair.unwrap_or_default(),
        &outputs.unwrap_or_default(),
    )?;
    Ok(nodes.clone())
}

/// Port of `views_data`: `views`, with the nodes it filled returned.
pub fn views_data(
    nodes: &mut Value,
    refs: Option<Value>,
    live: bool,
    delivered: Option<Value>,
) -> Result<Value, String> {
    views(
        nodes,
        &refs.unwrap_or_default(),
        live,
        &delivered.unwrap_or_default(),
    )?;
    Ok(nodes.clone())
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn a_node_gets_what_its_records_hold() {
        let nodes = json!([{"id": "cad", "kind": "cad"}, {"id": "v", "kind": "volume", "build": "b1", "status": "done"}]);
        let trace = json!({"cad": {"bodies": 1, "faces": 48}, "builds": [{"id": "b1", "numbers": {"nodes": 9}, "tool": {"name": "gmsh"}}]});
        let check = json!({"facts": {"upload_name": "Part.STEP"}, "size_bytes": "2400"});
        let mut nodes = nodes;
        let got = attach_data(&mut nodes, trace, check, None, None).unwrap();
        assert_eq!(
            got[0]["detail"],
            json!({"file": "Part.STEP", "format": "step", "bytes": 2400, "counts": {"bodies": 1, "faces": 48}})
        );
        assert_eq!(
            got[1]["detail"],
            json!({"mesher": {"name": "gmsh"}, "nodes": 9})
        );
        assert_eq!(op_stage("layers"), "layers");
        assert_eq!(op_stage("anything"), "volume");
    }
}
