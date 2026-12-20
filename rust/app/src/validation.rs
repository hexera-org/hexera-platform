//! FastAPI's request validation, for the parameters the front door reads: the 422 a refused
//! parameter gets (`RequestValidationError`, rendered by `request_validation_exception_handler` as
//! a `JSONResponse`), with pydantic-core's error items word for word. FastAPI resolves an
//! endpoint's dependencies (the caller's credential) before it validates the endpoint's own
//! parameters, so a refused credential answers first; the items come in declaration order.

use std::collections::HashMap;

use axum::extract::Request;
use axum::http::StatusCode;
use axum::response::Response;
use serde_json::{Value, json};

/// A `uuid.UUID` path parameter pydantic-core refuses (`Input should be a valid UUID, {error}`).
fn uuid_parsing(name: &str, input: &str, error: &str) -> Value {
    json!({
        "type": "uuid_parsing",
        "loc": ["path", name],
        "msg": format!("Input should be a valid UUID, {error}"),
        "input": input,
        "ctx": { "error": error },
    })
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
/// only Python reads yet (`auth::needs_python`) to Python already.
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
            if plain && req.uri().query().is_none() && !crate::auth::needs_python(req.headers()) {
                Err(Some(items))
            } else {
                Err(None)
            }
        }
    }
}

#[cfg(test)]
mod tests {
    use super::{parse_uuid_1_16, uuid_1_16_error};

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
}
