//! The Rust port of `src/meshpipeline/agents/intake/reply_did.py`: the did-list of a chat turn - what became of each
//! thing one message asked, from the plan step's facts, the turn's outcome and the "Your model" card.

#![forbid(unsafe_code)]

use std::sync::LazyLock;

use ground_plane_rs::port::{iterate, type_name};
use patch_names_rs::port::casefold;
use plan_talk_rs::port::{self as talk, at, at_or, either, general, joined, text_at};
use said_kind_rs::port::{Words, fold, get};
use serde_json::{Map, Value, json};
use turn_rs::port::py_str;
use unit_clarification_rs::port::lower;
use vocabulary_rs::port::{str_or_empty, truthy};

pub const SET: &str = "set";
pub const KEPT: &str = "kept_for_the_run";
pub const NOT_PLACED: &str = "not_placed";
pub const WAITING: &str = "waiting_for_a_click";
pub const NOT_POSSIBLE: &str = "not_possible";
pub const NOTHING: &str = "nothing_to_set";
pub const SET_DIFFERENTLY: &str = "set_differently";
const STATUSES: [&str; 7] = [
    SET,
    SET_DIFFERENTLY,
    KEPT,
    NOT_PLACED,
    WAITING,
    NOT_POSSIBLE,
    NOTHING,
];
/// `CARD_STALE`: the card is still reading the newest words.
const CARD_STALE: &str = "stale";
const CARD_READING: &str = concat!(
    "still being read into the user's model - the 'Your model' card shows what it becomes in a moment; ",
    "nothing of it is set yet"
);
const UNPLACED_WHY: &str =
    "not found on the model by its name yet - a click on it on the model sets it there";
/// How far a size the plan holds may be from the size asked and still be that size.
const SIZE_TOLERANCE: f64 = 0.3;

static ASKS_ADVICE: LazyLock<Words> = LazyLock::new(|| {
    Words::new(r"^\W*(?:what|whats|what's|how|hows|how's|why|which|is|are|does|do|should|would)\b")
});
static MM: LazyLock<Words> =
    LazyLock::new(|| Words::new(r"(\d+(?:\.\d+)?|\.\d+)\s*(?:mm|millimet(?:er|re)s?)\b"));

/// `v or {}`.
fn or_empty(v: Value) -> Value {
    if truthy(&v) { v } else { json!({}) }
}

/// The items of `v or ()`.
fn each(v: &Value) -> Result<Vec<Value>, String> {
    if truthy(v) {
        iterate(v)
    } else {
        Ok(Vec::new())
    }
}

/// Whether `v` is a mapping.
fn is_mapping(v: &Value) -> bool {
    get(v, "").is_some()
}

/// Whether an item's status sets something now.
pub fn sets(item: &Value) -> Result<bool, String> {
    let status = at(item, "status")?;
    Ok(status == SET || status == SET_DIFFERENTLY)
}

/// One thing the system did, its parts as they come.
#[derive(Default)]
struct Item<'a> {
    place: &'a str,
    why: &'a str,
    how: &'a str,
}

fn made(what: &str, status: &str, rest: Item) -> Value {
    let known = if STATUSES.contains(&status) {
        status
    } else {
        NOTHING
    };
    let mut out = json!({ "what": joined(what), "status": known });
    if !rest.place.is_empty() {
        out["where"] = json!(joined(rest.place));
    }
    if !rest.why.is_empty() {
        out["why"] = json!(joined(rest.why));
    }
    if !rest.how.is_empty() {
        out["how_the_place_was_found"] = json!(rest.how);
    }
    out
}

/// Port of `item`: one thing the system did (or could not do) with the message.
pub fn item(
    what: String,
    status: String,
    r#where: String,
    why: String,
    how: String,
) -> Result<Value, String> {
    let rest = Item {
        place: &r#where,
        why: &why,
        how: &how,
    };
    Ok(made(&what, &status, rest))
}

