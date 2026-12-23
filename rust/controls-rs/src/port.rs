//! The Rust port of `src/meshpipeline/engineer/controls.py`'s pure rules over a plan's commands: which command one
//! is (`aimed`), the ones in force (`latest`, `in_force`), a base size and an element count as one (`one_size`). Values
//! arrive as the bindings send Python's (`serde_json::Value` plus `$` markers) and every read keeps Python's errors.
//! The Python-value helpers the card's ports share live here too (`str()`, `repr()`, `json.dumps(sort_keys=True,
//! default=str)`, `in`, `len()`, `str.join`, `str.isalpha`, `str.splitlines`, a dict's items), so the ports built on
//! these rules (card-details-rs, card-form-edit-rs) take them from one place.

#![forbid(unsafe_code)]

use display_names_rs::port::py_space;
use ground_plane_rs::port::{iterate, type_name};
use serde_json::{Value, json};
use std::cmp::Ordering;
use turn_rs::port::carry::{answer, call, point};
use turn_rs::port::dicts::{dict_value, hashable, items_of};
use turn_rs::port::{dumps_sorted, equal, items, py_str};
use unicode_general_category::{GeneralCategory as G, get_general_category};
use user_notes_rs::port::py::{arg, get, is, subscript};
use vocabulary_rs::port::truthy;

pub type R<T> = Result<T, String>;
pub type Pairs = Vec<(Value, Value)>;

/// controls.FROM_CARD: a number the user set on the card.
pub const FROM_CARD: &str = "card";

// ------------------------------------------------------------------------------------------------
// Python's values

/// Two strs in Python's order (by code point).
pub fn py_order(a: &str, b: &str) -> Ordering {
    a.chars().map(point).cmp(b.chars().map(point))
}

pub fn marker_of(v: &Value) -> Option<(&str, &Value)> {
    v.as_object().and_then(vocabulary_rs::port::marker)
}

/// `isinstance(v, dict)`.
pub fn is_dict(v: &Value) -> bool {
    items_of(v).is_some()
}

/// `repr(v)`.
pub fn repr(v: &Value) -> R<String> {
    let list = py_str(&json!([v]))?;
    Ok(list[1..list.len() - 1].to_owned())
}

/// `repr(b)` of bytes.
pub fn bytes_repr(b: &[u8]) -> String {
    let quote = pick(b.contains(&b'\'') && !b.contains(&b'"'), '"', '\'');
    let mut out = format!("b{quote}");
    for &c in b {
        match c {
            b'\\' => out.push_str("\\\\"),
            b'\t' => out.push_str("\\t"),
            b'\n' => out.push_str("\\n"),
            b'\r' => out.push_str("\\r"),
            c if char::from(c) == quote => out.extend(['\\', quote]),
            0x20..=0x7e => out.push(char::from(c)),
            c => out.push_str(&format!("\\x{c:02x}")),
        }
    }
    out.push(quote);
    out
}

pub fn bytes_of(v: &Value) -> Option<Vec<u8>> {
    match marker_of(v)? {
        ("$bytes", Value::Array(a)) => a.iter().map(|b| u8::try_from(b.as_u64()?).ok()).collect(),
        _ => None,
    }
}

/// `str(v)`.
pub fn text(v: &Value) -> R<String> {
    if let Some(b) = bytes_of(v) {
        return Ok(bytes_repr(&b));
    }
    match marker_of(v) {
        Some(("$set", Value::Array(a))) if a.is_empty() => Ok("set()".into()),
        Some(("$set", Value::Array(a))) => {
            let all: R<Vec<String>> = a.iter().map(repr).collect();
            Ok(format!("{{{}}}", all?.join(", ")))
        }
        _ => py_str(v),
    }
}

/// `a if yes else b`, for two values already at hand.
pub fn pick<T>(yes: bool, a: T, b: T) -> T {
    if yes { a } else { b }
}

/// `str(v or "")`.
pub fn text_or_empty(v: &Value) -> R<String> {
    text_or(v, "")
}

/// `str(v or default)`.
pub fn text_or(v: &Value, default: &str) -> R<String> {
    if truthy(v) {
        text(v)
    } else {
        Ok(default.into())
    }
}

