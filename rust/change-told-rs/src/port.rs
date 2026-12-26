//! Port of `src/meshpipeline/application/change_told.py`: the facts of a change asked on a delivered mesh and what is
//! said of them (`_change_facts` once the marks are tied, `_facts_of`, through `change_told` with no mark and
//! `marks_told` with marks: `ChangeFacts.as_dict`, `plain_reply`, `card_rows`, `said_in_chat`), whether a request asks a
//! change (`change_request.asks_change` through `asks_change_words` and `asks_change_of`) and two changes on one card as
//! one request (`joined_bodies`). Each mark's ask is mark-asks-rs's (application/mark_asks, gated); change_spec
//! `asks_more_than_sizes` and the change request's own rules (`faces_of`, `separate_spots`, `cannot_here`,
//! `nothing_else_asked`, `spot_whole_face`, `size_step`, `one_place_words`, `delivered_engine`) are ported here, the
//! patterns run on said-kind-rs's folded text as Python 3.12's `re` reads them under `re.I`.

#![forbid(unsafe_code)]

use std::sync::OnceLock;

use display_names_rs::port::{lower, py_space};
use ground_plane_rs::port::{iterate, type_name};
use mark_asks_rs::port::{MarkAsk, asks_for, cell_words_out, doubt_of};
use said_kind_rs::port::{Words, fold};
use serde_json::{Map, Value, json};
use turn_rs::port::{at, at_or, equal, py_str, str_or_empty};
use vocabulary_rs::port::truthy;

type R<T> = Result<T, String>;

const KIND_CHANGE: &str = "change";
const KIND_REVIEW: &str = "review";
const KIND_ASK: &str = "ask";
const KIND_CANNOT: &str = "cannot";
const ON_THE_CARD: &str = "It's on the card: press Proceed to start it";
const SIZE_STEP_FINER: &str = "about half the size the last mesh had there";
const SIZE_STEP_COARSER: &str = "about twice the size the last mesh had there";
const REST_OF_MESH: &str = "the rest of the mesh is meant to stay as it is, but the whole part is meshed again, so it \
                            can move a little; the result will measure it and say if it did";
const REST_SAID: &str =
    "The rest should stay as it is; the result measures it and says if it moved.";
const READ_BY_RUN: &str = "their words go to the new run as they are; the run reads them into how the part is meshed \
                           (shell, solid, hex, a body left out, element order, analysis, sizes, counts) and meshes the \
                           whole part again; the result says what came of each thing they asked - done, the next best \
                           and why, or not yet and the way on";
const READ_SAID: &str =
    "The whole part is meshed again, and the result will say what came of each thing you asked.";
const CHANGE_HAPPENS: &str = "the change is on the card and has not started: only the card's Proceed button starts \
                              it. The press makes a new run of the same part with their words as a requirement on the \
                              faces they marked; ";
const ASK_HAPPENS: &str = "nothing starts: no mark is on the part, so the reply asks them to mark the spot on the part \
                           again";
const CANNOT_HAPPENS: &str = "nothing starts: this kind of mesh cannot make what they asked at one spot, so no new run \
                              is made and their mesh stays as it is";
const REVIEW_HAPPENS: &str = "a second look at the delivered mesh is on the card and has not started: only the card's \
                              Proceed button starts it. It goes to the spots they marked; then it is rebuilt: what the \
                              second look finds there is fixed, and if it finds nothing past a limit the mesh is made \
                              finer at those spots (about half the size it had there); everything else they asked for \
                              is kept";
const NO_MARKS: &str = "no spot was marked: their words are kept as a requirement of the new run, the run places them \
                        from the words, and the result will say what came of it";
const MARKED: &str = "they marked it on the model";
const HOW: &str = "each mark's ask is aimed at that mark only; the result will say, mark by mark, what was measured \
                   there before and after, and what moved elsewhere";
const LOST_REVIEW: &str = "the part's list of faces from the upload is no longer kept, so their marks could not be tied \
                           to faces: the second look still goes to the marks, but nothing is made finer there unless it \
                           finds something - say plainly the marks were not tied";
const LOST: &str = "the part's list of faces from the upload is no longer kept, so their marks could not be tied to the \
                    part; the change goes ahead from their words alone - say plainly that their marks were not used, \
                    and that they can name the place in words if it matters";
const OFF_THE_PART: &str = "these marks are on no face of the part (off it, or on a cut through it), so nothing was set \
                            there";
const SEVERAL_SPOTS: &str = "the change goes on every spot they marked; say so, and that they can remove a mark and send \
                             again if they meant one";
const WHOLE_FACE: &str = "this kind of mesh changes a whole face, not part of one: the whole face their spot is on is \
                          changed, not only the spot - say so plainly before the run";
const CANNOT_NOTHING: &str = "this kind of mesh cannot make this at one spot: say so in one plain line; nothing is \
                              rebuilt for it";
const CANNOT_RUN: &str = "this kind of mesh cannot make this at one spot: say so in one plain line - the new run will not \
                          make it, never promise it";
const FLOW_LIMIT: &str = "this flow mesher cannot size one face on its own; the run will refine what it can there and \
                          the result will say what it did";
