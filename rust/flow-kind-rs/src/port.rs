//! The Rust port of `src/meshpipeline/application/flow_kind.py`: whether a flow part is internal (the fluid flows
//! through it) or external (around it), how sure that is and why, from the check's facts, the user's words and the
//! picture model's answer. The two reading classes cross as their fields (`*_data`).

#![forbid(unsafe_code)]

use std::cmp::Ordering;
use std::sync::OnceLock;

use ground_plane_rs::port::{iterate, type_name};
use measured_setup_rs::port::float_caught;
use said_kind_rs::port::{Words, fold, get as field};
use serde_json::{Value, json};
use unit_clarification_rs::port::lower;
use vocabulary_rs::port::str_or_empty;

const QUESTION: &str = "Is the flow through it or around it?";
const INTERNAL: &str = "internal";
const EXTERNAL: &str = "external";
const UNDECIDED: &str = "undecided";
const DECIDE_AT: f64 = 0.6;
const PICTURE_MARGIN: f64 = 0.15;
const RULE_WORDS: &str = "FLOW-1";
const RULE_GEOMETRY: &str = "FLOW-2";
const RULE_PICTURES: &str = "FLOW-3";
const RULE_UNDECIDED: &str = "FLOW-4";
const RULE_FILE: &str = "FLOW-5";
const RULE_THROUGH_GUESS: &str = "FLOW-9";
const RULE_OPUS: &str = "FLOW-10";
const THROUGH_CASE: &str = "map_disagrees";
const SHEET_SHARE: f64 = 0.005;
const STRAIGHT: f64 = 0.95;
const OFF_LINE: f64 = 0.25;
const SPANS: f64 = 0.8;

const SAID_INTERNAL: &str = concat!(
    r"\bflow(?:s|ing)?\s+(?:is\s+|goes\s+)?(?:through|inside|within|into and out)\b|",
    r"\b(?:fluid|air|water|gas|oil|blood|coolant|liquid)\s+(?:\w+\s+){0,2}(?:through|inside|within)\s+(?:the|this|it|its)\b|",
    r"\bthrough (?:the|its) inside\b|\binternal(?:[- ]flow|[- ]cfd|[- ]aero\w*)?\b(?![- ]combustion)|",
    r"\binside (?:the|this) (?:part|pipe|duct|passage|channel|tube|body|manifold|valve|housing|tank|vessel)\b|",
    r"\b(?:the|this|it is the|it's the|is the)\s+(?:fluid|air|water|gas)\s+(?:volume|domain|region|body)\b|",
    r"\bfluid (?:volume|domain) (?:itself|of the)\b|\bpressure (?:drop|loss)\b|\bhead loss\b|",
    r"\bgoes in\b.*\bout\b"
);
const SAID_EXTERNAL: &str = concat!(
    r"\bflow(?:s|ing)?\s+(?:is\s+|goes\s+)?(?:around|round|over|past|outside)\b|",
    r"\b(?:fluid|air|water|wind)\s+(?:\w+\s+){0,2}(?:around|round|over|past)\s+(?:the|this|it|its)\b|",
    r"\baround (?:the|this|it|its)\b|\bexternal(?:[- ]flow|[- ]cfd|[- ]aero\w*)?\b|",
    r"\baero(?:dynamic)?s?\b|\bdrag\b|\blift\b(?! station)|\bdownforce\b|\bwind[- ]tunnel\b|",
    r"\bfar[- ]?field\b|\bfree[- ]?stream\b|\bwake\b"
);
const TAKEN_BACK: &str = r"\b(?:not|n't|never|no)\s+(?:an?\s+)?(?:\w+\s+)?(?:internal|external|through|around|inside|outside)\b";
const NAMED_INTERNAL: &str = concat!(
    r"\bpipes?\b|\bpiping\b|\bducts?\b|\bducting\b|\bmanifolds?\b|\bvalves?\b|\bnozzles?\b|",
    r"\bventuri\b|\bdiffusers?\b|\belbows?\b|\btee\b|\breducers?\b|\bvolutes?\b|",
    r"\bplenums?\b|\barter(?:y|ies)\b|\baort\w*\b|\bveins?\b|\bairways?\b|\bfilter\b|",
    r"\bcombustors?\b|\bmixing\b|\bheader\b|\bchannels?\b|\bpassages?\b|\bin the (?:room|tank|combustor)\b"
);
const NAMED_EXTERNAL: &str = concat!(
    r"\bcars?\b|\bvehicles?\b|\btrucks?\b|\bbus\b|\btrains?\b|\bwings?\b|\bairfoils?\b|",
    r"\baerofoils?\b|\baircraft\b|\bairplanes?\b|\baeroplanes?\b|\bplanes?\b|\bdrones?\b|",
    r"\buavs?\b|\bfuselage\b|\brockets?\b|\bmissiles?\b|\bhull\b|\bships?\b|\bboats?\b|",
    r"\bbuildings?\b|\bcity\b|\bbridges?\b|\bcyclists?\b|\bbikes?\b|\bhelmets?\b|",
    r"\bturbine blades?\b|\bwind turbines?\b|\bpropellers?\b|\bbluff bod(?:y|ies)\b|\bspoilers?\b"
);
const ANSWER_INTERNAL: &str = concat!(
    r"^\s*(?:(?:it|the flow|flow)\s+(?:goes\s+|flows\s+|is\s+)?)?(?:through(?:\s+(?:it|the part))?|",
    r"inside|internal(?:ly)?|within)\s*[.!]*\s*$"
);
const ANSWER_EXTERNAL: &str = concat!(
    r"^\s*(?:(?:it|the flow|flow)\s+(?:goes\s+|flows\s+|is\s+)?)?(?:a?round(?:\s+(?:it|the part))?|",
    r"outside|external(?:ly)?|over\s+it|past\s+it)\s*[.!]*\s*$"
);

