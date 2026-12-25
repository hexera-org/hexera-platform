//! The Rust port of `src/meshpipeline/agents/intake/brief_spec.py`: the pure steps of reading the user's words into the
//! model spec - which words the said-kind reader is asked about, one section's answer kept and its one retry, the
//! sections' rows made into the spec, and the reading finished from the model's spec or from the fixed word rules.

#![forbid(unsafe_code)]

use brief_rows_rs::port as rows_of;
use ground_plane_rs::port::type_name;
use num_bigint::BigInt;
use serde_json::{Value, json};
use turn_rs::port::dicts::{dict_value, items_of, marker, py_dict};
use turn_rs::port::{
    as_float, at, equal, int, is_mapping, items, number, py_int, py_str, str_or_empty,
};
use vocabulary_rs::port::truthy;

type R<T> = Result<T, String>;

/// brief_rows.RETRY, either side of the reason.
const RETRY: [&str; 2] = [
    "Your answer could not be read: ",
    ". Answer again with ONE JSON object and nothing else - {\"rows\": [...], \"question\": \"\"} - every row complete.",
];

/// `v[key]` of a mapping, with Python's errors.
fn index(v: &Value, key: &str) -> R<Value> {
    let found = items_of(v).ok_or_else(|| match type_name(v) {
        "str" => "TypeError: string indices must be integers, not 'str'".to_owned(),
        t @ ("list" | "tuple") => {
            format!("TypeError: {t} indices must be integers or slices, not str")
        }
        t => format!("TypeError: '{t}' object is not subscriptable"),
    })?;
    match found.into_iter().find(|(k, _)| k.as_str() == Some(key)) {
        Some((_, x)) => Ok(x),
        None => Err(format!("KeyError: '{key}'")),
    }
}

/// `iter(v)`, Python's TypeError for what is not iterable.
fn iterated(v: &Value) -> R<Vec<Value>> {
    let t = type_name(v);
    turn_rs::port::dicts::iterate(v)
        .ok_or_else(|| format!("TypeError: '{t}' object is not iterable"))
}

/// `[f(x) for x in xs]`.
fn each<T>(xs: &[Value], f: impl Fn(&Value) -> R<T>) -> R<Vec<T>> {
    xs.iter().map(f).collect()
}

/// `d[key] = x` for each item, on a dict (its other items kept in order).
fn put(d: &mut Value, more: Vec<(&str, Value)>) -> R<()> {
    let mut all = py_dict(&Some(d.clone()))?;
    for (key, x) in more {
        match all.iter_mut().find(|(k, _)| k.as_str() == Some(key)) {
            Some(slot) => slot.1 = x,
            None => all.push((json!(key), x)),
        }
    }
    *d = dict_value(all);
    Ok(())
}

/// `v[0]` and `len(v)`, with Python's errors.
fn first_and_len(v: &Value) -> (R<Value>, R<usize>) {
    let t = type_name(v);
    if let Some(found) = items_of(v) {
        let zero = found
            .iter()
            .find(|(k, _)| k.as_f64() == Some(0.0) || *k == json!(false));
        let zero = zero.map(|p| p.1.clone()).ok_or("KeyError: 0".to_owned());
        return (zero, Ok(found.len()));
    }
    let not_sub = format!("TypeError: '{t}' object is not subscriptable");
    let Some(all) = turn_rs::port::dicts::iterate(v) else {
        return (
            Err(not_sub),
            Err(format!("TypeError: object of type '{t}' has no len()")),
        );
    };
    let what = if t == "str" { "string" } else { t };
    let first = all
        .first()
        .cloned()
        .ok_or(format!("IndexError: {what} index out of range"));
    (if t == "set" { Err(not_sub) } else { first }, Ok(all.len()))
}

/// `sum(xs)` of the counts: exact while they are ints, then plain float additions.
fn summed(xs: &[Value]) -> R<Value> {
    let (mut whole, mut float) = (BigInt::from(0), None::<f64>);
    for x in xs {
        let (left, t) = (if float.is_some() { "float" } else { "int" }, type_name(x));
        let n = match (marker(x), x) {
            (None, Value::Number(n)) if n.is_f64() => Err(number(x)?),
            (None, Value::Bool(_) | Value::Number(_)) | (Some(("$int", _)), _) => Ok(py_int(x)?),
            (Some(("$num" | "$float", _)), _) => Err(number(x)?),
            _ => {
                return Err(format!(
                    "TypeError: unsupported operand type(s) for +: '{left}' and '{t}'"
                ));
            }
        };
        float = match (n, float) {
            (Ok(i), None) => {
                whole += i;
                None
            }
            (Ok(i), Some(f)) => Some(f + as_float(&i)?),
            (Err(y), f) => Some(f.map_or(as_float(&whole), Ok)? + y),
        };
    }
    Ok(float.map_or_else(|| int(&whole), |f| json!(f)))
}

