//! `check` and `_check`: the model's answer checked against the user's words (NOTE-7..14).

use serde_json::{Map, Value, json};

use super::rules::{
    R, counts, counts_before, dict, empty_set, f, g, in_quote, kind_by_words, kind_in,
    kind_row_words, kind_said, left_over, limit_said, locate, measure, mesh_words_rx, norm,
    notes_unit, nothing, num, numbers, own, prefers, py_str, quoted, replaced, repr, short,
    size_words, squash, strictness_applied, text_of, truthy, unit_beside, unit_mm, unmarked,
};
use super::text::{first, words};
use crate::rx;

/// `_rows_of`: the dicts of a list the answer holds under `key`; TypeError for anything else there.
pub fn rows_of(raw: &Value, key: &str) -> R<Vec<Value>> {
    match super::rules::get(raw, key) {
        Value::Null => Ok(Vec::new()),
        Value::Array(a) => Ok(a.iter().filter(|x| dict(x).is_some()).cloned().collect()),
        _ => Err(format!("TypeError: {key} is not a list")),
    }
}

/// `str(e.get(key) or "")`.
pub fn sv(e: &Value, key: &str) -> R<String> {
    text_of(super::rules::get(e, key))
}

/// `" ".join(str(e.get(key) or "").split())[:n]`.
pub fn line_of(e: &Value, key: &str, n: usize) -> R<String> {
    Ok(first(&words(&sv(e, key)?).join(" "), n).to_owned())
}

/// `str(x).strip().lower()` of `str(e.get(key) or default)`.
fn lowered(e: &Value, key: &str, default: &str) -> R<String> {
    let v = super::rules::get(e, key);
    let t = if truthy(v) {
        py_str(v)?
    } else {
        default.to_owned()
    };
    Ok(super::text::strip(&t).to_lowercase())
}

fn set_in(out: &mut Map<String, Value>, part: &str, key: &str, v: Value) {
    if let Some(m) = out.get_mut(part).and_then(Value::as_object_mut) {
        m.insert(key.into(), v);
    }
}

fn read_in<'a>(out: &'a Map<String, Value>, part: &str, key: &str) -> &'a Value {
    out.get(part)
        .map_or(&Value::Null, |p| super::rules::get(p, key))
}

/// `_later`: the latest one wins; only logged.
fn later(_earlier: &str, _quote: &str) {}

/// The checks' shared state: the notes as read, the set made so far and what was told.
pub struct Ctx<'a> {
    pub notes: &'a str,
    pub said: String,
    pub squashed: String,
    pub out: Map<String, Value>,
    pub dropped: Vec<String>,
    pub covered: Vec<String>,
    made: usize,
    gaps: Vec<usize>,
    starts: Vec<usize>,
    blocks: Vec<String>,
    pub stated: String,
}

impl Ctx<'_> {
    /// `quoted(e)`: the entry's quote as the user wrote it (or the line of theirs it is a slip of) and its numbers.
    pub fn quoted(&mut self, e: &Value) -> R<Option<(String, Vec<f64>)>> {
        let mut quote = line_of(e, "quote", 400)?;
        if !quoted(&quote, &self.said, &self.squashed) {
            let near = if quote.is_empty() {
                None
            } else {
                locate(&quote, self.notes)
            };
            let Some(near) = near else {
                self.dropped.push(if quote.is_empty() {
                    "an entry with no quote: not applied".into()
                } else {
                    format!(
                        "\"{}\" is not in your words as written: not applied",
                        short(&quote)
                    )
                });
                return Ok(None);
            };
            quote = first(&near, 400).to_owned();
        }
        self.covered.push(quote.clone());
        let n = numbers(&quote);
        Ok(Some((quote, n)))
    }

    /// `row(field, quote, asked)`: a row of the set, its id.
    pub fn row(&mut self, field: &str, quote: &str, asked: &str) -> String {
        self.made += 1;
        let rid = format!("r{}", self.made);
        if let Some(rows) = self.out.get_mut("rows").and_then(Value::as_array_mut) {
            rows.push(json!({"id": rid, "field": field, "quote": quote, "asked": asked}));
        }
        rid
    }

    /// `unrow(*fields, rid=...)`.
    fn unrow(&mut self, fields: &[&str], rid: &str) {
        if let Some(rows) = self.out.get_mut("rows").and_then(Value::as_array_mut) {
            rows.retain(|r| {
                let fl = r["field"].as_str().unwrap_or_default();
                !fields.contains(&fl) && r["id"] != rid
            });
        }
    }

    /// The quote of the first row of one of `fields`.
    fn first_quote(&self, fields: &[&str]) -> String {
        let rows = self.out.get("rows").and_then(Value::as_array);
        rows.into_iter()
            .flatten()
            .find(|r| fields.contains(&r["field"].as_str().unwrap_or_default()))
            .and_then(|r| r["quote"].as_str())
            .unwrap_or_default()
            .to_owned()
    }

    /// `squashed_quote(e)`.
    fn squashed_quote(&self, e: &Value) -> R<String> {
        let q = squash(&line_of(e, "quote", usize::MAX)?);
        if q.chars().count() >= 2 && !occurrences(&q, &self.squashed, Some(&self.gaps)).is_empty() {
            return Ok(q);
        }
        Ok(locate(&sv(e, "quote")?, self.notes)
            .map(|n| squash(&n))
            .unwrap_or_default())
    }

    /// `order(rows)`: in the order the user wrote them, each marked with that rank and its note.
    pub fn order(&self, rows: Vec<Value>) -> R<Vec<Value>> {
        let qs = rows
            .iter()
            .map(|e| self.squashed_quote(e))
            .collect::<R<Vec<_>>>()?;
        let at = written_at(&qs, &self.squashed, Some(&self.gaps));
        let mut ranked: Vec<(usize, Value)> = rows.into_iter().enumerate().collect();
        ranked.sort_by_key(|(i, _)| (at[*i], *i));
        let mut out = Vec::new();
        for (n, (i, mut e)) in ranked.into_iter().enumerate() {
            let note = self.starts.iter().filter(|s| **s <= at[i]).count() as i64 - 1;
            if let Some(m) = e.as_object_mut() {
                m.insert("_seq".into(), json!(n));
                m.insert("_note".into(), json!(note));
            }
            out.push(e);
        }
        Ok(out)
    }

    /// `before_of(k)`: the cell counts our message just before note `k` named.
    pub fn before_of(&self, k: i64) -> R<Vec<f64>> {
        match usize::try_from(k).ok().and_then(|k| self.blocks.get(k)) {
            Some(b) => counts_before(b),
            None => Ok(Vec::new()),
        }
    }
}

