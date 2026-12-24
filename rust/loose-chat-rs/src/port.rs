//! The Rust port of `src/meshpipeline/application/loose_chat.py`: what the chat is told of loose surfaces - LOOSE-1 (the
//! numbers and what they mean, from the check's own measure) and LOOSE-3 (a model that is mostly loose surfaces: what
//! it is and how it is meshed for flow around it, the plan card's own words). The measure's reading and its share are
//! fea-check-rs's (`loose_of`, `pct`); the engines' names registry-rs's.

#![forbid(unsafe_code)]

use fea_check_rs::port::py::{count, float0, subscript};
use fea_check_rs::port::surface::{loose_of, pct};
use num_bigint::BigInt;
use num_traits::{One, Signed, Zero};
use serde_json::{Value, json};
use turn_rs::port::carry::{call, out_err, relone, unlone};
use turn_rs::port::{at, commas, int, is_mapping, py_int, py_str};
use vocabulary_rs::port::truthy;

type R<T> = Result<T, String>;

const RULE: &str = "LOOSE-1";
const WAY_OUT: &str = "To mesh the whole model, close those surfaces into solids in your CAD, or send the surfaces as a \
                       file of their own: a file of surfaces only is meshed as a shell.";
const RULE_CARD: &str = "LOOSE-3";
const COUNT_KEY: &str = "loose_faces";
const HEX_CORE: &str = "bodyfit";

/// An export's answer: its arguments' lone surrogates carried, its value and error handed back as Python's.
fn go(f: impl FnOnce() -> R<Value>) -> Result<Value, String> {
    let _call = call();
    f().map(relone).map_err(out_err)
}

/// `(v or {})` read from the bindings.
fn arg(v: Option<Value>) -> R<Value> {
    unlone(v.unwrap_or_default())
}

/// Port of `of_facts`: the fact as the check stored it, or None.
pub fn of_facts(facts: Option<Value>) -> Result<Value, String> {
    go(|| Ok(loose_of(&arg(facts)?)?.unwrap_or_default()))
}

/// Port of `chat_fact`: LOOSE-1 for the chat's writers; None for a file with no loose face.
pub fn chat_fact(facts: Option<Value>) -> Result<Value, String> {
    go(|| loose_fact(&arg(facts)?))
}

fn loose_fact(facts: &Value) -> R<Value> {
    let Some(fact) = loose_of(facts)? else {
        return Ok(Value::Null);
    };
    let mut out = json!({
        "rule": RULE, "solids": at(&fact, "solids")?, "faces": at(&fact, "faces")?,
        "faces_in_no_solid": at(&fact, "loose_faces")?,
        "share_of_surface_area": pct(float0(&at(&fact, "area_share")?)?),
        "what_that_means": "a solid mesh fills only the solids; the faces in no solid are loose surfaces a solid mesh \
                            cannot fill, so they are left out of it - say so plainly and never promise to mesh, refine \
                            or keep anything on them",
        "way_out": WAY_OUT});
    if truthy(&at(&fact, "thinnest_left_out")?) {
        out["thinnest_wall_on_a_loose_surface"] = subscript(&fact, "thinnest_left_out")?;
    }
    if truthy(&at(&fact, "hot_spots_left_out")?) {
        out["hot_spots_on_loose_surfaces"] = subscript(&fact, "hot_spots_left_out")?;
    }
    Ok(out)
}

/// `int(v or 0)` inside `mostly_loose`'s `try`: None for what it catches (TypeError, ValueError).
fn caught(v: &Value) -> R<Option<BigInt>> {
    match count(v) {
        Err(e) if e.starts_with("TypeError: ") || e.starts_with("ValueError: ") => Ok(None),
        got => got.map(Some),
    }
}

/// `loose / faces <= MOSTLY_LOOSE` for a positive `faces`: the quotient correctly rounded to a float, as Python's
/// int division gives it (an OverflowError past the largest float), compared exactly.
fn at_most_half(loose: &BigInt, faces: &BigInt) -> R<bool> {
    // the quotient rounds past the largest float at (2**1024 - 2**970) and beyond
    let past = (BigInt::one() << 1024u32) - (BigInt::one() << 970u32);
    if loose.abs() >= faces * past {
        return Err("OverflowError: integer division result too large for a float".into());
    }
    // ... and to 0.5 or less while it is at most 0.5 + 2**-54 (the tie goes to 0.5, the even one)
    Ok(loose * (BigInt::one() << 54u32) <= faces * ((BigInt::one() << 53u32) + BigInt::one()))
}

/// `mostly_loose`: the check's LOOSE-2 count when most of the model's faces are in no solid, else None.
fn mostly(facts: &Value) -> R<Option<Value>> {
    let got = if is_mapping(facts) {
        at(facts, COUNT_KEY)?
    } else {
        Value::Null
    };
    if !is_mapping(&got) {
        return Ok(None);
    }
    let Some(faces) = caught(&at(&got, "faces")?)? else {
        return Ok(None);
    };
    let Some(loose) = caught(&at(&got, "loose")?)? else {
        return Ok(None);
    };
    if faces <= BigInt::zero() || at_most_half(&loose, &faces)? {
        return Ok(None);
    }
    let solids = count(&at(&got, "solids")?)?;
    Ok(Some(
        json!({"faces": int(&faces), "loose": int(&loose), "solids": int(&solids)}),
    ))
}

/// Port of `mostly_loose`.
pub fn mostly_loose(facts: Option<Value>) -> Result<Value, String> {
    go(|| Ok(mostly(&arg(facts)?)?.unwrap_or_default()))
}

fn input(count: &Value) -> R<String> {
    let loose = py_int(&subscript(count, "loose")?)?;
    let faces = py_int(&subscript(count, "faces")?)?;
    Ok(format!(
        "Loose surfaces ({} of {} faces are in no solid)",
        commas(&loose),
        commas(&faces)
    ))
}

/// Port of `input_words`: the card's Input row.
pub fn input_words(count: Value) -> Result<Value, String> {
    go(|| input(&unlone(count)?).map(Value::String))
}

fn meshed(engine: &Value) -> R<String> {
    let name = if truthy(engine) {
        registry_rs::port::engine_label(py_str(engine)?, true, String::new())?
    } else {
        "The mesher".to_owned()
    };
    Ok(if py_str(engine)? == HEX_CORE {
        format!(
            "{name} wraps the loose surfaces into one closed wall first, then meshes the flow around that wall"
        )
    } else {
        format!(
            "{name} meshes the flow around the loose surfaces as drawn; gaps between them can stop it"
        )
    })
}

/// Port of `meshed_words`: how a model of loose surfaces is meshed for flow around it, by the engine the plan names.
pub fn meshed_words(engine: Value) -> Result<Value, String> {
    go(|| meshed(&unlone(engine)?).map(Value::String))
}

/// Port of `chat_count_fact`: LOOSE-3 for the chat's writers; None unless most of the model is loose surfaces.
pub fn chat_count_fact(facts: Option<Value>) -> Result<Value, String> {
    go(|| {
        let Some(count) = mostly(&arg(facts)?)? else {
            return Ok(Value::Null);
        };
        Ok(json!({"rule": RULE_CARD, "the_model_is": input(&count)?,
            "how_it_is_meshed_for_flow_around_it": {"with hex core": meshed(&json!(HEX_CORE))?,
                                                    "with snappyHexMesh or cfMesh": meshed(&json!("snappy"))?},
            "say": "a wrapped mesh is never silent: say the surfaces are wrapped when the engine wraps them"}))
    })
}
