//! The Rust port of `src/meshpipeline/application/confirmation_words.py`: the declaration's words - the sentence the
//! intake reads of what the user confirmed (a part in a flow, a thermal model, an FEA part) with its unit, its leaks,
//! the set-up the user's own words stated, what the check told them and the form's repair choice. A confirmation
//! crosses as a dict of its fields, read by confirmation-openings-rs's `body_of`.

#![forbid(unsafe_code)]

use confirmation_openings_rs::port::py::{
    Obj, R, fields, float_or_none, fv, list, num_or_none, py_len, show, strip, subscript, text,
};
use confirmation_openings_rs::port::py::{int_text, str_or};
use confirmation_openings_rs::port::{Body, body_of, centre_body_mm};
use display_names_rs::port::lower;
use measured_setup_rs::port::g;
use num_bigint::BigInt;
use serde_json::{Value, json};
use turn_rs::port::carry::{answer, unlone};
use turn_rs::port::dicts::{items_of, marker, py_type};
use turn_rs::port::{at, equal, is_mapping, items, number, py_int};
use vocabulary_rs::port::{str_or_empty, truthy};

const CONFIRMED_MARK: &str = "GEOMETRY CHECK (confirmed by the user):";
const ROLES_MARK: &str = "Roles as the file declares them:";
const CHECK_MARK: &str = "The check told the user:";
const THERMAL_LEAD: &str = "the thermal model";
const THERMAL_CASE: &str = "input_kind solid-assembly, for a conjugate heat-transfer solve.";
const FEA_LEAD: &str = "a solid part for structural analysis (FEA)";
const FEA_CHECK: &str = "fea";
const FEA_CASE: &str = "input_kind solid-body: the part itself is meshed, with no fluid around it.";
const AXES: [&str; 6] = ["+x", "-x", "+y", "-y", "+z", "-z"];

/// `_KIND_WORDS`: how each kind reads in the declaration.
const KIND_WORDS: [(&str, &str); 4] = [
    (
        "body-surface",
        "the part's wall, hollow inside for the fluid",
    ),
    ("fluid-domain", "the fluid volume itself"),
    ("solid-body", "a solid body"),
    (
        "solid-assembly",
        "an assembly of solid parts, each its own region",
    ),
];
const THERMAL_SIDES: &str = concat!(
    "The sides of the air box are the file's own: open to the room unless the file ",
    "puts a fan, a vent or a wall there, and kept under the file's names. Nothing about ",
    "them needs declaring."
);
const DETAIL_WORDS: [(&str, &str); 3] = [
    ("draft", "Quick look"),
    ("standard", "Standard"),
    ("max", "Fine"),
];
const REGIONS_NAMED: usize = 24;
const FEA_RULE_JOIN_WORDS: &str = concat!(
    "Parts connected: bonded (welded or glued) - one mesh, the parts share their nodes where they ",
    "touch."
);
const FEA_APART_WORDS: &str = concat!(
    "Parts connected: not joined - the parts do not touch each other, so each is a separate piece in ",
    "the mesh. To make them one structure, add the part that holds them together in your CAD, or hold ",
    "each piece with its own support in your solver."
);
const ASSEMBLY_HOW: [(&str, &str); 3] = [
    ("solid", "meshed together as solids"),
    (
        "shell",
        concat!(
            "meshed together as one shell model (each part's mid-surface; a part with no plate in it ",
            "kept solid)"
        ),
    ),
    ("mixed", "meshed together as shells and solids in one model"),
];
const REPAIR_CHOICE_WORDS: [(&str, &str); 2] = [
    (
        "standalone",
        concat!(
            "Repair: repair the CAD only (repair_goal standalone) - deliver the fixed STEP, ",
            "no mesh."
        ),
    ),
    (
        "off",
        "Repair: mesh only (repair_goal off) - no repair check and no repair.",
    ),
];
const REPAIR_BYPASS_WORDS: &str = "Repairs are accepted without review (auto_accept_repairs).";
/// `LengthUnit`'s values and `UNIT_WORDS`.
const UNIT_WORDS: [(&str, &str); 4] = [
    ("mm", "millimetres"),
    ("cm", "centimetres"),
    ("m", "metres"),
    ("in", "inches"),
];

fn lookup<'a>(table: &[(&str, &'a str)], key: &str) -> Option<&'a str> {
    table.iter().find(|(k, _)| *k == key).map(|(_, v)| *v)
}

