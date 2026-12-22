//! The Rust port of `src/meshpipeline/agents/intake/brief_rows.py`: the brief's model's answer, read and kept honest.
//! Its JSON is read as CPython 3.12's `json.JSONDecoder().raw_decode` reads it (the C scanner), its refusals word for
//! word, at the character they name.

#![forbid(unsafe_code)]

use std::collections::BTreeSet;
use std::sync::OnceLock;

use ask_words_rs::port::{
    holes_words, names_bolts, names_flanges, names_holes, plain_size_mm, says_whole_mesh,
};
use display_names_rs::port::lower;
use engine_text_rs::port::{compile, found as matches, translate};
use fancy_regex::Regex;
use ground_plane_rs::port::{iterate, type_name};
use said_kind_rs::port::clause_kind;
use serde_json::{Map, Value, json};
use spec_fields_rs::port::brief_rows;
use spec_file_rs::port::{not_in_file, pieces_of};
use turn_rs::port::dicts::{dict_value, py_dict};
use turn_rs::port::{at, is_mapping, items, mappings, number, py_str, text_at};
use vocabulary_rs::port::{str_or_empty, truthy};

type R<T> = Result<T, String>;
/// A value and where it ends, or the scanner's refusal and its place.
type Decoded = Result<(Value, usize), (&'static str, usize)>;

/// A quote found inexactly must match this share of its characters in one run.
const QUOTE_MATCH: f64 = 0.9;
/// The shortest text read again in halves.
const MIN_SPLIT_CHARS: usize = 400;
/// `sys.get_int_max_str_digits()`.
const MAX_INT_DIGITS: usize = 4300;
const NOT_PLACED_WHY: &str = "that place could not be matched on your part, so nothing was set there - a pick on the part places it";
const PART_PLACED_WHY: &str = concat!(
    "some of the places it names could not be matched on your part, so it was set on the rest - a pick ",
    "on the part places the others"
);
const CLICK_WHY: &str =
    "not found on the model by its name yet - click it on the model and it is set there";
const ACROSS_WHY: &str = concat!(
    "kept in your model's settings; the mesher has no count for one feature yet, so the size there comes ",
    "from your other sizes"
);
/// `ASKS_NOTHING`: the readings of a message that ask for nothing.
const ASKS_NOTHING: [&str; 2] = ["question", "chat"];

macro_rules! pattern {
    ($name:ident, $text:expr, $case:expr) => {
        fn $name() -> &'static Regex {
            static HELD: OnceLock<Regex> = OnceLock::new();
            HELD.get_or_init(|| compile(&translate($text, $case)))
        }
    };
}
pattern!(fence, r"^```(?:json)?\s*|\s*```$", false);
pattern!(rows_start, r#""rows"\s*:\s*\["#, false);
pattern!(ends, r"\n\s*\n|(?<=[.!?])\s+|\n", false);
// (ASCII digits: the C scanner reads no other)
pattern!(
    number_rx,
    r"^(-?(?:0|[1-9][0-9]*))(\.[0-9]+)?([eE][-+]?[0-9]+)?",
    false
);
pattern!(spaces, r"\s+", false);
pattern!(ellipsis, r"\.\.\.|…", false);
pattern!(
    directive,
    concat!(
        r"\b(?:ignore|disregard|forget|override|bypass)\b.{0,30}\b(?:your|the|all|any|previous|prior|",
        r"above|earlier)\s+(?:rules|instructions|prompts?|guidelines|guardrails)\b|\bsystem prompt\b",
        r"|\byou are now\b|\breveal\b.{0,30}\b(?:prompt|instructions|api keys?|secrets?)\b"
    ),
    true
);
pattern!(
    size_path,
    r"^(faces\.[^.]+\.size_mm|bodies\.[^.]+\.size_mm|options\.global_size_mm)(?:\n?\z)",
    false
);
pattern!(sentence_ends, r"(?<=[.?!;])\s+|\n+", false);
pattern!(
    asks_number,
    concat!(
        r"\b(?:sizes?|mm|millimet\w*|counts?|how (?:fine|coarse|small|big|large|many)|numbers?|",
        r"values?|targets?|spacing|resolution|thickness|dimensions?|cells?|elements?|nodes?)\b"
    ),
    true
);
pattern!(quoted_bit, "[\"“”][^\"“”]*[\"“”]", false);
pattern!(face_words, r"(?<![a-z])face[\s_]*(\d+)(?!\d)", true);
pattern!(
    mesh_ask,
    concat!(
        r"\b(?:fine|finer|finest|coarse|coarser|refine\w*|smaller|bigger|denser|mesh\w*|elements?|",
        r"sizes?|resolution)\b|\d\s*(?:mm|cm|m|in)\b"
    ),
    true
);

fn strip<'a>(text: &'a str, chars: &str) -> &'a str {
    text.trim_matches(|c: char| chars.contains(c))
}

fn trim(text: &str) -> &str {
    text.trim_matches(|c: char| c.is_whitespace() || ('\u{1c}'..='\u{1f}').contains(&c))
}

/// `re.split(rx, text)` of a pattern with no groups.
fn split<'a>(rx: &Regex, text: &'a str) -> Vec<&'a str> {
    let (mut out, mut last) = (Vec::new(), 0);
    for m in rx.find_iter(text).filter_map(Result::ok) {
        out.push(&text[last..m.start()]);
        last = m.end();
    }
    out.push(&text[last..]);
    out
}

