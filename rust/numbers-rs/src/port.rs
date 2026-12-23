//! The Rust port of `src/meshpipeline/engineer/numbers.py`: the numbers a message says (as written, their value, the
//! tolerance the writing implies, whether a unit follows), the ratios a before/after pair implies, and a message's
//! numbers that are in none of the allowed ones. `values` (a generator) stays in Python; its reading of a str is
//! [`scan`]'s values, which card-form-edit-rs takes for a plan line.

#![forbid(unsafe_code)]

use display_names_rs::port::lower;
use ground_plane_rs::port::{iterate, type_name};
use measured_setup_rs::port::float;
use serde_json::{Value, json};
use turn_rs::port::carry::{answer, call, unlone};
use turn_rs::port::{number, str_or_empty};
use unicode_general_category::{GeneralCategory as G, get_general_category};
use user_notes_rs::port::is_digit;

pub type R<T> = Result<T, String>;

/// `SMALL_COUNT`: small whole numbers are counts, allowed unless a unit follows.
const SMALL_COUNT: f64 = 12.0;
/// `_UNITS`: what makes a small whole number a measure (the text right after it).
const UNITS: [&str; 11] = [
    "mm", "cm", "um", "µm", "m", "%", "×", "x", "°", "degrees", "deg",
];
/// `_SCALE_WORDS`: a scale written as a word after the number.
const SCALE_WORDS: [(&str, f64); 3] = [("thousand", 1e3), ("million", 1e6), ("billion", 1e9)];

/// One number as `_scan` reads it: (as written, its value, the tolerance its writing implies, a unit follows).
pub type Said = (String, f64, f64, bool);

/// `str.isalpha` of one character: a letter (L*).
fn alpha(c: char) -> bool {
    use G::{LowercaseLetter, ModifierLetter, OtherLetter, TitlecaseLetter, UppercaseLetter};
    let cat = get_general_category(c);
    matches!(cat, UppercaseLetter | LowercaseLetter | TitlecaseLetter)
        || matches!(cat, ModifierLetter | OtherLetter)
}

/// `str.isalnum` of one character: a letter or a number (every L* and N*).
fn alnum(c: char) -> bool {
    use G::{DecimalNumber, LetterNumber, OtherNumber};
    alpha(c)
        || matches!(
            get_general_category(c),
            DecimalNumber | LetterNumber | OtherNumber
        )
}

/// `x ** y` of floats as CPython takes it: C's `pow`, the exponent hidden so it is never rewritten as a product.
fn pow(x: f64, y: f64) -> f64 {
    x.powf(std::hint::black_box(y))
}

/// `_unit_follows(s, j)`: whether a unit is written right after the number (spaces between).
fn unit_follows(s: &[char], j: usize) -> bool {
    let mut k = j;
    while k < s.len() && s[k] == ' ' {
        k += 1;
    }
    UNITS.iter().any(|u| {
        let u: Vec<char> = u.chars().collect();
        let e = k + u.len();
        s.get(k..e) == Some(&u[..])
            && (e >= s.len()
                || !(alpha(s[e]) || is_digit(s[e]))
                || matches!(u[..], ['%' | '×' | '°']))
    })
}