/// `s.rstrip(".")`.
fn undotted(s: &str) -> String {
    s.trim_end_matches('.').to_owned()
}

/// `str(v or "").strip().rstrip(".")`.
fn said(v: &Value) -> R<String> {
    Ok(undotted(&text(v)?))
}

/// `format(x, ".0f")` of a float.
fn fixed(x: f64) -> String {
    match x {
        x if x.is_nan() => "nan".into(),
        x if x.is_infinite() => (if x > 0.0 { "inf" } else { "-inf" }).into(),
        x => format!("{x:.0}"),
    }
}

/// `format(v, ".0f")`.
fn fmt0(v: &Value) -> R<String> {
    match py_type(v) {
        "int" | "bool" | "float" => Ok(fixed(number(v)?)),
        "str" => Err("ValueError: Unknown format code 'f' for object of type 'str'".into()),
        kind => Err(format!(
            "TypeError: unsupported format string passed to {kind}.__format__"
        )),
    }
}

/// `format(x, ",.0f")` of a finite float.
fn grouped(x: f64) -> String {
    let all = fixed(x);
    let (sign, digits) = all
        .strip_prefix('-')
        .map_or(("", all.as_str()), |d| ("-", d));
    let first = (digits.len() + 2) % 3 + 1;
    let mut out = format!("{sign}{}", &digits[..first]);
    for at in (first..digits.len()).step_by(3) {
        out.push(',');
        out.push_str(&digits[at..at + 3]);
    }
    out
}

/// `v[i]`.
fn index(v: &Value, i: usize) -> R<Value> {
    if let Some(items) = items_of(v) {
        let found = items.into_iter().find(|(k, _)| equal(k, &json!(i)));
        return found
            .map(|(_, x)| x)
            .ok_or_else(|| format!("KeyError: {i}"));
    }
    let kind = py_type(v);
    let held = match (marker(v), v) {
        (Some(("$tuple" | "$bytes", Value::Array(a))), _) | (None, Value::Array(a)) => {
            Some(a.get(i).cloned())
        }
        (None, Value::String(s)) => Some(s.chars().nth(i).map(|c| json!(c.to_string()))),
        _ => None,
    };
    match held {
        Some(Some(x)) => Ok(x),
        Some(None) => Err(format!(
            "IndexError: {} index out of range",
            if kind == "str" { "string" } else { kind }
        )),
        None => Err(format!("TypeError: '{kind}' object is not subscriptable")),
    }
}

/// `(f"{v[0]:.0f}", f"{v[1]:.0f}", f"{v[2]:.0f}")` of a value of length three, when it is truthy.
fn three(v: &Value) -> R<Option<[String; 3]>> {
    if !truthy(v) || py_len(v)? != 3 {
        return Ok(None);
    }
    Ok(Some([
        fmt0(&index(v, 0)?)?,
        fmt0(&index(v, 1)?)?,
        fmt0(&index(v, 2)?)?,
    ]))
}

/// `[str(n) for n in (v or []) if str(n).strip()]`.
fn names(v: &Value) -> R<Vec<String>> {
    let mut out = Vec::new();
    for n in items(v)? {
        let s = show(&n)?;
        if !strip(&s).is_empty() {
            out.push(s);
        }
    }
    Ok(out)
}

/// `f" Its {len(names)} regions, named as in the file: {shown}{more}."`, or "" for none.
fn regions_said(names: &[String]) -> String {
    if names.is_empty() {
        return String::new();
    }
    let shown = names[..names.len().min(REGIONS_NAMED)].join(", ");
    let more = if names.len() > REGIONS_NAMED {
        format!(", and {} more", names.len() - REGIONS_NAMED)
    } else {
        String::new()
    };
    format!(
        " Its {} regions, named as in the file: {shown}{more}.",
        names.len()
    )
}