/// Port of `unlabelled` (`src/meshpipeline/agents/intake/brief_spec.py:32`).
pub fn unlabelled(words: Value) -> Result<Vec<i64>, String> {
    let mut out = Vec::new();
    for (i, w) in iterated(&words)?.iter().enumerate() {
        if !str_or_empty(&at(w, "source")?)?.starts_with("document") && !truthy(&at(w, "kind")?) {
            out.push(i64::try_from(i).map_err(|e| e.to_string())?);
        }
    }
    Ok(out)
}

/// Port of `answer_kept` (`src/meshpipeline/agents/intake/brief_spec.py:38`).
pub fn answer_kept(sec: Value, got: Value, facts: Value) -> Result<Value, String> {
    let checked = rows_of::checked_rows(at(&got, "rows")?, sec, facts)?;
    let Some(("$tuple", Value::Array(pair))) = marker(&checked) else {
        return Err("ValueError: not enough values to unpack (expected 2)".into());
    };
    let q = str_or_empty(&at(&got, "question")?)?;
    let q = q.trim_matches(|c: char| c.is_whitespace() || ('\u{1c}'..='\u{1f}').contains(&c));
    Ok(json!({"rows": pair[0], "counts": pair[1], "question": q}))
}

/// Port of `asked_again` (`src/meshpipeline/agents/intake/brief_spec.py:44`).
pub fn asked_again(msgs: Value, text: String, err: String) -> Result<Vec<Value>, String> {
    let t = type_name(&msgs);
    let mut out = turn_rs::port::dicts::iterate(&msgs)
        .ok_or_else(|| format!("TypeError: Value after * must be an iterable, not {t}"))?;
    out.push(json!({"role": "assistant", "content": text.chars().take(6000).collect::<String>()}));
    out.push(json!({"role": "user", "content": format!("{}{err}{}", RETRY[0], RETRY[1])}));
    Ok(out)
}

/// `sorted(_ids_of(facts)[0])`: the measured bodies' ids (their features' ids read on the way, as `_ids_of` reads them).
fn body_ids(facts: &Value) -> R<Vec<String>> {
    let mut bodies: Vec<String> = Vec::new();
    for b in items(&at(facts, "bodies")?)?.into_iter().filter(is_mapping) {
        if !truthy(&at(&b, "id")?) {
            continue;
        }
        bodies.push(py_str(&index(&b, "id")?)?);
        for v in [at(&b, "holes")?, at(&b, "flanges")?] {
            let t = type_name(&v);
            if truthy(&v) && turn_rs::port::dicts::iterate(&v).is_none() {
                return Err(format!(
                    "TypeError: Value after * must be an iterable, not {t}"
                ));
            }
        }
    }
    bodies.sort();
    bodies.dedup();
    Ok(bodies)
}

