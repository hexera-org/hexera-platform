//! The Rust port of `src/meshpipeline/contracts/b64_buffers.py`: a buffer sent as base64 text, read as numbers.
//! `base64.b64decode` as CPython 3.12's `binascii.a2b_base64` decodes without validation (characters outside the
//! alphabet skipped, the data ended by a complete padding, its two errors), and `np.frombuffer` of little-endian
//! values with `.reshape(-1, width)` (numpy 1.26's two errors). Other ports read buffers through `decoded`, `rows`
//! and `float_value`.

#![forbid(unsafe_code)]

use serde_json::{Value, json};
use turn_rs::port::dicts::{marker, py_type};

type R<T> = Result<T, String>;

/// A float as the bindings carry it (NaN, the infinities and -0.0 as markers).
pub fn float_value(x: f64) -> Value {
    if x.is_nan() {
        json!({"$num": "NaN"})
    } else if x.is_infinite() {
        json!({"$num": if x > 0.0 { "Infinity" } else { "-Infinity" }})
    } else if x == 0.0 && x.is_sign_negative() {
        json!({"$num": "-0"})
    } else {
        json!(x)
    }
}

/// The value of one base64 character, or None outside the alphabet.
fn sextet(c: u8) -> Option<u32> {
    let mut alphabet = (b'A'..=b'Z')
        .chain(b'a'..=b'z')
        .chain(b'0'..=b'9')
        .chain(*b"+/");
    alphabet.position(|a| a == c).map(|at| at as u32)
}

/// `base64.b64decode(data)`: an ASCII str or bytes, decoded as `a2b_base64(strict_mode=False)` does.
pub fn decoded(data: &Value) -> R<Vec<u8>> {
    let text: Vec<u8> = match (marker(data), data) {
        (None, Value::String(s)) if s.is_ascii() => s.as_bytes().to_vec(),
        (None, Value::String(_)) | (Some(("$utf16" | "$codepoints", _)), _) => {
            return Err("ValueError: string argument should contain only ASCII characters".into());
        }
        (Some(("$bytes", Value::Array(b))), _) => b
            .iter()
            .map(|x| x.as_u64().unwrap_or_default() as u8)
            .collect(),
        _ => {
            let kind = py_type(data);
            return Err(format!(
                "TypeError: argument should be a bytes-like object or ASCII string, not '{kind}'"
            ));
        }
    };
    let (mut out, mut quad, mut left, mut pads) = (Vec::new(), 0, 0u32, 0);
    for &c in &text {
        if c == b'=' {
            if quad >= 2 {
                pads += 1;
                if quad + pads >= 4 {
                    return Ok(out);
                }
            }
            continue;
        }
        let Some(x) = sextet(c) else { continue };
        pads = 0;
        let (byte, keep) = match quad {
            0 => (None, x),
            1 => (Some((left << 2) | (x >> 4)), x & 0x0f),
            2 => (Some((left << 4) | (x >> 2)), x & 0x03),
            _ => (Some((left << 6) | x), 0),
        };
        out.extend(byte.map(|b| b as u8));
        (quad, left) = ((quad + 1) % 4, keep);
    }
    match quad {
        0 => Ok(out),
        1 => Err(format!(
            "binascii.Error: Invalid base64-encoded string: number of data characters ({}) cannot be 1 more than a \
             multiple of 4",
            out.len() / 3 * 4 + 1
        )),
        _ => Err("binascii.Error: Incorrect padding".into()),
    }
}

/// `np.frombuffer(b64decode(v), dtype)` (`size` bytes a value, read by `read`), `.reshape(-1, width)` for a width
/// over 1: the values in rows (a width of 1 or less: one row each).
pub fn rows<T: Clone>(v: &Value, size: usize, width: i64, read: fn(&[u8]) -> T) -> R<Vec<Vec<T>>> {
    let raw = decoded(v)?;
    if !raw.len().is_multiple_of(size) {
        return Err("ValueError: buffer size must be a multiple of element size".into());
    }
    let all: Vec<T> = raw.chunks(size).map(read).collect();
    let across = usize::try_from(width).unwrap_or(1).max(1);
    if !all.len().is_multiple_of(across) {
        let n = all.len();
        return Err(format!(
            "ValueError: cannot reshape array of size {n} into shape ({width})"
        ));
    }
    Ok(all.chunks(across).map(<[T]>::to_vec).collect())
}

/// `.tolist()`: the rows as lists, or the values alone for a width of 1 or less.
fn listed<T>(rows: Vec<Vec<T>>, width: i64, one: impl Fn(T) -> Value) -> Value {
    let row = |r: Vec<T>| Value::Array(r.into_iter().map(&one).collect());
    if width > 1 {
        return Value::Array(rows.into_iter().map(row).collect());
    }
    row(rows.into_iter().flatten().collect())
}

/// Port of `b64decode`.
pub fn b64decode(data: Value) -> Result<Value, String> {
    Ok(json!({"$bytes": decoded(&data)?}))
}

/// Port of `floats32`: the buffer's 32-bit floats, widened to Python floats.
pub fn floats32(data: Value, width: i64) -> Result<Value, String> {
    let got = rows(&data, 4, width, |b| {
        f32::from_le_bytes([b[0], b[1], b[2], b[3]])
    })?;
    Ok(listed(got, width, |x| float_value(f64::from(x))))
}

/// Port of `uint32s`: the buffer's unsigned 32-bit ints.
pub fn uint32s(data: Value, width: i64) -> Result<Value, String> {
    let got = rows(&data, 4, width, |b| {
        u32::from_le_bytes([b[0], b[1], b[2], b[3]])
    })?;
    Ok(listed(got, width, |x| json!(x)))
}

/// Port of `uint16s`: the buffer's unsigned 16-bit ints.
pub fn uint16s(data: Value, width: i64) -> Result<Value, String> {
    let got = rows(&data, 2, width, |b| u16::from_le_bytes([b[0], b[1]]))?;
    Ok(listed(got, width, |x| json!(x)))
}