/// Port of `unit_sentence`.
fn unit_sentence(body: &Body) -> R<String> {
    let raw = body.get("unit");
    let unit = if truthy(&raw) {
        raw.as_str().and_then(|u| lookup(&UNIT_WORDS, u))
    } else {
        None
    };
    let Some(words) = unit else {
        return Ok(String::new());
    };
    let size = body.get("size_mm");
    let mut longest = 0.0;
    if truthy(&size) && py_len(&size)? == 3 {
        let mut all = list(&size)?.into_iter();
        if let Some(first) = all.next() {
            longest = number(&first)?;
            for v in all {
                let x = number(&v)?;
                if x > longest {
                    longest = x;
                }
            }
        }
    }
    let mut out = format!("The file is in {words}");
    if longest > 0.0 {
        let length = unit_plausibility_rs::port::length_words(fv(longest / 1000.0))?;
        out += &format!(": the part is {length} long.");
    } else {
        out += ".";
    }
    if truthy(&body.get("unit_fixed")) {
        out += " That unit is fixed by the conversion of the uploaded file, so it is settled";
        let reason = said(&body.get("unit_fixed_reason"))?;
        out += &if reason.is_empty() {
            ".".to_owned()
        } else {
            format!(": {reason}.")
        };
    }
    if longest > 0.0 {
        out += " The sizes above are already converted to millimetres; use them as they stand.";
    }
    Ok(out)
}

/// Port of `detail_sentence`.
fn detail_sentence(body: &Body) -> R<String> {
    let level = str_or(&body.get("detail"))?;
    Ok(match lookup(&DETAIL_WORDS, &level) {
        None => String::new(),
        Some(word) => format!(
            concat!(
                "Detail level: {}, chosen by the user on the panel ",
                "(mesh_fidelity {}).",
            ),
            word, level
        ),
    })
}

/// Port of `assembly_sentence`.
fn assembly_sentence(body: &Body) -> R<String> {
    let names = names(&body.get("regions"))?;
    let said = concat!(
        "Each solid part is its own solid region and the fluid around them is one more region; ",
        "together they fill the domain, so the file is meshed as it stands, as a multi-region ",
        "(conjugate heat transfer) case, with no fluid domain built around it."
    );
    Ok(format!("{said}{}", regions_said(&names)))
}

/// Port of `thermal_confirmation_message`.
fn thermal_message(body: &Body) -> R<String> {
    let title = text(&body.get("part"))?;
    let titled = if title.is_empty() {
        String::new()
    } else {
        format!(" “{title}”")
    };
    let mut parts = vec![format!(
        "{CONFIRMED_MARK} {THERMAL_LEAD}{titled}, read from the file: its parts and the air among them, each its own region, {THERMAL_CASE}"
    )];
    let names = names(&body.get("regions"))?;
    let said = concat!(
        "Each part is its own solid region and the air among them is one more; together they ",
        "fill the air box, so the model is meshed as it stands."
    );
    parts.push(format!("{said}{}", regions_said(&names)));
    parts.push(THERMAL_SIDES.into());
    let detail = detail_sentence(body)?;
    if !detail.is_empty() {
        parts.push(detail);
    }
    if let Some([x, y, z]) = three(&body.get("size_mm"))? {
        parts.push(format!("Air box: {x} x {y} x {z} mm."));
    }
    if truthy(&body.get("unit")) {
        let reason = said_reason(body)?;
        parts.push(format!(
            "Lengths are in millimetres, fixed by the conversion of the uploaded file{reason}"
        ));
    }
    Ok(parts.join(" "))
}

/// `(f": {reason}." if reason else ".")` of the unit's fixed reason.
fn said_reason(body: &Body) -> R<String> {
    let reason = said(&body.get("unit_fixed_reason"))?;
    Ok(if reason.is_empty() {
        ".".into()
    } else {
        format!(": {reason}.")
    })
}