/// `engines/fea_review.FEA_PURPOSE`.
const FEA_PURPOSE: &str = "structural";
/// `change_request.REWORK_ENGINES`, `BUILT_MESH_KINDS`, `SPOT_ENGINES`, `MAX_FACES`.
const REWORK_ENGINES: [&str; 4] = ["bodyfit", "cfmesh", "netgen", "snappy"];
const BUILT_MESH_KINDS: [&str; 2] = ["quality", "layers"];
const SPOT_ENGINES: [&str; 1] = ["bodyfit"];
const MAX_FACES: usize = 20;
/// `change_request._ONE_PLACE`, `_FINER_WORDS`, `_COARSER_WORDS`.
const ONE_PLACE: &str = r"\b(?:this|that|the)\s+(?:\w+\s+)?(?:hole|bore|fillet|edge|face|notch|corner|spot|area|region|slot|boss|rib|wall|groove|chamfer)\b(?!s)";
const FINER_WORDS: &str = r"\b(?:finer|refine\w*|denser|smaller|more elements|more cells)\b";
const COARSER_WORDS: &str = r"\b(?:coarser|coarsen\w*|bigger|larger|fewer elements|fewer cells)\b";

/// A pattern compiled once on said-kind-rs's folded text (`re.I`).
struct Rx(&'static str, OnceLock<Words>);

impl Rx {
    fn on(&'static self, text: &str) -> bool {
        self.1.get_or_init(|| Words::new(self.0)).found(&fold(text))
    }
}

static ONE_PLACE_RX: Rx = Rx(ONE_PLACE, OnceLock::new());
static FINER_RX: Rx = Rx(FINER_WORDS, OnceLock::new());
static COARSER_RX: Rx = Rx(COARSER_WORDS, OnceLock::new());

/// `s.strip()`.
fn strip(s: &str) -> &str {
    s.trim_matches(py_space)
}

/// `" ".join(s.split())`.
fn collapse(s: &str) -> String {
    s.split(py_space)
        .filter(|w| !w.is_empty())
        .collect::<Vec<_>>()
        .join(" ")
}

/// `s[:n]` in characters.
fn head(s: &str, n: usize) -> String {
    s.chars().take(n).collect()
}

// ------------------------------------------------------------------------------------------------ the words' rules

/// change_spec `asks_more_than_sizes(text)`: whether the fixed rules read more than sizes into the words.
fn asks_more_than_sizes(text: &str) -> R<bool> {
    let w = cell_words_out(text);
    if w.is_empty() {
        return Ok(false);
    }
    let faces = json!([{"text": w, "faces": [{"id": "Part_1_Face_1", "label": "Face 1"}]}]);
    let facts = json!({"bodies": [{"id": "Part_1", "name": ""}], "neighbours": []});
    let Ok(spec) = spec_rules_rs::port::rules_read(faces, facts) else {
        return Ok(true);
    };
    if truthy(&spec_file_rs::port::treatments(Some(spec.clone()))?) {
        return Ok(true);
    }
    // `MS.per_body(spec, "element_order")`: a body with an order said
    let bodies = at(&spec, "bodies")?;
    let bodies = if truthy(&bodies) { bodies } else { json!({}) };
    let Some(bodies) = bodies.as_object() else {
        return Err(format!(
            "AttributeError: '{}' object has no attribute 'items'",
            type_name(&bodies)
        ));
    };
    let ordered = bodies.values().any(|v| {
        v.as_object()
            .and_then(|b| b.get("element_order"))
            .is_some_and(|o| !o.is_null() && o != "")
    });
    if ordered {
        return Ok(true);
    }
    for key in [
        "analysis",
        "connections",
        "constraints",
        "loads",
        "shell_elements",
    ] {
        if truthy(&at(&spec, key)?) {
            return Ok(true);
        }
    }
    Ok(false)
}

/// change_request `is_change(comment)` of a text.
fn is_change(text: &str) -> bool {
    let w = collapse(text);
    !w.is_empty() && !doubt_of(&w)
}

/// Port of `asks_change_words`.
pub fn asks_change_words(comment: Value) -> Result<bool, String> {
    Ok(is_change(&str_or_empty(&comment)?))
}

/// `x or ()` iterated as Python iterates it.
fn each(v: &Value) -> R<Vec<Value>> {
    if truthy(v) {
        iterate(v)
    } else {
        Ok(Vec::new())
    }
}

/// Port of `asks_change_of`: `change_request.asks_change(flags, comment)`.
pub fn asks_change_of(flags: Value, comment: Value) -> Result<bool, String> {
    let flags = Value::Array(each(&flags)?);
    let asks = asks_for(&flags, &comment)?;
    let text = str_or_empty(&comment)?;
    if is_change(&text)
        || asks
            .iter()
            .any(|a| a.as_ref().is_some_and(|a| a.kind != "look"))
    {
        return Ok(true);
    }
    for (f, a) in flags.as_array().into_iter().flatten().zip(&asks) {
        if a.is_none() && is_change(&str_or_empty(&at_or(f, "note")?)?) {
            return Ok(true);
        }
    }
    Ok(false)
}

// ------------------------------------------------------------------------------------------------ the run's time

const SECOND_US: i64 = 1_000_000;
/// The first and last instants `_EPOCH + timedelta(microseconds=us)` holds.
const FIRST_US: i64 = -62_135_596_800 * SECOND_US;
const LAST_US: i64 = 253_402_300_800 * SECOND_US - 1;

fn at_us(us: Option<i64>) -> R<Option<i64>> {
    match us {
        Some(t) if !(FIRST_US..=LAST_US).contains(&t) => {
            Err("OverflowError: date value out of range".into())
        }
        other => Ok(other),
    }
}

/// `n / 10**6` as Python divides ints: the float nearest the exact quotient, ties to even.
fn true_div_million(n: i64) -> f64 {
    let m = n.unsigned_abs();
    if m <= 1 << 53 {
        return n as f64 / 1e6;
    }
    let (d, m) = (1_000_000u128, u128::from(m));
    let mut e: i32 = 0;
    while (d << (e + 1)) <= m {
        e += 1;
    }
    let shift = 52 - e;
    let (num, den) = if shift >= 0 {
        (m << shift, d)
    } else {
        (m, d << (-shift))
    };
    let (mut whole, rest) = (num / den, num % den);
    if rest * 2 > den || (rest * 2 == den && whole % 2 == 1) {
        whole += 1;
    }
    // INFALLIBLE: whole <= 2**53, held exactly by an f64
    let q = whole as f64 * 2f64.powi(-shift);
    if n < 0 { -q } else { q }
}

/// The run's times as given, each read as `_EPOCH + timedelta(microseconds=us)` reads it.
fn times(created: Option<i64>, started: Option<i64>, ended: Option<i64>) -> R<[Option<i64>; 3]> {
    Ok([at_us(created)?, at_us(started)?, at_us(ended)?])
}

/// `CR.minutes_of(created or started, ended)`.
fn minutes_of([created, started, ended]: [Option<i64>; 3]) -> Option<i64> {
    let (Some(s), Some(e)) = (created.or(started), ended) else {
        return None;
    };
    let secs = true_div_million(e - s);
    (secs > 0.0).then(|| 1.max((secs / 60.0).round_ties_even() as i64))
}

// ------------------------------------------------------------------------------------------------ the marks

/// `MarkFaces`: one mark, its ordinal and the faces it ties (`tied` when there is any).
struct Mark {
    ordinal: i64,
    faces: Vec<Map<String, Value>>,
}

/// cad/face_hits `plain_label(text)` (face-hits-rs `plain`, which this crate cannot take: its path crates are at the
/// checker's limit).
fn plain_label(s: &str) -> String {
    let Some((_, what)) = s.split_once(" · ") else {
        return s.to_owned();
    };
    let (word, rest) = what.split_once(' ').unwrap_or((what, ""));
    let rest = match rest.strip_prefix("edge") {
        Some(after) if word == "rounded" => strip(after),
        _ => rest,
    };
    let kind = match word {
        "flat" => "flat face",
        "round" => "round face",
        "ball" => "ball-shaped face",
        "tapered" => "tapered face",
        "rounded" => "rounded edge",
        "curved" => "curved face",
        _ => return s.to_owned(),
    };
    if rest.is_empty() {
        format!("the {kind}")
    } else {
        format!("the {kind}, {rest}")
    }
}

/// `_plain(f)`: a face in the words a reply uses.
fn plain_face(f: &Map<String, Value>) -> R<String> {
    let label = f.get("label").cloned().unwrap_or_default();
    let named = if truthy(&label) {
        label
    } else {
        f.get("id").cloned().unwrap_or_default()
    };
    Ok(plain_label(&py_str(&named)?))
}

/// `f["id"]` as a set member: KeyError when missing, TypeError when it is no hashable value.
fn face_id(f: &Map<String, Value>) -> R<Value> {
    let Some(id) = f.get("id") else {
        return Err("KeyError: 'id'".into());
    };
    match type_name(id) {
        kind @ ("list" | "dict" | "set" | "bytearray") => {
            Err(format!("TypeError: unhashable type: '{kind}'"))
        }
        _ => Ok(id.clone()),
    }
}

/// `CR.faces_of(marks)`: every face the marks tie, once each, in mark order, at most `MAX_FACES`.
fn faces_of(marks: &[Mark]) -> R<Vec<Map<String, Value>>> {
    let (mut seen, mut out): (Vec<Value>, Vec<Map<String, Value>>) = (Vec::new(), Vec::new());
    for m in marks {
        for f in &m.faces {
            let id = face_id(f)?;
            if !seen.iter().any(|s| equal(s, &id)) && out.len() < MAX_FACES {
                seen.push(id);
                out.push(f.clone());
            }
        }
    }
    Ok(out)
}

/// `CR.separate_spots(marks)`: how many separate places the tied marks are on.
fn separate_spots(marks: &[Mark]) -> R<usize> {
    let mut groups: Vec<Vec<Value>> = Vec::new();
    for m in marks.iter().filter(|m| !m.faces.is_empty()) {
        let mut ids: Vec<Value> = Vec::new();
        for f in &m.faces {
            let id = face_id(f)?;
            if !ids.iter().any(|i| equal(i, &id)) {
                ids.push(id);
            }
        }
        let (touching, apart): (Vec<_>, Vec<_>) = groups
            .into_iter()
            .partition(|g| g.iter().any(|x| ids.iter().any(|i| equal(i, x))));
        groups = apart;
        for g in touching {
            for x in g {
                if !ids.iter().any(|i| equal(i, &x)) {
                    ids.push(x);
                }
            }
        }
        groups.push(ids);
    }
    Ok(groups.len())
}

/// `str(v or "")`.
fn text(v: &Value) -> R<String> {
    str_or_empty(v)
}

/// `CR.size_step(comment)`.
fn size_step(comment: &str) -> &'static str {
    let w = collapse(comment);
    if w.is_empty() || fold(&w).chars().any(|c| c.is_ascii_digit() || c == 'D') {
        return "";
    }
    if FINER_RX.on(&w) {
        SIZE_STEP_FINER
    } else if COARSER_RX.on(&w) {
        SIZE_STEP_COARSER
    } else {
        ""
    }
}

