//! The Rust port of `src/meshpipeline/application/part_matches_rows.py`: the parts checklist's rows as the request
//! card shows them, the parts and each size in words. Text a user typed may hold a lone surrogate (half an emoji): it
//! is carried as turn-rs carries it.

#![forbid(unsafe_code)]

use body_names_rs::port::readable as body_readable;
use ground_plane_rs::port::iterate;
use measured_setup_rs::port::g;
use num_bigint::BigInt;
use said_kind_rs::port::{Words, fold};
use serde_json::{Value, json};
use std::sync::OnceLock;
use turn_rs::port::carry::{answer, call, out_err, relone, unlone};
use turn_rs::port::dicts::{dict_value, hashable, items_of, iterate as each, py_type};
use turn_rs::port::{at, equal, int, items, joined, number, py_int, py_str, sort_keys, text_at};
use user_notes_rs::port::is_digit;
use vocabulary_rs::port::truthy;

type R<T> = Result<T, String>;
type Items = Vec<(Value, Value)>;

/// The parts listed in the picker at most (the largest first beyond it).
const MAX_LISTED: usize = 60;
/// render/part_pictures.PALETTE: the colour part number index+1 is drawn in.
const PALETTE: [&str; 20] = [
    "#4E79A7", "#F28E2B", "#59A14F", "#E15759", "#B07AA1", "#76B7B2", "#EDC948", "#FF9DA7",
    "#9C755F", "#BAB0AC", "#2F4B7C", "#A05195", "#665191", "#D45087", "#F95D6A", "#FFA600",
    "#3D9970", "#85144B", "#0074D9", "#B10DC9",
];
/// The keys of a card view the console reads.
const VIEW_KEYS: [&str; 6] = ["name", "w", "h", "tags", "hidden", "rings"];

/// engines/fea_part_sizes `_EDGES` and `_NOT_EDGES` (re.I).
fn edge_words() -> &'static [Words; 2] {
    static W: OnceLock<[Words; 2]> = OnceLock::new();
    W.get_or_init(|| {
        let not = concat!(
            r"\b(?:leading|trailing|cutting|knife|min(?:imum)?|max(?:imum)?|shortest|longest|element|",
            r"cell|mesh)\s+edges?\b"
        );
        [Words::new(r"\bedges?\b(?!\s*(?:-\s*)?(?:lengths?|sizes?|breaks?|ratio))"), Words::new(not)]
    })
}

// ------------------------------------------------------------------------------------------------
// Python's values

/// A mapping's value under `key` (None when absent), or Python's error for what is no mapping.
fn entry(v: &Value, key: &str, error: impl Fn(&str) -> String) -> R<Option<Value>> {
    let found = items_of(v).ok_or_else(|| error(py_type(v)))?;
    Ok(found.into_iter().find_map(|(k, x)| (k == key).then_some(x)))
}

/// `v.get(key, default)`.
fn get_or(v: &Value, key: &str, default: Value) -> R<Value> {
    let no = |t: &str| format!("AttributeError: '{t}' object has no attribute 'get'");
    Ok(entry(v, key, no)?.unwrap_or(default))
}

/// `v[key]` of a mapping.
fn index(v: &Value, key: &str) -> R<Value> {
    let no = |t: &str| match t {
        "str" => "TypeError: string indices must be integers, not 'str'".into(),
        "list" | "tuple" => format!("TypeError: {t} indices must be integers or slices, not str"),
        t => format!("TypeError: '{t}' object is not subscriptable"),
    };
    entry(v, key, no)?.ok_or_else(|| format!("KeyError: '{key}'"))
}

/// `[*v]`.
fn star(v: &Value) -> R<Vec<Value>> {
    let t = py_type(v);
    each(v).ok_or_else(|| format!("TypeError: Value after * must be an iterable, not {t}"))
}

/// `[*e.get("parts", []), *e.get("rest_parts", [])]`.
fn ids_of(e: &Value) -> R<Vec<Value>> {
    let parts = star(&get_or(e, "parts", json!([]))?)?;
    Ok([parts, star(&get_or(e, "rest_parts", json!([]))?)?].concat())
}

/// `x in keys` of a dict or a set: the key hashed first.
fn has(keys: &[Value], x: &Value) -> R<bool> {
    hashed(x)?;
    Ok(keys.iter().any(|k| equal(k, x)))
}

