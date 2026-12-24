//! The Rust port of `src/meshpipeline/engines/picked_faces.py` (NOTE-17): words in a note sent with faces picked on
//! the model are for those faces, whatever place they name, unless they say the whole mesh - the faces a quote
//! belongs to (word for word, else the note holding most of its words and all its numbers, NOTE-34), and the place as
//! the user saw it in the face picker's words (cad/part_words `face_said` over cad/face_hits `plain_label`, written
//! here: face-hits-rs would take the checklist's crate built on this one past the checker's 20 path crates).

#![forbid(unsafe_code)]

use notes_rules_rs::port::rules::squash;
use serde_json::{Value, json};
use turn_rs::port::{at, is_mapping, items, joined, str_or_empty, text_at};
use vocabulary_rs::port::truthy;

type R<T> = Result<T, String>;

/// `OWNER_SHARE`, `_TOKEN`; cad/part_words `_FACE_ID`.
const OWNER_SHARE: f64 = 0.75;
notes_rules_rs::rx!(token_rx, r"[a-z]{3,}|\d+(?:[.,]\d+)?", false);
notes_rules_rs::rx!(
    face_id_rx,
    r"^(?:part[ _]?\d+[ _])?(?:face|region)[ _]?\d+$",
    true
);

/// `said(n)` (contracts/user_notes).
fn said(n: &Value) -> R<String> {
    user_notes_rs::port::said_plain(n.clone())
}

/// `_tokens`: the words of three letters and more and the numbers of a text (a decimal comma read as a point).
fn tokens(text: &str) -> Vec<String> {
    let low = display_names_rs::port::lower(text);
    let mut out: Vec<String> = Vec::new();
    for t in token_rx().texts(&low) {
        let t = t.replace(',', ".");
        if !out.contains(&t) {
            out.push(t);
        }
    }
    out
}

/// The notes with faces picked, as `for n in notes or ()` meets them: (the note, its words squashed, its faces -
/// `_carrying` lists them all at once; `owner_note`'s candidates, no mark's note among them, only when one is taken).
fn carrying(notes: &Value, marks: bool) -> R<Vec<(Value, String, Vec<Value>)>> {
    let mut out = Vec::new();
    for n in items(notes)? {
        if is_mapping(&n) && truthy(&at(&n, "faces")?) {
            if !marks && user_notes_rs::port::mark_of(n.clone())?.is_some_and(|m| truthy(&m)) {
                continue;
            }
            let text = squash(&said(&n)?);
            let faces = if marks { faces_of(&n)? } else { Vec::new() };
            out.push((n, text, faces));
        }
    }
    Ok(out)
}

/// `list(n.get("faces") or ())`.
fn faces_of(n: &Value) -> R<Vec<Value>> {
    items(&at(n, "faces")?)
}

/// Port of `picked_where` (`src/meshpipeline/engines/picked_faces.py:20`).
pub fn picked_where(faces: Value) -> Result<String, String> {
    let faces = items(&faces)?;
    let mut said = Vec::new();
    for f in &faces {
        let w = face_said(&text_at(f, "label")?);
        if !w.is_empty() {
            said.push(w);
        }
    }
    let head = if faces.len() == 1 {
        "the face you picked".to_owned()
    } else {
        format!("the {} faces you picked", faces.len())
    };
    if said.is_empty() {
        return Ok(head);
    }
    let more = if said.len() > 3 { "; ..." } else { "" };
    Ok(format!(
        "{head} ({}{more})",
        said[..said.len().min(3)].join("; ")
    ))
}

/// cad/part_words `face_said`: a picked face in the face picker's own words, '' for a label that is only its id.
fn face_said(label: &str) -> String {
    let s = joined(label);
    if s.is_empty() || face_id_rx().match_at(&s, 0).is_some() {
        return String::new();
    }
    let plain = plain_label(&s);
    if plain != s {
        return plain;
    }
    match s.split_once(" \u{b7} ") {
        Some((head, _)) if face_id_rx().match_at(head, 0).is_some() => String::new(),
        _ => s,
    }
}

