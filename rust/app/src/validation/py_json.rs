//! `json.loads` of a request body as Starlette's `Request.json()` runs it on CPython 3.12: the
//! bytes' encoding as `json.detect_encoding` picks it, then the C scanner (`_json.c`) with its
//! refusals word for word and their character positions. FastAPI turns a `JSONDecodeError` into
//! the `json_invalid` item; anything else `json.loads` raises becomes a 400, and that is left to
//! Python, as is every document whose value this model does not hold exactly.

/// A decoded document as Python holds it: `int` keeps its digits, `dict` its first-seen key
/// order with the last value of a repeated key.
#[derive(Clone, Debug, PartialEq)]
pub enum Py {
    None,
    Bool(bool),
    /// Decimal digits, `-` only before a non-zero value (`int("-0")` is `0`).
    Int(String),
    Float(f64),
    Str(String),
    /// A `str` holding half of a surrogate pair, as UTF-16 units (`held` only).
    Wide(Vec<u16>),
    List(Vec<Py>),
    Dict(Vec<(String, Py)>),
}

pub enum Loaded {
    Value(Py),
    /// `JSONDecodeError(msg, doc, pos)`: `pos` counts characters.
    Invalid {
        msg: &'static str,
        pos: usize,
    },
    /// Not decoded here: another encoding, a lone surrogate, `NaN`/`Infinity` or a float out of
    /// range (Python holds them; its error renderer refuses them), an `int` past Python's digit
    /// limit (a `ValueError`, not a decode error), or nesting deep enough to near the C stack guard.
    Python,
}

/// Deeper than this, Python's own recursion guard could answer instead of the scanner.
const MAX_DEPTH: usize = 200;
/// `int()` refuses more digits than `sys.get_int_max_str_digits()` (4300); stay well below.
const MAX_INT_DIGITS: usize = 4000;

pub fn loads(body: &[u8]) -> Loaded {
    read(body, false)
}

/// `json.loads(body)` with the values `loads` leaves to Python kept too: `NaN`, the infinities, half of a surrogate
/// pair. None where it raises, for a key holding such a half, and for a document nested past `MAX_DEPTH`.
pub fn held(body: &[u8]) -> Option<Py> {
    match read(body, true) {
        Loaded::Value(v) => Some(v),
        _ => None,
    }
}

fn read(body: &[u8], hold: bool) -> Loaded {
    // `json.detect_encoding`: only the plain UTF-8 reading is modelled
    let bom = body.starts_with(&[0xef, 0xbb, 0xbf])
        || body.starts_with(&[0xff, 0xfe])
        || body.starts_with(&[0xfe, 0xff]);
    let wide = (body.len() >= 4 || body.len() == 2) && (body[0] == 0 || body[1] == 0);
    if bom || wide {
        return Loaded::Python;
    }
    // `surrogatepass` also reads encoded surrogates, which no Rust string holds
    let Ok(text) = std::str::from_utf8(body) else {
        return Loaded::Python;
    };
    let mut p = Parser {
        s: text.chars().collect(),
        exotic: false,
        too_deep: false,
        hold,
    };
    let start = p.skip_ws(0);
    let parsed = match p.scan_once(start, 0) {
        Err(Stop::Iteration(at)) => Err(("Expecting value", at)),
        Err(Stop::Error(msg, at)) => Err((msg, at)),
        Err(Stop::Python) => return Loaded::Python,
        Ok((value, end)) => {
            let end = p.skip_ws(end);
            if end != p.s.len() {
                Err(("Extra data", end))
            } else {
                Ok(value)
            }
        }
    };
    match parsed {
        _ if p.too_deep => Loaded::Python,
        Err((msg, pos)) => Loaded::Invalid { msg, pos },
        Ok(_) if p.exotic && !hold => Loaded::Python,
        Ok(value) => Loaded::Value(value),
    }
}

enum Stop {
    /// `StopIteration(idx)`: no value starts here (`Expecting value` where it surfaces).
    Iteration(usize),
    Error(&'static str, usize),
    Python,
}

struct Parser {
    s: Vec<char>,
    /// A value Python holds that this model does not (see `Loaded::Python`); a decode error
    /// later in the document still answers as it does in Python.
    exotic: bool,
    too_deep: bool,
    /// Keep a string holding half of a surrogate pair (`held`).
    hold: bool,
}

fn ws(c: char) -> bool {
    matches!(c, ' ' | '\t' | '\n' | '\r')
}

impl Parser {
    fn at(&self, i: usize) -> Option<char> {
        self.s.get(i).copied()
    }

