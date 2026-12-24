//! The Rust port of `src/meshpipeline/application/fea_check.py`: what the FEA stage shows for a part - its bodies, what
//! the clean check found and whether it stops the stage, the measurement, the sizing and, for an assembly, its parts
//! and where they meet - and which stage a session's check opens on.

#![forbid(unsafe_code)]

use std::collections::BTreeSet;

use display_names_rs::port::lower;
use num_bigint::BigInt;
use serde_json::{Map, Value, json};
use turn_rs::port::dicts::{dict_value, items_of, py_type};
use turn_rs::port::{at, equal, is_mapping, py_int, py_str, str_or_empty};
use vocabulary_rs::port::truthy;

mod assembly;
mod plan;
pub mod py;
pub mod surface;

use py::{
    R, Seen, count, flag, get, go, int_or_none, list_or, or_empty, shown, strip, text, un, un_o,
};
use surface::{CAD_CHECK, MEASURE};

/// `_BREP_FORMATS`: a Rhino model is read as CAD.
const BREP_FORMATS: [&str; 6] = ["step", "stp", "iges", "igs", "brep", "3dm"];

/// Port of `body_count`: how many solid bodies the scout found; None unknown.
pub fn body_count(facts: Option<Value>) -> Result<Value, String> {
    go(|| Ok(bodies(&or_empty(&un_o(facts)?))?.map(|n| int_value(&n))))
}

fn bodies(facts: &Value) -> R<Option<BigInt>> {
    int_or_none(&at(facts, "solids")?)
}

/// Whether the file is CAD the clean check read as CAD, by the facts and their `validity`.
fn brep(facts: &Value, validity: &Value) -> R<bool> {
    let format = lower(&str_or_empty(&at(facts, "source_format")?)?);
    Ok(BREP_FORMATS.contains(&format.as_str()) && at(validity, "kind")? != "triangles")
}

/// The codes of the clean check's errors.
fn errors(validity: &Value) -> R<BTreeSet<String>> {
    let mut out = BTreeSet::new();
    for r in turn_rs::port::items(&at(validity, "reasons")?)?
        .iter()
        .filter(|r| is_mapping(r))
    {
        if surface::error(r)? {
            out.insert(py_str(&at(r, "code")?)?);
        }
    }
    Ok(out)
}

/// `has_solid`: whether a closed solid can be read from the file.
pub fn solid(facts: &Value) -> R<bool> {
    let f = or_empty(facts);
    let v = or_empty(&at(&f, "validity")?);
    let n = bodies(&f)?;
    let brep = brep(&f, &v)?;
    if brep && n.is_some_and(|n| n >= BigInt::from(1)) {
        return Ok(true);
    }
    let kind = at(&v, "kind")?;
    if kind == "unchecked" || kind == "check_failed" || at(&v, "clean")?.is_null() {
        return Ok(true);
    }
    let found = errors(&v)?;
    let open = ["open_shell", "open_boundary", "zero_volume", "flat"]
        .iter()
        .any(|c| found.contains(*c));
    Ok(!(open || !brep && found.contains("non_manifold_edges")))
}

/// Port of `check_live`: whether the stored check is still running (pending or scouted) - its FEA measurement may
/// still come.
pub fn check_live(stored: Option<Value>) -> Result<Value, String> {
    go(|| {
        let status = str_or_empty(&at(&or_empty(&un_o(stored)?), "status")?)?;
        Ok(status == "pending" || status == "scouted")
    })
}

/// Port of `has_solid`.
pub fn has_solid(facts: Option<Value>) -> Result<Value, String> {
    go(|| solid(&un_o(facts)?))
}

/// `assembly_codes`: closed solids of a CAD assembly passing into each other are its joins, never a problem.
pub fn own_codes(facts: &Value) -> R<Vec<String>> {
    let v = or_empty(&at(facts, "validity")?);
    let n = bodies(facts)?;
    let own = brep(facts, &v)? && n.is_some_and(|n| n > BigInt::from(1));
    Ok(if own {
        vec!["bodies_overlap".into()]
    } else {
        Vec::new()
    })
}

/// Port of `assembly_codes`.
pub fn assembly_codes(facts: Option<Value>) -> Result<Value, String> {
    go(|| Ok(json!({ "$set": own_codes(&or_empty(&un_o(facts)?))? })))
}

/// `problem_codes`: the clean check's error codes less the assembly's own.
fn problems(f: &Value) -> R<BTreeSet<String>> {
    let mut found = errors(&or_empty(&at(f, "validity")?))?;
    for own in own_codes(f)? {
        found.remove(&own);
    }
    Ok(found)
}

/// Port of `problem_codes`.
pub fn problem_codes(facts: Option<Value>) -> Result<Value, String> {
    go(|| Ok(json!({ "$set": problems(&or_empty(&un_o(facts)?))? })))
}

/// `NOT_SOLID_REASONS`: what the clean check found that rules a closed solid out, worst first.
const NOT_SOLID_REASONS: [(&str, &str); 7] = [
    ("open_shell", "its faces do not close around a volume"),
    (
        "open_boundary",
        "its surface has open edges - holes in the skin",
    ),
    ("zero_volume", "it encloses no volume"),
    ("flat", "it is flat"),
    (
        "bodies_overlap",
        "separate pieces of it pass into each other",
    ),
    ("non_manifold_edges", "some edges join more than two faces"),
    (
        "non_manifold_vertices",
        "some surfaces touch only at a point",
    ),
];
const WAY_OUT_SOLID: &str = "To go on, upload the part as one closed solid (a STEP from your CAD, or a watertight STL). If \
                             it is for a fluid flowing around or through it (CFD), the next message here is read for that.";
