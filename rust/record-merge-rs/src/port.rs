//! The Rust port of `src/meshpipeline/engineer/record_merge.py`: a kept note with its answer, the slots a restored
//! engineer record takes in, and the notes it still holds untaken.

#![forbid(unsafe_code)]

use num_bigint::BigInt;
use num_traits::FromPrimitive;
use serde_json::{Value, json};
use turn_rs::port::dicts::{dict_value, hashable, items_of, iterate, py_type};
use turn_rs::port::{at, carry, equal, int, py_int, py_str};

type R<T> = Result<T, String>;
type Items = Vec<(Value, Value)>;

/// The keys of a note `take_in` keeps.
const KEPT: &str = "id time words picks pictures answer about";

fn truthy(v: &Value) -> bool {
    vocabulary_rs::port::truthy(v)
}

/// `f(v or none)`, for the `none` that stands for a falsy value.
fn or<T>(v: &Value, f: impl FnOnce(&Value) -> R<T>, none: T) -> R<T> {
    if truthy(v) { f(v) } else { Ok(none) }
}

/// `iter(v)`'s items, or Python's TypeError.
fn iter(v: &Value) -> R<Vec<Value>> {
    iterate(v).ok_or_else(|| format!("TypeError: '{}' object is not iterable", py_type(v)))
}

/// `v or []` iterated.
fn each(v: &Value) -> R<Vec<Value>> {
    or(v, iter, Vec::new())
}

/// `str(v or "")`.
fn text(v: &Value) -> R<String> {
    or(v, py_str, String::new())
}

/// `int(v or 0)`.
fn int_or_zero(v: &Value) -> R<BigInt> {
    or(v, py_int, BigInt::from(0))
}

fn place(items: &Items, key: &str) -> Option<usize> {
    items.iter().position(|(k, _)| k.as_str() == Some(key))
}

/// `d[key] = value`.
fn put(items: &mut Items, key: &str, value: Value) {
    match place(items, key) {
        Some(i) => items[i].1 = value,
        None => items.push((json!(key), value)),
    }
}

/// `d.setdefault(key, [])` then the attribute `method` of it: the list, or Python's AttributeError.
fn list_of<'a>(items: &'a mut Items, key: &str, method: &str) -> R<&'a mut Vec<Value>> {
    let i = place(items, key).unwrap_or_else(|| {
        items.push((json!(key), json!([])));
        items.len() - 1
    });
    let v = &mut items[i].1;
    let kind = py_type(v);
    match v {
        Value::Array(a) if kind == "list" => Ok(a),
        _ => Err(format!(
            "AttributeError: '{kind}' object has no attribute '{method}'"
        )),
    }
}

/// `x in s` of a set held as its members (hash, then `==`).
fn member(set: &[Value], x: &Value) -> R<bool> {
    hashable(x)?;
    Ok(set.iter().any(|m| equal(m, x)))
}

/// A float as the bindings carry it (NaN and the infinities as `$num`).
fn float(f: f64) -> Value {
    match f {
        f if f.is_nan() => json!({"$num": "NaN"}),
        f if f.is_infinite() => json!({"$num": if f > 0.0 { "Infinity" } else { "-Infinity" }}),
        f => json!(f),
    }
}

/// `n + 1` of a slot's number: an int, or a float.
fn plus_one(n: &Value) -> R<Result<BigInt, f64>> {
    match py_type(n) {
        "bool" | "int" => Ok(Ok(py_int(n)? + 1)),
        "float" => Ok(Err(turn_rs::port::number(n)? + 1.0)),
        k @ ("str" | "list" | "tuple") => Err(format!(
            "TypeError: can only concatenate {k} (not \"int\") to {k}"
        )),
        k => Err(format!(
            "TypeError: unsupported operand type(s) for +: '{k}' and 'int'"
        )),
    }
}

/// `max(nxt, b)`: `b` only when it is greater (an int compared with a float exactly).
fn max_of(nxt: &Result<BigInt, f64>, b: BigInt) -> Value {
    let greater = match nxt {
        Ok(a) => b > *a,
        // (NaN and the infinities have no floor: b is greater than -inf only)
        Err(f) => BigInt::from_f64(f.floor()).map_or(*f < 0.0, |floor| b > floor),
    };
    match nxt {
        _ if greater => int(&b),
        Ok(a) => int(a),
        Err(f) => float(*f),
    }
}

fn answered_of(note: &Value, got: &Value) -> R<Value> {
    if items_of(got).is_none() {
        return Ok(note.clone());
    }
    let mut pictures = each(&at(note, "pictures")?)?;
    let new: Vec<Value> = each(&at(got, "pictures")?)?
        .into_iter()
        .filter(|p| !pictures.iter().any(|q| equal(q, p)))
        .collect();
    pictures.extend(new);
    let answer = text(&at(got, "answer")?)?;
    let chat = [at(got, "chat")?, at(note, "chat")?]
        .into_iter()
        .find(truthy);
    let mut out = items_of(note).unwrap_or_default();
    put(&mut out, "answer", json!(answer));
    put(&mut out, "chat", chat.unwrap_or_else(|| json!([])));
    put(&mut out, "pictures", Value::Array(pictures));
    put(&mut out, "about", json!(text(&at(got, "about")?)?));
    Ok(dict_value(out))
}