    fn skip_ws(&self, mut i: usize) -> usize {
        while self.at(i).is_some_and(ws) {
            i += 1;
        }
        i
    }

    /// The C scanner's `scan_once_unicode`.
    fn scan_once(&mut self, idx: usize, depth: usize) -> Result<(Py, usize), Stop> {
        let len = self.s.len();
        let Some(c) = self.at(idx) else {
            return Err(Stop::Iteration(idx));
        };
        let word = |p: &Parser, w: &str| {
            let n = w.chars().count();
            idx + n < len + 1 && p.s[idx..idx + n].iter().copied().eq(w.chars())
        };
        match c {
            '"' => return self.scanstring(idx + 1),
            '{' | '[' => {
                if depth >= MAX_DEPTH {
                    self.too_deep = true;
                    return Err(Stop::Python);
                }
                return if c == '{' {
                    self.object(idx + 1, depth + 1)
                } else {
                    self.array(idx + 1, depth + 1)
                };
            }
            'n' if word(self, "null") => return Ok((Py::None, idx + 4)),
            't' if word(self, "true") => return Ok((Py::Bool(true), idx + 4)),
            'f' if word(self, "false") => return Ok((Py::Bool(false), idx + 5)),
            'N' if word(self, "NaN") => {
                self.exotic = true;
                return Ok((Py::Float(f64::NAN), idx + 3));
            }
            'I' if word(self, "Infinity") => {
                self.exotic = true;
                return Ok((Py::Float(f64::INFINITY), idx + 8));
            }
            '-' if word(self, "-Infinity") => {
                self.exotic = true;
                return Ok((Py::Float(f64::NEG_INFINITY), idx + 9));
            }
            _ => {}
        }
        self.number(idx)
    }

    /// `_match_number_unicode`.
    fn number(&mut self, start: usize) -> Result<(Py, usize), Stop> {
        let digit = |p: &Parser, i: usize| p.at(i).is_some_and(|c| c.is_ascii_digit());
        let end_idx = self.s.len().saturating_sub(1);
        let mut idx = start;
        if self.at(idx) == Some('-') {
            idx += 1;
            if idx > end_idx {
                return Err(Stop::Iteration(start));
            }
        }
        match self.at(idx) {
            Some('1'..='9') => {
                idx += 1;
                while digit(self, idx) {
                    idx += 1;
                }
            }
            Some('0') => idx += 1,
            _ => return Err(Stop::Iteration(start)),
        }
        let mut is_float = false;
        if idx < end_idx && self.at(idx) == Some('.') && digit(self, idx + 1) {
            is_float = true;
            idx += 2;
            while digit(self, idx) {
                idx += 1;
            }
        }
        if idx < end_idx && matches!(self.at(idx), Some('e' | 'E')) {
            let e_start = idx;
            idx += 1;
            if idx < end_idx && matches!(self.at(idx), Some('-' | '+')) {
                idx += 1;
            }
            while digit(self, idx) {
                idx += 1;
            }
            if digit(self, idx - 1) {
                is_float = true;
            } else {
                idx = e_start;
            }
        }
        let text: String = self.s[start..idx].iter().collect();
        if is_float {
            // Rust's parse rounds as `float()` does; an overflow is `inf` in both
            let x: f64 = text.parse().map_err(|_| Stop::Python)?;
            if !x.is_finite() {
                self.exotic = true;
            }
            return Ok((Py::Float(x), idx));
        }
        let (negative, digits) = match text.strip_prefix('-') {
            Some(d) => (true, d),
            None => (false, text.as_str()),
        };
        if digits.len() > MAX_INT_DIGITS {
            return Err(Stop::Python);
        }
        let value = if negative && digits != "0" {
            format!("-{digits}")
        } else {
            digits.to_owned()
        };
        Ok((Py::Int(value), idx))
    }

