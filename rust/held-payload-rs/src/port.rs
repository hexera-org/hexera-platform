//! The Rust port of `src/meshpipeline/application/held_payload.py`: a stored JSON document held once, each text longer
//! than `LONG` (between its quotes, as stored) a stand-in in `data`, its bytes put back as they are by `pieces`. Python's
//! `json.loads` of bytes (the encoding `json.detect_encoding` picks, decoded with `surrogatepass`, then CPython 3.12's C
//! scanner with its refusals word for word) and `json.dumps(ensure_ascii=False, allow_nan=False, separators=(",", ":"))`
//! encoded as UTF-8 come with it. Values are as the bindings carry them (`{"$num": "NaN"}`, `{"$int": "…"}`, `{"$utf16":
//! […]}`, `{"$object": {…}}`), so `data` is what a port of a route reads.

#![forbid(unsafe_code)]

use serde_json::{Value, json};
use turn_rs::port::dicts::{dict_value, items_of, marker, py_type};
use turn_rs::port::{lone, py_int, py_str};

type R<T> = Result<T, String>;

/// `held_payload.LONG`: a text this long is left in the stored bytes.
pub const LONG: usize = 4096;
/// How deep `json.loads` nests before CPython 3.12's C recursion limit (10000, less the caller's own levels) stops it.
const DEEPEST: usize = 9997;
/// Each character and the escape it is written as (`\"`, `\n`, ...), in both directions.
const ESCAPES: [char; 16] = [
    '"', '"', '\\', '\\', '/', '/', '\u{8}', 'b', '\u{c}', 'f', '\n', 'n', '\r', 'r', '\t', 't',
];

/// `held_payload.Held`.
pub struct Held {
    raw: Vec<u8>,
    at: Vec<(usize, usize)>,
    mark: String,
    /// The document as `json.loads` reads it, each long text a stand-in the routes may move or drop.
    pub data: Value,
}

/// `_escaped`: whether the quote at `i` is written with a backslash (an odd run of them before it).
fn escaped(raw: &[u8], i: usize) -> bool {
    raw[..i].iter().rev().take_while(|&&b| b == b'\\').count() % 2 == 1
}

impl Held {
    /// `Held(raw, token)`: the stand-ins read `held-<token>-<n>`.
    pub fn new(raw: Vec<u8>, token: &str) -> R<Held> {
        let mark = format!("held-{token}-");
        let find = |from: usize| {
            raw.get(from..)?
                .iter()
                .position(|&b| b == b'"')
                .map(|p| p + from)
        };
        let (mut out, mut at, mut done, mut i) = (Vec::new(), Vec::new(), 0, find(0));
        while let Some(start) = i {
            let mut end = find(start + 1);
            while let Some(e) = end.filter(|&e| escaped(&raw, e)) {
                end = find(e + 1);
            }
            let Some(end) = end else { break };
            if end - start > LONG {
                out.extend_from_slice(&raw[done..start]);
                out.extend_from_slice(format!("\"{mark}{}\"", at.len()).as_bytes());
                at.push((start + 1, end));
                done = end + 1;
            }
            i = find(end + 1);
        }
        out.extend_from_slice(&raw[done..]);
        let data = loads(&out)?;
        Ok(Held {
            raw,
            at,
            mark,
            data,
        })
    }

    /// `b"".join(Held.pieces(body))`: `body` as JSON bytes, every stand-in the stored text it stands for.
    pub fn pieces(&self, body: &Value) -> R<Vec<u8>> {
        let mut points = Vec::new();
        dumps(body, &mut points)?;
        let text = utf8_of(&points)?;
        let mark = format!("\"{}", self.mark).into_bytes();
        let find = |from: usize, what: &[u8]| {
            let rest = text.get(from..)?;
            rest.windows(what.len())
                .position(|w| w == what)
                .map(|p| p + from)
        };
        let (mut out, mut at) = (Vec::with_capacity(self.raw.len()), 0);
        while let Some(i) = find(at, &mark) {
            let digits = i + mark.len();
            let end = find(digits, b"\"").ok_or("ValueError: subsection not found")?;
            let (a, b) = self.at[self.index(&text[digits..end])?];
            out.extend_from_slice(&text[at..=i]);
            out.extend_from_slice(&self.raw[a..b]);
            at = end;
        }
        out.extend_from_slice(&text[at..]);
        Ok(out)
    }

