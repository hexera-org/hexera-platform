//! The Rust port of `src/meshpipeline/application/study_reap.py`: the study engine's reap rules - which working
//! workers a read of the study settles (the silent ones without a heartbeat, the lost ones whose heartbeat stopped) -
//! from the rows and the clock's reading handed in.

#![forbid(unsafe_code)]

use ground_plane_rs::port::{digit, iterate, type_name};
use serde_json::{Value, json};
use turn_rs::port::dicts::items_of;
use turn_rs::port::{at, equal, int, number, py_int};
use vocabulary_rs::port::truthy;

/// `engineer/routes/base.STALL_S`.
const STALL_S: f64 = 20.0 * 60.0;
/// `WORKER_SILENT_S`: the stall rule doubled.
const WORKER_SILENT_S: f64 = 2.0 * STALL_S;
/// `LOST_AFTER_BEATS`.
const LOST_AFTER_BEATS: f64 = 3.0;

/// `_strptime.TimeRE` for `%Y`, `%m`, `%d`, `%H`, `%M`, `%S` (CPython 3.12): each directive's alternatives in order,
/// each position two characters - an ASCII range `lo hi`, or `**` for `\d` (a decimal digit of any script).
const YEAR: &[&str] = &["********"];
const MONTH: &[&str] = &["1102", "0019", "19"];
const DAY: &[&str] = &["3301", "12**", "0019", "19", "  19"];
const HOUR: &[&str] = &["2203", "01**", "**"];
const MINUTE: &[&str] = &["05**", "**"];
const SECOND: &[&str] = &["6601", "05**", "**"];
/// `%Y-%m-%dT%H:%M:%SZ` as `_strptime` compiles it: each field and the literal after it (IGNORECASE: `t`, `z` too).
const FORMAT: [(&[&str], char); 6] = [
    (YEAR, '-'),
    (MONTH, '-'),
    (DAY, 'T'),
    (HOUR, ':'),
    (MINUTE, ':'),
    (SECOND, 'Z'),
];

/// `format_regex.match(text)` from field `t` at `pos`, backtracking as `re` does: the end, and each field's value.
fn matched(text: &[char], t: usize, pos: usize, fields: &mut Vec<u32>) -> Option<usize> {
    let Some((alternatives, lit)) = FORMAT.get(t) else {
        return Some(pos);
    };
    for alt in *alternatives {
        let classes: Vec<char> = alt.chars().collect();
        let n = classes.len() / 2;
        let Some(got) = text.get(pos..pos + n) else {
            continue;
        };
        let fits = classes.chunks(2).zip(got).all(|(k, c)| match k {
            ['*', '*'] => digit(*c).is_some(),
            [lo, hi] => (lo..=hi).contains(&c),
            _ => false,
        });
        let after = text.get(pos + n).copied();
        if !fits || after.map(|c| c.to_ascii_uppercase()) != Some(*lit) {
            continue;
        }
        // (`int(...)` of the digits: a leading space is stripped)
        fields.push(
            got.iter()
                .filter_map(|c| digit(*c))
                .fold(0, |v, d| v * 10 + u32::from(d)),
        );
        if let Some(end) = matched(text, t + 1, pos + n + 1, fields) {
            return Some(end);
        }
        fields.pop();
    }
    None
}

/// `datetime.strptime(text, "%Y-%m-%dT%H:%M:%SZ").replace(tzinfo=UTC).timestamp()`, None for its ValueError.
fn stamp_of(text: &str) -> Option<f64> {
    let chars: Vec<char> = text.chars().collect();
    let mut f = Vec::with_capacity(6);
    // ("unconverted data remains" past the match)
    if matched(&chars, 0, 0, &mut f)? != chars.len() {
        return None;
    }
    let [year, month, day, hour, minute, second] = f[..] else {
        return None;
    };
    let date = chrono::NaiveDate::from_ymd_opt(i32::try_from(year).ok()?, month, day)?;
    // (a year 0 is out of datetime's range; a second of 60 or 61 matches and is refused by datetime)
    if year < 1 || second > 59 {
        return None;
    }
    let t = date
        .and_hms_opt(hour, minute, second)?
        .and_utc()
        .timestamp();
    #[expect(
        clippy::cast_precision_loss,
        reason = "a whole second of years 1..9999 is exact in a double"
    )]
    Some(t as f64)
}

