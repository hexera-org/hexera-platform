//! The Rust port of `src/meshpipeline/engines/admission_rules.py`: the rules `EngineSpec.admit` applies, through the plain-data
//! adapter `admit_data`. Each engine's facts are generated from its spec into `port/tables.rs`
//! (`rust/tools/gen_engine_specs.py admission-rules-rs`); the classes stay Python.

#![forbid(unsafe_code)]

pub mod tables;

use num_bigint::BigInt;
use num_traits::FromPrimitive;
use serde_json::{Map, Value, json};
use tables::{CATALOG, DEFAULT_ENGINE, PURPOSES, Purpose, Spec};
use turn_rs::port::py_str;
use unicode_general_category::{GeneralCategory as G, get_general_category};
use unit_clarification_rs::port::{self as uc, items_of, lower, marker};

/// `AdmissionEvidence`, as `admit` reads it.
struct Evidence {
    purpose: String,
    input_kind: Option<String>,
    dimensionality: Option<String>,
    patches: Vec<(Value, Value)>,
    engine_params: Value,
    surface: Option<Value>,
    form: Option<String>,
    source: Vec<String>,
}

/// A message built from the original's own literal pieces, joined.
macro_rules! pieces {
    ($($p:expr),+ $(,)?) => {
        [$(String::from($p)),+].concat()
    };
}

// ------------------------------------------------------------------------------------------------
// Python's values and text (CPython 3.12, Unicode 15.0), on the helpers unit-clarification-rs and turn-rs share

fn space(c: char) -> bool {
    c.is_whitespace() || ('\u{1C}'..='\u{1F}').contains(&c)
}

/// `str.upper()`: letters Unicode 15.0 gave no uppercase (and unassigned ones) kept.
fn upper(s: &str) -> String {
    let keep = |c: char| {
        get_general_category(c) == G::Unassigned
            || ['\u{264}', '\u{19B}', '\u{A7D3}', '\u{A7D5}'].contains(&c)
    };
    s.chars()
        .flat_map(|c| {
            if keep(c) {
                vec![c]
            } else {
                c.to_uppercase().collect()
            }
        })
        .collect()
}

/// `str(v or "")`.
fn text(v: &Value) -> Result<String, String> {
    vocabulary_rs::port::str_or_empty(v)
}

fn truthy(v: &Value) -> Result<bool, String> {
    Ok(vocabulary_rs::port::truthy(v))
}

fn repr(v: &Value) -> Result<String, String> {
    let list = text(&json!([v]))?;
    Ok(list[1..list.len() - 1].to_owned())
}

fn type_name(v: &Value) -> &'static str {
    uc::py_type(v)
}

/// `iter(v)`, with Python's TypeError for a value that cannot be iterated.
fn iterate(v: &Value) -> Result<Vec<Value>, String> {
    uc::iterate(v).ok_or_else(|| format!("TypeError: '{}' object is not iterable", type_name(v)))
}

/// `int(v)`: the value (unbounded), or Python's error with its class.
pub fn py_int(v: &Value) -> Result<BigInt, String> {
    let not_int = || {
        format!(
            "TypeError: int() argument must be a string, a bytes-like object or a real number, not '{}'",
            type_name(v)
        )
    };
    match (marker(v), v) {
        (None, Value::Bool(b)) => Ok(BigInt::from(u8::from(*b))),
        (None, Value::Number(n)) => match (n.as_i64(), n.as_u64()) {
            (Some(i), _) => Ok(i.into()),
            (_, Some(u)) => Ok(u.into()),
            _ => from_float(n.as_f64().unwrap_or(f64::NAN)),
        },
        (Some(("$num", Value::String(s))), _) => from_float(match s.as_str() {
            "Infinity" => f64::INFINITY,
            "-Infinity" => f64::NEG_INFINITY,
            "-0" => -0.0,
            _ => f64::NAN,
        }),
        (Some(("$int", Value::String(s))), _) => s.parse().map_err(|_| not_int()),
        (None, Value::String(s)) => {
            let t = s.trim();
            let (neg, body) = match t.strip_prefix(['+', '-']) {
                Some(rest) => (t.starts_with('-'), rest),
                None => (false, t),
            };
            let ok = !body.is_empty()
                && !body.starts_with('_')
                && !body.ends_with('_')
                && !body.contains("__");
            let digits: Option<String> = body
                .chars()
                .filter(|c| *c != '_')
                .map(|c| ground_plane_rs::port::digit(c).map(|d| char::from(b'0' + d)))
                .collect();
            match digits.filter(|_| ok) {
                Some(d) if d.len() > 4300 => Err(format!(
                    "ValueError: Exceeds the limit (4300 digits) for integer string conversion: value has {} digits; use \
                     sys.set_int_max_str_digits() to increase the limit",
                    d.len()
                )),
                Some(d) => {
                    let n: BigInt = d.parse().map_err(|_| not_int())?;
                    Ok(if neg { -n } else { n })
                }
                None => Err(format!(
                    "ValueError: invalid literal for int() with base 10: {}",
                    repr(v)?
                )),
            }
        }
        _ => Err(not_int()),
    }
}

fn from_float(f: f64) -> Result<BigInt, String> {
    if f.is_nan() {
        return Err("ValueError: cannot convert float NaN to integer".into());
    }
    BigInt::from_f64(f.trunc())
        .ok_or_else(|| "OverflowError: cannot convert float infinity to integer".into())
}