/// Port of `did_from_turn`: the did-list from the card's own account of one message.
pub fn did_from_turn(entries: Value) -> Result<Vec<Value>, String> {
    let mut out = Vec::new();
    for e in each(&entries)?.iter().filter(|e| is_mapping(e)) {
        let mut status = match text_at(e, "status")?.as_str() {
            "set" => SET,
            "set_differently" => SET_DIFFERENTLY,
            "waiting" => WAITING,
            _ => NOT_PLACED,
        };
        let mut why = text_at(e, "why")?;
        if status == NOT_PLACED && casefold(&why).starts_with("not possible") {
            // the card's "not possible: ..." row is no place still to click
            status = NOT_POSSIBLE;
        }
        if status == WAITING && why.is_empty() {
            why = "one click on the model says where".into();
        }
        let place = text_at(e, "where")?;
        out.push(made(
            &either(e, "asked", "quote")?,
            status,
            Item {
                place: &place,
                why: &why,
                how: "",
            },
        ));
    }
    Ok(out)
}

/// Port of `plain_of`: the did-list said plainly, one short sentence per item.
pub fn plain_of(did: Value) -> Result<String, String> {
    let mut said = Vec::new();
    for i in each(&did)? {
        let part = |key: &str| Ok::<_, String>(text_at(&i, key)?.trim_end_matches('.').to_owned());
        let (what, place, why) = (part("what")?, part("where")?, part("why")?);
        if what.is_empty() {
            continue;
        }
        let on = if place.is_empty() {
            String::new()
        } else {
            format!(" on {place}")
        };
        let because = if why.is_empty() {
            String::new()
        } else {
            format!(" - {why}")
        };
        said.push(match at(&i, "status")?.as_str() {
            Some(SET) => format!("{what}: set{on}."),
            Some(SET_DIFFERENTLY) => format!("{what}: the nearest there is{on}{because}."),
            Some(KEPT) => {
                format!("{what}: kept for the run; the result will say if it was applied.")
            }
            Some(NOT_PLACED | WAITING) => {
                format!(
                    "{what}: not set yet{because}. A click on the place on the model {}",
                    "sets it."
                )
            }
            Some(NOT_POSSIBLE) => format!("{what}: can't be done{because}."),
            _ => continue,
        });
    }
    Ok(said.join(" "))
}

/// `words in seen` of a set of texts: no text, and Python's error for what no set can hold.
fn held(words: &Value, seen: &[String]) -> Result<bool, String> {
    match type_name(words) {
        kind @ ("list" | "dict" | "set") => Err(format!("TypeError: unhashable type: '{kind}'")),
        _ => Ok(words.as_str().is_some_and(|w| seen.iter().any(|s| s == w))),
    }
}

