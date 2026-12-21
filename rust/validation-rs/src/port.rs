//! The Rust port of `src/meshpipeline/agents/intake/validation.py`: the checks a submitted set of
//! requirements passes before it can become a run. `normalise_submission` (it returns a frozen
//! dataclass) stays in Python behind the plain-data adapter `normalise_submission_data`.
//!
//! Values arrive in the recording encoding; Python's own rules for them (truthiness, `repr`,
//! iteration, `float()`) are domain-extent-gate-rs's. A `str` holding a lone surrogate is refused.

#![forbid(unsafe_code)]

use admission_rules_rs::port::{self as rules, tables::PURPOSES};
use domain_extent_gate_rs::port::{
    Fail, dict, get, items, iterate, repr, requested_in_words, text, to_float, to_str, truthy,
    type_name,
};
use patch_names_rs::port::{self as names, casefold};
use serde_json::{Map, Value, json};
use std::collections::BTreeSet;
use unit_clarification_rs::port::lower;
use vocabulary_rs::port::{choices_text, humanize, to_display};

const DIMENSIONALITIES: [&str; 2] = ["2D", "3D"];
const FIDELITIES: [&str; 3] = ["draft", "standard", "max"];
const DEFAULT_FIDELITY: &str = "standard";
const EXTENT_DIRECTIONS: [&str; 4] = ["upstream", "downstream", "lateral", "vertical"];
const FLOW_AXES: [&str; 6] = ["+x", "-x", "+y", "-y", "+z", "-z"];
const GROUND_PATCH: &str = "ground";
const PI: f64 = std::f64::consts::PI;
const MIN_DECLARED_AREA_SEPARATION: f64 = 5.0 / 3.0;

/// The admission codes no gathering fixes, each with the declared fields it names in conflict.
const HARD: [(&str, &str); 11] = [
    ("purpose_incompatible", "purpose"),
    ("input_kind_incompatible", "input_kind"),
    ("dimensionality_unsupported", "dimensionality"),
    ("symmetry_unsupported", "patches"),
    ("multiple_wall_patches_unsupported", "patches"),
    ("ground_plane_unsupported", "patches"),
    ("boundary_count_unsupported", "patches"),
    ("geometry_unsuitable", "geometry"),
    ("geometry_form_unsupported", "geometry"),
    ("source_format_unsupported", "geometry"),
    ("patch_names_fixed_by_source", "patches"),
];

const PRESERVED_LINE: &str = "Nothing was changed - every value you declared is preserved exactly.";

/// A message built from the original's own literal pieces, joined.
macro_rules! pieces {
    ($($p:expr),+ $(,)?) => {
        [$(String::from($p)),+].concat()
    };
}

fn revise_question() -> String {
    pieces!(
        "Which would you like to revise: the engine, the purpose, the input kind, the dimensionality, ",
        "or the patches? Ask me to list the compatible engines and I will.",
    )
}

// ------------------------------------------------------------------------------------------------
// Python's values

fn strip(s: &str) -> &str {
    s.trim_matches(|c: char| c.is_whitespace() || ('\u{1C}'..='\u{1F}').contains(&c))
}

fn quoted(s: &str) -> String {
    repr(&json!(s))
}

/// `d.get(key)`, `None` for a key it does not hold.
fn field(d: &Value, key: &str) -> Result<Value, String> {
    Ok(get(d, key)?.cloned().unwrap_or(Value::Null))
}

fn is_dict(v: &Value) -> bool {
    dict(v).is_some()
}

fn is_list(v: &Value) -> bool {
    type_name(v) == "list"
}

/// A `str`'s text (None for another type).
fn as_text(v: &Value) -> Result<Option<String>, String> {
    let Some(points) = text(v) else {
        return Ok(None);
    };
    let read: Option<String> = points.into_iter().map(char::from_u32).collect();
    read.map(Some).ok_or_else(|| {
        "TypeError: str holds a lone surrogate, which a Rust String cannot hold".into()
    })
}

/// `(v or "").strip()`.
fn stripped(v: &Value) -> Result<String, String> {
    if !truthy(v) {
        return Ok(String::new());
    }
    let s = as_text(v)?.ok_or_else(|| {
        format!(
            "AttributeError: '{}' object has no attribute 'strip'",
            type_name(v)
        )
    })?;
    Ok(strip(&s).to_owned())
}

fn strip_field(d: &Value, key: &str) -> Result<String, String> {
    stripped(&field(d, key)?)
}

/// `for x in (v or [])`.
fn each(v: &Value) -> Result<Vec<Value>, String> {
    if truthy(v) {
        iterate(v)
    } else {
        Ok(Vec::new())
    }
}

/// `isinstance(v, (int, float))`: a bool is one.
fn is_number(v: &Value) -> bool {
    matches!(type_name(v), "int" | "float" | "bool")
}

/// A number that is no bool, for a comparison (an int past the largest float compares as infinite).
fn number(v: &Value) -> Option<f64> {
    if !is_number(v) || v.is_boolean() {
        return None;
    }
    Some(to_float(v).unwrap_or_else(|_| {
        if repr(v).starts_with('-') {
            f64::NEG_INFINITY
        } else {
            f64::INFINITY
        }
    }))
}

/// `float(v)`.
fn float(v: &Value) -> Result<f64, String> {
    to_float(v).map_err(Fail::into_error)
}

fn float_value(x: f64) -> Value {
    if x.is_nan() {
        json!({ "$num": "NaN" })
    } else if x.is_infinite() {
        json!({ "$num": if x > 0.0 { "Infinity" } else { "-Infinity" } })
    } else {
        json!(x)
    }
}

/// `round(x, 1)`, written as Python writes it.
fn tenth(x: f64) -> String {
    repr(&float_value(format!("{x:.1}").parse().unwrap_or(x)))
}