const WAY_OUT_SOLID_OPUS: &str =
    "To go on, upload the part as one closed solid (a STEP from your CAD, or a watertight STL).";
const UNREAD_WAY_OUT_OPUS: &str =
    "To go on, upload the part as one closed solid (a STEP from your CAD).";
/// engines/fea_engineer.NEXT_STEP.
const NEXT_STEP: &str = "Opus reads your next message here and puts its plan on the part's card; the card's Proceed builds it.";
const TRY_ANYWAY: &str = "The mesh will be tried anyway: if it fails at that spot, the part needs CAD repair there; if \
                          it succeeds, the result notes the spot.";
const NOT_CLEAN: &str = "The geometry is not clean.";
/// `_SHOWN_KEYS`: what the stage needs of a hot spot.
const SHOWN_KEYS: [&str; 10] = [
    "id",
    "type",
    "shape",
    "radius_mm",
    "angle_deg",
    "length_mm",
    "depth_mm",
    "faces",
    "at_mm",
    "capped",
];
/// `_NOUNS`: hot-spot words, one and many, in the order they are said.
const NOUNS: [(&str, &str, &str); 4] = [
    ("hole", "hole", "holes"),
    ("fillet", "fillet", "fillets"),
    ("notch", "notch or groove", "notches or grooves"),
    (
        "sharp_corner",
        "sharp inside corner",
        "sharp inside corners",
    ),
];
/// `FLOW_ONLY_KEYS`: what a flow check proposes that an FEA part has none of.
const FLOW_ONLY_KEYS: [&str; 15] = [
    "openings",
    "openings_reason",
    "seed_point_m",
    "seed_point_mm",
    "flow",
    "flow_axis",
    "flow_axis_confidence",
    "flow_axis_from",
    "flow_axis_guessed",
    "flow_question",
    "grounded",
    "reference_length_mm",
    "extents",
    "inside",
    "notes",
];

/// An int as the bindings carry it.
fn int_value(n: &BigInt) -> Value {
    turn_rs::port::int(n)
}

/// Port of `stage_route`.
pub fn stage_route(
    stored: Option<Value>,
    messages: Value,
    opus: Option<Value>,
) -> Result<Value, String> {
    go(|| route(un_o(stored)?, un(messages)?, opus.map(un).transpose()?))
}

/// `stage_route`: which stage the check opens on - "thermal", "fea", "flow", or "" while the purpose is open.
fn route(stored: Value, messages: Value, opus: Option<Value>) -> R<String> {
    if get(&stored, "check_mode")? == "thermal" {
        return Ok("thermal".into());
    }
    for m in turn_rs::port::items(&messages)? {
        if turn_rs::port::is_mapping(&m) && geometry_declaration_rs::port::is_declaration(m)? {
            let fea = geometry_declaration_rs::port::fea_declared(Some(messages))?;
            return Ok(if fea { "fea" } else { "flow" }.into());
        }
    }
    if let Some(opus) = opus {
        let own = opus == "fea" || opus == "flow";
        return Ok(if own { shown(&opus)? } else { String::new() });
    }
    let route = at(&purpose_map_rs::port::reading_for_data(messages)?, "route")?;
    if !["flow", "fea", "electronics"].iter().any(|r| route == *r) {
        return Ok(String::new());
    }
    Ok(if route == "fea" { "fea" } else { "flow" }.into())
}

/// Port of `sewn_body_count`: how many bodies a file of loose surfaces sews into; None otherwise.
pub fn sewn_body_count(facts: Option<Value>) -> Result<Value, String> {
    go(|| Ok(sewn(&un_o(facts)?)?.map(|n| int_value(&n))))
}

fn sewn(facts: &Value) -> R<Option<BigInt>> {
    let rec = get(facts, MEASURE)?;
    int_or_none(&if is_mapping(&rec) {
        at(&rec, "bodies_sewn")?
    } else {
        Value::Null
    })
}

/// `piece_count`: how many separate pieces the clean check found; None when it did not count them.
fn pieces(facts: &Value) -> R<Option<BigInt>> {
    int_or_none(&get(&get(&get(facts, "validity")?, "measured")?, "bodies")?)
}

/// `x or fallback` for a str.
fn or_text(said: String, fallback: &str) -> String {
    if said.is_empty() {
        fallback.into()
    } else {
        said
    }
}

/// `clean_words`: the CAD check in plain words - (clean yes/no/unknown, one sentence).
fn clean_of(facts: &Value) -> R<(Value, String)> {
    let f = or_empty(facts);
    let either = |c: &Value| equal(c, &json!(true)) || equal(c, &json!(false));
    if !py::contains(&f, CAD_CHECK)? {
        let v = or_empty(&at(&f, "validity")?);
        let (clean, summary) = (at(&v, "clean")?, text(&at(&v, "summary")?)?);
        let kind = at(&v, "kind")?;
        if kind == "unchecked" || kind == "check_failed" || !either(&clean) {
            return Ok((Value::Null, or_text(summary, surface::UNCHECKED_SUMMARY)));
        }
        let fallback = if truthy(&clean) {
            surface::CLEAN_SUMMARY
        } else {
            NOT_CLEAN
        };
        return Ok((clean, or_text(summary, fallback)));
    }
    let v = or_empty(&at(&f, CAD_CHECK)?);
    let (clean, summary) = (at(&v, "clean")?, text(&at(&v, "summary")?)?);
    if !either(&clean) {
        return Ok((Value::Null, or_text(summary, surface::UNCHECKED_SUMMARY)));
    }
    if clean == Value::Bool(true) {
        return Ok((json!(true), or_text(summary, surface::CLEAN_SUMMARY)));
    }
    Ok((json!(false), or_text(summary, NOT_CLEAN)))
}

