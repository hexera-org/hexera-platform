//! The Rust port of `src/meshpipeline/agents/intake/reply_reads.py`: what the chat's reply writer reads of the part
//! and the run, as plain data (the app's own facts, the bodies' names, the one-body facts of a check with no parts
//! table, the running note, the run's state). Python's values through turn-rs (`str()`, `int()`, `float()`, `.get`,
//! iteration); the note through reply-note-rs `brief` and reply-did-rs `item`.

#![forbid(unsafe_code)]

use std::sync::LazyLock;

use num_bigint::BigInt;
use num_traits::{FromPrimitive, ToPrimitive, Zero};
use serde_json::{Map, Value, json};
use turn_rs::port::{
    at, at_or, equal, int, is_mapping, items, number, py_int, py_str, str_or_empty,
};
use vocabulary_rs::port::truthy;

type R<T> = Result<T, String>;

const PART_READ_ONCE: &str = "the part's file was read and measured once, after the upload. The measurements are kept and used for every reply: a message does not read, measure or check the part again";
const PART_BEING_READ: &str = "the part's file is being read and measured now. This happens once for an upload, not again for each message";
const NOT_KNOWN: &str = "not known";
const RUNNING_NEXT: &str = "watch the run in the box above; once it finishes they can ask about the result or ask for a change on it";
const RUNNING_FALLBACK: &str = "The mesh is still being made, so nothing can change in this run now. Watch it in the box above; the result shows there when it finishes.";

/// `reply_note._PART_ID.fullmatch`: `\bpart[_ ](\d+)\b`, case-insensitive (the boundaries hold at both ends).
static PART_ID: LazyLock<regex::Regex> =
    LazyLock::new(|| regex::Regex::new(r"(?i)^part[_ ]\d+$").expect("a fixed pattern"));

/// A float as the bindings carry it.
fn fv(x: f64) -> Value {
    match x {
        x if x.is_nan() => json!({"$num": "NaN"}),
        x if x.is_infinite() => json!({"$num": if x > 0.0 { "Infinity" } else { "-Infinity" }}),
        x if x == 0.0 && x.is_sign_negative() => json!({"$num": "-0"}),
        x => json!(x),
    }
}

/// `round(x)` of a float: the nearest int, ties to even.
fn round_int(x: f64) -> R<BigInt> {
    if x.is_nan() {
        return Err("ValueError: cannot convert float NaN to integer".into());
    }
    if x.is_infinite() {
        return Err("OverflowError: cannot convert float infinity to integer".into());
    }
    BigInt::from_f64(x.round_ties_even())
        .ok_or_else(|| "OverflowError: cannot convert float to integer".into())
}

/// Port of `about_of` (`src/meshpipeline/agents/intake/reply_reads.py:30`).
pub fn about_of(check: Value, at_: Option<f64>, now: f64) -> Result<Value, String> {
    let waited = match at_ {
        Some(a) if a != 0.0 => int(&round_int(now - a)?.max(BigInt::zero())),
        _ => json!(NOT_KNOWN),
    };
    let mut out = json!({"this_reply": "you are writing it now, from the conversation and this note",
        "seconds_this_message_has_waited": waited, "why_an_earlier_reply_took_long": NOT_KNOWN});
    let status = if is_mapping(&check) {
        at(&check, "status")?
    } else {
        Value::Null
    };
    if truthy(&status) {
        let working = matches!(status.as_str(), Some("pending" | "scouted"));
        let part = if working {
            PART_BEING_READ
        } else {
            PART_READ_ONCE
        };
        out["the_part"] = json!(part);
        let progress = at(&check, "progress")?;
        let step = if is_mapping(&progress) {
            at_or(&progress, "current")?
        } else {
            json!("")
        };
        if working && truthy(&step) {
            out["happening_now"] = json!(py_str(&step)?);
        }
    }
    Ok(out)
}

/// Port of `names_of` (`src/meshpipeline/agents/intake/reply_reads.py:49`).
pub fn names_of(facts: Value) -> Result<Value, String> {
    let mut out = Map::new();
    for b in items(&at(&facts, "bodies")?)? {
        if !is_mapping(&b) {
            continue;
        }
        let bid = str_or_empty(&at(&b, "id")?)?;
        let said = str_or_empty(&at(&b, "name")?)?;
        // `" ".join(name.split())`: str.isspace is Unicode's White_Space and U+001C..U+001F
        let space = |c: char| c.is_whitespace() || ('\x1c'..='\x1f').contains(&c);
        let name = said
            .split(space)
            .filter(|w| !w.is_empty())
            .collect::<Vec<_>>()
            .join(" ");
        if !bid.is_empty()
            && !name.is_empty()
            && !PART_ID.is_match(&name)
            && patch_names_rs::port::casefold(&name) != patch_names_rs::port::casefold(&bid)
        {
            out.insert(bid, json!(name));
        }
    }
    Ok(Value::Object(out))
}