/// `any(test(x) for x in xs)`: no item is read past the first that holds.
fn any(xs: &[Value], test: impl Fn(&Value) -> Result<bool, String>) -> Result<bool, String> {
    for x in xs {
        if test(x)? {
            return Ok(true);
        }
    }
    Ok(false)
}

/// `hash(v)`, raising for what has none.
fn hashable(v: &Value) -> Result<(), String> {
    match type_name(v) {
        t @ ("list" | "dict" | "set") => Err(format!("TypeError: unhashable type: '{t}'")),
        "tuple" => items(v).into_iter().flatten().try_for_each(hashable),
        _ => Ok(()),
    }
}

/// `a == b`.
fn equal(a: &Value, b: &Value) -> bool {
    if is_number(a) && is_number(b) {
        return match (a.as_i64(), b.as_i64(), a.get("$int"), b.get("$int")) {
            (Some(x), Some(y), ..) => x == y,
            (_, _, Some(x), Some(y)) => x == y,
            _ => to_float(a)
                .ok()
                .is_some_and(|x| to_float(b).ok() == Some(x)),
        };
    }
    if let (Some(x), Some(y)) = (text(a), text(b)) {
        return x == y;
    }
    if type_name(a) != type_name(b) {
        return false;
    }
    if let (Some(x), Some(y)) = (dict(a), dict(b)) {
        let held = |k: &Value, v: &Value| y.iter().any(|(q, w)| equal(k, q) && equal(v, w));
        return x.len() == y.len() && x.iter().all(|(k, v)| held(k, v));
    }
    match (items(a), items(b)) {
        (Some(x), Some(y)) if type_name(a) == "set" => {
            x.len() == y.len() && x.iter().all(|p| y.iter().any(|q| equal(p, q)))
        }
        (Some(x), Some(y)) => x.len() == y.len() && x.iter().zip(y).all(|(p, q)| equal(p, q)),
        _ => a == b,
    }
}

/// `k in v`.
fn contains(v: &Value, k: &Value) -> Result<bool, String> {
    if let Some(whole) = text(v) {
        let part = text(k).ok_or_else(|| {
            format!(
                "TypeError: 'in <string>' requires string as left operand, not {}",
                type_name(k)
            )
        })?;
        return Ok(part.is_empty() || whole.windows(part.len()).any(|w| w == part));
    }
    // a set looks an unhashable set up as a frozenset
    if is_dict(v) || type_name(v) == "set" && type_name(k) != "set" {
        hashable(k)?;
    }
    let held = iterate(v).map_err(|_| {
        format!(
            "TypeError: argument of type '{}' is not iterable",
            type_name(v)
        )
    })?;
    Ok(held.iter().any(|x| equal(x, k)))
}

// ------------------------------------------------------------------------------------------------
// the vocabularies

fn roles_of(purpose: &str) -> BTreeSet<&'static str> {
    // a purpose nobody declared admits every purpose's roles
    let known = rules::purpose_row(purpose).is_some();
    PURPOSES
        .iter()
        .filter(|p| !known || p.0 == purpose)
        .flat_map(|p| p.4.iter().copied())
        .collect()
}

fn is_input_kind(kind: &str) -> bool {
    display_names_rs::port::INPUT_KINDS
        .iter()
        .any(|(k, _)| *k == kind)
}

fn is_engine(name: &str) -> Result<bool, String> {
    Ok(registry_rs::port::engine_names()?.iter().any(|n| n == name))
}

/// A `Rejection`'s text field ("" for None).
fn said<'a>(r: &'a Value, key: &str) -> &'a str {
    r[key].as_str().unwrap_or("")
}

fn joined<'a>(rs: impl IntoIterator<Item = &'a Value>) -> String {
    let messages: Vec<&str> = rs.into_iter().map(|r| said(r, "message")).collect();
    messages.join(" ")
}

// ------------------------------------------------------------------------------------------------
// the admission preview

/// `_normalise_patches`: each dict's (name, role).
fn normalise_patches(patches: &Value) -> Result<Vec<(String, String)>, String> {
    let mut out = Vec::new();
    for p in each(patches)?.iter().filter(|p| is_dict(p)) {
        let name = strip_field(p, "name")?;
        let role = field(p, "role")?;
        let role = if truthy(&role) {
            role
        } else {
            field(p, "type")?
        };
        out.push((name, stripped(&role)?));
    }
    Ok(out)
}

fn impossible_message(hard: &[&Value], closing: &str) -> String {
    let findings: Vec<&str> = hard
        .iter()
        .map(|r| strip(said(r, "message")))
        .filter(|m| !m.is_empty())
        .collect();
    let body = if let [only] = findings[..] {
        only.to_owned()
    } else {
        let lines: Vec<String> = findings.iter().map(|f| format!("- {f}")).collect();
        lines.join("\n")
    };
    let close = if closing.is_empty() {
        revise_question()
    } else {
        closing.to_owned()
    };
    format!("{body}\n\n{PRESERVED_LINE}\n\n{close}")
}

