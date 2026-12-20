//! The Rust port of `src/meshpipeline/contracts/element_words.py` (CHAT-N2).
//!
//! The pattern is the original's, compiled with Python `re` semantics rather than Rust's:
//! `re.IGNORECASE` on a `str` pattern also matches `ı`/`İ` for `i`, `ſ` for `s` and the Kelvin
//! sign for `k`; Python's `\w` is "alphanumeric or `_`" (letters and numbers, no combining marks)
//! and its `\b` is the edge of that `\w`. Rust's `(?i)`, `\w` and `\b` differ on each, so the
//! original pattern string is translated piece by piece instead.

#![forbid(unsafe_code)]

use fancy_regex::Regex;
use std::sync::OnceLock;

const PART_AFTER: &str = concat!(
    r"(?![- ]?(?:nuts?|bolts?|heads?|keys?|sockets?|screws?|bars?|stock|shafts?|standoffs?|spacers?|caps?|",
    r"drives?|wrench\w*|bits?|holes?|pockets?|bosses|boss|recess\w*|walls?|work|layers?|patterns?|",
    r"houses?|buildings?|paving|pavers?|",
    r"cores?)\b)"
);

/// `HEX_WORDS` as the original builds it.
fn hex_words() -> String {
    [
        r"\b(?:hex(?:a|es)?",
        PART_AFTER,
        r"|hexahedr\w*|bricks?",
        PART_AFTER,
        r"|chexa|c3d(?:8|20|27)\w*)\b",
    ]
    .concat()
}

/// Python's `\w` for `str` patterns: `str.isalnum()` or `_`.
const PY_WORD: &str = r"[\p{L}\p{N}_]";

/// What one ASCII letter of the pattern matches under Python's `re.IGNORECASE`.
fn py_ignorecase_class(c: char) -> String {
    let lower = c.to_ascii_lowercase();
    let extra = match lower {
        'i' => "\u{131}\u{130}",
        's' => "\u{17f}",
        'k' => "\u{212a}",
        _ => "",
    };
    format!("[{lower}{}{extra}]", lower.to_ascii_uppercase())
}

/// The original's pattern with Python semantics: letters become IGNORECASE classes, `\w` and `\b`
/// Python's (the pattern has no letters inside `[...]`, so only escapes need care).
fn to_python_semantics(pattern: &str) -> String {
    let boundary = format!("(?:(?<={PY_WORD})(?!{PY_WORD})|(?<!{PY_WORD})(?={PY_WORD}))");
    let mut out = String::new();
    let mut chars = pattern.chars();
    while let Some(c) = chars.next() {
        if c == '\\' {
            match chars.next() {
                Some('w') => out.push_str(PY_WORD),
                Some('b') => out.push_str(&boundary),
                other => out.extend(std::iter::once('\\').chain(other)),
            }
        } else if c.is_ascii_alphabetic() {
            out.push_str(&py_ignorecase_class(c));
        } else {
            out.push(c);
        }
    }
    out
}

/// `HEX_RX`, compiled once (`None` only if the translation failed to compile; tested).
fn hex_rx() -> Option<&'static Regex> {
    static RX: OnceLock<Option<Regex>> = OnceLock::new();
    RX.get_or_init(|| Regex::new(&to_python_semantics(&hex_words())).ok())
        .as_ref()
}

/// Port of `says_hex` (`src/meshpipeline/contracts/element_words.py:28`).
pub fn says_hex(text: String) -> Result<bool, String> {
    let rx = hex_rx().ok_or_else(|| "re.error: HEX_RX did not compile".to_owned())?;
    rx.is_match(&text).map_err(|e| format!("RuntimeError: {e}"))
}

#[cfg(test)]
mod tests {
    use super::*;

    fn says(s: &str) -> bool {
        says_hex(s.to_owned()).unwrap()
    }

    #[test]
    fn the_pattern_compiles() {
        assert!(hex_rx().is_some());
    }

    #[test]
    fn element_words_say_hex() {
        for s in [
            "hex mesh, 4 mm",
            "brick mesh",
            "Bricks",
            "CHEXA",
            "c3d8r elements",
            "hexahedral",
            "a HEXA mesh",
        ] {
            assert!(says(s), "{s}");
        }
    }

    #[test]
    fn part_names_do_not() {
        for s in [
            "a hex nut",
            "hex-bolt",
            "hex key",
            "brick wall",
            "hex core",
            "hexagon",
            "bricklayer",
            "",
        ] {
            assert!(!says(s), "{s}");
        }
    }

    #[test]
    fn python_ignorecase_and_word_rules() {
        assert!(
            says("br\u{131}ck mesh"),
            "dotless i matches i under Python IGNORECASE"
        );
        assert!(says("br\u{130}ck mesh"), "dotted capital I matches i");
        assert!(says("hexe\u{17f}"), "long s matches the s of hexes");
        assert!(
            !says("hex\u{17f}"),
            "but is a letter after hex, so no word edge"
        );
        assert!(
            says("hex\u{301}"),
            "a combining mark is not a Python word character, so the edge holds"
        );
    }
}