/// `set.add(x)`.
fn add(set: &mut Vec<Value>, x: Value) -> R<()> {
    let new = !has(set, &x)?;
    set.extend(new.then_some(x));
    Ok(())
}

/// `hash(x)`: a dict is unhashable whatever its keys (`$dict`, `$object`), also inside a tuple.
fn hashed(x: &Value) -> R<()> {
    match (py_type(x), x.get("$tuple")) {
        ("dict", _) => Err("TypeError: unhashable type: 'dict'".into()),
        ("tuple", Some(Value::Array(a))) => a.iter().try_for_each(hashed),
        _ => hashable(x),
    }
}

/// `len(v)`.
fn length(v: &Value) -> R<usize> {
    match (py_type(v), v) {
        (_, Value::String(s)) => Ok(s.chars().count()),
        ("tuple" | "bytes", _) => Ok(each(v).unwrap_or_default().len()),
        (t, _) => Err(format!("TypeError: object of type '{t}' has no len()")),
    }
}

/// `{**items, key: x}`: a key already there keeps its place.
fn put(items: &mut Items, key: Value, x: Value) {
    match items.iter_mut().find(|(k, _)| *k == key) {
        Some(slot) => slot.1 = x,
        None => items.push((key, x)),
    }
}

/// `str(pid).rsplit("_", 1)[-1]`.
fn tail(pid: &Value) -> R<String> {
    let s = py_str(pid)?;
    Ok(s.rsplit('_').next().unwrap_or("").into())
}

/// `a if c else b`.
fn pick<T>(c: bool, a: T, b: T) -> T {
    if c { a } else { b }
}

/// `str(v or default)`.
fn text_or(v: &Value, default: &str) -> R<String> {
    Ok(pick(truthy(v), py_str(v)?, default.into()))
}

// ------------------------------------------------------------------------------------------------
// the words

/// `_part_words`: "part 9", "parts 2, 3 and 5", "parts 1–4 and 7", or how many.
fn part_words(ids: &[Value]) -> R<String> {
    let mut nums: Vec<BigInt> = Vec::new();
    for p in ids {
        let n = tail(p)?;
        let n = (!n.is_empty() && n.chars().all(is_digit)).then(|| py_int(&json!(n)));
        nums.extend(n.transpose()?.filter(|n| !nums.contains(n)));
    }
    nums.sort();
    let (mut runs, mut i) = (Vec::new(), 0);
    while i < nums.len() {
        let mut j = i;
        while j + 1 < nums.len() && nums[j + 1] == &nums[j] + 1 {
            j += 1;
        }
        match j - i {
            0 | 1 => runs.extend(nums[i..=j].iter().map(ToString::to_string)),
            _ => runs.push(format!("{}–{}", nums[i], nums[j])),
        }
        i = j + 1;
    }
    Ok(match (nums.len(), runs.split_last()) {
        (0, _) | (_, None) => String::new(),
        (1, _) => format!("part {}", runs[0]),
        _ if runs.len() > 4 => format!("{} parts", nums.len()),
        (_, Some((last, []))) => format!("parts {last}"),
        (_, Some((last, first))) => format!("parts {} and {last}", first.join(", ")),
    })
}

/// `names or {}`, as `p in names` and `names[p]` read it: a dict (the only names the callers pass), else what Python
/// makes of a set, a sequence or a str.
struct Names {
    raw: Value,
    map: Option<Items>,
    keys: Vec<Value>,
}

impl Names {
    fn of(raw: Value) -> Self {
        let map = items_of(&raw).or_else(|| (!truthy(&raw)).then(Vec::new));
        let keys = map.as_ref().map_or_else(
            || each(&raw).unwrap_or_default(),
            |m| m.iter().map(|(k, _)| k.clone()).collect(),
        );
        Self { raw, map, keys }
    }

    fn has(&self, p: &Value) -> R<bool> {
        let t = py_type(&self.raw);
        match (&self.map, t, &self.raw, p) {
            (Some(_), ..) | (None, "set", ..) => has(&self.keys, p),
            (None, "str", Value::String(s), Value::String(q)) => Ok(s.contains(q.as_str())),
            (None, "str", ..) => Err(format!(
                "TypeError: 'in <string>' requires string as left operand, not {}",
                py_type(p)
            )),
            (None, ..) if each(&self.raw).is_none() => {
                Err(format!("TypeError: argument of type '{t}' is not iterable"))
            }
            _ => Ok(self.keys.iter().any(|x| equal(x, p))),
        }
    }