    /// `self._at[int(digits)]`'s place, with Python's errors.
    fn index(&self, digits: &[u8]) -> R<usize> {
        let invalid = || {
            format!(
                "ValueError: invalid literal for int() with base 10: {}",
                repr_bytes(digits)
            )
        };
        let text = std::str::from_utf8(digits)
            .ok()
            .filter(|t| t.is_ascii())
            .ok_or_else(invalid)?;
        let n = py_int(&json!(text)).map_err(|e| {
            if e.contains("invalid literal") {
                invalid()
            } else {
                e
            }
        })?;
        let n = i64::try_from(&n)
            .map_err(|_| "IndexError: cannot fit 'int' into an index-sized integer")?;
        let len = i64::try_from(self.at.len()).map_err(|e| e.to_string())?;
        let k = if n < 0 { n + len } else { n };
        usize::try_from(k)
            .ok()
            .filter(|&k| k < self.at.len())
            .ok_or_else(|| "IndexError: list index out of range".into())
    }
}

/// `repr(b)` of bytes.
fn repr_bytes(b: &[u8]) -> String {
    let q = if b.contains(&b'\'') && !b.contains(&b'"') {
        '"'
    } else {
        '\''
    };
    let one = |&c: &u8| match c {
        b'\t' => "\\t".to_owned(),
        b'\n' => "\\n".to_owned(),
        b'\r' => "\\r".to_owned(),
        b'\\' => "\\\\".to_owned(),
        c if char::from(c) == q => format!("\\{q}"),
        b' '..=b'~' => char::from(c).to_string(),
        c => format!("\\x{c:02x}"),
    };
    format!("b{q}{}{q}", b.iter().map(one).collect::<String>())
}

// ------------------------------------------------------------------------------------------------ the bytes as text

/// A Python exception the bindings raise with its own arguments.
fn raised(kind: &str, message: String, args: Value) -> String {
    json!({ "$error": { "type": kind, "message": message, "args": args } }).to_string()
}