/// Port of `preview_admission`, with `_admission`.
#[expect(
    clippy::too_many_arguments,
    reason = "the original's parameters, which its callers name"
)]
pub fn preview_admission(
    engine: Option<String>,
    purpose: Option<String>,
    input_kind: Option<String>,
    dimensionality: Option<String>,
    patches: Option<Value>,
    engine_params: Option<Value>,
    geometry_facts: Option<Value>,
    geometry_form: Option<String>,
    source_patches: Option<Value>,
) -> Result<Value, String> {
    let given = |v: Option<String>| strip(&v.unwrap_or_default()).to_owned();
    let (eng, pur) = (lower(&given(engine)), given(purpose));
    let (ik, dim) = (given(input_kind), given(dimensionality));
    let none_if_empty = |s: &str| (!s.is_empty()).then(|| s.to_owned());
    let dim = none_if_empty(&dim);
    let pairs = normalise_patches(&patches.unwrap_or_default())?;
    let params = engine_params.filter(is_dict).unwrap_or_else(|| json!({}));
    let shown: Vec<Value> = pairs
        .iter()
        .map(|(name, role)| json!({"name": name, "role": role}))
        .collect();
    let declared = json!({"engine": eng, "purpose": pur, "input_kind": ik, "dimensionality": dim,
        "patches": shown, "engine_params": params});

    let named = [("engine", &eng), ("purpose", &pur), ("input_kind", &ik)];
    let missing: Vec<&str> = named
        .iter()
        .filter(|(_, v)| v.is_empty())
        .map(|(n, _)| *n)
        .collect();
    if !missing.is_empty() {
        let say = pieces!(
            format!("To check this I still need: {}. ", missing.join(", ")),
            "Which is it? I will not guess a value.",
        );
        return Ok(
            json!({"verdict": "incomplete", "selected_engine": none_if_empty(&eng),
            "missing_fields": missing, "preserved_declared_values": declared,
            "safe_user_message": humanize(say)?}),
        );
    }
    let known = [
        ("engine", is_engine(&eng)?),
        ("purpose", rules::purpose_row(&pur).is_some()),
        ("input_kind", is_input_kind(&ik)),
        (
            "dimensionality",
            dim.as_deref().is_none_or(|d| DIMENSIONALITIES.contains(&d)),
        ),
    ];
    let bad: Vec<&str> = known.iter().filter(|k| !k.1).map(|k| k.0).collect();
    if !bad.is_empty() {
        let say = format!("That is not a recognised value for: {}.", bad.join(", "));
        return Ok(json!({"verdict": "malformed", "selected_engine": eng,
            "conflicting_field_names": bad, "preserved_declared_values": declared,
            "safe_user_message": humanize(say)?}));
    }

    let mut source = Vec::new();
    for n in each(&source_patches.unwrap_or_default())? {
        let name = as_text(&n)?.unwrap_or_else(|| to_str(&n));
        if !strip(&name).is_empty() {
            source.push(name);
        }
    }
    let form = geometry_form.unwrap_or_default();
    let rejections = rules::admit_data(
        eng.clone(),
        pur.clone(),
        Some(ik),
        dim,
        Some(json!(pairs)),
        Some(params),
        geometry_facts.filter(|v| !v.is_null()),
        none_if_empty(&form),
        Some(source),
    )?;
    let hard: Vec<&Value> = rejections
        .iter()
        .filter(|r| HARD.iter().any(|(code, _)| *code == said(r, "code")))
        .collect();
    if let Some(first) = hard.first() {
        let code = said(first, "code");
        let conflict = HARD.iter().find(|h| h.0 == code).map_or("engine", |h| h.1);
        let mut hints: Vec<String> = hard
            .iter()
            .map(|r| said(r, "fix_hint").to_owned())
            .filter(|h| !h.is_empty())
            .collect();
        let mut closing = String::new();
        if hard
            .iter()
            .any(|r| said(r, "code") == "geometry_form_unsupported")
        {
            use capability_rs::port::{engines_for, flow_of, way_on, who_can};
            let flow = flow_of(json!(pur))?;
            if engines_for(flow.clone(), Some(form.clone()), None)?.is_empty() {
                let who = who_can(flow.clone(), form.clone(), None, None, None, None, false)?;
                let way = way_on(flow, form, None, None, None, None)?;
                closing = format!("{} {way}", to_str(&who));
                hints = vec![closing.clone()];
            }
        }
        let codes: BTreeSet<&str> = hard.iter().map(|r| said(r, "code")).collect();
        let hints: Vec<String> = hints.into_iter().map(humanize).collect::<Result<_, _>>()?;
        let why = joined(hard.iter().copied());
        return Ok(json!({"verdict": "impossible", "blocking_rule_code": code,
            "blocking_rule_codes": codes, "selected_engine": eng,
            "conflicting_field_names": [conflict, "engine"],
            "preserved_declared_values": declared,
            "capability_reason": humanize(strip(&why).to_owned())?,
            "what_would_pass": hints,
            "safe_user_message": humanize(impossible_message(&hard, &closing))?}));
    }
    let gather: Vec<&Value> = rejections
        .iter()
        .filter(|r| said(r, "code") == "engine_param_invalid" || said(r, "field") == "patches")
        .collect();
    if !gather.is_empty() {
        let missing: BTreeSet<&str> = gather
            .iter()
            .map(|r| match said(r, "field") {
                "" => "patches",
                f => f,
            })
            .collect();
        return Ok(json!({"verdict": "incomplete", "selected_engine": eng,
            "missing_fields": missing, "preserved_declared_values": declared,
            "safe_user_message": humanize(joined(gather))?}));
    }
    let say = format!("{eng} can produce the {pur} mesh from the declared setup.");
    Ok(json!({"verdict": "supported", "selected_engine": eng,
        "preserved_declared_values": declared, "safe_user_message": humanize(say)?}))
}

/// Port of `check_engine_compatibility`: the preview, flattened to the brief's one row.
pub fn check_engine_compatibility(
    engine: String,
    purpose: String,
    input_kind: String,
) -> Result<Value, String> {
    let r = preview_admission(
        Some(engine),
        Some(purpose),
        Some(input_kind),
        None,
        None,
        None,
        None,
        None,
        None,
    )?;
    let only_params = r["missing_fields"]
        .as_array()
        .is_some_and(|m| m.contains(&json!("engine_params")));
    let result = match said(&r, "verdict") {
        "incomplete" if only_params => "supported",
        "incomplete" => "insufficient_information",
        verdict => verdict,
    };
    Ok(json!({"result": result, "engine": r["selected_engine"],
        "explanation": r["safe_user_message"]}))
}

// ------------------------------------------------------------------------------------------------
// semantic loss

