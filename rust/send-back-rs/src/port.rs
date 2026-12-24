//! Port of `src/meshpipeline/api/v1/send_back.py`: what a send-back with no mark says to Opus (`_send_back_words`
//! through `send_back_told`) and the delivered run's time in whole minutes (`change_request.minutes_of` of
//! `_run_start` through `last_run_minutes`).

#![forbid(unsafe_code)]

use serde_json::{Value, json};

/// `s.strip()`: Python's `str.isspace` is Rust's `char::is_whitespace` plus U+001C..U+001F (as review-outcome-rs reads
/// it; py-compat's copy would put this unit past its size).
fn strip(s: &str) -> &str {
    s.trim_matches(|c: char| c.is_whitespace() || ('\u{1c}'..='\u{1f}').contains(&c))
}

/// `_send_back_words(comment, flags, marks, mode=mode, of_job=of_job, marks_lost=..., pressed=pressed)` with no mark
/// tied: (the words as typed, the head and the words or what stands for them), `n` being `len(flags)`.
fn head_lines(
    comment: &str,
    n: usize,
    mode: &str,
    of_job: &str,
    pressed: bool,
) -> (String, Vec<String>) {
    let mut head = if mode == "accept" {
        format!(
            "[Sent on the delivered mesh (run {of_job}) from its box \"Is this mesh good enough for your study?\" \
             (shown when the mesh was held back): they say why it is good enough for them. Their words:]"
        )
    } else {
        let marks = match n {
            0 => String::new(),
            1 => ", with 1 mark on it".to_owned(),
            n => format!(", with {n} marks on it"),
        };
        format!("[Sent back on the delivered mesh (run {of_job}){marks}. Their words:]")
    };
    if pressed {
        head = format!(
            "[They pressed Proceed on a change card put up for this part before you had it; it starts nothing by \
             itself. What the card held follows.]\n{head}"
        );
    }
    let typed = if pressed { "" } else { strip(comment) };
    let lines = if typed.is_empty() {
        let held = strip(comment);
        vec![
            head,
            (if held.is_empty() {
                "(no words, only the marks)"
            } else {
                held
            })
            .to_owned(),
        ]
    } else {
        vec![head.replace(
            " Their words:]",
            " Their words are this turn's message; the marks follow.]",
        )]
    };
    (typed.to_owned(), lines)
}

/// `_send_back_words(comment, [], [], mode=mode, of_job=of_job, marks_lost=False, pressed=pressed)`: (the words as
/// typed, the facts told with them), as `{"$tuple": [typed, told]}`.
pub fn send_back_told(
    comment: String,
    mode: String,
    of_job: String,
    pressed: bool,
) -> Result<Value, String> {
    let (typed, lines) = head_lines(&comment, 0, &mode, &of_job, pressed);
    Ok(json!({ "$tuple": [typed, lines.join("\n")] }))
}

/// `_send_back_words(comment, flags, [], mode=mode, of_job=of_job, marks_lost=True, pressed=pressed)`: each mark said
/// untied, the face list being gone, with its own words, its button and the size typed beside it.
pub fn send_back_lost_told(
    comment: String,
    flags: Value,
    mode: String,
    of_job: String,
    pressed: bool,
) -> Result<Value, String> {
    words(&comment, &flags, &[], true, &mode, &of_job, pressed)
}

/// `_send_back_words(comment, flags, marks, mode=mode, of_job=of_job, marks_lost=False, pressed=pressed)` with each
/// mark's faces as the face map tied them (`faces[i]`; [] for a mark on no face of the part).
pub fn send_back_marks_told(
    comment: String,
    flags: Value,
    faces: Value,
    mode: String,
    of_job: String,
    pressed: bool,
) -> Result<Value, String> {
    use turn_rs::port::dicts::{iterate, py_type};
    let not_iterable = |v: &Value| format!("TypeError: '{}' object is not iterable", py_type(v));
    // `[MarkFaces(i, tuple(f)) for i, f in enumerate(faces, 1)]`
    let mut marks = Vec::new();
    for f in iterate(&faces).ok_or_else(|| not_iterable(&faces))? {
        marks.push(iterate(&f).ok_or_else(|| not_iterable(&f))?);
    }
    words(&comment, &flags, &marks, false, &mode, &of_job, pressed)
}