/// Where a decode error stands and why.
type Fault = (usize, usize, &'static str);

/// `UnicodeDecodeError` at `at`; its `args` are those of the first error `surrogatepass` took, when there was one
/// (CPython raises that same exception object again, its place and reason changed, its `args` not).
fn undecodable(name: &str, b: &[u8], at: Fault, first: Option<Fault>) -> String {
    let (start, end, why) = at;
    let place = match end - start {
        1 => format!("byte 0x{:02x} in position {start}", b[start]),
        _ => format!("bytes in position {start}-{}", end - 1),
    };
    let (a, z, was) = first.unwrap_or(at);
    let message = format!("'{name}' codec can't decode {place}: {why}");
    let mut error = json!({ "type": "UnicodeDecodeError", "message": message, "args": [name, { "$bytes": b }, a, z, was] });
    // the fields CPython moved to the last error, where they are not what `args` say
    for (key, now, then) in [
        ("start", json!(start), json!(a)),
        ("end", json!(end), json!(z)),
        ("reason", json!(why), json!(was)),
    ] {
        if now != then {
            error[key] = now;
        }
    }
    json!({ "$error": error }).to_string()
}

/// `b.decode(json.detect_encoding(b), "surrogatepass")`, as code points.
fn decode(b: &[u8]) -> R<Vec<u32>> {
    let (name, width, from) = match b {
        [0, 0, 0xfe, 0xff, ..] => ("utf-32-be", 4, 4),
        [0xff, 0xfe, 0, 0, ..] => ("utf-32-le", 4, 4),
        [0xfe, 0xff, ..] => ("utf-16-be", 2, 2),
        [0xff, 0xfe, ..] => ("utf-16-le", 2, 2),
        [0xef, 0xbb, 0xbf, rest @ ..] => return utf8(rest),
        [0, 0, _, _, ..] => ("utf-32-be", 4, 0),
        [0, _, _, _, ..] | [0, _] => ("utf-16-be", 2, 0),
        [_, 0, 0, 0, ..] => ("utf-32-le", 4, 0),
        [_, 0, _, _, ..] | [_, 0] => ("utf-16-le", 2, 0),
        _ => return utf8(b),
    };
    let unit = |i: usize| {
        let mut bytes = b.get(i..i + width)?.to_vec();
        if name.ends_with("le") {
            bytes.reverse();
        }
        Some(bytes.iter().fold(0u32, |n, &x| n << 8 | u32::from(x)))
    };
    let (mut out, mut i, mut first) = (Vec::new(), from, None);
    while i < b.len() {
        let fault = |at: Fault| undecodable(name, b, at, first);
        let u = unit(i).ok_or_else(|| fault((i, b.len(), "truncated data")))?;
        let next = unit(i + 2).filter(|_| width == 2);
        let taken = match (width, u, next) {
            (_, 0x110000.., _) => {
                return Err(fault((i, i + 4, "code point not in range(0x110000)")));
            }
            (4, 0xd800..=0xdfff, _) => (
                i,
                i + 4,
                "code point in surrogate code point range(0xd800, 0xe000)",
            ),
            (2, 0xdc00..=0xdfff, _) => (i, i + 2, "illegal encoding"),
            (2, 0xd800..=0xdbff, Some(l @ 0xdc00..=0xdfff)) => {
                out.push(0x10000 + ((u - 0xd800) << 10) + (l - 0xdc00));
                i += 4;
                continue;
            }
            (2, 0xd800..=0xdbff, Some(_)) => (i, i + 2, "illegal UTF-16 surrogate"),
            (2, 0xd800..=0xdbff, None) => (i, b.len(), "unexpected end of data"),
            _ => (0, 0, ""),
        };
        if !taken.2.is_empty() {
            first.get_or_insert(taken);
        }
        out.push(u);
        i += width;
    }
    Ok(out)
}

/// UTF-8 with `surrogatepass`: a surrogate written as three bytes is read as itself.
fn utf8(b: &[u8]) -> R<Vec<u32>> {
    let (mut out, mut i, mut first) = (Vec::new(), 0, None);
    loop {
        let (good, error) = match std::str::from_utf8(&b[i..]) {
            Ok(_) => (b.len(), None),
            Err(e) => (i + e.valid_up_to(), Some(e.error_len())),
        };
        out.extend(String::from_utf8_lossy(&b[i..good]).chars().map(u32::from));
        let Some(len) = error else { return Ok(out) };
        if let [0xed, x @ 0xa0..=0xbf, y @ 0x80..=0xbf, ..] = b[good..] {
            out.push(0xd000 | u32::from(x & 0x3f) << 6 | u32::from(y & 0x3f));
            first.get_or_insert((good, good + 1, "invalid continuation byte"));
            i = good + 3;
            continue;
        }
        let why = match (b[good], len) {
            (0x80..=0xc1 | 0xf5.., _) => "invalid start byte",
            (_, None) => "unexpected end of data",
            _ => "invalid continuation byte",
        };
        let end = len.map_or(b.len(), |n| good + n);
        return Err(undecodable("utf-8", b, (good, end, why), first));
    }
}

/// A `str` as the bindings carry it: half of a surrogate pair makes it `$utf16`, or `$codepoints` where a high half
/// stands right before a low one (its units would read back as one character).
fn text(points: &[u32]) -> Value {
    if let Some(s) = points
        .iter()
        .map(|&p| char::from_u32(p))
        .collect::<Option<String>>()
    {
        return Value::String(s);
    }
    let half = |p: u32, at: u32| (at..at + 0x400).contains(&p);
    if points
        .windows(2)
        .any(|w| half(w[0], 0xd800) && half(w[1], 0xdc00))
    {
        return json!({ "$codepoints": points });
    }
    let mut units = Vec::new();
    for &p in points {
        match char::from_u32(p) {
            Some(c) => units.extend_from_slice(c.encode_utf16(&mut [0; 2])),
            None => units.extend(u16::try_from(p).ok()),
        }
    }
    json!({ "$utf16": units })
}

// ------------------------------------------------------------------------------------------------ json.loads

/// Why no value was read: none starts here (`StopIteration`), a refusal at a character, or another error.
enum Stop {
    Nothing(usize),
    At(&'static str, usize),
    Raised(String),
}

/// `json.loads(b)`.
pub fn loads(b: &[u8]) -> R<Value> {
    let s = decode(b)?;
    let scan = Scan { s: &s };
    let at = scan.skip(0);
    let refused = |why: &str, at: usize| {
        let line = s[..at].iter().filter(|&&c| c == 0x0a).count() + 1;
        let column = at
            - s[..at]
                .iter()
                .rposition(|&c| c == 0x0a)
                .map_or(0, |n| n + 1)
            + 1;
        format!("json.decoder.JSONDecodeError: {why}: line {line} column {column} (char {at})")
    };
    match scan.value(at) {
        Ok((v, end)) if scan.skip(end) == s.len() => Ok(v),
        Ok((_, end)) => Err(refused("Extra data", scan.skip(end))),
        Err(Stop::Nothing(at)) => Err(refused("Expecting value", at)),
        Err(Stop::At(why, at)) => Err(refused(why, at)),
        Err(Stop::Raised(e)) => Err(e),
    }
}

struct Scan<'a> {
    s: &'a [u32],
}

impl Scan<'_> {
    fn at(&self, i: usize) -> Option<char> {
        self.s.get(i).and_then(|&c| char::from_u32(c))
    }

    fn skip(&self, mut i: usize) -> usize {
        while matches!(self.at(i), Some(' ' | '\t' | '\n' | '\r')) {
            i += 1;
        }
        i
    }

    fn is(&self, i: usize, word: &str) -> bool {
        word.chars()
            .enumerate()
            .all(|(k, c)| self.at(i + k) == Some(c))
    }

    /// `scan_once`, the containers it is inside kept on a list of its own rather than the stack.
    fn value(&self, mut i: usize) -> Result<(Value, usize), Stop> {
        let mut open: Vec<Open> = Vec::new();
        loop {
            let (mut v, mut end) = match self.at(i) {
                Some(c @ ('{' | '[')) if open.len() == DEEPEST => {
                    let what = if c == '{' { "object" } else { "array" };
                    return Err(Stop::Raised(format!(
                        "RecursionError: maximum recursion depth exceeded while decoding a JSON {what} from a unicode string"
                    )));
                }
                Some(c @ ('{' | '[')) => {
                    let (keyed, j) = (c == '{', self.skip(i + 1));
                    if self.at(j) == Some(if keyed { '}' } else { ']' }) {
                        (if keyed { json!({}) } else { json!([]) }, j + 1)
                    } else {
                        open.push(Open {
                            keyed,
                            pairs: Vec::new(),
                            values: Vec::new(),
                            key: Value::Null,
                        });
                        i = if keyed { self.key(j, &mut open)? } else { j };
                        continue;
                    }
                }
                _ => self.scalar(i)?,
            };
            // the value read goes into the container it is in, and closes it when that ends there
            loop {
                let Some(top) = open.last_mut() else {
                    return Ok((v, end));
                };
                if !top.keyed {
                    top.values.push(v);
                } else if let Some(slot) = top.pairs.iter_mut().find(|(k, _)| *k == top.key) {
                    slot.1 = v;
                } else {
                    top.pairs.push((std::mem::take(&mut top.key), v));
                }
                let j = self.skip(end);
                match (self.at(j), top.keyed) {
                    (Some('}'), true) | (Some(']'), false) => {
                        let (pairs, values) = (
                            std::mem::take(&mut top.pairs),
                            std::mem::take(&mut top.values),
                        );
                        v = if top.keyed {
                            dict_value(pairs)
                        } else {
                            Value::Array(values)
                        };
                        end = j + 1;
                        open.pop();
                    }
                    (Some(','), keyed) => {
                        let k = self.skip(j + 1);
                        i = if keyed { self.key(k, &mut open)? } else { k };
                        break;
                    }
                    _ => return Err(Stop::At("Expecting ',' delimiter", j)),
                }
            }
        }
    }

    /// A dict's key and its `:` at `i`: where its value starts.
    fn key(&self, i: usize, open: &mut [Open]) -> Result<usize, Stop> {
        if self.at(i) != Some('"') {
            return Err(Stop::At(
                "Expecting property name enclosed in double quotes",
                i,
            ));
        }
        let (key, j) = self.string(i + 1)?;
        let j = self.skip(j);
        if self.at(j) != Some(':') {
            return Err(Stop::At("Expecting ':' delimiter", j));
        }
        if let Some(top) = open.last_mut() {
            top.key = key;
        }
        Ok(self.skip(j + 1))
    }

    /// A value that is no container.
    fn scalar(&self, i: usize) -> Result<(Value, usize), Stop> {
        match self.at(i) {
            Some('"') => self.string(i + 1),
            _ if self.is(i, "null") => Ok((Value::Null, i + 4)),
            _ if self.is(i, "true") => Ok((json!(true), i + 4)),
            _ if self.is(i, "false") => Ok((json!(false), i + 5)),
            _ if self.is(i, "NaN") => Ok((non_finite(f64::NAN), i + 3)),
            _ if self.is(i, "Infinity") => Ok((non_finite(f64::INFINITY), i + 8)),
            _ if self.is(i, "-Infinity") => Ok((non_finite(f64::NEG_INFINITY), i + 9)),
            _ => self.number(i),
        }
    }

    /// `_match_number`: `-?(0|[1-9][0-9]*)(\.[0-9]+)?([eE][-+]?[0-9]+)?`.
    fn number(&self, i: usize) -> Result<(Value, usize), Stop> {
        let digits = |mut k: usize| {
            while self.at(k).is_some_and(|c| c.is_ascii_digit()) {
                k += 1;
            }
            k
        };
        let lead = i + usize::from(self.at(i) == Some('-'));
        let mut end = match self.at(lead) {
            Some('0') => lead + 1,
            Some('1'..='9') => digits(lead + 1),
            _ => return Err(Stop::Nothing(i)),
        };
        let int_end = end;
        if self.at(end) == Some('.') && self.at(end + 1).is_some_and(|c| c.is_ascii_digit()) {
            end = digits(end + 1);
        }
        if matches!(self.at(end), Some('e' | 'E')) {
            let sign = end + 1 + usize::from(matches!(self.at(end + 1), Some('-' | '+')));
            if self.at(sign).is_some_and(|c| c.is_ascii_digit()) {
                end = digits(sign);
            }
        }
        let t: String = (i..end).filter_map(|k| self.at(k)).collect();
        if end != int_end {
            let x: f64 = t
                .parse()
                .map_err(|e: std::num::ParseFloatError| Stop::Raised(e.to_string()))?;
            return Ok((
                if x == 0.0 && x.is_sign_negative() {
                    json!({"$num": "-0"})
                } else {
                    non_finite(x)
                },
                end,
            ));
        }
        let n = py_int(&json!(t)).map_err(Stop::Raised)?;
        Ok((turn_rs::port::int(&n), end))
    }

    /// Four hex digits at `i`.
    fn hex(&self, i: usize) -> Option<u32> {
        (i..i + 4).try_fold(0, |n, k| Some(n << 4 | self.at(k)?.to_digit(16)?))
    }

    /// `scanstring`, strict; `i` is just past the opening quote.
    fn string(&self, mut i: usize) -> Result<(Value, usize), Stop> {
        let (begin, mut out) = (i - 1, Vec::new());
        let unterminated = || Stop::At("Unterminated string starting at", begin);
        let bad = |at: usize| Stop::At("Invalid \\uXXXX escape", at);
        loop {
            let c = *self.s.get(i).ok_or_else(unterminated)?;
            match char::from_u32(c) {
                Some('"') => return Ok((text(&out), i + 1)),
                Some('\\') => {}
                _ if c <= 0x1f => return Err(Stop::At("Invalid control character at", i)),
                _ => {
                    out.push(c);
                    i += 1;
                    continue;
                }
            }
            let e = self.s.get(i + 1).ok_or_else(unterminated)?;
            if *e != u32::from('u') {
                let pair = ESCAPES.chunks(2).find(|p| u32::from(p[1]) == *e);
                out.push(u32::from(pair.ok_or(Stop::At("Invalid \\escape", i))?[0]));
                i += 2;
                continue;
            }
            if i + 6 >= self.s.len() {
                return Err(bad(i + 1));
            }
            let mut c = self.hex(i + 2).ok_or(bad(i + 1))?;
            i += 6;
            if (0xd800..0xdc00).contains(&c) && i + 6 < self.s.len() && self.is(i, "\\u") {
                let low = self.hex(i + 2).ok_or(bad(i + 1))?;
                if (0xdc00..0xe000).contains(&low) {
                    c = 0x10000 + ((c - 0xd800) << 10) + (low - 0xdc00);
                    i += 6;
                }
            }
            out.push(c);
        }
    }
}