/// `{q["name"]: q["role"] for q in _normalise_patches(...) if q["name"]}`.
fn by_name(d: &Value) -> Result<Vec<(String, String)>, String> {
    let mut out: Vec<(String, String)> = Vec::new();
    for (name, role) in normalise_patches(&field(d, "patches")?)? {
        match out.iter_mut().find(|(n, _)| *n == name) {
            _ if name.is_empty() => {}
            Some(slot) => slot.1 = role,
            None => out.push((name, role)),
        }
    }
    Ok(out)
}

/// Port of `detect_semantic_loss`.
pub fn detect_semantic_loss(declared: Value, proposed: Value) -> Result<Vec<String>, String> {
    let mut losses = Vec::new();
    for f in ["engine", "purpose", "input_kind", "dimensionality"] {
        let (d, p) = (field(&declared, f)?, field(&proposed, f)?);
        let plain = |v: &Value| lower(strip(&to_str(v)));
        if truthy(&d) && truthy(&p) && plain(&d) != plain(&p) {
            losses.push(format!("{f} changed from {} to {}", repr(&d), repr(&p)));
        }
    }
    let (d_patches, p_patches) = (by_name(&declared)?, by_name(&proposed)?);
    if p_patches.len() < d_patches.len() {
        let names: BTreeSet<&str> = d_patches.iter().map(|(n, _)| n.as_str()).collect();
        let names: Vec<&str> = names.into_iter().collect();
        losses.push(pieces!(
            format!(
                "patch count dropped from {} to {} ",
                d_patches.len(),
                p_patches.len()
            ),
            format!("(declared: {})", names.join(", ")),
        ));
    }
    for (name, role) in &d_patches {
        match p_patches.iter().find(|(n, _)| n == name) {
            None => losses.push(format!(
                "declared patch {} was dropped or merged away",
                quoted(name)
            )),
            Some((_, now)) if !now.is_empty() && !role.is_empty() && now != role => {
                losses.push(format!(
                    "patch {} role changed from {} to {}",
                    quoted(name),
                    quoted(role),
                    quoted(now)
                ));
            }
            Some(_) => {}
        }
    }
    let now = field(&proposed, "engine_params")?;
    let now = if truthy(&now) { now } else { json!({}) };
    for k in each(&field(&declared, "engine_params")?)? {
        if !contains(&now, &k)? {
            losses.push(format!(
                "declared engine parameter {} was removed",
                repr(&k)
            ));
        }
    }
    Ok(losses)
}

// ------------------------------------------------------------------------------------------------
// the submission

/// One patch the caller sent as an object, at its position.
struct Patch<'a> {
    at: usize,
    name: String,
    kind: String,
    sent: &'a Value,
}

fn patch_name_errors(patches: &[Patch]) -> Result<Vec<String>, String> {
    let mut errors = Vec::new();
    let mut seen: Vec<(String, &str)> = Vec::new();
    for p in patches {
        let (i, nm) = (p.at, p.name.as_str());
        let shown = quoted(nm);
        if !nm.is_empty() && !names::is_mesh_safe(json!(nm))? {
            let safe = names::mesh_safe(json!(nm), "patch".into())?;
            errors.push(pieces!(
                format!(
                    "patches[{i}].name {shown} cannot be built verbatim into a mesh - names must "
                ),
                "start with a letter and contain only letters, digits and underscores; use ",
                format!("{} and tell the user the new spelling", quoted(&safe)),
            ));
        } else if !nm.is_empty() && names::is_reserved(json!(nm))? {
            let free = names::unreserved(nm.to_owned())?;
            errors.push(pieces!(
                format!(
                    "patches[{i}].name {shown} is reserved by the meshing engines - they write a "
                ),
                format!(
                    "boundary of their own under it; use {} and tell the user the ",
                    quoted(&free)
                ),
                "new spelling",
            ));
        }
        if !nm.is_empty() {
            let folded = casefold(nm);
            match seen.iter().find(|(f, _)| *f == folded) {
                Some((_, first)) if *first != nm => errors.push(pieces!(
                    format!(
                        "patches[{i}].name {shown} differs from {} only in capitals - ",
                        quoted(first)
                    ),
                    "a mesher reads them as one boundary; give one of them another name",
                )),
                Some(_) => {}
                None => seen.push((folded, nm)),
            }
        }
        let word = |key: &str| -> Result<String, String> {
            let said = as_text(&field(p.sent, key)?)?.unwrap_or_default();
            Ok(strip(&said).to_owned())
        };
        let (role, kind) = (word("role")?, word("type")?);
        if !role.is_empty() && !kind.is_empty() && role != kind {
            errors.push(pieces!(
                format!(
                    "patches[{i}] {shown} states type {} and role {} - ",
                    quoted(&kind),
                    quoted(&role)
                ),
                "a boundary has one kind; send only `type`, with the one the user meant",
            ));
        }
    }
    Ok(errors)
}

/// `x ** 2`: past the largest float Python raises, which the caller catches.
fn square(x: f64) -> Option<f64> {
    let y = domain_extent_gate_rs::port::pow(x, 2.0);
    (y.is_finite() || !x.is_finite()).then_some(y)
}