/// Port of `clean_words`.
pub fn clean_words(facts: Option<Value>) -> Result<Value, String> {
    go(|| Ok(json!({ "$tuple": clean_of(&un_o(facts)?)? })))
}

/// Port of `declared_clean`.
pub fn declared_clean(
    facts: Option<Value>,
    messages: Option<Value>,
    opus: Option<Value>,
) -> Result<Value, String> {
    go(|| declared(un_o(facts)?, un_o(messages)?, flag(opus, false)))
}

/// `declared_clean`: the clean check's sentence for the confirmation's declaration.
fn declared(facts: Value, messages: Value, opus: bool) -> R<String> {
    let messages = if opus { Value::Null } else { messages };
    if surface::is_surface(&facts, &messages)? {
        let said = at(
            &surface::clean_view(&facts)?.unwrap_or_else(|| json!({})),
            "clean_summary",
        )?;
        return if truthy(&said) {
            shown(&said)
        } else {
            Ok(surface::DECLARED_CLEAN.into())
        };
    }
    let (clean, said) = clean_of(&facts)?;
    let blocked = block(&facts, &messages, true, opus)?.0;
    let found = if blocked.is_empty() {
        warns(&facts, opus)?
    } else {
        Vec::new()
    };
    let short = line(&facts, &clean, !blocked.is_empty(), Some(!found.is_empty()))?;
    if short == "Not checked" {
        return Ok(if lower(&said).starts_with("not checked") {
            said
        } else {
            format!("Not checked: {said}")
        });
    }
    if short == "Clean" || said.contains(short.trim_end_matches('.')) {
        return Ok(said);
    }
    Ok(format!("{short}. {said}"))
}

/// `not_solid_message`: the plain message for a file that is not one closed solid; "" otherwise.
fn not_solid(facts: &Value) -> R<String> {
    if solid(facts)? {
        return Ok(String::new());
    }
    let f = or_empty(facts);
    let v = or_empty(&at(&f, "validity")?);
    let errors = problems(&f)?;
    let n = bodies(&f)?;
    let brep = brep(&f, &v)?;
    let mut said: Vec<&str> = NOT_SOLID_REASONS
        .iter()
        .filter(|r| errors.contains(r.0))
        .map(|r| r.1)
        .collect();
    if brep && n == Some(BigInt::from(0)) && said.is_empty() {
        said.push("the file holds faces but no solid");
    }
    if said.is_empty() {
        return Ok(String::new());
    }
    let mut why = said[..said.len().min(2)].join(" and ");
    if let Some(n) = n.filter(|n| *n > BigInt::from(1))
        && at(&v, "kind")? == "triangles"
    {
        why = format!("it is made of {n} separate surface pieces, and {why}");
    }
    Ok(format!(
        "This is a surface, not a closed solid: {why}, so no solid can be meshed from it as it is."
    ))
}

/// Port of `not_solid_message`.
pub fn not_solid_message(facts: Option<Value>) -> Result<Value, String> {
    go(|| not_solid(&un_o(facts)?))
}

/// `_suspects`: a fold, or faces crossing that two measures confirm and the repair's inspection did not name.
fn suspects(f: &Value) -> R<Vec<Value>> {
    let raw = at(f, MEASURE)?;
    let repair_said = count(&get(&at(f, CAD_CHECK)?, "count")?)? > BigInt::from(0);
    let listed = if is_mapping(&raw) {
        turn_rs::port::items(&at(&raw, "suspects")?)?
    } else {
        Vec::new()
    };
    let mut out = Vec::new();
    for s in listed.into_iter().filter(is_mapping) {
        if at(&s, "kind")? == "fold" || truthy(&at(&s, "confirmed")?) && !repair_said {
            out.push(s);
        }
    }
    Ok(out)
}

/// `_part_names`: each assembly part's id and its name from the file.
fn part_names(f: &Value) -> R<Vec<(String, String)>> {
    let raw = at(f, MEASURE)?;
    let rec = if is_mapping(&raw) {
        at(&raw, "assembly")?
    } else {
        Value::Null
    };
    let mut out: Vec<(String, String)> = Vec::new();
    for p in turn_rs::port::items(&get(&rec, "parts")?)?
        .iter()
        .filter(|p| is_mapping(p))
    {
        let (id, name) = (shown(&at(p, "id")?)?, str_or_empty(&at(p, "name")?)?);
        match out.iter_mut().find(|(k, _)| *k == id) {
            Some(slot) => slot.1 = name,
            None => out.push((id, name)),
        }
    }
    Ok(out)
}

/// `names.get(pid, "")`.
fn name_of<'a>(names: &'a [(String, String)], pid: &str) -> &'a str {
    names
        .iter()
        .find(|(k, _)| k == pid)
        .map_or("", |(_, v)| v.as_str())
}

/// `(body_count(f) or 0) > 1`.
fn many(f: &Value) -> R<bool> {
    Ok(bodies(f)?.is_some_and(|n| n > BigInt::from(1)))
}