/// `_seq(e)`.
pub fn seq(e: &Value) -> i64 {
    int_of(super::rules::get(e, "_seq")).unwrap_or(0)
}

/// `int(v or 0)` of an int the checks set (`_seq`, `_note`); None where `int()` raises.
pub fn int_of(v: &Value) -> Option<i64> {
    if !truthy(v) {
        return Some(0);
    }
    match v {
        Value::Bool(b) => Some(i64::from(*b)),
        Value::Number(n) => n.as_i64().or_else(|| {
            n.as_f64()
                .filter(|x| x.is_finite())
                .map(|x| x.trunc() as i64)
        }),
        Value::String(s) => super::text::strip(s).parse().ok(),
        _ => None,
    }
}

/// `_squash_gaps`.
fn squash_gaps(t: &str) -> Vec<usize> {
    let (mut gaps, mut n, mut dropped) = (Vec::new(), 0, false);
    for ch in norm(t).chars() {
        if ch == '_' {
            continue;
        }
        if ch == '.' || super::text::is_word(ch) {
            if dropped && n > 0 {
                gaps.push(n);
            }
            (n, dropped) = (n + 1, false);
        } else {
            dropped = true;
        }
    }
    gaps
}

/// `_occurrences`: each place `q` stands in `text` as words of its own (in characters).
fn occurrences(q: &str, text: &str, gaps: Option<&[usize]>) -> Vec<usize> {
    use super::text::is_digit;
    let (qc, tc): (Vec<char>, Vec<char>) = (q.chars().collect(), text.chars().collect());
    let joined = |k: usize| gaps.is_some_and(|g| !g.contains(&k));
    let find = |from: usize| -> Option<usize> {
        if qc.is_empty() {
            return None;
        }
        (from..=tc.len().checked_sub(qc.len())?).find(|i| tc[*i..*i + qc.len()] == qc[..])
    };
    let mut out = Vec::new();
    let mut i = find(0);
    while let Some(at) = i {
        let j = at + qc.len();
        let digit_at = |k: usize| tc.get(k).is_some_and(|c| is_digit(*c));
        let cut_before = qc.first().is_some_and(|c| is_digit(*c))
            && at > 0
            && joined(at)
            && (digit_at(at - 1)
                || (tc[at - 1] == '.' && at > 1 && joined(at - 1) && digit_at(at - 2)));
        let cut_after = qc.last().is_some_and(|c| is_digit(*c))
            && j < tc.len()
            && joined(j)
            && (digit_at(j)
                || (tc[j] == '.' && j + 1 < tc.len() && joined(j + 1) && digit_at(j + 1)));
        if !cut_before && !cut_after {
            out.push(at);
        }
        i = find(at + 1);
    }
    out
}

/// `_written_at`: one place per entry in the squashed notes (characters), unfound last.
fn written_at(quotes: &[String], text: &str, gaps: Option<&[usize]>) -> Vec<usize> {
    let end = text.chars().count() + 1;
    let mut at = vec![end; quotes.len()];
    let mut claimed: Vec<(usize, usize)> = Vec::new();
    let mut groups: Vec<(&str, Vec<usize>)> = Vec::new();
    for (k, q) in quotes.iter().enumerate() {
        if q.is_empty() {
            continue;
        }
        match groups.iter_mut().find(|(g, _)| g == q) {
            Some(slot) => slot.1.push(k),
            None => groups.push((q, vec![k])),
        }
    }
    groups.sort_by_key(|(q, m)| (std::cmp::Reverse(q.chars().count()), m[0]));
    for (q, members) in &groups {
        let len = q.chars().count();
        let found = occurrences(q, text, gaps);
        let free: Vec<usize> = found
            .iter()
            .copied()
            .filter(|i| !claimed.iter().any(|(a, b)| *i < *b && *a < i + len))
            .collect();
        let places = if free.is_empty() { found } else { free };
        if places.is_empty() {
            continue;
        }
        let picked: Vec<usize> = if members.len() >= places.len() {
            (0..members.len())
                .map(|n| places[n.min(places.len() - 1)])
                .collect()
        } else {
            let mut p = places[..members.len() - 1].to_vec();
            p.push(places[places.len() - 1]);
            p
        };
        for (k, i) in members.iter().zip(picked) {
            at[*k] = i;
            claimed.push((i, i + len));
        }
    }
    at
}

rx!(blocks_rx, r"(?=\[n\d+\] \()", false);
rx!(
    counted_rx,
    r"\b(?:\d+|one|two|three|four|five|six)\s+(?:\w+\s+)?(?:elements?|rows?|layers)\b[^.;\n]{0,24}?\b(?:through|across)\b",
    true
);
rx!(
    nominal_rx,
    r"\b(?:nominal|target|average|mean|typical|global|base|overall)\s+(?:(?:mesh|element|elem\.?|cell|shell)\s+)*(?:size|length)\b",
    true
);
rx!(
    nominal_rescue_rx,
    r"\b(?:nominal|target|average|mean|typical)\s+(?:(?:mesh|element|elem\.?|cell|shell)\s+)*(?:size|length)\b",
    true
);
rx!(
    bound_rx,
    "\\b(?:min\\w*|max\\w*|shortest|longest|smallest|largest|least|most|at\\s+least|at\\s+most)\\b|[<>\u{2264}\u{2265}]",
    true
);
rx!(
    nominal_value_rx,
    concat!(
        r"\s*[:=]?\s*(?:of\s+|is\s+|about\s+|around\s+|approx\w*\s+|~\s*)?(\d+(?:\.\d+)?|\.\d+)\s*",
        "(mm|millimet(?:er|re)s?|cm|m|in|inch(?:es)?|\\\"|um|\u{b5}m|microns?)?(?![\\w.])"
    ),
    true
);
rx!(times_rx, r"\bx\s*global|times\b", true);
rx!(nominal_piece_rx, r"\n+|(?<=[.!?;])\s+", false);
rx!(cubic_mm_rx, "mm\\s*(?:\\^\\s*3|\u{b3}|3\\b)", true);

/// `GROWTH_RANGE`.
const GROWTH_RANGE: (f64, f64) = (1.0, 3.0);
const SIZE_UNITS: [&str; 7] = ["mm", "cm", "m", "in", "um", "x_global", "none"];