    fn at(&self, p: &Value) -> R<Value> {
        let (t, kind) = (py_type(&self.raw), py_type(p));
        let found = |m: &Items| m.iter().find(|(k, _)| equal(k, p)).map(|(_, x)| x.clone());
        Err(match (&self.map, t) {
            (Some(m), _) => return Ok(found(m).unwrap_or_default()),
            (None, "list" | "tuple") if is_int(p) => {
                let (i, n) = (py_int(p)?, BigInt::from(self.keys.len()));
                let i = pick(i < BigInt::from(0), &i + &n, i);
                let at = usize::try_from(&i).ok().and_then(|i| self.keys.get(i));
                return at
                    .cloned()
                    .ok_or_else(|| format!("IndexError: {t} index out of range"));
            }
            (None, "list" | "tuple") => {
                format!("TypeError: {t} indices must be integers or slices, not {kind}")
            }
            (None, "str") => format!("TypeError: string indices must be integers, not '{kind}'"),
            (None, _) => format!("TypeError: '{t}' object is not subscriptable"),
        })
    }
}

/// `parts_words`: the parts in words, an area inside a part by its own name.
fn words_of(ids: &[Value], names: &Names) -> R<Value> {
    let (mut areas, mut rest) = (Vec::new(), Vec::new());
    for p in ids {
        if names.has(p)? {
            areas.push(names.at(p)?);
        } else {
            rest.push(p.clone());
        }
    }
    let said = part_words(&rest)?;
    if areas.is_empty() {
        return Ok(json!(said));
    }
    let mut uniq: Vec<Value> = Vec::new();
    for a in &areas {
        add(&mut uniq, a.clone())?;
    }
    let shown = match (uniq.as_slice(), areas.len()) {
        ([one], 1) => one.clone(),
        ([a, b], 2) if length(a)? + length(b)? <= 44 => {
            json!(format!("{} and {}", py_str(a)?, py_str(b)?))
        }
        _ => json!(format!("{} areas", areas.len())),
    };
    if said.is_empty() {
        return Ok(shown);
    }
    Ok(json!(format!("{said}, {}", py_str(&shown)?)))
}

/// `_where`: where a row's size goes, in words.
fn place(e: &Value, ids: &[Value], names: &Names, one_part: bool) -> R<Value> {
    let n = ids.len();
    if truthy(&at(e, "rest_parts")?) && !truthy(&at(e, "parts")?) {
        let other = format!("the other {n} part{}", if n != 1 { "s" } else { "" });
        return Ok(json!(pick(one_part, "the rest of the part".into(), other)));
    }
    let (mut outside, mut areas) = (Vec::new(), Vec::new());
    for p in ids.iter().filter(|_| one_part) {
        if names.has(p)? {
            areas.push(p.clone())
        } else {
            outside.push(p.clone())
        }
    }
    if !one_part || outside != [json!("Part_1")] {
        return words_of(ids, names);
    }
    let more = format!(", {}", py_str(&words_of(&areas, names)?)?);
    let more = pick(areas.is_empty(), String::new(), more);
    Ok(json!(format!("the whole part{more}")))
}

/// `size_words`.
fn size_of(e: &Value) -> R<String> {
    let ask = text_or(&at(e, "ask")?, "size")?;
    let (lo, hi) = (at(e, "min_mm")?, at(e, "max_mm")?);
    let mm = |v: &Value| number(v).map(|x| g(x, 3));
    Ok(match ask.as_str() {
        "size" if lo.is_null() || hi.is_null() => String::new(),
        "size" if (number(&lo)? - number(&hi)?).abs() < 1e-12 => format!("{} mm", mm(&lo)?),
        "size" => format!("{}–{} mm", mm(&lo)?, mm(&hi)?),
        "refine" => "finer".into(),
        "coarsen" => "coarser".into(),
        "name" => "named".into(),
        _ => String::new(),
    })
}