/// `_declared_area_mm2`: None also where the original catches an error.
fn declared_area(p: &Value) -> Result<Option<f64>, String> {
    let (mut d, inner) = (field(p, "diameter_mm")?, field(p, "inner_diameter_mm")?);
    let outer = field(p, "outer_diameter_mm")?;
    let di = number(&inner);
    match (number(&outer), number(&d), di) {
        (Some(o), across, _) if o > 0.0 && across.is_none_or(|x| o > x) => d = outer,
        // a "diameter" below the centre body is the radial gap
        (_, Some(gap), Some(i)) if 0.0 < gap && gap < i => {
            d = float_value(float(&inner)? + 2.0 * float(&d)?);
        }
        _ => {}
    }
    let real = |v: &Value| to_float(v).ok();
    if number(&d).is_some() {
        let area = || {
            let across = real(&d);
            if di.is_some() {
                let i = real(&inner)?;
                if 0.0 < i && i < across? {
                    // an annular opening: the ring between the bore and its centre body
                    return Some(PI * (square(across? / 2.0)? - square(i / 2.0)?));
                }
            }
            Some(PI * square(across? / 2.0)?)
        };
        return Ok(area());
    }
    let area = field(p, "area_mm2")?;
    if number(&area).is_some() {
        return Ok(real(&area));
    }
    let (w, h) = (field(p, "width_mm")?, field(p, "height_mm")?);
    if number(&w).is_some() && number(&h).is_some() {
        return Ok(real(&w).zip(real(&h)).map(|(w, h)| w * h));
    }
    Ok(None)
}

/// A port with a stated size.
struct Sized<'a> {
    name: String,
    role: &'a str,
    area: f64,
    located: bool,
}

/// Whether two ports each name the other as interchangeable.
fn mutual(patches: &[Patch], a: &str, b: &str) -> Result<bool, String> {
    let names = |of: &str, other: &str| -> Result<bool, String> {
        let port = patches.iter().rev().find(|p| is_port(p) && p.name == of);
        let twins = port.map_or(Ok(Value::Null), |p| field(p.sent, "interchangeable_with"))?;
        Ok(each(&twins)?.iter().any(|x| strip(&to_str(x)) == other))
    };
    Ok(names(a, b)? && names(b, a)?)
}

fn is_port(p: &Patch) -> bool {
    ["inlet", "outlet"].contains(&p.kind.as_str())
}

fn internal_port_errors(patches: &[Patch]) -> Result<Vec<String>, String> {
    let mut errors = Vec::new();
    let mut sized: Vec<Sized> = Vec::new();
    for (i, p) in patches.iter().enumerate().filter(|(_, p)| is_port(p)) {
        let name = if p.name.is_empty() {
            format!("patches[{i}]")
        } else {
            p.name.clone()
        };
        let nm = quoted(&name);
        let sizes = ["diameter_mm", "area_mm2", "width_mm", "height_mm"].map(|k| field(p.sent, k));
        let sizes = sizes.into_iter().collect::<Result<Vec<_>, _>>()?;
        let given: Vec<bool> = sizes.iter().map(is_number).collect();
        let forms = [given[0], given[1], given[2] || given[3]];
        if forms.iter().filter(|f| **f).count() > 1 {
            errors.push(pieces!(
                format!("port {nm} states more than one size form - keep exactly one of "),
                "diameter_mm, area_mm2, or width_mm+height_mm",
            ));
            continue;
        }
        let near = field(p.sent, "near_mm")?;
        let mut located = !near.is_null();
        if located {
            let at = items(&near).filter(|a| type_name(&near) != "set" && a.len() == 3);
            let unusable = |c: &Value| Ok(number(c).is_none() || !float(c)?.is_finite());
            if at.map_or(Ok(true), |a| any(a, unusable))? {
                errors.push(format!(
                    "port {nm}: near_mm must be [x, y, z] in millimetres"
                ));
                located = false;
            }
        }
        for other in each(&field(p.sent, "interchangeable_with")?)? {
            let twin = to_str(&other);
            if !patches.iter().any(|q| q.name == strip(&twin)) {
                errors.push(pieces!(
                    format!(
                        "port {nm} claims interchangeability with {}, which is not a ",
                        repr(&other)
                    ),
                    "declared patch",
                ));
            }
        }
        if any(&sizes, |x| Ok(number(x).is_some() && float(x)? <= 0.0))? {
            errors.push(format!("port {nm}: the stated size must be positive"));
            continue;
        }
        match declared_area(p.sent)? {
            Some(area) => sized.push(Sized {
                name,
                role: &p.kind,
                area,
                located,
            }),
            None if !located => errors.push(pieces!(
                format!("port {nm} has no stated size and no location - ask the user for its "),
                "approximate diameter (or area, or width x height), or roughly where it is ",
                "on the part, so the mesh can bind the name to the right opening",
            )),
            None => {}
        }
    }
    for (x, a) in sized.iter().enumerate() {
        for b in &sized[x + 1..] {
            // Python's min and max: the first, unless the second is past it (a NaN never is)
            let lo = if b.area < a.area { b.area } else { a.area };
            let hi = if b.area > a.area { b.area } else { a.area };
            if lo <= 0.0
                || hi / lo >= MIN_DECLARED_AREA_SEPARATION
                || a.role == b.role && mutual(patches, &a.name, &b.name)?
                || a.located && b.located
            {
                continue;
            }
            let (an, bn) = (quoted(&a.name), quoted(&b.name));
            if a.role == b.role {
                errors.push(pieces!(
                    format!("ports {an} and {bn} state the same size with no way to tell them "),
                    "apart - ask the user whether they are interchangeable (carry no distinct ",
                    "streams), or for each one's rough location (near_mm)",
                ));
            } else {
                let across =
                    |area: f64| tenth(2.0 * domain_extent_gate_rs::port::pow(area / PI, 0.5));
                let (da, db) = (across(a.area), across(b.area));
                errors.push(pieces!(
                    format!("ports {an} (~{da} mm) and {bn} (~{db} mm) are too close in size to "),
                    "match reliably against the measured openings - ask the user for each ",
                    "one's rough location (near_mm)",
                ));
            }
        }
    }
    Ok(errors)
}

fn is_positive(v: &Value) -> bool {
    number(v).is_some_and(|x| x > 0.0)
}

/// `str(v).strip().lower()`, when it is one of the six flow axes.
fn flow_axis_of(v: &Value) -> Option<String> {
    let axis = lower(strip(&to_str(v)));
    FLOW_AXES.contains(&axis.as_str()).then_some(axis)
}