/// `_nominal_sizes`.
fn nominal_sizes(entries: Vec<Value>, notes: &str, taken: &[String]) -> R<Vec<Value>> {
    let mut out = Vec::new();
    for mut e in entries {
        let q = sv(&e, "quote")?;
        let what = py_str(super::rules::get(&e, "what"))?;
        if (what == "min_edge" || what == "max_edge")
            && nominal_rx().found(&q)
            && !bound_rx().found(&q)
            && sv(&e, "unit")? != "x_global"
            && let Some(m) = e.as_object_mut()
        {
            m.insert("what".into(), json!("global"));
        }
        out.push(e);
    }
    for e in &out {
        if py_str(super::rules::get(e, "what"))? == "global" {
            return Ok(out);
        }
    }
    for piece in nominal_piece_rx().split(notes) {
        let piece = words(piece).join(" ");
        let Some(m) = nominal_rescue_rx().search(&piece) else {
            continue;
        };
        if bound_rx().found(&piece) || times_rx().found(&piece) {
            continue;
        }
        if taken.iter().any(|t| {
            let (a, b) = (squash(t), squash(&piece));
            !t.is_empty() && (b.contains(&a) || a.contains(&b))
        }) {
            continue;
        }
        let Some(v) = nominal_value_rx().match_at(&piece, m[0].map_or(0, |(_, e)| e)) else {
            continue;
        };
        let unit = super::text::group(&piece, &v, 2)
            .unwrap_or("none")
            .to_lowercase();
        let unit = match unit.as_str() {
            "millimeter" | "millimetre" | "millimeters" | "millimetres" => "mm".to_owned(),
            "inch" | "inches" | "\"" => "in".to_owned(),
            "\u{b5}m" | "micron" | "microns" => "um".to_owned(),
            _ => unit,
        };
        if !SIZE_UNITS.contains(&unit.as_str()) {
            continue;
        }
        let value =
            super::text::float_of(super::text::group(&piece, &v, 1).unwrap_or("")).unwrap_or(0.0);
        out.push(json!({"what": "global", "value": num(value), "unit": unit, "quote": first(&piece, 400)}));
        break;
    }
    Ok(out)
}

/// `_replaced_only`.
fn replaced_only(
    swapped: &[(String, (String, String))],
    kept: &[String],
    dropped: &mut Vec<String>,
) {
    for (field, (said, quote)) in swapped {
        if !kept.contains(field) {
            dropped.push(format!(
                concat!(
                    "\"{}\": {said} is the value your words replace, and nothing else was read ",
                    "from them: not applied"
                ),
                short(quote),
                said = said
            ));
        }
    }
}

/// `swapped.setdefault(field, value)`.
fn set_default(swapped: &mut Vec<(String, (String, String))>, field: &str, v: (String, String)) {
    if !swapped.iter().any(|(k, _)| k == field) {
        swapped.push((field.to_owned(), v));
    }
}

/// `_length_mm`: (millimetres, the unit used).
pub fn length_mm(value: f64, unit: &str, quote: &str, stated: &str) -> (f64, String) {
    let used = unit_beside(value, quote)
        .map(str::to_owned)
        .unwrap_or_else(|| {
            if unit_mm(unit).is_some() {
                unit.to_owned()
            } else {
                stated.to_owned()
            }
        });
    match unit_mm(&used) {
        Some(k) => (value * k, used),
        None => (value, "none".into()),
    }
}

const FEATURE_LEVELS: [(&str, &str); 4] = [
    ("features_strict", "strict"),
    ("features_low", "low"),
    ("features_medium", "medium"),
    ("features_high", "high"),
];
const PATTERNS: [(&str, &str); 3] = [
    ("free_mesh", "free"),
    ("no_washers", "no_washers"),
    ("structured", "structured"),
];
const KINDS: [&str; 12] = [
    "quads_only",
    "triangles_only",
    "max_triangle_percent",
    "linear",
    "quadratic",
    "free_mesh",
    "no_washers",
    "structured",
    "features_strict",
    "features_low",
    "features_medium",
    "features_high",
];

fn feature_words(level: &str) -> String {
    match level {
        "strict" => {
            "detail at features: strict - every element between your shortest and longest edge"
                .into()
        }
        l => format!(
            "detail at features: {l} - elements at fillets and holes down to {} x the global size",
            match l {
                "low" => "0.4",
                "medium" => "0.3",
                _ => "0.2",
            }
        ),
    }
}

/// A control of contracts/mesh_controls that the reader's `controls` output may set.
struct Control {
    key: &'static str,
    choice: bool,
    sane: Option<(f64, f64)>,
    integer: bool,
    choices: &'static [&'static str],
    asked: &'static str,
    subject: &'static str,
}

const CONTROLS: [Control; 4] = [
    Control {
        key: "wall_elements",
        choice: false,
        sane: Some((1.0, 20.0)),
        integer: true,
        choices: &[],
        asked: "{value} elements through the thickness of every wall",
        subject: "wall walls thickness thicknesses thick part solid body plate plates sheet section sections material",
    },
    Control {
        key: "file_units",
        choice: true,
        sane: None,
        integer: false,
        choices: &["mm", "m"],
        asked: "solver files in {choice}",
        subject: "file files deck decks export exports output outputs solver mesh",
    },
    Control {
        key: "cells_across",
        choice: false,
        sane: Some((4.0, 200.0)),
        integer: true,
        choices: &[],
        asked: "{value} cells across the passage",
        subject: "pipe pipes bore bores passage passages duct ducts channel channels tube tubes inlet outlet opening \
                  openings port ports flow path diameter cross section gap gaps interior inside lumen vessel nozzle \
                  line manifold fluid domain",
    },
    Control {
        key: "surface_level",
        choice: false,
        sane: Some((0.0, 8.0)),
        integer: true,
        choices: &[],
        asked: "refinement level {value} at the walls",
        subject: "wall walls surface surfaces body bodies boundary boundaries geometry part skin stl",
    },
];
const WHOLE_MESH: &str = "the a an each every all any its their of in on at for to across through throughout around \
    along within whole entire everywhere everything overall mesh model full complete same both";

rx!(place_words_rx, r"[a-z]+", false);
rx!(mm_said_rx, r"\bmm\b|millimet", true);
rx!(m_said_rx, r"\bm\b|\bmetres?\b|\bmeters?\b", true);
rx!(no_layers_rx, r"\b(no|without|zero)\b", true);