/// `CR.delivered_engine(parent)` of a run whose final result is `fr` (a run has no `mesh_engine` of its own).
fn delivered_engine(fr: &Value) -> R<String> {
    let names = registry_rs::port::engine_names()?;
    let summary = match ground_plane_rs::port::dict(fr) {
        Some(m) if !m.is_empty() => m.get("summary").cloned().unwrap_or_default(),
        _ => Value::Null,
    };
    for d in [fr, &summary] {
        let Some(m) = ground_plane_rs::port::dict(d) else {
            continue;
        };
        let e = m.get("engine").cloned().unwrap_or_default();
        let e = lower(strip(&text(&e)?));
        if names.contains(&e) {
            return Ok(e);
        }
    }
    Ok(String::new())
}

// ------------------------------------------------------------------------------------------------ the facts

/// What the request is and what is said of it (`ChangeFacts`).
#[derive(Default)]
struct Facts {
    kind: &'static str,
    words: String,
    faces: Vec<Map<String, Value>>,
    marks: usize,
    untied: Vec<i64>,
    spots: usize,
    one_place: bool,
    flow_cannot_size_a_face: bool,
    minutes: Option<i64>,
    size_change: &'static str,
    marks_lost: bool,
    /// (mark, what it asks, where)
    each_mark: Vec<(i64, String, String)>,
    whole_face_only: Vec<String>,
    read_by_run: bool,
    /// (mark, what it asks)
    cannot: Vec<(i64, String)>,
}