/// A pattern of this module, compiled once with Python's classes under re.IGNORECASE.
macro_rules! rx {
    ($pattern:ident) => {{
        static R: OnceLock<Words> = OnceLock::new();
        R.get_or_init(|| Words::new($pattern))
    }};
}

// ------------------------------------------------------------------------------------------------
// Python's values

fn truthy(v: &Value) -> Result<bool, String> {
    Ok(vocabulary_rs::port::truthy(v))
}

/// `v.get(key)`, null for a key that is not there; Python's AttributeError for what is no dict.
fn get<'a>(v: &'a Value, key: &str) -> Result<&'a Value, String> {
    let held = field(v, key).ok_or_else(|| {
        format!(
            "AttributeError: '{}' object has no attribute 'get'",
            type_name(v)
        )
    })?;
    Ok(held.unwrap_or(&Value::Null))
}

fn is_dict(v: &Value) -> bool {
    field(v, "").is_some()
}

/// `v.get(key)` when it is a dict, else None (`isinstance(facts.get(key), dict)`).
fn dict_at<'a>(v: &'a Value, key: &str) -> Result<Option<&'a Value>, String> {
    Ok(Some(get(v, key)?).filter(|d| is_dict(d)))
}

/// Whether `v.get(key)` holds, of a part of the facts that may be missing.
fn holds(part: Option<&Value>, key: &str) -> Result<bool, String> {
    part.map_or(Ok(false), |p| truthy(get(p, key)?))
}

fn has(part: Option<&Value>, key: &str) -> bool {
    part.and_then(|p| field(p, key)).flatten().is_some()
}

/// `str(v.get(first) or v.get(second) or "")`.
fn either(v: &Value, first: &str, second: &str) -> Result<String, String> {
    let said = str_or_empty(get(v, first)?)?;
    if said.is_empty() {
        str_or_empty(get(v, second)?)
    } else {
        Ok(said)
    }
}

/// `raw or []`, iterated.
fn items(raw: &Value) -> Result<Vec<Value>, String> {
    if truthy(raw)? {
        iterate(raw)
    } else {
        Ok(Vec::new())
    }
}

/// `_num`: a float, or the default for what is none; an int past a float's range is Python's OverflowError.
fn num(v: &Value, default: f64) -> Result<f64, String> {
    Ok(float_caught(v)?.unwrap_or(default))
}

fn nums(raw: &Value) -> Result<Vec<f64>, String> {
    let all = if truthy(raw)? {
        iterate(raw)?
    } else {
        vec![json!(0); 3]
    };
    all.iter().map(|v| num(v, 0.0)).collect()
}

/// `int(x)`: whole, as a float; Python's errors for NaN and infinity.
fn int(x: f64) -> Result<f64, String> {
    match x {
        x if x.is_nan() => Err("ValueError: cannot convert float NaN to integer".into()),
        x if x.is_infinite() => {
            Err("OverflowError: cannot convert float infinity to integer".into())
        }
        x => Ok(x.trunc() + 0.0),
    }
}

/// `max(a, b)` and `min(a, b)`: the first unless the second is strictly more (less), so NaN stays where it is.
fn max(a: f64, b: f64) -> f64 {
    if b > a { b } else { a }
}

fn min(a: f64, b: f64) -> f64 {
    if b < a { b } else { a }
}

/// `sum(items)` of floats as CPython 3.12 adds them, with Neumaier's compensation.
fn sum(items: impl Iterator<Item = f64>) -> f64 {
    let (mut total, mut lost) = (0.0_f64, 0.0);
    for x in items {
        let t = total + x;
        lost += if total.abs() >= x.abs() {
            (total - t) + x
        } else {
            (x - t) + total
        };
        total = t;
    }
    if lost != 0.0 && lost.is_finite() {
        total + lost
    } else {
        total
    }
}