/// `noun + "es"` or `+ "s"`.
fn plural(noun: &str) -> String {
    let es = ["ch", "sh", "s", "x"].iter().any(|end| noun.ends_with(end));
    format!("{noun}{}", if es { "es" } else { "s" })
}

/// `isinstance(v, int)`.
fn is_int(v: &Value) -> bool {
    matches!(py_type(v), "int" | "bool")
}

/// `_unsure_text`: the card's line for a phrase not placed.
fn unsure_text(u: &Value) -> R<String> {
    let quote = joined(&text_at(u, "quote")?);
    let n = at(u, "which_one")?;
    if is_int(&n) && py_int(&n)? > BigInt::from(1) {
        let nouns = plural(&text_or(&at(u, "noun")?, "place")?);
        let n = py_int(&n)?;
        let n = format!("{n} {nouns}");
        return Ok(format!(
            "Not set yet: “{quote}” - there are {n}, click the one you mean"
        ));
    }
    if truthy(&at(u, "none_of")?) {
        let nouns = plural(&py_str(&index(u, "none_of")?)?);
        let at = "on this part, click the face you mean";
        return Ok(format!("Not set yet: “{quote}” - no {nouns} {at}"));
    }
    Ok(format!("Couldn't tell which part is “{quote}”"))
}

/// engines/fea_part_sizes `_edges_entry`: a "finer" entry whose words name the edges, tied to whole parts.
fn edges_entry(e: &Value, features: &[Value]) -> R<bool> {
    let parts = ids_of(e)?;
    let text = fold(&text_at(e, "quote")?);
    let [edges, not_edges] = edge_words();
    if text_at(e, "ask")? != "refine"
        || !(edges.found(&text) && !not_edges.found(&text))
        || parts.is_empty()
    {
        return Ok(false);
    }
    for p in &parts {
        if has(features, p)? {
            return Ok(false);
        }
    }
    Ok(true)
}

/// `whole_or_rest`.
fn whole_or_rest_of(rows: &[Value]) -> R<Vec<Value>> {
    let mut others = false;
    for r in rows {
        if !truthy(&at(r, "rest")?) && !truthy(&at(r, "count")?) && truthy(&at(r, "size")?) {
            others = true;
            break;
        }
    }
    let said = json!(pick(others, "the rest of the part", "the whole part"));
    let mut out = Vec::new();
    for r in rows {
        let mut items = items_of(r).unwrap_or_default();
        let rest = truthy(&at(r, "rest")?);
        put(&mut items, json!("parts_text"), said.clone());
        out.push(if rest { dict_value(items) } else { r.clone() });
    }
    Ok(out)
}

/// render/part_pictures `number`: "9" for Part_9, "F3" for Feature_3.
fn picture_number(pid: &Value) -> R<String> {
    let n = tail(pid)?;
    Ok(pick(
        py_str(pid)?.starts_with("Feature_"),
        format!("F{n}"),
        n,
    ))
}

/// `{str(r["id"]): str(r.get(key) or "") for r in table if r.get("feature")}`.
fn of_areas(table: &[Value], key: &str) -> R<Items> {
    let mut out = Vec::new();
    for r in table {
        if truthy(&at(r, "feature")?) {
            let id = json!(py_str(&index(r, "id")?)?);
            put(&mut out, id, json!(text_at(r, key)?));
        }
    }
    Ok(out)
}

/// One card row per phrase that holds.
fn entry_row(e: &Value, names: &Names, one_part: bool) -> R<Value> {
    let ids = ids_of(e)?;
    let edges = edges_entry(e, &names.keys)?;
    let quote = at(e, "quote")?;
    let mut row = json!({"phrase": at(e, "phrase")?, "words": joined(&text_or(&quote, "")?),
        "quote": if truthy(&quote) { quote } else { json!("") }, "parts": ids.clone()});
    let chosen = truthy(&at(e, "chosen")?);
    row["parts_text"] = match (edges, chosen) {
        (true, _) => json!("the edges"),
        (false, true) => json!(py_str(&index(e, "chosen")?)?),
        (false, false) => place(e, &ids, names, one_part)?,
    };
    if chosen {
        row["chosen"] = json!(true);
    }
    row["size"] = json!(size_of(e)?);
    row["picked"] = json!(at(e, "why")? == json!("picked by you"));
    if edges {
        row["edges"] = json!(true);
    }
    if one_part && truthy(&at(e, "rest_parts")?) && !truthy(&at(e, "parts")?) && !edges {
        row["rest"] = json!(true);
    }
    Ok(row)
}