/// `str.strip()`.
pub fn strip(s: &str) -> String {
    s.trim_matches(py_space).to_owned()
}

/// `_where_key`: `json.dumps(where, sort_keys=True, default=str)`.
pub fn where_key(wh: &Value) -> R<String> {
    dumps_sorted(&set_words(wh)?, true)
}

/// The value with each set as `default=str` writes it (`str(v)`), for `json.dumps`.
pub fn set_words(v: &Value) -> R<Value> {
    Ok(match (marker_of(v), v) {
        (Some(("$set", _)), _) => json!(text(v)?),
        (None, Value::Array(a)) => Value::Array(a.iter().map(set_words).collect::<R<_>>()?),
        (Some(("$tuple", Value::Array(a))), _) => {
            json!({"$tuple": a.iter().map(set_words).collect::<R<Vec<_>>>()?})
        }
        (None | Some(("$dict" | "$object", _)), Value::Object(_)) => {
            let pairs = items_of(v).unwrap_or_default().into_iter();
            dict_value(
                pairs
                    .map(|(k, x)| Ok((k, set_words(&x)?)))
                    .collect::<R<_>>()?,
            )
        }
        _ => v.clone(),
    })
}

/// `"value" in r`: a dict's key, a list's or tuple's item, a str's part.
pub fn holds(r: &Value, key: &Value) -> R<bool> {
    if let Some(pairs) = items_of(r) {
        hashable(key)?;
        return Ok(pairs.iter().any(|(k, _)| equal(k, key)));
    }
    match (type_name(r), r, key.as_str()) {
        (_, Value::String(s), Some(k)) => Ok(s.contains(k)),
        (_, Value::String(_), None) => Err(format!(
            "TypeError: 'in <string>' requires string as left operand, not {}",
            type_name(key)
        )),
        ("list" | "tuple" | "set", ..) => Ok(iterate(r)?.iter().any(|x| equal(x, key))),
        ("bytes", ..) => Err("TypeError: a bytes-like object is required, not 'str'".into()),
        (kind, ..) => Err(format!(
            "TypeError: argument of type '{kind}' is not iterable"
        )),
    }
}

/// `sep.join(words)`: Python's TypeError for an item that is no str.
pub fn join(sep: &str, words: &[Value]) -> R<String> {
    let mut out = Vec::new();
    for (i, w) in words.iter().enumerate() {
        out.push(w.as_str().map(str::to_owned).ok_or_else(|| {
            let t = type_name(w);
            format!("TypeError: sequence item {i}: expected str instance, {t} found")
        })?);
    }
    Ok(out.join(sep))
}

/// `{k: copy.deepcopy(v) for k, v in c.items() if k not in drop}`.
pub fn without(c: &Value, drop: &[&str]) -> R<Pairs> {
    let all = items_of(c).ok_or_else(|| no_attr(c, "items"))?;
    Ok(all
        .into_iter()
        .filter(|(k, _)| !drop.iter().any(|d| is(k, d)))
        .collect())
}

pub fn no_attr(v: &Value, name: &str) -> String {
    format!(
        "AttributeError: '{}' object has no attribute '{name}'",
        type_name(v)
    )
}

/// `d[key] = x` in a dict held as its items.
pub fn put(d: &mut Pairs, key: &str, x: Value) {
    match d.iter_mut().find(|(k, _)| is(k, key)) {
        Some(slot) => slot.1 = x,
        None => d.push((json!(key), x)),
    }
}

/// `str.isalpha()`: every character a letter (L*), and one at least.
pub fn alpha(s: &str) -> bool {
    use G::{LowercaseLetter, ModifierLetter, OtherLetter, TitlecaseLetter, UppercaseLetter};
    let letter = |c: char| {
        let cat = get_general_category(c);
        matches!(cat, UppercaseLetter | LowercaseLetter | TitlecaseLetter)
            || matches!(cat, ModifierLetter | OtherLetter)
    };
    !s.is_empty() && s.chars().all(letter)
}

