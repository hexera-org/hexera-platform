//! Python `re` patterns rewritten for the `regex` / `fancy-regex` crates, so a port matches what
//! CPython 3.12 matches. Apart from `py-compat` so a unit that needs no regex does not carry it.

#![forbid(unsafe_code)]

// ---------------------------------------------------------------------------------------------
// Regular expressions
// ---------------------------------------------------------------------------------------------

/// Python's `\w` for `str` patterns, as the inside of a character class.
const WORD_IN_CLASS: &str = r"\p{L}\p{N}_";
/// Python's `\s` for `str` patterns, as the inside of a character class.
const SPACE_IN_CLASS: &str = r"\s\x1c-\x1f";

/// A Python `re` pattern rewritten so the `regex` / `fancy-regex` crates match what Python matches:
/// `\w`, `\W`, `\s`, `\S`, `\b`, `\B` take Python's definitions, `$` also matches before a final
/// newline, `\Z` is the very end, and with `ignorecase` each ASCII letter matches the characters
/// Python's `re.IGNORECASE` folds onto it (`i`: `ı` `İ`; `s`: `ſ`; `k`: Kelvin sign).
pub fn re_pattern(pattern: &str, ignorecase: bool) -> String {
    let word = format!("[{WORD_IN_CLASS}]");
    let boundary = format!("(?:(?<={word})(?!{word})|(?<!{word})(?={word}))");
    let non_boundary = format!("(?:(?<={word})(?={word})|(?<!{word})(?!{word}))");
    let mut out = String::new();
    let mut in_class = false;
    let mut chars = pattern.chars().peekable();
    while let Some(c) = chars.next() {
        match (c, in_class) {
            ('\\', _) => {
                let Some(e) = chars.next() else {
                    out.push('\\');
                    break;
                };
                match (e, in_class) {
                    ('w', false) => out.push_str(&word),
                    ('w', true) => out.push_str(WORD_IN_CLASS),
                    ('W', _) => out.push_str(&format!("[^{WORD_IN_CLASS}]")),
                    ('s', false) => out.push_str(&format!("[{SPACE_IN_CLASS}]")),
                    ('s', true) => out.push_str(SPACE_IN_CLASS),
                    ('S', _) => out.push_str(&format!("[^{SPACE_IN_CLASS}]")),
                    ('b', false) => out.push_str(&boundary),
                    ('B', false) => out.push_str(&non_boundary),
                    ('Z', false) => out.push_str(r"\z"),
                    (e, _) => {
                        out.push('\\');
                        out.push(e);
                    }
                }
            }
            ('[', false) => {
                in_class = true;
                out.push('[');
                if chars.peek() == Some(&'^') {
                    out.push('^');
                    chars.next();
                }
                if chars.peek() == Some(&']') {
                    out.push_str("\\]");
                    chars.next();
                }
            }
            (']', true) => {
                in_class = false;
                out.push(']');
            }
            ('$', false) => out.push_str(r"(?=\n?\z)"),
            (c, _) if ignorecase && c.is_ascii_alphabetic() => {
                let fold = ignorecase_fold(c);
                if in_class {
                    out.push_str(&fold);
                } else {
                    out.push('[');
                    out.push_str(&fold);
                    out.push(']');
                }
            }
            (c, _) => out.push(c),
        }
    }
    out
}

/// The characters Python's `re.IGNORECASE` matches for one ASCII letter, as class contents.
fn ignorecase_fold(c: char) -> String {
    let lower = c.to_ascii_lowercase();
    let extra = match lower {
        'i' => "\u{131}\u{130}",
        's' => "\u{17f}",
        'k' => "\u{212a}",
        _ => "",
    };
    format!("{lower}{}{extra}", lower.to_ascii_uppercase())
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn end_anchor_allows_a_final_newline() {
        assert_eq!(re_pattern(r"^a$", false), r"^a(?=\n?\z)");
        assert_eq!(re_pattern(r"[\s_]", true), r"[\s\x1c-\x1f_]");
    }
}
