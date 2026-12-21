//! The Rust port of `src/meshpipeline/contracts/element_words.py` (CHAT-N2).
//!
//! The pattern is the original's, given Python's `\w`, `\b` and IGNORECASE by engine-text-rs's `translate`.

#![forbid(unsafe_code)]

use std::sync::OnceLock;

use engine_text_rs::port::{compile, translate};
use fancy_regex::Regex;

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

/// Port of `says_hex` (`src/meshpipeline/contracts/element_words.py:28`).
pub fn says_hex(text: String) -> Result<bool, String> {
    static RX: OnceLock<Regex> = OnceLock::new();
    let rx = RX.get_or_init(|| compile(&translate(&hex_words(), true)));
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
        assert_eq!(says_hex("x ".repeat(200_000) + "hex"), Ok(true));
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