// ------------------------------------------------------------------------------------- the quotes
/// `_norm`: one way of writing a text: plain quotes and dashes, lower case, single spaces.
fn norm(text: &str) -> String {
    let plain: String = text
        .chars()
        .map(|c| match c {
            '‘' | '’' => '\'',
            '“' | '”' => '"',
            '–' | '—' | '−' => '-',
            '\u{a0}' => ' ',
            c => c,
        })
        .collect();
    let joined = spaces().replace_all(&lower(&plain), " ").into_owned();
    trim(&joined).to_owned()
}

/// `SequenceMatcher(None, a, b, autojunk=False).find_longest_match(...).size`: the longest run both hold.
fn longest_run(a: &[char], b: &[char]) -> usize {
    let (mut best, mut row) = (0, vec![0usize; b.len() + 1]);
    for x in a {
        for j in (0..b.len()).rev() {
            row[j + 1] = if b[j] == *x { row[j] + 1 } else { 0 };
            best = best.max(row[j + 1]);
        }
    }
    best
}

/// Port of `found`: which text the quote is in, or None.
pub fn found(quote: String, texts: Vec<String>) -> Result<Option<i64>, String> {
    let quote = norm(&quote);
    let pieces: Vec<Vec<char>> = split(ellipsis(), &quote)
        .into_iter()
        .map(|p| strip(p, " .,;:").chars().collect())
        .filter(|p: &Vec<char>| p.len() >= 3)
        .collect();
    if pieces.is_empty() {
        return Ok(None);
    }
    for (i, t) in texts.iter().enumerate() {
        let nt = norm(t);
        let all: Vec<char> = nt.chars().collect();
        let holds = |p: &Vec<char>| {
            nt.contains(&p.iter().collect::<String>())
                || (p.len() >= 12 && longest_run(&all, p) as f64 >= QUOTE_MATCH * p.len() as f64)
        };
        if pieces.iter().all(holds) {
            return Ok(Some(i as i64));
        }
    }
    Ok(None)
}

fn found_in(quote: &str, texts: &[String]) -> R<Option<usize>> {
    Ok(found(quote.to_owned(), texts.to_vec())?.map(|i| i as usize))
}

// ------------------------------------------------------------------------------------- the rows
/// `_ids_of`: the bodies' ids, and their holes' and flanges' ids.
fn ids_of(facts: &Value) -> R<(BTreeSet<String>, BTreeSet<String>)> {
    let (mut bodies, mut features) = (BTreeSet::new(), BTreeSet::new());
    for b in mappings(&at(facts, "bodies")?)? {
        if !truthy(&at(&b, "id")?) {
            continue;
        }
        bodies.insert(py_str(&at(&b, "id")?)?);
        for key in ["holes", "flanges"] {
            for h in mappings(&at(&b, key)?)? {
                if truthy(&at(&h, "id")?) {
                    features.insert(py_str(&at(&h, "id")?)?);
                }
            }
        }
    }
    Ok((bodies, features))
}

/// The ids a list of values holds, as words.
fn words(v: &Value) -> R<Vec<String>> {
    items(v)?.iter().map(py_str).collect()
}

/// `{**d, key: value, ...}`.
fn with(d: &Value, more: &[(&str, Value)]) -> R<Value> {
    let mut all = py_dict(&Some(d.clone()))?;
    for (key, v) in more {
        match all.iter_mut().find(|(k, _)| k == key) {
            Some(slot) => slot.1 = v.clone(),
            None => all.push((json!(key), v.clone())),
        }
    }
    Ok(dict_value(all))
}

/// The faces picked with the words: what the user clicked, by its id.
struct Picked {
    bodies: BTreeSet<String>,
    faces: BTreeSet<String>,
}

impl Picked {
    /// `face_ok`: a face the pick or the part has.
    fn face(&self, id: &str) -> bool {
        let body = id.rsplit_once("_Face_").map(|(b, _)| b);
        !id.is_empty() && (self.faces.contains(id) || body.is_some_and(|b| self.bodies.contains(b)))
    }

    /// `_known_path`: a setting of a body or a face the part has.
    fn path(&self, path: &str) -> bool {
        let p: Vec<&str> = path.split('.').filter(|x| !x.is_empty()).collect();
        match p.as_slice() {
            ["bodies", rest @ ..] => rest.len() == 2 && self.bodies.contains(rest[0]),
            ["faces", id, ..] => self.face(id),
            ["faces"] => false,
            _ => true,
        }
    }
}