/// `warnings`: what the CAD check found on a part a closed solid can be read from - each a warning, never a stop.
fn warns(facts: &Value, opus: bool) -> R<Vec<String>> {
    let f = or_empty(facts);
    if !solid(&f)? {
        return Ok(Vec::new());
    }
    let loose = surface::stage_warning(&f)?;
    let mut out: Vec<String> = if loose.is_empty() {
        Vec::new()
    } else {
        vec![loose]
    };
    out.extend(surface::problem_lines(&f)?);
    let (names, many) = (part_names(&f)?, many(&f)?);
    let mut seen = Seen::default();
    for sus in suspects(&f)? {
        let kind = at(&sus, "kind")?;
        let body = count(&at(&sus, "body")?)?;
        let faces = py::sorted(list_or(&at(&sus, "faces")?)?)?;
        if !seen.add(json!({ "$tuple": [kind, int_value(&body), { "$tuple": faces }] }))? {
            continue;
        }
        let pid = format!("Part_{}", count(&at(&sus, "body")?)?);
        let who = if many && truthy(&at(&sus, "body")?) {
            let name = name_of(&names, &pid);
            if name.is_empty() {
                pid
            } else {
                format!("Part {name} ({pid})")
            }
        } else {
            "The part".into()
        };
        out.push(surface::suspect_words(&sus, &who)?);
    }
    if !py::contains(&f, CAD_CHECK)? {
        let found = errors(&or_empty(&at(&f, "validity")?))?;
        let said: Vec<&str> = NOT_SOLID_REASONS
            .iter()
            .filter(|r| found.contains(r.0) && !(r.0 == "bodies_overlap" && many))
            .map(|r| r.1)
            .collect();
        if !said.is_empty() {
            let said = said[..said.len().min(2)].join(" and ");
            out.push(format!(
                "The clean check says {said}, though a solid can be read from the file."
            ));
        }
    }
    if !out.is_empty() && !opus {
        out.push(TRY_ANYWAY.into());
    }
    Ok(out)
}

/// Port of `warnings`.
pub fn warnings(facts: Option<Value>, opus: Option<Value>) -> Result<Value, String> {
    go(|| warns(&un_o(facts)?, flag(opus, false)))
}

/// `blocker`: (what stops version 1, its kind, the way on).
fn block(facts: &Value, messages: &Value, live: bool, opus: bool) -> R<(String, String, String)> {
    let none = Value::Null;
    let messages = if opus { &none } else { messages };
    let three = |a: &str, b: &str, c: &str| Ok((a.to_owned(), b.to_owned(), c.to_owned()));
    if surface::is_surface(facts, messages)? {
        return three("", "", "");
    }
    if surface::is_gap(facts, messages)? && !solid(facts)? {
        return three(
            surface::GAP_WORDS,
            "gap",
            if opus {
                surface::GAP_WAY_OUT_OPUS
            } else {
                surface::GAP_WAY_OUT
            },
        );
    }
    let surface = not_solid(facts)?;
    if surface.is_empty() {
        return three("", "", "");
    }
    if surface::reading_pending(facts, live)? {
        return three(surface::PENDING_WORDS, surface::PENDING_KIND, "");
    }
    let unread = surface::unread_why(facts, live)?;
    let way = match (opus, unread.is_empty()) {
        (true, true) => format!("{WAY_OUT_SOLID_OPUS} {NEXT_STEP}"),
        (true, false) => format!("{UNREAD_WAY_OUT_OPUS} {NEXT_STEP}"),
        (false, true) => WAY_OUT_SOLID.into(),
        (false, false) => surface::UNREAD_WAY_OUT.into(),
    };
    if !unread.is_empty() {
        let words = format!(
            "This file has no closed solid, and it could not be read as a surface to mesh as a shell: {unread}."
        );
        return Ok((words, surface::UNREAD_KIND.into(), way));
    }
    Ok((surface, "surface".into(), way))
}

/// Port of `blocker`.
pub fn blocker(
    facts: Option<Value>,
    messages: Option<Value>,
    live: Option<Value>,
    opus: Option<Value>,
) -> Result<Value, String> {
    go(|| {
        Ok(
            json!({ "$tuple": block(&un_o(facts)?, &un_o(messages)?, flag(live, true), flag(opus, false))? }),
        )
    })
}