/// `sorted(xs)` of a few floats as CPython's listsort does it: a NaN is never less, so where it stands matters.
fn sorted(mut a: Vec<f64>) -> Vec<f64> {
    let n = a.len();
    if n < 2 {
        return a;
    }
    let mut run = 2;
    let down = a[1] < a[0];
    while run < n && (a[run] < a[run - 1]) == down {
        run += 1;
    }
    if down {
        a[..run].reverse();
    }
    for i in run..n {
        let (pivot, mut l, mut r) = (a[i], 0, i);
        while l < r {
            let p = l + (r - l) / 2;
            if pivot < a[p] { r = p } else { l = p + 1 }
        }
        a.copy_within(l..i, l + 1);
        a[l] = pivot;
    }
    a
}

/// `round(x, 2)` as the bindings carry a float.
fn round2(x: f64) -> Value {
    match x {
        x if x.is_nan() => json!({ "$num": "NaN" }),
        x if x.is_infinite() => json!({ "$num": if x > 0.0 { "Infinity" } else { "-Infinity" } }),
        x => match format!("{x:.2}").parse::<f64>() {
            Ok(r) if r == 0.0 && r.is_sign_negative() => json!({ "$num": "-0" }),
            r => json!(r.unwrap_or(x)),
        },
    }
}

fn short<T>(all: &[T], i: usize) -> Result<&T, String> {
    all.get(i)
        .ok_or_else(|| "IndexError: list index out of range".into())
}

// ------------------------------------------------------------------------------------------------
// the words

/// What the user's own words say about the flow: its kind, "said" or "named", and the cue words read.
#[derive(Default)]
struct Said {
    kind: &'static str,
    tier: &'static str,
    words: Vec<String>,
}

impl Said {
    fn data(self) -> Value {
        json!({ "kind": self.kind, "tier": self.tier, "words": { "$tuple": self.words } })
    }
}

fn space(c: char) -> bool {
    c.is_whitespace() || ('\u{1C}'..='\u{1F}').contains(&c)
}

/// `" ".join(text.split())`.
fn joined(text: &str) -> String {
    let words: Vec<&str> = text.split(space).filter(|w| !w.is_empty()).collect();
    words.join(" ")
}

/// `[m.group(0).strip().lower() for m in rx.finditer(text)]`, given the text folded too.
pub fn hits(rx: &Words, text: &str, folded: &str) -> Vec<String> {
    let of = |(from, to): (usize, usize)| -> String {
        text.chars().skip(from).take(to - from).collect()
    };
    let spans = rx.spans(folded).into_iter();
    spans.map(|s| lower(of(s).trim_matches(' '))).collect()
}

/// `words_reading`: the flow the words state, else the flow the object they name implies, else nothing.
fn read_words(text: &str) -> Said {
    let said = joined(text);
    let folded = fold(&said);
    if said.is_empty() {
        return Said::default();
    }
    let one = |inside: Vec<String>, outside: Vec<String>, tier| match (
        inside.is_empty(),
        outside.is_empty(),
    ) {
        (false, true) => Some(Said {
            kind: INTERNAL,
            tier,
            words: inside,
        }),
        (true, false) => Some(Said {
            kind: EXTERNAL,
            tier,
            words: outside,
        }),
        (false, false) if tier == "said" => Some(Said {
            kind: "",
            tier: "both",
            words: [inside, outside].concat(),
        }),
        _ => None,
    };
    let stated = if rx!(TAKEN_BACK).found(&folded) {
        None
    } else {
        one(
            hits(rx!(SAID_INTERNAL), &said, &folded),
            hits(rx!(SAID_EXTERNAL), &said, &folded),
            "said",
        )
    };
    stated
        .or_else(|| {
            one(
                hits(rx!(NAMED_INTERNAL), &said, &folded),
                hits(rx!(NAMED_EXTERNAL), &said, &folded),
                "named",
            )
        })
        .unwrap_or_default()
}

/// Port of `words_reading_data`.
pub fn words_reading_data(text: String) -> Result<Value, String> {
    Ok(read_words(&text).data())
}

/// Port of `answer_reading_data`: the words as the answer to the one question.
pub fn answer_reading_data(text: String) -> Result<Value, String> {
    let got = read_words(&text);
    let said = joined(&text);
    let folded = fold(&said);
    let kind = if got.tier == "said" {
        return Ok(got.data());
    } else if rx!(ANSWER_INTERNAL).found(&folded) {
        INTERNAL
    } else if rx!(ANSWER_EXTERNAL).found(&folded) {
        EXTERNAL
    } else {
        return Ok(got.data());
    };
    Ok(Said {
        kind,
        tier: "said",
        words: vec![lower(&said)],
    }
    .data())
}

/// Port of `topology_of_words`: the flow the words give, "internal", "external" or "".
pub fn topology_of_words(text: String) -> Result<String, String> {
    Ok(read_words(&text).kind.to_owned())
}

// ------------------------------------------------------------------------------------------------
// the geometry

/// One reading of the flow kind: the kind it points to, how sure, why in plain words, and the measured situation.
struct Reading {
    kind: String,
    confidence: f64,
    reason: String,
    case: &'static str,
}

fn read(
    kind: &str,
    confidence: f64,
    reason: impl Into<String>,
    case: &'static str,
) -> Result<Reading, String> {
    Ok(Reading {
        kind: kind.to_owned(),
        confidence,
        reason: reason.into(),
        case,
    })
}