/// `sorted(xs, reverse=True)` as CPython sorts a short list of floats: the list reversed, a run counted, the rest put
/// in by binary insertion (`<` alone, so NaN lands where CPython puts it), reversed back.
#[expect(
    clippy::neg_cmp_op_on_partial_ord,
    reason = "CPython's count_run asks `not (a < b)`, which a NaN answers apart from `a >= b`"
)]
fn sorted_desc(mut xs: Vec<f64>) -> Vec<f64> {
    xs.reverse();
    let n = xs.len();
    if n > 1 {
        // count_run
        let mut run = 2;
        if xs[1] < xs[0] {
            while run < n && xs[run] < xs[run - 1] {
                run += 1;
            }
            xs[..run].reverse();
        } else {
            while run < n && !(xs[run] < xs[run - 1]) {
                run += 1;
            }
        }
        // binarysort(lo, hi, start = run)
        for start in run..n {
            let pivot = xs[start];
            let (mut l, mut r) = (0, start);
            while l < r {
                let p = l + ((r - l) >> 1);
                if pivot < xs[p] {
                    r = p;
                } else {
                    l = p + 1;
                }
            }
            xs.copy_within(l..start, l + 1);
            xs[l] = pivot;
        }
    }
    xs.reverse();
    xs
}

/// Port of `proposal_facts` (`src/meshpipeline/agents/intake/reply_reads.py:62`).
pub fn proposal_facts(check: Option<Value>) -> Result<Option<Value>, String> {
    let check = check.unwrap_or_default();
    let prop = at_or(&check, "proposal")?;
    let prop = if truthy(&prop) { prop } else { json!({}) };
    let mut size = Vec::new();
    for v in items(&at(&prop, "size_mm")?)? {
        if matches!(
            ground_plane_rs::port::type_name(&v),
            "int" | "float" | "bool"
        ) {
            size.push(number(&v)?);
        }
    }
    if size.len() != 3 {
        return Ok(None);
    }
    let name = str_or_empty(&at(&prop, "part")?)?;
    let sizes: Vec<Value> = sorted_desc(size).into_iter().map(fv).collect();
    let up = at(&prop, "up_axis")?;
    let up = if truthy(&up) {
        py_str(&up)?
    } else {
        "z".into()
    };
    let up = up
        .to_lowercase()
        .chars()
        .last()
        .map_or("z".into(), String::from);
    Ok(Some(json!({
        "bodies": [{"id": "Part_1", "name": name, "size_mm": sizes}],
        "neighbours": [],
        "up": up,
    })))
}

/// `dict(v)`: a mapping copied; else an iterable of pairs (a key equal to an earlier one keeps its place and takes
/// the later value; keys that are no str are carried as `{"$dict": [[k, v], ...]}`); Python's errors otherwise.
fn dict_of(v: &Value) -> R<Value> {
    if is_mapping(v) {
        return Ok(v.clone());
    }
    let mut pairs: Vec<(Value, Value)> = Vec::new();
    for (i, el) in items(v)?.into_iter().enumerate() {
        let kind = ground_plane_rs::port::type_name(&el);
        let scalar = matches!(kind, "int" | "float" | "bool" | "NoneType");
        let kv = items(&el).ok().filter(|_| !scalar).ok_or_else(|| {
            format!(
                "TypeError: cannot convert dictionary update sequence element #{i} to a sequence"
            )
        })?;
        if kv.len() != 2 {
            return Err(format!(
                "ValueError: dictionary update sequence element #{i} has length {}; 2 is required",
                kv.len()
            ));
        }
        let (k, x) = (kv[0].clone(), kv[1].clone());
        let kind = ground_plane_rs::port::type_name(&k);
        if matches!(kind, "list" | "dict" | "set") {
            return Err(format!("TypeError: unhashable type: '{kind}'"));
        }
        match pairs.iter_mut().find(|(have, _)| equal(have, &k)) {
            Some(slot) => slot.1 = x,
            None => pairs.push((k, x)),
        }
    }
    if pairs.iter().all(|(k, _)| k.is_string()) {
        let mut m = Map::new();
        for (k, x) in pairs {
            m.insert(k.as_str().unwrap_or_default().to_owned(), x);
        }
        return Ok(Value::Object(m));
    }
    Ok(json!({"$dict": pairs.into_iter().map(|(k, x)| json!([k, x])).collect::<Vec<_>>()}))
}