/// `clean_line`: the CAD check in one short line for the stage.
fn line(facts: &Value, clean: &Value, blocked: bool, found: Option<bool>) -> R<String> {
    if blocked {
        return Ok("Not a closed solid".into());
    }
    let f = or_empty(facts);
    if let Some(loose) = surface::loose_of(&f)?
        && surface::most_missing(&loose)?
    {
        let share = surface::pct(py::float0(&at(&loose, "area_share")?)?);
        // the two pieces fea_check.not_solid_message writes
        return Ok(format!(
            concat!(
                "{share} of the model is loose surfaces - a solid mesh ",
                "leaves them out"
            ),
            share = share
        ));
    }
    let (names, many) = (part_names(&f)?, many(&f)?);
    let mut whos: Vec<(String, Vec<String>)> = Vec::new();
    for sus in suspects(&f)? {
        let pid = format!("Part_{}", count(&at(&sus, "body")?)?);
        let who = match (many, many && truthy(&at(&sus, "body")?)) {
            (_, true) => or_text(name_of(&names, &pid).to_owned(), &pid),
            (true, false) => "A part".into(),
            (false, _) => "The part".into(),
        };
        let kind = at(&sus, "kind")?;
        let kind = if truthy(&kind) {
            shown(&kind)?
        } else {
            "self_overlap".into()
        };
        match whos.iter_mut().find(|(w, _)| *w == who) {
            Some((_, kinds)) if kinds.contains(&kind) => {}
            Some((_, kinds)) => kinds.push(kind),
            None => whos.push((who, vec![kind])),
        }
    }
    if !whos.is_empty() && count(&get(&at(&f, CAD_CHECK)?, "count")?)? == BigInt::from(0) {
        let mut kinds: Vec<&String> = whos.iter().flat_map(|(_, k)| k).collect();
        kinds.sort();
        kinds.dedup();
        let what = match kinds.as_slice() {
            [one] if one.as_str() == "fold" => "a paper-thin fold",
            [one] if one.as_str() == "self_overlap" => "self-crossing faces",
            _ => "faces to check",
        };
        let who = if whos.len() == 1 {
            whos[0].0.clone()
        } else {
            format!("{} parts", whos.len())
        };
        return Ok(format!("{who} may have {what}: meshing goes ahead"));
    }
    if *clean == Value::Bool(true) {
        let none = match found {
            Some(found) => !found,
            None => warns(facts, false)?.is_empty(),
        };
        if none {
            return Ok("Clean".into());
        }
    }
    if clean.is_null() {
        return Ok("Not checked".into());
    }
    let n = count(&get(&get(facts, CAD_CHECK)?, "count")?)?;
    if n == BigInt::from(0) {
        return Ok("Not clean: meshing goes ahead".into());
    }
    Ok(format!(
        "{n} problem{}: meshing goes ahead",
        if n == BigInt::from(1) { "" } else { "s" }
    ))
}

/// Port of `clean_line`.
pub fn clean_line(
    facts: Option<Value>,
    clean: Value,
    blocked: Value,
    found: Option<Value>,
) -> Result<Value, String> {
    go(|| {
        line(
            &un_o(facts)?,
            &clean,
            truthy(&blocked),
            found.map(|f| truthy(&f)),
        )
    })
}

/// `clean_details`: the clean check's full words, one line each.
fn details(said: &str, clean: &Value, found: &[String]) -> Vec<String> {
    let mut out = if *clean == Value::Bool(true) || said.is_empty() {
        Vec::new()
    } else {
        vec![said.to_owned()]
    };
    out.extend(found.iter().filter(|w| *w != TRY_ANYWAY).cloned());
    out
}

/// Port of `clean_details`.
pub fn clean_details(said: Value, clean: Value, found: Value) -> Result<Value, String> {
    go(|| {
        let (said, found) = (un(said)?, py::list(&un(found)?)?);
        let mut out = if clean == Value::Bool(true) || !truthy(&said) {
            Vec::new()
        } else {
            vec![said]
        };
        out.extend(found.into_iter().filter(|w| *w != TRY_ANYWAY));
        Ok(out)
    })
}

/// `_said`: a reading note as a sentence - capital first letter, one full stop.
fn sentence(note: &Value) -> R<String> {
    let t = strip(&shown(note)?).to_owned();
    let mut chars = t.chars();
    let first = chars
        .next()
        .map(|c| py::upper(&c.to_string()))
        .unwrap_or_default();
    Ok(format!("{first}{}.", chars.as_str().trim_end_matches('.')))
}

/// Port of `fea_view`.
pub fn fea_view(
    facts: Option<Value>,
    messages: Option<Value>,
    live: Option<Value>,
    opus: Option<Value>,
) -> Result<Value, String> {
    go(|| {
        view(
            un_o(facts)?,
            un_o(messages)?,
            flag(live, true),
            flag(opus, false),
        )
    })
}

/// `fea_view`: what the FEA stage shows beside the part.
fn view(facts: Value, messages: Value, live: bool, opus: bool) -> R<Value> {
    let messages = if opus { Value::Null } else { messages };
    let (clean, mut said) = clean_of(&facts)?;
    let (mut blocked, kind, way_out) = block(&facts, &messages, live, opus)?;
    let mut waiting = String::new();
    if kind == surface::PENDING_KIND {
        waiting = std::mem::take(&mut blocked);
    }
    let stopped = !blocked.is_empty() || !waiting.is_empty();
    let found = if stopped {
        Vec::new()
    } else {
        warns(&facts, opus)?
    };
    let details = details(&said, &clean, &found);
    if !found.is_empty() {
        said = strip(&format!("{said} {}", found.join(" "))).to_owned();
    }
    let mut out = Map::new();
    out.insert(
        "bodies".into(),
        json!(bodies(&or_empty(&facts))?.map(|n| int_value(&n))),
    );
    out.insert(
        "pieces".into(),
        json!(pieces(&facts)?.map(|n| int_value(&n))),
    );
    let short = if waiting.is_empty() {
        None
    } else {
        Some(surface::PENDING_SHORT.to_owned())
    };
    for (k, v) in [
        ("clean", clean.clone()),
        ("clean_summary", json!(said)),
        ("single_part_only", json!(blocked)),
        ("blocked_kind", json!(kind)),
        ("way_out", json!(way_out)),
        ("can_proceed", json!(!stopped)),
        ("waiting", json!(waiting)),
        ("warnings", json!(found)),
    ] {
        out.insert(k.into(), v);
    }
    let measure = if waiting.is_empty() {
        measure(&facts)?
    } else {
        None
    };
    out.insert("measure".into(), json!(measure));
    let short = match short {
        Some(s) => s,
        None => line(&facts, &clean, !blocked.is_empty(), Some(!found.is_empty()))?,
    };
    out.insert("clean_short".into(), json!(short));
    out.insert("clean_details".into(), json!(details));
    let file_name = str_or_empty(&get(&facts, "file_name")?)?;
    let title = if many(&or_empty(&facts))? {
        str_or_empty(&get(&facts, "file_name")?)?
    } else {
        String::new()
    };
    out.insert("title".into(), json!(title));
    out.insert("file_name".into(), json!(file_name));
    if let Some(n) = sewn(&facts)? {
        out.insert("bodies_sewn".into(), int_value(&n));
    }
    let mut notes = Vec::new();
    for n in list_or(&get(&facts, "file_notes")?)?.iter().take(4) {
        if !strip(&shown(n)?).is_empty() {
            notes.push(sentence(n)?);
        }
    }
    if !notes.is_empty() {
        out.insert("file_notes".into(), json!(notes));
    }
    if surface::is_surface(&facts, &messages)? {
        if let Some(Value::Object(view)) = surface::clean_view(&facts)? {
            out.extend(view);
        }
        out.insert("measure".into(), Value::Null);
    }
    if !stopped {
        if let Some(asm) = assembly::assembly_view(Some(facts.clone()), opus)? {
            out.insert("assembly".into(), asm);
        }
        if let Some(plan) = plan::plan_view(&facts)? {
            out.insert("plan".into(), plan);
        }
    }
    Ok(Value::Object(out))
}

