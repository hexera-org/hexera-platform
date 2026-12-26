//! FastAPI's request validation, for the parameters the front door reads: the 422 a refused
//! parameter gets (`RequestValidationError`, rendered by `request_validation_exception_handler` as
//! a `JSONResponse`), with pydantic-core's error items word for word. FastAPI resolves an
//! endpoint's dependencies (the caller's credential) before it validates the endpoint's own
//! parameters, so a refused credential answers first; the items come in declaration order (path,
//! query, body). A body that is not JSON (`json_invalid`) is refused before any dependency runs.
//!
//! `uuid.UUID` path ids alone: `path_uuids`, `ids_alone`. A route's whole signature (str, bool,
//! int and uuid fields with their constraints and defaults, query strings, JSON bodies): `spec`,
//! `check`, `values_for_owner`. What this model does not hold exactly is left to Python, which is
//! always correct; `rust/tools/check_validation.sh` has FastAPI judge many thousand requests and
//! requires the same answers here.

use std::collections::HashMap;

use axum::extract::Request;
use axum::http::StatusCode;
use axum::response::Response;
use serde_json::{Map, Value, json};

pub(crate) mod py_json;
use py_json::{Loaded, Py};

/// A `uuid.UUID` path parameter pydantic-core refuses (`Input should be a valid UUID, {error}`).
fn uuid_parsing(name: &str, input: &str, error: &str) -> Value {
    uuid_item(json!(["path", name]), json!(input), error)
}

fn uuid_item(loc: Value, input: Value, error: &str) -> Value {
    json!({
        "type": "uuid_parsing",
        "loc": loc,
        "msg": format!("Input should be a valid UUID, {error}"),
        "input": input,
        "ctx": { "error": error },
    })
}

/// Whether pydantic-core takes this string for a `uuid.UUID` (its uuid 1.16 parser).
pub fn accepts_uuid(text: &str) -> bool {
    parse_uuid_1_16(text).is_ok()
}

/// `uuid.UUID(text)` as CPython 3.12's uuid module reads a string a handler parses itself (not a
/// pydantic field): `urn:` and `uuid:` removed, `{}` stripped from the ends, every `-` removed, 32
/// characters left, then `int(text, 16)` (surrounding whitespace, a `+`, a `0x` prefix and single
/// underscores between digits allowed). `Some(Some(_))` taken, `Some(None)` its ValueError, `None`
/// for a string with non-ASCII characters (int() reads Unicode digits and spaces): Python's to judge.
pub fn stdlib_uuid(text: &str) -> Option<Option<uuid::Uuid>> {
    if !text.is_ascii() {
        return None;
    }
    let text = text.replace("urn:", "").replace("uuid:", "");
    let text = text.trim_matches(|c| c == '{' || c == '}').replace('-', "");
    if text.len() != 32 {
        return Some(None);
    }
    // int(): Py_ISSPACE around, an optional sign (no `-` is left), `0x` with one optional `_` after it, then
    // digits with single underscores between them
    let space = |c: char| matches!(c, ' ' | '\t' | '\n' | '\x0b' | '\x0c' | '\r');
    let body = text.trim_matches(space);
    let body = body.strip_prefix('+').unwrap_or(body);
    let body = match body.strip_prefix("0x").or_else(|| body.strip_prefix("0X")) {
        Some(rest) => rest.strip_prefix('_').unwrap_or(rest),
        None => body,
    };
    let groups: Vec<&str> = body.split('_').collect();
    if groups
        .iter()
        .any(|g| g.is_empty() || !g.bytes().all(|b| b.is_ascii_hexdigit()))
    {
        return Some(None);
    }
    // at most 32 hex digits: always below 1 << 128
    Some(
        u128::from_str_radix(&groups.concat(), 16)
            .ok()
            .map(uuid::Uuid::from_u128),
    )
}

/// `Uuid::parse_str` of pydantic-core's `uuid` crate (1.16.0, the version its wheel is built with;
/// later versions accept more, an upper-case `URN:UUID:`, and word refusals differently): the
/// shapes `try_parse` takes, then the refused slice's error text.
fn parse_uuid_1_16(input: &str) -> Result<uuid::Uuid, String> {
    let hex = |s: &[u8]| s.iter().all(u8::is_ascii_hexdigit);
    let value = |digits: &[u8]| {
        let text: String = digits.iter().map(|&b| char::from(b)).collect();
        // every digit is hex, so the radix parse cannot fail
        u128::from_str_radix(&text, 16)
            .map(uuid::Uuid::from_u128)
            .ok()
    };
    let parsed = match (input.len(), input.as_bytes()) {
        (32, s) => {
            if hex(s) {
                value(s).ok_or(s)
            } else {
                Err(s)
            }
        }
        (36, s)
        | (38, [b'{', s @ .., b'}'])
        | (45, [b'u', b'r', b'n', b':', b'u', b'u', b'i', b'd', b':', s @ ..]) => {
            let dashes = s.len() == 36 && [8, 13, 18, 23].iter().all(|&i| s[i] == b'-');
            let digits: Vec<u8> = s.iter().copied().filter(|&b| b != b'-').collect();
            if dashes && digits.len() == 32 && hex(&digits) {
                value(&digits).ok_or(s)
            } else {
                Err(s)
            }
        }
        (_, s) => Err(s),
    };
    parsed.map_err(|refused| match std::str::from_utf8(refused) {
        Ok(text) => uuid_1_16_error(text),
        Err(_) => "non-UTF8 input".to_owned(),
    })
}

/// The text `InvalidUuid::into_err` and `Display` give for a refused slice (uuid 1.16.0): its
/// indexes 1-based, its subtractions wrapping as in a release build.
fn uuid_1_16_error(input: &str) -> String {
    let bytes = input.as_bytes();
    let (body, offset, simple): (&[u8], usize, bool) = match bytes {
        [b'{', s @ .., b'}'] => (s, 1, false),
        [b'u', b'r', b'n', b':', b'u', b'u', b'i', b'd', b':', s @ ..] => (s, 9, false),
        s => (s, 0, true),
    };
    let body = String::from_utf8_lossy(body);
    let mut hyphens = 0usize;
    let mut bounds = [0usize; 4];
    for (index, character) in body.char_indices() {
        // `character as u8` keeps the low byte, as the crate's own test does
        let byte = (u32::from(character) & 0xff) as u8;
        let at = index + offset + 1;
        if u32::from(character) != u32::from(byte) {
            return format!(
                "invalid character: expected an optional prefix of `urn:uuid:` followed by [0-9a-fA-F-], found `{character}` at {at}"
            );
        } else if byte == b'-' {
            if hyphens < 4 {
                bounds[hyphens] = index;
            }
            hyphens += 1;
        } else if !byte.is_ascii_hexdigit() {
            return format!(
                "invalid character: expected an optional prefix of `urn:uuid:` followed by [0-9a-fA-F-], found `{}` at {at}",
                char::from(byte)
            );
        }
    }
    const STARTS: [usize; 5] = [0, 9, 14, 19, 24];
    const EXPECTED: [usize; 5] = [8, 4, 4, 4, 12];
    if hyphens == 0 && simple {
        return format!(
            "invalid length: expected length 32 for simple format, found {}",
            input.len()
        );
    }
    if hyphens != 4 {
        return format!("invalid group count: expected 5, found {}", hyphens + 1);
    }
    for i in 0..4 {
        if bounds[i] != STARTS[i + 1] - 1 {
            let len = bounds[i].wrapping_sub(STARTS[i]);
            return format!(
                "invalid group length in group {i}: expected {}, found {len}",
                EXPECTED[i]
            );
        }
    }
    let len = input.len().wrapping_sub(STARTS[4]);
    format!("invalid group length in group 4: expected 12, found {len}")
}

/// The named `uuid.UUID` path parameters as the endpoint receives them: every one parsed, each
/// value rewritten to its canonical spelling (what `str()` of the parsed UUID gives, the only
/// form handlers downstream read), or the error items of those pydantic refuses.
pub fn path_uuids(
    params: &HashMap<String, String>,
    names: &[&str],
) -> Result<HashMap<String, String>, Vec<Value>> {
    let mut out = params.clone();
    let mut errors = Vec::new();
    for name in names {
        let Some(raw) = params.get(*name) else {
            continue;
        };
        match parse_uuid_1_16(raw) {
            Ok(id) => {
                out.insert((*name).to_owned(), id.hyphenated().to_string());
            }
            Err(error) => errors.push(uuid_parsing(name, raw, &error)),
        }
    }
    if errors.is_empty() {
        Ok(out)
    } else {
        Err(errors)
    }
}

/// The 422 FastAPI answers with these items.
pub fn refused(items: Vec<Value>) -> Response {
    crate::python_api::json_dumps(
        StatusCode::UNPROCESSABLE_ENTITY,
        &json!({ "detail": items }),
    )
}

/// A route behind the owner credential (`owner_dep`) whose path parameters were refused: counted,
/// then the credential's refusal if it has one, else the 422. The caller has sent a credential
/// only Python reads yet (`auth::left_to_python`) to Python already.
pub async fn refused_for_owner(req: Request, items: Vec<Value>) -> Response {
    let counted = crate::rate_limit::plan(&req);
    let headers = req.headers().clone();
    drop(req);
    if let Some(limited) = crate::rate_limit::enforce(counted).await {
        return limited;
    }
    match crate::auth::resolve(&headers).await {
        crate::auth::Credential::Resolved(_) => refused(items),
        crate::auth::Credential::Refused(res) => res,
        crate::auth::Credential::Proxy => {
            crate::python_api::server_error("validation", "credential left to Python")
        }
    }
}

/// The route's `uuid.UUID` path parameters (`ids`) when nothing else in the request can join their
/// errors: no query string, and every integer path parameter (`ints`) plain ASCII digits. `Ok` the
/// params in canonical spelling; `Err(Some(items))` the refused ones; `Err(None)` when Python must
/// answer (a refused id with other inputs it would also judge).
pub fn ids_alone(
    req: &Request,
    params: &HashMap<String, String>,
    ids: &[&str],
    ints: &[&str],
) -> Result<HashMap<String, String>, Option<Vec<Value>>> {
    match path_uuids(params, ids) {
        Ok(canonical) => Ok(canonical),
        Err(items) => {
            let plain = ints.iter().all(|n| {
                params
                    .get(*n)
                    .is_none_or(|v| !v.is_empty() && v.bytes().all(|b| b.is_ascii_digit()))
            });
            if plain && req.uri().query().is_none() && !crate::auth::left_to_python(req.headers()) {
                Err(Some(items))
            } else {
                Err(None)
            }
        }
    }
}