/// A dict or list being read: its items so far, and the key whose value comes next.
struct Open {
    keyed: bool,
    pairs: Vec<(Value, Value)>,
    values: Vec<Value>,
    key: Value,
}

/// A float as the bindings carry it: NaN and the infinities as markers.
fn non_finite(x: f64) -> Value {
    match x {
        _ if x.is_nan() => json!({"$num": "NaN"}),
        _ if x.is_infinite() => json!({"$num": if x > 0.0 { "Infinity" } else { "-Infinity" }}),
        _ => json!(x),
    }
}

// ------------------------------------------------------------------------------------------------ json.dumps

/// `json.dumps(v, ensure_ascii=False, allow_nan=False, separators=(",", ":"))`, as code points.
fn dumps(v: &Value, out: &mut Vec<u32>) -> R<()> {
    let put = |out: &mut Vec<u32>, s: &str| out.extend(s.chars().map(u32::from));
    if let Some(points) = lone(v).or_else(|| Some(v.as_str()?.chars().map(u32::from).collect())) {
        quoted(&points, out);
        return Ok(());
    }
    match (py_type(v), v) {
        (_, Value::Null) => put(out, "null"),
        (_, Value::Bool(b)) => put(out, if *b { "true" } else { "false" }),
        ("int" | "float", _) => {
            let n = py_str(v)?;
            if matches!(n.as_str(), "nan" | "inf" | "-inf") {
                return Err(format!(
                    "ValueError: Out of range float values are not JSON compliant: {n}"
                ));
            }
            put(out, &n);
        }
        ("list" | "tuple", _) => {
            let items = v
                .as_array()
                .or_else(|| marker(v).and_then(|(_, a)| a.as_array()));
            out.push(u32::from('['));
            for (k, x) in items.into_iter().flatten().enumerate() {
                if k > 0 {
                    out.push(u32::from(','));
                }
                dumps(x, out)?;
            }
            out.push(u32::from(']'));
        }
        ("dict", _) if items_of(v).is_some() => {
            out.push(u32::from('{'));
            for (k, (key, x)) in items_of(v).into_iter().flatten().enumerate() {
                if k > 0 {
                    out.push(u32::from(','));
                }
                match if lone(&key).is_some() {
                    "str"
                } else {
                    py_type(&key)
                } {
                    "str" => dumps(&key, out)?,
                    "bool" | "NoneType" | "int" | "float" => {
                        let mut written = Vec::new();
                        dumps(&key, &mut written)?;
                        quoted(&written, out);
                    }
                    kind => {
                        return Err(format!(
                            "TypeError: keys must be str, int, float, bool or None, not {kind}"
                        ));
                    }
                }
                out.push(u32::from(':'));
                dumps(&x, out)?;
            }
            out.push(u32::from('}'));
        }
        (kind, _) => {
            return Err(format!(
                "TypeError: Object of type {kind} is not JSON serializable"
            ));
        }
    }
    Ok(())
}