/// Port of `fea_confirmation_message`.
fn fea_message(body: &Body) -> R<String> {
    let part = text(&body.get("part"))?;
    let named = if part.is_empty() {
        String::new()
    } else {
        format!(" ({part})")
    };
    let mut parts = vec![format!("{CONFIRMED_MARK} {FEA_LEAD}{named}, {FEA_CASE}")];
    let bodies = body.get("bodies");
    if matches!(py_type(&bodies), "int" | "bool") && py_int(&bodies)? > BigInt::from(0) {
        parts.push(if py_int(&bodies)? == BigInt::from(1) {
            "One body.".into()
        } else {
            format!("{} bodies.", int_text(&py_int(&bodies)?)?)
        });
    }
    let said_parts = said(&body.get("parts_summary"))?;
    if !said_parts.is_empty() {
        let kind = lower(&text(&body.get("fea_mesh_as"))?);
        let mut how = lookup(&ASSEMBLY_HOW, &kind)
            .unwrap_or(ASSEMBLY_HOW[0].1)
            .to_owned();
        let mix = said(&body.get("fea_mix_summary"))?;
        if !mix.is_empty() {
            how = format!("meshed together in one model, each part as the user set it ({mix})");
        }
        parts.push(format!("An assembly of {said_parts}, {how}."));
        if truthy(&body.get("parts_apart")) {
            parts.push(FEA_APART_WORDS.into());
        } else if truthy(&body.get("joined_by_rule")) {
            parts.push(FEA_RULE_JOIN_WORDS.into());
        }
        let joints = said(&body.get("joints_summary"))?;
        if !joints.is_empty() {
            parts.push(format!("Where the parts meet: {joints}."));
        }
        let gaps = text(&body.get("gap_summary"))?;
        if !gaps.is_empty() {
            parts.push(gaps);
        }
    }
    let mesh_as = text(&body.get("mesh_as_summary"))?;
    if !mesh_as.is_empty() {
        parts.push(mesh_as);
    }
    let clean = said(&body.get("clean_summary"))?;
    if !clean.is_empty() {
        parts.push(format!("Clean check: {clean}."));
    }
    if let Some([x, y, z]) = three(&body.get("size_mm"))? {
        parts.push(format!("Part size: {x} x {y} x {z} mm."));
    }
    let unit = unit_sentence(body)?;
    if !unit.is_empty() {
        parts.push(unit);
    }
    parts.push(
        concat!(
            "Every face of the part is kept as a named group in the delivered file, so you set ",
            "supports and loads in your own solver."
        )
        .into(),
    );
    Ok(parts.join(" "))
}

/// One opening's row in the declaration.
fn row(o: &Obj) -> R<String> {
    let inner = centre_body_mm(o)?;
    let mut size = if let Some(inner) = inner {
        format!(
            "an annulus {} mm across round a {} mm centre body",
            fmt0(&o.attr("diameter_mm")?)?,
            fixed(inner)
        )
    } else if truthy(&o.attr("diameter_mm")?) {
        format!("{} mm across", fmt0(&o.attr("diameter_mm")?)?)
    } else if truthy(&o.attr("width_mm")?) && truthy(&o.attr("height_mm")?) {
        let w = fmt0(&o.attr("width_mm")?)?;
        format!("{w} x {} mm", fmt0(&o.attr("height_mm")?)?)
    } else {
        String::new()
    };
    let flow_area = num_or_none(&o.get("flow_area_mm2"))?;
    if let Some(area) = flow_area
        && (inner.is_some() || !truthy(&o.attr("diameter_mm")?))
    {
        size += &format!(" ({} mm2 of flow)", grouped(area));
    }
    let at = match three(&o.attr("centroid_mm")?)? {
        Some([x, y, z]) => format!(" at ({x}, {y}, {z}) mm"),
        None => String::new(),
    };
    let sized = if size.is_empty() {
        String::new()
    } else {
        format!(", {size}")
    };
    Ok(format!(
        "{} ({}){sized}{at}",
        show(&o.attr("name")?)?,
        show(&o.attr("role")?)?
    ))
}

