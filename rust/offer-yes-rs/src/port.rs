//! The Rust port of `src/meshpipeline/agents/intake/offer_yes.py`: whether the user's words may take an offer to mesh
//! over small features, and which offer the model's answer names. Asking the model and reading the check stay Python.

#![forbid(unsafe_code)]

use std::sync::OnceLock;

use engine_text_rs::port::{compile, found, translate};
use fancy_regex::Regex;
use num_bigint::BigInt;
use serde_json::{Value, json};
use turn_rs::port::dicts as uc;
use vocabulary_rs::port::str_or_empty;

const ABOUT: &str = concat!(
    r"\b(?:size\s+around|coarse\w*|mesh(?:ed)?\s+(?:them|it|those|these)\s+over|mesh\s+over|",
    r"defeature\w*|don'?t\s+(?:need|resolve)|use\s+the\s+coarser)\b"
);
const KINDS: [(&str, &str); 4] = [
    ("hole", r"\bholes?\b"),
    ("fillet", r"\bfillets?\b"),
    ("round", r"\brounds?\b"),
    ("relief", r"\b(?:detail|lettering|relief|texture)s?\b"),
];

fn about() -> &'static Regex {
    static R: OnceLock<Regex> = OnceLock::new();
    R.get_or_init(|| compile(&translate(ABOUT, true)))
}

/// Whether the words name this kind of feature (a kind the table does not hold is never named).
fn names(kind: &str, text: &str) -> bool {
    static R: OnceLock<Vec<Regex>> = OnceLock::new();
    let all = R.get_or_init(|| {
        KINDS
            .iter()
            .map(|(_, p)| compile(&translate(p, true)))
            .collect()
    });
    KINDS
        .iter()
        .zip(all)
        .any(|((k, _), r)| *k == kind && found(r, text))
}

fn space(c: char) -> bool {
    c.is_whitespace() || ('\u{1C}'..='\u{1F}').contains(&c)
}

fn iterate(v: &Value) -> Result<Vec<Value>, String> {
    uc::iterate(v).ok_or_else(|| format!("TypeError: '{}' object is not iterable", uc::py_type(v)))
}

/// Port of `worth_asking`: whether the words, or our last line, may be about an offer that stands.
pub fn worth_asking(text: String, last_line: String, offers: Value) -> Result<bool, String> {
    if str_or_empty(&offers)?.is_empty() || text.trim_matches(space).is_empty() {
        return Ok(false);
    }
    let mut named = false;
    if found(about(), &text) {
        for o in &iterate(&offers)? {
            if uc::items_of(o).is_none() {
                return Err(format!(
                    "AttributeError: '{}' object has no attribute 'get'",
                    uc::py_type(o)
                ));
            }
            if names(&str_or_empty(&uc::get_in(o, "kind")?)?, &text) {
                named = true;
                break;
            }
        }
    }
    Ok(named || display_names_rs::port::lower(&last_line).contains("size around"))
}

/// Port of `pick`: the offer the model's answer names, or None.
pub fn pick(answer: String, offers: Value) -> Result<Option<Value>, String> {
    // re.findall(r"[a-z]+|\d+", answer): each run of letters or of digits (any script's)
    let mut words: Vec<(bool, String)> = Vec::new();
    let mut open = None;
    for c in patch_names_rs::port::casefold(&answer).chars() {
        let digit = ground_plane_rs::port::digit(c).is_some();
        let kind = (digit || c.is_ascii_lowercase()).then_some(digit);
        match words.last_mut().filter(|_| kind.is_some() && open == kind) {
            Some((_, word)) => word.push(c),
            None => words.extend(kind.map(|digit| (digit, c.to_string()))),
        }
        open = kind;
    }
    let [(true, number)] = words.as_slice() else {
        return Ok(None);
    };
    let k = admission_rules_rs::port::py_int(&json!(number))?;
    if k < BigInt::from(1) {
        return Ok(None);
    }
    let len = || {
        format!(
            "TypeError: object of type '{}' has no len()",
            uc::py_type(&offers)
        )
    };
    let all = uc::iterate(&offers).ok_or_else(len)?;
    let at = usize::try_from(k - BigInt::from(1))
        .ok()
        .filter(|i| *i < all.len());
    match at {
        Some(i) if uc::items_of(&offers).is_some() => Err(format!("KeyError: {i}")),
        at => Ok(at.map(|i| all[i].clone())),
    }
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn a_yes_names_one_offer() {
        let offers = json!([{"kind": "fillet"}, {"kind": "hole"}]);
        let asks = |t: &str| worth_asking(t.into(), String::new(), offers.clone()).unwrap();
        assert!(
            asks("yes, coarsen the small fillets")
                && !asks("coarsen the ribs")
                && !asks("the fillets matter")
        );
        assert_eq!(pick("Offer".into(), offers.clone()).unwrap(), None);
        assert_eq!(
            pick(" 2. ".into(), offers.clone()).unwrap(),
            Some(json!({"kind": "hole"}))
        );
        assert_eq!(pick("0".into(), offers).unwrap(), None);
    }
}