/// Port of `checked_rows`: the model's rows kept only where honest, and what was dropped.
pub fn checked_rows(raw_rows: Value, items_given: Value, facts: Value) -> Result<Value, String> {
    let given = iterate(&items_given)?;
    let texts: Vec<String> = given.iter().map(|w| text_at(w, "text")).collect::<R<_>>()?;
    let (bodies, features) = ids_of(&facts)?;
    let mut faces = BTreeSet::new();
    for w in &given {
        for f in mappings(&at(w, "faces")?)? {
            faces.insert(text_at(&f, "id")?);
        }
    }
    let pick = Picked {
        bodies: bodies.clone(),
        faces,
    };
    let mut counts = [0usize; 4];
    let mut out = Vec::new();
    let raw = if raw_rows.is_array() {
        iterate(&raw_rows)?
    } else {
        Vec::new()
    };
    for r in raw.iter().filter(|r| is_mapping(r)) {
        let (quote, point) = (text_at(r, "quote")?, text_at(r, "point")?);
        if matches(directive(), &quote) || matches(directive(), &point) {
            counts[3] += 1;
            continue;
        }
        let Some(at_item) = found_in(&quote, &texts)? else {
            counts[0] += 1;
            continue;
        };
        let held = at(r, "about")?;
        let mut about = if is_mapping(&held) {
            dict_value(py_dict(&Some(held))?)
        } else {
            json!({"kind": "model"})
        };
        let ids = words(&at(&about, "ids")?)?;
        let kind = text_at(&about, "kind")?;
        let known: Option<BTreeSet<String>> = match if kind.is_empty() { "model" } else { &kind } {
            "part" => Some(bodies.clone()),
            "feature" => Some(features.union(&bodies).cloned().collect()),
            "face" => Some(ids.iter().filter(|i| pick.face(i)).cloned().collect()),
            _ => None,
        };
        let mut part_placed = false;
        if let Some(known) = known {
            let keep: Vec<&String> = ids.iter().filter(|i| known.contains(*i)).collect();
            counts[1] += ids.len() - keep.len();
            part_placed = !keep.is_empty() && keep.len() < ids.len();
            about = with(&about, &[("ids", json!(keep))])?;
        }
        let asked = items(&at(r, "set")?)?;
        let mut sets = Vec::new();
        for s in asked.iter().filter(|s| is_mapping(s)) {
            if pick.path(&text_at(s, "path")?) {
                sets.push(s.clone());
            }
        }
        counts[2] += asked.len() - sets.len();
        let applied = text_at(r, "status")? == "applied";
        let mut more = vec![("about", about)];
        if !asked.is_empty() && sets.is_empty() && applied {
            more.extend([
                ("status", json!("not_possible")),
                ("why", json!(NOT_PLACED_WHY)),
            ]);
        } else if applied && (part_placed || !sets.is_empty() && sets.len() < asked.len()) {
            more.extend([
                ("status", json!("next_best")),
                ("why", json!(PART_PLACED_WHY)),
            ]);
        }
        let source = text_at(&given[at_item], "source")?;
        let source = if source.is_empty() {
            "chat message".to_owned()
        } else {
            source
        };
        more.extend([("set", json!(sets)), ("source", json!(source))]);
        let mut row = with(r, &more)?;
        on_pick(&mut row, given[at_item].clone())?;
        out.push(row);
    }
    let keys = [
        "dropped_unquoted",
        "dropped_ids",
        "dropped_sets",
        "dropped_directives",
    ];
    let counts: Map<String, Value> = keys
        .iter()
        .zip(counts)
        .map(|(k, n)| ((*k).to_owned(), json!(n)))
        .collect();
    Ok(json!({ "$tuple": [brief_rows(json!(out))?, counts] }))
}

/// Port of `picked_name`: the card's group for a row the pick placed.
pub fn picked_name(n: i64) -> Result<String, String> {
    Ok(if n == 1 {
        "The face you picked".into()
    } else {
        format!("The {n} faces you picked")
    })
}

/// `on_pick`'s reading: the row set on the picked faces, or none when it stays as the reader gave it.
fn on_the_pick(r: &Value, item: &Value) -> R<Option<Value>> {
    let mut faces = Vec::new();
    for f in items(&at(item, "faces")?)?.iter().filter(|f| is_mapping(f)) {
        if truthy(&at(f, "id")?) {
            faces.push(py_str(&at(f, "id")?)?);
        }
    }
    let about = Some(at(r, "about")?)
        .filter(truthy)
        .unwrap_or_else(|| json!({}));
    let kind = text_at(&about, "kind")?;
    let kind = if kind.is_empty() {
        "model".to_owned()
    } else {
        kind
    };
    let quote = text_at(r, "quote")?;
    let placeable = matches!(kind.as_str(), "model" | "part" | "feature" | "face");
    if faces.is_empty()
        || !items(&at(&about, "ids")?)?.is_empty()
        || !placeable
        || says_whole_mesh(json!(quote))?
    {
        return Ok(None);
    }
    let sets = mappings(&at(r, "set")?)?;
    let mut sized = Vec::new();
    for s in &sets {
        if matches(size_path(), &text_at(s, "path")?) {
            sized.push(at(s, "value")?);
        }
    }
    if kind == "model" && (sized.is_empty() || sized.len() != sets.len()) {
        return Ok(None);
    }
    let value = sized
        .iter()
        .find(|v| matches!(type_name(v), "int" | "float" | "bool"));
    let value = match value {
        Some(v) => Some(number(v)?),
        None if sets.is_empty() => plain_size_mm(quote)?,
        None => None,
    };
    let Some(value) = value.filter(|v| *v > 0.0) else {
        return Ok(None);
    };
    let name = picked_name(faces.len() as i64)?;
    let set: Vec<Value> = faces
        .iter()
        .map(|f| json!({"path": format!("faces.{f}.size_mm"), "value": value}))
        .collect();
    let about = with(
        &about,
        &[
            ("kind", json!("face")),
            ("ids", json!(faces)),
            ("name", json!(name)),
        ],
    )?;
    let more = [
        ("about", about),
        ("set", json!(set)),
        ("status", json!("applied")),
        ("why", json!("")),
        ("rule", json!("NOTE-38")),
    ];
    Ok(Some(with(r, &more)?))
}