/// `mesh_controls.place_of`: the one place a `where` names, or "" when it restates the control's own subject.
fn place_of(c: &Control, where_: &str) -> String {
    let said = words(where_).join(" ");
    if said.is_empty() {
        return String::new();
    }
    let low = said.to_lowercase();
    let own = |w: &str| c.subject.split_whitespace().any(|s| s == w);
    let whole = |w: &str| WHOLE_MESH.split_whitespace().any(|s| s == w);
    if place_words_rx()
        .texts(&low)
        .iter()
        .all(|w| whole(w) || own(w) || w.strip_suffix('s').is_some_and(own))
    {
        return String::new();
    }
    said
}

/// `json.loads(arguments or "")`: the value with its lone surrogates carried, or None where it raises ValueError.
pub fn loads(arguments: &str) -> R<Option<Value>> {
    match brief_rows_rs::port::loads(arguments) {
        Ok(Some(raw)) => Ok(Some(turn_rs::port::carry::unlone(raw)?)),
        Ok(None) => Ok(None),
        Err(e) if e.starts_with("ValueError") => Ok(None),
        Err(e) => Err(e),
    }
}

/// `check`: never raises; a malformed answer gives an empty set, said.
pub fn check(arguments: &str, notes: &str, route: &str) -> R<(Value, Vec<String>, Vec<String>)> {
    caught(loads(arguments).and_then(|raw| checked(raw, notes, route)))
}

/// `check` of an answer already read (`json.loads(json.dumps(raw))` is `raw`).
pub fn check_raw(raw: Value, notes: &str, route: &str) -> R<(Value, Vec<String>, Vec<String>)> {
    caught(checked(Some(raw), notes, route))
}

fn caught(got: R<(Value, Vec<String>, Vec<String>)>) -> R<(Value, Vec<String>, Vec<String>)> {
    match got {
        Ok(got) => Ok(got),
        Err(e) => {
            let class = e.split(':').next().unwrap_or("Exception");
            Ok((
                empty_set(),
                vec![format!(
                    "the reading did not fit the schema ({class}): nothing applied"
                )],
                Vec::new(),
            ))
        }
    }
}

/// `_check`.
fn checked(raw: Option<Value>, notes: &str, route: &str) -> R<(Value, Vec<String>, Vec<String>)> {
    let Some(raw) = raw else {
        return Ok((
            empty_set(),
            vec!["the reading was not JSON: nothing applied".into()],
            Vec::new(),
        ));
    };
    if dict(&raw).is_none() {
        return Ok((
            empty_set(),
            vec!["the reading was not an object: nothing applied".into()],
            Vec::new(),
        ));
    }
    let flow = route == "flow";
    let stated = lowered(&raw, "stated_unit", "none")?;
    let stated = if unit_mm(&stated).is_some() {
        stated
    } else {
        "none".into()
    };
    // INFALLIBLE: empty() is a dict literal
    let Value::Object(out) = empty_set() else {
        unreachable!("empty() is a dict")
    };
    let squashed = squash(notes);
    let blocks: Vec<String> = blocks_rx()
        .split(notes)
        .into_iter()
        .map(str::to_owned)
        .collect();
    let mut starts = Vec::new();
    let mut run = 0;
    for b in &blocks {
        starts.push(run);
        run += squash(b).chars().count();
    }
    let mut cx = Ctx {
        notes,
        said: norm(notes),
        squashed,
        out,
        dropped: Vec::new(),
        covered: Vec::new(),
        made: 0,
        gaps: squash_gaps(notes),
        starts,
        blocks,
        stated,
    };
    sizes(&mut cx, &raw, flow)?;
    super::flow::fields(&mut cx, &raw, flow)?;
    let rescued = kinds(&mut cx, &raw)?;
    limits(&mut cx, &raw, flow)?;
    controls(&mut cx, &raw)?;
    strictness(&mut cx, &raw)?;
    applies_to(&mut cx, &raw)?;
    told(cx, &raw, &rescued)
}

