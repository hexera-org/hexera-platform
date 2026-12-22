//! The Rust port of `src/meshpipeline/application/mesh_as_table.py`: whether the user's words ask for a shell or a solid
//! mesh - the fixed word table, with a shell asked and some of the part kept solid read as a shell.

#![forbid(unsafe_code)]

use std::sync::OnceLock;

use display_names_rs::port::lower;
use said_kind_rs::port::{Words, fold};
use serde_json::{Value, json};
use vocabulary_rs::port::str_or_empty;

/// A pattern of this module, compiled once.
macro_rules! rx {
    ($pattern:ident) => {{
        static R: OnceLock<Words> = OnceLock::new();
        R.get_or_init(|| Words::new($pattern))
    }};
}

fn space(c: char) -> bool {
    c.is_whitespace() || ('\u{1C}'..='\u{1F}').contains(&c)
}

/// A text as the table reads it: its words single-spaced, and the same folded for the patterns.
struct Said {
    text: String,
    folded: String,
}

impl Said {
    fn new(text: &str) -> Self {
        let words: Vec<&str> = text.split(space).filter(|w| !w.is_empty()).collect();
        let text = words.join(" ");
        Self {
            folded: fold(&text),
            text,
        }
    }

    /// `_hits`: `[m.group(0).strip().lower() for m in rx.finditer(text)]`.
    fn hits(&self, rx: &Words) -> Vec<String> {
        let of = |(from, to): (usize, usize)| -> String {
            self.text.chars().skip(from).take(to - from).collect()
        };
        rx.spans(&self.folded)
            .into_iter()
            .map(|s| lower(of(s).trim_matches(' ')))
            .collect()
    }
}

pub const SHELL_WORDS: &str = concat!(
    r"\bshells?\b(?![- ]and[- ]tube)(?! side)|\bshelled\b|\b2-?d\b(?! (drawing|sketch|plane|axisym|section|",
    r"profile))|\bmid[- ]?surfaces?\b|\bmid[- ]?planes?\b|\bplate[- ](model|elements?|mesh)\b|\bfemap shell|",
    r"\bcquad4?\b|\bctria3?\b|\bpshell\b|\bshell ?(181|63|281|93|208|209)\b|\bs4r?\b|",
    r"\bs3r?\b(?=\s*(elements?\b|/\s*s4|,\s*s4|\s+(and|or)\s+s4))|\b(mesh\w*|model\w*|ideali[sz]\w*|",
    r"represent\w*|treat\w*)\b(\s+[\w-]+){0,3}?\s+(as|with|using|by|into)\s+(\w+\s+)?plates\b|",
    r"\bsheet[- ]metal shell|\bthin[- ]shell"
);

pub const SOLID_WORDS: &str = concat!(
    r"\bsolid\b(?! (mechanics|part\b))(?!works)|\bsolid (mesh|model|elements?)\b|\b3-?d (mesh|elements?|",
    r"tets?|tetra\w*|hex\w*|bricks?|solid)\b|\btets?\b|\btetra(s|hedral?|hedra|hedrons?)?\b|\b(?:hex(?:a|",
    r"es)?(?![- ]?(?:nuts?|bolts?|heads?|keys?|sockets?|screws?|bars?|stock|shafts?|standoffs?|spacers?|",
    r"caps?|drives?|wrench\w*|bits?|holes?|pockets?|bosses|boss|recess\w*|walls?|work|layers?|patterns?|",
    r"houses?|buildings?|paving|pavers?|cores?)\b)|hexahedr\w*|bricks?(?![- ]?(?:nuts?|bolts?|heads?|keys?|",
    r"sockets?|screws?|bars?|stock|shafts?|standoffs?|spacers?|caps?|drives?|wrench\w*|bits?|holes?|pockets?|",
    r"bosses|boss|recess\w*|walls?|work|layers?|patterns?|houses?|buildings?|paving|pavers?|cores?)\b)|chexa|",
    r"c3d(?:8|20|27)\w*)\b|\bc3d\d+\w*\b|\bctetra\b|\bsolid ?18[57]\b"
);

const NEGATED: &str = concat!(
    r"\b(no|not|without|never|don'?t|do not|instead of|rather than|avoid)\b(\s+\w+){0,3}?\s+(shells?|2-?d|",
    r"mid-?surfaces?|plates?|solids?|3-?d|tets?|tetra\w*|\b(?:hex(?:a|es)?(?![- ]?(?:nuts?|bolts?|heads?|",
    r"keys?|sockets?|screws?|bars?|stock|shafts?|standoffs?|spacers?|caps?|drives?|wrench\w*|bits?|holes?|",
    r"pockets?|bosses|boss|recess\w*|walls?|work|layers?|patterns?|houses?|buildings?|paving|pavers?|",
    r"cores?)\b)|hexahedr\w*|bricks?(?![- ]?(?:nuts?|bolts?|heads?|keys?|sockets?|screws?|bars?|stock|",
    r"shafts?|standoffs?|spacers?|caps?|drives?|wrench\w*|bits?|holes?|pockets?|bosses|boss|recess\w*|walls?|",
    r"work|layers?|patterns?|houses?|buildings?|paving|pavers?|cores?)\b)|chexa|c3d(?:8|20|27)\w*)\b)\b"
);

const CLAUSES: &str = r"[.;,:\n()]|\s-\s|\b(?:and|but|while|with|whereas|then)\b";