/// `float(v)`, or Python's error.
fn py_float(v: &Value) -> Result<f64, String> {
    match (measured_setup_rs::port::float(v), v) {
        (Some(f), _) => Ok(f),
        (None, Value::String(_)) => Err(format!(
            "ValueError: could not convert string to float: {}",
            repr(v)?
        )),
        (None, _) => Err(format!(
            "TypeError: float() argument must be a string or a real number, not '{}'",
            type_name(v)
        )),
    }
}

fn caught(e: &str) -> bool {
    e.starts_with("TypeError:") || e.starts_with("ValueError:")
}

/// `sep.join(items)`, with Python's TypeError for an item that is no str.
fn join(items: &[Value], sep: &str) -> Result<String, String> {
    let mut out = Vec::new();
    for (i, v) in items.iter().enumerate() {
        out.push(v.as_str().ok_or_else(|| {
            format!(
                "TypeError: sequence item {i}: expected str instance, {} found",
                type_name(v)
            )
        })?);
    }
    Ok(out.join(sep))
}

/// `sorted({...})` of the given strs.
fn sorted_unique<'a>(items: impl Iterator<Item = &'a str>) -> Vec<String> {
    items
        .map(str::to_owned)
        .collect::<std::collections::BTreeSet<_>>()
        .into_iter()
        .collect()
}

/// `d.get(key)` of a dict's items.
fn get(items: &[(Value, Value)], key: &str) -> Value {
    items
        .iter()
        .find(|(k, _)| k.as_str() == Some(key))
        .map_or(Value::Null, |(_, x)| x.clone())
}

/// `capability._join(items, last)`.
fn join_last(items: &[String], last: &str) -> String {
    match items.split_last() {
        Some((end, rest)) if !rest.is_empty() => format!("{} {last} {end}", rest.join(", ")),
        _ => items.concat(),
    }
}

fn strs(items: &[&str]) -> Vec<String> {
    items.iter().map(|s| (*s).to_owned()).collect()
}

// ------------------------------------------------------------------------------------------------
// the evidence's measured facts

/// `(evidence.surface_analysis or {})`, as the dict it must be when it is truthy.
fn facts(ev: &Evidence) -> Result<Option<Vec<(Value, Value)>>, String> {
    let v = ev.surface.clone().unwrap_or(Value::Null);
    Ok(if truthy(&v)? {
        items_of(&v)
    } else {
        Some(Vec::new())
    })
}

/// `facts.get(key)`.
fn fact(ev: &Evidence, key: &str) -> Result<Value, String> {
    uc::get_in(&ev.surface.clone().unwrap_or(Value::Null), key)
}

fn region_source(ev: &Evidence) -> Result<String, String> {
    text(&fact(ev, "region_source")?)
}

fn region_staged(sp: &Spec, ev: &Evidence) -> Result<bool, String> {
    let source = region_source(ev)?;
    Ok(source.is_empty() || sp.keeps_regions_from.contains(&source.as_str()))
}

/// `_region_count`: `int(facts["region_count"])`, or None when the facts hold none.
fn region_count(ev: &Evidence, sp: Option<&Spec>) -> Result<Option<BigInt>, String> {
    let v = ev.surface.clone().unwrap_or(Value::Null);
    let items = facts(ev)?;
    let held = match (&items, &v) {
        (Some(items), _) => items
            .iter()
            .any(|(k, _)| k.as_str() == Some("region_count")),
        (None, Value::String(s)) => s.contains("region_count"),
        (None, Value::Array(_)) => iterate(&v)?.iter().any(|x| x == "region_count"),
        (None, _) if marker(&v).is_some_and(|(k, _)| k == "$tuple") => {
            iterate(&v)?.iter().any(|x| x == "region_count")
        }
        (None, _) => {
            return Err(format!(
                "TypeError: argument of type '{}' is not iterable",
                type_name(&v)
            ));
        }
    };
    if !held {
        return Ok(None);
    }
    let staged = sp.map(|sp| region_staged(sp, ev)).transpose()?;
    let value = match items {
        Some(items) => items
            .into_iter()
            .find(|(k, _)| k.as_str() == Some("region_count"))
            .map_or(Value::Null, |(_, x)| x),
        None if v.is_string() => {
            return Err("TypeError: string indices must be integers, not 'str'".into());
        }
        None => {
            return Err(format!(
                "TypeError: {} indices must be integers or slices, not str",
                type_name(&v)
            ));
        }
    };
    let n = py_int(&value)?;
    Ok(Some(if staged == Some(false) {
        n.min(BigInt::from(1))
    } else {
        n
    }))
}

fn region_names(ev: &Evidence) -> Result<Vec<Value>, String> {
    let names = fact(ev, "region_names")?;
    let names = if truthy(&names)? {
        iterate(&names)?
    } else {
        Vec::new()
    };
    names.iter().map(|n| py_str(n).map(Value::String)).collect()
}

fn same(a: &Value, b: &Value) -> Result<bool, String> {
    patch_names_rs::port::same_patch_name(a.clone(), b.clone())
}