fn sizes(cx: &mut Ctx<'_>, raw: &Value, flow: bool) -> R<()> {
    let mut taken = Vec::new();
    for k in ["local", "controls", "counts", "layers"] {
        for x in rows_of(raw, k)? {
            taken.push(sv(&x, "quote")?);
        }
    }
    let entries = nominal_sizes(rows_of(raw, "sizes")?, cx.notes, &taken)?;
    let mut ordered = cx.order(entries)?;
    ordered.sort_by_key(|e| {
        u8::from(py_str(super::rules::get(e, "what")).unwrap_or_default() != "global")
    });
    let mut swapped: Vec<(String, (String, String))> = Vec::new();
    let mut pending: Vec<(String, f64, Option<f64>, String, f64, String)> = Vec::new();
    for e in &ordered {
        let Some((quote, nums)) = cx.quoted(e)? else {
            continue;
        };
        let what = sv(e, "what")?;
        let value = f(super::rules::get(e, "value"))?;
        let mut unit = lowered(e, "unit", "none")?;
        let tag = format!("\"{}\"", short(&quote));
        let key = match what.as_str() {
            "global" => "global_mm",
            "min_edge" => "min_edge_mm",
            "max_edge" => "max_edge_mm",
            "growth" => "growth",
            "thickness" => "thickness_mm",
            "near_wall" => "near_wall_mm",
            _ => "",
        };
        if key.is_empty() || !SIZE_UNITS.contains(&unit.as_str()) {
            cx.dropped
                .push(format!("{tag}: not a size this step reads: not applied"));
            continue;
        }
        if counted_rx().found(&quote) {
            let mut same = false;
            for x in rows_of(raw, "controls")? {
                same |= squash(&quote) == squash(&sv(&x, "quote")?);
            }
            if !same {
                cx.dropped.push(format!(
                    "{tag}: a count of elements through or across a wall is not a size: not applied"
                ));
            }
            continue;
        }
        let (value, as_pct) = if what == "growth" {
            percent_growth(value, &quote, &nums)
        } else {
            (value, false)
        };
        let Some(value) = value.filter(|v| *v > 0.0 && (as_pct || in_quote(*v, &nums))) else {
            cx.dropped.push(format!(
                "{tag}: the number {} is not in those words: not applied",
                repr(super::rules::get(e, "value"))?
            ));
            continue;
        };
        if !as_pct && in_quote(value, &replaced(&quote)) {
            set_default(&mut swapped, &what, (g(value), quote));
            continue;
        }
        if what == "growth" {
            if !(GROWTH_RANGE.0 < value && value <= GROWTH_RANGE.1) {
                cx.dropped.push(format!(
                    "{tag}: a growth of {} is not between {} and {}: not applied",
                    g(value),
                    g(GROWTH_RANGE.0),
                    g(GROWTH_RANGE.1)
                ));
                continue;
            }
            if !read_in(&cx.out, "sizes", "growth").is_null() {
                later(&cx.first_quote(&["growth"]), &quote);
                cx.unrow(&["growth"], "");
            }
            set_in(&mut cx.out, "sizes", "growth", num(value));
            cx.row(
                "growth",
                &quote,
                &size_words("growth", 0.0, None, "none", value, flow),
            );
            continue;
        }
        let (multiple, mm);
        if unit == "x_global" {
            if what == "global" || what == "thickness" {
                cx.dropped.push(format!(
                    "{tag}: a {what} size cannot be a multiple of the global size: not applied"
                ));
                continue;
            }
            let Some(glob) = own(read_in(&cx.out, "sizes", "global_mm")) else {
                cx.dropped.push(format!(
                    "{tag}: it is a multiple of the global size, and no global size was given: not applied"
                ));
                continue;
            };
            if !(0.01..=100.0).contains(&value) {
                cx.dropped.push(format!(
                    "{tag}: {} times the global size is not a size anyone means: not applied",
                    g(value)
                ));
                continue;
            }
            (multiple, mm) = (Some(value), value * glob);
        } else {
            let used = unit_beside(value, &quote)
                .map(str::to_owned)
                .unwrap_or_else(|| {
                    if unit != "none" {
                        unit.clone()
                    } else {
                        cx.stated.clone()
                    }
                });
            let k = unit_mm(if used == "none" { "mm" } else { &used }).unwrap_or(1.0);
            mm = value * k;
            multiple = None;
            if !(1e-4..=1e5).contains(&mm) {
                cx.dropped.push(format!(
                    "{tag}: {} mm is not an element size anyone means: not applied",
                    g(mm)
                ));
                continue;
            }
            unit = used;
        }
        if let Some(p) = pending.iter().position(|p| p.0 == what) {
            later(&pending[p].5, &quote);
            pending.remove(p);
        }
        set_in(&mut cx.out, "sizes", key, num(mm));
        pending.push((what, mm, multiple, unit, value, quote));
    }
    let mut kept: Vec<String> = pending.iter().map(|p| p.0.clone()).collect();
    if !read_in(&cx.out, "sizes", "growth").is_null() {
        kept.push("growth".into());
    }
    replaced_only(&swapped, &kept, &mut cx.dropped);
    let (lo, hi, glob) = (
        own(read_in(&cx.out, "sizes", "min_edge_mm")),
        own(read_in(&cx.out, "sizes", "max_edge_mm")),
        own(read_in(&cx.out, "sizes", "global_mm")),
    );
    let mut bad: Vec<&str> = Vec::new();
    if let (Some(lo), Some(hi)) = (lo, hi)
        && lo >= hi
    {
        cx.dropped.push(format!(
            "the shortest edge ({} mm) is not under the longest ({} mm): neither is applied",
            g(lo),
            g(hi)
        ));
        bad.extend(["min_edge", "max_edge"]);
    }
    if let (Some(glob), Some(lo)) = (glob, lo)
        && !bad.contains(&"min_edge")
        && lo > glob
    {
        cx.dropped.push(format!(
            concat!(
                "the shortest edge ({} mm) is over the global size ({} mm): the shortest ",
                "edge is not applied"
            ),
            g(lo),
            g(glob)
        ));
        bad.push("min_edge");
    }
    if let (Some(glob), Some(hi)) = (glob, hi)
        && !bad.contains(&"max_edge")
        && hi < glob
    {
        cx.dropped.push(format!(
            concat!(
                "the longest edge ({} mm) is under the global size ({} mm): the longest ",
                "edge is not applied"
            ),
            g(hi),
            g(glob)
        ));
        bad.push("max_edge");
    }
    for what in &bad {
        set_in(&mut cx.out, "sizes", &format!("{what}_mm"), Value::Null);
    }
    for (what, mm, multiple, unit, value, quote) in pending {
        if bad.contains(&what.as_str()) {
            continue;
        }
        let mut w = size_words(&what, mm, multiple, &unit, value, flow);
        if unit == "none" {
            w += " (no unit was written: read as millimetres)";
        }
        cx.row(&what, &quote, &w);
    }
    Ok(())
}

/// `_percent_growth`.
pub fn percent_growth(value: Option<f64>, quote: &str, nums: &[f64]) -> (Option<f64>, bool) {
    rx!(percent_rx, r"%|\bper\s*cent\b", true);
    let Some(v) = value else { return (None, false) };
    if !percent_rx().found(quote) {
        return (value, false);
    }
    if 3.0 < v && v <= 200.0 && in_quote(v, nums) {
        return (Some(1.0 + v / 100.0), true);
    }
    if 1.0 < v && v <= 3.0 && !in_quote(v, nums) {
        let p: f64 = format!("{:.6}", (v - 1.0) * 100.0)
            .parse()
            .unwrap_or(f64::NAN);
        if in_quote(p, nums) {
            return (value, true);
        }
    }
    (value, false)
}

