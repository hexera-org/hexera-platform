//! What `fea_check` reads from the modules beside it: application/surface_check (a CAD file that is a surface),
//! shell_check's word reading, loose_surface (faces in no solid), intake_cad_check's problem lines and
//! cad/suspect_defects' words.

use num_bigint::BigInt;
use serde_json::{Value, json};
use turn_rs::port::{at, commas, is_mapping, items, str_or_empty};
use vocabulary_rs::port::truthy;

use super::py::{R, contains, count, float0, get, join, list_or, or_empty, shown, text};

/// cad/fea_measure.FACT_KEY: the FEA measurement on the check's facts.
pub const MEASURE: &str = "fea_measure";
/// application/intake_cad_check.FACT_KEY: the CAD repair's own inspection.
pub const CAD_CHECK: &str = "cad_check";
pub const CLEAN_SUMMARY: &str = "The geometry is clean.";
pub const UNCHECKED_SUMMARY: &str =
    "Not checked: the CAD check did not run on this file. The mesh goes ahead.";
const SURFACE_REASONS: [&str; 4] = ["open_shell", "open_boundary", "flat", "zero_volume"];
pub const DECLARED_CLEAN: &str =
    "The file is a surface: its open edges are the sheet's own, not a fault.";
pub const GAP_WORDS: &str = "This file has no solid, and its faces nearly close into one but leave small gaps, so it is \
                             read neither as a solid nor as a sheet.";
pub const GAP_WAY_OUT: &str = "To go on, close the gaps in your CAD and upload it again. If it is a sheet meant to be \
                               meshed as a shell, the next message here is read for that and its thickness.";
pub const GAP_WAY_OUT_OPUS: &str = "To go on, close the gaps in your CAD and upload it again, or tell the AI mesh \
                                    engineer in the chat what this part is and how it should be meshed.";
pub const PENDING_KIND: &str = "surface_reading";
pub const PENDING_WORDS: &str = "This file has no closed solid, so it is being read as a surface to mesh as a shell. \
                                 This can take a few minutes; Proceed opens when it is done.";
pub const PENDING_SHORT: &str = "No closed solid - reading it as a surface";
pub const UNREAD_KIND: &str = "surface_unread";
pub const UNREAD_WAY_OUT: &str = "To go on, upload the part as one closed solid (a STEP from your CAD). If it is for a \
                                  fluid flowing around or through it (CFD), the next message here is read for that.";
const UNREAD_STOPPED: &str = "the check stopped before the surface was read";
const UNREAD_FACES: &str = "its faces could not be read as one surface";
const LEFT_OUT_SHARE: f64 = 0.08;
const LOOSE_WAY_OUT: &str = "To mesh the whole model, close those surfaces into solids in your CAD, or send the \
                             surfaces as a file of their own: a file of surfaces only is meshed as a shell.";

/// `reading_of`: the surface reading kept on the FEA measurement, when there is one.
pub fn reading_of(facts: &Value) -> R<Option<Value>> {
    let rec = get(facts, MEASURE)?;
    let got = if is_mapping(&rec) {
        at(&rec, "surface_model")?
    } else {
        Value::Null
    };
    Ok(is_mapping(&got).then_some(got))
}

/// `cad_without_solid`: a B-rep file in which the scout found no solid.
pub fn cad_without_solid(facts: &Value) -> R<bool> {
    let f = or_empty(facts);
    let v = or_empty(&at(&f, "validity")?);
    let solids = at(&f, "solids")?;
    if !super::brep(&f, &v)?
        || !matches!(ground_plane_rs::port::type_name(&solids), "int" | "float")
    {
        return Ok(false);
    }
    Ok(turn_rs::port::py_int(&solids)? == BigInt::from(0))
}

/// `reading_pending`: a CAD file with no solid whose surface reading is still to come.
pub fn reading_pending(facts: &Value, live: bool) -> R<bool> {
    Ok(live
        && cad_without_solid(facts)?
        && !super::solid(facts)?
        && !is_mapping(&get(facts, MEASURE)?))
}