/// One card line per phrase the model could not place.
fn unsure_row(u: &Value) -> R<Value> {
    let quote = at(u, "quote")?;
    let mut row = json!({"phrase": at(u, "phrase")?, "words": joined(&text_or(&quote, "")?),
        "quote": if truthy(&quote) { quote } else { json!("") }, "text": unsure_text(u)?, "size": size_of(u)?});
    if is_int(&at(u, "which_one")?) {
        row["which_one"] = int(&py_int(&index(u, "which_one")?)?);
        row["noun"] = json!(text_at(u, "noun")?);
    }
    if truthy(&at(u, "none_of")?) {
        let none_of = json!(py_str(&index(u, "none_of")?)?);
        row["none_of"] = none_of.clone();
        row["noun"] = none_of;
        row["found"] = json!(text_at(u, "found")?);
    }
    Ok(row)
}

/// The table's parts for the picker: the largest `MAX_LISTED` beyond it.
fn parts_of(table: &[Value]) -> R<Vec<Value>> {
    let mut parts = Vec::new();
    for (i, r) in table.iter().enumerate() {
        let id = index(r, "id")?;
        let (n, name) = (picture_number(&id)?, at(r, "name")?);
        let name = match truthy(&at(r, "feature")?) {
            true => text_or(&name, "")?,
            false => body_readable(if truthy(&name) { name } else { json!("") })?,
        };
        parts.push(json!({"id": id, "n": n, "name": name, "colour": PALETTE[i % PALETTE.len()]}));
    }
    if parts.len() <= MAX_LISTED {
        return Ok(parts);
    }
    // sorted(table, key=lambda r: -float(r.get("volume_mm3") or 0)), as CPython's sort compares
    let mut keyed = Vec::new();
    for r in table {
        let v = at(r, "volume_mm3")?;
        let x = -(if truthy(&v) { number(&v)? } else { 0.0 });
        keyed.push((crate::js::number(x), r.clone()));
    }
    sort_keys(&mut keyed)?;
    let mut keep = Vec::new();
    for (_, r) in keyed.iter().take(MAX_LISTED) {
        add(&mut keep, index(r, "id")?)?;
    }
    let kept = parts.into_iter().map(|p| Ok((has(&keep, &p["id"])?, p)));
    Ok(kept
        .collect::<R<Vec<_>>>()?
        .into_iter()
        .filter(|x| x.0)
        .map(|x| x.1)
        .collect())
}

/// `rows_of`.
fn rows_from(reading: &Value, seen: &Value) -> R<Option<Value>> {
    if at(reading, "status")? != json!("used") {
        return Ok(None);
    }
    let table = items(&at(seen, "table")?)?;
    let names = Names::of(dict_value(of_areas(&table, "name")?));
    let mut singles = 0;
    for r in &table {
        singles += usize::from(!truthy(&at(r, "feature")?));
    }
    let mut rows = Vec::new();
    for e in items(&at(reading, "entries")?)? {
        rows.push(entry_row(&e, &names, singles == 1)?);
    }
    let unsure: Vec<Value> = items(&at(reading, "unsure")?)?
        .iter()
        .map(unsure_row)
        .collect::<R<_>>()?;
    if rows.is_empty() && unsure.is_empty() {
        return Ok(None);
    }
    let mut rows = whole_or_rest_of(&rows)?;
    // what a row covers on the picture: its parts, and the areas inside them no other row sized
    let inside = of_areas(&table, "in_part")?;
    let mut claimed: Vec<Value> = Vec::new();
    for p in rows.iter().flat_map(|r| each(&r["parts"])).flatten() {
        add(&mut claimed, p)?;
    }
    for r in &mut rows {
        let parts = each(&r["parts"]).unwrap_or_default();
        let mut lit = parts.clone();
        let more = inside
            .iter()
            .filter(|(f, p)| parts.contains(p) && !claimed.contains(f));
        lit.extend(more.map(|(f, _)| f.clone()));
        if lit.len() > parts.len() {
            r["lit"] = Value::Array(lit);
        }
    }
    let order: Vec<Value> = table.iter().map(|r| index(r, "id")).collect::<R<_>>()?;
    let mut out = json!({"status": "done", "rows": rows, "unsure": unsure, "parts": parts_of(&table)?, "order": order});
    if !inside.is_empty() {
        out["inside"] = dict_value(inside.into_iter().filter(|(_, p)| truthy(p)).collect());
    }
    let mut stored = Vec::new();
    for p in items(&at(seen, "pictures")?)? {
        add(&mut stored, at(&p, "name")?)?;
    }
    let mut views = Vec::new();
    for v in items(&at(seen, "views")?)? {
        let name = at(&v, "name")?;
        if has(&stored, &name)? && has(&stored, &json!(format!("{}_ids", py_str(&name)?)))? {
            let kept = items_of(&v).unwrap_or_default().into_iter();
            let kept = kept.filter(|(k, _)| VIEW_KEYS.iter().any(|w| k.as_str() == Some(w)));
            let mut view: Items = kept.collect();
            view.sort_by_key(|(k, _)| VIEW_KEYS.iter().position(|w| k.as_str() == Some(w)));
            views.push(dict_value(view));
        }
    }
    if let Some(first) = views.first() {
        let all = truthy(&at(first, "hidden")?);
        views.truncate(if all { views.len() } else { 1 });
        out["views"] = Value::Array(views);
    }
    if truthy(&at(seen, "model")?) {
        out["model"] = json!(true);
    }
    Ok(Some(out))
}