fn is_flow(kind: &str) -> bool {
    kind == INTERNAL || kind == EXTERNAL
}

fn dicts(raw: &Value) -> Result<Vec<Value>, String> {
    Ok(items(raw)?.into_iter().filter(is_dict).collect())
}

/// `_ends_span`: how much of a straight solid's cross-section its widest end covers.
fn ends_span(ports: &[Value], facts: &Value) -> Result<f64, String> {
    let size = nums(get(facts, "size_mm")?)?;
    let normal: Vec<f64> = nums(get(short(ports, 0)?, "normal")?)?
        .iter()
        .map(|x| x.abs())
        .collect();
    let mut axis = 0;
    short(&normal, 0)?;
    for k in 1..3 {
        if *short(&normal, k)? > normal[axis] {
            axis = k;
        }
    }
    let mut sides = Vec::new();
    for k in (0..3).filter(|k| *k != axis) {
        sides.push(*short(&size, k)?);
    }
    let across = max(sides[0], sides[1]);
    if across > 0.0 {
        let mut widest = f64::NEG_INFINITY;
        for (i, o) in ports.iter().enumerate() {
            let d = num(get(o, "diameter_mm")?, 0.0)?;
            let width = if d > 0.0 {
                d
            } else {
                max(
                    num(get(o, "width_mm")?, 0.0)?,
                    num(get(o, "height_mm")?, 0.0)?,
                )
            };
            widest = if i == 0 { width } else { max(widest, width) };
        }
        return Ok(widest / across);
    }
    Ok(0.0)
}

/// `_straight_pair`: two mouths that face opposite ways on one line.
fn straight_pair(ports: &[Value]) -> Result<bool, String> {
    let [a, b] = ports else {
        return Ok(false);
    };
    let at = |o: &Value, key: &str| get(o, key).and_then(nums);
    let (Ok(n0), Ok(n1), Ok(c0), Ok(c1)) = (
        at(a, "normal"),
        at(b, "normal"),
        at(a, "centroid_mm"),
        at(b, "centroid_mm"),
    ) else {
        return Ok(false);
    };
    let dot = sum(n0.iter().zip(&n1).map(|(a, b)| a * b));
    let d: Vec<f64> = c0.iter().zip(&c1).map(|(a, b)| b - a).collect();
    let along = sum(d.iter().zip(&n1).map(|(a, b)| a * b));
    let lateral = max(sum(d.iter().map(|v| v * v)) - along * along, 0.0).sqrt();
    let width = |o: &Value| -> Result<f64, String> {
        let d = num(get(o, "diameter_mm")?, 0.0)?;
        if d != 0.0 {
            return Ok(d);
        }
        Ok(2.0 * (max(num(get(o, "area_mm2")?, 0.0)?, 0.0) / std::f64::consts::PI).sqrt())
    };
    let wide = max(width(a)?, width(b)?);
    Ok(dot < -STRAIGHT && lateral <= OFF_LINE * max(wide, 1e-9))
}