/// `unread_why`: why a CAD file with no solid has no surface reading once its measurement is over; "" otherwise.
pub fn unread_why(facts: &Value, live: bool) -> R<String> {
    if !cad_without_solid(facts)? || reading_of(facts)?.is_some() || reading_pending(facts, live)? {
        return Ok(String::new());
    }
    let rec = get(facts, MEASURE)?;
    if !is_mapping(&rec) {
        return Ok(UNREAD_STOPPED.into());
    }
    if !truthy(&at(&rec, "measured")?) {
        let why = text(&at(&rec, "reason")?)?;
        let why = why.trim_end_matches('.');
        return Ok(if why.is_empty() { UNREAD_STOPPED } else { why }.to_owned());
    }
    Ok(UNREAD_FACES.into())
}

/// `_user_texts`: the content of each of the user's messages.
pub fn user_texts(messages: &Value) -> R<Vec<String>> {
    let mut out = Vec::new();
    for m in items(messages)?.iter().filter(|m| is_mapping(m)) {
        if at(m, "role")? == "user" {
            out.push(str_or_empty(&at(m, "content")?)?);
        }
    }
    Ok(out)
}

/// `said_shell`: whether the user's words asked for a shell - the latest shell or solid word (shell_check.said_of,
/// then the naming's stored reading), or a wall thickness.
pub fn said_shell(facts: &Value, messages: &Value) -> R<bool> {
    let texts = user_texts(messages)?;
    let latest = texts
        .iter()
        .rev()
        .map(|t| mesh_as_table_rs::port::mesh_as(t).0)
        .find(|v| !v.is_empty());
    let value = match latest {
        Some(v) => json!(v),
        None => {
            let got = get(facts, "mesh_as_words")?;
            if is_mapping(&got) {
                at(&got, "value")?
            } else {
                json!("")
            }
        }
    };
    if mesh_as_table_rs::port::mesh_as_answer(value)? == "shell" {
        return Ok(true);
    }
    Ok(!at(
        &shell_thickness_rs::port::read_data(json!(user_texts(messages)?))?,
        "mm",
    )?
    .is_null())
}

/// `is_surface`: the file is a surface part - by its shape, or (faces that nearly close) because a shell was asked.
pub fn is_surface(facts: &Value, messages: &Value) -> R<bool> {
    let Some(r) = reading_of(facts)? else {
        return Ok(false);
    };
    let kind = at(&r, "kind")?;
    Ok(kind == "surface" || kind == "gap" && said_shell(facts, messages)?)
}

/// `is_gap`.
pub fn is_gap(facts: &Value, messages: &Value) -> R<bool> {
    let Some(r) = reading_of(facts)? else {
        return Ok(false);
    };
    Ok(at(&r, "kind")? == "gap" && !said_shell(facts, messages)?)
}

/// `clean_view`: the check row of a surface - its open edges are its own; anything else found still is said.
pub fn clean_view(facts: &Value) -> R<Option<Value>> {
    let Some(r) = reading_of(facts)? else {
        return Ok(None);
    };
    let v = or_empty(&get(facts, "validity")?);
    let mut details = Vec::new();
    for x in items(&at(&v, "reasons")?)?.iter().filter(|x| is_mapping(x)) {
        let code = shown(&at(x, "code")?)?;
        if error(x)? && !SURFACE_REASONS.contains(&code.as_str()) {
            let message = at(x, "message")?;
            details.push(shown(&if truthy(&message) {
                message
            } else {
                at(x, "code")?
            })?);
        }
    }
    let n = count(&at(&r, "unmet_edges")?)?;
    let mut short = "A surface, not a solid".to_owned();
    if n != BigInt::from(0) {
        let one = n == BigInt::from(1);
        let s = if one { "" } else { "s" };
        short =
            format!("A surface · {n} edge{s} do not meet").replace("edge do not", "edge does not");
        let tol = measured_setup_rs::port::g(float0(&at(&r, "sew_tolerance_mm")?)?, 2);
        let v = if one { "s" } else { "" };
        details.insert(
            0,
            format!(
                "{n} edge{s} lie{v} along a neighbouring face without meeting it (within {tol} mm): the shell mesh \
                 has a gap there."
            ),
        );
    }
    let sheets = turn_rs::port::int(&count(&at(&r, "sheets")?)?);
    Ok(Some(
        json!({ "clean": details.is_empty(), "clean_short": short, "clean_details": details,
                    "clean_summary": details.join(" "), "bodies_sewn": sheets }),
    ))
}