// ---------------------------------------------------------------------------------------------
// The route's own parameters and body, as FastAPI 0.141 hands them to pydantic-core 2.33.2 in lax
// mode (python mode: the body is what `json.loads` made of it). Each refusal is the item pydantic
// gives, its `input` the value as received; the list holds the path, then the query, then the
// body fields, in declaration order. `rust/tools/check_validation.sh` has FastAPI judge many
// thousand requests and requires the same answers here.
// ---------------------------------------------------------------------------------------------

/// A field's type, with the `Field(...)` constraints the routes use.
#[derive(Clone, Copy)]
pub enum Kind {
    /// `str`; `min_length`/`max_length` count characters (code points).
    Str {
        min: usize,
        max: Option<usize>,
    },
    Bool,
    Int {
        gt: Option<i64>,
        ge: Option<i64>,
        le: Option<i64>,
    },
    Uuid,
    /// `Literal["a", "b", ...]` of strings: the input must be one of them, exactly.
    Literal(&'static [&'static str]),
    /// `float`, with `gt=0` or `ge=0` when set (the confirm form's lengths).
    Float {
        gt0: bool,
        ge0: bool,
    },
    /// `list[X]`, with `max_length` in items.
    List(&'static Kind, Option<usize>),
    /// `dict[str, X]`.
    Dict(&'static Kind),
    /// `dict`: any object, as it came.
    AnyDict,
    /// A nested model, read as FastAPI reads a body (`from_attributes`).
    Model(&'static [Field]),
    /// An `after` field validator over a kind: run only on a value the kind accepted.
    After(&'static Kind, After),
}

/// A field validator: the value it returns, or `Err(Some(text))` for its `ValueError` (pydantic's
/// `value_error` item), `Err(None)` for anything this model does not hold (Python's).
pub type After = fn(Val) -> Result<Val, Option<String>>;

/// A field's default. `Null` is `X | None = None`: the field also takes an explicit `null`.
#[derive(Clone, Copy)]
pub enum Default {
    Required,
    Null,
    Str(&'static str),
    Bool(bool),
    Int(i64),
    /// `= []`.
    EmptyList,
}

pub struct Field {
    pub name: &'static str,
    pub kind: Kind,
    pub default: Default,
}

pub enum BodySpec {
    Absent,
    /// One `BaseModel` parameter: the body is the model.
    Model(&'static [Field]),
    /// One `Model | None = None` parameter: no body (or `null`) is None, otherwise the model.
    OptionalModel(&'static [Field]),
    /// `Body(embed=True)` parameters: the body is an object holding them.
    Embedded(&'static [Field]),
}

/// What FastAPI validates for one route besides its dependencies. `path` lists a dependency's
/// path parameters first (`part_session`'s `sid`), as FastAPI reports them first.
pub struct Spec {
    pub path: &'static [Field],
    pub query: &'static [Field],
    pub body: BodySpec,
}

/// A validated value as the endpoint receives it.
#[derive(Clone, Debug, PartialEq)]
pub enum Val {
    Null,
    Str(String),
    Bool(bool),
    /// The `int`, `None` past `i64` (Python holds it; callers hand such a request to Python),
    /// and its decimal text.
    Int(Option<i64>, String),
    Uuid(uuid::Uuid),
    Float(f64),
    List(Vec<Val>),
    /// A nested model's fields, in declaration order.
    Model(Vec<(&'static str, Val)>),
    Dict(Vec<(String, Val)>),
    /// A value as a validator returned it (or a `dict` as it came).
    Json(Value),
}

impl Val {
    /// The value as `model_dump()` gives it; `None` for one serde does not hold as Python does (an
    /// `int` past 64 bits, a float that is not finite).
    pub fn dumped(&self) -> Option<Value> {
        Some(match self {
            Val::Null => Value::Null,
            Val::Str(s) => json!(s),
            Val::Bool(b) => json!(b),
            Val::Int(n, _) => json!((*n)?),
            Val::Uuid(u) => json!(u.hyphenated().to_string()),
            Val::Float(x) => Value::Number(serde_json::Number::from_f64(*x)?),
            Val::List(items) => Value::Array(items.iter().map(Val::dumped).collect::<Option<_>>()?),
            Val::Model(fields) => Value::Object(
                fields
                    .iter()
                    .map(|(k, v)| Some(((*k).to_owned(), v.dumped()?)))
                    .collect::<Option<_>>()?,
            ),
            Val::Dict(pairs) => Value::Object(
                pairs
                    .iter()
                    .map(|(k, v)| Some((k.clone(), v.dumped()?)))
                    .collect::<Option<_>>()?,
            ),
            Val::Json(v) => v.clone(),
        })
    }
}

#[derive(Debug, Default)]
pub struct Values {
    params: Vec<(&'static str, Val)>,
    body: Vec<(&'static str, Val)>,
}

impl Values {
    fn get(&self, name: &str) -> Option<&Val> {
        self.params
            .iter()
            .chain(&self.body)
            .find(|(n, _)| *n == name)
            .map(|(_, v)| v)
    }

    /// A `str` field; `None` for `null`.
    pub fn str(&self, name: &str) -> Option<&str> {
        match self.get(name) {
            Some(Val::Str(s)) => Some(s),
            _ => None,
        }
    }

    pub fn bool(&self, name: &str) -> bool {
        matches!(self.get(name), Some(Val::Bool(true)))
    }

    /// An `int` field within `i64`; `None` for a larger one.
    pub fn int(&self, name: &str) -> Option<i64> {
        match self.get(name) {
            Some(Val::Int(n, _)) => *n,
            _ => None,
        }
    }

    /// Every `int` field within `i64` (a larger one is Python's to handle).
    pub fn ints_fit(&self) -> bool {
        fn fits(v: &Val) -> bool {
            match v {
                Val::Int(None, _) => false,
                Val::List(items) => items.iter().all(fits),
                Val::Model(fields) => fields.iter().all(|(_, v)| fits(v)),
                Val::Dict(pairs) => pairs.iter().all(|(_, v)| fits(v)),
                _ => true,
            }
        }
        self.params.iter().chain(&self.body).all(|(_, v)| fits(v))
    }

    pub fn uuid(&self, name: &str) -> Option<uuid::Uuid> {
        match self.get(name) {
            Some(Val::Uuid(u)) => Some(*u),
            _ => None,
        }
    }

    /// The body model as `model_dump()` gives it, every field in declaration order; `None` when a
    /// value is one serde does not hold as Python does.
    pub fn body_dumped(&self) -> Option<Map<String, Value>> {
        self.body
            .iter()
            .map(|(k, v)| Some(((*k).to_owned(), v.dumped()?)))
            .collect()
    }
}

/// FastAPI's refusal: its items, and whether it comes before the dependencies (`json_invalid`:
/// the body is parsed before anything else runs).
pub struct Refusal {
    pub items: Vec<Value>,
    pub early: bool,
}

pub enum Checked {
    Valid(Values),
    Refused(Refusal),
    /// An input this model does not hold exactly: Python answers the request.
    Python,
}

fn item(kind: &str, loc: &Value, msg: &str, input: Value, ctx: Option<Value>) -> Value {
    let mut m = Map::new();
    m.insert("type".into(), json!(kind));
    m.insert("loc".into(), loc.clone());
    m.insert("msg".into(), json!(msg));
    m.insert("input".into(), input);
    if let Some(ctx) = ctx {
        m.insert("ctx".into(), ctx);
    }
    Value::Object(m)
}

fn missing(loc: &Value, input: Value) -> Value {
    item("missing", loc, "Field required", input, None)
}

/// The value as `jsonable_encoder` renders it in an item's `input` (keys starting with `_sa`
/// left out, at any depth); `None` for an `int` past 64 bits (serde_json does not hold it).
fn to_json(v: &Py) -> Option<Value> {
    Some(match v {
        Py::None => Value::Null,
        Py::Bool(b) => json!(b),
        Py::Int(t) => match t.parse::<i64>() {
            Ok(n) => json!(n),
            Err(_) => json!(t.parse::<u64>().ok()?),
        },
        Py::Float(x) => Value::Number(serde_json::Number::from_f64(*x)?),
        Py::Str(s) => json!(s),
        Py::Wide(_) => return None,
        Py::List(items) => Value::Array(items.iter().map(to_json).collect::<Option<_>>()?),
        Py::Dict(pairs) => {
            let mut m = Map::new();
            // (`jsonable_encoder(..., sqlalchemy_safe=True)` leaves out every key starting with "_sa")
            for (k, v) in pairs.iter().filter(|(k, _)| !k.starts_with("_sa")) {
                m.insert(k.clone(), to_json(v)?);
            }
            Value::Object(m)
        }
    })
}

/// A field's verdict: the value, the refusal items, or `Err(())` when this model cannot render it.
type Judged = Result<Result<Val, Vec<Value>>, ()>;

fn refuse(kind: &str, loc: &Value, msg: &str, input: &Py, ctx: Option<Value>) -> Judged {
    Ok(Err(vec![item(
        kind,
        loc,
        msg,
        to_json(input).ok_or(())?,
        ctx,
    )]))
}

/// An accepted `int` (`None` past i64, and its decimal text), or a refusal's type and message.
type LaxInt = Result<(Option<i64>, String), (&'static str, &'static str)>;

/// `int` in lax python mode; `Err(())` where this model stops. A str is trimmed of Unicode white
/// space, then must be ASCII digits with single `_` between digits, an optional sign, and
/// optionally `.` and zeros; a str outside that made of digits, signs, `.` and `_` alone is left
/// to Python (see below), any other is refused.
fn lax_int(input: &Py) -> Result<LaxInt, ()> {
    const PARSING: (&str, &str) = (
        "int_parsing",
        "Input should be a valid integer, unable to parse string as an integer",
    );
    let from_digits = |negative: bool, digits: &str| {
        let digits = digits.trim_start_matches('0');
        let text = match (digits.is_empty(), negative) {
            (true, _) => "0".to_owned(),
            (false, true) => format!("-{digits}"),
            (false, false) => digits.to_owned(),
        };
        (text.parse::<i64>().ok(), text)
    };
    Ok(match input {
        Py::Bool(b) => Ok((Some(i64::from(*b)), i64::from(*b).to_string())),
        Py::Int(t) => Ok((t.parse().ok(), t.clone())),
        Py::Float(x) => {
            const LIMIT: f64 = 9_223_372_036_854_775_808.0; // 2^63
            if !x.is_finite() {
                return Err(());
            } else if x.fract() != 0.0 {
                Err((
                    "int_from_float",
                    "Input should be a valid integer, got a number with a fractional part",
                ))
            } else if *x >= LIMIT || *x <= -LIMIT {
                Err((
                    "int_parsing_size",
                    "Unable to parse input string as an integer, exceeded maximum size",
                ))
            } else {
                // integral and inside i64: the cast is exact
                let n = *x as i64;
                Ok((Some(n), n.to_string()))
            }
        }
        Py::Wide(_) => return Err(()),
        Py::Str(s) => {
            let t = s.trim();
            // near Python's 4300-digit limit the size rules are not modelled
            if t.len() > 4000 {
                return Err(());
            }
            let (negative, rest) = match t.as_bytes().first() {
                Some(b'-') => (true, &t[1..]),
                Some(b'+') => (false, &t[1..]),
                _ => (false, t),
            };
            let whole = match rest.split_once('.') {
                Some((w, zeros)) if !zeros.is_empty() && zeros.bytes().all(|b| b == b'0') => w,
                Some(_) => return Ok(Err(PARSING)),
                None => rest,
            };
            let b = whole.as_bytes();
            let grouped = !b.is_empty()
                && b[0].is_ascii_digit()
                && b[b.len() - 1].is_ascii_digit()
                && b.iter().all(|c| c.is_ascii_digit() || *c == b'_')
                && !whole.contains("__");
            let plain = |c: char| c.is_ascii_digit() || matches!(c, '+' | '-' | '.' | '_');
            if grouped {
                Ok(from_digits(negative, &whole.replace('_', "")))
            } else if t.is_empty() || !t.chars().all(plain) {
                Err(PARSING)
            } else if t.contains('_') || t[1..].contains(['+', '-']) {
                // pydantic-core strips leading zeros and underscores before a sign of its own
                // (`"0-5"` is -5, `"0__5"` is 5): not modelled
                return Err(());
            } else {
                Err(PARSING)
            }
        }
        Py::None | Py::List(_) | Py::Dict(_) => {
            Err(("int_type", "Input should be a valid integer"))
        }
    })
}

/// `n` against a bound: the int is `(Some(i64), _)` or a larger one whose sign decides.
fn cmp_int(n: &(Option<i64>, String), bound: i64) -> std::cmp::Ordering {
    match n.0 {
        Some(v) => v.cmp(&bound),
        None if n.1.starts_with('-') => std::cmp::Ordering::Less,
        None => std::cmp::Ordering::Greater,
    }
}

fn judge(f: &Field, input: &Py, loc: &Value) -> Judged {
    if matches!(f.default, Default::Null) && *input == Py::None {
        return Ok(Ok(Val::Null));
    }
    judge_kind(&f.kind, input, loc)
}

fn judge_kind(kind: &Kind, input: &Py, loc: &Value) -> Judged {
    match *kind {
        Kind::Literal(options) => {
            if let Py::Str(s) = input
                && options.contains(&s.as_str())
            {
                return Ok(Ok(Val::Str(s.clone())));
            }
            // pydantic-core's `expected`: each option's repr, the last joined with "or"
            let reprs: Vec<String> = options.iter().map(|o| format!("'{o}'")).collect();
            let expected = match reprs.split_last() {
                Some((last, [])) => last.clone(),
                Some((last, rest)) => format!("{} or {last}", rest.join(", ")),
                None => String::new(),
            };
            refuse(
                "literal_error",
                loc,
                &format!("Input should be {expected}"),
                input,
                Some(json!({ "expected": expected })),
            )
        }
        Kind::Str { min, max } => {
            let Py::Str(s) = input else {
                return refuse(
                    "string_type",
                    loc,
                    "Input should be a valid string",
                    input,
                    None,
                );
            };
            let n = s.chars().count();
            let plural = |k: usize| if k == 1 { "" } else { "s" };
            if n < min {
                return refuse(
                    "string_too_short",
                    loc,
                    &format!("String should have at least {min} character{}", plural(min)),
                    input,
                    Some(json!({ "min_length": min })),
                );
            }
            if let Some(max) = max.filter(|&m| n > m) {
                return refuse(
                    "string_too_long",
                    loc,
                    &format!("String should have at most {max} character{}", plural(max)),
                    input,
                    Some(json!({ "max_length": max })),
                );
            }
            Ok(Ok(Val::Str(s.clone())))
        }
        Kind::Bool => {
            const TYPE: (&str, &str) = ("bool_type", "Input should be a valid boolean");
            const PARSING: (&str, &str) = (
                "bool_parsing",
                "Input should be a valid boolean, unable to interpret input",
            );
            let got = match input {
                Py::Bool(b) => Ok(*b),
                Py::Int(t) => match t.as_str() {
                    "0" => Ok(false),
                    "1" => Ok(true),
                    t if t.parse::<i64>().is_ok() => Err(PARSING),
                    _ => Err(TYPE),
                },
                Py::Float(x) => {
                    if *x == 0.0 {
                        Ok(false)
                    } else if *x == 1.0 {
                        Ok(true)
                    } else if x.fract() == 0.0 && x.abs() < 9_223_372_036_854_775_808.0 {
                        Err(PARSING)
                    } else {
                        Err(TYPE)
                    }
                }
                Py::Str(s) => {
                    let s = s.to_ascii_lowercase();
                    match s.as_str() {
                        "0" | "off" | "f" | "false" | "n" | "no" => Ok(false),
                        "1" | "on" | "t" | "true" | "y" | "yes" => Ok(true),
                        _ => Err(PARSING),
                    }
                }
                Py::Wide(_) => return Err(()),
                Py::None | Py::List(_) | Py::Dict(_) => Err(TYPE),
            };
            match got {
                Ok(b) => Ok(Ok(Val::Bool(b))),
                Err((kind, msg)) => refuse(kind, loc, msg, input, None),
            }
        }
        Kind::Int { gt, ge, le } => {
            let n = match lax_int(input)? {
                Ok(n) => n,
                Err((kind, msg)) => return refuse(kind, loc, msg, input, None),
            };
            use std::cmp::Ordering::{Greater, Less};
            if let Some(le) = le.filter(|&b| cmp_int(&n, b) == Greater) {
                return refuse(
                    "less_than_equal",
                    loc,
                    &format!("Input should be less than or equal to {le}"),
                    input,
                    Some(json!({ "le": le })),
                );
            }
            if let Some(ge) = ge.filter(|&b| cmp_int(&n, b) == Less) {
                return refuse(
                    "greater_than_equal",
                    loc,
                    &format!("Input should be greater than or equal to {ge}"),
                    input,
                    Some(json!({ "ge": ge })),
                );
            }
            if let Some(gt) = gt.filter(|&b| cmp_int(&n, b) != Greater) {
                return refuse(
                    "greater_than",
                    loc,
                    &format!("Input should be greater than {gt}"),
                    input,
                    Some(json!({ "gt": gt })),
                );
            }
            Ok(Ok(Val::Int(n.0, n.1)))
        }
        Kind::Uuid => match input {
            Py::Str(s) => match parse_uuid_1_16(s) {
                Ok(u) => Ok(Ok(Val::Uuid(u))),
                Err(e) => Ok(Err(vec![uuid_item(loc.clone(), json!(s), &e)])),
            },
            _ => refuse(
                "uuid_type",
                loc,
                "UUID input should be a string, bytes or UUID object",
                input,
                None,
            ),
        },
        Kind::Float { gt0, ge0 } => {
            let x = match lax_float(input)? {
                Ok(x) => x,
                Err((kind, msg)) => return refuse(kind, loc, msg, input, None),
            };
            // (`not x > 0`: a NaN fails the bound too)
            if gt0 && x.partial_cmp(&0.0) != Some(std::cmp::Ordering::Greater) {
                let ctx = json!({ "gt": 0.0 });
                return refuse(
                    "greater_than",
                    loc,
                    "Input should be greater than 0",
                    input,
                    Some(ctx),
                );
            }
            if ge0
                && !matches!(
                    x.partial_cmp(&0.0),
                    Some(std::cmp::Ordering::Greater | std::cmp::Ordering::Equal)
                )
            {
                let ctx = json!({ "ge": 0.0 });
                let msg = "Input should be greater than or equal to 0";
                return refuse("greater_than_equal", loc, msg, input, Some(ctx));
            }
            Ok(Ok(Val::Float(x)))
        }
        Kind::List(each, most) => {
            let Py::List(items) = input else {
                return refuse(
                    "list_type",
                    loc,
                    "Input should be a valid list",
                    input,
                    None,
                );
            };
            let (mut out, mut errors) = (Vec::new(), Vec::new());
            for (i, x) in items.iter().enumerate() {
                match judge_kind(each, x, &at(loc, json!(i)))? {
                    Ok(v) => out.push(v),
                    Err(e) => errors.extend(e),
                }
                // pydantic-core counts each item judged, refused or not, and stops at the first one
                // past `max_length` with that error alone
                if let Some(most) = most.filter(|&m| i + 1 > m) {
                    let n = items.len();
                    let s = if most == 1 { "" } else { "s" };
                    let msg = format!(
                        "List should have at most {most} item{s} after validation, not {n}"
                    );
                    let ctx =
                        json!({ "field_type": "List", "max_length": most, "actual_length": n });
                    return refuse("too_long", loc, &msg, input, Some(ctx));
                }
            }
            Ok(if errors.is_empty() {
                Ok(Val::List(out))
            } else {
                Err(errors)
            })
        }
        Kind::Dict(each) => {
            let Py::Dict(pairs) = input else {
                return refuse(
                    "dict_type",
                    loc,
                    "Input should be a valid dictionary",
                    input,
                    None,
                );
            };
            let (mut out, mut errors) = (Vec::new(), Vec::new());
            for (k, x) in pairs {
                match judge_kind(each, x, &at(loc, json!(k)))? {
                    Ok(v) => out.push((k.clone(), v)),
                    Err(e) => errors.extend(e),
                }
            }
            Ok(if errors.is_empty() {
                Ok(Val::Dict(out))
            } else {
                Err(errors)
            })
        }
        Kind::AnyDict => match input {
            Py::Dict(_) => Ok(Ok(Val::Json(to_json(input).ok_or(())?))),
            _ => refuse(
                "dict_type",
                loc,
                "Input should be a valid dictionary",
                input,
                None,
            ),
        },
        Kind::Model(fields) => {
            let Py::Dict(pairs) = input else {
                let msg = "Input should be a valid dictionary or object to extract fields from";
                return refuse("model_attributes_type", loc, msg, input, None);
            };
            let (mut out, mut errors) = (Vec::new(), Vec::new());
            for f in fields {
                let here = at(loc, json!(f.name));
                let judged = match pairs.iter().find(|(k, _)| k == f.name) {
                    Some((_, v)) => judge(f, v, &here)?,
                    None => match default_of(f.default) {
                        Some(v) => Ok(v),
                        None => Err(vec![missing(&here, to_json(input).ok_or(())?)]),
                    },
                };
                match judged {
                    Ok(v) => out.push((f.name, v)),
                    Err(e) => errors.extend(e),
                }
            }
            Ok(if errors.is_empty() {
                Ok(Val::Model(out))
            } else {
                Err(errors)
            })
        }
        Kind::After(inner, check) => match judge_kind(inner, input, loc)? {
            Ok(v) => match check(v) {
                Ok(v) => Ok(Ok(v)),
                Err(Some(text)) => {
                    // `jsonable_encoder` renders the exception in `ctx` as `{}`
                    let msg = format!("Value error, {text}");
                    refuse(
                        "value_error",
                        loc,
                        &msg,
                        input,
                        Some(json!({ "error": {} })),
                    )
                }
                Err(None) => Err(()),
            },
            Err(e) => Ok(Err(e)),
        },
    }
}

/// `loc` with one more step.
fn at(loc: &Value, step: Value) -> Value {
    let mut out = loc.as_array().cloned().unwrap_or_default();
    out.push(step);
    Value::Array(out)
}

/// A float, or a refusal's type and message.
type LaxFloat = Result<f64, (&'static str, &'static str)>;

/// `float` in lax python mode (pydantic-core 2.33.2): a float as it is, a bool as 0.0 / 1.0, an int
/// as `float(int)` does (correctly rounded; one past the float range is `float_type`, as
/// `PyFloat_AsDouble`'s OverflowError is), and a str as `str_as_float` reads it: Rust's own `f64`
/// parse of the str trimmed of white space, else of the untrimmed str with single `_` between
/// characters taken out. `inf` and `nan` are accepted (`allow_inf_nan`).
fn lax_float(input: &Py) -> Result<LaxFloat, ()> {
    const TYPE: (&str, &str) = ("float_type", "Input should be a valid number");
    const PARSING: (&str, &str) = (
        "float_parsing",
        "Input should be a valid number, unable to parse string as a number",
    );
    Ok(match input {
        Py::Float(x) => Ok(*x),
        Py::Bool(b) => Ok(if *b { 1.0 } else { 0.0 }),
        Py::Int(t) => match t.parse::<f64>() {
            Ok(x) if x.is_finite() => Ok(x),
            _ => Err(TYPE),
        },
        Py::Str(s) => match s.trim().parse::<f64>() {
            Ok(x) => Ok(x),
            Err(_) => match strip_underscores(s).and_then(|t| t.parse::<f64>().ok()) {
                Some(x) => Ok(x),
                None => Err(PARSING),
            },
        },
        Py::Wide(_) => return Err(()),
        Py::None | Py::List(_) | Py::Dict(_) => Err(TYPE),
    })
}

/// pydantic-core's `strip_underscores`: no `_` first or last, none doubled, each taken out.
fn strip_underscores(s: &str) -> Option<String> {
    if s.starts_with('_') || s.ends_with('_') || s.contains("__") {
        return None;
    }
    Some(s.replace('_', ""))
}

fn default_of(d: Default) -> Option<Val> {
    match d {
        Default::Required => None,
        Default::Null => Some(Val::Null),
        Default::Str(s) => Some(Val::Str(s.to_owned())),
        Default::Bool(b) => Some(Val::Bool(b)),
        Default::Int(n) => Some(Val::Int(Some(n), n.to_string())),
        Default::EmptyList => Some(Val::List(Vec::new())),
    }
}

/// Starlette's `QueryParams`: `parse_qsl(query.decode("latin-1"), keep_blank_values=True)`, each
/// name and value `unquote_plus`ed (UTF-8, `errors="replace"`). `None` for raw non-ASCII bytes.
pub(crate) fn query_params(query: Option<&str>) -> Option<Vec<(String, String)>> {
    let q = query.unwrap_or("");
    if !q.is_ascii() {
        return None;
    }
    let unquote_plus = |s: &str| {
        let b = s.as_bytes();
        let mut out = Vec::with_capacity(b.len());
        let mut i = 0;
        while i < b.len() {
            let hex = |at: usize| b.get(at).and_then(|c| char::from(*c).to_digit(16));
            match (b[i], hex(i + 1), hex(i + 2)) {
                (b'%', Some(h), Some(l)) => {
                    out.push((h * 16 + l) as u8);
                    i += 3;
                }
                (b'+', _, _) => {
                    out.push(b' ');
                    i += 1;
                }
                (c, _, _) => {
                    out.push(c);
                    i += 1;
                }
            }
        }
        String::from_utf8_lossy(&out).into_owned()
    };
    Some(
        q.split('&')
            .filter(|p| !p.is_empty())
            .map(|p| {
                let (k, v) = p.split_once('=').unwrap_or((p, ""));
                (unquote_plus(k), unquote_plus(v))
            })
            .collect(),
    )
}

/// `email.message.Message.get_content_type()` names JSON (`application/json`, `application/*+json`).
fn json_content(content_type: &str) -> bool {
    let ctype = content_type
        .split(';')
        .next()
        .unwrap_or("")
        .trim_matches([' ', '\t'])
        .to_ascii_lowercase();
    match ctype.split_once('/') {
        Some((main, sub)) if !sub.contains('/') => {
            main == "application" && (sub == "json" || sub.ends_with("+json"))
        }
        _ => false,
    }
}

/// The route's parameters (`params`: the path's, percent-decoded), query string and body judged
/// as FastAPI judges them.
pub fn check(
    spec: &Spec,
    params: &HashMap<String, String>,
    query: Option<&str>,
    content_type: Option<&str>,
    body: &[u8],
) -> Checked {
    match judge_all(spec, params, query, content_type, body) {
        Ok(checked) => checked,
        Err(()) => Checked::Python,
    }
}

fn judge_all(
    spec: &Spec,
    params: &HashMap<String, String>,
    query: Option<&str>,
    content_type: Option<&str>,
    body: &[u8],
) -> Result<Checked, ()> {
    // the body is read and parsed before the dependencies run
    let doc = match spec.body {
        BodySpec::Absent => None,
        _ if body.is_empty() => None,
        _ => match content_type {
            Some(ct) if json_content(ct) => match py_json::loads(body) {
                Loaded::Value(Py::None) => None,
                Loaded::Value(v) => Some(v),
                Loaded::Invalid { msg, pos } => {
                    let loc = json!(["body", pos]);
                    let ctx = json!({ "error": msg });
                    return Ok(Checked::Refused(Refusal {
                        items: vec![item(
                            "json_invalid",
                            &loc,
                            "JSON decode error",
                            json!({}),
                            Some(ctx),
                        )],
                        early: true,
                    }));
                }
                Loaded::Python => return Err(()),
            },
            // no content type, or another one: FastAPI hands the raw bytes on
            _ => return Err(()),
        },
    };
    let mut values = Values::default();
    let mut items = Vec::new();
    fn take(
        (values, items): (&mut Values, &mut Vec<Value>),
        judged: Judged,
        name: &'static str,
        into_body: bool,
    ) -> Result<(), ()> {
        match judged? {
            Ok(v) if into_body => values.body.push((name, v)),
            Ok(v) => values.params.push((name, v)),
            Err(i) => items.extend(i),
        }
        Ok(())
    }
    for f in spec.path {
        let raw = params.get(f.name).ok_or(())?;
        take(
            (&mut values, &mut items),
            judge(f, &Py::Str(raw.clone()), &json!(["path", f.name])),
            f.name,
            false,
        )?;
    }
    let pairs = query_params(query).ok_or(())?;
    for f in spec.query {
        let loc = json!(["query", f.name]);
        // `QueryParams.get`: the last value of a repeated name
        let judged = match pairs.iter().rev().find(|(k, _)| k == f.name) {
            Some((_, v)) => judge(f, &Py::Str(v.clone()), &loc),
            None => Ok(default_of(f.default).ok_or_else(|| vec![missing(&loc, Value::Null)])),
        };
        take((&mut values, &mut items), judged, f.name, false)?;
    }
    match (&spec.body, &doc) {
        (BodySpec::Absent, _) | (BodySpec::OptionalModel(_), None) => {}
        (BodySpec::Model(_), None) => items.push(missing(&json!(["body"]), Value::Null)),
        (BodySpec::Model(fields) | BodySpec::OptionalModel(fields), Some(Py::Dict(pairs))) => {
            for f in *fields {
                let loc = json!(["body", f.name]);
                let judged = match pairs.iter().find(|(k, _)| k == f.name) {
                    Some((_, v)) => judge(f, v, &loc),
                    None => match default_of(f.default) {
                        Some(v) => Ok(Ok(v)),
                        None => Ok(Err(vec![missing(
                            &loc,
                            to_json(doc.as_ref().ok_or(())?).ok_or(())?,
                        )])),
                    },
                };
                take((&mut values, &mut items), judged, f.name, true)?;
            }
        }
        (BodySpec::Model(_) | BodySpec::OptionalModel(_), Some(other)) => items.push(item(
            "model_attributes_type",
            &json!(["body"]),
            "Input should be a valid dictionary or object to extract fields from",
            to_json(other).ok_or(())?,
            None,
        )),
        (BodySpec::Embedded(fields), _) => {
            for f in *fields {
                let loc = json!(["body", f.name]);
                // a value that is not an object has no fields: each is missing; an absent or
                // null one takes its default
                let found = match &doc {
                    None => None,
                    Some(Py::Dict(pairs)) => pairs
                        .iter()
                        .find(|(k, _)| k == f.name)
                        .map(|(_, v)| v)
                        .filter(|v| **v != Py::None),
                    Some(_) => {
                        items.push(missing(&loc, Value::Null));
                        continue;
                    }
                };
                let judged = match found {
                    Some(v) => judge(f, v, &loc),
                    None => {
                        Ok(default_of(f.default).ok_or_else(|| vec![missing(&loc, Value::Null)]))
                    }
                };
                take((&mut values, &mut items), judged, f.name, false)?;
            }
        }
    }
    Ok(if items.is_empty() {
        Checked::Valid(values)
    } else {
        Checked::Refused(Refusal {
            items,
            early: false,
        })
    })
}

/// A path spelled with escapes, on a route with path parameters: Python's server decodes the whole
/// path before routing (`%2F` is a separator there) and replaces bytes that are not UTF-8, so such
/// a request is left to it.
fn escaped_path(spec: &Spec, path: &str) -> bool {
    !spec.path.is_empty() && path.contains('%')
}

/// `check` over a request: its body is read (up to 16 MiB; past it the glue's 413) and put back,
/// so the request can still go to Python.
pub async fn check_request(
    req: Request,
    spec: &Spec,
    params: &HashMap<String, String>,
) -> Result<(Request, Checked), Response> {
    let judge = |parts: &axum::http::request::Parts, bytes: &[u8]| match parts
        .headers
        .get("content-type")
        .map(|v| v.to_str())
    {
        _ if escaped_path(spec, parts.uri.path()) => Checked::Python,
        Some(Err(_)) => Checked::Python,
        ct => check(
            spec,
            params,
            parts.uri.query(),
            ct.and_then(Result::ok),
            bytes,
        ),
    };
    let (parts, body) = req.into_parts();
    if matches!(spec.body, BodySpec::Absent) {
        // FastAPI never reads the body here: it goes on untouched
        let checked = judge(&parts, &[]);
        return Ok((Request::from_parts(parts, body), checked));
    }
    let bytes = axum::body::to_bytes(body, 16 * 1024 * 1024)
        .await
        .map_err(|_| {
            crate::python_api::json(
                StatusCode::PAYLOAD_TOO_LARGE,
                &json!({ "detail": "body too large" }),
            )
        })?;
    let checked = judge(&parts, &bytes);
    let req = Request::from_parts(parts, axum::body::Body::from(bytes));
    Ok((req, checked))
}

/// A refusal behind the owner credential: counted, then a `json_invalid` answers at once; any
/// other waits for the credential, whose own refusal wins.
pub async fn refused_behind_owner(req: Request, refusal: Refusal) -> Response {
    if refusal.early {
        return refused_counted(req, refusal.items).await;
    }
    refused_for_owner(req, refusal.items).await
}

async fn to_python(req: Request) -> Response {
    match crate::python_api::original() {
        Some(o) => crate::original::proxy(axum::extract::State(o), req).await,
        None => crate::python_api::json(
            StatusCode::SERVICE_UNAVAILABLE,
            &json!({ "detail": "the original is not running" }),
        ),
    }
}

/// The route's validated values (`spec(route)`), decided before anything is counted, for a route
/// behind the owner credential; `Err` the answer otherwise: the 422 (counted, after the
/// credential unless it is `json_invalid`), or Python's for what this model leaves to it, an
/// `int` past 64 bits, or a credential only Python reads.
pub async fn values_for_owner(
    route: &str,
    req: Request,
    params: &HashMap<String, String>,
) -> Result<(Request, Values), Response> {
    let Some(spec) = spec(route) else {
        return Err(to_python(req).await);
    };
    let (req, checked) = check_request(req, spec, params).await?;
    if crate::auth::left_to_python(req.headers()) {
        return Err(to_python(req).await);
    }
    match checked {
        Checked::Valid(v) if v.ints_fit() => Ok((req, v)),
        Checked::Refused(r) => Err(refused_behind_owner(req, r).await),
        _ => Err(to_python(req).await),
    }
}

/// Counted, then the 422 (no dependency comes first: `json_invalid`, or a route without one).
pub async fn refused_counted(req: Request, items: Vec<Value>) -> Response {
    let counted = crate::rate_limit::plan(&req);
    drop(req);
    if let Some(limited) = crate::rate_limit::enforce(counted).await {
        return limited;
    }
    refused(items)
}

// ---------------------------------------------------------------------------------------------
// The routes whose own parameters the front door judges: each route's signature and its
// pydantic model, field for field (`api/v1/*.py`).
// ---------------------------------------------------------------------------------------------

const fn field(name: &'static str, kind: Kind, default: Default) -> Field {
    Field {
        name,
        kind,
        default,
    }
}

const TEXT: Kind = Kind::Str { min: 0, max: None };
const fn text(min: usize, max: usize) -> Kind {
    Kind::Str {
        min,
        max: Some(max),
    }
}
const INT: Kind = Kind::Int {
    gt: None,
    ge: None,
    le: None,
};
const fn int_query(name: &'static str, default: i64) -> Field {
    field(name, INT, Default::Int(default))
}
const CURSOR: Field = field("cursor", TEXT, Default::Null);
const NO_PATH: &[Field] = &[];
const NO_QUERY: &[Field] = &[];

const fn query(query: &'static [Field]) -> Spec {
    Spec {
        path: NO_PATH,
        query,
        body: BodySpec::Absent,
    }
}
const fn model(path: &'static [Field], fields: &'static [Field]) -> Spec {
    Spec {
        path,
        query: NO_QUERY,
        body: BodySpec::Model(fields),
    }
}

const PAGE: &[Field] = &[int_query("limit", 25), CURSOR];
const ORGANIZATION_PATH: &[Field] = &[field("organization_id", TEXT, Default::Required)];
const JOB_PATH: &[Field] = &[field("job_id", TEXT, Default::Required)];
const PLAN: &[Field] = &[field("plan", TEXT, Default::Required)];

// ---- `ConfirmIn` (api/v1/geometry.py), with `ConfirmedOpening` and `OpeningEdit` and their field validators

const FLOAT: Kind = Kind::Float {
    gt0: false,
    ge0: false,
};
const FLOATS: Kind = Kind::List(&FLOAT, None);
const ROLE: Kind = Kind::Literal(&["inlet", "outlet", "not_an_opening"]);

/// `confirm_scale.positive_size` (ConfirmedOpening._a_positive_size).
fn positive_size(v: Val) -> Result<Val, Option<String>> {
    let Val::Float(x) = v else { return Err(None) };
    match confirm_scale_rs::port::positive_size(Some(x)) {
        Ok(Some(y)) => Ok(Val::Float(y)),
        Ok(None) => Ok(Val::Null),
        Err(_) => Err(None),
    }
}

/// `confirm_scale.normal_direction` (ConfirmedOpening._normal_is_a_direction).
fn normal_direction(v: Val) -> Result<Val, Option<String>> {
    let Val::List(items) = v else {
        return Err(None);
    };
    let xs = items
        .iter()
        .map(|x| match x {
            Val::Float(x) => Some(*x),
            _ => None,
        })
        .collect::<Option<Vec<f64>>>()
        .ok_or(None)?;
    match confirm_scale_rs::port::normal_direction(Some(xs)) {
        Ok(Some(ys)) => Ok(Val::List(ys.into_iter().map(Val::Float).collect())),
        Ok(None) => Ok(Val::Null),
        Err(_) => Err(None),
    }
}

/// `confirm_scale.extents_checked` (ConfirmIn._extents_are_positive_lengths): its `ValueError` is the
/// 422's. A margin that is no finite number is left to Python.
fn extents_checked(v: Val) -> Result<Val, Option<String>> {
    let Val::Dict(pairs) = v else {
        return Err(None);
    };
    let mut m = Map::new();
    for (k, x) in pairs {
        let Val::Float(x) = x else { return Err(None) };
        m.insert(
            k,
            Value::Number(serde_json::Number::from_f64(x).ok_or(None)?),
        );
    }
    match confirm_scale_rs::port::extents_checked(Some(Value::Object(m))) {
        Ok(Some(got)) => Ok(Val::Json(got)),
        Ok(None) => Ok(Val::Null),
        Err(e) => Err(e.strip_prefix("ValueError: ").map(str::to_owned)),
    }
}

/// `OpeningEdit._measured_only`: the place as numbers and short words, nothing else; one with no
/// centre is its `ValueError`.
fn measured_only(v: Val) -> Result<Val, Option<String>> {
    let Val::Json(Value::Object(m)) = v else {
        return Err(None);
    };
    // `isinstance(x, int | float) and not isinstance(x, bool) and math.isfinite(x)` (serde holds no
    // float that is not finite; an int past 64 bits never reaches here)
    let fine = |x: &Value| x.as_f64().is_some_and(f64::is_finite);
    let mut out = Map::new();
    for k in ["shape", "kind"] {
        if let Some(Value::String(s)) = m.get(k) {
            out.insert(k.into(), json!(s.chars().take(20).collect::<String>()));
        }
    }
    for k in [
        "diameter_mm",
        "width_mm",
        "height_mm",
        "inner_diameter_mm",
        "flow_area_mm2",
    ] {
        if let Some(x) = m.get(k).filter(|x| fine(x) && x.as_f64() > Some(0.0)) {
            out.insert(k.into(), x.clone());
        }
    }
    for k in ["centroid_m", "centroid_mm", "normal"] {
        if let Some(Value::Array(xs)) = m.get(k)
            && xs.len() == 3
            && xs.iter().all(fine)
        {
            out.insert(
                k.into(),
                json!(xs.iter().filter_map(Value::as_f64).collect::<Vec<_>>()),
            );
        }
    }
    if !out.contains_key("centroid_mm") {
        return Err(Some("an added opening needs its centre".into()));
    }
    Ok(Val::Json(Value::Object(out)))
}

const CONFIRMED_OPENING: &[Field] = &[
    field("id", INT, Default::Required),
    field("name", text(1, 40), Default::Required),
    field("role", ROLE, Default::Required),
    field("centroid_mm", FLOATS, Default::Null),
    field("diameter_mm", FLOAT, Default::Null),
    field("width_mm", FLOAT, Default::Null),
    field("height_mm", FLOAT, Default::Null),
    field(
        "inner_diameter_mm",
        Kind::After(&FLOAT, positive_size),
        Default::Null,
    ),
    field(
        "flow_area_mm2",
        Kind::After(&FLOAT, positive_size),
        Default::Null,
    ),
    field(
        "normal",
        Kind::After(&FLOATS, normal_direction),
        Default::Null,
    ),
];

const OPENING_EDIT: &[Field] = &[
    field(
        "id",
        Kind::Int {
            gt: Some(0),
            ge: None,
            le: None,
        },
        Default::Required,
    ),
    field(
        "name",
        Kind::Str {
            min: 0,
            max: Some(40),
        },
        Default::Null,
    ),
    field("role", ROLE, Default::Null),
    field("gone", Kind::Bool, Default::Bool(false)),
    field(
        "add",
        Kind::After(&Kind::AnyDict, measured_only),
        Default::Null,
    ),
];

const fn said(name: &'static str) -> Field {
    field(name, TEXT, Default::Str(""))
}
const fn no(name: &'static str) -> Field {
    field(name, Kind::Bool, Default::Bool(false))
}
const fn length(name: &'static str, gt0: bool, ge0: bool) -> Field {
    field(name, Kind::Float { gt0, ge0 }, Default::Null)
}

/// `ConfirmIn`, field for field.
pub(crate) const CONFIRM_IN: &[Field] = &[
    field(
        "input_kind",
        Kind::Literal(&[
            "body-surface",
            "fluid-domain",
            "solid-body",
            "solid-assembly",
        ]),
        Default::Null,
    ),
    // (typing's `_tp_cache` keeps `X | None` aliases, and Literal aliases compare equal in any order:
    // contracts/workspace.py makes `Literal["external", "internal"] | None` before the app imports this
    // model, so pydantic reads that one; check_validation.sh catches a change of import order)
    field(
        "flow",
        Kind::Literal(&["external", "internal"]),
        Default::Null,
    ),
    field(
        "detail",
        Kind::Literal(&["draft", "standard", "max"]),
        Default::Null,
    ),
    field(
        "openings",
        Kind::List(&Kind::Model(CONFIRMED_OPENING), None),
        Default::EmptyList,
    ),
    field(
        "opening_edits",
        Kind::List(&Kind::Model(OPENING_EDIT), Some(200)),
        Default::EmptyList,
    ),
    field("seed_point_mm", FLOATS, Default::Null),
    field("size_mm", FLOATS, Default::Null),
    field("part", text(0, 80), Default::Str("")),
    field(
        "flow_axis",
        Kind::Literal(&["+x", "-x", "+y", "-y", "+z", "-z", "unknown"]),
        Default::Null,
    ),
    length("reference_length_mm", true, false),
    no("reference_length_typed"),
    field(
        "extents",
        Kind::After(&Kind::Dict(&FLOAT), extents_checked),
        Default::Null,
    ),
    no("grounded"),
    field("air_region", Kind::Bool, Default::Null),
    said("setup_said"),
    said("check_said"),
    field(
        "up_axis",
        Kind::Literal(&["+z", "-z", "+y", "-y", "+x", "-x"]),
        Default::Null,
    ),
    length("scale_to_m", true, false),
    field(
        "unit",
        Kind::Literal(&["mm", "cm", "m", "in"]),
        Default::Null,
    ),
    no("unit_fixed"),
    said("unit_fixed_reason"),
    field("regions", Kind::List(&TEXT, None), Default::Null),
    said("openings_reason"),
    said("check_mode"),
    field("bodies", INT, Default::Null),
    said("clean_summary"),
    said("parts_summary"),
    said("joints_summary"),
    no("parts_apart"),
    no("joined_by_rule"),
    said("gap_summary"),
    said("fea_mesh_as"),
    said("fea_mesh_as_picked"),
    said("mesh_as_summary"),
    said("fea_mix_summary"),
    length("fea_shell_thickness_mm", false, false),
    length("close_leaks_mm", false, true),
    said("leaks_summary"),
    field(
        "repair_goal",
        Kind::Literal(&["meshing", "standalone", "off"]),
        Default::Null,
    ),
    no("repair_auto_accept"),
    no("amend"),
];

/// A model built again from Python values (`Model(**plain)`, as a handler does after `model_dump()`):
/// the fields as `model_dump()` gives them, or `None` for anything but a model built exactly as here
/// (Python raises, or holds a value serde does not).
pub(crate) fn model_again(
    fields: &'static [Field],
    plain: &Map<String, Value>,
) -> Option<Map<String, Value>> {
    fn py(v: &Value) -> Option<Py> {
        Some(match v {
            Value::Null => Py::None,
            Value::Bool(b) => Py::Bool(*b),
            Value::Number(n) if n.is_f64() => Py::Float(n.as_f64()?),
            Value::Number(n) => Py::Int(n.to_string()),
            Value::String(s) => Py::Str(s.clone()),
            Value::Array(items) => Py::List(items.iter().map(py).collect::<Option<_>>()?),
            Value::Object(m) => Py::Dict(
                m.iter()
                    .map(|(k, v)| Some((k.clone(), py(v)?)))
                    .collect::<Option<_>>()?,
            ),
        })
    }
    match judge_kind(
        &Kind::Model(fields),
        &py(&Value::Object(plain.clone()))?,
        &json!([]),
    ) {
        Ok(Ok(v)) => match v.dumped()? {
            Value::Object(m) => Some(m),
            _ => None,
        },
        _ => None,
    }
}

const SPECS: &[(&str, Spec)] = &[
    (
        "POST /api/v1/geometry/{session_id}/check/confirm",
        model(
            &[field("session_id", Kind::Uuid, Default::Required)],
            CONFIRM_IN,
        ),
    ),
    (
        "POST /auth/session",
        Spec {
            path: NO_PATH,
            query: NO_QUERY,
            body: BodySpec::Embedded(&[
                field("id_token", TEXT, Default::Str("")),
                field("organization_name", TEXT, Default::Str("")),
            ]),
        },
    ),
    ("GET /api/v1/projects", query(&[int_query("limit", 500)])),
    (
        "POST /api/v1/simulation/{job_id}/cancel",
        Spec {
            path: &[field("job_id", Kind::Uuid, Default::Required)],
            query: NO_QUERY,
            body: BodySpec::OptionalModel(&[field("reason", text(0, 500), Default::Str(""))]),
        },
    ),
    (
        "POST /api/v1/simulation/{job_id}/review/decision",
        Spec {
            path: &[field("job_id", Kind::Uuid, Default::Required)],
            query: NO_QUERY,
            body: BodySpec::Model(&[
                field("item_id", Kind::Uuid, Default::Null),
                field("group_key", TEXT, Default::Null),
                field(
                    "action",
                    Kind::Literal(&["accept", "leave", "redirect", "apply_all"]),
                    Default::Required,
                ),
                field("text", TEXT, Default::Null),
            ]),
        },
    ),
    (
        "POST /api/v1/simulation/{job_id}/review/run",
        Spec {
            path: &[field("job_id", Kind::Uuid, Default::Required)],
            query: NO_QUERY,
            body: BodySpec::Absent,
        },
    ),
    (
        "POST /api/v1/geometry/{session_id}/check/retry",
        Spec {
            path: &[field("session_id", Kind::Uuid, Default::Required)],
            query: NO_QUERY,
            body: BodySpec::OptionalModel(&[field(
                "step",
                Kind::Literal(&["scout", "naming"]),
                Default::Null,
            )]),
        },
    ),
    (
        "PATCH /api/v1/projects/{session_id}",
        model(
            &[field("session_id", Kind::Uuid, Default::Required)],
            &[field("name", TEXT, Default::Str(""))],
        ),
    ),
    ("GET /api/v1/simulation", query(PAGE)),
    ("GET /api/v1/credits/history", query(PAGE)),
    ("GET /api/v1/api-keys", query(PAGE)),
    (
        "GET /api/v1/simulation/{job_id}/signoff.html",
        Spec {
            path: &[field("job_id", Kind::Uuid, Default::Required)],
            query: &[field("check", TEXT, Default::Required)],
            body: BodySpec::Absent,
        },
    ),
    (
        "POST /api/v1/api-keys",
        model(NO_PATH, &[field("name", text(0, 128), Default::Str(""))]),
    ),
    (
        "POST /api/v1/upload/direct",
        model(
            NO_PATH,
            &[
                field("filename", text(1, 1024), Default::Required),
                field(
                    "size_bytes",
                    Kind::Int {
                        gt: None,
                        ge: Some(0),
                        le: None,
                    },
                    Default::Required,
                ),
            ],
        ),
    ),
    (
        // `upload_id: str` (the handler parses it itself), `FinalizeIn`
        "POST /api/v1/upload/direct/{upload_id}/finalize",
        model(
            &[field("upload_id", TEXT, Default::Required)],
            &[field("filename", text(1, 1024), Default::Required)],
        ),
    ),
    (
        "PUT /api/v1/organization/repair-settings",
        model(
            NO_PATH,
            &[field("auto_accept_repairs", Kind::Bool, Default::Required)],
        ),
    ),
    (
        "POST /api/v1/ws/ticket",
        model(NO_PATH, &[field("job_id", TEXT, Default::Required)]),
    ),
    (
        "POST /api/v1/ws/chat-ticket",
        model(NO_PATH, &[field("session_id", TEXT, Default::Required)]),
    ),
    (
        "POST /api/v1/account/erasure",
        Spec {
            path: NO_PATH,
            query: NO_QUERY,
            body: BodySpec::Embedded(&[field("confirm_email", TEXT, Default::Str(""))]),
        },
    ),
    (
        "GET /api/v1/parts/{sid}/builds/{n}/outputs",
        Spec {
            path: &[
                field("sid", Kind::Uuid, Default::Required),
                field("n", INT, Default::Required),
            ],
            query: NO_QUERY,
            body: BodySpec::Absent,
        },
    ),
    (
        "GET /api/v1/parts/{sid}/builds/{n}/histogram",
        Spec {
            path: &[
                field("sid", Kind::Uuid, Default::Required),
                field("n", INT, Default::Required),
            ],
            query: &[field(
                "measure",
                Kind::Str {
                    min: 0,
                    max: Some(64),
                },
                Default::Str("scaled_jacobian"),
            )],
            body: BodySpec::Absent,
        },
    ),
    (
        "GET /api/v1/parts/{sid}/builds/{n}/stage-views/{build_id}/{name}",
        Spec {
            path: &[
                field("sid", Kind::Uuid, Default::Required),
                field("n", INT, Default::Required),
                field("build_id", TEXT, Default::Required),
                field("name", TEXT, Default::Required),
            ],
            query: NO_QUERY,
            body: BodySpec::Absent,
        },
    ),
    (
        "GET /api/v1/parts/{sid}/builds/{n}/quality",
        Spec {
            path: &[
                field("sid", Kind::Uuid, Default::Required),
                field("n", INT, Default::Required),
            ],
            query: &[field(
                "metric",
                Kind::Str {
                    min: 0,
                    max: Some(64),
                },
                Default::Null,
            )],
            body: BodySpec::Absent,
        },
    ),
    (
        "GET /api/v1/parts/{sid}/builds/{n}/details",
        Spec {
            path: &[
                field("sid", Kind::Uuid, Default::Required),
                field("n", INT, Default::Required),
            ],
            query: &[field(
                "vs",
                Kind::Str {
                    min: 0,
                    max: Some(4000),
                },
                Default::Null,
            )],
            body: BodySpec::Absent,
        },
    ),
    (
        "GET /api/v1/parts/{sid}/builds/{n}/graph",
        Spec {
            path: &[
                field("sid", Kind::Uuid, Default::Required),
                field("n", INT, Default::Required),
            ],
            query: NO_QUERY,
            body: BodySpec::Absent,
        },
    ),
    (
        "GET /api/v1/parts/{sid}/builds/{n}/spreads",
        Spec {
            path: &[
                field("sid", Kind::Uuid, Default::Required),
                field("n", INT, Default::Required),
            ],
            query: NO_QUERY,
            body: BodySpec::Absent,
        },
    ),
    (
        "GET /api/v1/parts/{sid}/builds/{n}/surface",
        Spec {
            path: &[
                field("sid", Kind::Uuid, Default::Required),
                field("n", INT, Default::Required),
            ],
            query: NO_QUERY,
            body: BodySpec::Absent,
        },
    ),
    (
        "GET /api/v1/parts/{sid}/builds/{n}/grid-surface",
        Spec {
            path: &[
                field("sid", Kind::Uuid, Default::Required),
                field("n", INT, Default::Required),
            ],
            query: NO_QUERY,
            body: BodySpec::Absent,
        },
    ),
    (
        "GET /api/v1/parts/{sid}/builds/{n}/compare/{name}.png",
        Spec {
            path: &[
                field("sid", Kind::Uuid, Default::Required),
                field("n", INT, Default::Required),
                field("name", TEXT, Default::Required),
            ],
            query: NO_QUERY,
            body: BodySpec::Absent,
        },
    ),
    (
        "GET /api/v1/parts/{sid}/builds/{n}",
        Spec {
            path: &[
                field("sid", Kind::Uuid, Default::Required),
                field("n", INT, Default::Required),
            ],
            query: NO_QUERY,
            body: BodySpec::Absent,
        },
    ),
    (
        "GET /api/v1/parts/{sid}/studies/{study_id}/builds/{build}/pictures/{name}",
        Spec {
            path: &[
                field("sid", Kind::Uuid, Default::Required),
                field("study_id", TEXT, Default::Required),
                field("build", INT, Default::Required),
                field("name", TEXT, Default::Required),
            ],
            query: NO_QUERY,
            body: BodySpec::Absent,
        },
    ),
    (
        "GET /api/v1/admin/repair/queue",
        query(&[
            field("status", TEXT, Default::Str("")),
            field("operator", TEXT, Default::Str("")),
            field("unassigned", Kind::Bool, Default::Bool(false)),
            int_query("limit", 50),
            int_query("offset", 0),
        ]),
    ),
    (
        "POST /api/v1/admin/repair/jobs/{job_id}/assign",
        model(
            JOB_PATH,
            &[
                field("operator", text(0, 256), Default::Str("")),
                field("claim", Kind::Bool, Default::Bool(true)),
                field("holder", text(0, 256), Default::Str("")),
            ],
        ),
    ),
    (
        "POST /api/v1/admin/repair/jobs/{job_id}/decide",
        model(
            JOB_PATH,
            &[
                field("decision", text(1, 32), Default::Required),
                field("actor", text(1, 256), Default::Required),
                field("reason", text(0, 2000), Default::Str("")),
                field("notes", text(0, 4000), Default::Str("")),
                field("strategy", text(0, 32), Default::Str("")),
            ],
        ),
    ),
    (
        "GET /api/v1/admin/ops/activity",
        query(&[int_query("limit", 50)]),
    ),
    (
        "GET /api/v1/admin/ops/organizations",
        query(&[int_query("limit", 250)]),
    ),
    (
        "GET /api/v1/admin/ops/jobs/{job_id}/run-log",
        Spec {
            path: JOB_PATH,
            query: &[int_query("after", 0), int_query("limit", 500)],
            body: BodySpec::Absent,
        },
    ),
    (
        "POST /api/v1/admin/ops/organizations/{organization_id}/credit-grants",
        model(
            ORGANIZATION_PATH,
            &[
                field(
                    "amount",
                    Kind::Int {
                        gt: Some(0),
                        ge: None,
                        le: Some(10_000_000),
                    },
                    Default::Required,
                ),
                field("operation_id", Kind::Uuid, Default::Required),
                field("reason", text(1, 128), Default::Required),
            ],
        ),
    ),
    (
        "POST /api/v1/admin/ops/organizations/{organization_id}/manual-plan",
        model(
            ORGANIZATION_PATH,
            &[field("plan", text(0, 64), Default::Required)],
        ),
    ),
    (
        "GET /api/v1/admin/billing/organizations",
        query(&[int_query("limit", 100)]),
    ),
    (
        "GET /api/v1/admin/billing/usage",
        query(&[int_query("months", 6)]),
    ),
    (
        "GET /api/v1/admin/billing/organizations/{organization_id}/ledger",
        Spec {
            path: ORGANIZATION_PATH,
            query: &[int_query("limit", 50)],
            body: BodySpec::Absent,
        },
    ),
    (
        "GET /api/v1/admin/billing/organizations/{organization_id}/invoices",
        Spec {
            path: ORGANIZATION_PATH,
            query: &[int_query("limit", 10)],
            body: BodySpec::Absent,
        },
    ),
    (
        "POST /api/v1/admin/billing/organizations/{organization_id}/invoices",
        model(
            ORGANIZATION_PATH,
            &[
                field(
                    "amount",
                    Kind::Int {
                        gt: Some(0),
                        ge: None,
                        le: None,
                    },
                    Default::Required,
                ),
                field("currency", text(0, 3), Default::Str("usd")),
                field("description", text(0, 256), Default::Required),
                field(
                    "days_until_due",
                    Kind::Int {
                        gt: None,
                        ge: Some(1),
                        le: Some(365),
                    },
                    Default::Int(30),
                ),
                field("operation_id", Kind::Uuid, Default::Null),
            ],
        ),
    ),
    (
        "POST /api/v1/admin/billing/meter/sweep",
        query(&[int_query("limit", 0)]),
    ),
    ("POST /api/v1/billing/checkout", model(NO_PATH, PLAN)),
    (
        "POST /api/v1/billing/credits/checkout",
        model(
            NO_PATH,
            &[field(
                "quantity",
                Kind::Int {
                    gt: None,
                    ge: Some(1),
                    le: Some(100),
                },
                Default::Int(1),
            )],
        ),
    ),
    ("POST /api/v1/billing/plan", model(NO_PATH, PLAN)),
];

/// The route's spec (`"METHOD /path/{param}"`, as the router names it).
pub fn spec(route: &str) -> Option<&'static Spec> {
    SPECS.iter().find(|(r, _)| *r == route).map(|(_, s)| s)
}

#[cfg(test)]
mod tests {
    use super::{
        BodySpec, Checked, Val, Values, check, parse_uuid_1_16, spec, stdlib_uuid, uuid_1_16_error,
    };
    use serde_json::{Map, Value, json};

    #[test]
    fn an_input_leaves_out_keys_starting_with_sa_at_any_depth() {
        // jsonable_encoder({'_sa':1,'_sax':{'a':1},'b':[{'_sa':3,'c':None}],'_SA':4,'__sa':5})
        //   -> {'b': [{'c': None}], '_SA': 4, '__sa': 5}
        let d = |pairs: Vec<(&str, super::Py)>| {
            super::Py::Dict(pairs.into_iter().map(|(k, v)| (k.to_owned(), v)).collect())
        };
        let n = |i: i64| super::Py::Int(i.to_string());
        let input = d(vec![
            ("_sa", n(1)),
            ("_sax", d(vec![("a", n(1))])),
            (
                "b",
                super::Py::List(vec![d(vec![("_sa", n(3)), ("c", super::Py::None)])]),
            ),
            ("_SA", n(4)),
            ("__sa", n(5)),
        ]);
        assert_eq!(
            super::to_json(&input),
            Some(json!({"b": [{"c": null}], "_SA": 4, "__sa": 5}))
        );
    }

    #[test]
    fn refusals_are_worded_as_uuid_1_16_words_them() {
        // the texts pydantic-core 2.33.2 gave for these inputs (rust/app-cases/http/uuid-*)
        assert_eq!(
            uuid_1_16_error("not-an-id"),
            "invalid character: expected an optional prefix of `urn:uuid:` followed by [0-9a-fA-F-], found `n` at 1"
        );
        assert_eq!(
            uuid_1_16_error("abc"),
            "invalid length: expected length 32 for simple format, found 3"
        );
        assert_eq!(
            uuid_1_16_error("0a10b0000000-4000-8000-000000000001"),
            "invalid group count: expected 5, found 4"
        );
        assert_eq!(
            uuid_1_16_error("0a10b0000-000-4000-8000-000000000001"),
            "invalid group length in group 0: expected 8, found 9"
        );
        assert_eq!(
            uuid_1_16_error("0a10b000-0000-4000-8000-0000000000011"),
            "invalid group length in group 4: expected 12, found 13"
        );
    }

    /// Run by rust/tools/check_uuid_errors.sh: every `[input, error-or-null]` pydantic-core gave
    /// (`UUID_CASES` names the file) is accepted or refused here with the same text.
    #[test]
    #[ignore = "needs the cases rust/tools/check_uuid_errors.sh writes"]
    fn every_pydantic_verdict_is_the_same_here() {
        let path = std::env::var("UUID_CASES").expect("UUID_CASES");
        let cases: Vec<(String, Option<String>)> =
            serde_json::from_str(&std::fs::read_to_string(path).expect("cases")).expect("json");
        let mut wrong = Vec::new();
        for (input, expected) in &cases {
            let got = parse_uuid_1_16(input).err();
            if &got != expected {
                wrong.push((input.clone(), expected.clone(), got));
            }
        }
        assert!(
            wrong.is_empty(),
            "{} of {}: {:?}",
            wrong.len(),
            cases.len(),
            &wrong[..wrong.len().min(5)]
        );
    }

    /// `uuid.UUID(text)`'s verdict on every string rust/tools/check_stdlib_uuid.sh had CPython judge (`STDLIB_UUID_CASES`
    /// names the file: the string and the UUID it read, or null for its ValueError) is the same here, where judged.
    #[test]
    #[ignore = "needs the cases rust/tools/check_stdlib_uuid.sh writes"]
    fn every_stdlib_uuid_verdict_is_the_same_here() {
        let path = std::env::var("STDLIB_UUID_CASES").expect("STDLIB_UUID_CASES");
        let cases: Vec<(String, Option<String>)> =
            serde_json::from_str(&std::fs::read_to_string(path).expect("cases")).expect("json");
        let (mut judged, mut wrong) = (0, Vec::new());
        for (input, expected) in &cases {
            let Some(got) = stdlib_uuid(input) else {
                continue;
            };
            judged += 1;
            let got = got.map(|u| u.hyphenated().to_string());
            if &got != expected {
                wrong.push((input.clone(), expected.clone(), got));
            }
        }
        eprintln!("{judged} of {} judged here", cases.len());
        assert!(
            wrong.is_empty(),
            "{} of {judged}: {:?}",
            wrong.len(),
            &wrong[..wrong.len().min(5)]
        );
    }

    #[test]
    fn stdlib_uuid_reads_what_uuid_module_reads() {
        let u = "0a10b000-0000-4000-8000-000000000001";
        for text in [
            u,
            "0A10B000-0000-4000-8000-000000000001",
            "{0a10b000000040008000000000000001}",
            "urn:uuid:0a10b000-0000-4000-8000-000000000001",
            "-0a10b000000040008000000000000001-",
        ] {
            assert_eq!(
                stdlib_uuid(text)
                    .flatten()
                    .map(|v| v.hyphenated().to_string())
                    .as_deref(),
                Some(u),
                "{text}"
            );
        }
        // 32 characters once the dashes go, read by int(_, 16): a sign, a prefix, underscores, spaces
        assert_eq!(
            stdlib_uuid("+0x_00000000000000000000000000ab").flatten(),
            Some(uuid::Uuid::from_u128(0xab))
        );
        assert_eq!(
            stdlib_uuid("\t00000000_000000000000000000000a").flatten(),
            Some(uuid::Uuid::from_u128(10))
        );
        for text in [
            "not-an-id",
            "",
            "0x",
            "0000000000__000000000000000000ab",
            "_0000000000000000000000000000000",
            "0000000000000000000000000000000_",
            "000000000000000000000000000000g1",
            "+ 000000000000000000000000000001",
        ] {
            assert_eq!(stdlib_uuid(text), Some(None), "{text}");
        }
        assert_eq!(stdlib_uuid("０a10b000000040008000000000000001"), None);
    }

    fn tag(v: &Val) -> Value {
        match v {
            Val::Null => Value::Null,
            Val::Str(s) => json!({ "str": s }),
            Val::Bool(b) => json!({ "bool": b }),
            Val::Int(_, text) => json!({ "int": text }),
            Val::Uuid(u) => json!({ "uuid": u.hyphenated().to_string() }),
            Val::Float(x) => json!({ "float": py_compat::repr_float(*x) }),
            Val::List(items) => json!({ "list": items.iter().map(tag).collect::<Vec<_>>() }),
            Val::Model(fields) => {
                let m: Map<String, Value> = fields
                    .iter()
                    .map(|(k, v)| ((*k).to_owned(), tag(v)))
                    .collect();
                json!({ "model": m })
            }
            Val::Dict(pairs) => {
                let m: Map<String, Value> =
                    pairs.iter().map(|(k, v)| (k.clone(), tag(v))).collect();
                json!({ "dict": m })
            }
            Val::Json(v) => tag_json(v),
        }
    }

    /// A Python value as check_validation.py's `tag` gives it.
    fn tag_json(v: &Value) -> Value {
        match v {
            Value::Null => Value::Null,
            Value::Bool(b) => json!({ "bool": b }),
            Value::Number(n) if n.is_f64() => {
                json!({ "float": py_compat::repr_float(n.as_f64().unwrap_or(f64::NAN)) })
            }
            Value::Number(n) => json!({ "int": n.to_string() }),
            Value::String(s) => json!({ "str": s }),
            Value::Array(items) => {
                json!({ "list": items.iter().map(tag_json).collect::<Vec<_>>() })
            }
            Value::Object(m) => {
                let m: Map<String, Value> =
                    m.iter().map(|(k, v)| (k.clone(), tag_json(v))).collect();
                json!({ "dict": m })
            }
        }
    }

    /// The values as rust/tools/check_validation.py tags what the endpoint received.
    fn tagged(spec: &super::Spec, v: &Values) -> Map<String, Value> {
        let mut out: Map<String, Value> = v
            .params
            .iter()
            .map(|(n, v)| ((*n).to_owned(), tag(v)))
            .collect();
        // an optional model's None (no body, or null) holds no fields; every model here has one
        if matches!(spec.body, BodySpec::OptionalModel(_)) && v.body.is_empty() {
            out.insert("body".into(), Value::Null);
        } else if matches!(spec.body, BodySpec::Model(_) | BodySpec::OptionalModel(_)) {
            let fields: Map<String, Value> = v
                .body
                .iter()
                .map(|(n, v)| ((*n).to_owned(), tag(v)))
                .collect();
            out.insert("body".into(), json!({ "model": fields }));
        }
        out
    }

    /// Run by rust/tools/check_validation.sh: every request FastAPI judged (`VALIDATION_CASES`
    /// names the file) is refused here with the same 422 body, byte for byte, or accepted with the
    /// same values; or left to Python, which is always correct and is counted.
    #[test]
    #[ignore = "needs the cases rust/tools/check_validation.sh writes"]
    fn every_fastapi_verdict_is_the_same_here() {
        let path = std::env::var("VALIDATION_CASES").expect("VALIDATION_CASES");
        let cases: Vec<Value> =
            serde_json::from_str(&std::fs::read_to_string(path).expect("cases")).expect("json");
        let (mut refused, mut accepted, mut left) = (0, 0, 0);
        let mut wrong = Vec::new();
        for c in &cases {
            let route = c["route"].as_str().expect("route");
            let spec = spec(route).unwrap_or_else(|| panic!("no spec for {route}"));
            let template = route.split_once(' ').expect("method").1;
            let raw_path = c["path"].as_str().expect("path");
            let params = crate::units::path_params(template, raw_path);
            let got = if super::escaped_path(spec, raw_path) {
                Checked::Python
            } else {
                check(
                    spec,
                    &params,
                    c["query"].as_str(),
                    c["content_type"].as_str(),
                    c["body"].as_str().expect("body").as_bytes(),
                )
            };
            let here = match &got {
                Checked::Python => json!("python"),
                Checked::Refused(r) => {
                    json!(crate::python_api::dumps(&json!({ "detail": r.items })))
                }
                Checked::Valid(v) => Value::Object(tagged(spec, v)),
            };
            let same = match (c["status"].as_u64(), got) {
                (_, Checked::Python) => {
                    left += 1;
                    true
                }
                (Some(422), Checked::Refused(r)) => {
                    refused += 1;
                    let text = crate::python_api::dumps(&json!({ "detail": r.items }));
                    let early = r.items.len() == 1 && r.items[0]["type"] == "json_invalid";
                    text == c["text"].as_str().unwrap_or_default() && early == r.early
                }
                (Some(200), Checked::Valid(v)) => {
                    accepted += 1;
                    let mine = tagged(spec, &v);
                    c["values"]
                        .as_object()
                        .expect("values")
                        .iter()
                        .all(|(k, want)| mine.get(k) == Some(want))
                }
                _ => false,
            };
            if !same {
                let mut seen = c.clone();
                seen["rust"] = here;
                wrong.push(seen);
            }
        }
        println!(
            "{} cases: {refused} refused and {accepted} accepted as FastAPI does, {left} left to Python",
            cases.len()
        );
        if let Ok(dest) = std::env::var("VALIDATION_WRONG") {
            std::fs::write(dest, serde_json::to_string(&wrong).unwrap_or_default())
                .expect("written");
        }
        assert!(
            wrong.is_empty(),
            "{} of {} differ, e.g. {}",
            wrong.len(),
            cases.len(),
            serde_json::to_string_pretty(&wrong[..wrong.len().min(3)]).unwrap_or_default()
        );
    }
}