/// A str as `ensure_ascii=False` writes it: only `"`, `\` and the control characters escaped.
fn quoted(points: &[u32], out: &mut Vec<u32>) {
    out.push(u32::from('"'));
    for &p in points {
        // (`/` is read as an escape, never written as one)
        match ESCAPES
            .chunks(2)
            .find(|s| u32::from(s[0]) == p && s[0] != '/')
        {
            Some(s) => out.extend([u32::from('\\'), u32::from(s[1])]),
            None if p < 0x20 => out.extend(format!("\\u{p:04x}").chars().map(u32::from)),
            None => out.push(p),
        }
    }
    out.push(u32::from('"'));
}

/// `text.encode("utf-8")`: half of a surrogate pair is Python's `UnicodeEncodeError`.
fn utf8_of(points: &[u32]) -> R<Vec<u8>> {
    let half = |p: &u32| (0xd800..0xe000).contains(p);
    let Some(i) = points.iter().position(half) else {
        return Ok(points
            .iter()
            .filter_map(|&p| char::from_u32(p))
            .collect::<String>()
            .into_bytes());
    };
    let n = points[i..].iter().take_while(|p| half(p)).count();
    let what = match n {
        1 => format!("character '\\u{:04x}' in position {i}", points[i]),
        _ => format!("characters in position {i}-{}", i + n - 1),
    };
    let message = format!("'utf-8' codec can't encode {what}: surrogates not allowed");
    Err(raised(
        "UnicodeEncodeError",
        message,
        json!(["utf-8", text(points), i, i + n, "surrogates not allowed"]),
    ))
}

