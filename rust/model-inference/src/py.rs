//! The CPython behaviour this layer's observable output depends on: `random.Random` (MT19937, so a
//! seeded jitter is the same number on both sides), `json.dumps` with its default separators, `float()`
//! and `int()` of a setting with their refusal texts, `round(x, n)`, `datetime.isoformat()` and the
//! text of a `json.JSONDecodeError`.

use serde_json::Value;

use crate::py_json;

// ---------------------------------------------------------------------------------------------
// random.Random
// ---------------------------------------------------------------------------------------------

/// CPython's `random.Random`: the Mersenne Twister with `random.seed(int)`'s key schedule and
/// `random()`'s 53-bit draw. `uniform(a, b)` is `a + (b - a) * random()`.
pub struct PyRandom {
    mt: [u32; 624],
    index: usize,
}

impl PyRandom {
    /// `random.Random(seed)` for a non-negative int seed.
    pub fn seeded(seed: u64) -> Self {
        let mut key: Vec<u32> = Vec::new();
        let mut n = seed;
        while n > 0 {
            key.push((n & 0xffff_ffff) as u32);
            n >>= 32;
        }
        if key.is_empty() {
            key.push(0);
        }
        let mut r = PyRandom {
            mt: [0; 624],
            index: 624,
        };
        r.init_by_array(&key);
        r
    }

    /// An unpredictable generator (CPython seeds from `os.urandom`; this uses the clock and the pid,
    /// which is as good for jitter, the only use here).
    pub fn from_entropy() -> Self {
        let nanos = std::time::SystemTime::now()
            .duration_since(std::time::UNIX_EPOCH)
            .map(|d| d.as_nanos() as u64)
            .unwrap_or(0);
        Self::seeded(nanos ^ (u64::from(std::process::id()) << 32))
    }

    fn init_genrand(&mut self, s: u32) {
        self.mt[0] = s;
        for i in 1..624 {
            let prev = self.mt[i - 1];
            self.mt[i] = 1_812_433_253u32
                .wrapping_mul(prev ^ (prev >> 30))
                .wrapping_add(i as u32);
        }
        self.index = 624;
    }

    fn init_by_array(&mut self, key: &[u32]) {
        self.init_genrand(19_650_218);
        let n = 624usize;
        let (mut i, mut j) = (1usize, 0usize);
        let mut k = n.max(key.len());
        while k > 0 {
            let prev = self.mt[i - 1];
            self.mt[i] = (self.mt[i] ^ (prev ^ (prev >> 30)).wrapping_mul(1_664_525))
                .wrapping_add(key[j])
                .wrapping_add(j as u32);
            i += 1;
            j += 1;
            if i >= n {
                self.mt[0] = self.mt[n - 1];
                i = 1;
            }
            if j >= key.len() {
                j = 0;
            }
            k -= 1;
        }
        k = n - 1;
        while k > 0 {
            let prev = self.mt[i - 1];
            self.mt[i] = (self.mt[i] ^ (prev ^ (prev >> 30)).wrapping_mul(1_566_083_941))
                .wrapping_sub(i as u32);
            i += 1;
            if i >= n {
                self.mt[0] = self.mt[n - 1];
                i = 1;
            }
            k -= 1;
        }
        self.mt[0] = 0x8000_0000;
        self.index = 624;
    }

    fn genrand(&mut self) -> u32 {
        const UPPER: u32 = 0x8000_0000;
        const LOWER: u32 = 0x7fff_ffff;
        const MATRIX_A: u32 = 0x9908_b0df;
        if self.index >= 624 {
            for kk in 0..624 {
                let y = (self.mt[kk] & UPPER) | (self.mt[(kk + 1) % 624] & LOWER);
                let mag = if y & 1 == 1 { MATRIX_A } else { 0 };
                self.mt[kk] = self.mt[(kk + 397) % 624] ^ (y >> 1) ^ mag;
            }
            self.index = 0;
        }
        let mut y = self.mt[self.index];
        self.index += 1;
        y ^= y >> 11;
        y ^= (y << 7) & 0x9d2c_5680;
        y ^= (y << 15) & 0xefc6_0000;
        y ^= y >> 18;
        y
    }

    /// `random.random()`.
    pub fn random(&mut self) -> f64 {
        let a = f64::from(self.genrand() >> 5);
        let b = f64::from(self.genrand() >> 6);
        (a * 67_108_864.0 + b) * (1.0 / 9_007_199_254_740_992.0)
    }

    /// `random.uniform(a, b)`.
    pub fn uniform(&mut self, a: f64, b: f64) -> f64 {
        a + (b - a) * self.random()
    }
}

// ---------------------------------------------------------------------------------------------
// json.dumps
// ---------------------------------------------------------------------------------------------

/// `json.dumps(v)` (separators `", "` and `": "`), with `ensure_ascii` as given; floats as `repr`.
pub fn json_dumps(v: &Value, ensure_ascii: bool) -> String {
    let mut out = String::new();
    write_json(&mut out, v, ensure_ascii);
    out
}