/// The items of `xs` no item of `ys` is the same patch name as: `same(x, y)`, or `same(y, x)` with `flip`.
fn unmatched(xs: &[Value], ys: &[Value], flip: bool) -> Result<Vec<Value>, String> {
    let mut out = Vec::new();
    for x in xs {
        let mut hit = false;
        for y in ys {
            hit = if flip { same(y, x)? } else { same(x, y)? };
            if hit {
                break;
            }
        }
        if !hit {
            out.push(x.clone());
        }
    }
    Ok(out)
}

fn unmatched_walls(ev: &Evidence, walls: &[Value]) -> Result<Vec<Value>, String> {
    let available = region_names(ev)?;
    if available.is_empty() {
        Ok(Vec::new())
    } else {
        unmatched(walls, &available, false)
    }
}

fn unassigned_regions(ev: &Evidence, walls: &[Value]) -> Result<Vec<Value>, String> {
    unmatched(&region_names(ev)?, walls, true)
}

fn topology(purpose: &str) -> Result<String, String> {
    purposes_rs::port::topology_of(purpose.to_owned())
}

/// `boundary_limits_for(topology)`: the last limit given for each role, in first-seen order.
fn limits_for(sp: &Spec, topology: &str) -> Vec<(&'static str, i64)> {
    let mut out: Vec<(&'static str, i64)> = Vec::new();
    for (role, n) in sp
        .limits
        .iter()
        .find(|(t, _)| *t == topology)
        .map_or(&[][..], |(_, l)| *l)
    {
        match out.iter_mut().find(|(r, _)| r == role) {
            Some(slot) => slot.1 = *n,
            None => out.push((role, *n)),
        }
    }
    out
}

fn wall_limit(sp: &Spec, ev: &Evidence) -> Result<Option<i64>, String> {
    Ok(limits_for(sp, &topology(&ev.purpose)?)
        .into_iter()
        .find(|(r, _)| *r == "wall")
        .map(|(_, n)| n))
}

fn too_many(limit: Option<i64>, walls: usize) -> bool {
    limit.is_some_and(|l| i64::try_from(walls).is_ok_and(|w| w > l))
}

fn supplies_fewer_regions(sp: &Spec, ev: &Evidence, walls: &[Value]) -> Result<bool, String> {
    if !sp.multiple_walls || too_many(wall_limit(sp, ev)?, walls.len()) {
        return Ok(true);
    }
    let Some(count) = region_count(ev, Some(sp))? else {
        return Ok(false);
    };
    if count < BigInt::from(walls.len()) || !unmatched_walls(ev, walls)?.is_empty() {
        return Ok(true);
    }
    Ok(sp.parts_become_walls
        && region_staged(sp, ev)?
        && !unassigned_regions(ev, walls)?.is_empty())
}

fn wall_patch_cause(sp: &Spec, ev: &Evidence, walls: &[Value]) -> Result<String, String> {
    let name = sp.name;
    if !sp.multiple_walls {
        let reason = if sp.single_wall_reason.is_empty() {
            String::new()
        } else {
            format!("{} ", sp.single_wall_reason)
        };
        return Ok(pieces!(
            format!("{name} delivers one wall patch for the body. "),
            reason
        ));
    }
    let limit = wall_limit(sp, ev)?;
    if let Some(l) = limit.filter(|_| too_many(limit, walls.len())) {
        let es = if l == 1 { "" } else { "es" };
        return Ok(pieces!(
            format!("{name} delivers {l} wall patch{es} in "),
            format!(
                "{} flow - everything that is not an opening ",
                topology(&ev.purpose)?
            ),
            "is one wall. "
        ));
    }
    let offered = || -> Result<String, String> {
        let names = region_names(ev)?;
        join(&names[..names.len().min(8)], ", ")
    };
    if !region_staged(sp, ev)? && region_count(ev, None)?.unwrap_or_default() > BigInt::from(1) {
        return Ok(pieces!(
            format!("Your CAD file names its parts ({}), but ", offered()?),
            format!("{name} meshes a CAD file as one surface, so the parts reach it as one "),
            "body. An STL export whose parts are separate named solids keeps them apart. "
        ));
    }
    let count = region_count(ev, None)?;
    if count.as_ref().is_some_and(|c| *c <= BigInt::from(1)) {
        return Ok(pieces!(
            "Your geometry is one region with no component names, so nothing downstream can ",
            format!("tell the parts apart - {name} itself can keep named regions separate when "),
            "the file distinguishes them. "
        ));
    }
    let offered = offered()?;
    if let Some(c) = count.clone().filter(|c| *c < BigInt::from(walls.len())) {
        return Ok(pieces!(
            format!("Your geometry distinguishes {c} regions ({offered}), fewer than the "),
            format!("{} wall patches you declared. ", walls.len())
        ));
    }
    let missing = unmatched_walls(ev, walls)?;
    let unassigned = if sp.parts_become_walls {
        unassigned_regions(ev, walls)?
    } else {
        Vec::new()
    };
    if missing.is_empty() && !unassigned.is_empty() {
        return Ok(pieces!(
            format!("Your geometry names its parts {offered}; the walls you declared cover "),
            format!(
                "{} of them, so ",
                region_names(ev)?.len() - unassigned.len()
            ),
            format!(
                "{} would become a patch nobody approved. Add a wall patch ",
                join(&unassigned, ", ")?
            ),
            "for each of those parts too, if they are meant to be kept apart. "
        ));
    }
    Ok(pieces!(
        format!("Your geometry names its parts {offered}, which does not include "),
        format!(
            "{}. Patches are written under the names the file carries. ",
            join(&missing, ", ")?
        )
    ))
}

// ------------------------------------------------------------------------------------------------
// the engine's facts

/// `registry.get_spec(name)`.
pub fn spec(name: &str) -> Result<&'static Spec, String> {
    let key: String = name
        .trim_matches(space)
        .chars()
        .map(|c| lower(&c.to_string()))
        .collect();
    let key = if key.is_empty() {
        DEFAULT_ENGINE
    } else {
        key.as_str()
    };
    if let Some(sp) = CATALOG.iter().find(|s| s.name == key) {
        return Ok(sp);
    }
    let known = sorted_unique(CATALOG.iter().map(|s| s.name)).join(", ");
    let message = format!(
        "unknown engine {} - known engines: {known}",
        repr(&json!(name))?
    );
    Err(format!(
        "meshpipeline.engines.registry.UnknownEngineError: {message}"
    ))
}

