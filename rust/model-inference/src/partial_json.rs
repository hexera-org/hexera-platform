//! `jiter.from_json(buf, partial_mode=True)`, as the anthropic SDK reads a tool's streamed input: a
//! complete document as it is; a cut-off one with its unfinished tail dropped (an unfinished string,
//! number or literal leaves its key out; an unfinished object or array keeps what it has); text after a
//! complete value ignored; and jiter's refusals with their wording and position (line, and column in
//! bytes, as jiter counts them).

use serde_json::{Map, Number, Value};

enum Got {
    Done(Value, usize),
    /// Cut off: what can be kept of the value (None when nothing can).
    Cut(Option<Value>),
}

struct P<'a> {
    b: &'a [u8],
}

type R = Result<Got, (String, isize)>;

fn err(msg: &str, p: usize) -> (String, isize) {
    (msg.to_owned(), p as isize)
}

impl P<'_> {
    fn ws(&self, mut i: usize) -> usize {
        while i < self.b.len() && matches!(self.b[i], b' ' | b'\t' | b'\n' | b'\r') {
            i += 1;
        }
        i
    }

    fn value(&self, i: usize) -> R {
        let Some(&c) = self.b.get(i) else {
            return Ok(Got::Cut(None));
        };
        match c {
            b'{' => self.object(i + 1),
            b'[' => self.array(i + 1),
            b'"' => match self.string(i + 1)? {
                Some((s, j)) => Ok(Got::Done(Value::String(s), j)),
                None => Ok(Got::Cut(None)),
            },
            b't' => self.ident(i, b"true", Value::Bool(true)),
            b'f' => self.ident(i, b"false", Value::Bool(false)),
            b'n' => self.ident(i, b"null", Value::Null),
            b'-' | b'0'..=b'9' => self.number(i),
            _ => Err(err("expected value", i)),
        }
    }

    fn ident(&self, i: usize, word: &[u8], v: Value) -> R {
        for (k, &w) in word.iter().enumerate() {
            match self.b.get(i + k) {
                None => return Ok(Got::Cut(None)),
                Some(&c) if c == w => {}
                Some(_) => return Err(err("expected ident", i + k)),
            }
        }
        Ok(Got::Done(v, i + word.len()))
    }

    fn number(&self, start: usize) -> R {
        let b = self.b;
        let mut i = start;
        if b[i] == b'-' {
            i += 1;
        }
        let digit = |j: usize| b.get(j).is_some_and(u8::is_ascii_digit);
        match b.get(i) {
            None => return Ok(Got::Cut(None)),
            Some(b'0') => {
                i += 1;
                if digit(i) {
                    return Err(err("invalid number", i));
                }
            }
            Some(c) if c.is_ascii_digit() => {
                while digit(i) {
                    i += 1;
                }
            }
            Some(_) => return Err(err("invalid number", i)),
        }
        let mut float = false;
        if b.get(i) == Some(&b'.') {
            float = true;
            i += 1;
            match b.get(i) {
                None => return Ok(Got::Cut(None)),
                Some(c) if c.is_ascii_digit() => {}
                Some(_) => return Err(err("invalid number", i)),
            }
            while digit(i) {
                i += 1;
            }
        }
        if matches!(b.get(i), Some(b'e' | b'E')) {
            float = true;
            i += 1;
            if matches!(b.get(i), Some(b'+' | b'-')) {
                i += 1;
            }
            match b.get(i) {
                None => return Ok(Got::Cut(None)),
                Some(c) if c.is_ascii_digit() => {}
                Some(_) => return Err(err("invalid number", i)),
            }
            while digit(i) {
                i += 1;
            }
        }
        let text = std::str::from_utf8(&b[start..i]).unwrap_or("0");
        let v = if float {
            text.parse::<f64>()
                .ok()
                .and_then(Number::from_f64)
                .map_or(Value::Null, Value::Number)
        } else if let Ok(n) = text.parse::<i64>() {
            Value::Number(n.into())
        } else if let Ok(n) = text.parse::<u64>() {
            Value::Number(n.into())
        } else {
            // past 64 bits jiter keeps a Python int; this model holds the nearest float
            text.parse::<f64>()
                .ok()
                .and_then(Number::from_f64)
                .map_or(Value::Null, Value::Number)
        };
        Ok(Got::Done(v, i))
    }

    /// The string after its opening quote: (text, index after the closing quote), or None when cut.
    fn string(&self, mut i: usize) -> Result<Option<(String, usize)>, (String, isize)> {
        let b = self.b;
        let mut out: Vec<u8> = Vec::new();
        loop {
            let Some(&c) = b.get(i) else {
                return Ok(None);
            };
            match c {
                b'"' => return Ok(Some((String::from_utf8_lossy(&out).into_owned(), i + 1))),
                b'\\' => {
                    let Some(&e) = b.get(i + 1) else {
                        return Ok(None);
                    };
                    let simple = match e {
                        b'"' => Some(b'"'),
                        b'\\' => Some(b'\\'),
                        b'/' => Some(b'/'),
                        b'b' => Some(8),
                        b'f' => Some(12),
                        b'n' => Some(b'\n'),
                        b'r' => Some(b'\r'),
                        b't' => Some(b'\t'),
                        b'u' => None,
                        _ => return Err(err("invalid escape", i + 1)),
                    };
                    if let Some(s) = simple {
                        out.push(s);
                        i += 2;
                        continue;
                    }
                    let Some(hi) = self.hex4(i + 2)? else {
                        return Ok(None);
                    };
                    let mut cp = u32::from(hi);
                    let mut next = i + 6;
                    if (0xd800..0xdc00).contains(&cp) && b.get(next) == Some(&b'\\') {
                        if b.get(next + 1) == Some(&b'u') {
                            let Some(lo) = self.hex4(next + 2)? else {
                                return Ok(None);
                            };
                            let lo = u32::from(lo);
                            if (0xdc00..0xe000).contains(&lo) {
                                cp = 0x10000 + ((cp - 0xd800) << 10) + (lo - 0xdc00);
                                next += 6;
                            }
                        } else if b.get(next + 1).is_none() {
                            return Ok(None);
                        }
                    }
                    let ch = char::from_u32(cp).unwrap_or('\u{fffd}');
                    let mut tmp = [0u8; 4];
                    out.extend_from_slice(ch.encode_utf8(&mut tmp).as_bytes());
                    i = next;
                }
                0..=0x1f => {
                    return Err(err(
                        "control character (\\u0000-\\u001F) found while parsing a string",
                        i,
                    ));
                }
                _ => {
                    out.push(c);
                    i += 1;
                }
            }
        }
    }

    fn hex4(&self, i: usize) -> Result<Option<u16>, (String, isize)> {
        let mut v: u16 = 0;
        for k in 0..4 {
            let Some(&c) = self.b.get(i + k) else {
                return Ok(None);
            };
            let d = (c as char)
                .to_digit(16)
                .ok_or_else(|| err("invalid escape", i + k))?;
            v = v * 16 + d as u16;
        }
        Ok(Some(v))
    }

    fn object(&self, i: usize) -> R {
        let mut m = Map::new();
        let mut i = self.ws(i);
        match self.b.get(i) {
            None => return Ok(Got::Cut(Some(Value::Object(m)))),
            Some(b'}') => return Ok(Got::Done(Value::Object(m), i + 1)),
            Some(b'"') => {}
            Some(_) => return Err(err("key must be a string", i)),
        }
        loop {
            // at a key's opening quote
            let Some((key, j)) = self.string(i + 1)? else {
                return Ok(Got::Cut(Some(Value::Object(m))));
            };
            i = self.ws(j);
            match self.b.get(i) {
                None => return Ok(Got::Cut(Some(Value::Object(m)))),
                Some(b':') => {}
                Some(_) => return Err(err("expected `:`", i)),
            }
            i = self.ws(i + 1);
            match self.value(i)? {
                Got::Done(v, j) => {
                    m.insert(key, v);
                    i = self.ws(j);
                }
                Got::Cut(Some(v)) => {
                    m.insert(key, v);
                    return Ok(Got::Cut(Some(Value::Object(m))));
                }
                Got::Cut(None) => return Ok(Got::Cut(Some(Value::Object(m)))),
            }
            match self.b.get(i) {
                None => return Ok(Got::Cut(Some(Value::Object(m)))),
                Some(b'}') => return Ok(Got::Done(Value::Object(m), i + 1)),
                Some(b',') => {
                    i = self.ws(i + 1);
                    match self.b.get(i) {
                        None => return Ok(Got::Cut(Some(Value::Object(m)))),
                        Some(b'}') => return Err(err("trailing comma", i)),
                        Some(b'"') => {}
                        Some(_) => return Err(err("key must be a string", i)),
                    }
                }
                // anything else ends the document where it stands
                Some(_) => return Ok(Got::Cut(Some(Value::Object(m)))),
            }
        }
    }

    fn array(&self, i: usize) -> R {
        let mut a = Vec::new();
        let mut i = self.ws(i);
        match self.b.get(i) {
            None => return Ok(Got::Cut(Some(Value::Array(a)))),
            Some(b']') => return Ok(Got::Done(Value::Array(a), i + 1)),
            Some(_) => {}
        }
        loop {
            match self.value(i)? {
                Got::Done(v, j) => {
                    a.push(v);
                    i = self.ws(j);
                }
                Got::Cut(Some(v)) => {
                    a.push(v);
                    return Ok(Got::Cut(Some(Value::Array(a))));
                }
                Got::Cut(None) => return Ok(Got::Cut(Some(Value::Array(a)))),
            }
            match self.b.get(i) {
                None => return Ok(Got::Cut(Some(Value::Array(a)))),
                Some(b']') => return Ok(Got::Done(Value::Array(a), i + 1)),
                Some(b',') => {
                    i = self.ws(i + 1);
                    match self.b.get(i) {
                        None => return Ok(Got::Cut(Some(Value::Array(a)))),
                        Some(b']') => return Err(err("trailing comma", i)),
                        Some(_) => {}
                    }
                }
                Some(_) => return Ok(Got::Cut(Some(Value::Array(a)))),
            }
        }
    }
}