fn write_json(out: &mut String, v: &Value, ascii: bool) {
    match v {
        Value::Null => out.push_str("null"),
        Value::Bool(b) => out.push_str(if *b { "true" } else { "false" }),
        Value::Number(n) => match (n.as_i64(), n.as_u64()) {
            (Some(i), _) => out.push_str(&i.to_string()),
            (None, Some(u)) => out.push_str(&u.to_string()),
            _ => {
                let f = n.as_f64().unwrap_or(f64::NAN);
                out.push_str(&if f.is_nan() {
                    "NaN".to_owned()
                } else if f.is_infinite() {
                    if f > 0.0 { "Infinity" } else { "-Infinity" }.to_owned()
                } else {
                    py_compat::repr_float(f)
                });
            }
        },
        Value::String(s) => write_json_str(out, s, ascii),
        Value::Array(a) => {
            out.push('[');
            for (i, x) in a.iter().enumerate() {
                if i > 0 {
                    out.push_str(", ");
                }
                write_json(out, x, ascii);
            }
            out.push(']');
        }
        Value::Object(m) => {
            out.push('{');
            for (i, (k, x)) in m.iter().enumerate() {
                if i > 0 {
                    out.push_str(", ");
                }
                write_json_str(out, k, ascii);
                out.push_str(": ");
                write_json(out, x, ascii);
            }
            out.push('}');
        }
    }
}

/// `json.dumps(v, sort_keys=True, separators=(",", ":"))` (`ensure_ascii` on): every object's keys in
/// code point order, no spaces; floats as `repr`.
pub fn json_dumps_sorted_compact(v: &Value) -> String {
    let mut out = String::new();
    write_sorted_compact(&mut out, v);
    out
}

fn write_sorted_compact(out: &mut String, v: &Value) {
    match v {
        Value::Array(a) => {
            out.push('[');
            for (i, x) in a.iter().enumerate() {
                if i > 0 {
                    out.push(',');
                }
                write_sorted_compact(out, x);
            }
            out.push(']');
        }
        Value::Object(m) => {
            let mut items: Vec<(&String, &Value)> = m.iter().collect();
            items.sort_by(|a, b| a.0.cmp(b.0));
            out.push('{');
            for (i, (k, x)) in items.into_iter().enumerate() {
                if i > 0 {
                    out.push(',');
                }
                write_json_str(out, k, true);
                out.push(':');
                write_sorted_compact(out, x);
            }
            out.push('}');
        }
        scalar => write_json(out, scalar, true),
    }
}

fn write_json_str(out: &mut String, s: &str, ascii: bool) {
    out.push('"');
    for c in s.chars() {
        match c {
            '"' => out.push_str("\\\""),
            '\\' => out.push_str("\\\\"),
            '\n' => out.push_str("\\n"),
            '\r' => out.push_str("\\r"),
            '\t' => out.push_str("\\t"),
            '\u{8}' => out.push_str("\\b"),
            '\u{c}' => out.push_str("\\f"),
            c if (c as u32) < 0x20 => out.push_str(&format!("\\u{:04x}", c as u32)),
            c if ascii && (c as u32) > 0x7e => {
                let mut buf = [0u16; 2];
                for unit in c.encode_utf16(&mut buf) {
                    out.push_str(&format!("\\u{unit:04x}"));
                }
            }
            c => out.push(c),
        }
    }
    out.push('"');
}

// ---------------------------------------------------------------------------------------------
// float() / int() of a setting
// ---------------------------------------------------------------------------------------------

/// `float(s)`; `Err` is the `ValueError` text.
pub fn float(s: &str) -> Result<f64, String> {
    py_compat::parse_float(s).ok_or_else(|| {
        format!(
            "could not convert string to float: {}",
            py_compat::repr_str(s)
        )
    })
}

/// `int(s)` (base 10); `Err` is the `ValueError` text.
pub fn int(s: &str) -> Result<i64, String> {
    let refuse = || {
        format!(
            "invalid literal for int() with base 10: {}",
            py_compat::repr_str(s)
        )
    };
    let t = py_compat::strip(s);
    let (neg, digits) = match t.as_bytes().first() {
        Some(b'-') => (true, &t[1..]),
        Some(b'+') => (false, &t[1..]),
        _ => (false, t),
    };
    let b = digits.as_bytes();
    if b.is_empty() || b[0] == b'_' || b[b.len() - 1] == b'_' {
        return Err(refuse());
    }
    for (i, &c) in b.iter().enumerate() {
        let ok = c.is_ascii_digit() || (c == b'_' && b[i - 1] != b'_');
        if !ok {
            return Err(refuse());
        }
    }
    let clean: String = digits.chars().filter(|c| *c != '_').collect();
    let v: i64 = clean.parse().map_err(|_| refuse())?;
    Ok(if neg { -v } else { v })
}

/// `str(x)` for a float.
pub fn str_float(x: f64) -> String {
    py_compat::repr_float(x)
}

/// `round(x, n)` for a float: the correctly rounded decimal, read back.
pub fn round(x: f64, n: usize) -> f64 {
    if !x.is_finite() {
        return x;
    }
    format!("{x:.n$}").parse().unwrap_or(x)
}