/// `_scan`: every number in a text.
pub fn scan(text: &str) -> R<Vec<Said>> {
    let s: Vec<char> = text.chars().collect();
    let n = s.len();
    let (mut out, mut i) = (Vec::new(), 0);
    while i < n {
        let ch = s[i];
        let starts = is_digit(ch)
            || (ch == '.' && i + 1 < n && is_digit(s[i + 1]) && !(i > 0 && alnum(s[i - 1])));
        if !starts || (i > 0 && (alpha(s[i - 1]) || s[i - 1] == '_')) {
            // a digit inside a name (F12, E7, b3, P1) is an id, not a number
            if is_digit(ch) || ch == '.' {
                while i < n && (alnum(s[i]) || s[i] == '.' || s[i] == '_') {
                    i += 1;
                }
            } else {
                i += 1;
            }
            continue;
        }
        let mut j = i;
        while j < n && (is_digit(s[j]) || s[j] == '.' || s[j] == ',') {
            j += 1;
        }
        let mut raw: String = s[i..j]
            .iter()
            .collect::<String>()
            .trim_end_matches(['.', ','])
            .into();
        i = j;
        let groups: Vec<&str> = raw.split(',').collect();
        let count = |g: &str| g.chars().count();
        let digits = |g: &str| !g.is_empty() && g.chars().all(is_digit);
        let last = groups[groups.len() - 1]
            .split('.')
            .next()
            .unwrap_or_default();
        let grouped = groups.len() > 1
            && groups[1..groups.len() - 1]
                .iter()
                .all(|g| count(g) == 3 && digits(g))
            && count(last) == 3
            && digits(groups[0])
            && count(groups[0]) <= 3;
        let body = if grouped {
            groups.concat()
        } else {
            groups[0].to_owned()
        };
        if body.matches('.').count() > 1 || body.trim_matches('.').is_empty() {
            continue;
        }
        let Some(mut value) = float(&json!(body)) else {
            continue;
        };
        let decimals = body.split_once('.').map_or(0, |(_, d)| count(d));
        let whole = body.split('.').next().unwrap_or_default();
        let zeros = if decimals == 0 && !whole.trim_matches('0').is_empty() {
            count(whole) - count(whole.trim_end_matches('0'))
        } else {
            0
        };
        let mut tol = if decimals > 0 {
            0.5 * pow(10.0, -(decimals as f64))
        } else {
            let most = pow(10.0, zeros as f64);
            if most.is_infinite() {
                // CPython raises OverflowError(errno.ERANGE, strerror(ERANGE)) from float `**`
                let text = "Numerical result out of range"; // recorded-literal: the C library's strerror(ERANGE), which CPython's float pow raises
                let error = json!({"$error": {"type": "OverflowError", "message": format!("(34, '{text}')"), "args": [34, text]}});
                return Err(error.to_string());
            }
            let floor = 0.05 * value;
            (0.5 * most).min(if 0.5 > floor { 0.5 } else { floor })
        };
        let scale_of = |c: char| match c {
            'k' | 'K' => Some(1e3),
            'M' => Some(1e6),
            _ => None,
        };
        let gap = |c: char| matches!(c, ' ' | '\u{a0}' | '\u{2009}' | '\u{202f}');
        let g = if j + 1 < n && gap(s[j]) && scale_of(s[j + 1]).is_some() {
            j + 1
        } else {
            j
        };
        let mut scale = s.get(g).and_then(|c| scale_of(*c)).map(|f| (f, g + 1));
        if g + 1 < n && alpha(s[g + 1]) {
            scale = None;
        }
        if scale.is_none() {
            let mut m = j;
            while m < n && s[m] == ' ' {
                m += 1;
            }
            for (w, f) in SCALE_WORDS {
                let e = m + w.len();
                let slice: String = s[m.min(n)..e.min(n)].iter().collect();
                if lower(&slice) == w && (e >= n || !alpha(s[e])) {
                    scale = Some((f, e));
                    break;
                }
            }
        }
        if let Some((f, e)) = scale {
            value *= f;
            // the scale says how many figures were meant, never more slack than 5% ("0.1 million" is not 67,000)
            let most = (tol * f).min(0.05 * value);
            tol = if 0.005 * value > most {
                0.005 * value
            } else {
                most
            };
            raw.extend(&s[j..e]);
        }
        out.push((raw, value, tol, unit_follows(&s, j)));
    }
    Ok(out)
}

/// A float as the bindings carry it.
fn fv(x: f64) -> Value {
    if x.is_nan() {
        json!({"$num": "NaN"})
    } else if x.is_infinite() {
        json!({"$num": if x > 0.0 { "Infinity" } else { "-Infinity" }})
    } else {
        json!(x)
    }
}

/// `abs(v)` of a number, Python's TypeError otherwise.
fn magnitude(v: &Value) -> R<f64> {
    match type_name(v) {
        "int" | "float" | "bool" => Ok(number(v)?.abs()),
        kind => Err(format!("TypeError: bad operand type for abs(): '{kind}'")),
    }
}

/// `a > 0` of a number, Python's TypeError otherwise.
fn positive(a: &Value) -> R<bool> {
    match type_name(a) {
        "int" | "float" | "bool" => Ok(number(a)? > 0.0),
        kind => Err(format!(
            "TypeError: '>' not supported between instances of '{kind}' and 'int'"
        )),
    }
}

/// `for a, b in pairs`: the ratios both ways and the change in percent of each positive pair.
fn ratios(pairs: &Value) -> R<Vec<f64>> {
    let mut out = Vec::new();
    for pair in iterate(pairs)? {
        let got = iterate(&pair).map_err(|_| {
            format!(
                "TypeError: cannot unpack non-iterable {} object",
                type_name(&pair)
            )
        })?;
        let [a, b] = <[Value; 2]>::try_from(got).map_err(|got| match got.len() {
            n if n > 2 => "ValueError: too many values to unpack (expected 2)".to_owned(),
            n => format!("ValueError: not enough values to unpack (expected 2, got {n})"),
        })?;
        let truthy = vocabulary_rs::port::truthy;
        if truthy(&a) && truthy(&b) && positive(&a)? && positive(&b)? {
            let (a, b) = (number(&a)?, number(&b)?);
            let (up, down) = (a / b, b / a);
            out.extend([
                up,
                down,
                100.0 * a / b,
                100.0 * b / a,
                100.0 * (1.0 - up).abs(),
            ]);
            out.push(100.0 * (1.0 - down).abs());
        }
    }
    Ok(out)
}