pub fn purpose_row(key: &str) -> Option<&'static Purpose> {
    PURPOSES.iter().find(|p| p.0 == key)
}

fn admitted(
    ik: Option<&str>,
    p: &Purpose,
    topology: &str,
    form: &str,
) -> Result<Vec<String>, String> {
    let kinds = purposes_rs::port::kinds_admitted_as(
        ik.map(str::to_owned),
        json!(p.1),
        topology.into(),
        form.into(),
    )?;
    Ok(iterate(&kinds)?
        .iter()
        .filter_map(|k| k.as_str().map(str::to_owned))
        .collect())
}

/// The capabilities that produce this purpose's mesh from this geometry (`is_compatible`'s test).
fn serving<'a>(
    sp: &'a Spec,
    p: &Purpose,
    ik: Option<&str>,
    admitted: &[String],
) -> Vec<&'a tables::Capability> {
    sp.capabilities
        .iter()
        .filter(|c| {
            p.1.contains(&c.1)
                && (ik.is_none() || admitted.iter().any(|k| k == c.0))
                && (p.3.is_empty() || c.2.contains(&p.3))
        })
        .collect()
}

pub fn compatible(sp: &Spec, p: &Purpose, ik: Option<&str>, form: &str) -> Result<bool, String> {
    Ok(!serving(sp, p, ik, &admitted(ik, p, p.3, form)?).is_empty())
}

fn forms_for(sp: &Spec, flow: &str) -> Option<&'static [&'static str]> {
    sp.forms
        .iter()
        .find(|(f, _)| *f == flow)
        .map(|(_, forms)| *forms)
}

fn form_words(form: &str, short: bool) -> Result<String, String> {
    capability_rs::port::form_words(form.to_owned(), short)
}

/// `capability.refusal`: what the engine says when it cannot take this form for this flow.
fn refusal(sp: &Spec, flow: &str, form: &str) -> Result<String, String> {
    let needs: Vec<String> = forms_for(sp, flow)
        .unwrap_or(&[])
        .iter()
        .map(|f| form_words(f, false))
        .collect::<Result<_, _>>()?;
    let who = capability_rs::port::engine_words(sp.name.to_owned())?;
    let flow = capability_rs::port::flow_words(flow.to_owned())?;
    let mut chars = who.chars();
    let who: String = chars
        .next()
        .map_or_else(String::new, |f| f.to_uppercase().chain(chars).collect());
    Ok(pieces!(
        format!("{who} cannot mesh {flow} from "),
        format!(
            "{}: for {flow} it needs {}.",
            form_words(form, false)?,
            join_last(&needs, "or")
        )
    ))
}

fn param_problems(sp: &Spec, given: &[(Value, Value)]) -> Result<Vec<String>, String> {
    let mut problems = Vec::new();
    for (k, _) in given {
        if !sp.params.iter().any(|p| k.as_str() == Some(p.0)) {
            problems.push(format!(
                "unknown param {} for engine {}",
                repr(k)?,
                repr(&json!(sp.name))?
            ));
        }
    }
    for (key, ask, values, required) in sp.params {
        let got = given
            .iter()
            .find(|(k, _)| k.as_str() == Some(key))
            .map_or(json!(""), |(_, v)| v.clone());
        let v = lower(text(&got)?.trim_matches(space));
        if v.is_empty() {
            if *required {
                problems.push(format!(
                    "missing required param {} - ask the user: {ask}",
                    repr(&json!(key))?
                ));
            }
        } else if !values.contains(&v.as_str()) {
            problems.push(format!(
                "param {} must be one of {}, got {}",
                repr(&json!(key))?,
                py_str(&json!(values))?,
                repr(&json!(v))?
            ));
        }
    }
    Ok(problems)
}

// ------------------------------------------------------------------------------------------------
// admission

fn declared(
    code: &str,
    field: &str,
    message: String,
    expected: Value,
    actual: Value,
    hint: &str,
) -> Value {
    let hint = Some(hint.to_owned());
    json!({"code": code, "phase": "declared", "message": message, "field": field, "expected": expected, "actual": actual, "fix_hint": hint})
}

fn plural(n: i64) -> &'static str {
    if n == 1 { "" } else { "es" }
}