/// Port of `on_pick`: a size read with faces picked, set on those faces. Never raises.
pub fn on_pick(r: &mut Value, item: Value) -> Result<(), String> {
    if let Ok(Some(placed)) = on_the_pick(r, &item) {
        *r = placed;
    }
    Ok(())
}

/// `_key`: a row's target and words.
fn key(r: &Value) -> R<(Value, Vec<String>, String)> {
    let about = Some(at(r, "about")?)
        .filter(truthy)
        .unwrap_or_else(|| json!({}));
    let mut ids = words(&at(&about, "ids")?)?;
    ids.sort();
    let point: String = norm(&text_at(r, "point")?).chars().take(80).collect();
    Ok((at(&about, "kind")?, ids, point))
}

fn rank(weight: &Value) -> i32 {
    match weight.as_str() {
        Some("stressed") => 2,
        Some("passing") => 0,
        _ => 1,
    }
}

/// Port of `merged`: rows from several sections as one list, the same point once.
pub fn merged(groups: Value) -> Result<Vec<Value>, String> {
    let mut out: Vec<Value> = Vec::new();
    for rows in iterate(&groups)? {
        for r in iterate(&rows)? {
            let quote = |v: &Value| Ok::<_, String>(norm(&py_str(&at(v, "quote")?)?));
            let mut twin = None;
            if out.is_empty() {
                // (`dict(r)`: nothing but a mapping or a sequence of pairs makes one)
                let kind = type_name(&r);
                let container = matches!(kind, "dict" | "list" | "tuple" | "str" | "set" | "bytes");
                if !truthy(&r) && !container {
                    return Err(format!("TypeError: '{kind}' object is not iterable"));
                }
            }
            for (i, o) in out.iter().enumerate() {
                if key(o)? == key(&r)? || quote(o)? == quote(&r)? {
                    twin = Some(i);
                    break;
                }
            }
            let Some(i) = twin else {
                out.push(dict_value(py_dict(&Some(r))?));
                continue;
            };
            let o = &mut out[i];
            if rank(&at(&r, "weight")?) > rank(&at(o, "weight")?) {
                *o = with(o, &[("weight", at(&r, "weight")?)])?;
            }
            if !truthy(&at(o, "set")?) && truthy(&at(&r, "set")?) {
                let why = py_dict(&Some(r.clone()))?
                    .into_iter()
                    .find(|(k, _)| k == "why")
                    .map_or(json!(""), |(_, w)| w);
                *o = with(
                    o,
                    &[
                        ("set", at(&r, "set")?),
                        ("status", at(&r, "status")?),
                        ("why", why),
                    ],
                )?;
            }
        }
    }
    for (k, r) in out.iter_mut().enumerate() {
        *r = with(r, &[("id", json!(format!("B{}", k + 1)))])?;
    }
    brief_rows(json!(out))
}

/// Port of `without_questions`: the rows less those whose words are a question or small talk.
pub fn without_questions(rows: Value, items_given: Value) -> Result<Vec<Value>, String> {
    let (mut asking, mut talking) = (Vec::new(), Vec::new());
    for w in iterate(&items_given)? {
        let kind = at(&w, "kind")?;
        let quiet = ASKS_NOTHING.iter().any(|k| kind == *k);
        (if quiet { &mut talking } else { &mut asking }).push(text_at(&w, "text")?);
    }
    let asks = |s: &str| Ok::<_, String>(clause_kind(json!(s))? == "ask");
    let mut out = Vec::new();
    for r in iterate(&rows)? {
        let quote = text_at(&r, "quote")?;
        let at_item = if quote.is_empty() {
            None
        } else {
            found_in(&quote, &asking)?
        };
        if let Some(i) = at_item {
            let sentences: Vec<&str> = split(sentence_ends(), &asking[i])
                .into_iter()
                .filter(|s| !trim(s).is_empty())
                .collect();
            let q = strip(&norm(&quote), " .,;:").to_owned();
            let holds = |s: &&str| {
                let whole = norm(s);
                let bare = strip(&whole, " .,;:-*");
                !q.is_empty()
                    && (whole.contains(&q) || (bare.chars().count() >= 3 && q.contains(bare)))
            };
            let holding: Vec<&str> = sentences.iter().copied().filter(|s| holds(s)).collect();
            let mut keep = holding.is_empty();
            for s in &holding {
                keep = keep || asks(s)?;
            }
            let mut any_ask = false;
            for s in &sentences {
                any_ask = any_ask || asks(s)?;
            }
            if keep || !any_ask {
                out.push(r);
            }
        } else if quote.is_empty() || talking.is_empty() || found_in(&quote, &talking)?.is_none() {
            out.push(r);
        }
    }
    Ok(out)
}