fn domain_errors(args: &Value) -> Result<Vec<String>, String> {
    let mut errors: Vec<String> = Vec::new();
    let extents = field(args, "requested_extents")?;
    let ruler = field(args, "reference_length_m")?;
    let strict = field(args, "requirements_strict")?;
    if !strict.is_null() && !strict.is_boolean() {
        errors.push("requirements_strict must be true or false".into());
    }
    if !ruler.is_null() && !is_positive(&ruler) {
        errors.push("reference_length_m must be a positive number of metres".into());
    }
    if extents.is_null() {
        return Ok(errors);
    }
    let Some(stated) = dict(&extents) else {
        errors.push("requested_extents must be an object of direction -> multiple".into());
        return Ok(errors);
    };
    for (k, multiple) in stated {
        match as_text(&k)?.filter(|k| EXTENT_DIRECTIONS.contains(&k.as_str())) {
            None => errors.push(pieces!(
                format!(
                    "requested_extents key {} is not a direction - use ",
                    repr(&k)
                ),
                EXTENT_DIRECTIONS.join(", "),
            )),
            Some(k) if !multiple.is_null() && !is_positive(multiple) => errors.push(pieces!(
                format!("requested_extents.{k} must be a positive number "),
                "(the user's stated multiple); omit directions they never stated",
            )),
            Some(_) => {}
        }
    }
    if ruler.is_null() {
        errors.push(pieces!(
            "requested_extents needs reference_length_m - extents are multiples of a ",
            "length, and without the ruler they cannot be measured; ask the user what ",
            "one 'body length' is in their units",
        ));
    }
    let axis = field(args, "flow_axis")?;
    if axis.is_null() {
        errors.push(pieces!(
            "requested_extents needs flow_axis - upstream and downstream are directions ",
            "along the flow, and without it the wake room can be built on the wrong side ",
            "of the part; ask the user which axis the flow travels along (+x/-x/+y/-y/",
            "+z/-z)",
        ));
    } else if flow_axis_of(&axis).is_none() {
        errors.push(format!(
            "flow_axis {} is not a direction - use one of +x, -x, +y, -y, +z, -z",
            repr(&axis)
        ));
    }
    Ok(errors)
}

fn ground_errors(
    patches: &[Patch],
    flow_axis: &Value,
    up_axis: Option<String>,
) -> Result<Vec<String>, String> {
    let mut errors = Vec::new();
    let is_ground = |p: &Patch| casefold(&p.name) == GROUND_PATCH;
    let list = |ns: &[&str]| ns.iter().map(|n| quoted(n)).collect::<Vec<_>>().join(", ");
    let grounds: Vec<&str> = patches
        .iter()
        .filter(|p| is_ground(p))
        .map(|p| p.name.as_str())
        .collect();
    if grounds.len() > 1 {
        errors.push(pieces!(
            format!(
                "patches declare the ground {} times ({}) - ",
                grounds.len(),
                list(&grounds)
            ),
            "the box has one floor, so declare it once, as 'ground' with type 'wall'",
        ));
    }
    let mut aliases: Vec<&str> = Vec::new();
    for p in patches {
        if p.kind == "wall" && !is_ground(p) && names::is_ground_word(json!(p.name))? {
            aliases.push(&p.name);
        }
    }
    if let Some(first) = aliases.first() {
        if grounds.is_empty() && aliases.len() == 1 {
            errors.push(pieces!(
                format!(
                    "patch {} reads as the ground under the part, which the domain builds ",
                    quoted(first)
                ),
                "as the box's floor - name it 'ground' (type 'wall') and tell the user, or give it ",
                "another name if it really is a surface of the part",
            ));
        } else {
            let named: Vec<&str> = grounds.iter().take(1).chain(&aliases).copied().collect();
            errors.push(pieces!(
                format!(
                    "patches {} all describe the ground under the part - the box has one floor, so ",
                    list(&named)
                ),
                "declare it once, as 'ground' with type 'wall'",
            ));
        }
    }
    for (i, p) in patches.iter().enumerate() {
        if is_ground(p) && p.kind != "wall" {
            errors.push(pieces!(
                format!(
                    "patches[{i}] {} is the floor of the far-field box, which the domain builds ",
                    quoted(&p.name)
                ),
                "as a wall under the part - declare it with type 'wall', or give this patch ",
                "another name",
            ));
        }
    }
    let floor = ground_plane_rs::port::floor_of(json!(up_axis))?;
    let up = ground_plane_rs::port::up_word(floor)?;
    let mut entries = Vec::new();
    for p in patches {
        let (kind, role) = (field(p.sent, "type")?, field(p.sent, "role")?);
        entries.push(json!({"name": p.name, "type": kind, "role": role}));
    }
    let ground = ground_plane_rs::port::ground_patch_name(json!(entries))?;
    let flow = Some(flow_axis)
        .filter(|v| truthy(v))
        .and_then(flow_axis_of)
        .filter(|f| f[1..] == up[1..]);
    if let (Some(_), Some(flow)) = (ground, flow) {
        let along: Vec<String> = ["x", "y", "z"]
            .iter()
            .filter(|a| **a != &up[1..])
            .flat_map(|a| ["+", "-"].map(|s| format!("{s}{a}")))
            .collect();
        errors.push(pieces!(
            format!("the flow along {flow} runs into the ground: up in this file is {up}, as "),
            "confirmed on the picture, and the ground lies under the part across that axis. Ask ",
            "the user ONE plain question: which way along the ground does the flow go ",
            format!(
                "({})? If up is wrong instead, they set which way is up with the Up control ",
                along.join(", ")
            ),
            "beside the part. Or drop 'ground' if the part is free in the flow",
        ));
    }
    Ok(errors)
}