/// Port of `assembly_view`: an assembly as the stage shows it; None for a single part.
pub fn assembly_view(facts: Option<Value>, opus: Option<Value>) -> Result<Value, String> {
    go(|| assembly::assembly_view(Some(un_o(facts)?), flag(opus, false)))
}

/// Port of `pair_rows`: every pair of the assembly record as the stage lists it.
pub fn pair_rows(rec: Option<Value>) -> Result<Value, String> {
    go(|| assembly::pair_rows(Some(un_o(rec)?)))
}

/// Port of `gap_words`: one small-gap joint in plain words.
pub fn gap_words(a: Value, b: Value, gap_mm: Value, line: Option<Value>) -> Result<Value, String> {
    go(|| assembly::gap_line(&un(a)?, &un(b)?, &un(gap_mm)?, flag(line, false)))
}

/// Port of `without_flow_openings`.
pub fn without_flow_openings(proposal: Value) -> Result<Value, String> {
    go(|| flow_free(un(proposal)?))
}

/// `without_flow_openings`: the check's proposal as an FEA stage serves it.
fn flow_free(proposal: Value) -> R<Value> {
    let given = if truthy(&proposal) {
        items_of(&proposal).ok_or_else(|| {
            format!(
                "AttributeError: '{}' object has no attribute 'items'",
                py_type(&proposal)
            )
        })?
    } else {
        Vec::new()
    };
    let mut out: Vec<(Value, Value)> = given
        .into_iter()
        .filter(|(k, _)| !k.as_str().is_some_and(|k| FLOW_ONLY_KEYS.contains(&k)))
        .collect();
    out.push((json!("openings"), json!([])));
    Ok(dict_value(out))
}

/// Port of `joint_counts`.
pub fn joint_counts(interfaces: Value) -> Result<Value, String> {
    go(|| {
        let [touching, gap, line, overlap] = assembly::counts(&un(interfaces)?)?;
        Ok(json!({ "touching": touching, "gap": gap, "line": line, "overlap": overlap }))
    })
}

/// Port of `joint_phrases`.
pub fn joint_phrases(interfaces: Value) -> Result<Value, String> {
    go(|| assembly::phrases(&un(interfaces)?))
}

/// Port of `joints_words`.
pub fn joints_words(interfaces: Value) -> Result<Value, String> {
    go(|| joints(&un(interfaces)?))
}

/// `joints_words`: every joint of an assembly in one line; "" when the parts meet nowhere.
fn joints(interfaces: &Value) -> R<String> {
    let phrases = assembly::phrases(interfaces)?;
    let [touching, gap, _, overlap] = assembly::counts(interfaces)?;
    let total = touching + gap + overlap;
    if phrases.is_empty() {
        return Ok(String::new());
    }
    Ok(format!(
        "{total} joint{}: {}",
        if total == 1 { "" } else { "s" },
        phrases.join(", ")
    ))
}

/// Port of `parts_words`.
pub fn parts_words(asm: Option<Value>) -> Result<Value, String> {
    go(|| parts_said(un_o(asm)?))
}

/// `parts_words`: an assembly's parts in one plain line.
fn parts_said(asm: Value) -> R<String> {
    let parts = list_or(&get(&asm, "parts")?)?;
    if parts.is_empty() {
        return Ok(String::new());
    }
    let mut named = Vec::new();
    for p in parts.iter().take(12) {
        named.push(if truthy(&at(p, "name")?) {
            format!(
                "{} ({})",
                shown(&py::subscript(p, "id")?)?,
                shown(&py::subscript(p, "name")?)?
            )
        } else {
            shown(&at(p, "id")?)?
        });
    }
    let more = if parts.len() > 12 {
        format!(" and {} more", parts.len() - 12)
    } else {
        String::new()
    };
    let listed = match named.split_last() {
        Some((last, rest)) if more.is_empty() && !rest.is_empty() => {
            format!("{} and {last}", rest.join(", "))
        }
        _ => named.join(", "),
    };
    Ok(format!("{} parts: {listed}{more}", parts.len()))
}