/// `_send_back_words`: the head and the words, then a line per mark (`marks[i]`: the faces it ties, when there is one).
fn words(
    comment: &str,
    flags: &Value,
    marks: &[Vec<Value>],
    marks_lost: bool,
    mode: &str,
    of_job: &str,
    pressed: bool,
) -> Result<Value, String> {
    use turn_rs::port::dicts::{iterate, py_type};
    use turn_rs::port::{at, general, joined, py_str};
    // `len(flags)`, then `enumerate(flags, 1)`
    let n = match (turn_rs::port::dicts::marker(flags), flags) {
        (None, Value::String(s)) => Some(s.chars().count()),
        _ => iterate(flags).map(|items| items.len()),
    };
    let n = n.ok_or_else(|| {
        format!(
            "TypeError: object of type '{}' has no len()",
            py_type(flags)
        )
    })?;
    let (typed, mut lines) = head_lines(comment, n, mode, of_job, pressed);
    for (i, f) in iterate(flags).unwrap_or_default().iter().enumerate() {
        let place = match marks.get(i).filter(|m| !m.is_empty()) {
            Some(faces) => {
                let mut said = Vec::new();
                for x in faces.iter().take(4) {
                    let label = at(x, "label")?;
                    let shown = if vocabulary_rs::port::truthy(&label) {
                        label
                    } else {
                        at(x, "id")?
                    };
                    said.push(face_hits_rs::port::plain(&py_str(&shown)?));
                }
                format!("on {}", said.join(", "))
            }
            None if marks_lost => {
                "not tied to a face (the upload's face list is no longer kept)".to_owned()
            }
            None => "on no face of the part (off it, or on a cut through it)".to_owned(),
        };
        let mut put = Vec::new();
        let note = at(f, "note")?;
        if vocabulary_rs::port::truthy(&note) {
            put.push(format!(
                "their words there: \"{}\"",
                joined(&py_str(&note)?)
            ));
        }
        let ask = at(f, "ask")?;
        if vocabulary_rs::port::truthy(&ask) {
            put.push(format!("button: {}", py_str(&ask)?));
        }
        let size = at(f, "size_mm")?;
        if vocabulary_rs::port::truthy(&size) {
            put.push(format!("size typed: {} mm", general(&size)?));
        }
        let tail = if put.is_empty() {
            String::new()
        } else {
            format!("; {}", put.join("; "))
        };
        lines.push(format!("Mark {} {place}{tail}", i + 1));
    }
    Ok(json!({ "$tuple": [typed, lines.join("\n")] }))
}

/// Microseconds in a second.
const SECOND_US: i64 = 1_000_000;
/// `datetime(1, 1, 1, tzinfo=timezone.utc)` and `datetime(9999, 12, 31, 23, 59, 59, 999999, tzinfo=timezone.utc)` in
/// microseconds since the epoch: what `_EPOCH + timedelta(microseconds=us)` can hold.
const FIRST_US: i64 = -62_135_596_800 * SECOND_US;
const LAST_US: i64 = 253_402_300_800 * SECOND_US - 1;

/// `_EPOCH + timedelta(microseconds=us)`, the instant as microseconds; Python's OverflowError past the dates it holds.
fn at(us: Option<i64>) -> Result<Option<i64>, String> {
    match us {
        Some(t) if !(FIRST_US..=LAST_US).contains(&t) => {
            Err("OverflowError: date value out of range".into())
        }
        other => Ok(other),
    }
}

/// `n / 10**6` for ints as Python divides them: the float nearest the exact quotient, ties to even.
fn true_div_million(n: i64) -> f64 {
    const EXACT: u64 = 1 << 53;
    let m = n.unsigned_abs();
    if m <= EXACT {
        return n as f64 / 1e6;
    }
    // the quotient q = m / 10**6 is at least 2**33: scale it to 53 significant bits, round, scale back
    let d = u128::from(SECOND_US.unsigned_abs());
    let m = u128::from(m);
    let mut e: i32 = 0; // 2**e <= q < 2**(e+1)
    while (d << (e + 1)) <= m {
        e += 1;
    }
    let shift = 52 - e; // negative: q * 2**shift has 53 bits before the point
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

/// `change_request.minutes_of(started, ended)`: whole minutes (at least 1), None when either is unknown or the time
/// is not positive.
fn minutes_of(started: Option<i64>, ended: Option<i64>) -> Option<i64> {
    let (Some(s), Some(e)) = (started, ended) else {
        return None; // (`ended - started` raises on None: caught, unknown)
    };
    let secs = true_div_million(e - s);
    // `round(secs / 60.0)`: halves to even
    (secs > 0.0).then(|| 1.max((secs / 60.0).round_ties_even() as i64))
}

/// `DisputeOut.last_run_minutes`: `minutes_of(_run_start(parent), parent.ended_at)` of a run whose times are given in
/// microseconds since the epoch (`_run_start`: when it was created, else when it started).
pub fn last_run_minutes(
    created_us: Option<i64>,
    started_us: Option<i64>,
    ended_us: Option<i64>,
) -> Result<Option<i64>, String> {
    let (created, started, ended) = (at(created_us)?, at(started_us)?, at(ended_us)?);
    Ok(minutes_of(created.or(started), ended))
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn division_is_python_s() {
        assert_eq!(true_div_million(1_500_000), 1.5);
        assert_eq!(true_div_million(-1), -1e-6);
        // 2**53 + 1 microseconds: the quotient rounded once, not the dividend first
        let n = (1i64 << 53) + 1;
        assert_eq!(true_div_million(n), 9_007_199_254.740_993);
        assert_eq!(true_div_million(i64::MAX), 9_223_372_036_854.775);
    }

    #[test]
    fn minutes_round_half_to_even() {
        let m = |s: i64| last_run_minutes(Some(0), None, Some(s * SECOND_US)).unwrap();
        assert_eq!(m(150), Some(2));
        assert_eq!(m(90), Some(2));
        assert_eq!(m(30), Some(1));
        assert_eq!(m(0), None);
        assert_eq!(m(-5), None);
        assert_eq!(last_run_minutes(None, None, Some(5)).unwrap(), None);
        assert!(last_run_minutes(Some(LAST_US + 1), None, None).is_err());
        assert_eq!(
            last_run_minutes(Some(FIRST_US), None, Some(LAST_US)).unwrap(),
            Some(5_258_964_960)
        );
    }
}