/// `_geometry`: what the measured shape alone says.
fn geometry(facts: &Value) -> Result<Reading, String> {
    let scout = either(facts, "flow_scout", "flow")?;
    let kind = either(facts, "input_kind_scout", "input_kind")?;
    let body = str_or_empty(get(facts, "body_kind")?)?;
    let sureness = get(facts, "confidence")?;
    let conf = if truthy(sureness)? {
        num(get(sureness, "input_kind")?, 0.5)?
    } else {
        0.5
    };
    let mut ports = Vec::new();
    for o in dicts(get(facts, "openings")?)? {
        if matches!(get(&o, "role")?.as_str(), Some("inlet" | "outlet")) {
            ports.push(o);
        }
    }
    let n = ports.len();
    let ins = dict_at(facts, "inside")?.filter(|m| truthy(m) != Ok(false));
    let seen = ins.map(|i| get(i, "mapped")).transpose()?;
    let mapped = seen.is_some_and(|m| *m != Value::Bool(false)) && has(ins, "has_inside");
    let mut mouths = None;
    for m in ins.map_or(Ok(Vec::new()), |i| items(get(i, "mouths_per_passage")?))? {
        let m = int(num(&m, 0.0)?)?;
        mouths = Some(mouths.map_or(m, |most| max(most, m)));
    }
    let mouths = mouths.unwrap_or(0.0);
    let through = mapped && holds(ins, "has_inside")? && mouths >= 2.0;
    let size = get(facts, "size_mm")?;
    let size = sorted(nums(size)?);
    let volume = short(&size, 0)? * short(&size, 1)? * short(&size, 2)?;
    let enclosed = match ins {
        Some(i) if has(ins, "enclosed_mm3") => num(get(i, "enclosed_mm3")?, -1.0)?,
        _ => -1.0,
    };
    let open_edges = match dict_at(facts, "surface")? {
        Some(s) => int(num(get(s, "open_edges_not_openings")?, 0.0)?)?,
        None => 0.0,
    };
    let overruled = match dict_at(facts, "reading")? {
        Some(r) if truthy(get(r, "kind")?)? => str_or_empty(get(get(r, "kind")?, "body_kind")?)?,
        _ => String::new(),
    };
    let solids = int(num(get(facts, "solids")?, 0.0)?)?;

    if holds(dict_at(facts, "air_region")?, "found")? {
        let why = "the file is the air round a part: the fluid flows around the part";
        return read(EXTERNAL, 0.8, why, "air_region");
    }
    let reach = dict_at(facts, "reach")?;
    if holds(reach, "dropped")?
        && reach.map(|r| get(r, "pair")).transpose()? == Some(&Value::Bool(false))
        && n < 2
    {
        if holds(reach, "hollow_one_opening")? {
            let why = concat!(
                "it is hollow with one opening: fluid could fill it, but no opening leads ",
                "through it to another"
            );
            return read(UNDECIDED, 0.5, why, "one_opening");
        }
        let why = concat!(
            "none of its openings lets fluid into a passage that leads to another ",
            "opening: a body in a flow"
        );
        return read(EXTERNAL, 0.8, why, "no_way_in");
    }
    let inward = scout == INTERNAL;
    if inward && (get(facts, "openings_from")? == "fluid_volume" || body == "assembly_cavity") {
        return read(
            INTERNAL,
            0.85,
            format!("the parts close off a space inside them at {n} openings"),
            "cavity",
        );
    }
    if body == "rotor" || overruled == "rotor" {
        return read(EXTERNAL, 0.75, "it is blades round a hub", "rotor");
    }
    let perf = dict_at(facts, "perforated")?;
    if let (Some(p), true) = (perf, holds(perf, "proposed")?) {
        let what = if get(p, "kind")? == "grille" {
            "a grille"
        } else {
            "a perforated plate"
        };
        let holes = int(num(get(p, "holes")?, 0.0)?)?;
        let why =
            format!("it has {holes:.0} short holes side by side through a thin plate: ") + what;
        return read(
            INTERNAL,
            0.7,
            why + " the fluid flows through",
            "perforated",
        );
    }
    let flat = size[2] > 0.0 && size[0] <= 1e-6 * size[2];
    let hollow = mapped && enclosed >= 0.0 && volume > 0.0 && enclosed < SHEET_SHARE * volume;
    if flat || (hollow && (open_edges > 0.0 || body == "surface")) {
        let why = concat!(
            "it is a surface with nothing inside it: a duct's wall, a body's skin or a ",
            "single boundary patch look the same"
        );
        return read(UNDECIDED, 0.4, why, "sheet");
    }
    if through && inward && body == "surface" {
        let why = concat!(
            "it is an open skin with open ends: a duct's wall and a body's skin open at ",
            "its ends look the same"
        );
        return read(UNDECIDED, 0.5, why, "open_skin");
    }
    if through && inward {
        let why = format!(
            "its open ends lead into a way through it ({mouths:.0} mouths on the inside-space map)"
        );
        return read(INTERNAL, 0.9, why, "passage_wall");
    }
    if through {
        let why = "its faces read as a body, but the inside-space map finds a way through it";
        return read(UNDECIDED, 0.5, why, THROUGH_CASE);
    }
    if body == "scene" {
        let pieces = int(num(get(facts, "components")?, 0.0)?)?;
        let why = format!("it is {pieces:.0} separate pieces, a scene ") + "the fluid flows around";
        return read(EXTERNAL, 0.7, why, "scene");
    }
    if mapped && inward && (body == "pipe_wall" || body == "hollow_wall") {
        let why = "it has ring-shaped ends, but the inside-space map finds no way through it";
        return read(UNDECIDED, 0.45, why, "rings_no_way");
    }
    if overruled == "bar" || body == "bar" {
        let why = concat!(
            "a straight convex bar with two flat ends: the fluid inside a straight pipe, or ",
            "a bar in a cross-flow"
        );
        return read(UNDECIDED, 0.5, why, "bar");
    }
    if inward && kind == "fluid-domain" && body == "single_solid" {
        if solids > 1.0 {
            let why = format!(
                "{solids:.0} closed solids whose flat ends read as the mouths of passages: "
            );
            return read(
                INTERNAL,
                0.65,
                why + "the fluid's own volume",
                "solids_with_ends",
            );
        }
        if straight_pair(&ports)? {
            if ends_span(&ports, facts)? >= SPANS {
                let why = concat!(
                    "a straight closed solid whose flat ends are its whole cross-section: the fluid inside a ",
                    "straight pipe (a stepped rod looks the same)"
                );
                return read(INTERNAL, 0.7, why, "straight_passage");
            }
            let why = concat!(
                "a straight closed solid that bulges well past its two flat ends: the fluid ",
                "of a chamber between two pipes, or a body on a support"
            );
            return read(UNDECIDED, 0.5, why, "straight_bulge");
        }
        let why = format!(
            "a closed solid shaped like a passage, bent or branched, its {n} flat ends the mouths: "
        );
        return read(INTERNAL, 0.8, why + "the fluid itself", "fluid_body");
    }
    if inward && (body == "annular_fluid" || body == "single_solid") && kind == "fluid-domain" {
        let why = "a closed solid read as the fluid itself (an annulus or a tube network)";
        return read(INTERNAL, 0.65, why, "lumen");
    }
    let outward = scout == EXTERNAL;
    if outward && body == "single_solid" && n >= 2 {
        let why =
            format!("a closed solid whose {n} flat ends do not read as the mouths of a passage ");
        return read(
            EXTERNAL,
            0.7,
            why + "(too small, or too many odd faces): a body in a flow",
            "body_with_ends",
        );
    }
    if outward && body == "single_solid" {
        return read(
            EXTERNAL,
            0.8,
            "a closed solid with no mouths of a passage: a body in a flow",
            "body",
        );
    }
    if outward && body == "surface" && (open_edges == 0.0 || (mapped && n == 0)) {
        let why = "its surfaces have no openings a fluid could pass and no inside";
        return read(EXTERNAL, 0.65, why, "closed_surfaces");
    }
    if is_flow(&scout) {
        return read(
            &scout,
            conf,
            "the measuring step's reading of its faces",
            "scout",
        );
    }
    read(UNDECIDED, 0.0, "nothing measured says", "nothing")
}