/// `measure_view`: the measurement as the stage shows it; None before anything was measured.
fn measure(facts: &Value) -> R<Option<Value>> {
    let rec = get(facts, MEASURE)?;
    if !is_mapping(&rec) {
        return Ok(None);
    }
    if !truthy(&at(&rec, "measured")?) {
        let reason = at(&rec, "reason")?;
        let reason = if truthy(&reason) {
            shown(&reason)?
        } else {
            "the part was not measured".into()
        };
        return Ok(Some(json!({ "measured": false, "reason": reason })));
    }
    let mut spots = Vec::new();
    for h in turn_rs::port::items(&at(&rec, "hot_spots")?)? {
        let mut spot = Map::new();
        for k in SHOWN_KEYS {
            if py::contains(&h, k)? {
                spot.insert(k.into(), py::subscript(&h, k)?);
            }
        }
        spots.push(Value::Object(spot));
    }
    let mut thick = turn_rs::port::dicts::py_dict(&Some(at(&rec, "thickness")?))?;
    let held = |thick: &[(Value, Value)], k: &str| {
        thick
            .iter()
            .rev()
            .find(|(x, _)| x == k)
            .map_or(Value::Null, |(_, v)| v.clone())
    };
    let tap = or_empty(&held(&thick, "tapered"));
    if !at(&tap, "min_mm")?.is_null() {
        let now = held(&thick, "min_mm");
        if now.is_null() || py::lt(&py::subscript(&tap, "min_mm")?, &now)? {
            for (k, v) in [
                ("min_mm", py::subscript(&tap, "min_mm")?),
                ("face", at(&tap, "face")?),
                ("at_mm", at(&tap, "at_mm")?),
            ] {
                match thick.iter_mut().find(|(x, _)| x == k) {
                    Some(slot) => slot.1 = v,
                    None => thick.push((json!(k), v)),
                }
            }
        }
    }
    let given = or_empty(&at(&rec, "counts")?);
    let given = items_of(&given).ok_or_else(|| {
        format!(
            "AttributeError: '{}' object has no attribute 'items'",
            py_type(&given)
        )
    })?;
    let mut counts: Vec<(Value, Value)> = Vec::new();
    let mut total = BigInt::from(0);
    for (k, v) in given {
        let (k, n) = (json!(shown(&k)?), turn_rs::port::py_int(&v)?);
        match counts.iter_mut().find(|(x, _)| *x == k) {
            Some(slot) => slot.1 = int_value(&n),
            None => counts.push((k, int_value(&n))),
        }
    }
    for (_, n) in &counts {
        total += turn_rs::port::py_int(n)?;
    }
    let more = (total - BigInt::from(spots.len())).max(BigInt::from(0));
    let counts = dict_value(counts);
    let summary = hot_words(&counts)?;
    Ok(Some(
        json!({ "measured": true, "basis": at(&rec, "basis")?, "thickness_min_mm": held(&thick, "min_mm"),
        "thickness_face": held(&thick, "face"), "thickness_at_mm": held(&thick, "at_mm"), "hot_spots": spots,
        "counts": counts, "more": int_value(&more), "summary": summary, "notes": list_or(&at(&rec, "notes")?)?,
        "contacts": int_value(&count(&at(&rec, "contact_count")?)?) }),
    ))
}

/// Port of `measure_view`.
pub fn measure_view(facts: Option<Value>) -> Result<Value, String> {
    go(|| measure(&un_o(facts)?))
}

/// `hot_spot_words`: "1 hole, 2 fillets and 1 sharp inside corner", or "no hot spots".
fn hot_words(counts: &Value) -> R<String> {
    let mut parts = Vec::new();
    for (k, one, many) in NOUNS {
        if truthy(&at(counts, k)?) {
            let n = py::subscript(counts, k)?;
            parts.push(format!(
                "{} {}",
                shown(&n)?,
                if equal(&n, &json!(1)) { one } else { many }
            ));
        }
    }
    Ok(match parts.split_last() {
        None => "no hot spots".into(),
        Some((last, [])) => last.clone(),
        Some((last, rest)) => format!("{} and {last}", rest.join(", ")),
    })
}

/// Port of `hot_spot_words`.
pub fn hot_spot_words(counts: Value) -> Result<Value, String> {
    go(|| hot_words(&un(counts)?))
}

/// `_scale_numbers`: every number scaled by `k` and rounded to six decimals, lists alike.
fn scaled(v: &Value, k: f64) -> R<Value> {
    match (py_type(v), v) {
        ("int" | "float", _) => Ok(py::float_value(py::round6(turn_rs::port::number(v)? * k))),
        (_, Value::Array(items)) => items
            .iter()
            .map(|x| scaled(x, k))
            .collect::<R<Vec<_>>>()
            .map(Value::Array),
        _ => Ok(v.clone()),
    }
}

/// geometry_check.rescaled_lengths: every length in a facts dict re-read by factor `k`.
fn rescaled(v: &Value, k: f64) -> R<Value> {
    if let Some(items) = items_of(v) {
        let mut out = Vec::new();
        for (key, x) in items {
            let Some(name) = key.as_str() else {
                return Err(format!(
                    "AttributeError: '{}' object has no attribute 'endswith'",
                    py_type(&key)
                ));
            };
            let got = if name.ends_with("_mm2") || name.ends_with("_m2") {
                scaled(&x, k * k)?
            } else if name.ends_with("_mm")
                || name.ends_with("_m")
                || ["bbox_min_m", "bbox_max_m"].contains(&name)
            {
                scaled(&x, k)?
            } else {
                rescaled(&x, k)?
            };
            out.push((key, got));
        }
        return Ok(dict_value(out));
    }
    match v {
        Value::Array(items) => items
            .iter()
            .map(|x| rescaled(x, k))
            .collect::<R<Vec<_>>>()
            .map(Value::Array),
        _ => Ok(v.clone()),
    }
}