fn kinds(cx: &mut Ctx<'_>, raw: &Value) -> R<String> {
    let entries = cx.order(rows_of(raw, "element_kind")?)?;
    for e in &entries {
        let Some((quote, nums)) = cx.quoted(e)? else {
            continue;
        };
        let what = kind_said(&sv(e, "what")?, &quote);
        let tag = format!("\"{}\"", short(&quote));
        let shell = read_in(&cx.out, "kind", "shell").clone();
        if !KINDS.contains(&what.as_str()) {
            cx.dropped.push(format!(
                "{tag}: not an element kind this step reads: not applied"
            ));
        } else if what == "quads_only" || what == "triangles_only" {
            let want = if what == "quads_only" {
                "quads"
            } else {
                "triangles"
            };
            if shell != want {
                if !shell.is_null() {
                    later(&cx.first_quote(&["quads_only", "triangles_only"]), &quote);
                    cx.unrow(&["quads_only", "triangles_only"], "");
                }
                set_in(&mut cx.out, "kind", "shell", json!(want));
                cx.row(&what, &quote, &kind_row_words(want, &quote)?);
            }
        } else if let Some((_, level)) = FEATURE_LEVELS.iter().find(|(k, _)| *k == what) {
            let now = read_in(&cx.out, "kind", "feature_detail").clone();
            if !now.is_null() && now != *level {
                let fields: Vec<&str> = FEATURE_LEVELS.iter().map(|(k, _)| *k).collect();
                later(&cx.first_quote(&fields), &quote);
                cx.unrow(&fields, "");
            }
            set_in(&mut cx.out, "kind", "feature_detail", json!(level));
            cx.row(&what, &quote, &feature_words(level));
        } else if let Some((_, pattern)) = PATTERNS.iter().find(|(k, _)| *k == what) {
            let now = read_in(&cx.out, "kind", "structure").clone();
            if now == "free" && *pattern == "no_washers" {
                continue;
            }
            if now != *pattern {
                if !now.is_null() {
                    let fields: Vec<&str> = PATTERNS.iter().map(|(k, _)| *k).collect();
                    later(&cx.first_quote(&fields), &quote);
                    cx.unrow(&fields, "");
                }
                set_in(&mut cx.out, "kind", "structure", json!(pattern));
                let words = match *pattern {
                    "free" => "a free mesh: no washers round holes, no mapped faces",
                    "no_washers" => "no washers round holes",
                    _ => "washers round holes and mapped quads where a face allows",
                };
                cx.row(&what, &quote, words);
            }
        } else if what == "max_triangle_percent" {
            let p = f(super::rules::get(e, "value"))?;
            match p {
                Some(p) if (0.0..=100.0).contains(&p) && in_quote(p, &nums) => {
                    if in_quote(p, &replaced(&quote)) {
                        continue;
                    }
                    if !read_in(&cx.out, "kind", "tria_percent_max").is_null() {
                        later(&cx.first_quote(&[&what]), &quote);
                        cx.unrow(&[&what], "");
                    }
                    set_in(&mut cx.out, "kind", "tria_percent_max", num(p));
                    cx.row(&what, &quote, &format!("at most {}% triangles", g(p)));
                }
                _ => cx.dropped.push(format!(
                    "{tag}: the percent {} is not in those words: not applied",
                    repr(super::rules::get(e, "value"))?
                )),
            }
        } else if read_in(&cx.out, "kind", "order") != what.as_str() {
            if !read_in(&cx.out, "kind", "order").is_null() {
                later(&cx.first_quote(&["linear", "quadratic"]), &quote);
                cx.unrow(&["linear", "quadratic"], "");
            }
            set_in(&mut cx.out, "kind", "order", json!(what));
            cx.row(&what, &quote, &format!("{what} elements"));
        }
    }
    let mut rescued = String::new();
    if read_in(&cx.out, "kind", "shell").is_null()
        && read_in(&cx.out, "kind", "tria_percent_max").is_null()
        && let Some((want, line)) = kind_by_words(cx.notes)
    {
        rescued = line;
        set_in(&mut cx.out, "kind", "shell", json!(want));
        cx.covered.push(rescued.clone());
        let field = if want == "quads" {
            "quads_only"
        } else {
            "triangles_only"
        };
        let words = kind_row_words(want, &rescued)?;
        cx.row(field, &rescued.clone(), &words);
    }
    let share = !read_in(&cx.out, "kind", "tria_percent_max").is_null();
    if read_in(&cx.out, "kind", "shell") == "quads" && share {
        if let Some(rows) = cx.out.get_mut("rows").and_then(Value::as_array_mut) {
            rows.retain(|r| r["field"] != "quads_only");
        }
        set_in(&mut cx.out, "kind", "shell", Value::Null);
    }
    if read_in(&cx.out, "kind", "shell") == "triangles" && share {
        cx.dropped.push("triangles only and a most share of triangles were both asked: the share is not applied".into());
        if let Some(rows) = cx.out.get_mut("rows").and_then(Value::as_array_mut) {
            rows.retain(|r| r["field"] != "max_triangle_percent");
        }
        set_in(&mut cx.out, "kind", "tria_percent_max", Value::Null);
    }
    Ok(rescued)
}

