//! The Rust port of `src/meshpipeline/application/card_details.py`: every command a plan holds as the card's closed
//! lines (what each is, what it says, opened to its rows) and what one edit of a line does to the commands. Values
//! arrive as the bindings send Python's (`serde_json::Value` plus `$` markers) and every read keeps Python's errors.
//! What the module reads of others lives here too, as they spell it, so the card's form (card-form-edit-rs) takes it
//! from here: the card's settings (card_form's SETTINGS, place_words, _clean, _said_value), what each mesher carries
//! out (engineer/settable) and the engineer's own command tools (engineer/tools.COMMAND_TOOLS: their fields' types, choices and what is required).

#![forbid(unsafe_code)]

use card_form_base_rs::port::{
    SETTINGS, Table, WHOLE, clean, place, row_for, said_value, settable, table_rows,
};
use controls_rs::port::{
    Pairs, R, aim_of, alpha, holds, is_dict, join, latest_at, latest_of, length, line_count,
    no_attr, or_dict, pick, put, py_order, repr, starred, strip, text, text_or, text_or_empty,
    where_key, without,
};
use display_names_rs::port::{capitalize, lower, py_space};
use ground_plane_rs::port::{iterate, type_name};
use measured_setup_rs::port::float;
use num_bigint::BigInt;
use num_traits::Signed;
use serde_json::{Value, json};
use std::cmp::Ordering;
use std::sync::OnceLock;
use turn_rs::port::carry::{answer, call, point};
use turn_rs::port::dicts::items_of;
use turn_rs::port::dicts::{dict_value, hashable, py_dict};
use turn_rs::port::{at_or, commas, equal, general, items, py_int};
use user_notes_rs::port::py::{arg, get, is, subscript};
use vocabulary_rs::port::truthy;

// ================================================================================================
// the engineer's command tools (engineer/tools.COMMAND_TOOLS): each one's fields (their type, choices and the
// type of their items; the fields `sources` says), and the ones it requires

const TOOLS: &str = r#"["size",[["where",{"type":"array","items":{}}],["size_mm",{"type":"number"}],["sources",{"type":"object","properties":["size_mm"]}]],["where","size_mm","sources"]]
["graded_size",[["from",{"type":"array","items":{}}],["near_mm",{"type":"number"}],["far_mm",{"type":"number"}],["over_mm",{"type":"number"}],["within",{"type":"array","items":{"type":"string"}}],["sources",{"type":"object","properties":["near_mm","far_mm","over_mm"]}]],["from","near_mm","far_mm","over_mm","sources"]]
["expression_size",[["expression",{"type":"string"}],["within",{"type":"array","items":{"type":"string"}}],["sources",{"type":"object","properties":["expression"]}]],["expression","sources"]]
["auto_refinement",[["on",{"type":"boolean"}],["where",{"type":"array","items":{}}],["points_per_circle",{"type":"integer"}],["what",{"type":"array","items":{"type":"string","enum":["curvature","sharp_edges","thin"]}}],["elements_through_thickness",{"type":"integer"}],["sources",{"type":"object","properties":["points_per_circle","elements_through_thickness"]}]],["on"]]
["layers",[["where",{"type":"array","items":{}}],["count",{"type":"integer"}],["first_mm",{"type":"number"}],["growth",{"type":"number"}],["total_mm",{"type":"number"}],["builder",{"type":"string","enum":["auto","grown_on_wall","cell_by_cell"]}],["sources",{"type":"object","properties":["count","first_mm","growth","total_mm"]}]],["where","count"]]
["growth",[["rate",{"type":"number"}],["sources",{"type":"object","properties":["rate"]}]],["rate","sources"]]
["elements",[["kind",{"type":"string"}],["order",{"type":"integer","enum":[1,2]}]],["kind"]]
["quality_limits",[["max_non_ortho",{"type":"number"}],["max_skewness",{"type":"number"}],["max_aspect_ratio",{"type":"number"}],["min_quality",{"type":"number"}],["max_growth",{"type":"number"}],["sources",{"type":"object","properties":["max_non_ortho","max_skewness","max_aspect_ratio","min_quality","max_growth"]}]],["sources"]]
["count_target",[["elements",{"type":"integer"}],["sources",{"type":"object","properties":["elements"]}]],["elements","sources"]]
["flow",[["direction",{"type":"string","enum":["+x","-x","+y","-y","+z","-z"]}],["sources",{"type":"object","properties":["direction"]}]],["direction","sources"]]
["domain",[["upstream",{"type":"number"}],["downstream",{"type":"number"}],["sides",{"type":"number"}],["top",{"type":"number"}],["bottom",{"type":"number"}],["unit",{"type":"string","enum":["mm","lengths"]}],["far_cell_mm",{"type":"number"}],["split_box",{"type":"boolean"}],["sources",{"type":"object","properties":["upstream","downstream","sides","top","bottom","far_cell_mm"]}]],[]]
["ground",[["up",{"type":"string","enum":["+x","-x","+y","-y","+z","-z"]}],["on",{"type":"boolean"}],["sources",{"type":"object","properties":["up"]}]],[]]
["engine",[["engine",{"type":"string"}],["meaning",{"type":"string"}],["as_asked",{"type":"boolean"}]],["engine","meaning"]]
["optimise",[["method",{"type":"string","enum":["netgen","relocate","untangle","gmsh","straight_midsides","mmg","mend"]}],["passes",{"type":"integer"}]],["method"]]
["small_features",[["merge",{"type":"boolean"}],["size",{"type":"boolean"}],["width_mm",{"type":"number"}]],[]]
["structured",[["faces",{"type":"array","items":{"type":"string"}}],["parts",{"type":"array","items":{"type":"string"}}]],[]]
["exports",[["formats",{"type":"array","items":{"type":"string","enum":["unv"]}}]],["formats"]]
["group",[["name",{"type":"string"}],["faces",{"type":"array","items":{"type":"string"}}],["parts",{"type":"array","items":{"type":"string"}}]],["name"]]
["joints",[["how",{"type":"string","enum":["bonded","contact","tie"]}],["pairs",{"type":"array","items":{"type":"array"}}],["gap_mm",{"type":"number"}],["sources",{"type":"object","properties":["gap_mm"]}]],["how"]]
["volume_mesher",[["algorithm",{"type":"string","enum":["delaunay","hxt","frontal"]}],["why",{"type":"string"}]],["algorithm"]]
["mesh_faces_as_one",[["faces",{"type":"array","items":{"type":"string"}}],["even_so",{"type":"string"}]],["faces"]]"#;