impl Facts {
    fn rest(&self) -> &'static str {
        if self.read_by_run {
            READ_BY_RUN
        } else {
            REST_OF_MESH
        }
    }

    fn cannot_words(&self) -> String {
        let mut said: Vec<&str> = Vec::new();
        for (_, asked) in &self.cannot {
            if !asked.is_empty() && !said.contains(&asked.as_str()) {
                said.push(asked);
            }
        }
        if said.is_empty() {
            "that change".into()
        } else {
            said.join(" or ")
        }
    }

    /// `ChangeFacts.where()`.
    fn where_(&self) -> R<String> {
        let labels = self.faces.iter().map(plain_face).collect::<R<Vec<_>>>()?;
        Ok(match labels.len() {
            0 => String::new(),
            1..=3 => labels.join(", "),
            n => format!("{}, {} and {} more faces", labels[0], labels[1], n - 2),
        })
    }

    /// `ChangeFacts.as_dict()`.
    fn told(&self) -> R<Value> {
        let where_ = self.where_()?;
        let picked = self.faces.iter().map(plain_face).collect::<R<Vec<_>>>()?;
        let mut out = Map::new();
        out.insert(
            "message".into(),
            json!({"words": self.words, "faces_picked": picked}),
        );
        let happens = match self.kind {
            KIND_ASK => ASK_HAPPENS.to_owned(),
            KIND_CANNOT => CANNOT_HAPPENS.to_owned(),
            KIND_REVIEW => REVIEW_HAPPENS.to_owned(),
            _ => format!("{CHANGE_HAPPENS}{}", self.rest()),
        };
        out.insert("what_happens".into(), json!(happens));
        out.insert("marks".into(), json!(self.marks));
        if self.kind == KIND_REVIEW {
            let at = if where_.is_empty() {
                "where they marked it"
            } else {
                &where_
            };
            out.insert(
                "second_look".into(),
                json!({"where": at, "finer_there_if_nothing_found": !self.faces.is_empty(), "rest_of_mesh": REST_OF_MESH}),
            );
        } else if self.kind == KIND_CHANGE && !self.each_mark.is_empty() {
            let applied: Vec<Value> = self
                .each_mark
                .iter()
                .map(|(m, asked, at)| {
                    let at = if at.is_empty() {
                        "the spot they marked"
                    } else {
                        at
                    };
                    json!({"mark": m, "what": asked, "where": at, "place": MARKED})
                })
                .collect();
            out.insert("applied".into(), Value::Array(applied));
            out.insert("rest_of_mesh".into(), json!(self.rest()));
            out.insert("how".into(), json!(HOW));
        } else if self.kind == KIND_CHANGE && !self.faces.is_empty() {
            out.insert(
                "applied".into(),
                json!([{"what": "what their words ask", "where": where_, "place": MARKED}]),
            );
            out.insert("rest_of_mesh".into(), json!(self.rest()));
            if !self.size_change.is_empty() {
                out.insert("size_change_there".into(), json!(self.size_change));
            }
        } else if self.kind == KIND_CHANGE {
            out.insert("kept_for_the_run".into(), json!(true));
            out.insert("no_marks".into(), json!(NO_MARKS));
        }
        if self.marks_lost {
            let lost = if self.kind == KIND_REVIEW {
                LOST_REVIEW
            } else {
                LOST
            };
            out.insert("marks_not_used".into(), json!(lost));
        }
        if !self.untied.is_empty() {
            out.insert(
                "marks_not_on_the_part".into(),
                json!({"which": self.untied, "said": OFF_THE_PART}),
            );
        }
        if self.one_place && self.spots > 1 {
            out.insert(
                "one_place_words_several_spots".into(),
                json!({"spots": self.spots, "done": SEVERAL_SPOTS}),
            );
        }
        if !self.whole_face_only.is_empty() {
            out.insert(
                "whole_face_not_only_the_spot".into(),
                json!({"faces": self.whole_face_only, "said": WHOLE_FACE}),
            );
        }
        if !self.cannot.is_empty() {
            let nothing = self.kind == KIND_CANNOT;
            let marks: Vec<i64> = self.cannot.iter().map(|(m, _)| *m).collect();
            out.insert(
                "cannot_at_a_spot".into(),
                json!({"what": self.cannot_words(), "marks": marks, "nothing_starts": nothing,
                       "said": if nothing { CANNOT_NOTHING } else { CANNOT_RUN }}),
            );
        }
        if self.flow_cannot_size_a_face {
            out.insert("flow_limit".into(), json!(FLOW_LIMIT));
        }
        if let Some(m) = self.minutes.filter(|m| *m != 0) {
            out.insert("last_run_took_minutes".into(), json!(m));
        }
        if self.read_by_run && self.kind == KIND_CHANGE {
            out.insert("read_by_the_run".into(), json!(READ_BY_RUN));
        }
        out.insert(
            "plain_version_that_is_exactly_right".into(),
            json!(self.plain(&where_)),
        );
        Ok(Value::Object(out))
    }

    /// `"; the last run took N min."` or `"."`.
    fn took(&self) -> String {
        self.minutes
            .filter(|m| *m != 0)
            .map_or(".".to_owned(), |m| format!("; the last run took {m} min."))
    }

    fn untied_line(&self, review: bool) -> Option<String> {
        let n = self.untied.len();
        if n == 0 {
            return None;
        }
        let marks = if n == 1 {
            "One mark is".to_owned()
        } else {
            format!("{n} marks are")
        };
        Some(if review {
            let at = if n == 1 { "there" } else { "at them" };
            format!("{marks} not on the part, so nothing will be made finer {at}.")
        } else {
            let left = if n == 1 { "it was" } else { "they were" };
            format!("{marks} not on the part, so {left} left out.")
        })
    }

    /// `plain_reply(f)` (`_plain_review` for a second look).
    fn plain(&self, where_: &str) -> String {
        if self.kind == KIND_ASK {
            return "No part was found under your marks, so nothing has started. A mark placed on the part's own \
                    surface ties the change to it."
                .into();
        }
        if self.kind == KIND_REVIEW {
            return self.plain_review(where_);
        }
        if self.kind == KIND_CANNOT {
            let said = format!(
                "This kind of mesh can't make {} at one spot, so nothing has started and your mesh ",
                self.cannot_words()
            );
            return said + "stays as it is.";
        }
        let mut out = Vec::new();
        if !self.each_mark.is_empty() {
            let parts: Vec<String> = self
                .each_mark
                .iter()
                .take(6)
                .map(|(m, asked, at)| {
                    let on = if at.is_empty() {
                        String::new()
                    } else {
                        format!(" on {at}")
                    };
                    format!("mark {m}: {asked}{on}")
                })
                .collect();
            let lead = if self.read_by_run {
                "This is read into how your part is meshed - "
            } else {
                "This is done at your marks only - "
            };
            let rest = if self.read_by_run {
                READ_SAID
            } else {
                REST_SAID
            };
            out.push(format!("{lead}{}. {rest}", parts.join("; ")));
        } else if !self.faces.is_empty() && !self.size_change.is_empty() {
            let step = if self.size_change == SIZE_STEP_COARSER {
                "Coarser"
            } else {
                "Finer"
            };
            out.push(format!(
                "{step} on {where_} only, {}. {REST_SAID}",
                self.size_change
            ));
        } else if !self.faces.is_empty() && self.read_by_run {
            out.push(format!(
                "That is read into how your part is meshed, starting from {where_}. {READ_SAID}"
            ));
        } else if !self.faces.is_empty() {
            out.push(format!("That change is made on {where_} only. {REST_SAID}"));
        } else if self.read_by_run {
            out.push(format!(
                "That is read into how your part is meshed. {READ_SAID}"
            ));
        } else {
            out.push(
                "That is kept as a requirement of the new run, and the result will say what came of it.".into(),
            );
        }
        if self.marks_lost {
            out.push(
                "Your marks were not used: the part's list of faces from the upload is no longer kept, so the change \
                 goes from your words alone."
                    .into(),
            );
        }
        out.extend(self.untied_line(false));
        if self.one_place && self.spots > 1 {
            out.push(format!(
                "You marked {} separate spots, so it goes on all of them.",
                self.spots
            ));
        }
        if !self.whole_face_only.is_empty() {
            let faces: Vec<&str> = self
                .whole_face_only
                .iter()
                .take(3)
                .map(String::as_str)
                .collect();
            out.push(format!(
                "This kind of mesh can only change a whole face, so {} will be changed as a whole, not only your spot.",
                faces.join(", ")
            ));
        }
        if !self.cannot.is_empty() {
            out.push(format!(
                "This kind of mesh can't make {} at one spot, so the new run won't do that part.",
                self.cannot_words()
            ));
        }
        if self.flow_cannot_size_a_face {
            out.push(
                "This flow mesher can't size one face on its own, so the result will say what it did there.".into(),
            );
        }
        out.push(format!("{ON_THE_CARD}{}", self.took()));
        out.join(" ")
    }

    /// `_plain_review(f)`.
    fn plain_review(&self, where_: &str) -> String {
        let many = self.spots > 1;
        let mut out = Vec::new();
        if self.faces.is_empty() {
            out.push(
                "A second look goes to the mesh where you marked it, then it is rebuilt, with everything else you \
                 asked for kept."
                    .to_owned(),
            );
        } else {
            let spots = if many { "spots" } else { "spot" };
            let those = if many { "those spots" } else { "that spot" };
            out.push(format!(
                "A second look goes to the {spots} you marked on {where_}."
            ));
            out.push(format!(
                "If nothing there is past a limit, the mesh is rebuilt finer at {those}, with everything else you asked \
                 for kept."
            ));
        }
        if self.marks_lost {
            out.push(
                "Your marks were not tied to faces: the part's list of faces from the upload is no longer kept, so \
                 nothing will be made finer there unless the second look finds something."
                    .into(),
            );
        }
        out.extend(self.untied_line(true));
        out.push(format!("{ON_THE_CARD}{}", self.took()));
        out.join(" ")
    }

    /// `card_rows(f)`.
    fn rows(&self, where_: &str) -> Value {
        let mut rows = Vec::new();
        if self.each_mark.is_empty() {
            let change = match (self.words.is_empty(), self.kind == KIND_REVIEW) {
                (false, _) => self.words.as_str(),
                (true, true) => "a second look at the marked spots",
                (true, false) => "the marked spots",
            };
            rows.push(json!(["Change", change]));
            if !where_.is_empty() {
                rows.push(json!(["Where", where_]));
            }
        } else {
            for (m, asked, at) in self.each_mark.iter().take(6) {
                let on = if at.is_empty() {
                    String::new()
                } else {
                    format!(" on {at}")
                };
                rows.push(json!([format!("Mark {m}"), format!("{asked}{on}")]));
            }
        }
        if self.kind == KIND_REVIEW {
            rows.push(json!([
                "Then",
                "the mesh is rebuilt, finer there if nothing is past a limit"
            ]));
        }
        if let Some(m) = self.minutes.filter(|m| *m != 0) {
            rows.push(json!(["Last run", format!("{m} min")]));
        }
        Value::Array(rows)
    }
}