/// `take_in`'s body over `s`'s items (changed as Python changes the dict, also when it raises): (read, pictured).
fn take_in(items: &mut Items, s: &Value, slots: &Value) -> R<(Vec<Value>, Vec<Value>)> {
    let mut done: Vec<Value> = Vec::new();
    for i in each(&at(s, "midrun_merged")?)? {
        if !member(&done, &i)? {
            done.push(i);
        }
    }
    let mut nxt = Ok(int_or_zero(&at(s, "midrun_slot_clean")?)?);
    let (mut read, mut pictured, mut clean) = (Vec::new(), Vec::new(), None);
    for slot in iter(slots)? {
        let k = py_type(&slot);
        let pair =
            iterate(&slot).ok_or(format!("TypeError: cannot unpack non-iterable {k} object"))?;
        let [n, note] = pair.as_slice() else {
            return Err(match pair.len() {
                n @ (0 | 1) => {
                    format!("ValueError: not enough values to unpack (expected 2, got {n})")
                }
                _ => "ValueError: too many values to unpack (expected 2)".into(),
            });
        };
        nxt = plus_one(n)?;
        if truthy(&at(note, "taken")?) {
            continue;
        }
        clean.get_or_insert_with(|| n.clone());
        let id = at(note, "id")?;
        read.push(json!({"$tuple": [n, py_str(&id)?]}));
        if member(&done, &id)? {
            continue;
        }
        // (the attribute is looked up before the argument is read)
        let more = each(&at(note, "chat")?);
        list_of(items, "chat", "extend")?.extend(more?);
        let typed = !truthy(&at(note, "told")?);
        if typed {
            let words = text(&at(note, "words")?)?;
            list_of(items, "said", "append")?.push(json!(words));
        }
        let mut kept: Items = KEPT
            .split(' ')
            .map(|k| Ok((json!(k), at(note, k)?)))
            .collect::<R<_>>()?;
        if !typed {
            kept.push((json!("told"), json!(true)));
        }
        list_of(items, "midrun", "append")?.push(dict_value(kept));
        pictured.push(note.clone());
        done.push(id);
    }
    let mut merged: Vec<String> = done
        .iter()
        .filter(|i| truthy(i))
        .map(py_str)
        .collect::<R<_>>()?;
    merged.sort_by(|a, b| a.chars().map(carry::point).cmp(b.chars().map(carry::point)));
    if place(items, "chat").is_none() {
        items.push((json!("chat"), Value::Null));
    }
    put(items, "midrun_merged", json!(merged));
    let next = place(items, "midrun_slot_next").map_or(Value::Null, |i| items[i].1.clone());
    let next = int_or_zero(&next)?;
    let clean = clean.unwrap_or_else(|| match &nxt {
        Ok(n) => int(n),
        Err(f) => float(*f),
    });
    put(items, "midrun_slot_next", max_of(&nxt, next));
    put(items, "midrun_slot_clean", clean);
    Ok((read, pictured))
}

/// Port of `answered` (`src/meshpipeline/engineer/record_merge.py:26`).
pub fn answered(
    note: serde_json::Value,
    got: serde_json::Value,
) -> Result<serde_json::Value, String> {
    let _call = carry::call();
    let got = (|| answered_of(&carry::unlone(note)?, &carry::unlone(got)?))();
    carry::answer(got)
}

/// Port of `slot_start` (`src/meshpipeline/engineer/record_merge.py:37`).
pub fn slot_start(s: serde_json::Value) -> Result<serde_json::Value, String> {
    let _call = carry::call();
    let got = (|| int_or_zero(&at(&carry::unlone(s)?, "midrun_slot_clean")?).map(|n| int(&n)))();
    carry::answer(got)
}

/// Port of `taken_in` (`src/meshpipeline/engineer/record_merge.py:75`): `s` changed in place as `take_in` changes it.
pub fn taken_in(
    s: &mut serde_json::Value,
    slots: serde_json::Value,
) -> Result<serde_json::Value, String> {
    let _call = carry::call();
    let got = (|| {
        let (work, slots) = (carry::unlone(s.clone())?, carry::unlone(slots)?);
        let mut items = items_of(&work).unwrap_or_default();
        let got = take_in(&mut items, &work, &slots);
        if items_of(&work).is_some() {
            *s = dict_value(items);
        }
        let (read, pictured) = got?;
        Ok(json!({"session": s.clone(), "read": read, "pictured": pictured}))
    })();
    // (the dict as changed, its carried lone surrogates back as Python's own, whatever the call came to)
    if carry::carrying() {
        *s = carry::relone(s.clone());
    }
    carry::answer(got)
}

/// Port of `untaken` (`src/meshpipeline/engineer/record_merge.py:81`).
pub fn untaken(s: serde_json::Value) -> Result<Vec<serde_json::Value>, String> {
    let _call = carry::call();
    let got = (|| {
        let mut out = Vec::new();
        for n in each(&at(&carry::unlone(s)?, "midrun")?)? {
            if !truthy(&at(&n, "taken")?) {
                out.push(n);
            }
        }
        Ok(Value::Array(out))
    })();
    // INFALLIBLE: the body answers a list, and relone keeps a list a list
    carry::answer(got).map(|v| v.as_array().cloned().unwrap_or_default())
}