const KEEP_SOLID: &str = concat!(
    r"\b(keep|keeps|kept|keeping|leave|leaves|left|leaving|stay|stays|stayed|staying|remain|remains|",
    r"remaining|retain|retains|retained|retaining)\b|\b(thick|thicker|thickest|chunky|bulky|massive|",
    r"stocky)\b|\b(the rest|everything else|all (the )?others?|all other|otherwise|elsewhere|",
    r"anything else)\b|\b(except|apart from|other than|excluding|save for)\b|\b(can'?t|cannot|can not|",
    r"could ?n[o']t|unable|impossible|not possible|too)\b"
);

const BODY_NOUNS: &str = concat!(
    r"\b(plates?|base|baseplate|bottom|top|lid|blocks?|brackets?|bolts?|screws?|fasteners?|nuts?|washers?|",
    r"inserts?|bosses|boss|lugs?|hubs?|shafts?|pins?|frames?|fittings?|flanges?|ribs?|cores?|castings?|",
    r"mounts?|housings?|regions?|areas?|sections?|features?|corners?|joints?|welds?|beams?|struts?|posts?|",
    r"columns?|rails?|spacers?|standoffs?|brackets?|interfaces?|clamps?)\b"
);

const CANNOT_BE_SHELL: &str = concat!(
    r"\b(can'?t|cannot|can not|could ?n[o']t|won'?t|",
    r"will not)\s+(be\s+)?(made\s+)?(into\s+)?(an?\s+)?(shell\w*|mid-?surface\w*|plates?)\b"
);

/// `solid_is_kept` of folded words: every solid word sits in a clause that keeps part of the model solid.
fn keeps_solid(folded: &str) -> bool {
    let (mut clauses, mut from) = (Vec::new(), 0);
    for (start, end) in rx!(CLAUSES).spans(folded) {
        clauses.push(&folded[from..start]);
        from = end;
    }
    clauses.push(&folded[from..]);
    let solid = |c: &&str| rx!(SOLID_WORDS).found(c);
    let shell = |c: &&str| rx!(SHELL_WORDS).found(c);
    let kept = |c: &&str| rx!(KEEP_SOLID).found(c) || (rx!(BODY_NOUNS).found(c) && !shell(c));
    clauses.iter().any(solid)
        && clauses.iter().filter(|c| solid(c)).all(kept)
        && clauses.iter().any(|c| shell(c) && !solid(c))
}

/// `_kept_solid_clause`: a clause whose solid words keep something solid inside a shell ask, never the whole part.
pub fn kept_solid_clause(clause: &str) -> bool {
    let folded = Said::new(clause).folded;
    let shell = rx!(SHELL_WORDS).found(&folded);
    rx!(KEEP_SOLID).found(&folded) || (rx!(BODY_NOUNS).found(&folded) && !shell)
}

/// Port of `solid_is_kept`: whether the words ask for a shell with some of the part kept solid.
pub fn solid_is_kept(text: String) -> Result<bool, String> {
    Ok(keeps_solid(&Said::new(&text).folded))
}

/// `mesh_as_of`: ("shell", "solid" or "", why, whether the table could not read the words alone).
pub fn mesh_as(text: &str) -> (&'static str, String, bool) {
    let said = Said::new(text);
    if said.text.is_empty() {
        return ("", String::new(), false);
    }
    let (shell, solid) = (said.hits(rx!(SHELL_WORDS)), said.hits(rx!(SOLID_WORDS)));
    let mut rest = said.folded.clone();
    for (start, end) in rx!(CANNOT_BE_SHELL).spans(&said.folded).into_iter().rev() {
        rest.replace_range(start..end, " ");
    }
    if rx!(NEGATED).found(&rest) {
        return (
            "",
            format!("taken back: {}", said.hits(rx!(NEGATED)).join(", ")),
            true,
        );
    }
    let both = [shell.clone(), solid.clone()].concat().join(", ");
    match (shell.is_empty(), solid.is_empty()) {
        (false, true) => ("shell", format!("shell words: {both}"), false),
        (true, false) => ("solid", format!("solid words: {both}"), false),
        (false, false) if keeps_solid(&said.folded) => (
            "shell",
            format!("a shell, with some kept solid: {both}"),
            false,
        ),
        (false, false) => ("", format!("both: {both}"), true),
        (true, true) => ("", "no mesh-as words".to_owned(), false),
    }
}

/// Port of `mesh_as_of_data`: what the words say about meshing the part as a shell or a solid.
pub fn mesh_as_of_data(text: String) -> Result<Value, String> {
    let (value, why, unsure) = mesh_as(&text);
    let by = if value.is_empty() { "" } else { "table" };
    Ok(json!({ "value": value, "by": by, "why": why, "unsure": unsure }))
}

/// Port of `mesh_as_answer`: a model's or a form's answer, "shell", "solid" or "".
pub fn mesh_as_answer(value: Value) -> Result<String, String> {
    let v = lower(str_or_empty(&value)?.trim_matches(space));
    let v = v.trim_matches(['.', '"', '\'', ' ']);
    Ok(if v == "shell" || v == "solid" { v } else { "" }.to_owned())
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn a_shell_with_some_kept_solid_is_a_shell() {
        assert_eq!(
            mesh_as("Shell every panel, keep thick regions solid").0,
            "shell"
        );
        assert_eq!(
            mesh_as("shells on the panels, a hexa bottom plate").0,
            "shell"
        );
        assert!(mesh_as("no tets please").2);
        assert!(kept_solid_clause("keep the rest solid"));
        assert!(!kept_solid_clause("a solid mesh of the part"));
        assert_eq!(mesh_as_answer(json!(" Shell. ")), Ok("shell".to_owned()));
    }
}