/// `payload.get(key)`: AttributeError for what is no mapping.
fn get(payload: &Value, key: &str) -> R<Value> {
    at(payload, key)
}

/// `CR.cannot_here(asks, engine=engine, flow=flow)`.
fn cannot_here(asks: &[Option<MarkAsk>], engine: &str, flow: bool) -> Vec<(i64, String)> {
    if !flow || engine.is_empty() || REWORK_ENGINES.contains(&engine) {
        return Vec::new();
    }
    let mut out = Vec::new();
    for (i, a) in (1..).zip(asks) {
        for sub in a.iter().flat_map(MarkAsk::asks) {
            if BUILT_MESH_KINDS.contains(&sub.kind) {
                out.push((i, sub.plain()));
            }
        }
    }
    out
}

/// `CR.nothing_else_asked(flags, asks, cannot, comment)`.
fn nothing_else_asked(
    flags: &[Value],
    asks: &[Option<MarkAsk>],
    cannot: &[(i64, String)],
    comment: &str,
) -> R<bool> {
    if cannot.is_empty() || flags.is_empty() {
        return Ok(false);
    }
    let all: usize = asks.iter().flatten().map(|a| a.asks().len()).sum();
    if all != cannot.len() {
        return Ok(false);
    }
    for (f, a) in flags.iter().zip(asks) {
        if a.is_none() && !collapse(&text(&at_or(f, "note")?)?).is_empty() {
            return Ok(false);
        }
    }
    if strip(comment).is_empty() {
        return Ok(true);
    }
    let shared = mark_asks_rs::port::uses_shared(Value::Array(flags.to_vec()))?;
    Ok(shared || !is_change(comment))
}