fn position(b: &[u8], p: isize) -> (usize, isize) {
    let upto = if p < 0 {
        &b[..0]
    } else {
        &b[..=(p as usize).min(b.len().saturating_sub(1))]
    };
    let line = 1 + upto.iter().filter(|&&c| c == b'\n').count();
    let last_nl = upto
        .iter()
        .rposition(|&c| c == b'\n')
        .map_or(-1, |x| x as isize);
    (line, p - last_nl)
}

/// `from_json(buf, partial_mode=True)`; `Err` is jiter's `ValueError` text.
pub fn from_json_partial(b: &[u8]) -> Result<Value, String> {
    let p = P { b };
    let i = p.ws(0);
    let at_eof = |what: &str| {
        let (line, col) = position(b, b.len() as isize - 1);
        format!("EOF while parsing {what} at line {line} column {col}")
    };
    match p.value(i) {
        Ok(Got::Done(v, _)) | Ok(Got::Cut(Some(v))) => Ok(v),
        Ok(Got::Cut(None)) => Err(if b.get(i) == Some(&b'"') {
            at_eof("a string")
        } else {
            at_eof("a value")
        }),
        Err((msg, pos)) => {
            let (line, col) = position(b, pos);
            Err(format!("{msg} at line {line} column {col}"))
        }
    }
}