// ------------------------------------------------------------------------------------------------ the exports

/// `held_payload.FIXED`: the stand-ins' token in the data functions.
fn fixed() -> String {
    "0".repeat(16)
}

/// Port of `held_data`: `Held(raw, FIXED).data`.
pub fn held_data(raw: Vec<u8>) -> Result<serde_json::Value, String> {
    Ok(Held::new(raw, &fixed())?.data)
}

/// Port of `held_pieces`: `b"".join(Held(raw, FIXED).pieces(body))`.
pub fn held_pieces(raw: Vec<u8>, body: serde_json::Value) -> Result<Vec<u8>, String> {
    Held::new(raw, &fixed())?.pieces(&body)
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn a_long_text_goes_out_as_stored() {
        let long = format!("{}\\u00e9\\\"{}", "A".repeat(5000), "B".repeat(10));
        let raw = format!("{{\"s\": \"{long}\", \"short\": \"\\u00e9\", \"n\": 1.5}}");
        let held = Held::new(raw.into_bytes(), "ab").unwrap_or_else(|e| panic!("{e}"));
        assert_eq!(held.data["s"], json!("held-ab-0"));
        let body = json!({"t": held.data["s"], "short": held.data["short"], "n": held.data["n"]});
        let out = held.pieces(&body).unwrap_or_default();
        let want = format!("{{\"t\":\"{long}\",\"short\":\"\u{e9}\",\"n\":1.5}}");
        assert_eq!(String::from_utf8(out).unwrap_or_default(), want);
    }

    #[test]
    fn nesting_past_the_limit_is_an_error_on_a_small_stack() {
        let deep = |n: usize| [b"[".repeat(n), b"]".repeat(n)].concat();
        let read = std::thread::Builder::new()
            .stack_size(2 << 20)
            .spawn(move || (loads(&deep(DEEPEST)).is_ok(), loads(&deep(DEEPEST + 1))))
            .and_then(|t| t.join().map_err(|_| std::io::Error::other("overflow")));
        let (fits, past) = read.unwrap_or_else(|e| panic!("{e}"));
        assert!(fits);
        assert!(past.is_err_and(|e| e.starts_with("RecursionError")));
    }
}