/// Port of `running_note` (`src/meshpipeline/agents/intake/reply_reads.py:73`).
///
/// `run` defaults to `None` in the source.
pub fn running_note(text: String, run: Option<Value>) -> Result<Value, String> {
    let did = reply_did_rs::port::item(
        text.clone(),
        reply_did_rs::port::NOTHING.into(),
        String::new(),
        "the run is already going; nothing in it can change now".into(),
        String::new(),
    )?;
    let run = run.unwrap_or_default();
    let facts = if truthy(&run) {
        Some(json!({"the_run": dict_of(&run)?}))
    } else {
        None
    };
    reply_note_rs::port::brief(
        text,
        "the mesh is being made now".into(),
        Some(json!([did])),
        None,
        0,
        String::new(),
        None,
        None,
        facts,
        RUNNING_NEXT.into(),
        String::new(),
        RUNNING_FALLBACK.into(),
    )
}

/// The days from 0001-01-01 to January 1st of year `y`, as `datetime` counts them (the proleptic Gregorian calendar).
const fn days_before(y: i128) -> i128 {
    let p = y - 1;
    p * 365 + p / 4 - p / 100 + p / 400
}
const DAY_US: i128 = 86_400_000_000;
/// `datetime.min` (year 1) and `datetime.max` (year 9999, its last microsecond), in microseconds from 1970-01-01.
const MIN_US: i128 = -days_before(1970) * DAY_US;
const MAX_US: i128 = (days_before(10_000) - days_before(1970)) * DAY_US - 1;

/// `datetime(1970, 1, 1, tzinfo=UTC) + timedelta(microseconds=v)`, as microseconds from that moment.
fn moment(v: &Value) -> R<i128> {
    let kind = ground_plane_rs::port::type_name(v);
    let us: BigInt = match kind {
        "int" | "bool" => py_int(v)?,
        "float" => round_int(number(v)?)?,
        _ => {
            return Err(format!(
                "TypeError: unsupported type for timedelta microseconds component: {kind}"
            ));
        }
    };
    let day = BigInt::from(DAY_US);
    let (q, r) = (&us / &day, &us % &day);
    let days = if r < BigInt::zero() { q - 1 } else { q };
    let Some(days) = days.to_i32() else {
        return Err("OverflowError: Python int too large to convert to C int".into());
    };
    if days.unsigned_abs() > 999_999_999 {
        return Err(format!(
            "OverflowError: days={days}; must have magnitude <= 999999999"
        ));
    }
    let us = us
        .to_i128()
        .ok_or("OverflowError: date value out of range")?;
    if !(MIN_US..=MAX_US).contains(&us) {
        return Err("OverflowError: date value out of range".into());
    }
    Ok(us)
}

/// `(a - b).total_seconds()`: the microseconds over a million, correctly rounded.
fn seconds(us: i128) -> f64 {
    let sign = if us < 0 { "-" } else { "" };
    let a = us.unsigned_abs();
    format!("{sign}{}.{:06}", a / 1_000_000, a % 1_000_000)
        .parse()
        .unwrap_or(f64::NAN)
}

/// Port of `run_facts_data` (`src/meshpipeline/agents/intake/reply_reads.py:103`).
pub fn run_facts_data(job: Option<Value>, now: Value) -> Result<Value, String> {
    let Some(job) = job.filter(|j| !j.is_null()) else {
        moment(&now)?;
        return Ok(json!({}));
    };
    let mut times = Vec::new();
    for k in ["started_at", "created_at"] {
        let v = at(&job, k)?;
        times.push(if v.is_null() { None } else { Some(moment(&v)?) });
    }
    let (started, created) = (times[0], times[1]);
    let status = str_or_empty(&at(&job, "status")?)?;
    let attempt = at(&job, "current_attempt")?;
    let now = moment(&now)?;
    let made = started.is_some() && status == "running";
    let mut out = json!({"state": if made { "being made" } else { "waiting to start" }});
    if let Some(since) = started.or(created) {
        let mins = round_int(seconds(now - since) / 60.0)?;
        out["minutes_so_far"] = int(&mins.max(BigInt::zero()));
    }
    if truthy(&attempt) && py_int(&attempt)? > BigInt::from(1) {
        out["note"] = json!("this is a second try of the run (the first stopped early)");
    }
    Ok(out)
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn sorts_and_divides_as_cpython_does() {
        // (Python: sorted([1.0, nan, 3.0], reverse=True) == [1.0, nan, 3.0])
        let got = sorted_desc(vec![1.0, f64::NAN, 3.0]);
        assert!(got[0] == 1.0 && got[1].is_nan() && got[2] == 3.0, "{got:?}");
        assert_eq!(sorted_desc(vec![1.0, 3.0, 2.0]), vec![3.0, 2.0, 1.0]);
        assert_eq!((seconds(-1_500_000), seconds(1)), (-1.5, 1e-6));
        assert!(
            moment(&json!(MAX_US as i64 + 1))
                .unwrap_err()
                .contains("date value")
        );
    }
}