fn admit_declared(sp: &Spec, ev: &Evidence) -> Result<Vec<Value>, String> {
    let mut out = Vec::new();
    let name = sp.name;
    let purpose = ev.purpose.as_str();
    let ik = ev.input_kind.as_deref();
    let form = ev.form.clone().unwrap_or_default();
    if let Some(p) = purpose_row(purpose)
        && !compatible(sp, p, ik, &form)?
    {
        if !compatible(sp, p, None, "")? {
            out.push(declared(
                "purpose_incompatible",
                "purpose",
                pieces!(
                    format!("{name} cannot produce a {purpose} mesh - it is "),
                    "physically incapable of it."
                ),
                Value::Null,
                json!(purpose),
                "use an engine whose capability produces this purpose's mesh kind",
            ));
        } else if let Some(ik) = ik.filter(|k| !k.is_empty()) {
            let ok = sorted_unique(
                sp.capabilities
                    .iter()
                    .filter(|c| p.1.contains(&c.1) && (p.3.is_empty() || c.2.contains(&p.3)))
                    .map(|c| c.0),
            );
            let kinds = ok.join(" or ");
            out.push(declared(
                "input_kind_incompatible",
                "input_kind",
                pieces!(
                    format!("{name} cannot produce a {purpose} mesh from a '{ik}' "),
                    format!("geometry - for {purpose} on {name}, submit a "),
                    format!("{kinds} geometry (no fluid-domain generation/prep "),
                    "step exists to derive it here)."
                ),
                json!(ok),
                json!(ik),
                &format!("submit a {kinds} geometry"),
            ));
        }
    }
    let flow = capability_rs::port::flow_of(json!(purpose))?;
    if let Some(forms) = forms_for(sp, &flow)
        .filter(|f| !flow.is_empty() && !form.is_empty() && !f.contains(&form.as_str()))
    {
        let wants: Vec<String> = forms
            .iter()
            .map(|f| form_words(f, false))
            .collect::<Result<_, _>>()?;
        out.push(declared(
            "geometry_form_unsupported",
            "geometry",
            refusal(sp, &flow, &form)?,
            json!(forms),
            json!(form),
            &pieces!(
                format!("supply {}, or use an ", wants.join(" or ")),
                format!(
                    "engine that takes {} for this flow",
                    form_words(&form, true)?
                )
            ),
        ));
    }
    for (patch, _) in &ev.patches {
        if !truthy(patch)? {
            continue;
        }
        let (p, said) = (patch.clone(), repr(patch)?);
        if !patch_names_rs::port::is_mesh_safe(p.clone())? {
            let safe = patch_names_rs::port::mesh_safe(p, "patch".into())?;
            let safe_said = repr(&json!(safe))?;
            out.push(declared(
                "patch_name_unsafe",
                "patches",
                pieces!(
                    format!("the patch name {said} cannot be written into a mesh - a boundary "),
                    "name must start with a letter and hold only letters, digits and ",
                    format!("underscores. Use {safe_said} instead.")
                ),
                json!(safe),
                patch.clone(),
                &format!("rename the patch to {safe_said}"),
            ));
        } else if patch_names_rs::port::is_reserved(p)? {
            let other = patch_names_rs::port::unreserved(py_str(patch)?)?;
            let other_said = repr(&json!(other))?;
            out.push(declared(
                "patch_name_reserved",
                "patches",
                pieces!(
                    format!("the patch name {said} is one the meshers use for a boundary of "),
                    format!("their own. Use {other_said} instead.")
                ),
                json!(other),
                patch.clone(),
                &format!("rename the patch to {other_said}"),
            ));
        }
    }
    let topo = topology(purpose)?;
    // `_counts.setdefault(p.type, [])`: every patch's type is a dict key
    for (_, kind) in &ev.patches {
        uc::hashable(kind)?;
    }
    let named = |role: &str| -> Vec<Value> {
        ev.patches
            .iter()
            .filter(|(_, k)| k == role)
            .map(|(n, _)| n.clone())
            .collect()
    };
    let mut limits = limits_for(sp, &topo);
    limits.sort_unstable();
    for (role, most) in limits {
        let names = named(role);
        let n = i64::try_from(names.len()).unwrap_or(i64::MAX);
        if role == "wall" || n <= most {
            continue;
        }
        let listed = join(&names, ", ")?;
        let (message, hint) = if most == 0 {
            (
                pieces!(
                    format!("a '{role}' patch was declared ({listed}), but {name} "),
                    format!("cannot build a {role} boundary in {topo} flow. Drop it, or use an "),
                    "engine that builds one."
                ),
                format!("drop the '{role}' patch"),
            )
        } else {
            let farfield = if role == "farfield" {
                "its far field is one box around the body, so it is one patch. "
            } else {
                ""
            };
            let count = if most == 1 {
                "ONE".to_owned()
            } else {
                most.to_string()
            };
            (
                pieces!(
                    format!("{n} '{role}' patches were declared ({listed}), but "),
                    format!("{name} builds at most {most} in {topo} flow - "),
                    farfield,
                    format!("Declare {count} '{role}' patch"),
                    plural(most),
                    "."
                ),
                format!("declare at most {most} '{role}' patch{}", plural(most)),
            )
        };
        out.push(declared(
            "boundary_count_unsupported",
            "patches",
            message,
            json!(most),
            json!(names),
            &hint,
        ));
    }
    let dim = ev.dimensionality.clone().unwrap_or_default();
    if let Some((dims, ..)) = sp
        .contract
        .filter(|(dims, ..)| !dim.is_empty() && !dims.contains(&dim.as_str()))
    {
        out.push(declared(
            "dimensionality_unsupported",
            "dimensionality",
            pieces!(
                format!("{name} cannot mesh {dim} geometry - it "),
                format!("supports {}.", dims.join(", "))
            ),
            json!(dims),
            json!(dim),
            "use an engine that supports this dimensionality",
        ));
    }
    if let (Some(p), Some(ik)) = (purpose_row(purpose), ik.filter(|k| !k.is_empty()))
        && !dim.is_empty()
        && !out
            .iter()
            .any(|r| r["code"] == "dimensionality_unsupported")
    {
        let caps = serving(sp, p, Some(ik), &admitted(Some(ik), p, "", "")?);
        if !caps.is_empty()
            && caps
                .iter()
                .all(|c| !c.3.is_empty() && !c.3.contains(&dim.as_str()))
        {
            let dims = sorted_unique(caps.iter().flat_map(|c| c.3.iter().copied()));
            out.push(declared(
                "dimensionality_unsupported",
                "dimensionality",
                pieces!(
                    format!("{name} cannot produce a {purpose} mesh from {dim} "),
                    format!(
                        "'{ik}' geometry - it does that in {} only.",
                        dims.join(", ")
                    )
                ),
                json!(dims),
                json!(dim),
                "use an engine that supports this dimensionality",
            ));
        }
    }
    let kinds: Vec<&str> = ev.patches.iter().filter_map(|(_, k)| k.as_str()).collect();
    if kinds.contains(&"symmetry") && !sp.symmetry {
        out.push(declared(
            "symmetry_unsupported",
            "patches",
            pieces!(
                format!("a 'symmetry' patch was declared, but the {name} engine does not "),
                "produce symmetry-plane patches yet. For a full-span body, mesh the whole ",
                "domain with wall + farfield and drop 'symmetry'; for a half-model, ",
                "symmetry-plane meshing is not yet available on this engine."
            ),
            Value::Null,
            Value::Null,
            "drop 'symmetry' (full domain) or use an engine with symmetry-plane meshing",
        ));
    }
    let patch_dicts = json!(
        ev.patches
            .iter()
            .map(|(n, t)| json!({"name": n, "type": t}))
            .collect::<Vec<_>>()
    );
    let ground = if topo == "external" {
        ground_plane_rs::port::ground_patch_name(patch_dicts)?
    } else {
        None
    };
    if let Some(g) = ground.as_ref().filter(|_| !sp.ground) {
        let message = if sp.no_ground_words.is_empty() {
            pieces!(
                format!("a ground plane was declared ('{g}'), but {name} cannot lay "),
                "the far-field box's floor under the body as a wall - every face of its ",
                "box is far field. To proceed, mesh the body free in the flow (drop ",
                format!("'{g}'), or use an engine that builds a ground plane.")
            )
        } else {
            sp.no_ground_words.to_owned()
        };
        out.push(declared(
            "ground_plane_unsupported",
            "patches",
            message,
            Value::Null,
            json!(g),
            &pieces!(
                format!("drop '{g}' (body free in the flow) or use an engine that builds "),
                "a ground plane"
            ),
        ));
    }
    let mut walls = Vec::new();
    for (patch, kind) in &ev.patches {
        if kind == "wall"
            && !(ground.is_some() && ground_plane_rs::port::is_ground(patch.clone(), kind.clone())?)
        {
            walls.push(patch.clone());
        }
    }
    if walls.len() > 1 && supplies_fewer_regions(sp, ev, &walls)? {
        out.push(declared(
            "multiple_wall_patches_unsupported",
            "patches",
            pieces!(
                format!(
                    "you declared {} wall patches ({}), which ",
                    walls.len(),
                    join(&walls, ", ")?
                ),
                "cannot be delivered here. ",
                wall_patch_cause(sp, ev, &walls)?,
                "Declare ONE wall patch for the whole body to proceed."
            ),
            Value::Null,
            json!(walls),
            "declare a single wall patch for the body",
        ));
    }
    if sp.names_from_source && !ev.source.is_empty() && !ev.patches.is_empty() {
        let own: Vec<Value> = ev.source.iter().map(|n| json!(n)).collect();
        let names: Vec<Value> = ev.patches.iter().map(|(n, _)| n.clone()).collect();
        let mut unknown = false;
        for d in unmatched(&names, &own, false)? {
            unknown |= !same(&d, &json!("wall"))?;
        }
        let dropped = !unmatched(&own, &names, false)?.is_empty();
        if unknown || dropped {
            let word = if ev.source.iter().all(|n| n.starts_with("domain_")) {
                "domain sides"
            } else {
                "patches"
            };
            let listed = ev.source.join(", ");
            out.push(declared(
                "patch_names_fixed_by_source",
                "patches",
                pieces!(
                    format!(
                        "This mesher keeps the file's {} {word} as separate patches ",
                        own.len()
                    ),
                    format!("({listed}). I can set each one's role (inlet, outlet or "),
                    "wall); merging or renaming them isn't possible with it."
                ),
                json!(own),
                json!(names),
                &pieces!(
                    format!("keep the file's {word} ({listed}) under their own names "),
                    "and set each one's role"
                ),
            ));
        }
    }
    let row = purpose_row(purpose);
    if row.is_some_and(|p| p.2 && p.1 == ["fluid-volume"]) && !ev.patches.is_empty() {
        if !kinds.contains(&"wall") || (ground.is_some() && walls.is_empty()) {
            let floor = ground.as_ref().map_or_else(String::new, |g| {
                pieces!(
                    format!(" '{g}' is the floor the domain builds, not the body - "),
                    "add a wall patch for the body itself."
                )
            });
            out.push(declared(
                "missing_wall_patch",
                "patches",
                format!(
                "patches must include at least one entry of type 'wall' (the solid surface).{floor}"
            ),
                Value::Null,
                Value::Null,
                "add a wall patch",
            ));
        }
        if !((kinds.contains(&"inlet") && kinds.contains(&"outlet")) || kinds.contains(&"farfield"))
        {
            out.push(declared(
                "missing_flow_boundaries",
                "patches",
                pieces!(
                    "patches must include either both 'inlet'+'outlet' or a single ",
                    "'farfield' (the flow boundaries)."
                ),
                Value::Null,
                Value::Null,
                "add inlet+outlet, or a farfield",
            ));
        }
    }
    let roles = row.map_or(&[][..], |p| p.4);
    if dim == "2D"
        && roles.contains(&"empty")
        && !ev.patches.is_empty()
        && !kinds.contains(&"empty")
    {
        out.push(declared(
            "missing_empty_patch_2d",
            "patches",
            pieces!(
                "dimensionality is '2D' but no patch has type 'empty'. True 2D OpenFOAM ",
                "cases require the front/back faces of the thin spanwise slab to be a ",
                "SINGLE patch of type 'empty' (e.g. 'frontAndBack'). Either add such a ",
                "patch or declare the case '3D' (a thin slab meshed in full 3D uses ",
                "symmetry patches, not 'empty')."
            ),
            Value::Null,
            Value::Null,
            "add an 'empty' front/back patch or switch dimensionality",
        ));
    }
    if dim == "3D" && kinds.contains(&"empty") {
        out.push(declared(
            "empty_patch_in_3d",
            "patches",
            pieces!(
                "dimensionality is '3D' but patches include a type 'empty' entry. ",
                "'empty' is OpenFOAM's 2D-case convention and only applies when ",
                "dimensionality='2D'. For a 3D case, remove the 'empty' patch (or switch ",
                "dimensionality to '2D')."
            ),
            Value::Null,
            Value::Null,
            "remove the 'empty' patch or switch dimensionality to '2D'",
        ));
    }
    for p in param_problems(sp, &uc::py_dict(&Some(ev.engine_params.clone()))?)? {
        let message = format!("engine_params: {p}");
        out.push(json!({"code": "engine_param_invalid", "phase": "declared", "message": message, "field": "engine_params", "expected": null, "actual": null, "fix_hint": null}));
    }
    Ok(out)
}

