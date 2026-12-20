//! The Rust port of `src/meshpipeline/contracts/repair_plain.py`: the leak guard (`leaks`, with the
//! narration guard it extends) and the plain words of every problem class (`type_key`,
//! `type_words`), plus the `STATUS_WORDS` table. `plain` and `a_or_an` stay in Python.
//!
//! The guards keep Python's `re`: `\w`, `\s`, `\b` and `re.I` as `rust/py-re` rewrites them, with a
//! word character one that Unicode 15 assigns, as in CPython 3.12.

#![forbid(unsafe_code)]

use std::sync::LazyLock;

use fancy_regex::{Regex, RegexBuilder};
use serde_json::Value;

/// `narration._LEAKS` and `_REPAIR_LEAKS` compiled without `re.I`.
const CASED: [&str; 9] = [
    r"[\\/][\w.-]+[\\/]",
    r"\b[A-Z]{2,}(?:-[a-z]+)?-\d+\b",
    r"\[[A-Z_]{3,}\]",
    r"\b\w+_\w+\b",
    r"[{}<>=`]",
    r"\b\w*(?:Error|Exception|Refused|Unavailable|Warning)\b",
    r"\b[A-Z][a-z0-9]+(?:[A-Z][a-z0-9]*)+\b",
    r"\b[a-z]+[A-Z]\w*\b",
    r"\w\(|\)\w|::|->|=>",
];

/// The same two lists' patterns compiled with `re.I`.
const IGNORE_CASE: [&str; 5] = [
    r"\b[\w-]+\.(?:json|py|log|ya?ml|txt|sh|msh|inp|stl|step|stp|vtk|cdb|bdf|dict)\b",
    r"\b(?:snappy\w*|blockmesh|cartesianmesh|castellat\w*|cfmesh|gmsh|netgen|tetgen|ftetwild|tetwild|mmg\w*|salome|meshadapt|delaunay|hxt|frontal|decomposepar|reconstructparmesh|checkmesh|surfacefeature\w*)\b",
    r"\b(?:gpt|openai|deepseek|deepinfra|claude|anthropic|llama|qwen|mistral|gemini|terra|llm|prompt\w*|tokens?|model)\b",
    r"\b(?:tournaments?|entrants?|heats?|seeds?|seeded|fallbacks?|fall\s+back|conformal|panel|rounds?|kernel|occt?|ocp|opencascade|brep|shapefix|crs|v[345])\b",
    r#"\btraceback\b|\bline \d+\b|\bFile ""#,
];

/// Every guard, compiled once, with no backtracking limit (Python's `re` has none).
static GUARDS: LazyLock<Result<Vec<Regex>, String>> = LazyLock::new(|| {
    let assigned = |p: String| {
        let p = p.replace(r"\p{L}\p{N}_", r"[\p{L}\p{N}_&&\p{Age=15.0}]");
        p.replace(r"\d", r"[\d&&\p{Age=15.0}]")
    };
    let cased = CASED.iter().map(|p| (p, false));
    let all = cased.chain(IGNORE_CASE.iter().map(|p| (p, true)));
    let compile = |(p, i): (&&str, bool)| {
        RegexBuilder::new(&assigned(py_re::re_pattern(p, i)))
            .backtrack_limit(usize::MAX)
            .build()
            .map_err(|e| e.to_string())
    };
    all.map(compile).collect()
});

/// (class key, engine key, plain words) for every problem class, `unknown` last.
const CLASSES: [(&str, &str, &str); 9] = [
    ("close_faces", "thin_gap", "thin gap"),
    (
        "overlap_self_intersection",
        "overlapping_parts",
        "overlapping parts",
    ),
    (
        "surface_crossing",
        "intersecting_surfaces",
        "intersecting surfaces",
    ),
    ("facet_crossing_local", "folded_surface", "folded surface"),
    ("low_quality", "tiny_feature", "tiny or sliver feature"),
    (
        "open_shell_volume",
        "hole_or_open_surface",
        "hole or open surface",
    ),
    (
        "invalid_brep_tolerance",
        "damaged_geometry",
        "damaged geometry",
    ),
    ("closed_periodic_face", "seam_problem", "seam problem"),
    ("unknown", "unidentified", "problem we couldn't identify"),
];

/// `STATUS_WORDS`: what a problem's line says when the engine gave no plain reason of its own.
pub const STATUS_WORDS: [(&str, &str); 3] = [
    ("fixed", "Fixed"),
    ("not_fixed", "Couldn't fix this one"),
    ("left_as_is", "Couldn't fix this one - left as is"),
];

/// `str.isspace` for one character.
fn py_space(c: char) -> bool {
    c.is_whitespace() || ('\x1c'..='\x1f').contains(&c)
}

/// The row of `CLASSES` that `type_key(value)` names.
fn class_of(value: &Value) -> &'static (&'static str, &'static str, &'static str) {
    // Only a non-empty `str` can name a class: `str()` of any other value is never a key.
    let key = value
        .as_str()
        .unwrap_or("")
        .trim_matches(py_space)
        .to_lowercase();
    let known = |(class, engine, _): &&(&str, &str, &str)| key == *class || key == *engine;
    CLASSES.iter().find(known).unwrap_or(&CLASSES[8])
}

/// Port of `leaks` (`src/meshpipeline/contracts/repair_plain.py:93`).
pub fn leaks(text: String) -> Result<bool, String> {
    for rx in GUARDS.as_ref()? {
        if rx.is_match(&text).map_err(|e| e.to_string())? {
            return Ok(true);
        }
    }
    Ok(false)
}

/// Port of `type_key` (`src/meshpipeline/contracts/repair_plain.py:107`).
pub fn type_key(value: serde_json::Value) -> Result<String, String> {
    Ok(class_of(&value).0.to_string())
}

/// Port of `type_words` (`src/meshpipeline/contracts/repair_plain.py:115`).
pub fn type_words(value: serde_json::Value) -> Result<String, String> {
    Ok(class_of(&value).2.to_string())
}

#[cfg(test)]
mod tests {
    use super::*;
    use serde_json::json;

    #[test]
    fn guards_and_words_like_python() {
        let leak = |s: &str| leaks(s.into()) == Ok(true);
        assert!(leak("a snake_case key") && leak("ValueError raised") && leak("the İnp.JSON file"));
        assert!(!leak("We closed a thin gap between two faces."));
        assert_eq!(type_key(json!(" THIN_GAP\u{1c}")), Ok("close_faces".into()));
        assert_eq!(
            type_words(json!(0)),
            Ok("problem we couldn't identify".into())
        );
        assert_eq!(
            GUARDS.as_ref().map(Vec::len),
            Ok(CASED.len() + IGNORE_CASE.len())
        );
    }
}