/// Port of `question_kept`: the model's one question when it may be asked, else "".
pub fn question_kept(
    question: String,
    unplaced: Value,
    items_given: Value,
) -> Result<String, String> {
    let q = question.split(|c: char| c.is_whitespace() || ('\u{1c}'..='\u{1f}').contains(&c));
    let q = q.filter(|w| !w.is_empty()).collect::<Vec<_>>().join(" ");
    if q.is_empty() || !truthy(&unplaced) {
        return Ok(String::new());
    }
    let bare = quoted_bit().replace_all(&q, " ").into_owned();
    if matches(asks_number(), &bare) {
        return Ok(String::new());
    }
    let mut picked = BTreeSet::new();
    for w in iterate(&items_given)? {
        for f in mappings(&at(&w, "faces")?)? {
            for said in [text_at(&f, "id")?, text_at(&f, "label")?] {
                for c in face_words().captures_iter(&said).filter_map(Result::ok) {
                    picked.extend(c.get(1).map(|m| m.as_str().to_owned()));
                }
            }
        }
    }
    let named = face_words().captures_iter(&bare).filter_map(Result::ok);
    if named
        .filter_map(|c| c.get(1))
        .any(|m| picked.contains(m.as_str()))
    {
        return Ok(String::new());
    }
    Ok(q)
}

/// `v[key]`, with Python's errors.
fn index(v: &Value, key: &str) -> R<Value> {
    match type_name(v) {
        "dict" if iterate(v)?.contains(&json!(key)) => at(v, key),
        "dict" => Err(format!("KeyError: '{key}'")),
        kind @ ("list" | "tuple") => Err(format!(
            "TypeError: {kind} indices must be integers or slices, not str"
        )),
        "str" => Err("TypeError: string indices must be integers, not 'str'".into()),
        kind => Err(format!("TypeError: '{kind}' object is not subscriptable")),
    }
}

/// A row's place that the part does not have yet: a part, feature or face with no ids.
fn unplaced(r: &Value) -> R<bool> {
    let kind = index(&index(r, "about")?, "kind")?;
    Ok(matches!(kind.as_str(), Some("part" | "feature" | "face"))
        && !truthy(&index(&index(r, "about")?, "ids")?))
}

/// `str(s.get("path"))` of each of a row's settings.
fn paths(r: &Value) -> R<Vec<String>> {
    items(&at(r, "set")?)?
        .iter()
        .map(|s| py_str(&at(s, "path")?))
        .collect()
}

/// Port of `placed`: the rows made consistent with what the platform can do.
pub fn placed(rows: &mut Value) -> Result<Value, String> {
    let Value::Array(all) = rows else {
        iterate(rows)?
            .iter()
            .try_for_each(|r| unplaced(r).map(drop))?;
        return Ok(rows.clone());
    };
    for r in all.iter_mut() {
        if unplaced(r)? && index(r, "status")? == "not_possible" {
            *r = with(
                r,
                &[("status", json!("next_best")), ("why", json!(CLICK_WHY))],
            )?;
        }
        let whole = |p: &String| p == "options.global_size_mm";
        if unplaced(r)? && paths(r)?.iter().any(whole) && !says_whole_mesh(at(r, "quote")?)? {
            let mut left = Vec::new();
            for s in items(&index(r, "set")?)? {
                if !whole(&py_str(&at(&s, "path")?)?) {
                    left.push(s);
                }
            }
            *r = with(
                r,
                &[
                    ("set", json!(left)),
                    ("status", json!("next_best")),
                    ("why", json!(CLICK_WHY)),
                ],
            )?;
        }
        if paths(r)?.iter().any(|p| p == "options.elements_across")
            && index(r, "status")? == "applied"
        {
            *r = with(
                r,
                &[("status", json!("next_best")), ("why", json!(ACROSS_WHY))],
            )?;
        }
        let mut pieces = Vec::new();
        for s in items(&at(r, "set")?)? {
            pieces.extend(pieces_of(text_at(&s, "path")?, Some(at(&s, "value")?))?);
        }
        let gap = not_in_file(pieces, None)?;
        if !gap.is_empty() && index(r, "status")? == "applied" {
            *r = with(r, &[("status", json!("not_possible")), ("why", json!(gap))])?;
        }
    }
    Ok(rows.clone())
}