/// `len(s.splitlines())`.
pub fn line_count(s: &str) -> usize {
    let breaks = "\n\r\u{b}\u{c}\u{1c}\u{1d}\u{1e}\u{85}\u{2028}\u{2029}";
    let (mut n, mut open, mut last) = (0, false, ' ');
    for c in s.chars() {
        if breaks.contains(c) {
            n += usize::from(!(last == '\r' && c == '\n'));
            open = false;
        } else {
            open = true;
        }
        last = c;
    }
    n + usize::from(open)
}

pub const AIMS: [&str; 8] = [
    "where",
    "from",
    "within",
    "faces",
    "parts",
    "pairs",
    "method",
    "expression",
];
pub const STEPS: [&str; 4] = ["fix_spot", "fix_wall", "rework", "optimise"];

/// `controls.aimed`: which command this is (a later one of the same kind on the same places replaces it).
pub fn aim_of(c: &Value) -> R<String> {
    let place = |v: Value| -> Value {
        match &v {
            Value::Array(a) if a.iter().all(Value::is_string) => {
                let mut s: Vec<&str> = a.iter().filter_map(Value::as_str).collect();
                s.sort_by(|a, b| py_order(a, b));
                json!(s)
            }
            _ => v,
        }
    };
    let op = get(c, "op")?;
    let what = if STEPS.iter().any(|s| is(&op, s)) {
        dict_value(without(c, &["op", "id", "sources", "note", "warnings"])?)
    } else if is(&op, "group") {
        json!({"name": get(c, "name")?})
    } else {
        let mut what = Vec::new();
        for k in AIMS {
            if truthy(&get(c, k)?) {
                what.push((json!(k), place(subscript(c, &json!(k))?)));
            }
        }
        if truthy(&get(c, "level_scale")?) {
            what.push((json!("level"), json!(true)));
        }
        dict_value(what)
    };
    where_key(&json!([op, what]))
}

/// `controls.latest`: the commands with the ones a later command replaced gone, in the order each was last set (as
/// indices into `controls`).
pub fn latest_at(controls: &[Value]) -> R<Vec<usize>> {
    let mut seen: Vec<(String, usize)> = Vec::new();
    for (i, c) in controls.iter().enumerate() {
        if is_dict(c) && truthy(&get(c, "op")?) {
            let key = aim_of(c)?;
            seen.retain(|(k, _)| *k != key);
            seen.push((key, i));
        }
    }
    Ok(seen.into_iter().map(|(_, i)| i).collect())
}

/// `card_form.effective` (`controls.latest`): the commands that build.
pub fn latest_of(controls: &Value) -> R<Vec<Value>> {
    let all = items(controls)?;
    Ok(latest_at(&all)?
        .into_iter()
        .map(|i| all[i].clone())
        .collect())
}

/// `[*v]`: Python's own words for what is no iterable.
pub fn starred(v: &Value) -> R<Vec<Value>> {
    iterate(v).map_err(|_| {
        format!(
            "TypeError: Value after * must be an iterable, not {}",
            type_name(v)
        )
    })
}

/// `len(v)`, or Python's TypeError.
pub fn length(v: &Value) -> R<usize> {
    if let Some(p) = items_of(v) {
        return Ok(p.len());
    }
    match (type_name(v), v) {
        (_, Value::String(s)) => Ok(s.chars().count()),
        ("list" | "tuple" | "set" | "bytes", _) => Ok(iterate(v)?.len()),
        (t, _) => Err(format!("TypeError: object of type '{t}' has no len()")),
    }
}

/// `v or {}`.
pub fn or_dict(v: Value) -> Value {
    pick(truthy(&v), v, json!({}))
}

// ------------------------------------------------------------------------------------------------
// the rules

/// `base_size`: the base size command (a size on the whole part).
pub fn is_base_size(c: &Value) -> R<bool> {
    Ok(is(&get(c, "op")?, "size") && equal(&get(c, "where")?, &json!(["all"])))
}