// ------------------------------------------------------------------------------------------------
// the exports

/// Port of `parts_words` (`src/meshpipeline/application/part_matches_rows.py:22`).
pub fn parts_words(ids: Value, names: Option<Value>) -> Result<Value, String> {
    answer((|| {
        let ids = iterate(&unlone(ids)?)?;
        words_of(&ids, &Names::of(unlone(names.unwrap_or_default())?))
    })())
}

/// Port of `whole_or_rest` (`src/meshpipeline/application/part_matches_rows.py:58`).
pub fn whole_or_rest(rows: Value) -> Result<Value, String> {
    answer((|| {
        Ok(Value::Array(whole_or_rest_of(&iterate(&unlone(rows)?)?)?))
    })())
}

/// Port of `size_words` (`src/meshpipeline/application/part_matches_rows.py:91`).
pub fn size_words(e: Value) -> Result<Value, String> {
    answer((|| Ok(json!(size_of(&unlone(e)?)?)))())
}

/// Port of `rows_of` (`src/meshpipeline/application/part_matches_rows.py:117`).
pub fn rows_of(reading: Value, seen: Value, session_id: Value) -> Result<Option<Value>, String> {
    let _call = call();
    let _ = session_id;
    let got = unlone(reading).and_then(|r| rows_from(&r, &unlone(seen)?));
    got.map(|v| v.map(relone)).map_err(out_err)
}

/// Port of `readable` (`src/meshpipeline/application/part_matches_rows.py:192`).
pub fn readable(name: Value) -> Result<Value, String> {
    answer((|| Ok(json!(body_readable(unlone(name)?)?)))())
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn rows_and_words_read_as_the_card_says_them() {
        let names = json!({"Feature_2": "4 holes"});
        let ids = json!(["Part_1", "Part_2", "Part_3", "Part_7", "Feature_2"]);
        assert_eq!(
            parts_words(ids, Some(names)).unwrap(),
            json!("parts 1–3 and 7, 4 holes")
        );
        assert_eq!(
            size_words(json!({"min_mm": 3, "max_mm": 4.0})).unwrap(),
            json!("3–4 mm")
        );
        let e = json!({"quote": "finer at the edges", "ask": "refine", "parts": ["Part_1"]});
        // the part's name carries a lone surrogate (a name cut mid-emoji): nothing carried outlives the call
        let seen = json!({"table": [{"id": "Part_1", "name": {"$utf16": [82, 0xD83D]}}]});
        let got = rows_of(json!({"status": "used", "entries": [e]}), seen, json!("s")).unwrap();
        assert_eq!(got.unwrap()["rows"][0]["parts_text"], json!("the edges"));
        assert!(!turn_rs::port::carry::carrying());
    }
}