/// Port of `confirmation_message`.
pub fn message(body: &Body) -> R<String> {
    let mode = body.get("check_mode");
    if mode == "thermal" {
        return thermal_message(body);
    }
    if mode == FEA_CHECK {
        return fea_message(body);
    }
    let kind_v = body.attr("input_kind")?;
    turn_rs::port::dicts::hashable(&kind_v)?;
    let kind = kind_v
        .as_str()
        .and_then(|k| lookup(&KIND_WORDS, k))
        .ok_or_else(|| {
            let listed = str_or_empty(&json!([kind_v])).unwrap_or_default();
            format!("KeyError: {}", &listed[1..listed.len().saturating_sub(1)])
        })?;
    let flow = body.attr("flow")?;
    let through = if flow == "internal" {
        "through it"
    } else {
        "around it"
    };
    let part = body.attr("part")?;
    let named = if truthy(&part) {
        format!(" ({})", show(&part)?)
    } else {
        String::new()
    };
    let kind_name = show(&kind_v)?;
    let mut parts = vec![format!(
        "{CONFIRMED_MARK} the file is {kind}{named}, input_kind {kind_name}; the fluid flows {through}."
    )];
    if kind_v == "solid-assembly" {
        parts.push(assembly_sentence(body)?);
    }
    let mut ports = Vec::new();
    for o in &body.openings {
        if o.attr("role")? != "not_an_opening" {
            ports.push(o);
        }
    }
    if flow == "external" {
        parts.push("No openings: the fluid flows around the whole body.".into());
        let lines = geometry_fields_rs::port::external_declaration_data(body.obj.value())?;
        parts.extend(lines);
    } else if !ports.is_empty() {
        let rows = ports.iter().map(|o| row(o)).collect::<R<Vec<_>>>()?;
        parts.push(format!("Openings: {}.", rows.join("; ")));
        let why = said(&body.get("openings_reason"))?;
        if !why.is_empty() {
            parts.push(format!("{ROLES_MARK} {why}."));
        }
        let mut skipped = Vec::new();
        for o in &body.openings {
            if o.attr("role")? == "not_an_opening" {
                skipped.push(show(&o.attr("id")?)?);
            }
        }
        if !skipped.is_empty() {
            let s = if skipped.len() > 1 { "s" } else { "" };
            parts.push(format!(
                "Sticker{s} {}: not an opening (a hole or a face the fluid does not pass).",
                skipped.join(", ")
            ));
        }
    } else {
        let every = if body.openings.is_empty() {
            ""
        } else {
            " (every sticker was marked not an opening)"
        };
        parts.push(format!(
            "No openings were confirmed on the picture{every}; ask the user where the fluid enters and leaves."
        ));
    }
    let leaks = text(&body.get("leaks_summary"))?;
    if !leaks.is_empty() && body.attr("flow")? == "internal" {
        parts.push(leaks);
    }
    let told = text(&body.get("check_said"))?;
    if !told.is_empty() && body.attr("flow")? == "internal" {
        parts.push(told);
    }
    if let Some([x, y, z]) = three(&body.attr("seed_point_mm")?)? {
        parts.push(format!("A point inside the flow: ({x}, {y}, {z}) mm."));
    }
    if let Some([x, y, z]) = three(&body.attr("size_mm")?)? {
        parts.push(format!("Part size: {x} x {y} x {z} mm."));
    }
    let unit = unit_sentence(body)?;
    if !unit.is_empty() {
        parts.push(unit);
    }
    Ok(parts.join(" "))
}

/// Port of `setup_said`.
fn setup(body: &Body, proposal: &Value) -> R<String> {
    if body.get("flow") != "external" || !is_mapping(proposal) {
        return Ok(String::new());
    }
    let mut parts = Vec::new();
    let grounded = truthy(&body.get("grounded"));
    if at(proposal, "grounded_by")? == "words" && grounded == truthy(&at(proposal, "grounded")?) {
        let quote = text(&at(proposal, "grounded_said")?)?;
        let lead = if grounded {
            "on the ground"
        } else {
            "in free air, with no ground"
        };
        parts.push(format!("{lead}{}", quoted(&quote)));
    }
    let axis = body.get("flow_axis");
    if at(proposal, "flow_axis_by")? == "words"
        && truthy(&axis)
        && equal(&axis, &at(proposal, "flow_axis")?)
    {
        let quote = text(&at(proposal, "flow_axis_said")?)?;
        parts.push(format!("the flow along {}{}", show(&axis)?, quoted(&quote)));
    }
    let mut out = if parts.is_empty() {
        String::new()
    } else {
        format!("The user's own words set this: {}.", parts.join("; "))
    };
    let yaw = at(proposal, "yaw_deg")?;
    if matches!(py_type(&yaw), "int" | "float") && truthy(&axis) {
        let lead = if out.is_empty() { "" } else { " " };
        out = format!(
            concat!(
                "{}{}The user asked for {} degrees of yaw: the far field is laid along {} and wide enough ",
                "for it; the inflow angle itself is set in the solver."
            ),
            out,
            lead,
            g(number(&yaw)?, 6),
            show(&axis)?
        );
    }
    Ok(out)
}

/// `(f" (\"{quote}\")" if quote else "")`.
fn quoted(quote: &str) -> String {
    if quote.is_empty() {
        String::new()
    } else {
        format!(" (\"{quote}\")")
    }
}