/// `base._mm`: metres as millimetres, "?" for what `float()` refuses.
fn mm(v: &Value) -> String {
    let Some(x) = measured_setup_rs::port::float(v).map(|f| f * 1000.0) else {
        return "?".into();
    };
    match x {
        x if x.abs() < 100.0 => measured_setup_rs::port::g(x, 3),
        x if x.is_nan() => "nan".into(),
        x if x.is_infinite() => (if x > 0.0 { "inf" } else { "-inf" }).into(),
        x => format!("{x:.0}"),
    }
}

/// `_crossing_words`: where a self-intersection is and how big, or '' when the report holds none.
fn crossing_words(report: &Value) -> Result<String, String> {
    let Some(items) = items_of(report) else {
        return Ok(String::new());
    };
    let sizes = |key: &str| -> Result<Vec<String>, String> {
        let v = get(&items, key);
        let all = if truthy(&v)? {
            iterate(&v)?.iter().map(mm).collect()
        } else {
            Vec::new()
        };
        Ok(all.into_iter().take(3).collect())
    };
    let pairs = get(&items, "pairs");
    let read = (if truthy(&pairs)? {
        py_int(&pairs)
    } else {
        Ok(BigInt::ZERO)
    })
    .and_then(|n| Ok((n, sizes("first_at_m")?, sizes("region_m")?)));
    let (n, at, region) = match read {
        Err(e) if caught(&e) => return Ok(String::new()),
        got => got?,
    };
    if n <= BigInt::ZERO || at.len() != 3 {
        return Ok(String::new());
    }
    let more = if truthy(&get(&items, "more"))? {
        " or more"
    } else {
        ""
    };
    let s = if n == BigInt::from(1) { "" } else { "s" };
    let mut where_ = format!(
        " in {n}{more} place{s} - first near x={}, y={}, z={} mm",
        at[0], at[1], at[2]
    );
    if let [x, y, z] = region.as_slice() {
        where_.push_str(&format!(", within about {x} x {y} x {z} mm"));
    }
    Ok(where_)
}

