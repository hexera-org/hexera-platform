//! The Rust port of `src/meshpipeline/render/view_shape.py`: a stored view as the workspace serves it.

#![forbid(unsafe_code)]

use display_names_rs::port::lower;
use ground_plane_rs::port::{iterate, type_name};
use serde_json::{Value, json};
use turn_rs::port::dicts::{dict_value, py_dict};
use turn_rs::port::{at, is_mapping, items, mappings, py_str, text_at};
use vocabulary_rs::port::{str_or_empty, truthy};

type R<T> = Result<T, String>;
type Pairs = Vec<(Value, Value)>;

/// `NEW_FACE_METRICS`: the per-face measures that are sizes.
const SIZES: [&str; 5] = [
    "first_layer_mm",
    "y_plus_est",
    "layers",
    "cad_gap_mm",
    "size",
];
const WS_METRICS: &str = "workspace_metrics";
const OPENINGS: [&str; 7] = [
    "inlet",
    "outlet",
    "opening",
    "inflow",
    "outflow",
    "pressure_outlet",
    "velocity_inlet",
];
const DOMAIN: [&str; 7] = [
    "farfield",
    "far_field",
    "symmetry",
    "symmetryplane",
    "ground",
    "slip",
    "freestream",
];

fn dict(v: &Value) -> R<Pairs> {
    py_dict(&Some(v.clone()))
}

/// `(v or {}).items()`.
fn pairs(v: &Value) -> R<Pairs> {
    if truthy(v) && !is_mapping(v) {
        let kind = type_name(v);
        return Err(format!(
            "AttributeError: '{kind}' object has no attribute 'items'"
        ));
    }
    dict(v)
}

/// `d[key] = v`.
fn put(d: &mut Pairs, key: &Value, v: Value) {
    match d.iter_mut().find(|(k, _)| k == key) {
        Some(slot) => slot.1 = v,
        None => d.push((key.clone(), v)),
    }
}

/// `text.strip()`.
fn strip(text: &str) -> &str {
    text.trim_matches(|c: char| c.is_whitespace() || ('\u{1c}'..='\u{1f}').contains(&c))
}

/// `text.strip().lower()`.
fn plain(text: &str) -> String {
    lower(strip(text))
}

/// Port of `mm_per`: millimetres per one of the payload's length unit.
pub fn mm_per(unit: Option<String>) -> Result<f64, String> {
    Ok(match plain(&unit.unwrap_or_default()).as_str() {
        "cm" => 10.0,
        "mm" => 1.0,
        "um" => 1.0e-3,
        "in" => 25.4,
        "ft" => 304.8,
        _ => 1000.0,
    })
}

/// `tag_families` of one measure: which ramp it reads, unless it says so itself.
fn tagged(key: &Value, measure: &Value) -> R<Value> {
    let mut m = dict(measure)?;
    let family = json!("family");
    if !m.iter().any(|(k, _)| *k == family) {
        let size = key.as_str().is_some_and(|k| SIZES.contains(&k));
        m.push((family, json!(if size { "size" } else { "shape" })));
    }
    Ok(dict_value(m))
}

/// `render/quality_metrics.MORE`: the further measures, served one at a time, never in the payload loaded whole.
const MORE: &str = "more_fields"; // recorded-literal: render/quality_metrics.MORE, imported by the original

/// Port of `for_workspace`: the new measures beside today's, every one with its family.
pub fn for_workspace(surface: Value) -> Result<Value, String> {
    let mut out = dict(&surface)?;
    let fields = json!("quality_fields");
    let Some((_, qf)) = out
        .iter()
        .find(|(k, v)| *k == fields && is_mapping(v))
        .cloned()
    else {
        return Ok(dict_value(out));
    };
    let mut metrics = pairs(&at(&qf, "metrics")?)?;
    let new = pairs(&at(&qf, WS_METRICS)?)?;
    for (k, v) in new.into_iter().filter(|(_, v)| is_mapping(v)) {
        put(&mut metrics, &k, v);
    }
    for (k, v) in metrics.iter_mut().filter(|(_, v)| is_mapping(v)) {
        *v = tagged(k, v)?;
    }
    let mut qf = dict(&qf)?;
    qf.retain(|(k, _)| k != WS_METRICS && k != MORE);
    put(&mut qf, &json!("metrics"), dict_value(metrics));
    put(&mut out, &fields, dict_value(qf));
    Ok(dict_value(out))
}

/// One group of patches.
struct Region {
    name: String,
    kind: &'static str,
    patches: Vec<String>,
}