/// Port of `in_unit`.
pub fn in_unit(record: Option<Value>, scale_to_m: Value) -> Result<Value, String> {
    go(|| unit(record.map(un).transpose()?, un(scale_to_m)?))
}

/// `in_unit`: the measurement re-read in the unit the user confirmed.
fn unit(record: Option<Value>, scale: Value) -> R<Option<Value>> {
    let record = match record {
        Some(r) if is_mapping(&r) => r,
        other => return Ok(other),
    };
    let under = py::float0(&at(&record, "scale_to_m")?)?;
    if !truthy(&scale) || under <= 0.0 {
        return Ok(Some(record));
    }
    let k = turn_rs::port::number(&scale)? / under;
    if (k - 1.0).abs() <= 1e-12 {
        return Ok(Some(record));
    }
    let scale = py::float_value(turn_rs::port::number(&scale)?);
    let mut out = items_of(&rescaled(&record, k)?).unwrap_or_default();
    match out.iter_mut().find(|(x, _)| x == "scale_to_m") {
        Some(slot) => slot.1 = scale,
        None => out.push((json!("scale_to_m"), scale)),
    }
    Ok(Some(dict_value(out)))
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn an_assemblys_overlaps_are_its_joins() {
        let facts = json!({ "solids": 4, "source_format": "STEP", "validity": { "kind": "brep", "clean": false,
            "reasons": [{ "code": "bodies_overlap", "severity": "error" }, { "code": "open_shell" }] } });
        assert_eq!(
            assembly_codes(Some(facts.clone())).unwrap(),
            json!({ "$set": ["bodies_overlap"] })
        );
        assert_eq!(
            problem_codes(Some(facts.clone())).unwrap(),
            json!({ "$set": ["open_shell"] })
        );
        assert_eq!(has_solid(Some(facts)).unwrap(), json!(true));
        assert_eq!(assembly_codes(None).unwrap(), json!({ "$set": [] }));
    }

    #[test]
    fn a_triangle_file_with_an_open_edge_is_no_solid() {
        let facts = json!({ "source_format": "stl", "validity": { "kind": "triangles", "clean": false,
            "reasons": [{ "code": "non_manifold_edges" }] } });
        assert_eq!(has_solid(Some(facts)).unwrap(), json!(false));
        assert_eq!(
            body_count(Some(json!({ "solids": "x" }))).unwrap(),
            Value::Null
        );
    }

    #[test]
    fn pythons_sort_round_and_words() {
        assert!(py::sorted(vec![json!("Face_3"), json!(4)]).is_err());
        assert_eq!(
            py::sorted(vec![json!("b"), json!("a"), json!("c")]).unwrap(),
            vec![json!("a"), json!("b"), json!("c")]
        );
        assert_eq!(py::round6(0.007_812_5), 0.007_812);
        assert_eq!(
            hot_spot_words(json!({ "hole": 1, "fillet": 2.0, "notch": 0 })).unwrap(),
            "1 hole and 2.0 fillets"
        );
        let line = gap_words(json!("Bolt"), json!("Part_8"), json!(0.19), None)
            .unwrap()
            .to_string();
        assert!(line.contains(" sits 0.19 mm from "));
        let joints =
            joints_words(json!([{ "kind": "touching" }, { "kind": "gap", "line": true }])).unwrap();
        let joints = joints.as_str().unwrap_or_default();
        assert!(
            joints.starts_with("2 joints: 1 place ")
                && joints.ends_with("(1 of them only along a line or an edge)")
        );
    }

    #[test]
    fn lone_surrogates_and_flags_cross_as_python_holds_them() {
        let note = json!({ "solids": 1, "file_notes": [{ "$utf16": [110, 0xD83D] }], "validity": { "clean": true } });
        let view = fea_view(Some(note), None, Some(json!(1)), None).unwrap();
        assert_eq!(
            view["file_notes"][0],
            json!({ "$codepoints": [78, 0xD83D, 46] })
        );
        let big = json!({ "$int": "18014398509481985" });
        assert!(py::lt(&json!(18_014_398_509_481_984.0), &big).unwrap());
        assert!(!py::lt(&big, &json!(18_014_398_509_481_984.0)).unwrap());
        assert_eq!(
            clean_line(None, json!(1), json!(""), None).unwrap(),
            "Not clean: meshing goes ahead"
        );
    }

    #[test]
    fn an_assembly_names_its_parts_and_pairs() {
        let rec = json!({ "parts": [{ "id": "Part_2", "volume_mm3": 5.0 }, { "id": "Part_1", "volume_mm3": 50.0 }],
                          "interfaces": [{ "id": "I1", "kind": "overlap", "parts": ["Part_2", "Part_1"] }] });
        let rows = pair_rows(Some(rec)).unwrap();
        assert_eq!(
            (rows[0]["key"].clone(), rows[0]["keep"].clone()),
            (json!("Part_1|Part_2"), json!("Part_2"))
        );
        let asm = json!({ "parts": [{ "id": "Part_1", "name": "Valve body" }, { "id": "Part_2" }, { "id": "Part_3" }] });
        let said = parts_words(Some(asm)).unwrap();
        let said = said.as_str().unwrap_or_default();
        assert!(said.starts_with("3 parts: ") && said.ends_with("(Valve body), Part_2 and Part_3"));
    }
}
