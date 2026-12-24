//! The Rust port of `src/meshpipeline/engines/notes_rules.py`: the notes' reader's rules (NOTE-7..14). The model's one
//! `mesh_requirements` answer is checked against the user's own words into the typed requirement set (`check`), with
//! what was dropped and why and what fits no field told, and the words its lines are said in (`rules`).
//!
//! Python's `re` runs as `_sre` runs it (`text`), `difflib`'s ratio as CPython computes it (`difflib`), the answer is
//! read as `json.loads` reads it (brief-rows-rs's `loads`), and a lone surrogate travels as turn-rs's `carry` makes it.

#![forbid(unsafe_code)]

pub mod check;
pub mod difflib;
mod flow;
pub mod rules;
pub mod text;

use serde_json::{Value, json};
use turn_rs::port::carry::{call, out_err, relone, unlone};

pub use rules::R;
use rules::*;

// ------------------------------------------------------------------------------------------------
// the exports

/// Port of `notes_text`.
pub fn notes_text(state: Value) -> Result<Value, String> {
    export([state], |[st]| Ok(json!(notes_of(&st)?)))
}

/// Port of `instead_for`.
pub fn instead_for(quote: Value) -> Result<Value, String> {
    export([quote], |[q]| Ok(json!(instead(&s(&q)?))))
}

/// Port of `replaced_numbers`.
pub fn replaced_numbers(quote: Value) -> Result<Value, String> {
    export([quote], |[q]| {
        Ok(Value::Array(
            replaced(&s(&q)?).into_iter().map(num).collect(),
        ))
    })
}

/// Port of `asks_nothing`.
pub fn asks_nothing(text: Value) -> Result<Value, String> {
    export([text], |[t]| Ok(json!(nothing(&s(&t)?))))
}

/// Port of `prefers_quads`.
pub fn prefers_quads(text: Value) -> Result<Value, String> {
    export([text], |[t]| Ok(json!(prefers(&s(&t)?))))
}

/// Port of `kind_words`.
pub fn kind_words(want: Value, quote: Value) -> Result<Value, String> {
    export([want, quote], |[w, q]| {
        if w == "quads" || w == "triangles" {
            return Ok(json!(kind_row_words(
                w.as_str().unwrap_or_default(),
                &s(&q)?
            )?));
        }
        turn_rs::port::dicts::hashable(&w)?;
        Err(format!("KeyError: {}", repr(&w)?))
    })
}

/// Port of `kind_in_words`.
pub fn kind_in_words(text: Value) -> Result<Value, String> {
    export([text], |[t]| Ok(json!(kind_in(&s(&t)?))))
}

/// Port of `limit_words`.
///
/// `cells` defaults to `False` in the source.
pub fn limit_words(lim: Value, cells: bool) -> Result<Value, String> {
    export([lim], |[l]| Ok(json!(limit_said(&l, cells)?)))
}

/// Port of `empty`.
pub fn empty() -> Result<Value, String> {
    Ok(empty_set())
}

/// Port of `check`.
///
/// `route` defaults to `""` in the source.
pub fn check(arguments: Value, notes: Value, route: Option<Value>) -> Result<Value, String> {
    export(
        [arguments, notes, route.unwrap_or_else(|| json!(""))],
        |[a, n, r]| {
            let (req, dropped, not_applied) = check::check(&s(&a)?, &s(&n)?, &s(&r)?)?;
            Ok(json!({"$tuple": [req, dropped, not_applied]}))
        },
    )
}

/// Port of `counts_before_in`.
pub fn counts_before_in(block: Value) -> Result<Value, String> {
    export([block], |[b]| {
        Ok(Value::Array(
            counts_before(&s(&b)?)?.into_iter().map(num).collect(),
        ))
    })
}

/// Port of `read_by_turn_before`.
pub fn read_by_turn_before(
    value: Option<f64>,
    quote: Value,
    before: Vec<f64>,
) -> Result<Value, String> {
    export([quote], |[q]| {
        Ok(by_turn(value, &s(&q)?, &before).map_or(Value::Null, num))
    })
}

/// Port of `section`.
///
/// `requirements`, `dropped` and `not_applied` default to `None`, `note`, `key` and `source` to `""` in the source.
pub fn section(
    status: Value,
    requirements: Option<Value>,
    dropped: Option<Value>,
    not_applied: Option<Value>,
    note: Option<Value>,
    key: Option<Value>,
    source: Option<Value>,
) -> Result<Value, String> {
    let blank = || json!("");
    let args = [
        status,
        requirements.unwrap_or_default(),
        dropped.unwrap_or_default(),
        not_applied.unwrap_or_default(),
        note.unwrap_or_else(blank),
        key.unwrap_or_else(blank),
        source.unwrap_or_else(blank),
    ];
    export(args, |[st, req, d, na, note, key, src]| {
        section_of(st, &req, &d, &na, note, key, src)
    })
}

/// Port of `not_applied_line`.
pub fn not_applied_line(quote: Value) -> Result<Value, String> {
    export([quote], |[q]| Ok(json!(not_applied_said(&q)?)))
}

/// Port of `not_mesh_words`.
pub fn not_mesh_words(entries: Value) -> Result<Value, String> {
    export([entries], |[e]| Ok(json!(not_mesh_said(&e)?)))
}

/// Port of `apply_strictness`: the entries that named no row; `req` as the call leaves it.
pub fn apply_strictness(req: &mut Value) -> Result<Value, String> {
    let _call = call();
    *req = unlone(std::mem::take(req)).map_err(out_err)?;
    let got = strictness_applied(req);
    *req = relone(std::mem::take(req));
    got.map(|v| relone(Value::Array(v))).map_err(out_err)
}

/// Port of `strictness_words`.
pub fn strictness_words(req: Option<Value>) -> Result<Value, String> {
    export([req.unwrap_or_default()], |[r]| {
        Ok(json!(strictness_said(&r)?))
    })
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn numbers_read_as_written() {
        assert_eq!(numbers("3/8 inch"), vec![0.375]);
        assert!(in_quote(8e6, &counts("max 8 million cells")));
        assert!(in_quote(1e-5, &numbers("first cell 1x10^-5 m")));
        assert_eq!(unit_beside(0.4, "0.4 in"), None);
        assert_eq!(unit_beside(10.0, "10mm"), Some("mm"));
        assert_eq!(g(0.30000000000000004), "0.3");
        assert_eq!(count_said(2_500_000.0), "2.5 million");
        assert_eq!(count_said(500_000.0), "500,000");
    }

    #[test]
    fn clauses_asking_nothing() {
        assert!(nothing("the rest looks good"));
        assert!(nothing("try not to overdo it with the number of cells"));
        assert!(!nothing("finer at the holes"));
        assert_eq!(replaced("3 prism layers instead of 8"), vec![8.0, 8.0]);
        assert_eq!(kind_in("no triangles please"), "quads");
    }
}