#[cfg(test)]
mod tests {
    use super::*;
    use serde_json::json;

    fn ok(s: &str) -> Value {
        from_json_partial(s.as_bytes()).unwrap()
    }

    fn bad(s: &str) -> String {
        from_json_partial(s.as_bytes()).unwrap_err()
    }

    // every expectation below is what jiter 0.16 answers (rust/tools/check_models.sh notes)
    #[test]
    fn cut_documents_keep_what_is_finished() {
        assert_eq!(ok(r#"{"a": 1"#), json!({"a": 1}));
        assert_eq!(ok(r#"{"a": "abc"#), json!({}));
        assert_eq!(ok(r#"{"a": [1, 2"#), json!({"a": [1, 2]}));
        assert_eq!(ok(r#"{"a": 12.5"#), json!({"a": 12.5}));
        assert_eq!(ok(r#"{"a": tr"#), json!({}));
        assert_eq!(ok(r#"{"a""#), json!({}));
        assert_eq!(ok(r#"{"a":"#), json!({}));
        assert_eq!(ok("[1,"), json!([1]));
        assert_eq!(ok(r#"{"a": 1} x"#), json!({"a": 1}));
        assert_eq!(ok(r#"{"a": -"#), json!({}));
        assert_eq!(ok(r#"{"a": 1e"#), json!({}));
        assert_eq!(ok(r#"{"b":{"c":"d"#), json!({"b": {}}));
        assert_eq!(ok(r#"{"a": 1 "b": 2}"#), json!({"a": 1}));
        assert_eq!(ok("[1 2]"), json!([1]));
        assert_eq!(ok(r#"{"a": [1, 2], "b": tr"#), json!({"a": [1, 2]}));
        assert_eq!(ok(r#"["a" , "#), json!(["a"]));
        assert_eq!(ok("12"), json!(12));
        assert_eq!(ok(r#"{"a": "x\u00e9\ud83d\ude00"}"#), json!({"a": "xé😀"}));
    }

    #[test]
    fn refusals_word_for_word() {
        assert_eq!(bad(r#"{"a": x}"#), "expected value at line 1 column 7");
        assert_eq!(bad(r#"{"a" 1}"#), "expected `:` at line 1 column 6");
        assert_eq!(bad("{1: 2}"), "key must be a string at line 1 column 2");
        assert_eq!(bad(r#"{"a": 1,}"#), "trailing comma at line 1 column 9");
        assert_eq!(bad("[1,]"), "trailing comma at line 1 column 4");
        assert_eq!(bad(r#"{"a": 01}"#), "invalid number at line 1 column 8");
        assert_eq!(bad(r#"{"a": nul}"#), "expected ident at line 1 column 10");
        assert_eq!(bad("{\"a\":\n x}"), "expected value at line 2 column 2");
        assert_eq!(bad(r#"{"a": "\q"}"#), "invalid escape at line 1 column 9");
        assert_eq!(bad(r#"{"a": 1.}"#), "invalid number at line 1 column 9");
        assert_eq!(bad(r#"{"a": [1, }"#), "expected value at line 1 column 11");
        assert_eq!(
            bad("\"abc"),
            "EOF while parsing a string at line 1 column 4"
        );
        assert_eq!(bad("tr"), "EOF while parsing a value at line 1 column 2");
        assert_eq!(bad("-"), "EOF while parsing a value at line 1 column 1");
        assert_eq!(bad("  "), "EOF while parsing a value at line 1 column 2");
        assert_eq!(
            bad(r#"{"a": 1, x"#),
            "key must be a string at line 1 column 10"
        );
        assert_eq!(
            bad("{\"a\": \"line\nbreak\"}"),
            "control character (\\u0000-\\u001F) found while parsing a string at line 2 column 0"
        );
        assert_eq!(bad("{\"é\": x}"), "expected value at line 1 column 8");
        assert_eq!(
            bad(r#"{"a": {"b": 1}, "c" 2}"#),
            "expected `:` at line 1 column 21"
        );
    }
}