/// `CR.spot_whole_face(flags, marks, asks, payload=payload)` (the engine put in the payload as the route puts it).
fn spot_whole_face(
    flags: &[Value],
    marks: &[Mark],
    asks: &[Option<MarkAsk>],
    payload: &Value,
    engine: &str,
) -> R<Vec<String>> {
    let fea = text(&get(payload, "purpose")?)? == FEA_PURPOSE;
    let shell = fea
        && matches!(
            lower(&text(&get(payload, "mesh_as")?)?).as_str(),
            "shell" | "mixed"
        );
    let engine = if engine.is_empty() {
        text(&get(payload, "mesh_engine")?)?
    } else {
        engine.to_owned()
    };
    let mut out: Vec<String> = Vec::new();
    for ((f, m), a) in flags.iter().zip(marks).zip(asks) {
        let kind = a.as_ref().map(|a| a.kind);
        let picked =
            ground_plane_rs::port::dict(f).is_some_and(|f| f.get("faces").is_some_and(truthy));
        if !matches!(kind, Some("finer" | "coarser" | "size")) || picked {
            continue;
        }
        if fea && !shell && kind != Some("coarser") {
            continue;
        }
        if !fea && SPOT_ENGINES.contains(&engine.as_str()) {
            continue;
        }
        if let Some(face) = m.faces.first() {
            let plain = plain_face(face)?;
            if !out.contains(&plain) {
                out.push(plain);
            }
        }
    }
    Ok(out)
}