/// Port of `did_from_plan_facts`: the did-list from the plan step's checklist facts.
pub fn did_from_plan_facts(f: Value) -> Result<Vec<Value>, String> {
    let mut out = Vec::new();
    for a in each(&at(&f, "applied")?)? {
        let place = text_at(&a, "place")?;
        let how = match place.as_str() {
            p if p.starts_with("YOUR guess") => {
                "a guess from their words: say it as a guess, and that a click on the model moves it"
            }
            "they clicked it on the model" => "they clicked it",
            "the whole model" => "the whole part",
            p => p,
        };
        let there = text_at(&a, "where")?;
        out.push(made(
            &text_at(&a, "what")?,
            SET,
            Item {
                place: &there,
                why: "",
                how,
            },
        ));
    }
    for a in each(&at(&f, "asks_in_this_message")?)? {
        let applied = at(&a, "will_be")? == "applied as a setting";
        let what = text_at(&a, "what")?;
        out.push(if applied {
            made(&what, SET, Item::default())
        } else {
            let why = text_at(&a, "why_not")?;
            made(
                &what,
                NOT_POSSIBLE,
                Item {
                    why: &why,
                    ..Item::default()
                },
            )
        });
    }
    let because = |why: &str, what: &str, status: &str| {
        made(
            what,
            status,
            Item {
                why,
                ..Item::default()
            },
        )
    };
    for line in each(&at(&f, "flow_lines")?)? {
        out.push(because(
            "the flow mesher reads it when the run starts; the result says if it was applied",
            &py_str(&line)?,
            KEPT,
        ));
    }
    let several = each(&at(&f, "which_one")?)?;
    let mut waiting = Vec::new();
    for w in &several {
        waiting.push(text_at(w, "words")?);
    }
    let missing = each(&at(&f, "none_found")?)?;
    let mut none = Vec::new();
    for n in &missing {
        none.push(text_at(n, "words")?);
    }
    for (w, words) in several.iter().zip(&waiting) {
        let noun = at(w, "noun")?;
        let noun = if truthy(&noun) {
            py_str(&noun)?
        } else {
            "places".into()
        };
        let many = py_str(&at(w, "how_many_there_are")?)?;
        let why = format!(
            "the part has {many} {noun} like that; one {}",
            "click on the model says which"
        );
        out.push(because(&why, words, WAITING));
    }
    for (n, words) in missing.iter().zip(&none) {
        let has = text_at(n, "what_the_part_has")?;
        let kind = at(n, "kind_asked_for")?;
        let kind = if truthy(&kind) {
            py_str(&kind)?
        } else {
            "such places".into()
        };
        let has = if has.is_empty() {
            has
        } else {
            format!(" (it has {has})")
        };
        let why = format!("the part has no {kind}{has}; a click on the face they mean places it");
        out.push(because(&why, words, NOT_PLACED));
    }
    for words in each(&at(&f, "could_not_place")?)? {
        if !held(&words, &waiting)? && !held(&words, &none)? {
            let why = "could not tell where that is; a click on the model places it";
            out.push(because(why, &py_str(&words)?, NOT_PLACED));
        }
    }
    let their_words = || text_at(&or_empty(at(&f, "message")?), "words");
    if truthy(&at(&f, "kept_for_the_run")?) {
        let mut any = false;
        for i in &out {
            any |= sets(i)?;
        }
        if !any {
            let why = "nothing reads it before the run on this route; the result says whether this mesher could apply it";
            out.push(because(why, &their_words()?, KEPT));
        }
    }
    let nothing = at(&f, "sets_nothing")?;
    if is_mapping(&nothing) {
        out.push(because(
            &text_at(&nothing, "what_happens")?,
            &their_words()?,
            NOTHING,
        ));
    }
    let not_by_meshing = at(&f, "not_by_meshing")?;
    if truthy(&not_by_meshing) {
        out.push(because(
            &py_str(&not_by_meshing)?,
            &their_words()?,
            NOT_POSSIBLE,
        ));
    }
    Ok(out)
}

/// `_squash`: a text's letters and numbers alone, in lower case.
fn squash(text: &str) -> String {
    let low = lower(text);
    let kinds = fold(&low);
    let kept = low
        .chars()
        .zip(kinds.chars())
        .filter(|(_, k)| k.is_ascii_alphanumeric());
    kept.map(|(c, _)| c).collect()
}

/// Whether a card's row was read from these words: its quote stands in them, or they in it.
fn from_these(row: &Value, words: &str) -> Result<bool, String> {
    let quote = squash(&text_at(row, "quote")?);
    Ok(!quote.is_empty() && (words.contains(&quote) || quote.contains(words)))
}

/// `str((r.get("target") or {}).get("kind") or "")`.
fn target_kind(row: &Value) -> Result<String, String> {
    str_or_empty(&at_or(&at(row, "target")?, "kind")?)
}