/// Port of `check_said`.
fn check(body: &Body, proposal: &Value) -> R<String> {
    if !is_mapping(proposal) {
        return Ok(String::new());
    }
    let got = at(proposal, "air_region")?;
    let air = if is_mapping(&got) { got } else { json!({}) };
    let flow = body.get("flow");
    if flow == "external"
        && truthy(&at(&air, "line")?)
        && body.get("air_region") != Value::Bool(false)
    {
        let line = strip(&show(&subscript(&air, "line")?)?).replace('"', "'");
        return Ok(format!("{CHECK_MARK} \"{line}\"."));
    }
    if flow != "internal" {
        return Ok(String::new());
    }
    let mut lines = Vec::new();
    for k in ["part_doubt", "fitting_note"] {
        lines.push(text(&at(proposal, k)?)?.replace('"', "'"));
    }
    let quoted: Vec<String> = lines
        .iter()
        .filter(|x| !x.is_empty())
        .map(|x| format!("\"{x}\""))
        .collect();
    Ok(if quoted.is_empty() {
        String::new()
    } else {
        format!("{CHECK_MARK} {}.", quoted.join(" "))
    })
}

/// `length_of_another_axis(ref, flow_axis, size)` over the values Python hands it.
fn another(r: &Value, axis: &Value, size: &Value) -> R<Option<(f64, String)>> {
    if r.is_null() || size.is_null() {
        return Ok(None);
    }
    let Some(r) = float_or_none(r)? else {
        return Ok(None);
    };
    let Ok(all) = list(size) else {
        return Ok(None);
    };
    let mut sizes = Vec::new();
    for v in &all {
        match float_or_none(v)? {
            Some(x) => sizes.push(x),
            None => return Ok(None),
        }
    }
    let axis = axis
        .as_str()
        .filter(|a| AXES.contains(a))
        .map(str::to_owned);
    let found = geometry_fields_rs::port::length_of_another_axis(Some(r), axis, Some(sizes))?;
    let Some(found) = found else { return Ok(None) };
    let pair = found
        .get("$tuple")
        .and_then(Value::as_array)
        .cloned()
        .unwrap_or_default();
    match pair.as_slice() {
        [along, other] => Ok(Some((number(along)?, show(other)?))),
        // INFALLIBLE: length_of_another_axis answers a pair or None
        _ => Ok(None),
    }
}

/// Port of `reference_length_along_the_flow`: the confirmation and the sentence that says what changed.
fn along_the_flow(mut body: Obj, stored: &Value, proposed: &Value) -> R<(Obj, String)> {
    let unchanged = |body: Obj| Ok((body, String::new()));
    if body.get("flow") != "external" || truthy(&body.get("reference_length_typed")) {
        return unchanged(body);
    }
    let r = body.get("reference_length_mm");
    let offered = items(proposed)?
        .iter()
        .map(number)
        .collect::<R<Vec<f64>>>()?;
    if !offered.is_empty() && !r.is_null() {
        let mut any = false;
        for p in &offered {
            if geometry_fields_rs::port::same_length(number(&r)?, *p)? {
                any = true;
                break;
            }
        }
        if !any {
            return unchanged(body);
        }
    }
    let own = body.get("size_mm");
    let size = if truthy(&own) && py_len(&own)? == 3 {
        own
    } else {
        stored.clone()
    };
    let Some((along, other)) = another(&r, &body.get("flow_axis"), &size)? else {
        return unchanged(body);
    };
    let was = number(&body.attr("reference_length_mm")?)?;
    let note = format!(
        concat!(
            "The reference length on the form, {} mm, was the part's length along {} - ",
            "left from the check's first guess of the flow axis - so it is now the part's length ",
            "along the flow, {} mm, and the far-field margins are multiples of that. ",
            "Another reference length can be given in the chat."
        ),
        fixed(was),
        other,
        fixed(along)
    );
    body.map.insert("reference_length_mm".into(), fv(along));
    Ok((body, note))
}

/// `f"{v:.3g}"`.
fn mm(v: f64) -> String {
    g(v, 3)
}

/// `(v or [])[:5]`.
fn first_five(v: &Value) -> R<Vec<Value>> {
    if !truthy(v) {
        return Ok(Vec::new());
    }
    if items_of(v).is_some() {
        return Err("KeyError: slice(None, 5, None)".into());
    }
    match py_type(v) {
        "list" | "tuple" | "str" | "bytes" => Ok(list(v)?.into_iter().take(5).collect()),
        kind => Err(format!("TypeError: '{kind}' object is not subscriptable")),
    }
}

/// `float(v or 0)`.
fn float0(v: &Value) -> R<f64> {
    if truthy(v) { number(v) } else { Ok(0.0) }
}