fn limits(cx: &mut Ctx<'_>, raw: &Value, flow: bool) -> R<()> {
    let entries = cx.order(rows_of(raw, "limits")?)?;
    let mut seen: Vec<((String, String, String), Value)> = Vec::new();
    let mut swapped: Vec<(String, (String, String))> = Vec::new();
    for e in &entries {
        let Some((quote, nums)) = cx.quoted(e)? else {
            continue;
        };
        let tag = format!("\"{}\"", short(&quote));
        let (m, shape, direction) = (sv(e, "measure")?, sv(e, "shape")?, sv(e, "direction")?);
        let shape = if shape.is_empty() {
            "any".to_owned()
        } else {
            shape
        };
        let target = f(super::rules::get(e, "target"))?;
        let known = measure(&m).filter(|_| {
            ["quad", "tria", "tet", "cell", "any"].contains(&shape.as_str())
                && (direction == "max" || direction == "min")
        });
        let Some((directions, (low, high), unit, name)) = known else {
            cx.dropped.push(format!(
                "{tag}: not a quality limit this step reads: not applied"
            ));
            continue;
        };
        let Some(mut target) = target.filter(|t| in_quote(*t, &nums)) else {
            cx.dropped.push(format!(
                "{tag}: the limit {} is not in those words: not applied",
                repr(super::rules::get(e, "target"))?
            ));
            continue;
        };
        if m == "min_volume" && cubic_mm_rx().found(&quote) {
            target *= 1e-9;
        }
        if !directions.contains(&direction.as_str()) {
            let side = |d: &str| if d == "max" { "under" } else { "over" };
            cx.dropped.push(format!(
                concat!(
                    "{tag}: {name} can only be held {} a value, ",
                    "and this asks for it {} one: not applied"
                ),
                side(directions[0]),
                side(&direction),
                tag = tag,
                name = name
            ));
            continue;
        }
        let ends = matches!(
            m.as_str(),
            "jacobian" | "taper" | "min_volume" | "determinant"
        );
        if !(low <= target && target <= high)
            || ((target == low || target == high)
                && !ends
                && !(m == "aspect_ratio" && target > low))
        {
            cx.dropped.push(format!(
                "{tag}: {}{unit} is not a {name} limit anyone means: not applied",
                g(target)
            ));
            continue;
        }
        let asked = f(super::rules::get(e, "target"))?.unwrap_or(0.0);
        let slot = (m.clone(), shape.clone(), direction.clone());
        if in_quote(asked, &replaced(&quote)) {
            let k = format!("{}\u{0}{}\u{0}{}", slot.0, slot.1, slot.2);
            set_default(&mut swapped, &k, (format!("{}{unit}", g(target)), quote));
            continue;
        }
        if let Some(p) = seen.iter().position(|(k, _)| *k == slot) {
            let prior = seen[p].1.clone();
            later(prior["quote"].as_str().unwrap_or_default(), &quote);
            cx.unrow(&[], prior["id"].as_str().unwrap_or_default());
            if let Some(ls) = cx.out.get_mut("limits").and_then(Value::as_array_mut)
                && let Some(i) = ls.iter().position(|l| *l == prior)
            {
                ls.remove(i);
            }
        }
        let (mut share, mut outer) = (0.0, None);
        let pct = f(super::rules::get(e, "allowed_percent"))?.filter(|p| *p != 0.0);
        let mut has_outer = truthy(super::rules::get(e, "has_outer"))
            && f(super::rules::get(e, "outer"))?.is_some();
        if let Some(pct) = pct {
            if !(0.0 < pct && pct <= 50.0)
                || !(in_quote(pct, &nums) || in_quote(100.0 - pct, &nums))
            {
                cx.dropped.push(format!(
                    concat!(
                        "{tag}: the allowed share {}% is not in those words (or not a share anyone ",
                        "means): the limit is applied with no allowance"
                    ),
                    g(pct),
                    tag = tag
                ));
                has_outer = false;
            } else {
                share = pct / 100.0;
            }
        }
        if has_outer && share > 0.0 {
            let o = f(super::rules::get(e, "outer"))?.unwrap_or(0.0);
            let past = if direction == "max" {
                o > target
            } else {
                o < target
            };
            if !in_quote(o, &nums) || !past || !(low <= o && o <= high) {
                cx.dropped.push(format!(
                    concat!(
                        "{tag}: the outer limit {}{unit} is not past the target {}{unit} (or ",
                        "not in those words): the limit is applied with no allowance"
                    ),
                    g(o),
                    g(target),
                    tag = tag,
                    unit = unit
                ));
                share = 0.0;
            } else {
                outer = Some(o);
            }
        }
        let op = if direction == "max" { "<=" } else { ">=" };
        let mut lim = json!({"measure": m, "shape": shape, "op": op, "target": num(target), "share": num(share),
                             "outer": outer.map_or(Value::Null, num), "quote": quote});
        let words = limit_said(&lim, flow)?;
        let rid = cx.row(&format!("limit:{m}"), &quote, &words);
        if let Some(l) = lim.as_object_mut() {
            l.insert("id".into(), json!(rid));
        }
        if let Some(ls) = cx.out.get_mut("limits").and_then(Value::as_array_mut) {
            ls.push(lim.clone());
        }
        match seen.iter_mut().find(|(k, _)| *k == slot) {
            Some(s) => s.1 = lim,
            None => seen.push((slot, lim)),
        }
    }
    let kept: Vec<String> = seen
        .iter()
        .map(|(k, _)| format!("{}\u{0}{}\u{0}{}", k.0, k.1, k.2))
        .collect();
    replaced_only(&swapped, &kept, &mut cx.dropped);
    Ok(())
}