fn geometry_unsuitable(sp: &Spec, ev: &Evidence) -> Result<String, String> {
    let Some((_, floor, rationale, clean)) = sp.contract else {
        return Ok(String::new());
    };
    if clean && truthy(&fact(ev, "self_intersecting")?)? {
        let label = display_names_rs::port::display_name("mesh_engine".into(), sp.name.into())?;
        return Ok(pieces!(
            "[GEOMETRY_UNSUITABLE] the input surface self-intersects",
            crossing_words(&fact(ev, "self_intersection")?)?,
            ": there its triangles pass through each other, so it encloses no single ",
            format!("volume and {label} cannot fill it - no setting of it changes that. "),
            "A mesher that wraps the surface does not need it to be clean. To mesh it on this ",
            "one, fix the surface where it crosses - in a mesh tool, delete the crossing ",
            "triangles and close the gap (MeshLab's self-intersecting-face selection, ",
            "then Close Holes) - or export it again from the source model."
        ));
    }
    if floor <= 0.0 {
        return Ok(String::new());
    }
    let diag = fact(ev, "diag")?;
    let diag = if truthy(&diag)? {
        py_float(&diag)?
    } else {
        0.0
    };
    let thin = fact(ev, "thin_gap")?;
    if diag > 0.0 && !thin.is_null() {
        let ratio = py_float(&thin)? / diag;
        if ratio < floor {
            return Ok(pieces!(
                format!("[GEOMETRY_UNSUITABLE] thinnest feature is {ratio:.4}×the body "),
                format!("diagonal - below {}'s {floor:.4} floor. ", sp.name),
                rationale
            ));
        }
    }
    Ok(String::new())
}