/// `int(v or 0)`.
fn int0(v: &Value) -> R<BigInt> {
    if truthy(v) {
        py_int(v)
    } else {
        Ok(BigInt::from(0))
    }
}

/// Port of `leak_closing_answer`.
fn leaks_said(leaks: &Value, asked_mm: &Value) -> R<(Option<f64>, String)> {
    if !is_mapping(leaks) || int0(&at(leaks, "found")?)? == BigInt::from(0) {
        return Ok((None, String::new()));
    }
    let proposed = float0(&at(leaks, "close_up_to_mm")?)?;
    let size = match asked_mm {
        Value::Null => proposed,
        a => {
            let a = number(a)?;
            if 0.0 > a { 0.0 } else { a }
        }
    };
    let found = int0(&at(leaks, "found")?)?;
    let mut rows = Vec::new();
    for x in first_five(&at(leaks, "leaks")?)? {
        let width = mm(float0(&at(&x, "width_mm")?)?);
        let at_mm = items(&at(&x, "at_mm")?)?
            .iter()
            .map(fmt0)
            .collect::<R<Vec<_>>>()?;
        rows.push(format!("{width} mm at ({}) mm", at_mm.join(", ")));
    }
    let n = BigInt::from(rows.len());
    let more = if found > n {
        format!("; and {} more", int_text(&(&found - &n))?)
    } else {
        String::new()
    };
    let listed = format!("{}{more}", rows.join("; "));
    if size <= 0.0 {
        return Ok((
            Some(0.0),
            format!(
                concat!(
                    "Leaks: {} found in the surface ({}), left open as the user chose - the run ",
                    "stops at a leak it cannot mesh across."
                ),
                int_text(&found)?,
                listed
            ),
        ));
    }
    let mut widths = Vec::new();
    for x in items(&at(leaks, "leaks")?)? {
        widths.push(float0(&at(&x, "width_mm")?)?);
    }
    let widest = widths.split_first().map_or(0.0, |(f, rest)| {
        rest.iter().fold(*f, |m, x| if *x > m { *x } else { m })
    });
    let tail = if size >= widest {
        String::new()
    } else {
        format!(" (the widest, {} mm, is wider and stays open)", mm(widest))
    };
    Ok((
        Some(size),
        format!(
            concat!(
                "Leaks: {} found in the surface ({}); every leak up to {} mm is closed ",
                "for the mesh{}, never in the file."
            ),
            int_text(&found)?,
            listed,
            mm(size),
            tail
        ),
    ))
}

/// Port of `repair_choice_sentence`.
fn repair_said(choice: &Value, auto_accept: &Value) -> R<String> {
    let key = str_or(choice)?;
    let mut said = lookup(&REPAIR_CHOICE_WORDS, &key).unwrap_or("").to_owned();
    if truthy(auto_accept) && *choice != "off" {
        said = strip(&format!("{said} {REPAIR_BYPASS_WORDS}")).to_owned();
    }
    Ok(said)
}

/// Port of `gap_summary`.
fn gaps_said(asm: &Value) -> R<String> {
    let all = list(&{
        let held = at(asm, "gap_joins")?;
        if truthy(&held) { held } else { json!([]) }
    })?;
    if all.is_empty() {
        return Ok(String::new());
    }
    let mut words = Vec::new();
    for g in all.iter().take(8) {
        let w = subscript(g, "words")?;
        let Some(w) = w.as_str() else {
            return Err(match py_type(&w) {
                "bytes" => "TypeError: a bytes-like object is required, not 'str'".into(),
                kind => format!("AttributeError: '{kind}' object has no attribute 'split'"),
            });
        };
        words.push(w.split(" - ").next().unwrap_or_default().to_owned());
    }
    let more = if all.len() > 8 {
        format!(" and {} more", all.len() - 8)
    } else {
        String::new()
    };
    Ok(format!(
        "Joined across small gaps: {}{more}.",
        words.join("; ")
    ))
}

/// Port of `declared_message`.
fn declared(
    declaration: &Value,
    renamed: &Value,
    note: &Value,
    goal: &Value,
    auto: &Value,
) -> R<Value> {
    let mut message = declaration.clone();
    for more in [renamed, note] {
        if truthy(more) {
            message = json!(format!("{} {}", show(&message)?, show(more)?));
        }
    }
    let repair = repair_said(goal, auto)?;
    if !repair.is_empty() {
        message = json!(format!("{} {repair}", show(&message)?));
    }
    Ok(message)
}