fn controls(cx: &mut Ctx<'_>, raw: &Value) -> R<()> {
    let entries = cx.order(rows_of(raw, "controls")?)?;
    let mut got: Vec<(&'static str, Value)> = Vec::new();
    for e in &entries {
        let key = sv(e, "key")?;
        let c = CONTROLS.iter().find(|c| c.key == key);
        let Some(c) = c else {
            cx.dropped.push(format!(
                "\"{}\": not a setting this step reads: not applied",
                short(&sv(e, "quote")?)
            ));
            continue;
        };
        let Some((quote, nums)) = cx.quoted(e)? else {
            continue;
        };
        let tag = format!("\"{}\"", short(&quote));
        let place = place_of(c, first(&words(&sv(e, "where")?).join(" "), 120));
        let (mut entry, mut words_said);
        if c.choice {
            let choice = sv(e, "choice")?;
            let said_it = match choice.as_str() {
                "mm" => mm_said_rx().found(&quote),
                "m" => m_said_rx().found(&quote),
                _ => false,
            };
            if !c.choices.contains(&choice.as_str()) || !said_it {
                let what = if choice.is_empty() {
                    "the choice".to_owned()
                } else {
                    choice
                };
                cx.dropped
                    .push(format!("{tag}: {what} is not in those words: not applied"));
                continue;
            }
            entry = Map::new();
            entry.insert("choice".into(), json!(choice));
            words_said = c.asked.replace("{choice}", &choice);
        } else {
            let Some(value) = f(super::rules::get(e, "value"))?.filter(|v| in_quote(*v, &nums))
            else {
                cx.dropped.push(format!(
                    "{tag}: the number {} is not in those words: not applied",
                    repr(super::rules::get(e, "value"))?
                ));
                continue;
            };
            if in_quote(value, &replaced(&quote)) {
                continue;
            }
            if (c.integer && value != value.trunc())
                || c.sane.is_some_and(|(a, b)| !(a <= value && value <= b))
            {
                cx.dropped.push(format!(
                    "{tag}: {} is not a value anyone means for this: not applied",
                    g(value)
                ));
                continue;
            }
            entry = Map::new();
            let n = value.trunc() as i64;
            entry.insert("value".into(), json!(n));
            words_said = c.asked.replace("{value}", &n.to_string());
        }
        if let Some(p) = got.iter().position(|(k, _)| *k == c.key) {
            later(got[p].1["quote"].as_str().unwrap_or_default(), &quote);
            cx.unrow(&[&format!("control:{}", c.key)], "");
        }
        if !place.is_empty() {
            entry.insert("place".into(), json!(place));
            words_said +=
                &format!(" (asked for {place}: set on the whole mesh, the nearest there is)");
        }
        let rid = cx.row(&format!("control:{}", c.key), &quote, &words_said);
        entry.insert("quote".into(), json!(quote));
        entry.insert(
            "strict".into(),
            json!(truthy(super::rules::get(e, "strict"))),
        );
        entry.insert("id".into(), json!(rid));
        match got.iter_mut().find(|(k, _)| *k == c.key) {
            Some(slot) => slot.1 = Value::Object(entry),
            None => got.push((c.key, Value::Object(entry))),
        }
    }
    if !got.is_empty() {
        let m: Map<String, Value> = got.into_iter().map(|(k, v)| (k.to_owned(), v)).collect();
        cx.out.insert("controls".into(), Value::Object(m));
    }
    Ok(())
}

const STRICT_TARGETS: [&str; 24] = [
    "global",
    "min_edge",
    "max_edge",
    "near_wall",
    "aspect_ratio",
    "warpage",
    "jacobian",
    "skew",
    "taper",
    "min_angle",
    "max_angle",
    "non_orthogonality",
    "skewness",
    "determinant",
    "min_volume",
    "orthogonal_quality",
    "count",
    "minimums",
    "maximums",
    "sizes",
    "quality",
    "angles",
    "counts",
    "all",
];

fn strictness(cx: &mut Ctx<'_>, raw: &Value) -> R<()> {
    let entries = cx.order(rows_of(raw, "strictness")?)?;
    let mut strict = Vec::new();
    for e in &entries {
        let (target, how) = (sv(e, "target")?, sv(e, "strictness")?);
        let mut quote = line_of(e, "quote", 400)?;
        if quote.is_empty() || !quoted(&quote, &cx.said, &cx.squashed) {
            let near = if quote.is_empty() {
                None
            } else {
                locate(&quote, cx.notes)
            };
            let Some(near) = near else { continue };
            quote = first(&near, 400).to_owned();
        }
        cx.covered.push(quote.clone());
        if !STRICT_TARGETS.contains(&target.as_str()) || !(how == "hard" || how == "flexible") {
            continue;
        }
        strict.push(json!({"target": target, "strictness": how, "quote": quote}));
    }
    if !strict.is_empty() {
        cx.out.insert("strictness".into(), Value::Array(strict));
        let mut whole = Value::Object(std::mem::take(&mut cx.out));
        let got = strictness_applied(&mut whole);
        if let Value::Object(m) = whole {
            cx.out = m;
        }
        got?;
    }
    Ok(())
}

const MESH_KINDS: [&str; 4] = ["shell", "solid", "cfd", "any"];

/// `[k for k in v or [] if k in MESH_KINDS]`.
fn kinds_in(v: &Value) -> R<Vec<String>> {
    let mut out = Vec::new();
    for k in turn_rs::port::items(v)? {
        if let Some(k) = k.as_str().filter(|k| MESH_KINDS.contains(k)) {
            out.push(k.to_owned());
        }
    }
    Ok(out)
}

fn applies_to(cx: &mut Ctx<'_>, raw: &Value) -> R<()> {
    let told = super::rules::get(raw, "applies_to");
    let told = if turn_rs::port::is_mapping(told) {
        told.clone()
    } else {
        json!({})
    };
    let whole = kinds_in(&turn_rs::port::at(&told, "whole")?)?;
    let mut lines = Vec::new();
    for ke in turn_rs::port::items(&turn_rs::port::at(&told, "lines")?)? {
        if !turn_rs::port::is_mapping(&ke) {
            continue;
        }
        let kinds = kinds_in(&turn_rs::port::at(&ke, "kinds")?)?;
        let quote = first(
            &words(&turn_rs::port::text_at(&ke, "quote")?).join(" "),
            400,
        )
        .to_owned();
        if !kinds.is_empty() && !quote.is_empty() && quoted(&quote, &cx.said, &cx.squashed) {
            lines.push(json!({"quote": quote, "kinds": kinds}));
        }
    }
    if (!whole.is_empty() && whole.iter().any(|k| k != "any")) || !lines.is_empty() {
        let whole = if whole.is_empty() {
            vec!["any".to_owned()]
        } else {
            whole
        };
        cx.out
            .insert("applies_to".into(), json!({"whole": whole, "lines": lines}));
    }
    Ok(())
}

fn told(cx: Ctx<'_>, raw: &Value, rescued: &str) -> R<(Value, Vec<String>, Vec<String>)> {
    let Ctx {
        notes,
        said,
        squashed,
        mut out,
        dropped,
        mut covered,
        stated,
        ..
    } = cx;
    let quads = out
        .get("kind")
        .map(|k| super::rules::get(k, "shell") == "quads")
        .unwrap_or(false);
    let kind_read =
        |t: &str| !kind_in(t).is_empty() && (!rescued.is_empty() || (prefers(t) && quads));
    let mut not_applied: Vec<String> = Vec::new();
    let mut not_mesh: Vec<String> = Vec::new();
    let typed = covered.clone();
    for e in rows_of(raw, "other")? {
        let quote = first(&words(&unmarked(&sv(&e, "quote")?)).join(" "), 400).to_owned();
        if quote.is_empty() {
            continue;
        }
        covered.push(quote.clone());
        if kind_read(&quote) || nothing(&quote) {
            continue;
        }
        let kind = py_str(super::rules::get(&e, "kind"))?;
        if !(kind == "mesh" || kind == "not_mesh") || !quoted(&quote, &said, &squashed) {
            continue;
        }
        let sq = squash(&quote);
        let over: Vec<String> = typed
            .iter()
            .filter(|t| !t.is_empty() && (sq.contains(&squash(t)) || squash(t).contains(&sq)))
            .cloned()
            .collect();
        if kind == "mesh" && !not_applied.contains(&quote) {
            if !over.is_empty() && left_over(&quote, &over, mesh_words_rx(), 4).is_empty() {
                continue;
            }
            not_applied.push(quote);
        } else if kind == "not_mesh"
            && !not_mesh.contains(&quote)
            && over.is_empty()
            && !quote.trim_end_matches(super::text::space).ends_with(':')
            && !notes_unit(&quote, &stated)
        {
            not_mesh.push(quote);
        }
    }
    let bare = unmarked(notes);
    for piece in left_over(&bare, &covered, mesh_words_rx(), 4) {
        if !not_applied.contains(&piece) && !kind_read(&piece) && !nothing(&piece) {
            not_applied.push(piece);
        }
    }
    let mut all = covered.clone();
    all.extend(not_applied.iter().cloned());
    for piece in left_over(&bare, &all, super::rules::around_rx(), 2) {
        if !not_mesh.contains(&piece) && !nothing(&piece) && !notes_unit(&piece, &stated) {
            not_mesh.push(piece);
        }
    }
    if !not_mesh.is_empty() {
        let told: Vec<Value> = not_mesh
            .iter()
            .take(20)
            .map(|q| json!({"quote": q, "instead": super::rules::instead(q)}))
            .collect();
        out.insert("not_mesh".into(), Value::Array(told));
    }
    not_applied.truncate(20);
    Ok((Value::Object(out), dropped, not_applied))
}