/// `geometry_reading`: a reading that breaks says nothing.
fn shape(facts: &Value) -> Reading {
    geometry(facts).unwrap_or_else(|_| Reading {
        kind: UNDECIDED.to_owned(),
        confidence: 0.0,
        reason: "the shape could not be read".to_owned(),
        case: "unread",
    })
}

/// Port of `geometry_reading_data`.
pub fn geometry_reading_data(facts: Value) -> Result<Value, String> {
    let r = shape(&facts);
    let sure = if r.confidence.is_finite() && r.confidence != 0.0 {
        json!(r.confidence)
    } else {
        round2(r.confidence)
    };
    Ok(json!({ "kind": r.kind, "confidence": sure, "reason": r.reason, "case": r.case }))
}

// ------------------------------------------------------------------------------------------------
// what is measured

/// `contradiction`, its facts read in place.
fn against(facts: &Value, flow: &str, kind: &str) -> Result<&'static str, String> {
    let inside = dict_at(facts, "inside")?.filter(|m| truthy(m) != Ok(false));
    let seen = inside.map(|i| get(i, "mapped")).transpose()?;
    let mapped = seen.is_some_and(|m| *m != Value::Bool(false));
    if flow == INTERNAL {
        if dicts(get(facts, "openings")?)?.len() < 2 {
            return Ok("the measuring step found fewer than two openings for the fluid to pass");
        }
        if mapped && !holds(inside, "has_inside")? {
            if kind == "body-surface" {
                return Ok("the part's inside-space map shows no way through it");
            }
            if let Some(i) = inside.filter(|_| has(inside, "enclosed_mm3"))
                && num(get(i, "enclosed_mm3")?, 0.0)? <= 0.0
            {
                return Ok("the part's inside-space map shows no volume for the fluid");
            }
        }
    }
    if flow == EXTERNAL && mapped && holds(inside, "has_inside")? {
        return Ok("the part's inside-space map shows a passage through it");
    }
    Ok("")
}

/// Port of `contradiction`: why a flow kind goes against what was measured, else "".
pub fn contradiction(facts: Value, flow: String, kind: String) -> Result<String, String> {
    against(&facts, &flow, &kind).map(str::to_owned)
}

/// The flow an input kind goes with.
fn flow_of(kind: &str) -> &'static str {
    match kind {
        "body-surface" | "fluid-domain" => INTERNAL,
        "solid-body" => EXTERNAL,
        _ => "",
    }
}

/// Port of `input_kind_for`: the input kind that goes with a flow kind.
pub fn input_kind_for(flow: String, facts: Value, said_kind: String) -> Result<String, String> {
    let fits = |kind: &str| match kind {
        "solid-assembly" => flow == INTERNAL,
        kind => !flow_of(kind).is_empty() && flow_of(kind) == flow,
    };
    let scout = either(&facts, "input_kind_scout", "input_kind")?;
    if fits(&said_kind) {
        return Ok(said_kind);
    }
    if fits(&scout) {
        return Ok(scout);
    }
    let kind = if flow == EXTERNAL {
        "solid-body"
    } else if holds(dict_at(&facts, "inside")?, "has_inside")? {
        "body-surface"
    } else {
        "fluid-domain"
    };
    Ok(kind.to_owned())
}

// ------------------------------------------------------------------------------------------------
// the record

/// Who decided what: `_record`'s parameters.
struct Decision<'a> {
    kind: &'a str,
    best: &'a str,
    confidence: f64,
    by: &'a str,
    rule: &'a str,
    reasons: Vec<String>,
    said_kind: &'a str,
    /// Whether an undecided record carries the one question.
    ask: bool,
}