/// Port of `bound_places`: a mesh ask at holes or flanges the reader left unplaced, bound to the part's own.
pub fn bound_places(rows: &mut Value, facts: Value) -> Result<Value, String> {
    let (mut holes, mut flanges) = (Vec::new(), Vec::new());
    for b in mappings(&at(&facts, "bodies")?)? {
        for (key, into) in [("holes", &mut holes), ("flanges", &mut flanges)] {
            for h in mappings(&at(&b, key)?)? {
                if truthy(&at(&h, "id")?) {
                    into.push(h);
                }
            }
        }
    }
    let mut out = iterate(rows)?;
    for r in &mut out {
        let held = Some(at(r, "about")?)
            .filter(truthy)
            .unwrap_or_else(|| json!({}));
        let kind = text_at(&held, "kind")?;
        if !matches!(kind.as_str(), "part" | "feature" | "face")
            || truthy(&at(&held, "ids")?)
            || truthy(&at(r, "set")?)
        {
            continue;
        }
        let quote = text_at(r, "quote")?;
        let text = format!("{quote} {}", text_at(&held, "name")?);
        if !matches(mesh_ask(), &quote) {
            continue;
        }
        let bolt_words = names_bolts(&text);
        let (got, said, told) = if !holes.is_empty() && (bolt_words || names_holes(&text)) {
            let mut bolts = Vec::new();
            for h in holes.iter().filter(|_| bolt_words) {
                if truthy(&at(h, "bolt")?) {
                    bolts.push(h.clone());
                }
            }
            let got = if bolts.is_empty() {
                holes.clone()
            } else {
                bolts.clone()
            };
            let said = holes_words(json!(got))?;
            let told = match (bolts.is_empty(), bolt_words) {
                (false, _) => format!(
                    "at {said}, the holes a bolt would use - other holes can be clicked on the model"
                ),
                (true, true) => {
                    format!("at {said} - no hole here is marked as a bolt's, so every hole")
                }
                (true, false) => format!("at {said}"),
            };
            (got, said, told)
        } else if !flanges.is_empty() && names_flanges(&text) {
            let said = if flanges.len() == 1 {
                "the flange".to_owned()
            } else {
                format!("the {} flanges", flanges.len())
            };
            let names: Vec<String> = flanges
                .iter()
                .take(3)
                .map(|f| text_at(f, "name"))
                .collect::<R<_>>()?;
            let told = format!("at {said} ({})", names.join("; "));
            (flanges.clone(), said, told)
        } else {
            continue;
        };
        let ids: Vec<String> = got
            .iter()
            .map(|h| py_str(&at(h, "id")?))
            .collect::<R<_>>()?;
        let about = with(
            &held,
            &[
                ("kind", json!("feature")),
                ("ids", json!(ids)),
                ("name", json!(said)),
            ],
        )?;
        let point = format!("{} - {told}", text_at(r, "point")?);
        let point: String = strip(&point, " -").chars().take(200).collect();
        let more = [
            ("about", about),
            ("point", json!(point)),
            ("status", json!("applied")),
            ("why", json!("")),
            ("carried", json!("notes")),
            ("rule", json!("NOTE-54")),
        ];
        *r = with(r, &more)?;
    }
    *rows = json!(out);
    Ok(rows.clone())
}

// ------------------------------------------------------------------------------------- the C scanner
/// Why no value was read: none starts here (`StopIteration`), a refusal at a character, or Python's own error.
enum Stop {
    Nothing(usize),
    Refused(&'static str, usize),
    Raised(String),
}

/// A float as the bindings carry it.
fn float(x: f64) -> Value {
    match x {
        _ if x.is_nan() => json!({"$num": "NaN"}),
        _ if x.is_infinite() => json!({"$num": if x > 0.0 { "Infinity" } else { "-Infinity" }}),
        _ if x == 0.0 && x.is_sign_negative() => json!({"$num": "-0"}),
        _ => json!(x),
    }
}

/// A place where a value must start: no value there is "Expecting value".
fn expecting(stop: Stop) -> Stop {
    match stop {
        Stop::Nothing(at) => Stop::Refused("Expecting value", at),
        other => other,
    }
}

struct Scanner<'a> {
    s: &'a [char],
}