/// `_admission_message`: the engine's rejection, with what the whole roster could do instead.
fn admission_message(r: &Value, purpose: &str, dim: &str) -> Result<String, String> {
    let mut msg = said(r, "message").to_owned();
    let engines = registry_rs::port::engine_names()?;
    if said(r, "code") == "purpose_incompatible" {
        let row =
            rules::purpose_row(purpose).ok_or_else(|| format!("KeyError: {}", quoted(purpose)))?;
        let mut served = false;
        for n in &engines {
            served = served || rules::compatible(rules::spec(n)?, row, None, "")?;
        }
        msg.push_str(&if served {
            pieces!(
                " To proceed, change the engine, the purpose, or the input geometry - or ask me to ",
                "recommend an engine for this and I will.",
            )
        } else {
            format!(
                " No implemented engine can mesh {} yet.",
                to_display("purpose".into(), json!(purpose))?
            )
        });
    } else if said(r, "code") == "dimensionality_unsupported" {
        let mut supported = false;
        for n in &engines {
            let contract = &rules::spec(n)?.contract;
            supported = supported || contract.as_ref().is_some_and(|c| c.0.contains(&dim));
        }
        msg.push_str(&if supported {
            pieces!(
                " To proceed, change the engine or the dimensionality - or ask me to recommend one ",
                "that meshes this and I will.",
            )
        } else {
            format!(" No implemented engine meshes {dim} yet.")
        });
    }
    Ok(msg)
}

/// Port of `validate_submission`.
pub fn validate_submission(args: Value, up_axis: Option<String>) -> Result<Vec<String>, String> {
    let mut errors: Vec<String> = Vec::new();
    let fidelity = strip_field(&args, "mesh_fidelity")?;
    if !fidelity.is_empty() && !FIDELITIES.contains(&lower(&fidelity).as_str()) {
        errors.push(pieces!(
            format!(
                "mesh_fidelity {} is not one of {} ",
                quoted(&fidelity),
                repr(&json!(FIDELITIES))
            ),
            "(it is optional - omit it when the user expressed no preference)",
        ));
    }
    if strip_field(&args, "domain")?.is_empty() {
        errors.push(
            "domain must be a non-empty 2-5 word label for the geometry and simulation type".into(),
        );
    }
    let request = strip_field(&args, "request_txt")?;
    let brief = strip_field(&args, "review_brief_txt")?;
    if request.is_empty() {
        errors.push("request_txt must be a non-empty summary of all simulation requirements (4-10 sentences)".into());
    } else if request.chars().count() < 80 {
        errors.push("request_txt is too short - provide a complete summary (4-10 sentences) covering geometry, simulation type, all confirmed parameters, and mesh requirements".into());
    }
    if brief.is_empty() {
        errors.push("review_brief_txt must be non-empty acceptance criteria for the reviewer (5-10 sentences)".into());
    } else if brief.chars().count() < 60 {
        errors.push("review_brief_txt is too short - include domain sizing, patch structure, cell quality targets, and surface integrity requirements (5-10 sentences)".into());
    }

    let purpose = strip_field(&args, "purpose")?;
    let row = rules::purpose_row(&purpose);
    let roles = roles_of(&purpose);
    // `requires_mesh_kind == "fluid-volume"`: the one kind, written as a str
    let is_flow = row.is_some_and(|p| p.2 && p.1 == ["fluid-volume"]);
    let sent = field(&args, "patches")?;
    let rows = if is_list(&sent) {
        each(&sent)?
    } else {
        Vec::new()
    };
    let mut patches: Vec<Patch> = Vec::new();
    if !is_list(&sent) || is_flow && rows.is_empty() {
        errors.push(pieces!(
            "patches must be a list of {name, type} entries - for a flow mesh, at minimum one ",
            "wall patch and an inflow/outflow definition; use the names the user actually said",
        ));
    }
    for (at, p) in rows.iter().enumerate() {
        if !is_dict(p) {
            errors.push(format!(
                "patches[{at}] must be an object with name and type fields"
            ));
            continue;
        }
        let (name, kind) = (strip_field(p, "name")?, strip_field(p, "type")?);
        if name.is_empty() {
            errors.push(format!("patches[{at}].name must be non-empty"));
        } else if patches.iter().any(|q| q.name == name) {
            errors.push(format!(
                "patches[{at}].name {} duplicates an earlier patch - names must be unique",
                quoted(&name)
            ));
        }
        if !roles.contains(kind.as_str()) {
            let hint = names::role_hint(json!(kind), Some(json!(roles)))?;
            errors.push(pieces!(
                format!(
                    "patches[{at}].type {} is invalid - must be one of ",
                    quoted(&kind)
                ),
                repr(&json!(roles)),
                if hint.is_empty() {
                    hint
                } else {
                    format!("; {hint}")
                },
            ));
        }
        patches.push(Patch {
            at,
            name,
            kind,
            sent: p,
        });
    }
    errors.extend(patch_name_errors(&patches)?);
    if purpose == "internal_cfd" {
        errors.extend(internal_port_errors(&patches)?);
    }
    if purpose == "external_cfd" {
        errors.extend(ground_errors(
            &patches,
            &field(&args, "flow_axis")?,
            up_axis,
        )?);
    }
    errors.extend(domain_errors(&args)?);
    if purpose == "external_cfd" && !truthy(&field(&args, "requested_extents")?) {
        let stated = requested_in_words(&to_str(&field(&args, "request_txt")?));
        let prose: Vec<String> = stated
            .iter()
            .map(|(k, v)| format!("{k} {}", measured_setup_rs::port::g(*v, 6)))
            .collect();
        if !prose.is_empty() {
            errors.push(pieces!(
                "the request text states far-field extents (",
                prose.join(", "),
                ") but requested_extents was not filled in - capture them as ",
                "requested_extents plus reference_length_m (the metre length they multiply); ",
                "ask the user for the reference length if they never gave a number",
            ));
        }
    }

    let dim = field(&args, "dimensionality")?;
    if type_name(&dim) != "set" {
        hashable(&dim)?;
    }
    let dim = text(&dim).map(|_| to_str(&dim));
    let dim = dim.filter(|d| DIMENSIONALITIES.contains(&d.as_str()));
    if dim.is_none() {
        errors.push(format!(
            "dimensionality must be one of: {}",
            DIMENSIONALITIES.join(", ")
        ));
    }
    let engine = lower(&strip_field(&args, "mesh_engine")?);
    let engine_known = is_engine(&engine)?;
    if !engine_known {
        errors.push(pieces!(
            "mesh_engine must be a concrete, user-confirmed engine ",
            format!(
                "({}) - ask which toolchain the ",
                registry_rs::port::engine_names()?.join(", ")
            ),
            "user works in, or propose one and get their explicit OK",
        ));
    }
    let source = lower(&strip_field(&args, "engine_source")?);
    if !["user_direct", "suggested_confirmed"].contains(&source.as_str()) {
        errors.push("engine_source must be 'user_direct' or 'suggested_confirmed'".into());
    }
    if row.is_none() {
        errors.push(format!(
            "purpose must be one of: {}",
            choices_text("purpose".into())?
        ));
    }
    let input_kind = strip_field(&args, "input_kind")?;
    if !is_input_kind(&input_kind) {
        errors.push(format!(
            "input_kind must be one of: {}",
            choices_text("input_kind".into())?
        ));
    }
    let params = Some(field(&args, "engine_params")?).filter(is_dict);
    if params.is_none() {
        errors.push(pieces!(
            "engine_params must be an object with the chosen ",
            "engine's declared parameters",
        ));
    }
    if let Some(dim) = dim.filter(|_| engine_known && row.is_some() && is_input_kind(&input_kind)) {
        let pairs: Vec<(&str, &str)> = patches
            .iter()
            .map(|p| (p.name.as_str(), p.kind.as_str()))
            .collect();
        let rejections = rules::admit_data(
            engine,
            purpose.clone(),
            Some(input_kind),
            Some(dim.clone()),
            Some(json!(pairs)),
            params,
            None,
            None,
            None,
        )?;
        for r in &rejections {
            errors.push(admission_message(r, &purpose, &dim)?);
        }
    }
    Ok(errors)
}