/// Port of `downgrade_by_card`: a set item the card holds as not found or not possible is never said as set.
pub fn downgrade_by_card(did: Value, card_rows: Value, said: String) -> Result<Vec<Value>, String> {
    let words = squash(&said);
    if words.is_empty() {
        return iterate(&did);
    }
    let mut bad = None;
    for r in each(&card_rows)? {
        if !is_mapping(&r) || !from_these(&r, &words)? {
            continue;
        }
        let unplaced = target_kind(&r)? == "unplaced";
        if (unplaced || text_at(&r, "status")? == "not_possible") && bad.is_none() {
            bad = Some((r, unplaced));
        }
    }
    let Some((r, unplaced)) = bad else {
        return iterate(&did);
    };
    let mut why = text_at(&r, "why")?;
    if why.is_empty() {
        why = if unplaced {
            "not found on the part yet; a click on the model places it"
        } else {
            "no mesh setting makes it"
        }
        .into();
    }
    let status = if unplaced { NOT_PLACED } else { NOT_POSSIBLE };
    iterate(&did)?
        .into_iter()
        .map(|i| {
            if sets(&i)? {
                with(i, status, &why)
            } else {
                Ok(i)
            }
        })
        .collect()
}

/// `{**i, "status": status, "why": why}`.
fn with(item: Value, status: &str, why: &str) -> Result<Value, String> {
    let mut out = own_dict(&item)?;
    out.insert("status".into(), json!(status));
    out.insert("why".into(), json!(why));
    Ok(Value::Object(out))
}

/// `dict(v)`, its keys as words.
fn own_dict(v: &Value) -> Result<Map<String, Value>, String> {
    let kind = type_name(v);
    if !truthy(v) && !matches!(kind, "dict" | "list" | "tuple" | "str" | "set" | "bytes") {
        return Err(format!("TypeError: '{kind}' object is not iterable"));
    }
    let pairs = unit_clarification_rs::port::py_dict(&Some(v.clone()))?;
    pairs
        .into_iter()
        .map(|(k, x)| Ok((py_str(&k)?, x)))
        .collect()
}

/// Port of `their_asks`: the card's list with the rows that were a question for advice left out.
pub fn their_asks(view: Option<Value>) -> Result<Option<Value>, String> {
    let Some(view) = view.filter(is_mapping) else {
        return Ok(None);
    };
    let mut rows = Vec::new();
    for r in each(&at(&view, "rows")?)? {
        if !is_mapping(&r) || !ASKS_ADVICE.found(&fold(&either(&r, "quote", "words")?)) {
            rows.push(r);
        }
    }
    let mut out = own_dict(&view)?;
    out.insert("rows".into(), Value::Array(rows));
    Ok(Some(Value::Object(out)))
}

/// Port of `rows_of_card`: the rows a card (or its view) holds.
pub fn rows_of_card(card: Option<Value>) -> Result<Vec<Value>, String> {
    let card = or_empty(card.unwrap_or_default());
    let mut rows = at(&card, "rows")?;
    if !truthy(&rows) {
        rows = at_or(&at(&card, "view")?, "rows")?;
    }
    let kept = each(&rows)?;
    kept.iter()
        .filter(|r| is_mapping(r))
        .map(|r| own_dict(r).map(Value::Object))
        .collect()
}

/// Port of `card_rows_for`: the card's rows read from these words.
pub fn card_rows_for(rows: Value, said: String) -> Result<Vec<Value>, String> {
    let words = squash(&said);
    let mut out = Vec::new();
    if words.is_empty() {
        return Ok(out);
    }
    for r in each(&rows)? {
        if from_these(&r, &words)? {
            out.push(Value::Object(own_dict(&r)?));
        }
    }
    Ok(out)
}