    /// `scanstring_unicode` with `strict=True`; `end` is just past the opening quote.
    fn scanstring(&mut self, mut end: usize) -> Result<(Py, usize), Stop> {
        let len = self.s.len();
        let begin = end - 1;
        let hex = |c: char| c.to_digit(16);
        let mut out = String::new();
        let mut wide: Vec<u16> = Vec::new();
        loop {
            let mut next = end;
            let mut c = '\0';
            while next < len {
                c = self.s[next];
                if c == '"' || c == '\\' {
                    break;
                }
                if u32::from(c) <= 0x1f {
                    return Err(Stop::Error("Invalid control character at", next));
                }
                out.push(c);
                next += 1;
            }
            if next >= len || (c != '"' && c != '\\') {
                return Err(Stop::Error("Unterminated string starting at", begin));
            }
            next += 1;
            if c == '"' {
                end = next;
                break;
            }
            if next == len {
                return Err(Stop::Error("Unterminated string starting at", begin));
            }
            let e = self.s[next];
            if e != 'u' {
                end = next + 1;
                let ch = match e {
                    '"' => '"',
                    '\\' => '\\',
                    '/' => '/',
                    'b' => '\u{8}',
                    'f' => '\u{c}',
                    'n' => '\n',
                    'r' => '\r',
                    't' => '\t',
                    _ => return Err(Stop::Error("Invalid \\escape", end - 2)),
                };
                out.push(ch);
                continue;
            }
            next += 1;
            end = next + 4;
            if end >= len {
                return Err(Stop::Error("Invalid \\uXXXX escape", next - 1));
            }
            let mut unit = 0u32;
            while next < end {
                let d = hex(self.s[next]).ok_or(Stop::Error("Invalid \\uXXXX escape", end - 5))?;
                unit = unit << 4 | d;
                next += 1;
            }
            if (0xd800..=0xdbff).contains(&unit) && end + 6 < len && self.s[next] == '\\' && {
                next += 1;
                self.s[next] == 'u'
            } {
                next += 1;
                end += 6;
                let mut low = 0u32;
                while next < end {
                    let d =
                        hex(self.s[next]).ok_or(Stop::Error("Invalid \\uXXXX escape", end - 5))?;
                    low = low << 4 | d;
                    next += 1;
                }
                if (0xdc00..=0xdfff).contains(&low) {
                    unit = 0x10000 + ((unit - 0xd800) << 10 | (low - 0xdc00));
                } else {
                    end -= 6;
                }
            }
            match char::from_u32(unit) {
                Some(ch) => out.push(ch),
                // a lone surrogate: Python holds it in a str, Rust cannot
                None => {
                    self.exotic = true;
                    if self.hold {
                        wide.extend(out.encode_utf16());
                        wide.extend(u16::try_from(unit));
                        out.clear();
                    }
                }
            }
        }
        if wide.is_empty() {
            return Ok((Py::Str(out), end));
        }
        wide.extend(out.encode_utf16());
        Ok((Py::Wide(wide), end))
    }

    /// `_parse_object_unicode`; `idx` is just past `{`.
    fn object(&mut self, idx: usize, depth: usize) -> Result<(Py, usize), Stop> {
        let mut pairs: Vec<(String, Py)> = Vec::new();
        let mut idx = self.skip_ws(idx);
        if self.at(idx) != Some('}') {
            loop {
                if self.at(idx) != Some('"') {
                    return Err(Stop::Error(
                        "Expecting property name enclosed in double quotes",
                        idx,
                    ));
                }
                let (key, next) = self.scanstring(idx + 1)?;
                let Py::Str(key) = key else {
                    return Err(Stop::Python);
                };
                idx = self.skip_ws(next);
                if self.at(idx) != Some(':') {
                    return Err(Stop::Error("Expecting ':' delimiter", idx));
                }
                idx = self.skip_ws(idx + 1);
                let (value, next) = self.scan_once(idx, depth)?;
                // `dict(pairs)`: a repeated key keeps its first place and takes the last value
                match pairs.iter_mut().find(|(k, _)| *k == key) {
                    Some(slot) => slot.1 = value,
                    None => pairs.push((key, value)),
                }
                idx = self.skip_ws(next);
                if self.at(idx) == Some('}') {
                    break;
                }
                if self.at(idx) != Some(',') {
                    return Err(Stop::Error("Expecting ',' delimiter", idx));
                }
                idx = self.skip_ws(idx + 1);
            }
        }
        Ok((Py::Dict(pairs), idx + 1))
    }

    /// `_parse_array_unicode`; `idx` is just past `[`.
    fn array(&mut self, idx: usize, depth: usize) -> Result<(Py, usize), Stop> {
        let mut values = Vec::new();
        let mut idx = self.skip_ws(idx);
        if self.at(idx) != Some(']') {
            loop {
                let (value, next) = self.scan_once(idx, depth)?;
                values.push(value);
                idx = self.skip_ws(next);
                if self.at(idx) == Some(']') {
                    break;
                }
                if self.at(idx) != Some(',') {
                    return Err(Stop::Error("Expecting ',' delimiter", idx));
                }
                idx = self.skip_ws(idx + 1);
            }
        }
        Ok((Py::List(values), idx + 1))
    }
}