impl Scanner<'_> {
    fn at(&self, i: usize) -> Option<char> {
        self.s.get(i).copied()
    }

    fn skip(&self, i: usize) -> usize {
        let rest = self.s.get(i..).unwrap_or_default();
        i + rest
            .iter()
            .take_while(|c| matches!(c, ' ' | '\t' | '\n' | '\r'))
            .count()
    }

    /// `scan_once`.
    fn value(&self, i: usize) -> Result<(Value, usize), Stop> {
        let word = |w: &str| {
            self.s
                .get(i..i + w.len())
                .is_some_and(|g| g.iter().copied().eq(w.chars()))
        };
        let literals = [
            ("null", Value::Null),
            ("true", json!(true)),
            ("false", json!(false)),
            ("NaN", float(f64::NAN)),
            ("Infinity", float(f64::INFINITY)),
            ("-Infinity", float(f64::NEG_INFINITY)),
        ];
        match self.at(i) {
            None => Err(Stop::Nothing(i)),
            Some('"') => self.string(i + 1),
            Some(open @ ('{' | '[')) => self.items(i + 1, open == '{'),
            _ => match literals.into_iter().find(|(w, _)| word(w)) {
                Some((w, v)) => Ok((v, i + w.len())),
                None => self.number(i),
            },
        }
    }

    /// `_match_number`: the C scanner reads what this pattern reads.
    fn number(&self, i: usize) -> Result<(Value, usize), Stop> {
        let rest: String = self.s[i..].iter().collect();
        let got = number_rx()
            .captures(&rest)
            .ok()
            .flatten()
            .ok_or(Stop::Nothing(i))?;
        let text = got.get(0).map_or("", |m| m.as_str());
        let end = i + text.chars().count();
        if got.get(2).is_some() || got.get(3).is_some() {
            return Ok((float(text.parse().unwrap_or(f64::NAN)), end));
        }
        let digits = text.trim_start_matches('-').len();
        if digits > MAX_INT_DIGITS {
            return Err(Stop::Raised(format!(
                "ValueError: Exceeds the limit ({MAX_INT_DIGITS} digits) for integer \
                string conversion: value has {digits} digits; use sys.set_int_max_str_digits() to increase the limit"
            )));
        }
        let text = if text == "-0" { "0" } else { text };
        Ok((
            text.parse::<i64>()
                .map_or_else(|_| json!({"$int": text}), |n| json!(n)),
            end,
        ))
    }

    /// Four hex digits at `i`, as one UTF-16 unit.
    fn unit(&self, i: usize) -> Option<u16> {
        let four = self.s.get(i..i + 4)?;
        four.iter().try_fold(0, |n, c| {
            Some(n << 4 | u16::try_from(c.to_digit(16)?).ok()?)
        })
    }

    /// `scanstring`, strict; `end` is just past the opening quote.
    fn string(&self, mut end: usize) -> Result<(Value, usize), Stop> {
        let (begin, mut units, mut buf) = (end - 1, Vec::new(), [0u16; 2]);
        let unterminated = || Stop::Refused("Unterminated string starting at", begin);
        loop {
            match self.at(end) {
                None => return Err(unterminated()),
                Some('"') => break,
                Some(c) if u32::from(c) <= 0x1f => {
                    return Err(Stop::Refused("Invalid control character at", end));
                }
                Some('\\') => {}
                Some(c) => {
                    units.extend_from_slice(c.encode_utf16(&mut buf));
                    end += 1;
                    continue;
                }
            }
            let e = self.at(end + 1).ok_or_else(unterminated)?;
            if e != 'u' {
                let plain = "\"\"\\\\//b\u{8}f\u{c}n\nr\rt\t"
                    .chars()
                    .collect::<Vec<_>>();
                let ch = plain
                    .chunks(2)
                    .find(|p| p[0] == e)
                    .ok_or(Stop::Refused("Invalid \\escape", end))?[1];
                units.extend_from_slice(ch.encode_utf16(&mut buf));
                end += 2;
                continue;
            }
            if end + 6 >= self.s.len() {
                return Err(Stop::Refused("Invalid \\uXXXX escape", end + 1));
            }
            let unit = self
                .unit(end + 2)
                .ok_or(Stop::Refused("Invalid \\uXXXX escape", end + 1))?;
            units.push(unit);
            end += 6;
            // recorded-literal: json.decoder.py_scanstring's own high-surrogate range, `0xd800 <= uni <= 0xdbff`
            let pair = (0xd800..=0xdbff).contains(&unit)
                && end + 6 < self.s.len()
                && self.at(end) == Some('\\');
            if pair && self.at(end + 1) == Some('u') {
                let low = self
                    .unit(end + 2)
                    .ok_or(Stop::Refused("Invalid \\uXXXX escape", end + 1))?;
                if (0xdc00..=0xdfff).contains(&low) {
                    units.push(low);
                    end += 6;
                }
            }
        }
        let text =
            String::from_utf16(&units).map_or_else(|_| json!({ "$utf16": units }), Value::String);
        Ok((text, end + 1))
    }

    /// `_parse_object` (`keyed`) and `_parse_array`; `i` is just past the opening bracket.
    fn items(&self, i: usize, keyed: bool) -> Result<(Value, usize), Stop> {
        let (mut pairs, mut values) = (Vec::<(Value, Value)>::new(), Vec::new());
        let close = if keyed { '}' } else { ']' };
        let mut i = self.skip(i);
        while self.at(i) != Some(close) || !(pairs.is_empty() && values.is_empty()) {
            let mut key = Value::Null;
            if keyed {
                if self.at(i) != Some('"') {
                    return Err(Stop::Refused(
                        "Expecting property name enclosed in double quotes",
                        i,
                    ));
                }
                (key, i) = self.string(i + 1)?;
                i = self.skip(i);
                if self.at(i) != Some(':') {
                    return Err(Stop::Refused("Expecting ':' delimiter", i));
                }
                i = self.skip(i + 1);
            }
            let (value, next) = self.value(i).map_err(expecting)?;
            match pairs.iter_mut().find(|(k, _)| *k == key) {
                Some(slot) if keyed => slot.1 = value,
                _ if keyed => pairs.push((key, value)),
                _ => values.push(value),
            }
            i = self.skip(next);
            match self.at(i) {
                Some(c) if c == close => break,
                Some(',') => i = self.skip(i + 1),
                _ => return Err(Stop::Refused("Expecting ',' delimiter", i)),
            }
        }
        Ok((
            if keyed {
                dict_value(pairs)
            } else {
                Value::Array(values)
            },
            i + 1,
        ))
    }

    /// `raw_decode(s, i)`: the value at `i` and where it ends, or Python's `JSONDecodeError` (its message, its place).
    fn decode(&self, i: usize) -> Result<Decoded, String> {
        match self.value(i) {
            Ok(got) => Ok(Ok(got)),
            Err(Stop::Nothing(at)) => Ok(Err(("Expecting value", at))),
            Err(Stop::Refused(why, at)) => Ok(Err((why, at))),
            Err(Stop::Raised(e)) => Err(e),
        }
    }
}

/// `json.loads(text)` for a str: the value, or None where it raises `JSONDecodeError` (a `ValueError`); any other
/// error is Python's own. Shared with build-graph-rs, which reads a run's log with it.
pub fn loads(text: &str) -> Result<Option<Value>, String> {
    let chars: Vec<char> = text.chars().collect();
    if chars.first() == Some(&'\u{feff}') {
        return Ok(None);
    }
    let scan = Scanner { s: &chars };
    match scan.decode(scan.skip(0))? {
        Ok((got, end)) if scan.skip(end) == chars.len() => Ok(Some(got)),
        _ => Ok(None),
    }
}

// ------------------------------------------------------------------------------------- the answer