/// Port of `spec_from` (`src/meshpipeline/agents/intake/brief_spec.py:49`).
pub fn spec_from(
    done: Value,
    items_given: Value,
    facts: Value,
    sections: Value,
    whys: Value,
) -> Result<Value, String> {
    let all_done = iterated(&done)?;
    let groups = each(&all_done, |a| index(a, "rows"))?;
    let merged = json!(rows_of::merged(json!(groups))?);
    let rows = rows_of::without_questions(merged, items_given.clone())?;
    let (first, _) = first_and_len(&done);
    let mut counts: Vec<(Value, Value)> = Vec::new();
    for k in iterated(&index(&first?, "counts")?)? {
        let key = py_str(&k)?;
        let total = summed(&each(&all_done, |a| index(&index(a, "counts")?, &key))?)?;
        counts.retain(|(x, _)| *x != k);
        counts.push((k, total));
    }
    index(&dict_value(counts.clone()), "dropped_unquoted")?;
    let mut rows = rows_of::placed(&mut json!(rows))?;
    let mut rows = rows_of::bound_places(&mut rows, facts.clone())?;
    let rows = spec_edits_rs::port::latest_whole_size(&mut rows)?;
    let mut spec = spec_edits_rs::port::fold(rows.clone(), Some(body_ids(&facts)?))?;
    let given = iterated(&items_given)?;
    let texts = each(&given, |w| str_or_empty(&at(w, "text")?))?;
    let all = iterated(&rows)?;
    let mut unplaced = Vec::new();
    for r in &all {
        let about = index(r, "about")?;
        let kind = index(&about, "kind")?;
        let places = ["part", "feature", "face"];
        if !places.iter().any(|k| equal(&kind, &json!(k))) || truthy(&index(&about, "ids")?) {
            continue;
        }
        // `_clicked`: the row's words came in a message sent with faces picked
        let found = rows_of::found(str_or_empty(&at(r, "quote")?)?, texts.clone())?;
        let picked = found.and_then(|i| given.get(usize::try_from(i).ok()?));
        let faces = match picked {
            Some(w) => at(w, "faces")?,
            None => Value::Null,
        };
        if !truthy(&faces) {
            unplaced.push(r.clone());
        }
    }
    let mut asked = String::new();
    for a in &all_done {
        let q = index(a, "question")?;
        if truthy(&q) {
            asked = py_str(&q)?;
            break;
        }
    }
    let mut question = rows_of::question_kept(asked, json!(unplaced), json!(given))?;
    if let (true, Some(u)) = (question.is_empty(), unplaced.first()) {
        let name = index(&index(u, "about")?, "name")?;
        let named = if truthy(&name) {
            name
        } else {
            index(u, "point")?
        };
        let named = py_str(&named)?;
        question = format!("Which part is \u{201c}{named}\u{201d}? Click it on the model.");
    }
    let mut said = Vec::new();
    for r in &all {
        if equal(&index(r, "status")?, &json!("noted")) {
            continue;
        }
        let text = index(r, "quote")?;
        let not = equal(&index(r, "status")?, &json!("not_possible"));
        let applied = if not { json!("") } else { index(r, "point")? };
        let (status, why) = (index(r, "status")?, index(r, "why")?);
        said.push(json!({"text": text, "applied_as": applied, "status": status, "why": why}));
    }
    let (question, by) = (
        json!(question.chars().take(240).collect::<String>()),
        json!("model"),
    );
    let more = vec![("brief", rows), ("question", question)];
    put(
        &mut spec,
        [more, vec![("by", by), ("said", json!(said))]].concat(),
    )?;
    if truthy(&whys) {
        let mut joined = Vec::new();
        for (i, w) in iterated(&whys)?.iter().enumerate() {
            let t = type_name(w);
            let s = w.as_str().ok_or_else(|| {
                format!("TypeError: sequence item {i}: expected str instance, {t} found")
            })?;
            joined.push(s.to_owned());
        }
        put(&mut spec, vec![("by_why", json!(joined.join("; ")))])?;
    }
    let n = first_and_len(&sections).1?;
    let (mut read_counts, answered) = (dict_value(counts), json!(all_done.len()));
    put(
        &mut read_counts,
        vec![("sections", json!(n)), ("answered", answered)],
    )?;
    put(&mut spec, vec![("read_counts", read_counts)])?;
    Ok(spec)
}

/// Port of `model_reading` (`src/meshpipeline/agents/intake/brief_spec.py:79`).
pub fn model_reading(spec: &mut Value, words: Value, facts: Value) -> Result<Value, String> {
    let missed = spec_fills_rs::port::with_missed_treatments(spec.clone(), words, facts.clone())?;
    let mut out = spec_fills_rs::port::with_meshable_sizes(missed.clone(), facts.clone(), None)?;
    // (both hand back the spec they were given when they change nothing: the places then go on it)
    let same = missed == *spec && out == missed;
    let found = spec_rules_rs::port::places_of(&facts, &out)?;
    if truthy(&found) {
        put(&mut out, vec![("places", found)])?;
        if same {
            spec.clone_from(&out);
        }
    }
    Ok(out)
}

/// Port of `rules_reading` (`src/meshpipeline/agents/intake/brief_spec.py:89`).
pub fn rules_reading(words: Value, facts: Value, why: Value) -> Result<Value, String> {
    let words = iterated(&words)?;
    let docs = each(&words, |w| {
        Ok(str_or_empty(&at(w, "source")?)?.starts_with("document"))
    })?;
    let given: Vec<Value> = words
        .iter()
        .zip(docs)
        .filter(|p| !p.1)
        .map(|p| p.0.clone())
        .collect();
    let asks = spec_fills_rs::port::asks_only(json!(if given.is_empty() { words } else { given }))?;
    let read = spec_rules_rs::port::rules_read(json!(asks), facts.clone())?;
    let mut draft = spec_fills_rs::port::with_meshable_sizes(read, facts, None)?;
    put(&mut draft, vec![("by", json!("rules"))])?;
    if truthy(&why) {
        put(&mut draft, vec![("by_why", why)])?;
    }
    Ok(draft)
}