/// `str(r.get("severity") or "error") == "error"`.
pub fn error(r: &Value) -> R<bool> {
    let severity = at(r, "severity")?;
    Ok(!truthy(&severity) || shown(&severity)? == "error")
}

/// loose_surface.of_facts: the fact as the check stored it, when it counts loose faces.
pub fn loose_of(facts: &Value) -> R<Option<Value>> {
    let rec = if is_mapping(facts) {
        get(facts, MEASURE)?
    } else {
        Value::Null
    };
    let got = if is_mapping(&rec) {
        at(&rec, "loose_surface")?
    } else {
        Value::Null
    };
    Ok((is_mapping(&got) && truthy(&at(&got, "loose_faces")?)).then_some(got))
}

/// loose_surface._pct.
pub fn pct(share: f64) -> String {
    let v = 100.0 * share;
    if v < 99.95 {
        format!("{v:.1}%")
    } else {
        "100%".into()
    }
}

/// loose_surface.most_missing.
pub fn most_missing(fact: &Value) -> R<bool> {
    Ok(is_mapping(fact) && float0(&at(fact, "area_share")?)? > LEFT_OUT_SHARE)
}

/// loose_surface.stage_warning: the stage's line for a file with loose surfaces beside its solids; "" otherwise.
pub fn stage_warning(facts: &Value) -> R<String> {
    let Some(fact) = loose_of(facts)? else {
        return Ok(String::new());
    };
    let n = count(&at(&fact, "loose_faces")?)?;
    let total = count(&at(&fact, "faces")?)?;
    let s = count(&at(&fact, "solids")?)?;
    let share = float0(&at(&fact, "area_share")?)?;
    let plural = if s == BigInt::from(1) { "" } else { "s" };
    // the two pieces loose_surface.words writes
    let w = format!(
        concat!(
            "{} of the {} faces ({} of the model's surface area) belong to no solid: a solid ",
            "mesh fills only the {} solid{plural} and leaves those surfaces out."
        ),
        commas(&n),
        commas(&total),
        pct(share),
        commas(&s),
        plural = plural
    );
    let way = float0(&at(&fact, "area_share")?)? > LEFT_OUT_SHARE;
    Ok(if way {
        format!("{w} {LOOSE_WAY_OUT}")
    } else {
        w
    })
}

/// intake_cad_check.problem_lines: each problem the repair's inspection reports, in one plain line.
pub fn problem_lines(facts: &Value) -> R<Vec<String>> {
    let v = or_empty(&get(facts, CAD_CHECK)?);
    let mut out = Vec::new();
    for p in items(&at(&v, "problems")?)? {
        let given = at(&p, "count")?;
        let n = if truthy(&given) {
            turn_rs::port::py_int(&given)?
        } else {
            BigInt::from(1)
        };
        let words = at(&p, "words")?;
        let head = if n > BigInt::from(1) {
            format!("{n} x {}", shown(&words)?)
        } else {
            str_or_empty(&words)?
        };
        let place = str_or_empty(&at(&p, "where")?)?;
        let place = if place.is_empty() {
            String::new()
        } else {
            format!(" at {place}")
        };
        out.push(format!("{}{place}.", super::py::first_up(&head)));
    }
    Ok(out)
}

/// cad/suspect_defects.words: one suspect in plain words.
pub fn suspect_words(s: &Value, who: &str) -> R<String> {
    let faces: Vec<Value> = list_or(&at(s, "faces")?)?.into_iter().take(3).collect();
    let faces = join(" and ", &faces)?;
    let faces = if faces.is_empty() {
        "some faces"
    } else {
        &faces
    };
    let what = if at(s, "kind")? == "fold" {
        "a paper-thin fold (two faces lying on each other)"
    } else {
        "faces crossing each other"
    };
    let sure = if truthy(&at(s, "confirmed")?) {
        "confirmed by two independent checks"
    } else {
        "one check's finding, not confirmed"
    };
    let who = if who.is_empty() { "The part" } else { who };
    Ok(format!("{who} may have {what} at {faces} ({sure})."))
}

/// `"cad_check" in f`.
pub fn has_cad_check(f: &Value) -> R<bool> {
    contains(f, CAD_CHECK)
}