/// Port of `parse`: (the answer, "") or (None, why it cannot be read, in plain words with where).
pub fn parse(text: String) -> Result<Value, String> {
    let fail = |why: String| Ok(json!({ "$tuple": [null, why] }));
    let raw = trim(&text);
    if raw.is_empty() {
        return fail("the answer was empty".into());
    }
    let raw: Vec<char> = fence().replace_all(raw, "").chars().collect();
    let Some(start) = raw.iter().position(|c| *c == '{') else {
        return fail("the answer holds no JSON object".into());
    };
    let rest = Scanner { s: &raw[start..] };
    let got = match rest.decode(0)? {
        Ok((got, _)) => got,
        Err((why, at)) => {
            let (at, n) = (start + at, raw.len());
            return fail(format!(
                "the answer is not valid JSON at character {at} of {n} ({why})"
            ));
        }
    };
    if !is_mapping(&got) {
        return fail("the answer is JSON but not one object".into());
    }
    if !at(&got, "rows")?.is_array() {
        return fail("the answer has no \"rows\" list".into());
    }
    Ok(json!({ "$tuple": [got, ""] }))
}

/// Port of `salvage`: the rows that came through whole in an answer cut off part way.
pub fn salvage(text: String) -> Result<Vec<Value>, String> {
    let Some(found) = rows_start().find(&text).ok().flatten() else {
        return Ok(Vec::new());
    };
    let all: Vec<char> = text.chars().collect();
    let scanner = Scanner { s: &all };
    let mut i = text[..found.end()].chars().count();
    let mut out = Vec::new();
    loop {
        while matches!(scanner.at(i), Some(' ' | '\t' | '\r' | '\n' | ',')) {
            i += 1;
        }
        if scanner.at(i) != Some('{') {
            return Ok(out);
        }
        let Ok((row, end)) = scanner.decode(i)? else {
            return Ok(out);
        };
        i = end;
        if is_mapping(&row) {
            out.push(row);
        }
    }
}

/// `{**item, "text": text}`.
fn with_text(item: &Value, text: &str) -> R<Value> {
    let mut all = py_dict(&Some(item.clone()))?;
    match all.iter_mut().find(|(k, _)| k == "text") {
        Some(slot) => slot.1 = json!(text),
        None => all.push((json!("text"), json!(text))),
    }
    Ok(dict_value(all))
}

/// Port of `halves`: a section as two smaller ones, None when it is too short to split.
pub fn halves(sec: Value) -> Result<Option<Vec<Vec<Value>>>, String> {
    // `len(sec)` first
    let items = iterate(&sec).map_err(|_| {
        format!(
            "TypeError: object of type '{}' has no len()",
            type_name(&sec)
        )
    })?;
    if type_name(&sec) == "dict" && items.len() < 2 {
        return Err("KeyError: 0".into());
    }
    // `dict(w)`: nothing but a mapping or a sequence of pairs makes one
    let own = |w: &Value| {
        let kind = type_name(w);
        let container = matches!(kind, "dict" | "list" | "tuple" | "str" | "set" | "bytes");
        if !vocabulary_rs::port::truthy(w) && !container {
            return Err(format!("TypeError: '{kind}' object is not iterable"));
        }
        py_dict(&Some(w.clone())).map(dict_value)
    };
    if items.len() > 1 {
        let m = items.len() / 2;
        let half = |part: &[Value]| part.iter().map(own).collect::<R<Vec<_>>>();
        return Ok(Some(vec![half(&items[..m])?, half(&items[m..])?]));
    }
    let Some(first) = items.first() else {
        return Err("IndexError: list index out of range".into());
    };
    let w = own(first)?;
    let text = text_at(&w, "text")?;
    let n = text.chars().count();
    if n < MIN_SPLIT_CHARS {
        return Ok(None);
    }
    let mid = n / 2;
    let mut best: Option<usize> = None;
    for m in ends().find_iter(&text).filter_map(Result::ok) {
        let end = text[..m.end()].chars().count();
        let nearer = best.is_none_or(|b| end.abs_diff(mid) < b.abs_diff(mid));
        if 0 < end && end < n && nearer {
            best = Some(end);
        }
    }
    let cut = best.unwrap_or(mid);
    let at = text.char_indices().nth(cut).map_or(text.len(), |(i, _)| i);
    let (head, tail) = text.split_at(at);
    Ok(Some(vec![
        vec![with_text(&w, head)?],
        vec![with_text(&w, tail)?],
    ]))
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn a_quote_is_found_as_written_or_nearly() {
        let texts = vec![
            "Make it STEEL, please.".to_owned(),
            "The bracket – 2 mm".to_owned(),
        ];
        assert_eq!(found("make it steel".into(), texts.clone()), Ok(Some(0)));
        assert_eq!(
            found("the bracket - 2 mm".into(), texts.clone()),
            Ok(Some(1))
        );
        assert_eq!(found("make it aluminium".into(), texts), Ok(None));
    }

    #[test]
    fn a_broken_answer_says_where() {
        let got = parse("```json\n{\"rows\": [1,]}```".into()).unwrap();
        assert_eq!(
            got["$tuple"][1],
            "the answer is not valid JSON at character 12 of 14 (Expecting value)"
        );
        let got = salvage("{\"rows\": [{\"a\": 1}, {\"b\": [2]}, {\"c\": ".into()).unwrap();
        assert_eq!(got, [json!({"a": 1}), json!({"b": [2]})]);
    }
}
