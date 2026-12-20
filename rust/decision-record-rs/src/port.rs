//! The Rust port of `src/meshpipeline/contracts/decision_record.py` `sentences`: a run's why
//! record as plain sentences, one per decision. The rest of the module stays in Python until a
//! ported route calls it.

#![forbid(unsafe_code)]

use py_compat::{iterate, to_str, truthy};
use serde_json::Value;

/// `str.title()` of one character where it is not `str.upper()`: Georgian letters keep their
/// case, digraphs and ligatures take their title forms, Greek with ypogegrammeni its prosgegrammeni.
fn title(c: char) -> String {
    let u = u32::from(c);
    let shift = |base: u32| char::from_u32(base).map_or_else(String::new, String::from);
    match u {
        0x10D0..=0x10FF => c.to_string(),
        0x1C4..=0x1C6 => "\u{1c5}".into(),
        0x1C7..=0x1C9 => "\u{1c8}".into(),
        0x1CA..=0x1CC => "\u{1cb}".into(),
        0x1F1..=0x1F3 => "\u{1f2}".into(),
        0x1F80..=0x1FAF => shift(u | 0x8),
        0x1FB3 | 0x1FBC => "\u{1fbc}".into(),
        0x1FC3 | 0x1FCC => "\u{1fcc}".into(),
        0x1FF3 | 0x1FFC => "\u{1ffc}".into(),
        _ => match c {
            'ß' => "Ss".into(),
            '\u{587}' => "\u{535}\u{582}".into(),
            '\u{1fb2}' => "\u{1fba}\u{345}".into(),
            '\u{1fb4}' => "\u{386}\u{345}".into(),
            '\u{1fb7}' => "\u{391}\u{342}\u{345}".into(),
            '\u{1fc2}' => "\u{1fca}\u{345}".into(),
            '\u{1fc4}' => "\u{389}\u{345}".into(),
            '\u{1fc7}' => "\u{397}\u{342}\u{345}".into(),
            '\u{1ff2}' => "\u{1ffa}\u{345}".into(),
            '\u{1ff4}' => "\u{38f}\u{345}".into(),
            '\u{1ff7}' => "\u{3a9}\u{342}\u{345}".into(),
            '\u{fb00}' => "Ff".into(),
            '\u{fb01}' => "Fi".into(),
            '\u{fb02}' => "Fl".into(),
            '\u{fb03}' => "Ffi".into(),
            '\u{fb04}' => "Ffl".into(),
            '\u{fb05}' | '\u{fb06}' => "St".into(),
            '\u{fb13}' => "\u{544}\u{576}".into(),
            '\u{fb14}' => "\u{544}\u{565}".into(),
            '\u{fb15}' => "\u{544}\u{56b}".into(),
            '\u{fb16}' => "\u{54e}\u{576}".into(),
            '\u{fb17}' => "\u{544}\u{56d}".into(),
            _ => c.to_uppercase().collect(),
        },
    }
}

/// `str.capitalize()`: the first character in title case, the rest lowered (a final sigma read
/// in the context of the whole string).
fn capitalize(s: &str) -> String {
    let Some(first) = s.chars().next() else {
        return String::new();
    };
    let lowered = s.to_lowercase();
    let skip = first.to_lowercase().count();
    format!(
        "{}{}",
        title(first),
        lowered.chars().skip(skip).collect::<String>()
    )
}

/// `e.get(key)` on a mapping value (a plain JSON object).
fn get<'a>(e: &'a serde_json::Map<String, Value>, key: &str) -> Option<&'a Value> {
    e.get(key)
}

/// Port of `sentences` (`src/meshpipeline/contracts/decision_record.py:494`).
pub fn sentences(why: Value) -> Result<Vec<String>, String> {
    let entries = match (&why, py_compat::marker(&why)) {
        (Value::Object(m), None) => m.get("decisions").cloned().unwrap_or(Value::Null),
        _ => why,
    };
    let mut out = Vec::new();
    if !truthy(&entries) {
        return Ok(out);
    }
    for e in iterate(&entries)? {
        let (Value::Object(e), None) = (&e, py_compat::marker(&e)) else {
            continue;
        };
        let or = |a: &str, b: &str| {
            [get(e, a), get(e, b)]
                .into_iter()
                .flatten()
                .find(|v| truthy(v))
                .map_or_else(String::new, to_str)
        };
        let value = get(e, "value").map_or_else(|| "None".to_owned(), to_str);
        let head = format!("{} {value}", capitalize(&or("decided", "stage")));
        let rule = get(e, "rule")
            .filter(|v| truthy(v))
            .map_or_else(|| "no rule".to_owned(), to_str);
        let words = get(e, "words")
            .filter(|v| truthy(v))
            .map_or_else(String::new, to_str);
        let line = format!("{head}, rule {rule}: {words}");
        out.push(line.trim_end_matches([':', ' ']).to_owned());
    }
    Ok(out)
}

#[cfg(test)]
mod tests {
    use super::*;
    use serde_json::json;

    #[test]
    fn one_sentence_per_decision() {
        let why = json!({"decisions": [{"decided": "engine", "value": "snappy", "rule": "ENG-4", "words": "flow"}, 7]});
        assert_eq!(sentences(why).unwrap(), ["Engine snappy, rule ENG-4: flow"]);
        assert_eq!(
            sentences(json!([{"stage": "ßwitch"}])).unwrap(),
            ["Sswitch None, rule no rule"]
        );
        assert_eq!(capitalize("ΑΣ"), "Ας");
    }
}