fn text_out(got: R<String>) -> Result<Value, String> {
    answer(got.map(Value::String))
}

fn of_body(body: Value, f: impl Fn(&Body) -> R<String>) -> Result<Value, String> {
    text_out(unlone(body).and_then(|b| f(&body_of(&b)?)))
}

fn opt(v: Option<Value>) -> R<Value> {
    unlone(v.unwrap_or(Value::Null))
}

/// Port of `leak_closing_answer` (`src/meshpipeline/application/confirmation_words.py:275`).
pub fn leak_closing_answer(
    leaks: Option<serde_json::Value>,
    asked_mm: Option<serde_json::Value>,
) -> Result<serde_json::Value, String> {
    let got = (|| leaks_said(&opt(leaks)?, &opt(asked_mm)?))();
    answer(got.map(|(size, said)| json!({"$tuple": [size.map(fv), said]})))
}

/// Port of `repair_choice_sentence` (`src/meshpipeline/application/confirmation_words.py:303`).
pub fn repair_choice_sentence(
    choice: Option<serde_json::Value>,
    auto_accept: Option<serde_json::Value>,
) -> Result<serde_json::Value, String> {
    text_out((|| repair_said(&opt(choice)?, &opt(auto_accept)?))())
}

/// Port of `gap_summary` (`src/meshpipeline/application/confirmation_words.py:311`).
pub fn gap_summary(asm: serde_json::Value) -> Result<serde_json::Value, String> {
    text_out(unlone(asm).and_then(|a| gaps_said(&a)))
}

/// Port of `declared_message` (`src/meshpipeline/application/confirmation_words.py:319`).
pub fn declared_message(
    declaration: serde_json::Value,
    renamed: serde_json::Value,
    reference_note: serde_json::Value,
    repair_goal: Option<serde_json::Value>,
    auto_accept: serde_json::Value,
) -> Result<serde_json::Value, String> {
    let got = (|| {
        let (d, r, n) = (
            unlone(declaration)?,
            unlone(renamed)?,
            unlone(reference_note)?,
        );
        declared(&d, &r, &n, &opt(repair_goal)?, &unlone(auto_accept)?)
    })();
    answer(got)
}

/// Port of `confirmation_message_data` (`src/meshpipeline/application/confirmation_words.py:335`).
pub fn confirmation_message_data(body: serde_json::Value) -> Result<serde_json::Value, String> {
    of_body(body, message)
}

/// Port of `unit_sentence_data` (`src/meshpipeline/application/confirmation_words.py:341`).
pub fn unit_sentence_data(body: serde_json::Value) -> Result<serde_json::Value, String> {
    of_body(body, unit_sentence)
}

/// Port of `assembly_sentence_data` (`src/meshpipeline/application/confirmation_words.py:346`).
pub fn assembly_sentence_data(body: serde_json::Value) -> Result<serde_json::Value, String> {
    of_body(body, assembly_sentence)
}

/// Port of `setup_said_data` (`src/meshpipeline/application/confirmation_words.py:351`).
pub fn setup_said_data(
    body: serde_json::Value,
    proposal: Option<serde_json::Value>,
) -> Result<serde_json::Value, String> {
    let proposal = opt(proposal);
    of_body(body, |b| setup(b, proposal.as_ref().map_err(Clone::clone)?))
}

/// Port of `check_said_data` (`src/meshpipeline/application/confirmation_words.py:356`).
pub fn check_said_data(
    body: serde_json::Value,
    proposal: Option<serde_json::Value>,
) -> Result<serde_json::Value, String> {
    let proposal = opt(proposal);
    of_body(body, |b| check(b, proposal.as_ref().map_err(Clone::clone)?))
}

/// Port of `reference_length_along_the_flow_data` (`src/meshpipeline/application/confirmation_words.py:361`).
pub fn reference_length_along_the_flow_data(
    body: serde_json::Value,
    stored_size_mm: Option<serde_json::Value>,
    proposed_mm: Option<serde_json::Value>,
) -> Result<serde_json::Value, String> {
    let got = (|| {
        let b = fields(&unlone(body)?)?;
        let (got, note) = along_the_flow(b, &opt(stored_size_mm)?, &opt(proposed_mm)?)?;
        Ok(json!({"$tuple": [got.value(), note]}))
    })();
    answer(got)
}