/// `datetime.now(UTC).isoformat()`.
pub fn now_isoformat() -> String {
    let now = chrono::Utc::now();
    let micros = now.timestamp_subsec_micros();
    if micros == 0 {
        now.format("%Y-%m-%dT%H:%M:%S+00:00").to_string()
    } else {
        format!("{}.{micros:06}+00:00", now.format("%Y-%m-%dT%H:%M:%S"))
    }
}

// ---------------------------------------------------------------------------------------------
// json.loads
// ---------------------------------------------------------------------------------------------

/// `json.loads(bytes)`: the value, or the `JSONDecodeError` text CPython gives.
pub fn json_loads(body: &[u8]) -> Result<Value, String> {
    if let Ok(v) = serde_json::from_slice::<Value>(body) {
        return Ok(v);
    }
    match py_json::loads(body) {
        py_json::Loaded::Invalid { msg, pos } => {
            let text = String::from_utf8_lossy(body);
            let before: String = text.chars().take(pos).collect();
            let lineno = before.matches('\n').count() + 1;
            let colno = match before.rfind('\n') {
                Some(nl) => pos - before[..nl].chars().count(),
                None => pos + 1,
            };
            Err(format!("{msg}: line {lineno} column {colno} (char {pos})"))
        }
        // a document Python reads and serde_json does not (a number past 64 bits): its nearest JSON
        py_json::Loaded::Value(v) => Ok(from_py(v)),
        // NaN/Infinity, another encoding: not modelled
        py_json::Loaded::Python => Err("Expecting value: line 1 column 1 (char 0)".to_owned()),
    }
}

fn from_py(v: py_json::Py) -> Value {
    use py_json::Py;
    match v {
        Py::None => Value::Null,
        Py::Bool(b) => Value::Bool(b),
        Py::Int(d) => d
            .parse::<i64>()
            .map(Value::from)
            .or_else(|_| d.parse::<u64>().map(Value::from))
            .unwrap_or_else(|_| {
                d.parse::<f64>()
                    .ok()
                    .and_then(serde_json::Number::from_f64)
                    .map_or(Value::Null, Value::Number)
            }),
        Py::Float(f) => serde_json::Number::from_f64(f).map_or(Value::Null, Value::Number),
        Py::Str(s) => Value::String(s),
        Py::List(a) => Value::Array(a.into_iter().map(from_py).collect()),
        Py::Dict(items) => Value::Object(items.into_iter().map(|(k, x)| (k, from_py(x))).collect()),
    }
}

#[cfg(test)]
mod tests {
    use super::*;
    use serde_json::json;

    #[test]
    fn random_matches_cpython() {
        // python3 -c "import random; r=random.Random(1234); print([r.random() for _ in range(3)])"
        let mut r = PyRandom::seeded(1234);
        assert_eq!(r.random(), 0.9664535356921388);
        assert_eq!(r.random(), 0.4407325991753527);
        assert_eq!(r.random(), 0.007491470058587191);
        // random.Random(0).random()
        assert_eq!(PyRandom::seeded(0).random(), 0.8444218515250481);
        // a seed past 32 bits: random.Random(2**40 + 7).random()
        assert_eq!(PyRandom::seeded((1 << 40) + 7).random(), 0.6137037779936511);
    }

    #[test]
    fn dumps_like_python() {
        let v = json!({"a": 1, "b": [1.0, 2.5, 1e16], "c": "é\n\"", "d": null, "e": true});
        assert_eq!(
            json_dumps(&v, true),
            r#"{"a": 1, "b": [1.0, 2.5, 1e+16], "c": "\u00e9\n\"", "d": null, "e": true}"#
        );
        assert_eq!(json_dumps(&json!({"c": "é😀"}), false), "{\"c\": \"é😀\"}");
        assert_eq!(json_dumps(&json!("😀"), true), r#""\ud83d\ude00""#);
    }

    #[test]
    fn numbers_like_python() {
        assert_eq!(int(" 4 "), Ok(4));
        assert_eq!(int("1_000"), Ok(1000));
        assert_eq!(
            int("2.5"),
            Err("invalid literal for int() with base 10: '2.5'".to_owned())
        );
        assert_eq!(int("-3"), Ok(-3));
        assert!(int("1__0").is_err());
        assert_eq!(
            float("soon"),
            Err("could not convert string to float: 'soon'".to_owned())
        );
        assert_eq!(float("1e400"), Ok(f64::INFINITY));
        assert_eq!(round(0.0350000000001, 6), 0.035);
    }

    #[test]
    fn decode_errors_like_python() {
        assert_eq!(
            json_loads(b"{not json"),
            Err(
                "Expecting property name enclosed in double quotes: line 1 column 2 (char 1)"
                    .into()
            )
        );
        assert_eq!(
            json_loads(b""),
            Err("Expecting value: line 1 column 1 (char 0)".into())
        );
        assert_eq!(
            json_loads(b"{}\n x"),
            Err("Extra data: line 2 column 2 (char 4)".into())
        );
    }
}