/// One tool: its op, its fields with their schema, the ones it requires.
type Tool = (String, Vec<(String, Value)>, Vec<String>);

fn tools() -> &'static [Tool] {
    static ALL: OnceLock<Vec<Tool>> = OnceLock::new();
    ALL.get_or_init(|| {
        TOOLS
            .lines()
            .filter_map(|l| serde_json::from_str(l).ok())
            .collect()
    })
}

fn is_tool(op: &str) -> bool {
    tools().iter().any(|t| t.0 == op)
}

/// `_schema(op)`: (the tool's fields, the ones it requires); nothing for an op no tool makes.
fn schema(op: &str) -> (&'static [(String, Value)], &'static [String]) {
    tools()
        .iter()
        .find(|t| t.0 == op)
        .map_or((&[], &[]), |t| (t.1.as_slice(), t.2.as_slice()))
}

/// `_schema(op)[0].get(field) or {}`.
fn spec(op: &str, field: &str) -> Value {
    let props = schema(op).0;
    props
        .iter()
        .find(|(f, _)| f == field)
        .map_or_else(|| json!({}), |(_, s)| s.clone())
}

/// `spec.get("items", {}).get(key)`.
fn of_items(spec: &Value, key: &str) -> Value {
    spec.get("items")
        .and_then(|i| i.get(key))
        .cloned()
        .unwrap_or_default()
}

// ================================================================================================
// the module's own

const REASONS: [&str; 3] = ["sources", "why", "even_so"];
const PLACES: [&str; 6] = ["where", "from", "within", "faces", "parts", "pairs"];
const ELSEWHERE: [&str; 4] = ["quality_limits", "count_target", "exports", "engine"];
const SAID_WITH: [(&str, &str); 2] = [("domain", "unit"), ("domain", "bottom")];
const AUTO: &str = "Automatic";
const KIND_WORDS: &str = "graded_size|Fine zones\nexpression_size|Size formula\nsmall_features|Tiny features
structured|Structured mesh\ngroup|Named groups\noptimise|Shape pass\nauto_refinement|Refinement\ndomain|Far field
fix_spot|Spot fixes\nfix_wall|Wall fixes\nrework|Local changes\nscript|Opus's own script";
const FIELD_WORDS: &str = "near_mm|Size there\nfar_mm|Size away\nover_mm|Reach\nexpression|Size in mm\nhow|Joined
gap_mm|Gap closed\nfar_cell_mm|Cell size far out\nsplit_box|Own inlet and outlet\nsize|Own size\nbuilder|Method
merge|Merge\nwidth_mm|Narrower than\nwhat|Covers\ncode|Script";
const VALUE_WORDS: &str = "auto|Automatic\ntie|Tied\ncurvature|Curved faces\nthin|Thin walls";
const JOINED: &str = "bonded";
const LONG: usize = 60;

fn yes_no() -> Value {
    json!([{"value": true, "label": "Yes"}, {"value": false, "label": "No"}])
}