/// `_record`.
fn record(d: Decision<'_>, geometry: Option<&Reading>, facts: &Value) -> Result<Value, String> {
    let flow = if is_flow(d.kind) { d.kind } else { d.best };
    let mut out = json!({
        "kind": d.kind, "flow": flow, "best_guess": d.best, "confidence": round2(d.confidence), "by": d.by,
        "rule": d.rule, "reasons": d.reasons, "question": if d.kind == UNDECIDED && d.ask { QUESTION } else { "" },
        "input_kind": input_kind_for(flow.to_owned(), facts.clone(), d.said_kind.to_owned())?,
    });
    if let Some(g) = geometry {
        out["geometry"] =
            json!({ "kind": g.kind, "confidence": round2(g.confidence), "case": g.case });
    }
    Ok(out)
}

/// `_picture`: the model's flow, sureness, kind and part name from a sanitized naming answer, or None.
fn picture(vision: &Value) -> Result<Option<(String, f64, String, String)>, String> {
    if !is_dict(vision) || has(Some(vision), "error") {
        return Ok(None);
    }
    let kind = str_or_empty(get(vision, "input_kind")?)?;
    let said = str_or_empty(get(vision, "flow")?)?;
    let flow = if said.is_empty() {
        flow_of(&kind).to_owned()
    } else {
        said
    };
    if !is_flow(&flow) || (!kind.is_empty() && flow_of(&kind) != flow) {
        return Ok(None);
    }
    let sure = num(get(vision, "confidence")?, 0.0)?;
    Ok(Some((
        flow,
        sure,
        kind,
        str_or_empty(get(vision, "part")?)?,
    )))
}

fn quote(words: &[String]) -> String {
    let mut once: Vec<String> = Vec::new();
    for w in words {
        let w = format!("\"{w}\"");
        if !once.contains(&w) {
            once.push(w);
        }
    }
    once.join(", ")
}

/// `_decide`: what the file declares, the user's stated words, the measured shape with the object named and the
/// pictures weighed against it, else undecided with the one question.
fn weigh(
    facts: &Value,
    words: &str,
    vision: &Value,
    opus: Option<&Value>,
) -> Result<Value, String> {
    let ask = opus.is_none();
    if get(facts, "check_mode")? == "thermal" || get(facts, "input_kind")? == "solid-assembly" {
        let file = Decision {
            kind: INTERNAL,
            best: INTERNAL,
            confidence: 0.95,
            by: "file",
            rule: RULE_FILE,
            reasons: vec!["the file itself declares its parts and the air among them".to_owned()],
            said_kind: "",
            ask,
        };
        return record(file, None, facts);
    }
    let geo = shape(facts);
    // on Opus's part nothing reads the words here
    let said = read_words(if opus.is_some() { "" } else { words });
    let shaped = is_flow(&geo.kind);
    let way = match geo.kind.as_str() {
        INTERNAL => Some("flow through it"),
        EXTERNAL => Some("flow around it"),
        _ => None,
    };
    let geo_line = match way {
        Some(way) => format!("the shape reads as {way}: {}", geo.reason),
        None => format!("the shape alone cannot tell: {}", geo.reason),
    };
    // Opus read the user's words and set the flow: it wins, as the user's words do on the older route
    let opus = opus
        .filter(|o| truthy(o).unwrap_or(true))
        .cloned()
        .unwrap_or_else(|| json!({}));
    let set_flow = str_or_empty(get(&opus, "flow")?)?;
    if is_flow(&set_flow) {
        let said = joined(&either(&opus, "flow_said", "said")?);
        let said: String = said.chars().take(120).collect();
        let why = either(&opus, "flow_why", "why")?;
        let why = why.trim_matches(space);
        let mut first = if said.is_empty() {
            "the AI mesh engineer read it in your words".to_owned()
        } else {
            format!("you said {}", quote(&[said]))
        };
        if !why.is_empty() {
            first += &format!(" ({why})");
        }
        let mut reasons = vec![first];
        if shaped && geo.kind != set_flow {
            reasons.push(format!("{geo_line}; your words win"));
        }
        let d = Decision {
            kind: &set_flow,
            best: &set_flow,
            confidence: 0.95,
            by: "opus",
            rule: RULE_OPUS,
            reasons,
            said_kind: "",
            ask,
        };
        return record(d, Some(&geo), facts);
    }
    let mut best = if shaped {
        geo.kind.clone()
    } else {
        either(facts, "flow_scout", "flow")?
    };
    if best.is_empty() || geo.case == THROUGH_CASE {
        best = INTERNAL.to_owned();
    }
    let your_words_win = || format!("{geo_line}; your words win");
    let by_words = |confidence: f64, reasons: Vec<String>| {
        let d = Decision {
            kind: said.kind,
            best: said.kind,
            confidence,
            by: "words",
            rule: RULE_WORDS,
            reasons,
            said_kind: "",
            ask,
        };
        record(d, Some(&geo), facts)
    };
    if said.tier == "said" {
        let mut reasons = vec![format!("you said {}", quote(&said.words))];
        if shaped && geo.kind != said.kind {
            reasons.push(your_words_win());
        }
        return by_words(0.95, reasons);
    }
    // a sureness that is no number is not under the bar either
    let decided = shaped && !matches!(geo.confidence.partial_cmp(&DECIDE_AT), Some(Ordering::Less));
    let mut kind = if decided {
        geo.kind.clone()
    } else {
        UNDECIDED.to_owned()
    };
    let mut conf = geo.confidence;
    if said.tier == "named" {
        let mut reasons = vec![format!("you named {}", quote(&said.words))];
        if kind == said.kind {
            reasons.push(geo_line.clone());
            return by_words(max(conf, 0.85), reasons);
        }
        if shaped {
            reasons.push(your_words_win());
        }
        return by_words(0.8, reasons);
    }
    let (mut by, mut rule, mut said_kind) = ("geometry", RULE_GEOMETRY, String::new());
    let mut reasons = vec![geo_line.clone()];
    if let Some((p_flow, p_conf, p_kind, p_part)) = picture(vision)? {
        let why = against(facts, &p_flow, &p_kind)?;
        let name = if p_part.is_empty() {
            String::new()
        } else {
            format!(" ({p_part})")
        };
        let way = if p_flow == INTERNAL {
            "through"
        } else {
            "around"
        };
        if p_flow == kind {
            conf = max(conf, min(p_conf, 0.9));
            reasons.push(format!("the pictures agree{name}"));
        } else if !why.is_empty() {
            let first =
                format!("The pictures suggested the fluid flows {way} it{name}, but {why}, ");
            reasons.push(first + "so the measured reading stands.");
        } else if p_conf >= max(conf, DECIDE_AT - PICTURE_MARGIN) + PICTURE_MARGIN {
            reasons.insert(0, format!("the pictures show flow {way} it{name}"));
            (by, rule) = ("pictures", RULE_PICTURES);
            (kind, best, conf, said_kind) = (p_flow.clone(), p_flow, p_conf, p_kind);
        } else {
            let first = format!("the pictures suggested flow {way} it{name}, ");
            reasons.push(first + "not surely enough to decide");
        }
    }
    let open = kind == UNDECIDED;
    if open {
        (by, rule) = ("guess", RULE_UNDECIDED);
    }
    let d = Decision {
        kind: &kind,
        best: if open { &best } else { &kind },
        confidence: conf,
        by,
        rule,
        reasons,
        said_kind: &said_kind,
        ask,
    };
    let mut out = record(d, Some(&geo), facts)?;
    if open && geo.case == THROUGH_CASE && best == INTERNAL {
        out["guess_rule"] = json!(RULE_THROUGH_GUESS);
    }
    Ok(out)
}