fn admit_measured(sp: &Spec, ev: &Evidence) -> Result<Vec<Value>, String> {
    let fmt = text(&fact(ev, "source_format")?)?;
    if !sp.reads_formats.is_empty() && !fmt.is_empty() && !sp.reads_formats.contains(&fmt.as_str())
    {
        let wants = upper(&sp.reads_formats.join(" or "));
        let message = pieces!(
            format!(
                "{} reads only {wants} files - it meshes the model the file ",
                sp.name
            ),
            "describes (its parts, their materials and positions), and a ",
            format!("{} file carries no such model.", upper(&fmt))
        );
        let hint = format!("upload the {wants} export of this model");
        return Ok(vec![
            json!({"code": "source_format_unsupported", "phase": "measured", "message": message, "field": "geometry", "expected": sp.reads_formats, "actual": fmt, "fix_hint": hint}),
        ]);
    }
    let reason = geometry_unsuitable(sp, ev)?;
    if reason.is_empty() {
        return Ok(Vec::new());
    }
    let hint = "repair or replace the input surface upstream";
    Ok(vec![
        json!({"code": "geometry_unsuitable", "phase": "measured", "message": reason, "field": "surface_analysis", "expected": null, "actual": null, "fix_hint": hint}),
    ])
}

/// `for name, kind in patches or ()`: each patch's (name, type), with Python's unpacking errors.
fn unpack(patches: Option<Value>) -> Result<Vec<(Value, Value)>, String> {
    let patches = patches.unwrap_or(Value::Null);
    let all = if truthy(&patches)? {
        iterate(&patches)?
    } else {
        Vec::new()
    };
    let pair = |p: &Value| match iterate(p)
        .map_err(|_| {
            format!(
                "TypeError: cannot unpack non-iterable {} object",
                type_name(p)
            )
        })?
        .as_slice()
    {
        [name, kind] => Ok((name.clone(), kind.clone())),
        few if few.len() < 2 => Err(format!(
            "ValueError: not enough values to unpack (expected 2, got {})",
            few.len()
        )),
        _ => Err("ValueError: too many values to unpack (expected 2)".to_owned()),
    };
    all.iter().map(pair).collect()
}

/// Port of `admit_data`: `get_spec(engine).admit(...)`, each Rejection as the dict of its fields.
#[expect(
    clippy::too_many_arguments,
    reason = "the adapter's parameters are the evidence's fields"
)]
pub fn admit_data(
    engine: String,
    purpose: String,
    input_kind: Option<String>,
    dimensionality: Option<String>,
    patches: Option<Value>,
    engine_params: Option<Value>,
    surface_analysis: Option<Value>,
    geometry_form: Option<String>,
    source_patches: Option<Vec<String>>,
) -> Result<Vec<Value>, String> {
    let patches = unpack(patches)?;
    let engine_params = engine_params
        .filter(|v| truthy(v).unwrap_or(true))
        .unwrap_or_else(|| json!({}));
    let ev = Evidence {
        purpose,
        input_kind,
        dimensionality,
        patches,
        engine_params,
        surface: surface_analysis,
        form: geometry_form,
        source: source_patches.unwrap_or_default(),
    };
    let sp = spec(&engine)?;
    let mut out = admit_declared(sp, &ev)?;
    if ev.surface.is_some() {
        out.extend(admit_measured(sp, &ev)?);
    }
    Ok(out)
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn python_values_and_the_engine_name() {
        assert!(spec("nope").err().is_some_and(|e| e.starts_with(
            "meshpipeline.engines.registry.UnknownEngineError: unknown engine 'nope'"
        )));
        assert_eq!(spec(" VMT\u{212A} ").map(|s| s.name), Ok("vmtk"));
        assert_eq!(join_last(&strs(&["a", "b", "c"]), "or"), "a, b or c");
        assert_eq!(py_int(&json!(" 1_0 ")), Ok(BigInt::from(10)));
        assert_eq!(
            unpack(Some(json!([["a"]]))).unwrap_err(),
            "ValueError: not enough values to unpack (expected 2, got 1)"
        );
    }
}