/// The groups the drawn patches make, and every drawn patch's name.
fn of_patches(surface: &Value) -> R<(Vec<Region>, Vec<String>)> {
    let (mut out, mut untyped, mut names) = (Vec::new(), Vec::new(), Vec::new());
    for p in mappings(&at(surface, "patches")?)? {
        if !truthy(&at(&p, "name")?) {
            continue;
        }
        let name = py_str(&at(&p, "name")?)?;
        let role = plain(&text_at(&p, "type")?);
        names.push(name.clone());
        let side = DOMAIN.contains(&role.as_str()) || DOMAIN.contains(&plain(&name).as_str());
        if side || truthy(&at(&p, "encloses_domain")?) {
            continue;
        }
        let opens = OPENINGS.contains(&role.as_str());
        let kind = match role.as_str() {
            r if opens || r.contains("inlet") || r.contains("outlet") => "opening",
            "wall" => "part",
            "" => {
                untyped.push(name);
                continue;
            }
            _ => continue,
        };
        let patches = vec![name.clone()];
        out.push(Region {
            name,
            kind,
            patches,
        });
    }
    if !untyped.is_empty() && !out.iter().any(|r| r.kind == "part") {
        let whole = Region {
            name: "part".into(),
            kind: "part",
            patches: untyped,
        };
        out.insert(0, whole);
    }
    Ok((out, names))
}

/// `a or b`.
fn or(a: Value, b: Value) -> Value {
    if truthy(&a) { a } else { b }
}

/// The group one of the payload's parts makes, if it is one the drawn patches show.
fn of_part(part: &Value, names: &[String]) -> R<Option<Region>> {
    let meta = Some(at(part, "metadata")?)
        .filter(is_mapping)
        .unwrap_or_else(|| json!({}));
    let kind = text_at(part, "kind")?;
    let mut patches = Vec::new();
    for x in items(&or(at(&meta, "patches")?, at(part, "patches")?))? {
        patches.extend(Some(py_str(&x)?).filter(|x| names.contains(x)));
    }
    let said = or(
        or(at(part, "label")?, at(part, "name")?),
        at(&meta, "name")?,
    );
    let name = strip(&str_or_empty(&said)?).to_owned();
    let kind = match kind.as_str() {
        "region" => "zone",
        "named_faces" | "group" => "named_faces",
        _ => return Ok(None),
    };
    let region = Region {
        name,
        kind,
        patches,
    };
    Ok(Some(region).filter(|r| !r.name.is_empty() && !r.patches.is_empty()))
}

/// Port of `regions_of`: the payload's groups, each once.
pub fn regions_of(surface: Option<Value>) -> Result<Vec<Value>, String> {
    let surface = surface.filter(truthy).unwrap_or_else(|| json!({}));
    let (mut out, names) = of_patches(&surface)?;
    for part in mappings(&at(&surface, "parts")?)? {
        out.extend(of_part(&part, &names)?);
    }
    let mut seen: Vec<(String, &str)> = Vec::new();
    out.retain(|r| {
        let key = (r.name.clone(), r.kind);
        let new = !seen.contains(&key);
        seen.push(key);
        new
    });
    let one = |r: Region| json!({"name": r.name, "kind": r.kind, "patches": r.patches});
    Ok(out.into_iter().map(one).collect())
}

/// Port of `with_regions`: the payload as it is served, its groups made when the worker added none.
pub fn with_regions(surface: &mut Value) -> Result<Value, String> {
    let served = for_workspace(surface.clone())?;
    if iterate(&served)?.contains(&json!("regions")) {
        return Ok(served);
    }
    let regions = regions_of(Some(served.clone()))?;
    let mut out = dict(&served)?;
    out.push((json!("regions"), Value::Array(regions)));
    Ok(dict_value(out))
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn a_new_measure_joins_todays_as_a_size() {
        let s = json!({"quality_fields": {"metrics": {"skewness": {}}, "workspace_metrics": {"size": {"max": 2}}}});
        let got = for_workspace(s).expect("a payload");
        let want = json!({"quality_fields": {"metrics": {"skewness": {"family": "shape"},
                          "size": {"max": 2, "family": "size"}}}});
        assert_eq!(got, want);
    }

    #[test]
    fn a_solid_whose_faces_have_no_role_is_one_part() {
        let s = json!({"patches": [{"name": "f1"}, {"name": "f2"}, {"name": "Ground"}]});
        let got = regions_of(Some(s)).expect("a payload");
        assert_eq!(
            got,
            vec![json!({"name": "part", "kind": "part", "patches": ["f1", "f2"]})]
        );
    }
}