/// `_facts_of(flags, comment, marks, no_map, payload=..., review=..., engine=...)` with the run's minutes known.
fn facts_of(
    flags: &[Value],
    comment: &Value,
    marks: &[Mark],
    no_map: bool,
    payload: &Value,
    minutes: Option<i64>,
    review: bool,
    engine: &str,
) -> R<Facts> {
    let faces = faces_of(marks)?;
    let marks_lost = !flags.is_empty() && no_map;
    let said = text(comment)?;
    let words = head(&collapse(&said), 600);
    let untied_marks: Vec<i64> = marks
        .iter()
        .filter(|m| m.faces.is_empty())
        .map(|m| m.ordinal)
        .collect();
    if review {
        return Ok(Facts {
            kind: KIND_REVIEW,
            words,
            untied: if marks_lost { Vec::new() } else { untied_marks },
            spots: separate_spots(marks)?,
            faces,
            marks: flags.len(),
            minutes,
            marks_lost,
            ..Facts::default()
        });
    }
    let asks = if flags.is_empty() {
        Vec::new()
    } else {
        asks_for(&Value::Array(flags.to_vec()), comment)?
    };
    let mut kind = if !flags.is_empty() && faces.is_empty() && !marks_lost {
        KIND_ASK
    } else {
        KIND_CHANGE
    };
    let flow = text(&get(payload, "purpose")?)? != FEA_PURPOSE;
    let engine_here = if engine.is_empty() {
        text(&get(payload, "mesh_engine")?)?
    } else {
        engine.to_owned()
    };
    let cannot = cannot_here(&asks, &engine_here, flow);
    if kind == KIND_CHANGE && nothing_else_asked(flags, &asks, &cannot, &said)? {
        kind = KIND_CANNOT;
    }
    let own = flags.iter().any(|f| {
        ground_plane_rs::port::dict(f).is_some_and(|f| {
            ["note", "ask", "size_mm"]
                .iter()
                .any(|k| f.get(*k).is_some_and(truthy))
        })
    });
    let mut plain: Vec<String> = Vec::new();
    for a in asks.iter().flatten() {
        let p = a.plain();
        if !plain.contains(&p) {
            plain.push(p);
        }
    }
    let mut each_mark = Vec::new();
    if own || plain.len() > 1 {
        for (m, a) in marks.iter().zip(&asks) {
            let Some(a) = a else { continue };
            let cannot_here = cannot.iter().any(|(c, _)| *c == m.ordinal)
                && a.asks().iter().all(|s| BUILT_MESH_KINDS.contains(&s.kind));
            if cannot_here {
                continue;
            }
            let at = m
                .faces
                .iter()
                .take(3)
                .map(plain_face)
                .collect::<R<Vec<_>>>()?;
            each_mark.push((m.ordinal, a.plain(), at.join(", ")));
        }
    }
    let whole = spot_whole_face(flags, marks, &asks, payload, engine)?;
    let mut said_all = vec![said.clone()];
    for f in flags {
        if let Some(f) = ground_plane_rs::port::dict(f) {
            said_all.push(text(f.get("note").unwrap_or(&Value::Null))?);
        }
    }
    let read_by_run = kind == KIND_CHANGE
        && (asks
            .iter()
            .flatten()
            .any(|a| a.asks().iter().any(|s| s.kind == "words"))
            || asks_more_than_sizes(&said_all.join(" "))?);
    let tied = !faces.is_empty();
    let mesh_engine = get(payload, "mesh_engine")?;
    let flow_cannot_size_a_face = tied && flow && truthy(&mesh_engine) && {
        let e = lower(strip(&py_str(&mesh_engine)?));
        e != "cfmesh" && e != "bodyfit"
    };
    Ok(Facts {
        kind,
        words,
        marks: flags.len(),
        untied: if tied { untied_marks } else { Vec::new() },
        spots: separate_spots(marks)?,
        one_place: ONE_PLACE_RX.on(&collapse(&said)),
        flow_cannot_size_a_face,
        minutes,
        size_change: if tied && !flow { size_step(&said) } else { "" },
        marks_lost,
        each_mark,
        whole_face_only: whole,
        read_by_run,
        cannot,
        faces,
    })
}

/// The wrappers' answer: `{"kind", "faces", "untied", "last_run_minutes", "where", "told", "rows", "said"}`.
fn told_of(f: &Facts, comment: &Value) -> R<Value> {
    let where_ = f.where_()?;
    let words = strip(&text(comment)?).to_owned();
    let said = if f.marks == 0 {
        words
    } else {
        let s = if f.marks == 1 { "" } else { "s" };
        let at = if where_.is_empty() {
            String::new()
        } else {
            format!(": {where_}")
        };
        let note = format!("{} spot{s} marked{at}", f.marks);
        if words.is_empty() {
            note
        } else {
            format!("{words}\n\n{note}")
        }
    };
    let faces: Vec<Value> = f.faces.iter().cloned().map(Value::Object).collect();
    Ok(json!({
        "kind": f.kind,
        "faces": faces,
        "untied": f.untied,
        "last_run_minutes": f.minutes,
        "where": where_,
        "told": f.told()?,
        "rows": f.rows(&where_),
        "said": said,
    }))
}

/// Port of `change_told`.
pub fn change_told(
    comment: Value,
    payload: Value,
    created_us: Option<i64>,
    started_us: Option<i64>,
    ended_us: Option<i64>,
    review: Option<bool>,
    engine: Option<String>,
) -> Result<Value, String> {
    let minutes = minutes_of(times(created_us, started_us, ended_us)?);
    let engine = engine.unwrap_or_default();
    let facts = facts_of(
        &[],
        &comment,
        &[],
        true,
        &payload,
        minutes,
        review.unwrap_or(false),
        &engine,
    )?;
    told_of(&facts, &comment)
}