/// Port of `did_from_card`: what this message set, as the card holds it.
pub fn did_from_card(rows: Value, said: String) -> Result<Vec<Value>, String> {
    let mut out = Vec::new();
    for r in card_rows_for(rows, said.clone())? {
        let target = Some(at(&r, "target")?)
            .filter(is_mapping)
            .unwrap_or_else(|| json!({}));
        let (kind, name) = (text_at(&target, "kind")?, text_at(&target, "name")?);
        let mut what = either(&r, "what", "quote")?;
        if what.is_empty() {
            what.clone_from(&said);
        }
        let (status, why) = (text_at(&r, "status")?, text_at(&r, "why")?);
        let or = |fallback: &'static str| {
            if why.is_empty() {
                fallback.to_owned()
            } else {
                why.clone()
            }
        };
        let (status, place, why, how) = match status.as_str() {
            _ if kind == "unplaced" => {
                let place = name
                    .split_once(':')
                    .map_or(name.as_str(), |(_, p)| talk_strip(p));
                (NOT_PLACED, place, or(UNPLACED_WHY), "")
            }
            "not_possible" => (
                NOT_POSSIBLE,
                name.as_str(),
                or("no mesh setting makes it"),
                "",
            ),
            "next_best" => (SET_DIFFERENTLY, name.as_str(), why, ""),
            "applied" => (
                SET,
                name.as_str(),
                String::new(),
                "as the 'Your model' card shows it",
            ),
            _ => (
                KEPT,
                name.as_str(),
                "noted on the 'Your model' card; it sets no mesh size".into(),
                "",
            ),
        };
        out.push(made(
            &what,
            status,
            Item {
                place,
                why: &why,
                how,
            },
        ));
    }
    Ok(out)
}

/// `s.strip()`.
fn talk_strip(s: &str) -> &str {
    s.trim_matches(|c: char| c.is_whitespace() || matches!(c, '\u{1c}'..='\u{1f}'))
}

/// Port of `still_reading`: the card has not read this message yet, so nothing of it is said as set.
pub fn still_reading(did: Value) -> Result<Vec<Value>, String> {
    let all = each(&did)?;
    all.into_iter()
        .map(|i| {
            if sets(&i)? {
                with(i, WAITING, CARD_READING)
            } else {
                own_dict(&i).map(Value::Object)
            }
        })
        .collect()
}

/// Port of `did_by_card`: the did-list as the card stands.
pub fn did_by_card(did: Value, card: Option<Value>, said: String) -> Result<Vec<Value>, String> {
    let card = Value::Object(own_dict(&or_empty(card.unwrap_or_default()))?);
    let status = at(&card, "status")?;
    let status = if truthy(&status) {
        py_str(&status)?
    } else {
        "none".into()
    };
    if status == "none" {
        return iterate(&did);
    }
    if status == CARD_STALE {
        return still_reading(did);
    }
    let rows = Value::Array(rows_of_card(Some(card))?);
    let mine = did_from_card(rows.clone(), said.clone())?;
    if mine.is_empty() {
        downgrade_by_card(did, rows, said)
    } else {
        Ok(mine)
    }
}

/// `_sizes_in`: every number held in a value, however deep.
fn sizes_in(v: &Value) -> Result<Vec<f64>, String> {
    let inner = match type_name(v) {
        "int" | "float" => return Ok(vec![talk::number(v)?]),
        "list" | "tuple" => iterate(v)?,
        "dict" => own_dict(v)?.into_iter().map(|(_, x)| x).collect(),
        _ => return Ok(Vec::new()),
    };
    let mut out = Vec::new();
    for x in &inner {
        out.extend(sizes_in(x)?);
    }
    Ok(out)
}

/// `_MM.findall(what)` as numbers.
fn sizes_said(what: &str) -> Result<Vec<f64>, String> {
    let chars: Vec<char> = what.chars().collect();
    let mut out = Vec::new();
    for groups in MM.groups(&fold(what)) {
        if let Some((from, to)) = groups.get(1).copied().flatten() {
            out.push(talk::number(&json!(
                chars[from..to].iter().collect::<String>()
            ))?);
        }
    }
    Ok(out)
}