/// Port of `normalise_submission_data`: what exactly the user declared, field by field.
pub fn normalise_submission_data(args: Value) -> Result<Value, String> {
    let purpose = strip_field(&args, "purpose")?;
    let roles = roles_of(&purpose);
    let mut patches = Vec::new();
    for p in each(&field(&args, "patches")?)?
        .iter()
        .filter(|p| is_dict(p))
    {
        let (name, role) = (strip_field(p, "name")?, strip_field(p, "type")?);
        if !name.is_empty() && roles.contains(role.as_str()) {
            patches.push(json!({"name": name, "type": role}));
        }
    }
    let wanted = field(&args, "mesh_fidelity")?;
    let tier = if wanted.is_null() {
        String::new()
    } else {
        lower(strip(&to_str(&wanted)))
    };
    if !tier.is_empty() && !FIDELITIES.contains(&tier.as_str()) {
        return Err(pieces!(
            "meshpipeline.pipeline.enums.FidelityContractError: ",
            format!("mesh detail preference {} is not one of ", repr(&wanted)),
            repr(&json!(FIDELITIES)),
        ));
    }
    let requested = (!tier.is_empty()).then_some(tier.as_str());
    let engine = lower(&strip_field(&args, "mesh_engine")?);
    let engine = if is_engine(&engine)? {
        engine
    } else {
        String::new()
    };
    let params = Some(field(&args, "engine_params")?)
        .filter(is_dict)
        .unwrap_or_else(|| json!({}));
    let mut out = Map::new();
    for key in ["domain", "request_txt", "review_brief_txt"] {
        out.insert(key.into(), json!(strip_field(&args, key)?));
    }
    out.insert("intake_patches".into(), json!(patches));
    let dim = strip_field(&args, "dimensionality")?;
    out.insert("dimensionality".into(), json!(dim));
    out.insert("purpose".into(), json!(purpose));
    let input_kind = strip_field(&args, "input_kind")?;
    out.insert("input_kind".into(), json!(input_kind));
    out.insert("mesh_engine".into(), json!(engine));
    let source = lower(&strip_field(&args, "engine_source")?);
    out.insert("engine_source".into(), json!(source));
    out.insert("engine_params".into(), params);
    out.insert("requested_mesh_fidelity".into(), json!(requested));
    let effective = requested.unwrap_or(DEFAULT_FIDELITY);
    out.insert("effective_mesh_fidelity".into(), json!(effective));
    let source = if requested.is_some() {
        "user"
    } else {
        "default"
    };
    out.insert("mesh_fidelity_source".into(), json!(source));
    Ok(Value::Object(out))
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn sizes_round_and_compare_as_python_does() {
        assert_eq!(tenth(40.25), "40.2");
        assert_eq!(tenth(40.75), "40.8");
        assert_eq!(tenth(f64::INFINITY), "inf");
        assert_eq!(
            declared_area(&json!({"width_mm": 2, "height_mm": 3})),
            Ok(Some(6.0))
        );
        assert_eq!(declared_area(&json!({"diameter_mm": 1e200})), Ok(None));
        assert_eq!(declared_area(&json!({"diameter_mm": true})), Ok(None));
    }

    #[test]
    fn membership_follows_the_container() {
        assert_eq!(contains(&json!([1.0]), &json!(1)), Ok(true));
        assert_eq!(contains(&json!("abc"), &json!("bc")), Ok(true));
        assert_eq!(
            contains(&json!({}), &json!([])),
            Err("TypeError: unhashable type: 'list'".into())
        );
        assert_eq!(
            contains(&json!(5), &json!("a")),
            Err("TypeError: argument of type 'int' is not iterable".into())
        );
    }
}
