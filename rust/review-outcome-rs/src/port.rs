//! The Rust port of `src/meshpipeline/contracts/review_outcome.py` (the data part).
//! `ReviewVerdict` and `ReviewExecution` stay Python enums until their users move.

#![forbid(unsafe_code)]

/// Python `str.isspace` for one character: Rust's `char::is_whitespace` plus U+001C..U+001F.
fn py_space(c: char) -> bool {
    c.is_whitespace() || ('\u{1c}'..='\u{1f}').contains(&c)
}

/// Port of `normalize_verdict` (`src/meshpipeline/contracts/review_outcome.py:22`).
pub fn normalize_verdict(verdict: String) -> Result<String, String> {
    let v = verdict.trim_matches(py_space);
    Ok(if v == "PASS" || v == "FAIL" {
        v.to_owned()
    } else {
        String::new()
    })
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn only_pass_and_fail_survive_trimmed() {
        assert_eq!(normalize_verdict(" PASS\n".into()).unwrap(), "PASS");
        assert_eq!(
            normalize_verdict("\u{1f}FAIL\u{3000}".into()).unwrap(),
            "FAIL"
        );
        assert_eq!(normalize_verdict("pass".into()).unwrap(), "");
        assert_eq!(normalize_verdict("PASS!".into()).unwrap(), "");
    }
}