/// Port of `agree_with_plan`: the did-list held to a plan worked out with the user's requirements so far.
pub fn agree_with_plan(did: Value, planned: Option<Value>) -> Result<Vec<Value>, String> {
    let mut out = Vec::new();
    for i in each(&did)? {
        out.push(Value::Object(own_dict(&i)?));
    }
    let p = planned.filter(is_mapping).unwrap_or_else(|| json!({}));
    if !truthy(&at(&p, "planned")?) {
        return Ok(out);
    }
    let mut unmatched = Vec::new();
    for q in each(&at(&p, "not_matched_by_any_setting")?)? {
        unmatched.push(casefold(&joined(&py_str(&q)?)));
    }
    let mut kept = Vec::new();
    for key in ["size_mm", "finest_mm", "edges_mm", "sizes_mm"] {
        kept.extend(sizes_in(&at(&p, key)?)?.into_iter().filter(|x| *x > 0.0));
    }
    kept.sort_by(f64::total_cmp);
    for i in &mut out {
        if !sets(i)? {
            continue;
        }
        let what = casefold(&joined(&text_at(i, "what")?));
        let in_it = |q: &String| !q.is_empty() && (what.contains(q.as_str()) || q.contains(&what));
        if !what.is_empty() && unmatched.iter().any(in_it) {
            i["status"] = json!(NOT_POSSIBLE);
            i["why"] = json!("the plan matched these words to no setting, so they are not in it");
            continue;
        }
        let asked = sizes_said(&what)?;
        let [asked] = asked[..] else { continue };
        let near = |h: &f64| (h - asked).abs() <= SIZE_TOLERANCE * asked;
        if at(i, "status")? == SET && !kept.is_empty() && asked > 0.0 && !kept.iter().any(near) {
            kept.dedup();
            let sizes: Vec<String> = kept
                .iter()
                .map(|h| general(&json_float(*h)))
                .collect::<Result<_, _>>()?;
            let asked = general(&json_float(asked))?;
            i["status"] = json!(SET_DIFFERENTLY);
            i["why"] = json!(format!(
                "the plan as worked out holds {} mm, not {asked} mm",
                sizes.join(", ")
            ));
        }
    }
    Ok(out)
}

/// A float as the bindings carry it.
fn json_float(x: f64) -> Value {
    if x.is_infinite() {
        json!({ "$num": "Infinity" })
    } else {
        json!(x)
    }
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn a_size_the_plan_does_not_hold_is_set_differently() {
        let did = json!([{ "what": "2 mm elements", "status": SET }, { "what": "keep it nice", "status": SET }]);
        let plan = json!({ "planned": "yes", "sizes_mm": [5, 4.0, 5.0], "not_matched_by_any_setting": ["Nice"] });
        let got = agree_with_plan(did, Some(plan)).unwrap();
        assert_eq!(
            got[0]["why"],
            "the plan as worked out holds 4, 5 mm, not 2 mm"
        );
        assert_eq!(got[0]["status"], SET_DIFFERENTLY);
        assert_eq!(got[1]["status"], NOT_POSSIBLE);
    }

    #[test]
    fn the_cards_rows_say_what_a_message_set() {
        let card = json!({ "status": "ready", "rows": [{ "quote": "2 mm on the lip", "target": { "kind": "unplaced", "name": "not found: the lip" } }] });
        let did = did_by_card(json!([]), Some(card), "2 mm on the lip, please".into()).unwrap();
        assert_eq!(did[0]["status"], NOT_PLACED);
        assert_eq!(did[0]["where"], "the lip");
        let set = json!([{ "what": "x", "status": SET }]);
        let stale =
            did_by_card(set.clone(), Some(json!({ "status": "stale" })), "x".into()).unwrap();
        assert_eq!(stale[0]["status"], WAITING);
        assert_eq!(
            did_by_card(set.clone(), None, "x".into()).unwrap(),
            [json!({ "what": "x", "status": SET })]
        );
    }

    #[test]
    fn the_list_is_said_plainly() {
        let did = json!([{ "what": "1 mm.", "status": SET, "where": "Face 3" }, { "what": "rows", "status": NOT_POSSIBLE, "why": "no setting." }]);
        assert_eq!(
            plain_of(did).unwrap(),
            "1 mm: set on Face 3. rows: can't be done - no setting."
        );
    }

    #[test]
    fn a_question_for_advice_is_no_ask() {
        let view = json!({ "rows": [{ "quote": "What size is best?" }, { "quote": "can you do 1 mm" }], "status": "done" });
        assert_eq!(
            their_asks(Some(view)).unwrap().unwrap()["rows"],
            json!([{ "quote": "can you do 1 mm" }])
        );
    }
}