/// Port of `decide`: the flow kind, the flow to draw meanwhile, how sure, who decided and the reasons.
pub fn decide(
    facts: Value,
    words: String,
    vision: Option<Value>,
    opus: Option<Value>,
) -> Result<Value, String> {
    let opus = opus.filter(|o| !o.is_null());
    let known = if is_dict(&facts) {
        facts.clone()
    } else {
        json!({})
    };
    if let Ok(out) = weigh(&known, &words, &vision.unwrap_or_default(), opus.as_ref()) {
        return Ok(out);
    }
    let best = if truthy(&facts)? {
        str_or_empty(get(&facts, "flow")?)?
    } else {
        String::new()
    };
    let unread = Decision {
        kind: UNDECIDED,
        best: if best.is_empty() { INTERNAL } else { &best },
        confidence: 0.0,
        by: "guess",
        rule: RULE_UNDECIDED,
        reasons: vec!["the part could not be read".to_owned()],
        said_kind: "",
        ask: opus.is_none(),
    };
    record(unread, None, &known)
}

/// Port of `answer`: the record once the user's words state the flow; words that say nothing leave it as it was.
pub fn answer(record: Value, facts: Value, text: String) -> Result<Value, String> {
    if read_words(&text).tier == "said" {
        decide(facts, text, None, None)
    } else {
        Ok(record)
    }
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn the_users_words_win_over_the_shape() {
        let facts =
            json!({"flow_scout": "external", "body_kind": "single_solid", "size_mm": [1, 2, 3]});
        let got = decide(facts.clone(), "the air flows through it".into(), None, None).unwrap();
        assert_eq!(
            (&got["kind"], &got["rule"]),
            (&json!("internal"), &json!("FLOW-1"))
        );
        let got = decide(facts, String::new(), None, None).unwrap();
        assert_eq!(
            (&got["kind"], &got["confidence"]),
            (&json!("external"), &json!(0.8))
        );
    }

    #[test]
    fn nothing_measured_asks_the_one_question() {
        let got = decide(json!({"size_mm": 5}), String::new(), None, None).unwrap();
        assert_eq!(got["question"], QUESTION);
        assert_eq!(got["geometry"]["case"], "unread");
        assert_eq!(
            answer_reading_data("Around it.".into()).unwrap()["kind"],
            EXTERNAL
        );
    }
}