/// `in_force`: the commands a build is given; a place given a size again on its own leaves the group it had one with.
pub fn in_force_of(controls: &Value) -> R<Vec<Value>> {
    let (mut out, mut taken): (Vec<Value>, Vec<String>) = (Vec::new(), Vec::new());
    for c in latest_of(controls)?.into_iter().rev() {
        if !is(&subscript(&c, &json!("op"))?, "size") {
            out.push(c);
            continue;
        }
        let mut wh = Vec::new();
        for w in items(&get(&c, "where")?)? {
            if !w.as_str().is_some_and(|s| taken.iter().any(|t| t == s)) {
                wh.push(w);
            }
        }
        taken.extend(wh.iter().filter_map(Value::as_str).map(str::to_owned));
        if wh.is_empty() {
            continue;
        }
        let mut c2 = items_of(&c).unwrap_or_default();
        put(&mut c2, "where", Value::Array(wh));
        out.push(dict_value(c2));
    }
    out.reverse();
    Ok(out)
}

/// `_users`: whether the user gave this command's numbers, in words or on the card.
fn users(c: &Value) -> R<bool> {
    let sources = or_dict(get(c, "sources")?);
    let all = items_of(&sources).ok_or_else(|| no_attr(&sources, "values"))?;
    let by = |s: &Value| {
        is_dict(s)
            && ["user", FROM_CARD]
                .iter()
                .any(|w| is(&get(s, "from").unwrap_or_default(), w))
    };
    Ok(all.iter().any(|(_, s)| by(s)))
}

/// `one_size`: (the commands with the other of a base size and a count gone, the ones that went).
pub fn one_size_of(controls: &Value) -> R<(Value, Vec<Value>)> {
    let counts = |c: &Value| -> R<bool> { Ok(is(&get(c, "op")?, "count_target")) };
    let last_of = |test: &dyn Fn(&Value) -> R<bool>| -> R<Option<usize>> {
        for i in (0..length(controls)?).rev() {
            if test(&subscript(controls, &json!(i))?)? {
                return Ok(Some(i));
            }
        }
        Ok(None)
    };
    let size = last_of(&is_base_size)?;
    let (Some(size), Some(count)) = (size, last_of(&counts)?) else {
        return Ok((controls.clone(), Vec::new()));
    };
    let at = |i: usize| subscript(controls, &json!(i));
    let count_wins = users(&at(count)?)? && (!users(&at(size)?)? || count > size);
    let out = |c: &Value| {
        if count_wins {
            is_base_size(c)
        } else {
            counts(c)
        }
    };
    let (mut kept, mut gone) = (Vec::new(), Vec::new());
    let all = iterate(controls)?;
    for c in &all {
        if !out(c)? {
            kept.push(c.clone());
        }
    }
    for c in &all {
        if out(c)? {
            gone.push(c.clone());
        }
    }
    Ok((Value::Array(kept), gone))
}

// ------------------------------------------------------------------------------------------------
// the exports

/// Port of `base_size` (`src/meshpipeline/engineer/controls.py:49`).
pub fn base_size(c: Value) -> Result<bool, String> {
    let _call = call();
    answer(arg(Some(c)).and_then(|c| Ok(json!(is_base_size(&c)?)))).map(|v| truthy(&v))
}

/// Port of `aimed` (`src/meshpipeline/engineer/controls.py:60`).
pub fn aimed(c: Value) -> Result<Value, String> {
    let _call = call();
    answer(arg(Some(c)).and_then(|c| Ok(json!(aim_of(&c)?))))
}

/// Port of `latest` (`src/meshpipeline/engineer/controls.py:76`).
pub fn latest(controls: Value) -> Result<Vec<Value>, String> {
    let got = go(|| Ok(Value::Array(latest_of(&arg(Some(controls))?)?)))?;
    Ok(got.as_array().cloned().unwrap_or_default())
}

/// Port of `in_force` (`src/meshpipeline/engineer/controls.py:87`).
pub fn in_force(controls: Value) -> Result<Vec<Value>, String> {
    let got = go(|| Ok(Value::Array(in_force_of(&arg(Some(controls))?)?)))?;
    Ok(got.as_array().cloned().unwrap_or_default())
}

/// Port of `one_size` (`src/meshpipeline/engineer/controls.py:109`).
pub fn one_size(controls: Value) -> Result<Value, String> {
    go(|| {
        let (kept, gone) = one_size_of(&arg(Some(controls))?)?;
        Ok(json!({"$tuple": [kept, gone]}))
    })
}

/// An export's body, with Python's lone surrogates carried in and out.
fn go(f: impl FnOnce() -> R<Value>) -> R<Value> {
    let _call = call();
    answer(f())
}