/// Port of `_stamp_s`: `str(stamp)` read as an engine stamp, None when it is not one. Only a str can be one (no other
/// value's `str()` has the stamp's shape).
pub fn _stamp_s(stamp: Value) -> Result<Option<f64>, String> {
    Ok(match &stamp {
        Value::String(s) => stamp_of(s),
        _ => None,
    })
}

/// `w.get("beat") or w.get("since")`.
fn beat_of(w: &Value) -> Result<Value, String> {
    let beat = at(w, "beat")?;
    if truthy(&beat) {
        Ok(beat)
    } else {
        at(w, "since")
    }
}

/// `w.get("state") != "working"`.
fn not_working(w: &Value) -> Result<bool, String> {
    Ok(!equal(&at(w, "state")?, &json!("working")))
}

/// Port of `lost`.
pub fn lost(w: Value, now_s: f64) -> Result<bool, String> {
    if not_working(&w)? || !truthy(&at(&w, "beat_s")?) {
        return Ok(false);
    }
    let Some(t) = _stamp_s(beat_of(&w)?)? else {
        return Ok(false);
    };
    Ok(now_s - t > LOST_AFTER_BEATS * number(&index(&w, "beat_s")?)?)
}

/// `v[key]` with a str key, or Python's error.
fn index(v: &Value, key: &str) -> Result<Value, String> {
    if let Some(items) = items_of(v) {
        return items
            .into_iter()
            .find_map(|(k, x)| (k.as_str() == Some(key)).then_some(x))
            .ok_or_else(|| format!("KeyError: '{key}'"));
    }
    Err(match type_name(v) {
        t @ ("list" | "tuple") => {
            format!("TypeError: {t} indices must be integers or slices, not str")
        }
        "str" => "TypeError: string indices must be integers, not 'str'".to_owned(),
        "bytes" => "TypeError: byte indices must be integers or slices, not str".to_owned(),
        t => format!("TypeError: '{t}' object is not subscriptable"),
    })
}

/// Port of `reaped`: `(stale, gone)` - the builds of the silent workers, `(round n, worker)` of the lost ones.
pub fn reaped(rounds: Value, now_s: f64, restart: bool) -> Result<Value, String> {
    let limit = now_s - WORKER_SILENT_S;
    let (mut stale, mut gone) = (Vec::new(), Vec::new());
    for r in &iterate(&rounds)? {
        for w in iterate(&index(r, "workers")?)? {
            if not_working(&w)? {
                continue;
            }
            if truthy(&at(&w, "beat_s")?) {
                if restart && lost(w.clone(), now_s)? {
                    gone.push(json!({"$tuple": [index(r, "n")?, w]}));
                }
                continue;
            }
            if let Some(t) = _stamp_s(beat_of(&w)?)?
                && t < limit
            {
                stale.push(int(&py_int(&index(&w, "build")?)?));
            }
        }
    }
    Ok(json!({"$tuple": [stale, gone]}))
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn stamps_read_as_strptime_reads_them() {
        assert_eq!(_stamp_s(json!("1970-01-01T00:00:00Z")), Ok(Some(0.0)));
        assert_eq!(_stamp_s(json!("1970-1-2t0:0:1z")), Ok(Some(86401.0)));
        assert_eq!(_stamp_s(json!("1970-01- 2T00:00:00Z")), Ok(Some(86400.0)));
        assert_eq!(_stamp_s(json!("2026-02-30T00:00:00Z")), Ok(None));
        assert_eq!(_stamp_s(json!("2026-12-23T08:00:60Z")), Ok(None));
        assert_eq!(_stamp_s(json!("2026-12-23T08:00:00Z ")), Ok(None));
        assert_eq!(_stamp_s(json!(5)), Ok(None));
    }

    #[test]
    fn a_beat_three_periods_old_is_lost() {
        let w = json!({"state": "working", "beat_s": 60.0, "beat": "1970-01-01T00:00:00Z"});
        assert_eq!(lost(w.clone(), 180.0), Ok(false));
        assert_eq!(lost(w, 180.5), Ok(true));
        assert!(lost(json!([]), 0.0).is_err());
    }
}
