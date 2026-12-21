//! The Rust port of `src/meshpipeline/contracts/ask_words.py`: the words of a mesh ask, read by code.

#![forbid(unsafe_code)]

use std::sync::LazyLock;

use ground_plane_rs::port::iterate;
use num_bigint::BigInt;
use said_kind_rs::port::{Words, fold};
use serde_json::{Value, json};
use turn_rs::port::{at, number, py_int, text_at};
use vocabulary_rs::port::{str_or_empty, truthy};

/// `_WHOLE`: a size typed with a pick is for the whole mesh all the same.
static WHOLE: LazyLock<Words> = LazyLock::new(|| {
    Words::new(concat!(
        r"\b(?:global(?:ly)?|whole|overall|everywhere|entire|all\s+over|everything|rest\s+of|",
        r"elsewhere|every\s*where\s+else|everything\s+else|the\s+rest)\b"
    ))
});
/// `_ONLY_THERE`: nowhere else.
static ONLY_THERE: LazyLock<Words> = LazyLock::new(|| {
    Words::new(concat!(
        r"\b(?:no\s*where\s+else|not?\s+(?:any\s*where|elsewhere)|nothing\s+else|only|just\s+",
        r"(?:that|this|there|here|these|those|the\s+marked)|specifically)\b"
    ))
});
/// `_ALL_OF_THE_PICK`: a whole-mesh word that only counts the user's own pick.
static ALL_OF_THE_PICK: LazyLock<Words> = LazyLock::new(|| {
    Words::new(concat!(
        r"\b(?:every\s*thing|all|each|every|whole|entire)\b[^.;,\n\d]{0,40}?\b",
        r"(?:s+e?l+e?ct\w*|pick(?:ed|s)?|click(?:ed)?|chosen?|highlight(?:ed)?|marked|tagged|these|those|",
        r"selection)\b|\b(?:every\s*thing|all)\s+(?:(?:in|around|on)\s+)?here\b"
    ))
});
/// `_ONE_MM`: a size in millimetres; and any number.
static ONE_MM: LazyLock<Words> =
    LazyLock::new(|| Words::new(r"(?<![\d.,])(\d+(?:[.,]\d+)?)\s*mm\b"));
static NUMBER: LazyLock<Words> = LazyLock::new(|| Words::new(r"\d+(?:[.,]\d+)?"));
static HOLES: LazyLock<Words> =
    LazyLock::new(|| Words::new(r"\b(?:holes?|bores?|bolt ?holes?|through ?holes?)\b"));
static BOLTS: LazyLock<Words> = LazyLock::new(|| {
    Words::new(concat!(
        r"\b(?:bolt|bolting|mounting|fixing|fastener|fastening|screw|attachment|clearance)[\s-]*",
        r"holes?\b|\bbolt[\s-]*(?:circle|pattern|ring)s?\b|\bholes?\s+(?:for|of)\s+the\s+bolts?\b"
    ))
});
static FLANGES: LazyLock<Words> = LazyLock::new(|| Words::new(r"\bflanges?\b"));

/// `HOLE_WORDS.search(text)`.
pub fn names_holes(text: &str) -> bool {
    HOLES.found(&fold(text))
}

/// `BOLT_WORDS.search(text)`.
pub fn names_bolts(text: &str) -> bool {
    BOLTS.found(&fold(text))
}

/// `FLANGE_WORDS.search(text)`.
pub fn names_flanges(text: &str) -> bool {
    FLANGES.found(&fold(text))
}

/// Port of `says_whole_mesh`: words that keep a size typed with a pick for the whole mesh.
pub fn says_whole_mesh(quote: Value) -> Result<bool, String> {
    let words = fold(&str_or_empty(&quote)?);
    Ok(WHOLE.found(&words) && !ONLY_THERE.found(&words) && !ALL_OF_THE_PICK.found(&words))
}

/// Port of `plain_size_mm`: the one size in millimetres a short message holds and nothing else numeric.
pub fn plain_size_mm(text: String) -> Result<Option<f64>, String> {
    let folded = fold(&text);
    let sizes = ONE_MM.groups(&folded);
    let (Some(Some((from, to))), 1) = (sizes.first().map(|g| g[1]), sizes.len()) else {
        return Ok(None);
    };
    if NUMBER.spans(&folded).len() != 1 {
        return Ok(None);
    }
    let size: String = text.chars().skip(from).take(to - from).collect();
    let size = number(&json!(size.replace(',', "."))).ok();
    Ok(size.filter(|v| *v > 0.0))
}

/// Port of `holes_words`: the hole areas bound, as the reply names them.
pub fn holes_words(rows: Value) -> Result<String, String> {
    const COUNTS: &str = "|two |three |four |five |six |seven |eight ";
    let space = |c: char| c.is_whitespace() || ('\u{1c}'..='\u{1f}').contains(&c);
    let mut said = Vec::new();
    for r in iterate(&rows)? {
        let count = Some(at(&r, "count")?).filter(truthy).unwrap_or(json!(1));
        let n = py_int(&count)?;
        let name = text_at(&r, "name")?;
        let size = name.split_once(',').map_or("", |(_, size)| size);
        let mut size = size.trim_matches(space).replace(" across", "");
        if !size.is_empty() {
            size.push(' ');
        }
        let place = usize::try_from(&n).ok().and_then(|n| n.checked_sub(1));
        let word = place.and_then(|i| COUNTS.split('|').nth(i));
        let word = word.map_or_else(|| format!("{n} "), str::to_owned);
        let s = if n == BigInt::from(1) { "" } else { "s" };
        said.push(format!("the {word}{size}hole{s}").replace("  ", " "));
    }
    Ok(match said.as_slice() {
        [] => String::new(),
        [one] => one.clone(),
        [rest @ .., last] => format!("{} and {last}", rest.join(", ")),
    })
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn everything_picked_is_the_pick() {
        let whole = |t: &str| says_whole_mesh(json!(t)).unwrap();
        assert!(whole("2 mm overall") && !whole("2 mm on everything I've selected here"));
        assert!(!whole("finer on this hole, NO where else, just that whole"));
        assert!(names_bolts("the bolt-holes") && !names_bolts("the bolts"));
        assert_eq!(plain_size_mm("mesh at 0,5mm".into()), Ok(Some(0.5)));
        assert_eq!(plain_size_mm("1 mm to 2 mm".into()), Ok(None));
    }
}