/// `unknown`: the numbers in a message that are in none of the allowed numbers.
fn unknown_in(message: &str, allowed: &Value) -> R<Vec<String>> {
    let mut pool = Vec::new();
    if !allowed.is_null() {
        for v in iterate(allowed)? {
            pool.push(magnitude(&v)?);
        }
    }
    // (np.unique: sorted, NaN last, each value once)
    pool.sort_by(f64::total_cmp);
    pool.dedup_by(|a, b| a == b || (a.is_nan() && b.is_nan()));
    let mut missing = Vec::new();
    for (raw, value, tol, unit) in scan(message)? {
        if value <= SMALL_COUNT && value.fract() == 0.0 && !unit {
            continue;
        }
        let k = pool.iter().filter(|p| **p < value).count();
        let slack = tol + 1e-9 * if value > 1.0 { value } else { 1.0 };
        let near = [k.checked_sub(1), Some(k)]
            .into_iter()
            .flatten()
            .filter_map(|x| pool.get(x));
        if near.into_iter().any(|p| (p - value).abs() <= slack) {
            continue;
        }
        missing.push(raw);
    }
    Ok(missing)
}

/// `named(obj, name)`: every number in a record piece with where it stands in it ("a > b > c").
fn named(obj: &Value, name: &str, out: &mut Vec<(String, f64)>) -> R<()> {
    if let Some(pairs) = turn_rs::port::dicts::items_of(obj) {
        for (k, v) in pairs {
            let k = turn_rs::port::py_str(&k)?;
            named(
                &v,
                &if name.is_empty() {
                    k
                } else {
                    format!("{name} > {k}")
                },
                out,
            )?;
        }
        return Ok(());
    }
    match (type_name(obj), obj) {
        ("list" | "tuple", _) => iterate(obj)?.iter().try_for_each(|v| named(v, name, out))?,
        ("int" | "float", _) => out.extend(
            Some(number(obj)?)
                .filter(|x| x.is_finite())
                .map(|x| (name.to_owned(), x)),
        ),
        (_, Value::String(s)) => {
            out.extend(scan(s)?.into_iter().map(|said| (name.to_owned(), said.1)))
        }
        _ => {}
    }
    Ok(())
}

/// `nearest`: the record's own numbers nearest one that is not in it, each with where it stands.
fn nearest_to(number: &str, record: &Value, most: i64) -> R<String> {
    let Some(want) = scan(number)?.first().map(|s| s.1).filter(|w| *w > 0.0) else {
        return Ok(String::new());
    };
    let mut all = Vec::new();
    named(record, "", &mut all)?;
    let round6 = |x: f64| format!("{x:.6}").parse::<f64>().unwrap_or(x);
    let mut rows: Vec<(f64, String)> = Vec::new();
    for (name, v) in all.into_iter().filter(|(_, v)| *v != 0.0) {
        let row = (
            round6((v.abs() / want).ln().abs()),
            format!("{} ({name})", measured_setup_rs::port::g(v.abs(), 6)),
        );
        if !rows.contains(&row) {
            rows.push(row);
        }
    }
    rows.sort_by(|a, b| {
        a.0.total_cmp(&b.0)
            .then_with(|| a.1.chars().cmp(b.1.chars()))
    });
    let n = rows.len() as i64;
    let end = usize::try_from(if most < 0 {
        (n + most).max(0)
    } else {
        most.min(n)
    })
    .unwrap_or_default();
    Ok(rows[..end]
        .iter()
        .map(|r| r.1.as_str())
        .collect::<Vec<_>>()
        .join(", "))
}

/// Port of `nearest` (`src/meshpipeline/engineer/numbers.py:138`).
pub fn nearest(number: Value, record: Value, most: Option<i64>) -> Result<Value, String> {
    let _call = call();
    answer((|| {
        let number = str_or_empty(&unlone(number)?)?;
        Ok(json!(nearest_to(
            &number,
            &unlone(record)?,
            most.unwrap_or(2)
        )?))
    })())
}

/// Port of `numbers_in` (`src/meshpipeline/engineer/numbers.py:36`).
pub fn numbers_in(text: serde_json::Value) -> Result<serde_json::Value, String> {
    let _call = call();
    answer((|| {
        let said = scan(&str_or_empty(&unlone(text)?)?)?;
        let one = |(raw, v, tol, _): Said| json!({"$tuple": [raw, fv(v), fv(tol)]});
        Ok(Value::Array(said.into_iter().map(one).collect()))
    })())
}

/// Port of `derived` (`src/meshpipeline/engineer/numbers.py:125`).
pub fn derived(pairs: serde_json::Value) -> Result<serde_json::Value, String> {
    let _call = call();
    answer((|| {
        Ok(Value::Array(
            ratios(&unlone(pairs)?)?.into_iter().map(fv).collect(),
        ))
    })())
}

/// Port of `unknown` (`src/meshpipeline/engineer/numbers.py:134`).
pub fn unknown(
    message: serde_json::Value,
    allowed: serde_json::Value,
) -> Result<serde_json::Value, String> {
    let _call = call();
    answer((|| {
        let message = str_or_empty(&unlone(message)?)?;
        Ok(json!(unknown_in(&message, &unlone(allowed)?)?))
    })())
}