/// cad/face_hits `plain_label`: "Face 27 · round Ø6.35 mm" as "the round face, Ø6.35 mm".
fn plain_label(s: &str) -> String {
    let Some((_, what)) = s.split_once(" \u{b7} ") else {
        return s.to_owned();
    };
    let (word, mut rest) = what.split_once(' ').unwrap_or((what, ""));
    if word == "rounded" && rest.starts_with("edge") {
        rest = rest[4..]
            .trim_matches(|c: char| c.is_whitespace() || ('\u{1c}'..='\u{1f}').contains(&c));
    }
    let kind = match word {
        "flat" => "flat face",
        "round" => "round face",
        "ball" => "ball-shaped face",
        "tapered" => "tapered face",
        "rounded" => "rounded edge",
        "curved" => "curved face",
        _ => return s.to_owned(),
    };
    if rest.is_empty() {
        format!("the {kind}")
    } else {
        format!("the {kind}, {rest}")
    }
}

/// Port of `owner_note` (`src/meshpipeline/engines/picked_faces.py:51`).
pub fn owner_note(quote: Value, notes: Value) -> Result<Option<Value>, String> {
    let cands = carrying(&notes, false)?;
    let q = squash(&str_or_empty(&quote)?);
    if let Some((n, _, _)) = cands
        .iter()
        .find(|(_, text, _)| q.chars().count() >= 2 && text.contains(&q))
    {
        return Ok(Some(n.clone()));
    }
    let qt = tokens(&str_or_empty(&quote)?);
    let digit = |t: &&String| t.chars().next().is_some_and(user_notes_rs::port::is_digit);
    let nums: Vec<&String> = qt.iter().filter(digit).collect();
    if qt.len() < 2 {
        return Ok(None);
    }
    let (mut best, mut share) = (None, 0.0);
    for (n, _, _) in &cands {
        let nt = tokens(&said(n)?);
        let shared = qt.iter().filter(|t| nt.contains(t)).count();
        #[expect(
            clippy::cast_precision_loss,
            reason = "counts of words, as Python divides them"
        )]
        let s = shared as f64 / qt.len() as f64;
        if nums.iter().all(|t| nt.contains(t)) && s > share {
            (best, share) = (Some(n.clone()), s);
        }
    }
    Ok(best.filter(|_| share >= OWNER_SHARE))
}

/// Port of `faces_for` (`src/meshpipeline/engines/picked_faces.py:73`).
pub fn faces_for(quote: Value, notes: Value) -> Result<Option<Vec<Value>>, String> {
    let carried = carrying(&notes, true)?;
    let q = squash(&str_or_empty(&quote)?);
    if let Some((_, _, faces)) = carried
        .iter()
        .find(|(_, text, _)| q.chars().count() >= 2 && text.contains(&q))
    {
        return Ok(Some(faces.clone()));
    }
    if notes.is_null() {
        return Ok(None);
    }
    match owner_note(quote, notes)? {
        Some(owner) => faces_of(&owner).map(Some),
        None => Ok(None),
    }
}

/// Port of `picked_for` (`src/meshpipeline/engines/picked_faces.py:79`).
pub fn picked_for(quote: Value, notes: Value) -> Result<Option<Vec<Value>>, String> {
    if ask_words_rs::port::says_whole_mesh(quote.clone())? {
        return Ok(None);
    }
    faces_for(quote, notes)
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn a_face_known_only_by_its_id_is_not_named() {
        assert_eq!(face_said("Face_9"), "");
        assert_eq!(
            face_said("Face 9 \u{b7} flat 143 mm"),
            "the flat face, 143 mm"
        );
        assert_eq!(face_said("Region 3 \u{b7} odd"), "");
        assert_eq!(face_said("the lid"), "the lid");
    }

    #[test]
    fn the_place_of_many_faces() {
        let faces = json!([{"id": "F1"}, {"id": "F2", "label": "lid"}]);
        assert_eq!(picked_where(faces).unwrap(), "the 2 faces you picked (lid)");
    }

    #[test]
    fn tokens_read_a_decimal_comma_as_a_point() {
        assert_eq!(tokens("2,5 mm on The LID"), vec!["2.5", "the", "lid"]);
    }
}