fn words_of(table: &'static str, key: &str) -> Option<&'static str> {
    row_for::<2>(table, key).map(|r| r[1])
}

/// `rowed`: whether the card's own rows, limits or files say this field of the command.
fn is_rowed(op: &str, field: &Value) -> bool {
    let f = field.as_str();
    ELSEWHERE.contains(&op)
        || SAID_WITH.iter().any(|(o, x)| *o == op && f == Some(x))
        || table_rows::<7>(SETTINGS).any(|v| v[3] == op && f == Some(v[4]))
}

/// `fields`: the settings of this kind of command shown here.
fn fields_of(op: &str) -> Vec<String> {
    let shown = |f: &&String| {
        !REASONS.contains(&f.as_str()) && !PLACES.contains(&f.as_str()) && !is_rowed(op, &json!(f))
    };
    schema(op)
        .0
        .iter()
        .map(|(f, _)| f)
        .filter(shown)
        .cloned()
        .collect()
}

/// `required`: the fields the mesher has no answer of its own for.
pub fn required_of(op: &str) -> Vec<String> {
    let mut out = schema(op).1.to_vec();
    if op == "ground" {
        out.push("up".into());
    }
    out
}

/// `_own_rows`: whether the card has rows of its own of this kind.
fn own_rows(op: &str) -> bool {
    table_rows::<7>(SETTINGS).any(|v| v[3] == op)
}

/// `shown`: whether a command has something to say here.
pub fn is_shown(c: &Value) -> R<bool> {
    let op = text_or_empty(&get(c, "op")?)?;
    if op.is_empty() || ELSEWHERE.contains(&op.as_str()) {
        return Ok(false);
    }
    if !own_rows(&op) {
        return Ok(true);
    }
    for f in fields_of(&op) {
        if !get(c, &f)?.is_null() {
            return Ok(true);
        }
    }
    Ok(false)
}

/// `used`: the fields of this command the mesher carries out; None when it does nothing with it.
fn used_by(table: Option<&Table>, op: &str) -> Option<Vec<String>> {
    if !is_tool(op) {
        return Some(Vec::new());
    }
    let t = table?;
    let whole = t.details.contains(&op);
    // (`table.details | table.stays`: a line that stays on the card though the mesher cannot make it)
    let lines = [&t.details[..], &t.stays[..]].concat();
    let mine: Vec<String> = fields_of(op)
        .into_iter()
        .filter(|f| whole || lines.contains(&format!("{op}.{f}").as_str()))
        .collect();
    (!mine.is_empty() || whole).then_some(mine)
}

/// `_row_used`: whether the mesher carries out any of the card's own rows of this kind.
fn row_used(table: Option<&Table>, op: &str) -> bool {
    table.is_some_and(|t| table_rows::<7>(SETTINGS).any(|v| v[3] == op && t.rows.contains(&v[0])))
}

// ------------------------------------------------------------------------------------------------ the words

fn human(name: &str) -> String {
    let name = name.strip_suffix("_mm").unwrap_or(name);
    capitalize(&strip(&name.replace('_', " ")))
}

fn kind_of(op: &str) -> String {
    words_of(KIND_WORDS, op).map_or_else(|| human(op), str::to_owned)
}

fn field_words(f: &str) -> String {
    words_of(FIELD_WORDS, f).map_or_else(|| human(f), str::to_owned)
}

fn value_words(v: &Value) -> R<String> {
    if let Some(s) = v.as_str() {
        let mut cs = s.chars();
        if cs.next().is_some_and(|c| c == '+' || c == '-') && alpha(cs.as_str()) {
            return Ok(s.replace('-', "\u{2212}"));
        }
    }
    let t = text(v)?;
    Ok(words_of(VALUE_WORDS, &t).map_or_else(|| human(&t), str::to_owned))
}

/// `_names`: (the places a command goes, those in the user's words).
fn names(c: &Value, about: &Value) -> R<(Value, Value)> {
    let parts = or_dict(get(about, "parts")?);
    let given = or_dict(get(about, "names")?);
    let op = get(c, "op")?;
    let said = |places: &Value| -> R<Value> {
        if is(&op, "rework") {
            return Ok(json!(""));
        }
        let all = match places {
            Value::Array(a) => a.clone(),
            _ => vec![places.clone()],
        };
        let mut named = json!("");
        if all.iter().all(Value::is_string) && !is(&op, "group") {
            let mut s: Vec<&str> = all.iter().filter_map(Value::as_str).collect();
            s.sort_by(|a, b| py_order(a, b));
            named = get(&given, &where_key(&json!(s))?)?;
        }
        if truthy(&named) {
            return Ok(named);
        }
        let mut shown = Vec::new();
        for w in all {
            shown.push(match w.as_str() {
                Some(s) if is_dict(&parts) => match items_of(&parts)
                    .unwrap_or_default()
                    .into_iter()
                    .find(|(k, _)| is(k, s))
                {
                    Some((_, x)) => x,
                    None => w,
                },
                Some(_) => return Err(no_attr(&parts, "get")),
                None => w,
            });
        }
        place(&Value::Array(shown), &Value::Null)
    };
    let mut first = Vec::new();
    for k in PLACES {
        if k != "within" && k != "pairs" && truthy(&get(c, k)?) {
            first.push(subscript(c, &json!(k))?);
        }
    }
    let flat: Vec<Value> = first
        .iter()
        .flat_map(|p| match p {
            Value::Array(a) => a.clone(),
            _ => vec![p.clone()],
        })
        .collect();
    let within = get(c, "within")?;
    let inside = if truthy(&within) {
        said(&within)?
    } else {
        json!("")
    };
    let mut out = Vec::new();
    for p in &first {
        let x = said(p)?;
        if truthy(&x) {
            out.push(x);
        }
    }
    let out = join(", ", &out)?;
    let place = match (out.is_empty(), truthy(&inside)) {
        (false, true) => json!(format!("{out} in {}", text(&inside)?)),
        (false, false) => json!(out),
        (true, _) => inside,
    };
    let wh = if flat.is_empty() {
        Value::Array(items(&within)?)
    } else {
        Value::Array(flat)
    };
    Ok((wh, place))
}

// ------------------------------------------------------------------------------------------------ the rows

/// `_row`: one row of a command's field (`member`: one of the things a list field covers).
fn row(
    at: &str,
    op: &str,
    field: &str,
    value: Value,
    label: &str,
    needed: bool,
    member: &str,
) -> R<Value> {
    let spec = spec(op, field);
    let (kind, choices) = (spec["type"].as_str().unwrap_or_default(), &spec["enum"]);
    let dot = pick(member.is_empty(), String::new(), format!(".{member}"));
    let label = pick(label.is_empty(), field_words(field), label.to_owned());
    let mut out = json!({"id": format!("{at}.{field}{dot}"), "stage": kind_of(op), "key": format!("{op}.{field}"),
                         "label": label, "editable": true, "unit": ""});
    let mut set = |k: &str, v: Value| out[k] = v;
    if !member.is_empty() {
        set(
            "label",
            json!(format!("{label} {}", lower(&value_words(&json!(member))?))),
        );
        set("value", value);
        set("allowed", yes_no());
    } else if truthy(choices) || kind == "boolean" {
        let mut all = Vec::new();
        for v in choices.as_array().into_iter().flatten() {
            all.push(json!({"value": v, "label": value_words(v)?}));
        }
        let all = pick(all.is_empty(), yes_no(), Value::Array(all));
        let own = all
            .as_array()
            .into_iter()
            .flatten()
            .find(|c| is(&c["label"], AUTO));
        let own = own.map(|c| c["value"].clone()).unwrap_or_default();
        let auto = (!needed && !truthy(&own)).then(|| json!({"value": "", "label": AUTO}));
        set(
            "value",
            pick(value.is_null(), pick(truthy(&own), own, json!("")), value),
        );
        set(
            "allowed",
            Value::Array(
                auto.into_iter()
                    .chain(all.as_array().cloned().unwrap_or_default())
                    .collect(),
            ),
        );
    } else if kind == "number" || kind == "integer" {
        set("value", clean(&value));
        set("unit", json!(pick(field.ends_with("_mm"), "mm", "")));
        set(
            "range",
            pick(
                kind == "integer",
                json!({"min": 1, "whole": true}),
                json!({"gt": 0}),
            ),
        );
    } else {
        set(
            "value",
            pick(value.is_null(), Value::Null, json!(text(&value)?)),
        );
    }
    Ok(out)
}

/// `_rows`: a command's rows, of the fields `only`.
fn rows_of(at: &str, c: &Value, only: &[String]) -> R<Vec<Value>> {
    let op = text(&subscript(c, &json!("op"))?)?;
    let mut out = Vec::new();
    for f in only {
        let spec = spec(&op, f);
        let members = of_items(&spec, "enum")
            .as_array()
            .cloned()
            .filter(|m| is(&spec["type"], "array") && !m.is_empty());
        let (Some(members), had) = (members, get(c, f)?) else {
            out.push(row(
                at,
                &op,
                f,
                get(c, f)?,
                "",
                required_of(&op).contains(f),
                "",
            )?);
            continue;
        };
        let have = pick(had.is_null(), Ok(members.clone()), iterate(&had))?;
        for m in &members {
            out.push(row(
                at,
                &op,
                f,
                json!(have.iter().any(|h| equal(h, m))),
                "",
                false,
                &text(m)?,
            )?);
        }
    }
    Ok(out)
}

/// `_untooled`: what a command no setting tool makes says, read only.
fn untooled(at: &str, c: &Value) -> R<Vec<Value>> {
    let skip = [
        ["op", "id", "note", "warnings"].as_slice(),
        &REASONS,
        &PLACES,
    ]
    .concat();
    let op = subscript(c, &json!("op"))?;
    let mut out = Vec::new();
    for (f, v) in items_of(c).ok_or_else(|| no_attr(c, "items"))? {
        let listed = matches!(type_name(&v), "dict" | "list");
        if skip.iter().any(|s| is(&f, s)) || listed || v.is_null() || is(&v, "") {
            continue;
        }
        let name = f.as_str().ok_or_else(|| no_attr(&f, "removesuffix"))?;
        let txt = pick(
            name == "code",
            format!("{} lines", line_count(&text(&v)?)),
            text(&v)?,
        );
        let short = if txt.chars().count() <= LONG {
            txt
        } else {
            let cut: String = txt.chars().take(LONG - 1).collect();
            format!("{}\u{2026}", cut.trim_end_matches(py_space))
        };
        out.push(
            json!({"id": format!("{at}.{name}"), "stage": kind_of(&text(&op)?),
            "key": format!("{}.{name}", text(&op)?), "label": field_words(name), "value": short,
            "unit": pick(name.ends_with("_mm"), "mm", ""), "editable": false}),
        );
    }
    Ok(out)
}

/// `_says`: a row in a closed line (one this module made); "" for one that is not set.
fn says(row: &Value) -> R<String> {
    let (v, label) = (
        &row["value"],
        lower(row["label"].as_str().unwrap_or_default()),
    );
    if v.is_null() || is(v, "") {
        return Ok(String::new());
    }
    let chosen = row["allowed"].as_array().into_iter().flatten();
    if let Some(a) = chosen
        .into_iter()
        .find(|a| equal(&a["value"], v) && type_name(&a["value"]) == type_name(v))
    {
        let shown = text(&a["label"])?;
        return Ok(pick(
            v.is_string(),
            shown.clone(),
            format!("{label} {}", lower(&shown)),
        ));
    }
    match v.as_str() {
        Some(s) => Ok(s.to_owned()),
        None => Ok(format!(
            "{label} {}",
            said_value(v, row["unit"].as_str().unwrap_or_default())?
        )),
    }
}

/// `_item`: one command's item of its line.
pub fn item_of(c: &Value, about: &Value, only: &[String]) -> R<Value> {
    let op = text(&subscript(c, &json!("op"))?)?;
    let at = id_of(c)?;
    let (wh, place) = names(c, about)?;
    let rows = if is_tool(&op) {
        rows_of(&at, c, only)?
    } else {
        untooled(&at, c)?
    };
    Ok(json!({"id": at, "place": place, "where": wh, "rows": rows, "removable": !own_rows(&op)}))
}

/// `lines`: (the card's closed lines with what is in each, what is set that this mesher does nothing with).
pub fn lines_in(
    commands: &[Value],
    about: &Value,
    table: Option<&Table>,
) -> R<(Vec<Value>, Vec<String>)> {
    let about = or_dict(about.clone());
    let (mut out, mut unused) = (Vec::new(), Vec::new());
    let mut order: Vec<String> = tools().iter().map(|t| t.0.clone()).collect();
    for c in commands {
        order.push(text(&get(c, "op")?)?);
    }
    let mut seen = Vec::new();
    for op in order {
        if seen.contains(&op) {
            continue;
        }
        seen.push(op.clone());
        let mut mine = Vec::new();
        for c in latest_of(&Value::Array(commands.to_vec()))? {
            if is(&get(&c, "op")?, &op) && is_shown(&c)? {
                mine.push(c);
            }
        }
        let only = used_by(table, &op);
        for c in mine.iter().filter(|_| is_tool(&op)) {
            let name = text_or_empty(&get(c, "name")?)?;
            let place = if name.is_empty() {
                names(c, &about)?.1
            } else {
                json!(name)
            };
            let kind = kind_of(&op);
            let mut rest = Vec::new();
            for f in fields_of(&op) {
                if !get(c, &f)?.is_null() && !only.as_ref().is_some_and(|o| o.contains(&f)) {
                    rest.push(f);
                }
            }
            let words = if own_rows(&op) && (only.is_some() || row_used(table, &op)) {
                rest.iter()
                    .map(|f| format!("{kind} {}", lower(&field_words(f))))
                    .collect()
            } else {
                let mut said = false;
                for (f, _) in items_of(c).unwrap_or_default() {
                    said = said
                        || is_rowed(&op, &f) && !get(c, f.as_str().unwrap_or_default())?.is_null();
                }
                pick(only.is_none() && !said, vec![kind], Vec::new())
            };
            for w in words {
                let there = truthy(&place) && !is(&place, WHOLE);
                unused.push(pick(there, format!("{w} on {}", text(&place)?), w));
            }
        }
        let Some(only) = only else { continue };
        let (items, others) = if pairs(&op) {
            joined(&op, &mine, &about, &only)?
        } else {
            let mut items = Vec::new();
            for c in &mine {
                let i = item_of(c, &about, &only)?;
                if truthy(&i["rows"]) || truthy(&i["removable"]) {
                    items.push(i);
                }
            }
            (items, Vec::new())
        };
        if !items.is_empty() {
            let add = match (others.is_empty(), op.as_str()) {
                (true, _) => "",
                (false, "joints") => "One pair",
                (false, _) => "One more",
            };
            out.push(
                json!({"id": op, "label": kind_of(&op), "says": line(&op, &items)?, "items": items,
                            "others": others, "add": add}),
            );
        }
    }
    Ok((out, unused))
}

/// `_line`: what a closed line says (of the items this module made).
fn line(op: &str, items: &[Value]) -> R<String> {
    let rows = |i: &Value| i["rows"].as_array().cloned().unwrap_or_default();
    let said_of = |i: &Value| -> R<String> {
        let all: R<Vec<String>> = rows(i).iter().map(says).collect();
        Ok(all?
            .into_iter()
            .filter(|x| !x.is_empty())
            .collect::<Vec<_>>()
            .join(", "))
    };
    if pairs(op) {
        let how: Vec<Value> = items
            .iter()
            .flat_map(rows)
            .filter(|r| is(&r["key"], &format!("{op}.how")))
            .collect();
        let rest = how.first().ok_or("IndexError: list index out of range")?;
        let mut count: Vec<(String, usize)> = Vec::new();
        for r in how
            .iter()
            .skip(1)
            .filter(|r| !equal(&r["value"], &rest["value"]))
        {
            let k = says(r)?;
            match count.iter_mut().find(|(x, _)| *x == k) {
                Some(slot) => slot.1 += 1,
                None => count.push((k, 1)),
            }
        }
        let mut all: Vec<String> = count
            .iter()
            .map(|(k, n)| format!("{k} on {n} {}", pick(*n == 1, "pair", "pairs")))
            .collect();
        all.push(format!(
            "{}{}",
            says(rest)?,
            pick(count.is_empty(), " where parts meet", " elsewhere")
        ));
        return Ok(all.join(", "));
    }
    if let [one] = items {
        let (said, place) = (json!(said_of(one)?), one["place"].clone());
        let both = pick(
            fields_of(op).iter().any(|f| f == "name"),
            [said.clone(), place.clone()],
            [place, said],
        );
        return join(
            " \u{b7} ",
            &both.into_iter().filter(truthy).collect::<Vec<_>>(),
        );
    }
    let mut named = Vec::new();
    for i in items {
        let name = rows(i)
            .into_iter()
            .find(|r| is(&r["key"], &format!("{op}.name")));
        let mut name = match name {
            Some(r) => json!(text(&r["value"])?),
            None => json!(""),
        };
        if !truthy(&name) {
            name = i["place"].clone();
        }
        if !truthy(&name) {
            name = json!(said_of(i)?);
        }
        named.push(name);
    }
    join(", ", &named.into_iter().filter(truthy).collect::<Vec<_>>())
}

// ------------------------------------------------------------------------------------------------ pairs of parts

/// `_pairs`: whether the command goes on pairs of parts.
fn pairs(op: &str) -> bool {
    is(&of_items(&spec(op, "pairs"), "type"), "array")
}

/// `_pair`: a pair of parts, the shorter name first.
fn pair(p: &Value) -> R<(String, String)> {
    let (a, b) = (
        text(&subscript(p, &json!(0))?)?,
        text(&subscript(p, &json!(1))?)?,
    );
    Ok(if by_len(&b) < by_len(&a) {
        (b, a)
    } else {
        (a, b)
    })
}

/// `(len(x), x)`: a name's place among names sorted the shorter first.
fn by_len(x: &str) -> (usize, Vec<u32>) {
    (x.chars().count(), x.chars().map(point).collect())
}

fn pair_value(p: &(String, String)) -> Value {
    json!([p.0, p.1])
}

/// `_in_force`: (the command on every other pair, each named pair -> its command), as indices.
/// Each named pair with the index of its command.
type Own = Vec<((String, String), usize)>;

fn in_force(commands: &[Value]) -> R<(Option<usize>, Own)> {
    let (mut rest, mut own) = (None, Vec::new());
    for (i, c) in commands.iter().enumerate() {
        let ps = get(c, "pairs")?;
        if !truthy(&ps) {
            (rest, own) = (Some(i), Vec::new());
        }
        for p in items(&ps)? {
            let k = pair(&p)?;
            match own.iter_mut().find(|(x, _)| *x == k) {
                Some(slot) => slot.1 = i,
                None => own.push((k, i)),
            }
        }
    }
    Ok((rest, own))
}

/// `_joined`: how the parts are joined, pair by pair: (the items, the pairs that have no command of their own).
fn joined(op: &str, mine: &[Value], about: &Value, only: &[String]) -> R<(Vec<Value>, Vec<Value>)> {
    let (rest, own) = in_force(mine)?;
    let mut meets = Vec::new();
    for p in items(&get(about, "meets")?)? {
        meets.push(pair(&p)?);
    }
    if mine.is_empty() && meets.is_empty() {
        return Ok((Vec::new(), Vec::new()));
    }
    let names = or_dict(get(about, "parts")?);
    let more: Vec<&String> = only.iter().filter(|f| *f != "how").collect();
    let base = match rest {
        Some(i) => dict_value(py_dict(&Some(mine[i].clone()))?),
        None => json!({"op": op, "how": JOINED}),
    };
    let item = |p: Option<&(String, String)>, c: &Value, label: &str| -> R<Value> {
        let at = format!(
            "{op}:{}",
            p.map_or_else(|| "*".to_owned(), |p| format!("{}+{}", p.0, p.1))
        );
        let mut rows = vec![row(&at, op, "how", get(c, "how")?, label, true, "")?];
        for f in &more {
            rows.push(row(&at, op, f, get(c, f)?, "", false, "")?);
        }
        let removable = p.is_some_and(|p| own.iter().any(|(k, _)| k == p));
        let wh = p.map_or_else(|| json!([]), pair_value);
        Ok(json!({"id": at, "place": "", "where": wh, "removable": removable, "rows": rows}))
    };
    let named = |p: &(String, String)| -> R<String> {
        let one = |x: &String| -> R<String> { text_or(&get(&names, x)?, x) };
        Ok(format!("{} + {}", one(&p.0)?, one(&p.1)?))
    };
    let first = pick(own.is_empty(), "Every pair that meets", "Every other pair");
    let mut items = vec![item(None, &base, first)?];
    for (p, i) in &own {
        items.push(item(Some(p), &mine[*i], &named(p)?)?);
    }
    let mut others = Vec::new();
    let mut seen: Vec<&(String, String)> = Vec::new();
    for p in &meets {
        if seen.contains(&p) {
            continue;
        }
        seen.push(p);
        if !own.iter().any(|(k, _)| k == p) {
            others.push(item(Some(p), &base, &named(p)?)?);
        }
    }
    Ok((items, others))
}

// ------------------------------------------------------------------------------------------------ an edit

/// `_id`: a command's id on the card.
pub fn id_of(c: &Value) -> R<String> {
    Ok(format!("{}:{}", text(&get(c, "op")?)?, aim_of(c)?))
}

/// `target`: (the line, the item, the row or None for the item itself) with this id on the form.
pub fn target_in(form: &Value, row_id: &str) -> R<Option<(Value, Value, Value)>> {
    for d in items(&get(form, "details")?)? {
        for i in items_and_others(&d)? {
            if is(&subscript(&i, &json!("id"))?, row_id) {
                return Ok(Some((d, i, Value::Null)));
            }
            for r in iterate(&subscript(&i, &json!("rows"))?)? {
                if is(&subscript(&r, &json!("id"))?, row_id) {
                    return Ok(Some((d, i, r)));
                }
            }
        }
    }
    Ok(None)
}

/// `[*d["items"], *(d.get("others") or [])]`.
fn items_and_others(d: &Value) -> R<Vec<Value>> {
    let mut all = starred(&subscript(d, &json!("items"))?)?;
    let others = get(d, "others")?;
    if truthy(&others) {
        all.extend(starred(&others)?);
    }
    Ok(all)
}

/// `named`: what an edit of this item names, for the Save log.
pub fn named_in(form: &Value, item: &Value, op: &str) -> R<Value> {
    if pairs(op) {
        let wh = subscript(item, &json!("where"))?;
        let mut out = vec![(json!("op"), json!(op))];
        if truthy(&wh) {
            out.push((json!("pairs"), json!([iterate(&wh)?])));
        }
        return Ok(dict_value(out));
    }
    for c in latest_of(&get(form, "commands")?)? {
        let cid = id_of(&c)?;
        get(item, "now")?;
        let id = subscript(item, &json!("id"))?;
        let now = items_of(item)
            .unwrap_or_default()
            .into_iter()
            .find(|(k, _)| is(k, "now"))
            .map_or(id, |(_, v)| v);
        if is(&now, &cid) {
            return Ok(dict_value(without(
                &c,
                &["id", "sources", "note", "warnings"],
            )?));
        }
    }
    Err("StopIteration: ".into())
}

/// `moved`: the item's command as an edit left it, for the next edit of the same Save.
pub fn moved_in(item: &mut Value, op: &str, come: &Value) -> R<()> {
    if !truthy(come) || pairs(op) {
        return Ok(());
    }
    let id = id_of(&subscript(come, &json!(-1))?)?;
    let mut all = items_of(item).ok_or_else(|| match type_name(item) {
        "list" => "TypeError: list indices must be integers or slices, not str".to_owned(),
        t => format!("TypeError: '{t}' object does not support item assignment"),
    })?;
    put(&mut all, "now", json!(id));
    *item = dict_value(all);
    Ok(())
}

/// `change`: one edit of a line on the commands: (the commands that go, the ones that come).
pub fn change_in(controls: &Value, edit: &Value, src: &Value) -> R<(Vec<Value>, Vec<Value>)> {
    let of = dict_value(py_dict(&Some(get(edit, "of")?))?);
    let field = text_or_empty(&get(edit, "field")?)?;
    let mut value = get(edit, "value")?;
    let op = text_or_empty(&get(&of, "op")?)?;
    let mut same = Vec::new();
    for c in &iterate(controls)? {
        if is(&get(c, "op")?, &op) {
            same.push(c.clone());
        }
    }
    let removes = is(&get(edit, "op")?, "remove_detail");
    if pairs(&op) {
        return change_pairs(
            &op,
            &same,
            &of,
            pick(removes, None, Some((&field, value))),
            src,
        );
    }
    let mut was = Vec::new();
    for c in &same {
        if aim_of(c)? == aim_of(&of)? {
            was.push(c.clone());
        }
    }
    if removes {
        return Ok((was, Vec::new()));
    }
    let Some(last) = was.last().cloned() else {
        return Ok((Vec::new(), Vec::new()));
    };
    let member = get(edit, "member")?;
    if truthy(&member) {
        let spec = schema(&op)
            .0
            .iter()
            .find(|(f, _)| *f == field)
            .map(|(_, s)| s);
        let spec =
            spec.ok_or_else(|| format!("KeyError: {}", repr(&json!(field)).unwrap_or_default()))?;
        let members = spec.get("items").ok_or("KeyError: 'items'")?;
        let members = members.get("enum").ok_or("KeyError: 'enum'")?;
        let had = get(&last, &field)?;
        let had = pick(truthy(&had), had, members.clone());
        let mut kept = Vec::new();
        for m in iterate(members)? {
            let on = if equal(&m, &member) {
                truthy(&value)
            } else {
                holds(&had, &m)?
            };
            if on {
                kept.push(m);
            }
        }
        value = Value::Array(kept);
    }
    Ok((was, vec![set_field(&last, &field, value, src)?]))
}

/// `_set`: the command with the field set (taken off when empty), the source kept beside it.
fn set_field(c: &Value, field: &str, value: Value, src: &Value) -> R<Value> {
    let mut new = without(c, &["id", "note", "warnings"])?;
    let had = new
        .iter()
        .find(|(k, _)| is(k, "sources"))
        .map(|(_, v)| v.clone());
    let mut sources = py_dict(&had)?;
    if value.is_null() || is(&value, "") || value == json!([]) {
        new.retain(|(k, _)| !is(k, field));
        sources.retain(|(k, _)| !is(k, field));
    } else {
        put(&mut new, field, value);
        let op = text(&subscript(c, &json!("op"))?)?;
        let said = spec(&op, "sources")
            .get("properties")
            .cloned()
            .unwrap_or_default();
        if said
            .as_array()
            .is_some_and(|a| a.iter().any(|f| is(f, field)))
        {
            put(&mut sources, field, dict_value(dict_of(src)?));
        }
    }
    new.retain(|(k, _)| !is(k, "sources"));
    if !sources.is_empty() {
        new.push((json!("sources"), dict_value(sources)));
    }
    Ok(dict_value(new))
}

/// `_change_pairs`: `to` is (the field, its value); None: the pair is joined as every other is.
fn change_pairs(
    op: &str,
    same: &[Value],
    of: &Value,
    to: Option<(&String, Value)>,
    src: &Value,
) -> R<(Vec<Value>, Vec<Value>)> {
    let (rest, own) = in_force(same)?;
    let base = rest.map_or_else(|| json!({"op": op, "how": JOINED}), |i| same[i].clone());
    let named = get(of, "pairs")?;
    if truthy(&named) {
        let p = pair(&subscript(&subscript(of, &json!("pairs"))?, &json!(0))?)?;
        let mut new = Vec::new();
        if let Some((field, value)) = to {
            let from = own
                .iter()
                .find(|(k, _)| *k == p)
                .map_or(&base, |(_, i)| &same[*i]);
            let mut c = items_of(from).ok_or_else(|| {
                format!("TypeError: '{}' object is not a mapping", type_name(from))
            })?;
            put(&mut c, "pairs", json!([pair_value(&p)]));
            new.push(set_field(&dict_value(c), field, value, src)?);
        }
        let (mut gone, mut kept) = (Vec::new(), Vec::new());
        for c in same {
            let mut hit = false;
            for q in items(&get(c, "pairs")?)? {
                if pair(&q)? == p {
                    hit = true;
                    break;
                }
            }
            if hit {
                gone.push(c.clone());
            }
        }
        for c in &gone {
            let mut left = Vec::new();
            for q in iterate(&subscript(c, &json!("pairs"))?)? {
                if pair(&q)? != p {
                    left.push(q);
                }
            }
            if !left.is_empty() {
                let mut d = without(c, &["id", "note", "warnings"])?;
                put(&mut d, "pairs", Value::Array(left));
                kept.push(dict_value(d));
            }
        }
        kept.extend(new);
        return Ok((gone, kept));
    }
    let Some((field, value)) = to else {
        return Ok((Vec::new(), Vec::new()));
    };
    let mut theirs_all = Vec::new();
    for i in latest_at(same)? {
        let ps = get(&same[i], "pairs")?;
        if !truthy(&ps) {
            continue;
        }
        let mut theirs = false;
        for q in iterate(&ps)? {
            let k = pair(&q)?;
            if own.iter().any(|(x, j)| *x == k && *j == i) {
                theirs = true;
                break;
            }
        }
        if theirs {
            theirs_all.push(i);
        }
    }
    let mut come = vec![set_field(&base, field, value, src)?];
    for i in theirs_all {
        come.push(dict_value(without(&same[i], &["id", "note", "warnings"])?));
    }
    Ok((same.to_vec(), come))
}

/// `about`: what the lines need of the part: the parts' own names, and which of them meet.
pub fn about_of(facts: &Value, names: &Value) -> R<Value> {
    let facts = pick(is_dict(facts), facts.clone(), json!({}));
    let mut parts: Pairs = Vec::new();
    for p in items(&get(&facts, "parts")?)? {
        if is_dict(&p) && truthy(&get(&p, "id")?) && truthy(&get(&p, "name")?) {
            let id = text(&subscript(&p, &json!("id"))?)?;
            let name = text(&subscript(&p, &json!("name"))?)?;
            let last = name
                .rsplit_once('/')
                .map_or(name.as_str(), |(_, b)| b)
                .to_owned();
            put(&mut parts, &id, json!(last));
        }
    }
    let once: Pairs = parts
        .iter()
        .filter(|(_, v)| parts.iter().filter(|(_, w)| w == v).count() == 1)
        .cloned()
        .collect();
    let mut meets: Vec<(String, String)> = Vec::new();
    for f in items(&get(&facts, "faces")?)? {
        if !is_dict(&f) {
            continue;
        }
        let ps = get(&f, "parts")?;
        let n = if truthy(&ps) { length(&ps)? } else { 0 };
        if n == 2 {
            let p = pair(&subscript(&f, &json!("parts"))?)?;
            if !meets.contains(&p) {
                meets.push(p);
            }
        }
    }
    let names = dict_value(dict_of(names)?);
    meets.sort_by_key(|p| [by_len(&p.0), by_len(&p.1)]);
    let meets: Vec<Value> = meets.iter().map(pair_value).collect();
    Ok(json!({"parts": dict_value(once), "names": names, "meets": meets}))
}

/// `dict(v)`: Python's TypeError for what is neither a mapping nor iterable.
fn dict_of(v: &Value) -> R<Pairs> {
    match v {
        Value::Null | Value::Bool(_) | Value::Number(_) => Err(format!(
            "TypeError: '{}' object is not iterable",
            type_name(v)
        )),
        _ => py_dict(&Some(v.clone())),
    }
}

/// `in_words`: whether a saved edit is one the plan's own sentence can speak of without a number.
pub fn said_in_words(op: &Value) -> R<bool> {
    let name = get(op, "op")?;
    if ["remove_detail", "remove_local_size", "remove_limit"]
        .iter()
        .any(|w| is(&name, w))
    {
        return Ok(true);
    }
    if !(is(&name, "set") || is(&name, "set_detail")) {
        return Ok(false);
    }
    let v = get(op, "value")?;
    Ok(matches!(type_name(&v), "str" | "bool")
        || text_or_empty(&get(op, "key")?)?.starts_with("part."))
}

/// `rows`: every row inside the form's closed lines, the ones offered under them too.
pub fn rows_in(form: &Value) -> R<Vec<Value>> {
    let mut out = Vec::new();
    for d in items(&get(form, "details")?)? {
        for i in items_and_others(&d)? {
            out.extend(iterate(&subscript(&i, &json!("rows"))?)?);
        }
    }
    Ok(out)
}

// ================================================================================================
// the exports

/// An export's body, with Python's lone surrogates carried in and out.
fn go(f: impl FnOnce() -> R<Value>) -> R<Value> {
    let _call = call();
    answer(f())
}

/// Port of `rowed` (`src/meshpipeline/application/card_details.py:61`).
pub fn rowed(op: String, field: String) -> Result<bool, String> {
    Ok(is_rowed(&op, &json!(field)))
}

/// Port of `fields` (`src/meshpipeline/application/card_details.py:67`).
pub fn fields(op: Value) -> Result<Vec<String>, String> {
    match op.as_str() {
        Some(o) => Ok(fields_of(o)),
        None => hashable(&op).map(|()| Vec::new()),
    }
}

/// Port of `required` (`src/meshpipeline/application/card_details.py:72`).
pub fn required(op: String) -> Result<Vec<String>, String> {
    Ok(required_of(&op))
}

/// `member`: whether the row is one of the things a setting covers, not the setting.
pub fn is_member(row: &Value) -> R<bool> {
    let key = text(&subscript(row, &json!("key"))?)?;
    let (op, field) = key
        .split_once('.')
        .ok_or("ValueError: not enough values to unpack (expected 2, got 1)")?;
    Ok(truthy(&of_items(&spec(op, field), "enum")))
}

/// Port of `member` (`src/meshpipeline/application/card_details.py:77`).
pub fn member(row: Value) -> Result<bool, String> {
    go(|| Ok(json!(is_member(&arg(Some(row))?)?))).map(|v| truthy(&v))
}

/// Port of `shown` (`src/meshpipeline/application/card_details.py:88`).
pub fn shown(c: Value) -> Result<bool, String> {
    go(|| Ok(json!(is_shown(&arg(Some(c))?)?))).map(|v| truthy(&v))
}

/// Port of `kind_words` (`src/meshpipeline/application/card_details.py:115`).
pub fn kind_words(op: String) -> Result<String, String> {
    Ok(kind_of(&op))
}

/// Port of `lines_of` (`src/meshpipeline/application/card_details.py:239`).
pub fn lines_of(
    commands: Value,
    about: Option<Value>,
    engine: String,
    flow: String,
) -> Result<Value, String> {
    go(|| {
        let all = iterate(&arg(Some(commands))?)?;
        let (out, unused) = lines_in(&all, &arg(about)?, settable(&engine, &flow).as_ref())?;
        Ok(json!({"$tuple": [out, unused]}))
    })
}

/// Port of `target` (`src/meshpipeline/application/card_details.py:320`).
pub fn target(form: Value, row_id: String) -> Result<Option<Value>, String> {
    let got = go(|| {
        Ok(target_in(&arg(Some(form))?, &row_id)?
            .map_or(Value::Null, |(d, i, r)| json!({"$tuple": [d, i, r]})))
    })?;
    Ok(pick(got.is_null(), None, Some(got)))
}

/// Port of `named` (`src/meshpipeline/application/card_details.py:332`).
pub fn named(form: Value, item: Value, op: String) -> Result<Value, String> {
    go(|| named_in(&arg(Some(form))?, &arg(Some(item))?, &op))
}

/// Port of `moved_item` (`src/meshpipeline/application/card_details.py:348`).
pub fn moved_item(item: &mut Value, op: String, come: Value) -> Result<Value, String> {
    let mut held = Value::Null;
    let got = go(|| {
        held = arg(Some(item.clone()))?;
        moved_in(&mut held, &op, &arg(Some(come))?)?;
        Ok(held.clone())
    })?;
    *item = got.clone();
    Ok(got)
}

/// Port of `change` (`src/meshpipeline/application/card_details.py:354`).
pub fn change(controls: Value, edit: Value, src: Value) -> Result<Value, String> {
    go(|| {
        let controls = arg(Some(controls))?;
        let (gone, come) = change_in(&controls, &arg(Some(edit))?, &arg(Some(src))?)?;
        Ok(json!({"$tuple": [gone, come]}))
    })
}

/// Port of `about` (`src/meshpipeline/application/card_details.py:410`).
pub fn about(facts: Value, names: Value) -> Result<Value, String> {
    go(|| about_of(&arg(Some(facts))?, &arg(Some(names))?))
}

/// Port of `in_words` (`src/meshpipeline/application/card_details.py:420`).
pub fn in_words(op: Value) -> Result<bool, String> {
    go(|| Ok(json!(said_in_words(&arg(Some(op))?)?))).map(|v| truthy(&v))
}

/// Port of `rows` (`src/meshpipeline/application/card_details.py:428`).
pub fn rows(form: Value) -> Result<Vec<Value>, String> {
    let got = go(|| Ok(Value::Array(rows_in(&arg(Some(form))?)?)))?;
    Ok(got.as_array().cloned().unwrap_or_default())
}
