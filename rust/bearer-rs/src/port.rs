//! The Rust port of `src/meshpipeline/api/bearer.py`: the presented API key read out of an
//! `Authorization` header by shape alone (`api/security._bearer_credential` and `api_key.parse`).

#![forbid(unsafe_code)]

/// `api_key.LIVE_PREFIX` and `_SEPARATOR`, as `parse` joins them (`f"{LIVE_PREFIX}{_SEPARATOR}"`).
const LIVE_PREFIX: &str = "hx_live";
const SEPARATOR: char = '_';
/// `security._BEARER_SCHEME`.
const BEARER_SCHEME: &str = "bearer";

/// Python's `str.isspace()`: Rust's whitespace plus the four information separators U+001C..U+001F.
fn py_space(c: char) -> bool {
    c.is_whitespace() || ('\u{1c}'..='\u{1f}').contains(&c)
}

/// `str.strip()` with no argument.
pub fn py_strip(s: &str) -> &str {
    s.trim_matches(py_space)
}

/// `s.partition(sep)`: (head, whether `sep` was found, tail).
fn partition(s: &str, sep: char) -> (&str, bool, &str) {
    match s.split_once(sep) {
        Some((head, tail)) => (head, true, tail),
        None => (s, false, ""),
    }
}

/// `string.ascii_letters + string.digits`.
fn identifier_letter(c: char) -> bool {
    c.is_ascii_alphanumeric()
}

/// Port of `_bearer_credential` (`src/meshpipeline/api/bearer.py:12`).
pub fn _bearer_credential(authorization: Option<String>) -> Result<String, String> {
    let authorization = authorization.unwrap_or_default();
    let (scheme, _, value) = partition(py_strip(&authorization), ' ');
    Ok(if scheme.to_lowercase() == BEARER_SCHEME {
        py_strip(value).to_owned()
    } else {
        String::new()
    })
}

/// Port of `parsed_key` (`src/meshpipeline/api/bearer.py:17`): `api_key.parse` as
/// `[key_prefix, secret]`.
pub fn parsed_key(presented: Option<String>) -> Result<Option<Vec<String>>, String> {
    let presented = presented.unwrap_or_default();
    let candidate = py_strip(&presented);
    let head = format!("{LIVE_PREFIX}{SEPARATOR}");
    let Some(rest) = candidate.strip_prefix(head.as_str()) else {
        return Ok(None);
    };
    let (identifier, sep, secret) = partition(rest, SEPARATOR);
    if !sep || secret.is_empty() || identifier.is_empty() {
        return Ok(None);
    }
    if !identifier.chars().all(identifier_letter) {
        return Ok(None);
    }
    Ok(Some(vec![format!("{head}{identifier}"), secret.to_owned()]))
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn reads_the_key_as_python_does() {
        let got = |h: &str| _bearer_credential(Some(h.into())).unwrap_or_default();
        assert_eq!(got(" BeArEr  hx_live_a_b \u{1c}"), "hx_live_a_b");
        assert_eq!(got("Bearer\thx_live_a_b"), "");
        assert_eq!(got("Basic x"), "");
        assert_eq!(_bearer_credential(None), Ok(String::new()));
        assert_eq!(
            parsed_key(Some(" hx_live_Ab3_s_e ".into())),
            Ok(Some(vec!["hx_live_Ab3".into(), "s_e".into()]))
        );
        for refused in [
            "hx_live_",
            "hx_live__s",
            "hx_live_Ab3_",
            "hx_live_A-b_s",
            "hx_live_\u{212a}_s",
        ] {
            assert_eq!(parsed_key(Some(refused.into())), Ok(None), "{refused}");
        }
    }
}