/// Port of `marks_told`.
#[expect(
    clippy::too_many_arguments,
    reason = "the original's own parameters, one each"
)]
pub fn marks_told(
    flags: Value,
    comment: Value,
    marks: Value,
    lost: Value,
    payload: Value,
    created_us: Option<i64>,
    started_us: Option<i64>,
    ended_us: Option<i64>,
    review: Option<bool>,
    final_result: Option<Value>,
) -> Result<Value, String> {
    let minutes = minutes_of(times(created_us, started_us, ended_us)?);
    let mut tied = Vec::new();
    for (ordinal, faces) in (1..).zip(iterate(&marks)?) {
        let faces = iterate(&faces)?
            .iter()
            .map(reply_did_rs::port::own_dict)
            .collect::<R<Vec<_>>>()?;
        tied.push(Mark { ordinal, faces });
    }
    let review = review.unwrap_or(false);
    let engine = if review {
        String::new()
    } else {
        delivered_engine(&final_result.unwrap_or_default())?
    };
    let flags = iterate(&flags)?;
    let facts = facts_of(
        &flags,
        &comment,
        &tied,
        truthy(&lost),
        &payload,
        minutes,
        review,
        &engine,
    )?;
    told_of(&facts, &comment)
}

// ------------------------------------------------------------------------------------------------ one card

/// `_said_with_its_place(note)`.
fn said_with_its_place(note: &Value) -> R<String> {
    let mut at_ = Vec::new();
    let picks = at(note, "picks")?;
    for p in iterate(if truthy(&picks) { &picks } else { &Value::Null }).unwrap_or_default() {
        if p.is_object() {
            let label = at(&p, "label")?;
            let named = if truthy(&label) { label } else { at(&p, "id")? };
            at_.push(if truthy(&named) {
                str_or_empty(&named)?
            } else {
                String::new()
            });
        }
    }
    let words = collapse(&str_or_empty(&at(note, "words")?)?);
    let at_ = at_.join(", ");
    Ok(if at_.is_empty() {
        words
    } else {
        format!("{words} (at {at_})")
    })
}

/// Port of `joined_bodies_of`: `joined_bodies(held, new)`.
pub fn joined_bodies_of(held: Value, new: Value) -> Result<Value, String> {
    let body = at(&held, "body")?;
    let first = if truthy(&body) {
        body
    } else {
        let notes = each(&at(&held, "notes")?)?;
        let said = notes
            .iter()
            .map(said_with_its_place)
            .collect::<R<Vec<_>>>()?;
        json!({"comment": said.join("\n")})
    };
    let (mut flags, mut words): (Vec<Value>, Vec<String>) = (Vec::new(), Vec::new());
    for b in [&first, &new] {
        let comment = strip(&str_or_empty(&at(b, "comment")?)?).to_owned();
        let marks = each(&at(b, "flags")?)?
            .iter()
            .map(reply_did_rs::port::own_dict)
            .collect::<R<Vec<_>>>()?;
        let bare = |f: &Map<String, Value>| {
            !f.get("note").is_some_and(truthy) && !f.get("ask").is_some_and(truthy)
        };
        let shared = marks.iter().any(bare);
        for mut f in marks {
            if !comment.is_empty() && bare(&f) {
                f.insert("note".into(), json!(head(&comment, 500)));
            }
            let f = Value::Object(f);
            if !flags.iter().any(|g| equal(g, &f)) {
                flags.push(f);
            }
        }
        if !comment.is_empty()
            && (!shared || comment.chars().count() > 500)
            && !words.contains(&comment)
        {
            words.push(comment);
        }
    }
    let comment = head(&words.join("\n"), 2000);
    Ok(json!({"flags": flags, "comment": comment, "mode": "rebuild"}))
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn doubt_and_change() {
        assert!(!is_change("this looks wrong"));
        assert!(!is_change("why is it so coarse here?"));
        assert!(is_change("looks off, make it hex"));
        assert!(is_change("would 2 mm do?"));
        assert!(!is_change("please check it"));
        assert!(is_change("I think it should be a shell"));
        assert_eq!(cell_words_out("fix the cells here"), "");
        assert_eq!(
            cell_words_out("fix the cells here and make it a shell"),
            "here and make it a shell"
        );
    }

    #[test]
    fn labels_and_minutes() {
        assert_eq!(
            plain_label("Face 27 · round Ø6.35 mm"),
            "the round face, Ø6.35 mm"
        );
        assert_eq!(
            plain_label("Face 3 · rounded edge R2 mm"),
            "the rounded edge, R2 mm"
        );
        assert_eq!(plain_label("Face 3"), "Face 3");
        assert_eq!(minutes_of([Some(0), None, Some(90 * SECOND_US)]), Some(2));
        assert_eq!(minutes_of([Some(0), None, Some(150 * SECOND_US)]), Some(2));
        assert_eq!(minutes_of([None, None, Some(1)]), None);
        assert!(at_us(Some(i64::MAX)).is_err());
        assert_eq!(true_div_million(1_500_000), 1.5);
        assert_eq!(size_step("make it finer"), SIZE_STEP_FINER);
        assert_eq!(size_step("2 mm finer"), "");
    }
}
